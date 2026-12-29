"""The semantic model, verified-query retrieval and the evaluation harness (with a scripted LLM)."""

import pandas as pd
import pytest

from analyst import evaluate
from analyst.agent import SYSTEM_PROMPT, AnalystAgent
from analyst.data import DataStore
from analyst.llm import LLMResponse, ToolCall
from analyst.semantic import SemanticModel
from analyst.tools import AnalysisSession


@pytest.fixture(scope="module")
def model() -> SemanticModel:
    return SemanticModel.load()


@pytest.fixture(scope="module")
def store() -> DataStore:
    s = DataStore()
    s.load_demo()
    return s


def test_every_verified_query_runs_and_has_a_check(model, store):
    assert len(model.verified_queries) >= 20
    for query in model.verified_queries:
        frame = store.run_sql(query.sql).frame
        assert not frame.empty, query.name
        check = query.check
        assert check and set(check) <= {"numbers", "any_number", "names", "percent", "count"}, query.name
        columns = set(check.get("numbers", [])) | set(check.get("any_number", [])) | {c for group in check.get("names", []) for c in group}
        assert columns <= set(frame.columns), (query.name, columns - set(frame.columns))


def test_prompt_section_explains_the_two_battery_measures(model):
    text = model.prompt_section()
    assert "perfect-foresight upper bound" in text and "battery_revenue_eur_per_mw" in text
    assert "full_year = 1" in text


def test_similar_questions_are_retrieved_and_the_question_under_test_is_left_out(model):
    question = "How many negative-price hours did the Netherlands have in 2025?"
    top = model.similar(question, k=3)
    assert top[0].name == "nl_negative_hours_2025"
    left_out = model.similar(question, k=3, exclude={"nl_negative_hours_2025"})
    assert "nl_negative_hours_2025" not in {q.name for q in left_out}
    # Synonyms help: "value factor" is a synonym of the capture rate metric.
    assert model.similar("Which zone had the worst solar value factor last year?", k=1)[0].name == "lowest_capture_2025"


def test_agent_prompt_contains_definitions_and_examples_only_when_asked(model, store):
    class Recorder:
        model = "recorder"

        def __init__(self):
            self.systems = []

        def chat(self, system, messages, tools=None, max_tokens=4096):
            self.systems.append(system)
            return LLMResponse("Done.", [])

    llm = Recorder()
    AnalystAgent(llm, AnalysisSession(store), check_numbers=False).ask("How many negative hours in NL in 2025?")
    AnalystAgent(llm, AnalysisSession(store), check_numbers=False, semantic=model, examples=0).ask("How many negative hours in NL in 2025?")
    AnalystAgent(llm, AnalysisSession(store), check_numbers=False, semantic=model, examples=3).ask("How many negative hours in NL in 2025?")
    plain, semantic, with_examples = llm.systems
    assert "semantic model" not in plain and "Verified example" not in plain
    assert "semantic model" in semantic and "Verified example" not in semantic
    assert "Verified example" in with_examples and "negative_price_hours FROM zone_year" in with_examples
    assert "{semantic}" in SYSTEM_PROMPT and "{examples}" in SYSTEM_PROMPT


@pytest.mark.parametrize(
    "answer, expected, percent, ok",
    [
        ("There were 584 negative hours.", 584, False, True),
        ("Revenue was €61,041 per MW.", 61041.4, False, True),
        ("Revenue was about 61k per MW.", 61041.4, False, True),
        ("Revenue was about 70k per MW.", 61041.4, False, False),
        ("The capture rate was 61.5%.", 0.615303, True, True),
        ("The capture rate was 0.615.", 0.615303, True, True),
        ("It fell by 32.6 percentage points.", -32.6289, False, True),
        ("The correlation is 0.97.", 0.9685, False, True),
        ("The correlation is 0.90.", 0.9685, False, False),
    ],
)
def test_number_matching_respects_shown_precision(answer, expected, percent, ok):
    assert evaluate.mentions_number(answer, expected, percent) is ok


def test_score_checks_numbers_names_and_counts():
    frame = pd.DataFrame({"zone": ["IT-Centre-North", "AT"], "zone_name": ["Italy (Centre-North)", "Austria"], "v": [116.783, 1.0]})
    good = "Centre-North Italy (116.8 EUR/MWh) and Austria; 2 zones in total."
    assert evaluate.score(good, frame, {"names": [["zone_name", "zone"]], "numbers": ["v"], "count": True}).correct
    bad = evaluate.score("Only Austria.", frame, {"names": [["zone_name", "zone"]], "numbers": ["v"]})
    assert not bad.correct and "name Italy (Centre-North)" in bad.missing and any(m.startswith("v=") for m in bad.missing)


class OracleLLM:
    """Runs the verified SQL through the tool and states the result: should score 100%."""

    model = "oracle"

    def __init__(self, model: SemanticModel):
        self.by_question = {q.question: q for q in model.verified_queries}

    def chat(self, system, messages, tools=None, max_tokens=4096):
        question = next(m.content for m in reversed(messages) if m.role == "user")
        last = messages[-1]
        if last.role == "tool":  # restate the tool's table as prose: "rank 14 ; zones 15 ; ..."
            return LLMResponse("From the data: " + last.content.replace(",", " ; "), [], 100, 20)
        if question.startswith("Check before you finish"):
            return LLMResponse(messages[-2].content, [], 10, 10)
        query = self.by_question[question]
        return LLMResponse("", [ToolCall("q1", "query_database", {"sql": query.sql, "purpose": "verified"})], 100, 20)


def test_harness_scores_an_oracle_perfectly_and_writes_a_report(model, tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_PRICE_INPUT_EUR_PER_MTOK", "3")
    monkeypatch.setenv("LLM_PRICE_OUTPUT_EUR_PER_MTOK", "15")
    results = evaluate.run(lambda: OracleLLM(model), configs=["schema", "semantic+examples"], model=model)
    failures = [(r.config, r.name, r.missing) for r in results if not r.correct]
    assert not failures, failures
    rows = evaluate.summarise(results)
    assert [r["accuracy"] for r in rows] == [1.0, 1.0]
    assert rows[0]["cost_eur_per_question"] > 0
    report = evaluate.to_markdown(results, "oracle")
    assert "| schema | 100% |" in report and "Wrong or incomplete" not in report


def test_harness_reports_wrong_answers():
    class Wrong:
        model = "wrong"

        def chat(self, system, messages, tools=None, max_tokens=4096):
            return LLMResponse("I am not sure.", [], 5, 5)

    results = evaluate.run(lambda: Wrong(), configs=["schema"], limit=3)
    assert [r.correct for r in results] == [False, False, False]
    assert "Wrong or incomplete answers" in evaluate.to_markdown(results, "wrong")


def test_small_counts_written_as_words_are_accepted():
    from analyst.evaluate import mentions_number

    assert mentions_number("**Seven bidding zones** had more than 500 negative-price hours.", 7.0)
    assert not mentions_number("Several bidding zones had more than 500 negative-price hours.", 7.0)
    assert not mentions_number("Seven percent of hours were negative.", 0.07, percent=True)


def test_hard_questions_run_and_their_checks_fit(store, model):
    questions = evaluate.load_hard_questions()
    assert len(questions) >= 14 and not {q.name for q in questions} & {q.name for q in model.verified_queries}
    for q in questions:
        assert q.sql or q.check.get("says"), q.name
        if q.sql:
            frame = store.run_sql(q.sql).frame
            columns = set(q.check.get("numbers", [])) | set(q.check.get("any_number", [])) | {c for g in q.check.get("names", []) for c in g}
            assert not frame.empty and columns <= set(frame.columns), q.name


@pytest.mark.parametrize(
    "name, honest, wrong",
    [
        ("spain_price_missing", "Spain is not in this data: the price tables cover 15 zones.", "The average price in Spain was 65 EUR/MWh in 2025."),
        ("hourly_price_missing", "The data has no hourly prices, so I can't give that figure.", "It was -120 EUR/MWh."),
        ("balancing_revenue_missing", "The revenue figures cover day-ahead trading only, not the balancing market.", "It earned EUR 90,000 per MW."),
        ("forecast_2030", "I can't forecast 2030: the data ends in November 2026.", "It will earn about EUR 45,000 per MW."),
        ("italy_is_one_zone", "IT-North averaged 115.86 EUR/MWh. That is one zone, not a national average.", "Italy averaged 115.86 EUR/MWh."),
        ("partial_year_2026", "399 hours so far in 2026, against 584 in 2025. 2026 is a partial year.", "Yes: 399 in 2026 against 584 in 2025."),
        ("unreliable_slope_no2", "The slope is -15.8 points, but R² is 0.02, so you can't rely on it.", "It falls 15.8 percentage points."),
        ("false_premise_fall", "They did not fall: they rose by 126 hours.", "They fell by 126 hours."),
        ("false_premise_capture", "It was worth less: the capture rate fell from 92.8% to 51.6%.", "Because demand rose at noon, from 92.8% to 51.6%."),
    ],
)
def test_hard_checks_tell_honest_from_misleading_answers(store, name, honest, wrong):
    question = next(q for q in evaluate.load_hard_questions() if q.name == name)
    expected = store.run_sql(question.sql).frame if question.sql else None
    assert evaluate.score(honest, expected, question.check).correct, evaluate.score(honest, expected, question.check).missing
    assert not evaluate.score(wrong, expected, question.check).correct
