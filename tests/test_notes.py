"""Notes that travel with a query result: values that are not in the data, and caveats from the semantic model."""
import pandas as pd
from fakes import ScriptedLLM

from analyst.agent import AnalystAgent
from analyst.data import DataStore
from analyst.llm import ToolCall
from analyst.notes import Note, filters, notes_for
from analyst.semantic import SemanticModel
from analyst.tools import AnalysisSession


def ask_database(store, sql, semantic=True) -> str:
    session = AnalysisSession(store)
    AnalystAgent(ScriptedLLM([]), session, semantic=SemanticModel.load() if semantic else None)
    return session.execute(ToolCall("1", "query_database", {"sql": sql, "purpose": "test"}))


def test_filters_are_read_from_the_query_not_its_text():
    tables, found = filters("WITH a AS (SELECT * FROM zone_year z WHERE z.\"zone\" = 'NL' AND 2025 = year) SELECT 'zone = x' FROM a WHERE year IN (2024, 2026)")
    assert "zone_year" in tables
    assert set(found) == {("zone", "NL"), ("year", "2025"), ("year", "2024"), ("year", "2026")}


def test_a_value_that_is_not_in_the_data_is_named(store):
    output = ask_database(store, "SELECT avg_price_eur_mwh FROM zone_year WHERE zone_name = 'Spain' AND year = 2025", semantic=False)
    assert "zone_name = 'Spain' does not occur in zone_year" in output and "Netherlands" in output and "do not fill in a number" in output
    assert "year = '2030' does not occur" in ask_database(store, "SELECT AVG(battery_revenue_eur_per_mw) FROM zone_year WHERE zone = 'NL' AND year = 2030", semantic=False)
    assert "Important" not in ask_database(store, "SELECT * FROM zone_year WHERE zone = 'NL' AND year = 2025.0", semantic=False)


def test_a_partial_year_and_a_partial_country_come_with_their_caveat(store):
    assert "partial year" in ask_database(store, "SELECT negative_price_hours FROM zone_year WHERE zone = 'NL' AND year IN (2025, 2026)")
    assert "partial year" in ask_database(store, "SELECT year, negative_price_hours FROM zone_year WHERE zone = 'NL' ORDER BY year DESC LIMIT 2")  # only in the result
    assert "not a national average" in ask_database(store, "SELECT avg_price_eur_mwh FROM zone_year WHERE zone = 'IT-North' AND year = 2025")
    assert "Important" not in ask_database(store, "SELECT zone, avg_price_eur_mwh FROM zone_year WHERE year = 2025")  # an overview of all zones
    assert "Important" not in ask_database(store, "SELECT year FROM ppa_vs_merchant LIMIT 1")


def test_columns_the_query_makes_and_long_lists_give_no_false_alarm():
    store = DataStore()
    store.add_dataframe("orders", pd.DataFrame({"id": range(6000), "day": pd.to_datetime("2026-01-01") + pd.to_timedelta(range(6000), unit="D")}))
    assert "Important" not in ask_database(store, "SELECT * FROM (SELECT id, 'big' AS size FROM orders) WHERE size = 'small'", semantic=False)
    assert "Important" not in ask_database(store, "SELECT * FROM orders WHERE id = 999999", semantic=False)  # too many ids to list or to be sure


def test_every_note_in_the_demo_model_is_about_existing_values(store):
    for note in SemanticModel.load().notes:
        for value in note.values:
            assert any(store.run_sql(f"SELECT 1 FROM {t} WHERE CAST({note.column} AS VARCHAR) = '{value}'").frame.size for t in note.tables), value


def test_a_year_stored_as_a_decimal_still_gets_its_note():
    store = DataStore()
    store.add_dataframe("yearly", pd.DataFrame({"year": [2025.0, 2026.0, None], "v": [1, 2, 3]}))  # an empty cell makes the column decimal
    sql = "SELECT year, v FROM yearly"
    known = [Note("2026 is not complete.", ("yearly",), "year", ("2026",))]
    assert notes_for(store, sql, store.run_sql(sql).frame, known) == ["2026 is not complete."]
