"""Number check: every number in an answer should appear in something a tool returned.

The model saw tool results; if it writes a number that is not in any of them (allowing
for rounding, percentages of fractions and k/m/bn suffixes), it either computed it in
its head or made it up. The agent then asks it to verify those numbers with a tool.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

_DATE_OR_TIME = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?)?\b|\b\d{1,2}:\d{2}\b")
_YEAR_RANGE = re.compile(r"\b(?:19|20)\d{2}\s?[-–/]\s?(?:(?:19|20)\d{2}|\d{2})\b(?![\d.,]*\s?%)")  # 2021–22, 2019-2025
_SUPERSCRIPT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻", "0123456789-")
_POWER_OF_TEN = re.compile(r"(\d+(?:\.\d+)?)\s?[×x*]\s?10\s?(?:\^\s?\{?\s?([-−–]?\d+)\}?|([⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+))")
_P_VALUE = re.compile(r"\bp(?:-value)?\s?(?:[<≤]|is below|below)\s?(0?\.\d+)", re.IGNORECASE)
_LIST_MARKER = re.compile(r"^\s*\d+[.)]\s", re.MULTILINE)
_NUMBER = re.compile(
    r"(?<![\w.,])"
    r"(?P<int>\d{1,3}(?:,\d{3})+|\d+)"
    r"(?P<dec>\.\d+)?"
    r"(?P<exp>[eE][-+]?\d+)?"
    r"(?:\s?(?P<suffix>%|k\b|K\b|thousand\b|mln\b|million\b|m\b|M\b|bn\b|billion\b))?"
)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mln": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}


@dataclass(frozen=True)
class Mention:
    raw: str
    value: float  # in base units (61k -> 61000)
    tolerance: float  # half a unit of the last shown digit, in base units
    suffix: str  # "", "%", "k", "million", ...
    has_decimals: bool

    @property
    def percent(self) -> bool:
        return self.suffix == "%"


def _as_exponent(match: re.Match) -> str:
    """2.1 × 10⁻¹¹ and 2.1 x 10^-11 -> 2.1e-11."""
    exponent = (match.group(2) or match.group(3).translate(_SUPERSCRIPT)).replace("−", "-").replace("–", "-")
    try:
        return f"{match.group(1)}e{int(exponent)}"
    except ValueError:
        return match.group(0)


def _mentions(text: str) -> list[Mention]:
    text = _POWER_OF_TEN.sub(_as_exponent, text)
    text = _DATE_OR_TIME.sub(" ", text)
    text = _YEAR_RANGE.sub(" ", text)
    text = _LIST_MARKER.sub(" ", text)
    found = []
    for match in _NUMBER.finditer(text):
        digits = match.group("int").replace(",", "")
        decimals = match.group("dec") or ""
        suffix = (match.group("suffix") or "").lower()
        value = float(digits + decimals)
        places = len(decimals) - 1 if decimals else 0
        scale = _SCALE.get(suffix, 1.0) * float("1" + (match.group("exp") or "e0"))
        found.append(
            Mention(
                raw=match.group(0).strip(),
                value=value * scale,
                tolerance=0.5 * 10 ** (-places) * scale,
                suffix=suffix,
                has_decimals=bool(decimals),
            )
        )
    return found


def _trivial(m: Mention) -> bool:
    """Small counts (top 5, 3 zones) and years are not worth checking."""
    if m.suffix or m.has_decimals or not math.isfinite(m.value) or m.value != int(m.value):  # 1e400 reads as infinity
        return False
    return m.value <= 10 or 1900 <= m.value <= 2100


_PLAIN = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:[eE][-+]?\d+)?")
_GROUPED = re.compile(r"(?<![\w.,])\d{1,3}(?:,\d{3})+(?:\.\d+)?")


def evidence_values(texts: list[str]) -> list[float]:
    """Every number in the tool outputs. CSV fields are split at commas; numbers with
    thousands separators (61,041) are read as one number too."""
    values: list[float] = []
    for text in texts:
        values += [float(m) for m in _PLAIN.findall(text)]
        values += [float(m.replace(",", "")) for m in _GROUPED.findall(text)]
        values += [m.value for m in _mentions(text) if m.suffix]  # 61k, 2.5 million
    return values


def unverified_numbers(answer: str, evidence: list[str], rel_tol: float = 0.005) -> list[str]:
    """Numbers in ``answer`` that match nothing in ``evidence`` (tool outputs, the question)."""
    values = [abs(v) for v in evidence_values(evidence)]
    missing: list[str] = []
    # "p < 0.001" is a bound, not a value: it holds when a tool returned something smaller.
    bounds = [float(b) for b in _P_VALUE.findall(answer)]
    if all(any(0 <= v < bound for v in values) for bound in bounds):
        answer = _P_VALUE.sub(" ", answer)
    for m in _mentions(answer):
        if _trivial(m):
            continue
        targets = [m.value]
        tolerances = [m.tolerance]
        if m.percent:  # 62% may be stored as 0.62
            targets.append(m.value / 100)
            tolerances.append(m.tolerance / 100)
        ok = math.isfinite(m.value) and any(  # infinity would be within tolerance of everything
            abs(v - target) <= max(tol, rel_tol * abs(target))
            for v in values
            for target, tol in zip(targets, tolerances, strict=True)
        )
        if not ok and m.raw not in missing:
            missing.append(m.raw)
    return missing
