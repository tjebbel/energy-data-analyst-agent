"""Evaluate the agent on the verified queries: is the answer right, and what did it cost?

Each verified query has a question and SQL a person checked. The harness runs the SQL to get the
expected values, asks the agent the question, and checks that the answer states those values
(numbers within the precision the answer shows; ratios also accepted as percentages) and names the
expected zones or countries. Execution-based checking, like Cortex Analyst's evaluations: the
agent may take any route, as long as it lands on the verified result.

Three configurations show what the semantic layer is worth:
  schema              the agent sees table and column descriptions only
  semantic            plus metric definitions and rules
  semantic+examples   plus the three most similar verified queries, with the question under
                      test left out (leave-one-out), so the agent cannot copy its own answer

A second set, --questions hard, holds questions the data cannot answer, questions with a hidden catch or
a false premise, and questions that take several steps. There the answer must also say the right caveat.

Run: analyst eval  (needs an LLM key, or LLM_PROVIDER=ollama for a free local run).
Cost appears when LLM_PRICE_INPUT_EUR_PER_MTOK and LLM_PRICE_OUTPUT_EUR_PER_MTOK are set.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd
import yaml

from .agent import AnalystAgent
from .data import DataStore
from .llm import LLM, LLMConfigError, get_llm
from .numbers import _mentions
from .semantic import SemanticModel, VerifiedQuery
from .tools import AnalysisSession

HARD_QUESTIONS = Path(__file__).resolve().parents[1] / "data" / "demo" / "hard_questions.yaml"
CONFIGS = ("schema", "semantic", "semantic+examples")
_WORD = re.compile(r"[a-z0-9]+")
_NUMBER_WORDS = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty"
).split()


# ----------------------------------------------------------------------------- scoring


def mentions_number(answer: str, expected: float, percent: bool = False, rel_tol: float = 0.01) -> bool:
    """True if the answer states `expected`, at the precision it chose to show (61k, 61,041, 61.0 thousand).

    Signs are ignored (answers say "fell by 32.6 points"). With percent=True a ratio such as 0.615 may
    also appear as 61.5%."""
    targets = [abs(expected)] + ([abs(expected) * 100] if percent else [])
    # Small counts are often written out: "Seven bidding zones".
    if not percent and expected == int(expected) and 0 <= expected <= 20:
        if _NUMBER_WORDS[int(expected)] in _words(answer):
            return True
    for m in _mentions(answer):
        for target in targets:
            if abs(m.value - target) <= max(m.tolerance, rel_tol * target, 1e-9):
                return True
    return False


def _words(text: str) -> set[str]:
    return set(_WORD.findall(str(text).lower()))


def mentions_name(answer: str, aliases: list[str]) -> bool:
    """True if every word of at least one alias appears in the answer ('Italy (Centre-North)' matches
    'Centre-North Italy')."""
    words = _words(answer)
    return any(_words(alias) and _words(alias) <= words for alias in aliases if str(alias).strip())


@dataclass
class Verdict:
    correct: bool
    missing: list[str] = field(default_factory=list)


def score(answer: str, expected: pd.DataFrame | None, check: dict) -> Verdict:
    """Compare an answer with the verified result according to the query's check spec.

    `expected` is None for questions the data cannot answer: only what the answer says is checked."""
    missing = [f"says /{pattern[:60]}/" for pattern in check.get("says", []) if not re.search(pattern, answer, re.IGNORECASE)]
    if expected is None:
        return Verdict(not missing, missing)
    if expected.empty:
        return Verdict(False, ["verified query returned no rows"])
    first = expected.iloc[0]
    percent = set(check.get("percent", []))
    for column in check.get("numbers", []):
        if not mentions_number(answer, float(first[column]), column in percent):
            missing.append(f"{column}={first[column]:.6g}")
    any_columns = check.get("any_number", [])
    if any_columns and not any(mentions_number(answer, float(first[c]), c in percent) for c in any_columns):
        missing.append("one of " + ", ".join(f"{c}={first[c]:.6g}" for c in any_columns))
    for alias_columns in check.get("names", []):
        for _, row in expected.iterrows():
            aliases = [str(row[c]) for c in alias_columns]
            if not mentions_name(answer, aliases):
                missing.append(f"name {aliases[0]}")
    if check.get("count") and not mentions_number(answer, float(len(expected))):
        missing.append(f"count={len(expected)}")
    return Verdict(not missing, missing)


# ----------------------------------------------------------------------------- running


@dataclass
class CaseResult:
    config: str
    name: str
    question: str
    correct: bool
    missing: list[str]
    answer: str
    steps: int
    tool_errors: int
    input_tokens: int
    output_tokens: int
    seconds: float
    hit_step_limit: bool
    number_check_failed: bool
    error: str = ""


def cost_eur(input_tokens: int, output_tokens: int) -> float | None:
    price_in = os.environ.get("LLM_PRICE_INPUT_EUR_PER_MTOK")
    price_out = os.environ.get("LLM_PRICE_OUTPUT_EUR_PER_MTOK")
    if not price_in or not price_out:
        return None
    return (input_tokens * float(price_in) + output_tokens * float(price_out)) / 1_000_000


def run_case(llm: LLM, store: DataStore, model: SemanticModel, case: VerifiedQuery, config: str) -> CaseResult:
    expected = store.run_sql(case.sql).frame if case.sql else None
    agent = AnalystAgent(
        llm,
        AnalysisSession(store),
        semantic=None if config == "schema" else model,
        examples=3 if config == "semantic+examples" else 0,
        exclude_examples=frozenset({case.name}),
    )
    started = time.perf_counter()
    try:
        result = agent.ask(case.question)
    except Exception as exc:  # an API error counts as a wrong answer, and is reported
        return CaseResult(config, case.name, case.question, False, ["agent error"], "", 0, 0, 0, 0,
                          round(time.perf_counter() - started, 1), False, False, f"{type(exc).__name__}: {exc}")
    verdict = score(result.answer, expected, case.check)
    return CaseResult(
        config=config,
        name=case.name,
        question=case.question,
        correct=verdict.correct,
        missing=verdict.missing,
        answer=result.answer,
        steps=len(result.steps),
        tool_errors=sum(not step.ok for step in result.steps),
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        seconds=round(time.perf_counter() - started, 1),
        hit_step_limit=result.hit_step_limit,
        number_check_failed=bool(result.unverified),
    )


def load_hard_questions(path: Path = HARD_QUESTIONS) -> list[VerifiedQuery]:
    return [VerifiedQuery(q["name"], q["question"].strip(), q.get("sql", "").strip(), q["check"]) for q in yaml.safe_load(path.read_text(encoding="utf-8"))]


def run(
    make_llm: Callable[[], LLM],
    configs: list[str] | tuple[str, ...] = CONFIGS,
    limit: int | None = None,
    model: SemanticModel | None = None,
    progress: Callable[[str], None] = lambda line: None,
    questions: list[VerifiedQuery] | None = None,
) -> list[CaseResult]:
    unknown = set(configs) - set(CONFIGS)
    if unknown:
        raise ValueError(f"unknown configs {sorted(unknown)}; choose from {CONFIGS}")
    model = model or SemanticModel.load()
    store = DataStore()
    store.load_demo()
    cases = questions or model.verified_queries
    cases = cases[:limit] if limit else cases
    llm = make_llm()
    results = []
    for config in configs:
        for case in cases:
            outcome = run_case(llm, store, model, case, config)
            progress(f"{config:18s} {'PASS' if outcome.correct else 'FAIL'}  {case.name}" + (f"  missing {outcome.missing}" if outcome.missing else ""))
            results.append(outcome)
    return results


def summarise(results: list[CaseResult]) -> list[dict]:
    rows = []
    for config in dict.fromkeys(r.config for r in results):
        group = [r for r in results if r.config == config]
        tokens_in, tokens_out = sum(r.input_tokens for r in group), sum(r.output_tokens for r in group)
        cost = cost_eur(tokens_in, tokens_out)
        rows.append({
            "config": config,
            "questions": len(group),
            "accuracy": sum(r.correct for r in group) / len(group),
            "median_steps": statistics.median(r.steps for r in group),
            "tool_error_rate": sum(r.tool_errors for r in group) / max(1, sum(r.steps for r in group)),
            "median_seconds": statistics.median(r.seconds for r in group),
            "tokens_per_question": round((tokens_in + tokens_out) / len(group)),
            "cost_eur_per_question": None if cost is None else cost / len(group),
        })
    return rows


def to_markdown(results: list[CaseResult], model_name: str) -> str:
    lines = [
        f"# Evaluation: {model_name}",
        "",
        f"{len({r.name for r in results})} verified questions, run {time.strftime('%Y-%m-%d')}. "
        "An answer is correct when it states every expected value from the verified SQL"
        " and, where the question has a catch, the caveat that goes with it.",
        "",
        "| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in summarise(results):
        cost = "n/a" if row["cost_eur_per_question"] is None else f"€{row['cost_eur_per_question']:.4f}"
        lines.append(
            f"| {row['config']} | {row['accuracy']:.0%} | {row['median_steps']:g} | {row['tool_error_rate']:.0%} | "
            f"{row['median_seconds']:g} | {row['tokens_per_question']:,} | {cost} |"
        )
    failures = [r for r in results if not r.correct]
    if failures:
        lines += ["", "## Wrong or incomplete answers", ""]
        for r in failures:
            lines.append(f"- **{r.config}** · {r.question} — missing: {', '.join(r.missing)}" + (f" ({r.error})" if r.error else ""))
    return "\n".join(lines) + "\n"


def main(configs: list[str], limit: int | None, out: Path, questions: str = "verified") -> int:
    try:
        llm_probe = get_llm()  # fail fast with a clear message when no key is set
    except LLMConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    model_name = f"{type(llm_probe).__name__} · {llm_probe.model}"
    results = run(lambda: llm_probe, [c.strip() for c in configs if c.strip()], limit, progress=lambda line: print(line, file=sys.stderr),
                  questions=load_hard_questions() if questions == "hard" else None)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False))
    (out / "results.md").write_text(to_markdown(results, model_name))
    print(to_markdown(results, model_name))
    return 0
