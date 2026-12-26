from fakes import ScriptedLLM, answer, call

from analyst.agent import AnalystAgent
from analyst.tools import AnalysisSession

TOP_SQL = (
    "SELECT zone_name, battery_revenue_eur_per_mw FROM zone_year "
    "WHERE year = 2025 ORDER BY battery_revenue_eur_per_mw DESC LIMIT 5"
)


def test_full_loop_query_chart_answer(store):
    llm = ScriptedLLM(
        [
            call("query_database", sql=TOP_SQL, purpose="Top 5 battery revenue 2025"),
            call("make_chart", result_id="r1", kind="bar", x="zone_name", y=["battery_revenue_eur_per_mw"],
                 title="Battery revenue 2025", subtitle="EUR per MW, zone_year", highlight=["Netherlands"]),
            answer("See r1 and chart c1."),
        ]
    )
    session = AnalysisSession(store)
    result = AnalystAgent(llm, session).ask("Which five zones earned most from batteries in 2025?")

    assert result.answer == "See r1 and chart c1."
    assert [s.tool for s in result.steps] == ["query_database", "make_chart"]
    assert result.result_ids == ["r1"] and result.chart_ids == ["c1"]
    assert len(session.results["r1"].frame) == 5
    assert "Data available" in llm.calls[0][0] and "zone_year" in llm.calls[0][0]


def test_sql_error_goes_back_to_the_model(store):
    llm = ScriptedLLM(
        [
            call("query_database", sql="SELECT nope FROM zone_year", purpose="typo"),
            call("query_database", sql="SELECT count(*) AS n FROM zone_year", purpose="fixed"),
            answer("There are 120 zone-years."),
        ]
    )
    result = AnalystAgent(llm, AnalysisSession(store)).ask("How many rows?")
    assert [s.ok for s in result.steps] == [False, True]
    tool_message = llm.calls[1][1][-1]
    assert tool_message.role == "tool" and tool_message.content.startswith("Error")
    assert result.unverified == []


def test_number_check_asks_once_for_verification(store):
    llm = ScriptedLLM(
        [
            call("query_database", sql="SELECT solar_capture_rate FROM zone_year WHERE zone='NL' AND year IN (2019, 2025) ORDER BY year", purpose="NL capture"),
            answer("Capture rate fell 34.3%."),  # mental arithmetic, and wrong
            call("run_python", code="r = results['r1']['solar_capture_rate']\nresult = round((r.iloc[1] / r.iloc[0] - 1) * 100, 1)", inputs=["r1"], purpose="change"),
            answer("Capture rate fell 34.7% between 2019 and 2025 (r1)."),
        ]
    )
    events = []
    result = AnalystAgent(llm, AnalysisSession(store)).ask("How much did the Dutch capture rate fall?", lambda k, p: events.append(k))
    assert "number_check" in events
    assert "34.3%" in llm.calls[2][1][-1].content  # the check message names the number
    assert "The user has not seen your draft" in llm.calls[2][1][-1].content  # keeps the check out of the answer
    assert result.steps[-1].output == "result = -34.7"
    assert result.unverified == []


def test_step_limit_forces_an_answer(store):
    loop = [call("describe_table", table="zone_year") for _ in range(3)]
    llm = ScriptedLLM([*loop, answer("Best answer so far.")])
    result = AnalystAgent(llm, AnalysisSession(store), max_steps=3).ask("Describe the data")
    assert result.hit_step_limit and result.answer == "Best answer so far."
    assert llm.calls[-1][2] is None  # final call without tools


def test_follow_up_sees_earlier_results(store):
    session = AnalysisSession(store)
    agent = AnalystAgent(session=session, llm=ScriptedLLM([
        call("query_database", sql="SELECT zone, year FROM zone_year LIMIT 3", purpose="first look"),
        answer("Done."),
    ]))
    agent.ask("first")
    agent.llm = ScriptedLLM([answer("Still r1.")])
    agent.ask("follow up")
    system_prompt, messages, _ = agent.llm.calls[0]
    assert "r1: first look" in system_prompt
    assert [m.content for m in messages] == ["first", "Done.", "follow up"]
