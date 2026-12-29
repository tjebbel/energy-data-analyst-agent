import warnings

import pandas as pd
import pytest

from analyst.charts import HIGHLIGHT, ChartError, make_chart
from analyst.llm import Message, Tool, ToolCall, anthropic_tool, openai_tool, to_anthropic_messages, to_openai_messages

FRAME = pd.DataFrame(
    {"zone_name": ["Netherlands", "Germany", "Spain"] * 2, "year": [2024] * 3 + [2025] * 3, "rate": [0.7, 0.6, 0.5, 0.62, 0.52, 0.55]}
)


def test_highlighted_series_is_orange_and_title_has_subtitle():
    fig = make_chart(FRAME, "line", "year", ["rate"], color="zone_name", title="Capture rate", subtitle="Ratio, zone_year", highlight=["Netherlands"])
    colors = {trace.name: trace.line.color for trace in fig.data}
    assert colors["Netherlands"] == HIGHLIGHT and colors["Germany"] != HIGHLIGHT
    assert "<sup>Ratio, zone_year</sup>" in fig.layout.title.text


def test_bar_without_color_highlights_bars():
    frame = FRAME[FRAME.year == 2025]
    fig = make_chart(frame, "bar", "zone_name", ["rate"], title="2025", highlight=["Netherlands"])
    assert list(fig.data[0].marker.color) == [HIGHLIGHT, "#4C6A92", "#4C6A92"]


def test_unknown_column_is_explained():
    with pytest.raises(ChartError, match="Available"):
        make_chart(FRAME, "line", "year", ["capture"])


def test_message_formats():
    history = [
        Message("user", "Question"),
        Message("assistant", "Let me look.", [ToolCall("t1", "query_database", {"sql": "SELECT 1"}), ToolCall("t2", "describe_table", {"table": "x"})]),
        Message("tool", "result one", tool_call_id="t1"),
        Message("tool", "result two", tool_call_id="t2"),
    ]
    anthropic = to_anthropic_messages(history)
    assert [m["role"] for m in anthropic] == ["user", "assistant", "user"]
    assert [b["type"] for b in anthropic[1]["content"]] == ["text", "tool_use", "tool_use"]
    assert [b["tool_use_id"] for b in anthropic[2]["content"]] == ["t1", "t2"]

    openai = to_openai_messages("system prompt", history)
    assert [m["role"] for m in openai] == ["system", "user", "assistant", "tool", "tool"]
    assert openai[2]["tool_calls"][0]["function"]["arguments"] == '{"sql": "SELECT 1"}'

    tool = Tool("t", "d", {"type": "object", "properties": {}})
    assert anthropic_tool(tool)["input_schema"] == tool.parameters
    assert openai_tool(tool)["function"]["parameters"] == tool.parameters


def test_a_prompt_cut_by_ollama_is_noticed():
    from types import SimpleNamespace

    from analyst.llm import Message, OpenAICompatibleLLM

    def reply(prompt_tokens):
        message = SimpleNamespace(content="ok", tool_calls=None)
        usage = SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=1)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=usage)

    llm, sent = OpenAICompatibleLLM(provider="ollama"), {}
    create = lambda **kwargs: sent.update(kwargs) or reply(sent.pop("_tokens", 9000))  # noqa: E731
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        llm.chat("x" * 40_000, [Message("user", "hi")])
    assert sent["temperature"] == 0
    sent["_tokens"] = 4096
    with pytest.warns(UserWarning, match="OLLAMA_CONTEXT_LENGTH"):
        llm.chat("x" * 40_000, [Message("user", "hi")])
