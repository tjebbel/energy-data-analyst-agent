"""Save an analysis as one HTML file: question, answer, charts, and every query and calculation behind it.

The file is for someone who did not run the app. It opens in any browser, also without a connection, and
shows how each number was made, so a reader can check it. All text is escaped: the answer comes from a
model and the data from a file, and neither may put code on the page.
"""
from __future__ import annotations

import html
import re
from datetime import datetime

import pandas as pd

from .agent import AgentResult
from .tools import AnalysisSession

ROWS_SHOWN = 20

_STYLE = """
:root{--ink:#1d2523;--mute:#5d6964;--line:#dcd8cd;--bg:#fbfaf6;--acc:#b45f16}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 system-ui,sans-serif}
main{max-width:900px;margin:0 auto;padding:32px 20px 60px}h1{font-size:1.6rem;margin:0 0 4px}h2{font-size:1.25rem;margin:36px 0 8px}
.meta,footer{color:var(--mute);font-size:.88rem}.warn{border-left:4px solid var(--acc);background:#fff6e6;padding:8px 14px}
table{border-collapse:collapse;font-size:.88rem;margin:10px 0}th,td{border-bottom:1px solid var(--line);padding:4px 14px 4px 0;text-align:left}
td{font-variant-numeric:tabular-nums}.scroll{overflow-x:auto}pre{background:#f1eee4;padding:12px 14px;overflow-x:auto;font-size:.84rem;border-radius:4px}
code{font-size:.9em}details{border:1px solid var(--line);border-radius:4px;padding:8px 14px;margin:10px 0;background:#fff}summary{cursor:pointer}
"""


def _inline(text: str) -> str:
    """Escape first, then allow bold, italics and code."""
    text = html.escape(text, quote=False)
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    return re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*(?![\w*])", r"<em>\1</em>", text)


def _cells(row: str) -> list[str]:
    """The cells of a table row; an escaped pipe belongs to the text."""
    return [cell.replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", row))]


def markdown(text: str) -> str:
    """The Markdown that answers use: paragraphs, headings, lists and tables. No links, images or raw HTML."""
    out: list[str] = []
    kind = ""  # the open list: "ul", "ol" or ""
    lines = text.strip().splitlines()
    i = 0

    def close() -> None:
        nonlocal kind
        if kind:
            out.append(f"</{kind}>")
            kind = ""

    while i < len(lines):
        line = lines[i].strip()
        item = re.match(r"(?:([-*•])|\d+[.)])\s+(.*)", line)
        if line.startswith("|") and i + 1 < len(lines) and re.fullmatch(r"\|?[\s:|-]+\|?", lines[i + 1].strip()) and "-" in lines[i + 1]:
            close()
            rows = [line]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(lines[i].strip())
                i += 1
            cells = [[_inline(c.strip()) for c in _cells(row)] for row in rows]
            head = "".join(f"<th>{c}</th>" for c in cells[0])
            body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in cells[1:])
            out.append(f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>')
            continue
        if item:
            wanted = "ul" if item.group(1) else "ol"
            if kind != wanted:
                close()
                out.append(f"<{wanted}>")
                kind = wanted
            out.append(f"<li>{_inline(item.group(2))}</li>")
        elif heading := re.match(r"(#{1,6})\s+(.*)", line):
            close()
            out.append(f"<h3>{_inline(heading.group(2))}</h3>")
        elif line:
            close()
            out.append(f"<p>{_inline(line)}</p>")
        i += 1
    close()
    return "\n".join(out)


def _value(v: float) -> str:
    """Precise enough to check the answer against: six digits, or two decimals from a thousand up."""
    if abs(v) < 1000:
        return f"{v:,.6g}"
    text = f"{v:,.2f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _table(frame: pd.DataFrame) -> str:
    note = f"<p class='meta'>First {ROWS_SHOWN} of {len(frame):,} rows.</p>" if len(frame) > ROWS_SHOWN else ""
    shown = frame.head(ROWS_SHOWN).to_html(index=False, border=0, escape=True, float_format=_value)
    return f'<div class="scroll">{shown}</div>{note}'


def build(turns: list[tuple[str, AgentResult]], session: AnalysisSession, model: str, created: datetime | None = None) -> str:
    """The report as a complete HTML page."""
    created = created or datetime.now()
    title = turns[0][0] if len(turns) == 1 else f"Analysis: {len(turns)} questions"
    parts, scripted = [], False
    for number, (question, result) in enumerate(turns, 1):
        if len(turns) > 1:
            parts.append(f"<h2>{number}. {html.escape(question)}</h2>")
        parts.append(markdown(result.answer))
        if result.unverified:
            parts.append(f'<p class="warn">Not found in any calculation below, so check before use: {html.escape(", ".join(result.unverified))}.</p>')
        for chart in result.chart_ids:
            parts.append(session.charts[chart].to_html(full_html=False, include_plotlyjs=not scripted, div_id=f"chart-{chart}"))
            scripted = True
        steps = []
        for index, step in enumerate((s for s in result.steps if s.ok and s.tool not in ("describe_table", "make_chart")), 1):
            language = "SQL" if step.tool == "query_database" else "Python"
            outcome = _table(session.results[step.result_id].frame) if step.result_id else f"<pre>{html.escape(step.output[:4000])}</pre>"
            label = f" (result {step.result_id})" if step.result_id else ""
            steps.append(f"<p><strong>{index}. {html.escape(step.purpose or language)}</strong>{label}</p><pre><code>{html.escape(step.code)}</code></pre>{outcome}")
        if steps:
            parts.append(f"<details><summary>How these numbers were made: {len(steps)} calculation{'' if len(steps) == 1 else 's'}</summary>{''.join(steps)}</details>")
    sources = "".join(
        f"<li><strong>{html.escape(info.name)}</strong>: {info.rows:,} rows, {html.escape(info.source)}. {html.escape(info.description)}</li>"
        for info in session.store.tables.values()
        if any(re.search(rf"\b{re.escape(info.name)}\b", step.code, re.IGNORECASE) for _, result in turns for step in result.steps)
    )
    used = f"<h2>Data used</h2><ul>{sources}</ul>" if sources else ""
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{_STYLE}</style></head><body><main><h1>{html.escape(title)}</h1>"
        f'<p class="meta">{created:%d %B %Y}. Written by a language model ({html.escape(model)}) from the calculations shown below.</p>'
        f"{''.join(parts)}{used}"
        "<footer><p>Every number should appear in one of the calculations. The explanation around the numbers has not been checked by a person.</p></footer>"
        "</main></body></html>"
    )
