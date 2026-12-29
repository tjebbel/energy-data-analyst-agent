"""Command line interface.

    analyst tables
    analyst ask "Which five zones had the highest battery revenue in 2025?"
    analyst ask "Average sales per region?" --csv sales.csv --no-demo
    analyst ask "Top customers by revenue" --db shop.sqlite --report top_customers.html
    analyst draft-model --csv sales.csv --out my_model.yaml
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from .agent import AnalystAgent
from .data import DataStore
from .draft import draft_model
from .llm import LLMConfigError, get_llm
from .report import build as build_report
from .semantic import SemanticModel
from .tools import AnalysisSession


def _add_data_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--csv", action="append", default=[], help="CSV file to load (repeatable)")
    parser.add_argument("--db", help="Database to attach read-only: .sqlite/.duckdb path or postgresql:// URL")
    parser.add_argument("--no-demo", action="store_true", help="Do not load the demo energy tables")


def _build_store(args: argparse.Namespace) -> DataStore:
    store = DataStore()
    if not args.no_demo:
        store.load_demo()
    for path in args.csv:
        store.add_csv(path)
    if args.db:
        store.attach_database(args.db)
    return store


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    parser = argparse.ArgumentParser(prog="analyst", description="AI data analyst agent")
    commands = parser.add_subparsers(dest="command", required=True)
    tables = commands.add_parser("tables", help="List the loaded tables")
    _add_data_args(tables)
    ask = commands.add_parser("ask", help="Ask a question in plain language")
    ask.add_argument("question")
    ask.add_argument("--charts", default="charts", help="Folder for chart HTML files (default: charts)")
    ask.add_argument("--report", help="Save the answer, charts and calculations as one HTML file")
    ask.add_argument("--semantic", help="Semantic model YAML for your own data (the demo data has one built in)")
    ask.add_argument("--no-semantic", action="store_true", help="Answer from the schema alone")
    _add_data_args(ask)
    draft = commands.add_parser("draft-model", help="Draft a semantic model for your own data (no LLM needed)")
    draft.add_argument("--csv", action="append", default=[], help="CSV file to load (repeatable)")
    draft.add_argument("--db", help="Database to attach read-only")
    draft.add_argument("--name", default="My data")
    draft.add_argument("--out", help="File to write; without it the draft is printed")
    evaluate = commands.add_parser("eval", help="Score the agent on the verified queries (needs an LLM)")
    evaluate.add_argument("--configs", default="schema,semantic,semantic+examples",
                          help="Comma-separated: schema, semantic, semantic+examples")
    evaluate.add_argument("--questions", choices=("verified", "hard"), default="verified",
                          help="verified: the queries of the semantic model; hard: unanswerable, misleading and multi-step questions")
    evaluate.add_argument("--limit", type=int, help="Only the first N questions")
    evaluate.add_argument("--out", default="eval", help="Folder for results.md and results.json")
    args = parser.parse_args(argv)

    if args.command == "eval":
        from .evaluate import main as eval_main

        return eval_main(args.configs.split(","), args.limit, Path(args.out), args.questions)

    if args.command == "draft-model":
        if not args.csv and not args.db:
            parser.error("give --csv or --db: the demo data already has a semantic model")
        args.no_demo = True
        text = draft_model(_build_store(args), args.name)
        if args.out:
            if Path(args.out).exists():
                print(f"{args.out} exists already; choose another name so your edits are not lost.", file=sys.stderr)
                return 1
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"Draft written to {args.out}: {text.count('CHECK')} points to check.")
        else:
            print(text)
        return 0

    store = _build_store(args)
    if args.command == "tables":
        print(store.schema_prompt(sample_rows=0))
        return 0

    try:
        llm = get_llm()
    except LLMConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    session = AnalysisSession(store)
    if args.no_semantic:
        semantic = None
    elif args.semantic:
        semantic = SemanticModel.load(args.semantic)
    else:  # the demo data ships with a semantic model; your own data needs --semantic
        semantic = None if args.no_demo else SemanticModel.load()
    agent = AnalystAgent(llm, session, semantic=semantic)

    def on_event(kind: str, payload) -> None:
        if kind == "tool_start":
            note = payload.arguments.get("purpose") or payload.arguments.get("title", "")
            print(f"-> {payload.name}: {note}", file=sys.stderr)
        elif kind == "tool_end" and not payload.ok:
            print(f"   failed: {payload.output.splitlines()[0][:160]}", file=sys.stderr)
        elif kind == "number_check":
            print(f"   checking numbers: {', '.join(payload)}", file=sys.stderr)

    result = agent.ask(args.question, on_event)
    print()
    print(result.answer)
    if result.chart_ids:
        folder = Path(args.charts)
        folder.mkdir(parents=True, exist_ok=True)
        for cid in result.chart_ids:
            path = folder / f"{cid}.html"
            session.charts[cid].write_html(path, include_plotlyjs="cdn")
            print(f"\nChart {cid}: {path}")
    if args.report:
        Path(args.report).write_text(build_report([(args.question, result)], session, llm.model), encoding="utf-8")
        print(f"\nReport: {args.report}")
    if result.unverified:
        print(f"\nNot found in any tool result: {', '.join(result.unverified)}", file=sys.stderr)
    print(f"\n{len(result.steps)} steps, {result.input_tokens + result.output_tokens:,} tokens", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
