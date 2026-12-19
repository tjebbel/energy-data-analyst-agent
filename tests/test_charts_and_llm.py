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
