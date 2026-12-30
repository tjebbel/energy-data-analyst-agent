"""The agent's tools and the session state they share.

Results never travel through the model in full: a query stores its DataFrame as ``r1``,
``r2``... and the model sees a preview. Python code and charts refer to those ids.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from .charts import KINDS, make_chart
from .data import DataStore, quote_table
from .llm import Tool, ToolCall
from .notes import Note, notes_for
from .sandbox import run_python

PREVIEW_ROWS = 25


@dataclass
class Step:
    tool: str
    purpose: str
    code: str  # SQL, Python, or the chart spec as JSON
    output: str  # what the model saw
    ok: bool
    result_id: str | None = None
    chart_id: str | None = None


@dataclass
class StoredResult:
    id: str
    frame: pd.DataFrame
    description: str


TOOLS = [
    Tool(
        name="query_database",
        description=(
            "Run one read-only DuckDB SELECT query on the loaded tables. The result is stored "
            "under a new id (r1, r2, ...) and you get a preview plus summary statistics."
        ),
        parameters={
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "One DuckDB SELECT statement."},
                "purpose": {"type": "string", "description": "Short note on what this query is for."},
            },
            "required": ["sql", "purpose"],
        },
    ),
    Tool(
        name="run_python",
        description=(
            "Run Python (pandas as pd, numpy as np, scipy available) for statistics, regressions, "
            "rankings and arithmetic. Inputs are loaded as results['r1'] etc.; table names can be "
            "given too and are loaded in full. Assign a DataFrame or value to `result`, or print."
        ),
        parameters={
            "type": "object",
            "properties": {
                "code": {"type": "string", "description": "Python code to run."},
                "inputs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Result ids (r1) or table names to load into `results`.",
                },
                "purpose": {"type": "string", "description": "Short note on what this code does."},
            },
            "required": ["code", "inputs", "purpose"],
        },
    ),
    Tool(
        name="make_chart",
        description="Draw a chart from a stored result for the user.",
        parameters={
            "type": "object",
            "properties": {
                "result_id": {"type": "string", "description": "The result to plot, e.g. r2."},
                "kind": {"type": "string", "enum": list(KINDS)},
                "x": {"type": "string", "description": "Column on the x axis."},
                "y": {"type": "array", "items": {"type": "string"}, "description": "One or more y columns."},
                "color": {"type": "string", "description": "Optional column that splits the data into series."},
                "title": {"type": "string"},
                "subtitle": {"type": "string", "description": "Unit, period and source table."},
                "highlight": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Categories to draw in orange, e.g. ['Netherlands'].",
                },
            },
            "required": ["result_id", "kind", "x", "title", "subtitle"],
        },
    ),
    Tool(
        name="describe_table",
        description="Show the columns, types and ten sample rows of one table.",
        parameters={
            "type": "object",
            "properties": {"table": {"type": "string"}},
            "required": ["table"],
        },
    ),
]


def preview(frame: pd.DataFrame, rows: int = PREVIEW_ROWS) -> str:
    lines = [
        f"{len(frame):,} rows x {frame.shape[1]} columns.",
        "Columns: " + ", ".join(f"{c} ({t})" for c, t in frame.dtypes.astype(str).items()),
        f"First {min(rows, len(frame))} rows (CSV):",
        frame.head(rows).to_csv(index=False, float_format="%.6g").strip(),
    ]
    numeric = frame.select_dtypes("number")
    if len(frame) > rows and not numeric.empty:
        stats = numeric.agg(["count", "mean", "min", "max"]).T
        lines += ["Summary of numeric columns:", stats.to_csv(float_format="%.6g").strip()]
    return "\n".join(lines)


class AnalysisSession:
    def __init__(self, store: DataStore, sql_timeout_s: float = 30, python_timeout_s: float = 30):
        self.store = store
        self.sql_timeout_s = sql_timeout_s
        self.python_timeout_s = python_timeout_s
        self.notes: tuple[Note, ...] = ()  # set by the agent from the semantic model
        self.results: dict[str, StoredResult] = {}
        self.charts: dict[str, go.Figure] = {}
        self.steps: list[Step] = []

    # ------------------------------------------------------------------ public

    def tools(self) -> list[Tool]:
        return TOOLS

    def results_overview(self) -> str:
        if not self.results:
            return "None yet."
        return "\n".join(
            f"- {r.id}: {r.description} ({len(r.frame):,} rows; columns {', '.join(map(str, r.frame.columns))})"
            for r in self.results.values()
        )

    def execute(self, call: ToolCall) -> str:
        handlers = {
            "query_database": self._query_database,
            "run_python": self._run_python,
            "make_chart": self._make_chart,
            "describe_table": self._describe_table,
        }
        handler = handlers.get(call.name)
        if handler is None:
            return self._log(call.name, "", json.dumps(call.arguments), f"Error: unknown tool {call.name}.", False)
        try:
            return handler(call.arguments)
        except Exception as exc:  # report every failure back to the model so it can fix it
            code = call.arguments.get("sql") or call.arguments.get("code") or json.dumps(call.arguments)
            return self._log(call.name, call.arguments.get("purpose", ""), code, f"Error: {exc}", False)

    # ------------------------------------------------------------------ tools

    def _query_database(self, args: dict[str, Any]) -> str:
        sql = args["sql"]
        outcome = self.store.run_sql(sql, timeout_s=self.sql_timeout_s)
        rid = self._store(outcome.frame, args.get("purpose", "query result"))
        note = " Only the first 10,000 rows were kept." if outcome.truncated else ""
        output = f"Result {rid}: {preview(outcome.frame)}{note}"
        try:
            remarks = notes_for(self.store, sql, outcome.frame, self.notes)
        except Exception:  # a note is an extra: never lose a good result over it
            remarks = []
        if remarks:
            output += "\nImportant for your answer:\n" + "\n".join(f"- {remark}" for remark in remarks)
        return self._log("query_database", args.get("purpose", ""), sql, output, True, result_id=rid)

    def _run_python(self, args: dict[str, Any]) -> str:
        code = args["code"]
        inputs: dict[str, pd.DataFrame] = {}
        for name in args.get("inputs") or []:
            if name in self.results:
                inputs[name] = self.results[name].frame
            elif name in self.store.tables:
                inputs[name] = self.store.run_sql(f"SELECT * FROM {quote_table(name)}", max_rows=500_000).frame
            else:
                raise KeyError(f"Unknown input {name!r}. Use a result id ({', '.join(self.results) or 'none yet'}) or a table name.")
        outcome = run_python(code, inputs, timeout_s=self.python_timeout_s)
        if not outcome.ok:
            output = f"Error:\n{outcome.error}\nPrinted before the error:\n{outcome.stdout}".strip()
            return self._log("run_python", args.get("purpose", ""), code, output, False)
        parts = []
        if outcome.stdout:
            parts.append(f"Printed:\n{outcome.stdout.strip()}")
        rid = None
        if outcome.frame is not None:
            rid = self._store(outcome.frame, args.get("purpose", "python result"))
            parts.append(f"Result {rid}: {preview(outcome.frame)}")
        elif outcome.value is not None:
            parts.append(f"result = {outcome.value}")
        output = "\n".join(parts) or "The code ran but printed nothing and set no `result`."
        return self._log("run_python", args.get("purpose", ""), code, output, True, result_id=rid)

    def _make_chart(self, args: dict[str, Any]) -> str:
        rid = args["result_id"]
        if rid not in self.results:
            raise KeyError(f"Unknown result id {rid!r}. Available: {', '.join(self.results) or 'none'}.")
        fig = make_chart(
            self.results[rid].frame,
            kind=args["kind"],
            x=args["x"],
            y=args.get("y"),
            color=args.get("color") or None,
            title=args.get("title", ""),
            subtitle=args.get("subtitle", ""),
            highlight=args.get("highlight"),
        )
        cid = f"c{len(self.charts) + 1}"
        self.charts[cid] = fig
        output = f"Chart {cid} drawn from {rid}: {args.get('title', '')}. The user can see it."
        return self._log("make_chart", args.get("title", ""), json.dumps(args, indent=2), output, True, chart_id=cid)

    def _describe_table(self, args: dict[str, Any]) -> str:
        table = args["table"]
        if table not in self.store.tables:
            raise KeyError(f"Unknown table {table!r}. Tables: {', '.join(self.store.tables)}.")
        info = self.store.tables[table]
        sample = self.store.sample(table, 10).to_csv(index=False, float_format="%.6g").strip()
        columns = "\n".join(f"- {c} ({t}) {info.column_descriptions.get(c, '')}".rstrip() for c, t in info.columns)
        output = f"{table}: {info.rows:,} rows.\n{info.description}\n{columns}\nSample:\n{sample}"
        return self._log("describe_table", table, table, output, True)

    # ------------------------------------------------------------------ helpers

    def _store(self, frame: pd.DataFrame, description: str) -> str:
        rid = f"r{len(self.results) + 1}"
        self.results[rid] = StoredResult(rid, frame, description)
        return rid

    def _log(self, tool, purpose, code, output, ok, result_id=None, chart_id=None) -> str:
        self.steps.append(Step(tool, purpose, code, output, ok, result_id, chart_id))
        return output
