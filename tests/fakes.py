"""A scripted stand-in for the LLM, so the agent loop can be tested without an API key."""
from __future__ import annotations

from analyst.llm import LLMResponse, Message, Tool, ToolCall


class ScriptedLLM:
    model = "scripted"

    def __init__(self, replies: list[LLMResponse]):
        self.replies = list(replies)
        self.calls: list[tuple[str, list[Message], list[Tool] | None]] = []

    def chat(self, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        self.calls.append((system, list(messages), tools))
        if not self.replies:
            raise AssertionError("The agent asked the LLM more often than the script expected.")
        return self.replies.pop(0)

    def stream(self, system, messages, max_tokens=4096):
        yield self.chat(system, messages).text


def call(name: str, **arguments) -> LLMResponse:
    """A reply that asks for one tool call."""
    return LLMResponse("", [ToolCall(f"id-{name}-{len(arguments)}", name, arguments)])


def answer(text: str) -> LLMResponse:
    return LLMResponse(text, [])
