"""The orchestrator: plan, call tools, check the numbers, answer.

    question -> [LLM decides] -> query_database / run_python / make_chart -> results back
             -> ... repeat until the LLM answers ...
             -> number check: numbers not found in any tool result? ask the LLM to verify
             -> answer + charts
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .llm import LLM, Message
from .numbers import unverified_numbers
from .semantic import SemanticModel
from .tools import AnalysisSession, Step

SYSTEM_PROMPT = """You are an expert data analyst for energy-market and investment data. You answer questions by running analyses with your tools, never from memory.

# Data available
{schema}
{semantic}{examples}
# Results from earlier in this conversation
{results}

# How to work
1. Plan briefly which tables and columns answer the question.
2. query_database: one DuckDB SELECT per call. Filter and aggregate in SQL.
3. run_python: statistics, regressions, growth rates, rankings and any arithmetic. Earlier results are in results["r1"] etc. Assign the output to `result` or print it.
4. make_chart: when a chart makes the answer clearer (trends, comparisons). Give a title and a subtitle with the unit and source table. When comparing zones or countries, pass highlight=["Netherlands"] (or the zone the user asks about) so it stands out in orange.
5. If a tool returns an error or a surprising result, fix the query or check the data (row counts, missing values, partial years such as full_year = 0) and try again.
6. Stop when you can answer; one to four tool calls is usually enough.

# Answer
- Lead with the direct answer in one or two sentences.
- Then the key numbers with units, and what they mean for an investor or analyst.
- Every number you write must appear in a tool result. Compute differences, ratios and percentages with run_python, not in your head.
- If a result came with notes under "Important for your answer", say what they mean for this question.
- Mention caveats (partial years, modelled values) and the result ids and charts you used, e.g. (r2, chart c1).
- Answer in the language of the question."""

NUMBER_CHECK = (
    "Check before you finish: these numbers in your answer do not appear in any tool result: {numbers}. "
    "Verify each one with a tool (compute derived numbers with run_python). Drop a number you cannot verify. "
    "Then write the complete final answer from scratch. The user has not seen your draft or this message and did not flag "
    "anything, so start with the direct answer to their question and do not mention an earlier answer, a correction, a check "
    "or rounding you changed."
)

Event = Callable[[str, Any], None]


@dataclass
class AgentResult:
    answer: str
    steps: list[Step]
    chart_ids: list[str]
    result_ids: list[str]
    unverified: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    hit_step_limit: bool = False


class AnalystAgent:
    def __init__(
        self,
        llm: LLM,
        session: AnalysisSession,
        max_steps: int = 10,
        check_numbers: bool = True,
        history_turns: int = 6,
        semantic: SemanticModel | None = None,
        examples: int = 3,
        exclude_examples: frozenset[str] = frozenset(),
    ):
        """semantic: metric definitions, rules and verified queries; examples: how many similar
        verified queries to show (0 for none); exclude_examples: query names to leave out (evaluation)."""
        self.llm = llm
        self.session = session
        self.max_steps = max_steps
        self.check_numbers = check_numbers
        self.history_turns = history_turns
        self.semantic = semantic
        session.notes = tuple(semantic.notes) if semantic else ()
        self.examples = examples
        self.exclude_examples = frozenset(exclude_examples)
        self.history: list[Message] = []
        self._questions: list[str] = []

    def ask(self, question: str, on_event: Event | None = None) -> AgentResult:
        emit = on_event or (lambda kind, payload: None)
        session = self.session
        first_step, first_chart = len(session.steps), len(session.charts)
        first_result = len(session.results)
        self._questions.append(question)

        system = SYSTEM_PROMPT.format(
            schema=session.store.schema_prompt(),
            semantic=self._semantic_section(),
            examples=self._examples_section(question),
            results=session.results_overview(),
        )
        messages = [*self.history[-2 * self.history_turns :], Message("user", question)]
        tokens_in = tokens_out = 0
        answer = ""
        checked = False
        hit_limit = True

        for _ in range(self.max_steps):
            response = self.llm.chat(system, messages, session.tools())
            tokens_in += response.input_tokens
            tokens_out += response.output_tokens

            if response.tool_calls:
                if response.text.strip():
                    emit("thinking", response.text.strip())
                messages.append(Message("assistant", response.text, response.tool_calls))
                for call in response.tool_calls:
                    emit("tool_start", call)
                    output = session.execute(call)
                    emit("tool_end", session.steps[-1])
                    messages.append(Message("tool", output, tool_call_id=call.id, name=call.name))
                continue

            answer = response.text.strip()
            missing = self._unverified(answer) if self.check_numbers else []
            if missing and not checked:
                checked = True
                emit("number_check", missing)
                messages.append(Message("assistant", answer))
                messages.append(Message("user", NUMBER_CHECK.format(numbers=", ".join(missing))))
                continue
            hit_limit = False
            break

        if hit_limit:  # out of steps: ask for the best answer with what is there
            messages.append(Message("user", "You are out of tool calls. Give your final answer now with the results you have."))
            response = self.llm.chat(system, messages, tools=None)
            tokens_in += response.input_tokens
            tokens_out += response.output_tokens
            answer = response.text.strip()

        unverified = self._unverified(answer) if self.check_numbers else []
        self.history += [Message("user", question), Message("assistant", answer)]
        result = AgentResult(
            answer=answer,
            steps=session.steps[first_step:],
            chart_ids=list(session.charts)[first_chart:],
            result_ids=list(session.results)[first_result:],
            unverified=unverified,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
            hit_step_limit=hit_limit,
        )
        emit("done", result)
        return result

    def _semantic_section(self) -> str:
        if self.semantic is None:
            return ""
        return f"\n# Definitions and rules (semantic model)\n{self.semantic.prompt_section()}\n"

    def _examples_section(self, question: str) -> str:
        if self.semantic is None or self.examples <= 0:
            return ""
        text = self.semantic.examples_section(question, self.examples, self.exclude_examples)
        if not text:
            return ""
        return f"\n# Verified example queries (checked by a person; adapt them, do not copy blindly)\n{text}\n"

    def reset(self) -> None:
        self.history.clear()
        self._questions.clear()

    def _unverified(self, answer: str) -> list[str]:
        evidence = [step.output for step in self.session.steps if step.ok] + self._questions
        return unverified_numbers(answer, evidence)
