"""The data layer: every source becomes a DuckDB table, so the agent writes one SQL dialect.

* CSV files (demo data or uploads) are loaded into an in-memory DuckDB database.
* Databases (SQLite, DuckDB files, PostgreSQL, MySQL) are attached READ_ONLY.
* Queries from the model must be a single SELECT, are cut off after a time limit and return at
  most ``max_rows`` rows.
* Files and URLs are out of reach twice over. The parsed query may only name loaded tables, its own
  CTEs and a short list of table functions, and the connection that runs it has
  ``enable_external_access`` switched off for good. Files are read by a separate connection.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

import duckdb
import pandas as pd
import pyarrow as pa

DEMO_DIR = Path(__file__).resolve().parents[1] / "data" / "demo"

# The only table functions a query may call: they produce rows from their arguments, nothing else.
_TABLE_FUNCTIONS = frozenset({"unnest", "range", "generate_series", "generate_subscripts", "json_each", "json_tree"})
# Scalar functions that would show settings, credentials or the environment.
_SCALAR_BLOCKED = frozenset({"getenv", "current_setting", "getvariable", "which_secret", "load_aws_credentials"})
_PLAIN_NAME = re.compile(r"\w+", re.UNICODE)
_LOCK = ("SET enable_external_access = false", "SET lock_configuration = true")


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


def _nodes(tree: object) -> Iterator[dict]:
    """Every object in the parsed query, at any depth."""
    if isinstance(tree, dict):
        yield tree
        for value in tree.values():
            yield from _nodes(value)
    elif isinstance(tree, list):
        for value in tree:
            yield from _nodes(value)


def _parse(sql: str) -> dict:
    with duckdb.connect() as con:
        (tree,) = con.execute("SELECT json_serialize_sql(?::VARCHAR)", [sql]).fetchone()
    parsed = json.loads(tree)
    if parsed.get("error"):
        raise SQLRejected(f"Could not check the SQL: {parsed.get('error_message', 'unknown error')}")
    return parsed


def _table_path(node: dict) -> list[str]:
    path = (node.get("qualified_name") or {}).get("path") or [
        node.get("catalog_name"), node.get("schema_name"), node.get("table_name")
    ]
    return [str(part) for part in path if part]


def _table_names(tables: Iterable[str]) -> set[tuple[str, ...]]:
    """The ways a loaded table may be written: prices, main.prices, db.orders, db.main.orders..."""
    names: set[tuple[str, ...]] = set()
    for table in tables:
        parts = tuple(table.lower().split("."))
        names.add(parts)
        if len(parts) == 1:
            names |= {("main", *parts), ("memory", *parts), ("memory", "main", *parts)}
        elif len(parts) == 2:
            names |= {(parts[0], schema, parts[1]) for schema in ("main", "public")}
    return names


def validate_sql(sql: str, tables: Iterable[str] | None = None) -> str:
    """Return the cleaned query, or raise SQLRejected.

    The check reads the parsed query, not its text, so quoting (``"read_csv"(...)``), comments
    (``read_csv/**/(...)``) and file names in place of tables (``FROM 'x.csv'``) do not get past it.
    With ``tables`` given, every table in the query has to be one of them or a CTE.
    """
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise SQLRejected("Empty query.")
    try:
        statements = duckdb.extract_statements(cleaned)
    except duckdb.Error as exc:
        raise SQLRejected(f"Could not parse the SQL: {exc}") from exc
    kind = statements[0].type.name if len(statements) == 1 else "MULTI"
    if kind == "MULTI":  # DuckDB turns a PIVOT without a value list into several statements
        if ";" not in cleaned and re.search(r"\bpivot\b", cleaned, re.IGNORECASE):
            raise SQLRejected("A PIVOT has to list its values: PIVOT t ON year IN (2024, 2025) USING sum(x).")
        raise SQLRejected("Send exactly one SQL statement.")
    if kind != "SELECT":
        raise SQLRejected(f"Only read-only SELECT queries are allowed (got {kind}).")

    nodes = list(_nodes(_parse(cleaned)))
    ctes = {str(entry["key"]).lower() for node in nodes for entry in (node.get("cte_map") or {}).get("map", [])}
    allowed = None if tables is None else _table_names(tables)
    for node in nodes:
        if node.get("type") == "TABLE_FUNCTION":
            name = str((node.get("function") or {}).get("function_name", "")).lower()
            if name not in _TABLE_FUNCTIONS:
                raise SQLRejected(f"The table function {name}() is not allowed. Query the loaded tables.")
        elif node.get("type") == "BASE_TABLE":
            path = _table_path(node)
            if not path or not all(_PLAIN_NAME.fullmatch(part) for part in path):
                raise SQLRejected("Reading files or URLs from SQL is not allowed. Query the loaded tables.")
            key = tuple(part.lower() for part in path)
            if allowed is not None and key not in allowed and not (len(key) == 1 and key[0] in ctes):
                raise SQLRejected(f"Unknown table {'.'.join(path)}. Loaded tables: {', '.join(sorted(tables)) or 'none'}.")
        elif str(node.get("function_name", "")).lower() in _SCALAR_BLOCKED:
            raise SQLRejected(f"The function {node['function_name']}() is not allowed.")
    return cleaned


class DataStore:
    def __init__(self) -> None:
        self.con = duckdb.connect(database=":memory:")
        for statement in _LOCK:
            self.con.execute(statement)
        self.locked = True  # False only when an attached database cannot be read without external access
        self.tables: dict[str, TableInfo] = {}
        self._attached: list[tuple[str, str, str]] = []  # (url, alias, options)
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
            frame = _read_csv(path)
        else:  # an uploaded file object
            source = Path(str(getattr(path_or_file, "name", "") or "upload.csv")).name
            table = safe_identifier(name or source)
            with tempfile.TemporaryDirectory(prefix="analyst_upload_") as folder:
                path = Path(folder) / "upload.csv"
                path.write_bytes(path_or_file.read())
                frame = _read_csv(path)
        with self._lock:
            self.con.register("_incoming", frame)
            self.con.execute(f'CREATE OR REPLACE TABLE "{table}" AS SELECT * FROM _incoming')
            self.con.unregister("_incoming")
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
        if options.startswith(("READ_ONLY", "TYPE sqlite")) and not os.path.isfile(url):
            raise FileNotFoundError(f"No database file at {url}.")
        if alias in {"main", "memory", "system", "temp"} or any(alias == used for _, used, _ in self._attached):
            raise ValueError(f"The name {alias!r} is taken. Choose another short name.")
        with self._lock:
            self._reconnect([*self._attached, (url, alias, options)])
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

    def _reconnect(self, attachments: list[tuple[str, str, str]]) -> None:
        """Open a new connection with these databases attached, copy the loaded tables, then lock it.

        A locked connection cannot attach anything, so attaching means starting over. DuckDB and SQLite
        files stay readable after the lock. If a driver needs external access for every query, the
        connection stays unlocked and the check on the parsed query is the only guard.
        """

        def attempt(lock: bool) -> duckdb.DuckDBPyConnection:
            con = duckdb.connect(database=":memory:")
            try:
                for url, alias, options in attachments:
                    con.execute("ATTACH '{}' AS {} ({})".format(url.replace("'", "''"), alias, options))
                for name in (t for t in self.tables if "." not in t):
                    con.register("_incoming", _arrow(self.con.sql(f"SELECT * FROM {quote_table(name)}")))
                    con.execute(f"CREATE TABLE {quote_table(name)} AS SELECT * FROM _incoming")
                    con.unregister("_incoming")
                if lock:
                    for statement in _LOCK:
                        con.execute(statement)
                    for _, alias, _ in attachments:  # can every attached database still be read?
                        found = con.execute(
                            "SELECT table_schema, table_name FROM information_schema.tables WHERE table_catalog = ? LIMIT 1", [alias]
                        ).fetchall()
                        if found:
                            con.execute(f"SELECT * FROM {quote_table('.'.join((alias, *found[0])))} LIMIT 1").fetchall()
            except Exception:
                con.close()
                raise
            return con

        try:
            con, locked = attempt(lock=True), True
        except duckdb.PermissionException:
            con, locked = attempt(lock=False), False
        self.con.close()
        self.con, self.locked, self._attached = con, locked, attachments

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
            [(rows,)] = self.con.execute(f"SELECT count(*) FROM {ref}").fetchall()
        return TableInfo(name, source, int(rows), columns, description, column_descriptions)

    # ------------------------------------------------------------------ querying

    def run_sql(self, sql: str, max_rows: int = 10_000, timeout_s: float = 30.0) -> QueryResult:
        query = validate_sql(sql, self.tables)
        timer = threading.Timer(timeout_s, self.con.interrupt)
        with self._lock:
            timer.start()
            try:
                frame = self.con.execute(f"SELECT * FROM ({query}\n) AS q LIMIT {max_rows + 1}").fetch_df()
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


def _arrow(relation: duckdb.DuckDBPyRelation) -> pa.Table:
    """The rows as an Arrow table, which keeps DuckDB's types (the method was renamed in DuckDB 1.4)."""
    return relation.to_arrow_table() if hasattr(relation, "to_arrow_table") else relation.fetch_arrow_table()


def _read_csv(path: Path) -> pa.Table:
    """Read a CSV with DuckDB's sniffer on a connection of its own; the query connection has no file access."""
    with duckdb.connect() as con:
        return _arrow(con.read_csv(str(path)))


def quote_table(name: str) -> str:
    """Quote a possibly qualified table name: db.schema.table -> "db"."schema"."table"."""
    return ".".join(f'"{part}"' for part in name.split("."))
