import io

import duckdb
import pytest

from analyst.data import DataStore, SQLRejected, safe_identifier, validate_sql


def test_demo_tables_load_with_descriptions(store):
    assert {"zone_year", "zone_month", "battery_arbitrage", "solar_cannibalisation", "ppa_vs_merchant", "country_electricity"} <= set(store.tables)
    zone_year = store.tables["zone_year"]
    assert zone_year.rows == 120
    assert "solar_capture_rate" in zone_year.column_descriptions
    prompt = store.schema_prompt()
    assert "### zone_year" in prompt and "Sample rows:" in prompt


def test_select_returns_frame(store):
    result = store.run_sql(
        "SELECT zone_name, negative_price_hours FROM zone_year WHERE zone = 'NL' AND year = 2025"
    )
    assert result.frame.iloc[0]["negative_price_hours"] == 584
    assert not result.truncated


def test_row_limit_marks_truncation(store):
    result = store.run_sql("SELECT * FROM zone_month", max_rows=100)
    assert len(result.frame) == 100 and result.truncated


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE zone_year",
        "INSERT INTO zone_year SELECT * FROM zone_year",
        "SELECT 1; SELECT 2",
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_parquet('https://example.com/x.parquet')",
        "COPY zone_year TO 'out.csv'",
        "ATTACH 'other.duckdb' AS other",
        "",
    ],
)
def test_unsafe_sql_is_rejected(sql):
    with pytest.raises(SQLRejected):
        validate_sql(sql)


def test_slow_query_is_interrupted(store):
    with pytest.raises(TimeoutError):
        store.run_sql("SELECT sum(i * i) FROM range(50000000000) t(i)", timeout_s=0.3)


def test_csv_upload_from_file_object():
    s = DataStore()
    upload = io.BytesIO(b"site;kwh\nA;1200\nB;800\n")
    upload.name = "Energy Use 2025.csv"
    info = s.add_csv(upload)
    assert info.name == "energy_use_2025" and info.rows == 2
    assert s.run_sql("SELECT sum(kwh) AS total FROM energy_use_2025").frame.iloc[0]["total"] == 2000


def test_attach_database_read_only(tmp_path):
    path = tmp_path / "shop.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 10.0), (2, 32.5)) t(id, amount)")
    con.close()
    s = DataStore()
    attached = s.attach_database(str(path), "shop")
    assert [t.name for t in attached] == ["shop.orders"]
    assert s.run_sql("SELECT sum(amount) AS total FROM shop.orders").frame.iloc[0]["total"] == 42.5
    with pytest.raises(SQLRejected):
        s.run_sql("DELETE FROM shop.orders")


def test_safe_identifier():
    assert safe_identifier("2025 Sales (EU).csv") == "t_2025_sales_eu"
    assert safe_identifier("zone_year") == "zone_year"


def test_demo_data_holds_only_zones_with_openly_licensed_prices(store):
    open_zones = {"AT", "BE", "CH", "CZ", "DE-LU", "DK1", "DK2", "FR", "HU", "IT-North", "NL", "NO2", "PL", "SE4", "SI"}
    for table in ("zone_year", "zone_month", "battery_arbitrage", "solar_cannibalisation"):
        zones = set(store.run_sql(f"SELECT DISTINCT zone FROM {table}").frame["zone"])
        assert zones == open_zones, table


def test_cannibalisation_line_is_fitted_per_zone(store):
    frame = store.run_sql(
        "SELECT zone, ANY_VALUE(slope_per_pct_point) AS stored, regr_slope(solar_capture_rate, solar_share_pct) AS refitted "
        "FROM solar_cannibalisation GROUP BY zone"
    ).frame
    assert frame["stored"].nunique() == 15
    assert (frame["stored"] - frame["refitted"]).abs().max() < 1e-5
