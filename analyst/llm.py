"""Provider-neutral LLM client with tool calling.

One small interface, three back ends:

* ``anthropic`` - Claude through the Anthropic Messages API (default)
* ``openai``    - OpenAI's Chat Completions API
* ``ollama``    - a local model through Ollama's OpenAI-compatible endpoint (free, offline)

The rest of the code only sees :class:`Message`, :class:`ToolCall`, :class:`Tool` and
:class:`LLMResponse`, so switching provider is one line in ``.env``.
"""
from __future__ import annotations

import json
import os
import warnings
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_MODELS = {
    "anthropic": "claude-sonnet-5-5",
    "openai": "gpt-5-mini",
    "ollama": "qwen2.5:7b",
}


class LLMConfigError(RuntimeError):
    """Raised when the provider is unknown or its API key is missing."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class Message:
    role: str  # "user" | "assistant" | "tool"
    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # set when role == "tool"
    name: str | None = None  # tool name when role == "tool"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of the arguments


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall]
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    model: str

    def chat(
        self,
        system: str,
        messages: list[Message],
        tools: list[Tool] | None = None,
        max_tokens: int = 4096,
    ) -> LLMResponse: ...

    def stream(self, system: str, messages: list[Message], max_tokens: int = 4096) -> Iterator[str]: ...


# --------------------------------------------------------------------------- formats


def to_anthropic_messages(messages: list[Message]) -> list[dict[str, Any]]:
    """Convert neutral messages to the Anthropic Messages format.

    Tool results become ``tool_result`` blocks; consecutive results share one user turn.
    """
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            blocks: list[dict[str, Any]] = []
            if m.content:
                blocks.append({"type": "text", "text": m.content})
            for call in m.tool_calls:
                blocks.append({"type": "tool_use", "id": call.id, "name": call.name, "input": call.arguments})
            out.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "(no content)"}]})
        elif m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id, "content": m.content}
            previous = out[-1] if out else None
            if (
                previous
                and previous["role"] == "user"
                and isinstance(previous["content"], list)
                and previous["content"][0].get("type") == "tool_result"
            ):
                previous["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        else:
            raise ValueError(f"Unknown role {m.role!r}")
    return out


def to_openai_messages(system: str, messages: list[Message]) -> list[dict[str, Any]]:
    """Convert neutral messages to the OpenAI Chat Completions format."""
    out: list[dict[str, Any]] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        if m.role == "user":
            out.append({"role": "user", "content": m.content})
        elif m.role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.content or None}
            if m.tool_calls:
                msg["tool_calls"] = [
                    {
                        "id": call.id,
                        "type": "function",
                        "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                    }
                    for call in m.tool_calls
                ]
            out.append(msg)
        elif m.role == "tool":
            out.append({"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content})
        else:
            raise ValueError(f"Unknown role {m.role!r}")
    return out


def anthropic_tool(tool: Tool) -> dict[str, Any]:
    return {"name": tool.name, "description": tool.description, "input_schema": tool.parameters}


def openai_tool(tool: Tool) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {"name": tool.name, "description": tool.description, "parameters": tool.parameters},
    }


# --------------------------------------------------------------------------- clients


class AnthropicLLM:
    def __init__(self, model: str | None = None, api_key: str | None = None):
        import anthropic

        api_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise LLMConfigError("Set ANTHROPIC_API_KEY in .env (or choose another LLM_PROVIDER).")
        self.model = model or DEFAULT_MODELS["anthropic"]
        self._client = anthropic.Anthropic(api_key=api_key)

    def chat(self, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
        }
        if tools:
            kwargs["tools"] = [anthropic_tool(t) for t in tools]
        response = self._client.messages.create(**kwargs)
        text = "".join(block.text for block in response.content if block.type == "text")
        calls = [
            ToolCall(block.id, block.name, dict(block.input))
            for block in response.content
            if block.type == "tool_use"
        ]
        return LLMResponse(text, calls, response.usage.input_tokens, response.usage.output_tokens)

    def stream(self, system, messages, max_tokens=4096) -> Iterator[str]:
        with self._client.messages.stream(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=to_anthropic_messages(messages),
        ) as stream:
            yield from stream.text_stream


class OpenAICompatibleLLM:
    """OpenAI, or any server that speaks the same API (Ollama, vLLM, LM Studio)."""

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        provider: str = "openai",
    ):
        import openai

        self.provider = provider
        self.model = model or DEFAULT_MODELS[provider]
        if provider == "ollama":
            base_url = base_url or os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
            api_key = api_key or "ollama"  # Ollama ignores the key, the SDK needs one
        else:
            api_key = api_key or os.environ.get("OPENAI_API_KEY")
            if not api_key:
                raise LLMConfigError("Set OPENAI_API_KEY in .env (or choose another LLM_PROVIDER).")
        self._client = openai.OpenAI(api_key=api_key, base_url=base_url)

    def _token_limit(self, max_tokens: int) -> dict[str, float]:
        # OpenAI's current models take max_completion_tokens; most compatible servers take max_tokens.
        # Local models get temperature 0: their default makes the same question give another answer each time.
        return {"max_completion_tokens": max_tokens} if self.provider == "openai" else {"max_tokens": max_tokens, "temperature": 0}

    def _warn_if_cut(self, sent: int, prompt_tokens: int) -> None:
        """Ollama silently drops the start of a prompt that does not fit its context window (4,096 tokens by
        default). Text has fewer than eight characters per token, so a much lower count means it was cut."""
        if self.provider == "ollama" and sent > 12_000 and 0 < prompt_tokens < sent / 8:
            warnings.warn(
                f"Ollama read about {prompt_tokens:,} tokens of a prompt of {sent:,} characters, so part of it was probably cut off. "
                "Restart Ollama with a larger window: OLLAMA_CONTEXT_LENGTH=16384 ollama serve",
                stacklevel=3,
            )

    def chat(self, system, messages, tools=None, max_tokens=4096) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": to_openai_messages(system, messages),
            **self._token_limit(max_tokens),
        }
        if tools:
            kwargs["tools"] = [openai_tool(t) for t in tools]
        response = self._client.chat.completions.create(**kwargs)
        message = response.choices[0].message
        calls = []
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {"_unparsed": call.function.arguments}
            calls.append(ToolCall(call.id, call.function.name, arguments))
        usage = response.usage
        self._warn_if_cut(len(json.dumps(kwargs["messages"])) + len(json.dumps(kwargs.get("tools", []))), getattr(usage, "prompt_tokens", 0) or 0)
        return LLMResponse(
            message.content or "",
            calls,
            getattr(usage, "prompt_tokens", 0) or 0,
            getattr(usage, "completion_tokens", 0) or 0,
        )

    def stream(self, system, messages, max_tokens=4096) -> Iterator[str]:
        stream = self._client.chat.completions.create(
            model=self.model,
            messages=to_openai_messages(system, messages),
            stream=True,
            **self._token_limit(max_tokens),
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content


def get_llm(provider: str | None = None, model: str | None = None) -> LLM:
    """Build the client named by LLM_PROVIDER (anthropic, openai or ollama) and LLM_MODEL."""
    provider = (provider or os.environ.get("LLM_PROVIDER") or "anthropic").strip().lower()
    model = model or os.environ.get("LLM_MODEL") or None
    if provider == "anthropic":
        return AnthropicLLM(model)
    if provider in ("openai", "ollama"):
        return OpenAICompatibleLLM(model, provider=provider)
    raise LLMConfigError(f"Unknown LLM_PROVIDER {provider!r}: use anthropic, openai or ollama.")
