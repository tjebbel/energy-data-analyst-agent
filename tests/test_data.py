import io
import sqlite3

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


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM '{path}'",
        'SELECT * FROM "{path}"',
        "SELECT * FROM read_csv/**/('{path}')",
        "SELECT * FROM \"read_text\"('{path}')",
        "SELECT (SELECT count(*) FROM glob('/etc/*')) AS files",
        "WITH secret AS (SELECT 1) SELECT * FROM secret, '{path}'",
        "SELECT * FROM duckdb_settings/**/()",
        "SELECT current_setting('home_directory')",
        "SELECT * FROM query('SELECT 1')",
        "SELECT * FROM information_schema.tables",
        "SELECT * FROM frame",
    ],
)
def test_files_settings_and_unknown_tables_are_out_of_reach(store, tmp_path, sql):
    secret = tmp_path / "secret.csv"
    secret.write_text("name,amount\nx,42\n")
    with pytest.raises(SQLRejected):
        store.run_sql(sql.format(path=secret))


def test_the_query_connection_has_no_file_access_even_without_the_check(store, tmp_path):
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    assert store.locked
    with pytest.raises(duckdb.PermissionException):
        store.con.execute(f"SELECT * FROM '{secret}'")
    with pytest.raises(duckdb.Error):
        store.con.execute("SET enable_external_access = true")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT zone FROM zone_year LIMIT 1 -- a comment at the end",
        "FROM Zone_Year LIMIT 1",
        "SELECT * FROM main.zone_year LIMIT 1",
        "SUMMARIZE zone_year",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 3) SELECT * FROM t",
        "SELECT z.zone, u FROM zone_year z, unnest([1, 2]) t(u) LIMIT 1",
        "SELECT * FROM (PIVOT (SELECT zone, year, solar_capture_rate FROM zone_year) ON year IN (2024, 2025) USING first(solar_capture_rate))",
    ],
)
def test_ordinary_sql_passes_the_check(store, sql):
    assert len(store.run_sql(sql).frame) > 0


def test_pivot_without_values_gets_a_hint(store):
    with pytest.raises(SQLRejected, match="list its values"):
        store.run_sql("PIVOT zone_year ON year USING sum(avg_price)")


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


def test_uploads_leave_no_copy_behind(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    upload = io.BytesIO(b"a,b\n1,2\n")
    upload.name = "../../customers.csv"
    assert DataStore().add_csv(upload).name == "customers"
    assert list(tmp_path.iterdir()) == []


def test_attached_sqlite_stays_readable_after_the_lock(tmp_path):
    path = tmp_path / "shop.sqlite"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE orders (id INTEGER, amount REAL)")
    con.execute("INSERT INTO orders VALUES (1, 10.0), (2, 32.5)")
    con.commit()
    con.close()
    s = DataStore()
    try:
        s.attach_database(str(path), "shop")
    except duckdb.IOException as exc:  # the sqlite extension is downloaded on first use
        pytest.skip(f"no network for the DuckDB extension: {str(exc)[:60]}")
    assert s.locked
    assert s.run_sql("SELECT sum(amount) AS total FROM shop.orders").frame.iloc[0]["total"] == 42.5


def test_attach_database_read_only(tmp_path):
    path = tmp_path / "shop.duckdb"
    con = duckdb.connect(str(path))
    con.execute("CREATE TABLE orders AS SELECT * FROM (VALUES (1, 10.0), (2, 32.5)) t(id, amount)")
    con.close()
    s = DataStore()
    s.load_demo()
    attached = s.attach_database(str(path), "shop")
    assert [t.name for t in attached] == ["shop.orders"]
    assert s.locked
    assert s.run_sql("SELECT count(*) AS n FROM zone_year").frame.iloc[0]["n"] == 120  # loaded tables move along
    assert s.run_sql("SELECT sum(amount) AS total FROM shop.orders").frame.iloc[0]["total"] == 42.5
    with pytest.raises(SQLRejected):
        s.run_sql("DELETE FROM shop.orders")
    with pytest.raises(ValueError, match="taken"):
        s.attach_database(str(path), "shop")
    with pytest.raises(FileNotFoundError):
        s.attach_database(str(tmp_path / "typo.duckdb"), "other")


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
