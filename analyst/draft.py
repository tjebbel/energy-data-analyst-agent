"""Draft a semantic model for your own data, for a person to finish.

A semantic model tells the agent what columns mean and how to use them. Writing one from nothing is the
step people skip, so this looks at the data and writes down what can be measured: which columns add up and
which are averages, date ranges and an unfinished last year, empty values, codes that link tables. What it
cannot know, such as what a column means to the business, is marked CHECK. No model is involved.

    analyst draft-model --csv sales.csv --csv customers.csv --out my_model.yaml
    analyst ask "Revenue per region?" --csv sales.csv --csv customers.csv --no-demo --semantic my_model.yaml

Example queries go under `draft_queries` with their result as a comment. The agent ignores them until a person
has checked one and moved it to `verified_queries`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache

import duckdb
import yaml

from .data import DataStore, TableInfo, quote_table

_NUMERIC = re.compile(r"^(TINYINT|SMALLINT|INTEGER|BIGINT|HUGEINT|U\w*INT\w*|FLOAT|DOUBLE|DECIMAL.*)$", re.IGNORECASE)
_DATE = re.compile(r"^(DATE|TIMESTAMP.*)$", re.IGNORECASE)
# Whole words: "rate" is also in "generated", and "age" in "usage". The second line is for names without separators: unitprice.
_AVERAGE = re.compile(
    r"^(rates?|ratios?|shares?|pct|percent|percentage|prices?|avg|average|mean|median|index|scores?|margins?|per|temperatures?|age)$"
    r"|(ratio|pct|percent|percentage|price|margin|temperature)$"
)
_ID = re.compile(r"(^id$|_id$|^id_|code$|number$|_nr$|zip|postcode|phone|^year$|^month$|^week$|^day$|^quarter$)", re.IGNORECASE)
_FLAG = re.compile(r"^(is|has)_|_flag$", re.IGNORECASE)


@dataclass
class Draft:
    rules: list[str] = field(default_factory=list)
    metrics: list[dict] = field(default_factory=list)
    queries: list[tuple[dict, str]] = field(default_factory=list)  # (query, result as text)


def _is_average(column: str) -> bool:
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", column)  # UnitPrice -> Unit Price
    return any(_AVERAGE.search(word) for word in re.split(r"[\W_\d]+", words.lower()) if word)


@lru_cache(maxsize=1)
def _keywords() -> frozenset[str]:
    """Words that mean something in SQL, such as order and group: as a name they need quotes."""
    with duckdb.connect() as con:
        return frozenset(w for (w,) in con.execute("SELECT keyword_name FROM duckdb_keywords() WHERE keyword_category <> 'unreserved'").fetchall())


def _quoted(column: str) -> str:
    plain = re.fullmatch(r"[a-z_][a-z0-9_]*", column) and column not in _keywords()
    return column if plain else '"' + column.replace('"', '""') + '"'


def _one(store: DataStore, sql: str) -> dict:
    return store.run_sql(sql, max_rows=1).frame.iloc[0].to_dict()


def _words(name: str) -> str:
    return re.sub(r"[_\W]+", " ", name).strip()


def _table(store: DataStore, info: TableInfo, draft: Draft) -> None:
    plain = all(_quoted(part) == part for part in info.name.split("."))
    table = info.name if plain else quote_table(info.name)
    dates, groups, sums, averages = [], [], [], []
    if info.rows == 0:
        draft.rules.append(f"{info.name} is empty.")
        return
    for column, dtype in info.columns:
        name = _quoted(column)
        numeric = bool(_NUMERIC.match(dtype))
        extra = f", min({name}) AS low, max({name}) AS high" if numeric or _DATE.match(dtype) else ""
        facts = _one(store, f"SELECT count({name}) AS filled, count(DISTINCT {name}) AS kinds{extra} FROM {table}")
        filled, kinds = int(facts["filled"]), int(facts["kinds"])
        if filled < info.rows * 0.95:
            draft.rules.append(f"{info.name}.{column} is empty in {1 - filled / info.rows:.0%} of the rows; say so when it matters.")
        if filled == 0 or kinds <= 1:
            continue
        if _DATE.match(dtype):
            dates.append((column, facts["low"], facts["high"]))
        elif _ID.search(column) or _FLAG.search(column) or (numeric and kinds <= 2):
            continue
        elif numeric and not (kinds == info.rows and "INT" in dtype.upper() and int(facts["high"]) - int(facts["low"]) == kinds - 1):
            low, high = float(facts["low"]), float(facts["high"])
            is_average = _is_average(column)
            (averages if is_average else sums).append(column)
            unit = "ratio (show as %)" if is_average and 0 <= low and high <= 1.5 else "CHECK: unit"
            draft.metrics.append({
                "name": re.sub(r"\W+", "_", f"{'average' if is_average else 'total'}_{column}".lower()),
                "table": info.name,
                "expr": f"{'avg' if is_average else 'sum'}({name})",
                "unit": unit,
                "description": f"CHECK: what {_words(column)} means. Values run from {low:,.4g} to {high:,.4g}."
                               + (" An average over rows; CHECK whether it should be weighted." if is_average else ""),
                "synonyms": [_words(column)],
            })
            if low < 0 and not is_average:
                draft.rules.append(f"{info.name}.{column} has negative values (lowest {low:,.4g}). CHECK whether these are refunds, corrections or errors.")
        elif not numeric and 2 <= kinds <= 30:
            groups.append(column)
    for column, low, high in dates:
        start, end = str(low)[:10], str(high)[:10]
        text = f"{info.name}.{column} runs from {start} to {end}."
        if not end.endswith("12-31"):
            text += f" {end[:4]} is not a complete year: leave it out of comparisons between years, or say so."
        draft.rules.append(text)
    count = {"name": f"{info.name}_rows".replace(".", "_"), "question": f"How many rows does {info.name} have?", "sql": f"SELECT count(*) AS n FROM {table}"}
    queries = [count]
    value, function = (sums[0], "sum") if sums else (averages[0], "avg") if averages else ("", "")
    if value and groups:
        queries.append({
            "name": re.sub(r"\W+", "_", f"{value}_by_{groups[0]}".lower()),
            "question": f"Which {_words(groups[0])} has the highest {'total' if function == 'sum' else 'average'} {_words(value)}?",
            "sql": f"SELECT {_quoted(groups[0])}, {function}({_quoted(value)}) AS value FROM {table} GROUP BY 1 ORDER BY value DESC NULLS LAST LIMIT 5",
        })
    if value and dates:
        queries.append({
            "name": re.sub(r"\W+", "_", f"{value}_by_year".lower()),
            "question": f"How did {'total' if function == 'sum' else 'average'} {_words(value)} develop per year?",
            "sql": f"SELECT year({_quoted(dates[0][0])}) AS year, {function}({_quoted(value)}) AS value FROM {table} GROUP BY 1 ORDER BY 1",
        })
    for query in queries:
        draft.queries.append((query, store.run_sql(query["sql"], max_rows=8).frame.to_csv(index=False, float_format="%.6g").strip()))


def _links(store: DataStore, draft: Draft) -> None:
    """Columns with the same name in two tables whose values overlap: probably how the tables join."""
    tables = list(store.tables.values())
    for i, left in enumerate(tables):
        for right in tables[i + 1:]:
            for column in sorted({c for c, _ in left.columns} & {c for c, _ in right.columns}):
                types = dict(left.columns)[column], dict(right.columns)[column]
                if not (_ID.search(column) or types == ("VARCHAR", "VARCHAR")) or column.lower() in ("year", "month", "week", "day", "quarter"):
                    continue
                name, a, b = _quoted(column), quote_table(left.name), quote_table(right.name)
                found = _one(store, f"SELECT (SELECT count(DISTINCT {name}) FROM {a}) AS a, (SELECT count(DISTINCT {name}) FROM {b}) AS b, "
                                    f"(SELECT count(*) FROM (SELECT DISTINCT CAST({name} AS VARCHAR) FROM {a} INTERSECT SELECT DISTINCT CAST({name} AS VARCHAR) FROM {b})) AS both")
                smaller = min(int(found["a"]), int(found["b"]))
                if smaller > 1 and int(found["both"]) >= smaller * 0.5:
                    draft.rules.append(f"{left.name} and {right.name} share {column}: {int(found['both'])} of {smaller} values match. CHECK that this is the way to join them.")


def draft_model(store: DataStore, name: str = "My data") -> str:
    """The draft as YAML text, ready to edit."""
    draft = Draft()
    for info in store.tables.values():
        _table(store, info, draft)
    _links(store, draft)

    def dump(value: object) -> str:
        return yaml.safe_dump(value, sort_keys=False, allow_unicode=True, width=150)

    lines = [
        "# Draft semantic model, made by `analyst draft-model` from the data alone.",
        "# Go through every CHECK, delete what is wrong, and add the rules only you know (definitions, exceptions).",
        "",
        dump({"name": name, "description": "CHECK: one or two sentences on what this data is and where it comes from."}),
        dump({"rules": draft.rules or ["CHECK: add a rule, or remove this line."]}),
        dump({"metrics": draft.metrics}),
        "# Queries to check. The agent does not use them yet: compare the result with what you know, and when it is",
        "# right, move the query to verified_queries. Checked queries are its worked examples.",
        "verified_queries: []",
        "",
        "draft_queries:",
    ]
    for query, result in draft.queries:
        block = yaml.safe_dump([query], sort_keys=False, allow_unicode=True, width=10_000).rstrip().splitlines()
        lines += [f"  {line}" for line in block] + ["    # result:"] + [f"    #   {row}" for row in result.splitlines()]
    return "\n".join(lines) + "\n"
