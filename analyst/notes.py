"""What a query result does not say by itself: a filter value that is not in the data, a year that is not complete.

A rule in a long prompt is easy to miss by the time the answer is written. These notes are worked out in code
from the query and its result, and travel with the result, where the model reads them last.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import pandas as pd

from .data import DataStore, _nodes, _parse, _table_path, quote_table

MAX_VALUES = 40  # values listed when a filter matches nothing
FEW_ROWS = 5  # a result this short is about the values in it; a longer one is an overview


@dataclass(frozen=True)
class Note:
    """From the semantic model: say `text` when a query on `tables` is about one of `values` in `column`."""

    text: str
    tables: tuple[str, ...]
    column: str
    values: tuple[str, ...]


def _column(node: object) -> str | None:
    if isinstance(node, dict) and node.get("type") == "COLUMN_REF":
        return str(node["column_names"][-1]).lower()
    return None


def _constant(node: object) -> str | None:
    if not isinstance(node, dict) or node.get("type") != "VALUE_CONSTANT":
        return None
    literal = node.get("literal") or node.get("value") or {}  # DuckDB 1.x writes `value`, 2.x `literal`
    if literal.get("is_null"):
        return None
    value = literal.get("text", literal.get("value"))
    return None if value is None else str(value)


def filters(sql: str) -> tuple[set[str], list[tuple[str, str]]]:
    """The tables a query reads, and every column = value (or column IN (...)) in it."""
    tables, found = set(), []
    for node in _nodes(_parse(sql)):
        kind = node.get("type")
        if kind == "BASE_TABLE":
            tables.add(".".join(part.lower() for part in _table_path(node)).removeprefix("main."))
        elif kind == "COMPARE_EQUAL":
            for a, b in ((node.get("left"), node.get("right")), (node.get("right"), node.get("left"))):
                if (column := _column(a)) and (value := _constant(b)) is not None:
                    found.append((column, value))
        elif kind == "COMPARE_IN":
            first, *rest = node.get("children") or [None]
            if column := _column(first):
                found += [(column, value) for item in rest if (value := _constant(item)) is not None]
    return tables, found


def _missing(store: DataStore, tables: set[str], wanted: Iterable[tuple[str, str]]) -> list[str]:
    """Filter values that occur in none of the query's tables that have the column."""
    notes = []
    for column, value in dict.fromkeys(wanted):
        holders = [t for name, t in store.tables.items() if name.lower() in tables and column in {c.lower() for c, _ in t.columns}]
        if not holders:
            continue  # a column the query made itself
        present: list[str] = []
        complete = True
        for table in holders:
            ref = '"' + column.replace('"', '""') + '"'
            rows = store.run_sql(f"SELECT DISTINCT CAST({ref} AS VARCHAR) AS v FROM {quote_table(table.name)} WHERE {ref} IS NOT NULL ORDER BY 1", max_rows=5_000)
            present += [str(v) for v in rows.frame["v"]]
            complete = complete and not rows.truncated
        if _same(value, present) or not complete:  # too many values to be sure that it is missing
            continue
        values = sorted(set(present))
        listed = ", ".join(values) if len(values) <= MAX_VALUES else f"{values[0]} to {values[-1]} ({len(values):,} different values)"
        notes.append(f"{column} = '{value}' does not occur in {', '.join(t.name for t in holders)}. Values that do: {listed}. "
                     "Fix the spelling if it is one of these; otherwise tell the user that the data does not contain it, and do not fill in a number.")
    return notes


def _same(value: str, present: list[str]) -> bool:
    if value in present:
        return True
    try:  # 2025 and 2025.0, or a date written as a timestamp
        number = float(value)
    except ValueError:
        return any(p.startswith(f"{value} ") for p in present)
    for p in present:
        try:
            if float(p) == number:
                return True
        except ValueError:
            continue
    return False


def notes_for(store: DataStore, sql: str, frame: pd.DataFrame, known: Iterable[Note] = ()) -> list[str]:
    tables, wanted = filters(sql)
    notes = _missing(store, tables, wanted)
    seen = {column: {v for c, v in wanted if c == column} for column, _ in wanted}
    if len(frame) <= FEW_ROWS:
        for column in frame.columns:
            seen.setdefault(str(column).lower(), set()).update(str(v) for v in frame[column])
    for note in known:
        if tables & set(note.tables) and any(_same(value, sorted(seen.get(note.column, ()))) for value in note.values):
            notes.append(note.text)
    return notes
