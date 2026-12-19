"""The data layer: every source becomes a DuckDB table, so the agent writes one SQL dialect.

* CSV files (demo data or uploads) are loaded into an in-memory DuckDB database.
* Databases (SQLite, DuckDB files, PostgreSQL, MySQL) are attached READ_ONLY.
* Queries from the model must be a single SELECT, may not read files or URLs, are cut
  off after a time limit and return at most ``max_rows`` rows.
"""
from __future__ import annotations

import json
import re
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import duckdb
import pandas as pd

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo"

# Table functions and settings that would let a query read files, URLs or the environment.
_BLOCKED = re.compile(
    r"\b(read_\w+|parquet_scan|csv_scan|glob|sniff_csv|getenv|query_table|query|"
    r"duckdb_secrets|duckdb_settings|which_secret|load_aws_credentials)\s*\(",
    re.IGNORECASE,
)


class SQLRejected(ValueError):
    """The query is not allowed (not read-only, several statements, file access...)."""


@dataclass
class TableInfo:
    name: str
    source: str
    rows: int
    columns: list[tuple[str, str]]
    description: str = ""
    column_descriptions: dict[str, str] = field(default_factory=dict)


@dataclass
class QueryResult:
    frame: pd.DataFrame
    truncated: bool


def safe_identifier(name: str) -> str:
    """Turn a file name into a table name: lower case, letters, digits and underscores."""
    stem = Path(name).stem if "." in name else name
    ident = re.sub(r"[^0-9a-zA-Z_]+", "_", stem).strip("_").lower() or "table"
    return f"t_{ident}" if ident[0].isdigit() else ident


def validate_sql(sql: str) -> str:
    """Return the cleaned query, or raise SQLRejected."""
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise SQLRejected("Empty query.")
    try:
        statements = duckdb.extract_statements(cleaned)
    except duckdb.Error as exc:
        raise SQLRejected(f"Could not parse the SQL: {exc}") from exc
    if len(statements) != 1:
        raise SQLRejected("Send exactly one SQL statement.")
    if statements[0].type != duckdb.StatementType.SELECT:
        raise SQLRejected(f"Only read-only SELECT queries are allowed (got {statements[0].type.name}).")
    if _BLOCKED.search(cleaned):
        raise SQLRejected("Reading files, URLs or settings from SQL is not allowed. Query the loaded tables.")
    return cleaned


class DataStore:
    def __init__(self) -> None:
        self.con = duckdb.connect(database=":memory:")
        self.tables: dict[str, TableInfo] = {}
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ loading

    def add_dataframe(
        self,
        name: str,
        frame: pd.DataFrame,
        source: str = "dataframe",
        description: str = "",
        column_descriptions: dict[str, str] | None = None,
    ) -> TableInfo:
        name = safe_identifier(name)
        with self._lock:
            self.con.register("_incoming", frame)
            self.con.execute(f'CREATE OR REPLACE TABLE "{name}" AS SELECT * FROM _incoming')
            self.con.unregister("_incoming")
        info = self._describe(name, source, description, column_descriptions or {})
        self.tables[name] = info
        return info

    def add_csv(
        self,
        path_or_file: str | Path | BinaryIO,
        name: str | None = None,
        description: str = "",
        column_descriptions: dict[str, str] | None = None,
    ) -> TableInfo:
        """Load a CSV with DuckDB's sniffer (detects delimiter, header, dates and types)."""
        if isinstance(path_or_file, (str, Path)):
            path = Path(path_or_file)
            table = safe_identifier(name or path.name)
            source = path.name
        else:  # an uploaded file object
            table = safe_identifier(name or getattr(path_or_file, "name", "upload.csv"))
            source = getattr(path_or_file, "name", "upload")
            with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp:
                tmp.write(path_or_file.read())
            path = Path(tmp.name)
        with self._lock:
            self.con.execute(f'DROP TABLE IF EXISTS "{table}"')
            self.con.read_csv(str(path)).create(table)
        info = self._describe(table, source, description, column_descriptions or {})
        self.tables[table] = info
        return info

    def attach_database(self, url: str, alias: str = "db") -> list[TableInfo]:
        """Attach a database read-only. Supports SQLite, DuckDB files, PostgreSQL and MySQL URLs."""
        alias = safe_identifier(alias)
        lowered = url.lower()
        if lowered.startswith(("postgresql://", "postgres://")):
            options = "TYPE postgres, READ_ONLY"
        elif lowered.startswith("mysql://"):
            options = "TYPE mysql, READ_ONLY"
        elif lowered.startswith("sqlite:///") or lowered.endswith((".db", ".sqlite", ".sqlite3")):
            url = url.removeprefix("sqlite:///")
            options = "TYPE sqlite, READ_ONLY"
        elif lowered.endswith(".duckdb"):
            options = "READ_ONLY"
        else:
            raise ValueError("Use a .db/.sqlite/.duckdb file path or a postgresql:// or mysql:// URL.")
        escaped = url.replace("'", "''")
        with self._lock:
            self.con.execute(f"ATTACH '{escaped}' AS {alias} ({options})")
            rows = self.con.execute(
                "SELECT table_schema, table_name FROM information_schema.tables WHERE table_catalog = ?",
                [alias],
            ).fetchall()
        attached = []
        for schema, table in rows:
            qualified = f"{alias}.{table}" if schema in ("main", "public") else f"{alias}.{schema}.{table}"
            info = self._describe(qualified, f"database {alias}", "", {})
            self.tables[qualified] = info
            attached.append(info)
        return attached

    def load_demo(self, demo_dir: Path = DEMO_DIR) -> list[TableInfo]:
        dictionary = json.loads((demo_dir / "dictionary.json").read_text())
        loaded = []
        for csv in sorted(demo_dir.glob("*.csv")):
            meta = dictionary.get(csv.stem, {})
            loaded.append(
                self.add_csv(csv, csv.stem, meta.get("description", ""), meta.get("columns", {}))
            )
        return loaded

    def _describe(self, name: str, source: str, description: str, column_descriptions: dict[str, str]) -> TableInfo:
        ref = quote_table(name)
        with self._lock:
            columns = [(row[0], row[1]) for row in self.con.execute(f"DESCRIBE {ref}").fetchall()]
            (rows,) = self.con.execute(f"SELECT count(*) FROM {ref}").fetchone()
        return TableInfo(name, source, int(rows), columns, description, column_descriptions)

    # ------------------------------------------------------------------ querying

    def run_sql(self, sql: str, max_rows: int = 10_000, timeout_s: float = 30.0) -> QueryResult:
        query = validate_sql(sql)
        timer = threading.Timer(timeout_s, self.con.interrupt)
        with self._lock:
            timer.start()
            try:
                frame = self.con.execute(f"SELECT * FROM ({query}) AS q LIMIT {max_rows + 1}").fetch_df()
            except duckdb.InterruptException as exc:
                raise TimeoutError(f"Query stopped after {timeout_s:.0f} seconds.") from exc
            finally:
                timer.cancel()
        truncated = len(frame) > max_rows
        return QueryResult(frame.head(max_rows), truncated)

    def sample(self, table: str, n: int = 3) -> pd.DataFrame:
        with self._lock:
            return self.con.execute(f"SELECT * FROM {quote_table(table)} LIMIT {int(n)}").fetch_df()

    # ------------------------------------------------------------------ describing

    def schema_prompt(self, sample_rows: int = 3) -> str:
        """Markdown description of every table, for the system prompt."""
        if not self.tables:
            return "No tables are loaded yet."
        parts = []
        for info in self.tables.values():
            lines = [f"### {info.name}  ({info.rows:,} rows, from {info.source})"]
            if info.description:
                lines.append(info.description)
            for column, dtype in info.columns:
                note = info.column_descriptions.get(column, "")
                lines.append(f"- {column} ({dtype})" + (f": {note}" if note else ""))
            if sample_rows:
                lines.append("Sample rows:")
                lines.append(self.sample(info.name, sample_rows).to_csv(index=False).strip())
            parts.append("\n".join(lines))
        return "\n\n".join(parts)


def quote_table(name: str) -> str:
    """Quote a possibly qualified table name: db.schema.table -> "db"."schema"."table"."""
    return ".".join(f'"{part}"' for part in name.split("."))
