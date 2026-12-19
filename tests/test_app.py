"""Smoke tests of the Streamlit app with a scripted LLM (no API key, no browser)."""
from pathlib import Path

import pytest
from fakes import ScriptedLLM, answer, call

import analyst.llm

APP = str(Path(__file__).resolve().parents[1] / "app.py")
AppTest = pytest.importorskip("streamlit.testing.v1").AppTest


def test_app_without_key_shows_setup_hint(monkeypatch):
    def missing_key(*args, **kwargs):
        raise analyst.llm.LLMConfigError("Set ANTHROPIC_API_KEY in .env (or choose another LLM_PROVIDER).")

    monkeypatch.setattr(analyst.llm, "get_llm", missing_key)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("ANTHROPIC_API_KEY" in e.value for e in at.error)


def test_chat_turn_renders_answer_chart_and_steps(monkeypatch):
    script = ScriptedLLM(
        [
            call("query_database", sql="SELECT zone_name, battery_revenue_eur_per_mw FROM zone_year WHERE year = 2025 ORDER BY 2 DESC LIMIT 5", purpose="top 5"),
            call("make_chart", result_id="r1", kind="bar", x="zone_name", y=["battery_revenue_eur_per_mw"], title="Top 5", subtitle="EUR/MW, zone_year"),
            answer("Top five zones are in r1 (chart c1)."),
        ]
    )
    monkeypatch.setattr(analyst.llm, "get_llm", lambda *a, **k: script)
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.chat_input[0].set_value("Top battery zones in 2025?").run()
    assert not at.exception
    assert any("Top five zones" in m.value for m in at.markdown)
    assert len(at.get("plotly_chart")) == 1
