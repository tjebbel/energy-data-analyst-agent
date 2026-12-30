"""Semantic model: agreed metric definitions, usage rules and verified queries for the agent.

Text-to-SQL agents are far less reliable on real business data than on benchmarks, and their
failures are quiet: a plausible query on the wrong column still returns a confident number. Two
cheap fixes are borrowed from semantic-layer tools such as Snowflake Cortex Analyst and dbt:

- definitions: what each metric means, its unit, its synonyms, and rules such as "use complete
  years only" or "these two battery measures are not interchangeable";
- verified queries: questions with SQL a person has checked. The few most similar to the user's
  question are shown to the agent as worked examples.

The verified queries double as the evaluation set (see evaluate.py).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .notes import Note

DEMO_MODEL = Path(__file__).resolve().parent.parent / "data" / "demo" / "semantic_model.yaml"

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "a an and are as at be by did do does for from had has have how in is it of on or per the to was were what "
    "which who with many much give both their its this that than".split()
)


def tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


@dataclass(frozen=True)
class Metric:
    name: str
    table: str
    expr: str
    unit: str
    description: str
    synonyms: tuple[str, ...] = ()


@dataclass(frozen=True)
class VerifiedQuery:
    name: str
    question: str
    sql: str
    check: dict = field(default_factory=dict, hash=False, compare=False)
    onboarding: bool = False


@dataclass
class SemanticModel:
    name: str
    description: str
    rules: list[str]
    metrics: list[Metric]
    verified_queries: list[VerifiedQuery]
    notes: list[Note] = field(default_factory=list)  # caveats that travel with a query result (notes.py)

    @classmethod
    def load(cls, path: Path | str = DEMO_MODEL) -> SemanticModel:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        metrics = [Metric(m["name"], m["table"], m["expr"], m["unit"], m["description"], tuple(m.get("synonyms", ()))) for m in raw.get("metrics", [])]
        queries = [
            VerifiedQuery(q["name"], q["question"].strip(), q["sql"].strip(), q.get("check", {}), bool(q.get("onboarding", False)))
            for q in raw.get("verified_queries", [])
        ]
        notes = [Note(n["text"], tuple(t.lower() for t in n["tables"]), n["column"].lower(), tuple(map(str, n["values"]))) for n in raw.get("notes", [])]
        names = [q.name for q in queries]
        if len(names) != len(set(names)):
            raise ValueError("verified query names must be unique")
        return cls(raw["name"], raw.get("description", "").strip(), list(raw.get("rules", [])), metrics, queries, notes)

    # ------------------------------------------------------------------ prompt text

    def prompt_section(self) -> str:
        lines = [f"{self.name}. {self.description}", "", "Rules:"]
        lines += [f"- {rule}" for rule in self.rules]
        lines += ["", "Metrics (name: expression in table; unit. meaning. also called):"]
        for m in self.metrics:
            also = f" Also called: {', '.join(m.synonyms)}." if m.synonyms else ""
            lines.append(f"- {m.name}: {m.expr} in {m.table}; {m.unit}. {m.description}{also}")
        return "\n".join(lines)

    def onboarding_questions(self) -> list[str]:
        return [q.question for q in self.verified_queries if q.onboarding]

    # ------------------------------------------------------------------ retrieval

    def _expand(self, words: list[str]) -> list[str]:
        """Add a metric's name words when the text uses one of its synonyms."""
        text = " ".join(words)
        extra = []
        for m in self.metrics:
            if any(" ".join(tokens(s)) in text for s in m.synonyms if tokens(s)):
                extra += tokens(m.name.replace("_", " "))
        return words + extra

    def similar(self, question: str, k: int = 3, exclude: set[str] | frozenset[str] = frozenset()) -> list[VerifiedQuery]:
        """The k verified queries most similar to the question (TF-IDF cosine over expanded words)."""
        pool = [q for q in self.verified_queries if q.name not in exclude]
        if not pool:
            return []
        docs = [Counter(self._expand(tokens(q.question))) for q in pool]
        df = Counter(word for doc in docs for word in doc)
        idf = {w: math.log((1 + len(docs)) / (1 + n)) + 1 for w, n in df.items()}

        def vector(counts: Counter) -> dict[str, float]:
            return {w: c * idf.get(w, 0.0) for w, c in counts.items()}

        def cosine(a: dict[str, float], b: dict[str, float]) -> float:
            dot = sum(v * b.get(w, 0.0) for w, v in a.items())
            norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
            return dot / norm if norm else 0.0

        query = vector(Counter(self._expand(tokens(question))))
        scored = sorted(((cosine(query, vector(doc)), q) for doc, q in zip(docs, pool, strict=True)), key=lambda x: -x[0])
        return [q for score, q in scored[:k] if score > 0.05]

    def examples_section(self, question: str, k: int = 3, exclude: set[str] | frozenset[str] = frozenset()) -> str:
        found = self.similar(question, k, exclude)
        if not found:
            return ""
        blocks = [f"Q: {q.question}\nSQL:\n{q.sql}" for q in found]
        return "\n\n".join(blocks)
