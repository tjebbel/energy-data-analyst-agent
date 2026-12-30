"""The report for someone who did not run the app, and the first draft of a semantic model."""
import pandas as pd
import pytest
import yaml
from fakes import ScriptedLLM, answer, call

from analyst.agent import AnalystAgent
from analyst.cli import main
from analyst.data import DataStore
from analyst.draft import draft_model
from analyst.report import _table, build, markdown
from analyst.semantic import SemanticModel
from analyst.tools import AnalysisSession

SALES = "order_id,customer_id,date,region,amount,discount_rate\n1,10,2024-01-05,North,120.5,0.1\n2,11,2024-06-15,South,80,0.0\n3,10,2025-02-01,North,-20,0.05\n4,12,2025-09-30,East,310,\n"
CUSTOMERS = "customer_id,Name,segment\n10,A,Retail\n11,B,Retail\n12,C,Wholesale\n"


@pytest.fixture()
def analysis(store):
    script = ScriptedLLM([
        call("query_database", sql="SELECT zone_name, negative_price_hours FROM zone_year WHERE year = 2025", purpose="hours <per> zone"),
        call("make_chart", result_id="r1", kind="bar", x="zone_name", y=["negative_price_hours"], title="Hours", subtitle="zone_year"),
        answer("The Netherlands had **584** hours.\n\n| Zone | Hours |\n|---|---|\n| NL | 584 |\n\n- see `r1`\n- <img src=x onerror=alert(1)>"),
    ])
    session = AnalysisSession(store)
    return session, AnalystAgent(script, session).ask("How many negative hours? <script>alert(1)</script>")


def test_report_shows_answer_chart_and_calculations(analysis):
    session, result = analysis
    page = build([("How many negative hours?", result)], session, "test-model")
    for part in ("<strong>584</strong>", "<td>584</td>", "<li>see <code>r1</code></li>", "1 calculation", "FROM zone_year WHERE year = 2025", "chart-c1", "test-model"):
        assert part in page, part
    assert "zone_year</strong>: 120 rows" in page and "country_electricity" not in page  # only the data that was used
    assert "https://cdn" not in page.lower().split("plotly.js")[0]  # opens without a connection


def test_report_puts_no_foreign_code_on_the_page(analysis):
    session, result = analysis
    page = build([("How many? <script>alert(1)</script>", result)], session, "m")
    assert "<script>alert(1)" not in page and "<img src=x" not in page and "hours &lt;per&gt; zone" in page


def test_report_warns_about_numbers_without_a_source(analysis):
    session, result = analysis
    result.unverified = ["75,000"]
    assert "Not found in any calculation below" in build([("q", result)], session, "m")


def test_markdown_subset():
    assert markdown("# Title\n1. one\n2. two\n\ntext *so* 2 * 3 * 4") == "<h3>Title</h3>\n<ol>\n<li>one</li>\n<li>two</li>\n</ol>\n<p>text <em>so</em> 2 * 3 * 4</p>"
    assert "<a" not in markdown("[click](javascript:alert(1))")
    assert "<td>x | y</td><td>2</td></tr>" in markdown("| a | b |\n|---|---|\n| x \\| y | 2 |")


def test_report_values_are_precise_enough_to_check():
    page = _table(pd.DataFrame({"v": [999.96, 123.456, 1234.56, 2500000.0, 0.000012345, float("inf")]}))
    for shown in ("999.96", "123.456", "1,234.56", "2,500,000", "1.2345e-05", "inf"):
        assert f"<td>{shown}</td>" in page, shown


def test_report_numbers_the_calculations_without_gaps(store):
    script = ScriptedLLM([
        call("query_database", sql="SELECT zone_name, negative_price_hours FROM zone_year WHERE year = 2025", purpose="first"),
        call("make_chart", result_id="r1", kind="bar", x="zone_name", y=["negative_price_hours"], title="Hours", subtitle="s"),
        call("query_database", sql="SELECT count(*) AS n FROM zone_year", purpose="second"),
        answer("Done."),
    ])
    session = AnalysisSession(store)
    page = build([("q", AnalystAgent(script, session).ask("q"))], session, "m")
    assert "1. first" in page and "2. second" in page and "2 calculations" in page


@pytest.fixture()
def own_data(tmp_path):
    (tmp_path / "sales.csv").write_text(SALES)
    (tmp_path / "customers.csv").write_text(CUSTOMERS)
    return tmp_path


def test_draft_model_describes_what_the_data_shows(own_data):
    store = DataStore()
    store.add_csv(own_data / "sales.csv")
    store.add_csv(own_data / "customers.csv")
    text = draft_model(store)
    raw = yaml.safe_load(text)
    rules = " ".join(raw["rules"])
    for fact in ("negative values", "empty in 25%", "2025 is not a complete year", "share customer_id: 3 of 3"):
        assert fact in rules, fact
    metrics = {m["name"]: m for m in raw["metrics"]}
    assert set(metrics) == {"total_amount", "average_discount_rate"}  # ids are not measures
    assert metrics["average_discount_rate"]["unit"] == "ratio (show as %)"
    assert raw["verified_queries"] == [] and len(raw["draft_queries"]) == 4 and "East,310" in text


def test_the_draft_loads_and_unchecked_queries_are_not_examples(own_data, tmp_path, capsys):
    out = tmp_path / "model.yaml"
    args = ["draft-model", "--csv", str(own_data / "sales.csv"), "--out", str(out)]
    assert main(args) == 0 and "points to check" in capsys.readouterr().out
    model = SemanticModel.load(out)
    assert model.verified_queries == [] and "total_amount" in model.prompt_section()
    out.write_text(out.read_text() + "# my edits\n")
    assert main(args) == 1 and "# my edits" in out.read_text()  # never overwrites


def test_draft_model_on_the_demo_data_runs(store):
    raw = yaml.safe_load(draft_model(store))
    assert any("zone_year and zone_month share zone" in rule or "zone_month and zone_year share zone" in rule for rule in raw["rules"])
    assert not any(m["name"] == "total_solar_capture_rate" for m in raw["metrics"])  # rates are averaged, not summed


def test_draft_model_reads_column_names_by_the_word():
    store = DataStore()
    n = range(1, 7)
    store.add_dataframe("plants", pd.DataFrame({
        "electricity_generated_mwh": [100.0, 250, 300, 120, 90, 70], "energy_usage": [10.0, 20, 30, 40, 55, 60],
        "interest_rate": [0.1, 0.2, 0.3, 0.1, 0.5, 0.6], "UnitPrice": [1.5, 2, 3, 4, 5, 9], "unitprice2": [1.5, 2, 3, 4, 5, 8],
        "eur_per_mwh": [40.0, 50, 60, 70, 80, 95], "row": pd.array(list(n), dtype="int32"),
    }))
    names = {m["name"] for m in yaml.safe_load(draft_model(store))["metrics"]}
    assert names == {"total_electricity_generated_mwh", "total_energy_usage", "average_interest_rate", "average_unitprice", "average_unitprice2", "average_eur_per_mwh"}


def test_draft_model_quotes_names_that_are_sql_words():
    store = DataStore()
    store.add_dataframe("order", pd.DataFrame({"group": ["a", "b", "a"], "order": [1.5, 2.5, 9.0]}))
    raw = yaml.safe_load(draft_model(store))
    assert raw["metrics"][0]["expr"] == 'sum("order")'
    for query in raw["draft_queries"]:
        assert len(store.run_sql(query["sql"]).frame)  # every drafted query runs
