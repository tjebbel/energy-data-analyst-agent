"""Rebuild the demo tables in data/demo from tjebbel/solar-storage-investment-lab.

The source repo computes market metrics for European bidding zones from day-ahead prices and
generation data. This script downloads a few of its published tables, gives the columns English
snake_case names and writes them to data/demo/.

Only bidding zones with openly licensed prices are kept. Energy-Charts publishes day-ahead prices for
the zones in OPEN_PRICE_ZONES under CC BY 4.0 (source: Bundesnetzagentur | SMARD.de) and limits all other
zones, derived data included, to private and internal use.

country_electricity comes from Our World in Data's energy dataset (CC BY 4.0, mainly Ember).

Run:  python scripts/build_demo_data.py
"""
from __future__ import annotations

import io
import urllib.request
from pathlib import Path

import pandas as pd

SOURCE = "https://raw.githubusercontent.com/tjebbel/solar-storage-investment-lab/main/tableau/data_en/{}.csv"
OWID = "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv"
OUT = Path(__file__).resolve().parents[1] / "data" / "demo"

OPEN_PRICE_ZONES = ["AT", "BE", "CH", "CZ", "DE-LU", "DK1", "DK2", "FR", "HU", "IT-North", "NL", "NO2", "PL", "SE4", "SI"]
# Countries whose market average rests on open zones only (Italy would need its other zones too).
OPEN_PRICE_COUNTRIES = ["Germany", "France", "Netherlands", "Belgium", "Hungary", "Poland"]

EUROPE = (
    "AUT BEL BGR CHE CYP CZE DEU DNK ESP EST FIN FRA GBR GRC HRV HUN IRL ITA LTU LUX LVA MLT NLD NOR POL PRT ROU SRB SVK SVN SWE"
).split()
COUNTRY_COLUMNS = {
    "country": "country",
    "iso_code": "country_code",
    "year": "year",
    "electricity_demand": "demand_twh",
    "electricity_generation": "generation_twh",
    "net_elec_imports": "net_imports_twh",
    "solar_share_elec": "solar_share_pct",
    "wind_share_elec": "wind_share_pct",
    "hydro_share_elec": "hydro_share_pct",
    "nuclear_share_elec": "nuclear_share_pct",
    "gas_share_elec": "gas_share_pct",
    "coal_share_elec": "coal_share_pct",
    "carbon_intensity_elec": "carbon_intensity_g_per_kwh",
}

TABLES: dict[str, tuple[str, dict[str, str]]] = {
    "zone_year": (
        "t1_zonejaar",
        {
            "Zone": "zone",
            "Zonenaam": "zone_name",
            "Regio": "region",
            "Landcode": "country_code",
            "Jaar": "year",
            "Heel jaar": "full_year",
            "Gemiddelde prijs": "avg_price_eur_mwh",
            "Capture rate zon": "solar_capture_rate",
            "Negatieve uren": "negative_price_hours",
            "Dagspreiding": "daily_spread_eur_mwh",
            "Batterij-omzet per MW": "battery_revenue_eur_per_mw",
            "Segment": "market_segment",
            "Segment stabiel (aandeel)": "segment_stable_share",
            "Segment zekerheid": "segment_certainty",
        },
    ),
    "zone_month": (
        "t2_land_maand",
        {
            "Zone": "zone",
            "Zonenaam": "zone_name",
            "Landcode": "country_code",
            "Jaar": "year",
            "Maandnummer": "month_number",
            "Maand": "month",
            "Gemiddelde prijs": "avg_price_eur_mwh",
            "Capture rate zon": "solar_capture_rate",
            "Capture rate wind": "wind_capture_rate",
            "Negatieve uren": "negative_price_hours",
            "Dagspreiding": "daily_spread_eur_mwh",
        },
    ),
    "battery_arbitrage": (
        "t55_battery_arbitrage",
        {
            "Zone": "zone",
            "Zone name": "zone_name",
            "Year": "year",
            "Revenue per MW": "revenue_eur_per_mw",
            "Days": "days",
            "Average daily margin EUR/MW": "avg_daily_margin_eur_per_mw",
            "Days with margin above 100": "days_margin_above_100",
            "Storage hours": "storage_hours",
            "Round-trip efficiency": "round_trip_efficiency",
        },
    ),
    "solar_cannibalisation": (
        "t43_kannibalisatie",
        {
            "Zone": "zone",
            "Zonenaam": "zone_name",
            "Landcode": "country_code",
            "Jaar": "year",
            "Zonaandeel %": "solar_share_pct",
            "Capture rate zon": "solar_capture_rate",
            "Gemiddelde prijs": "avg_price_eur_mwh",
            "Negatieve uren": "negative_price_hours",
        },
    ),
    "ppa_vs_merchant": (
        "t62_ppa_vs_merchant",
        {
            "Country": "country",
            "Year": "year",
            "PPA P25 Q4 2025 EUR/MWh": "ppa_p25_q4_2025_eur_mwh",
            "Solar capture price EUR/MWh": "solar_capture_price_eur_mwh",
            "Average price EUR/MWh": "avg_price_eur_mwh",
            "Solar capture rate": "solar_capture_rate",
            "PPA minus capture price": "ppa_minus_capture_price_eur_mwh",
            "Reading": "reading",
            "Source": "source",
        },
    ),
}


def fetch(table: str) -> pd.DataFrame:
    with urllib.request.urlopen(SOURCE.format(table), timeout=30) as response:
        return pd.read_csv(io.BytesIO(response.read()))


def keep_open(df: pd.DataFrame) -> pd.DataFrame:
    if "zone" in df:
        return df[df["zone"].isin(OPEN_PRICE_ZONES)]
    return df[df["country"].isin(OPEN_PRICE_COUNTRIES)]


def add_zone_fit(df: pd.DataFrame) -> pd.DataFrame:
    """Least-squares line of capture rate on solar share, separately for each zone."""
    parts = []
    for _, group in df.groupby("zone", sort=False):
        x, y = group["solar_share_pct"], group["solar_capture_rate"]
        slope = ((x - x.mean()) * (y - y.mean())).sum() / ((x - x.mean()) ** 2).sum()
        parts.append(group.assign(
            fitted_capture_rate=(y.mean() + slope * (x - x.mean())).round(6),
            slope_per_pct_point=round(slope, 6),
            r_squared=round(x.corr(y) ** 2, 4),
        ))
    return pd.concat(parts)


def country_electricity() -> pd.DataFrame:
    with urllib.request.urlopen(OWID, timeout=60) as response:
        df = pd.read_csv(io.BytesIO(response.read()))
    df = df[df["iso_code"].isin(EUROPE) & df["year"].between(2019, 2025)]
    return df[list(COUNTRY_COLUMNS)].rename(columns=COUNTRY_COLUMNS).sort_values(["country", "year"])


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (source_table, columns) in TABLES.items():
        df = fetch(source_table)
        missing = set(columns) - set(df.columns)
        if missing:
            raise SystemExit(f"{source_table}: columns not found in source: {sorted(missing)}")
        df = keep_open(df[list(columns)].rename(columns=columns))
        if name == "solar_cannibalisation":
            df = add_zone_fit(df)
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"{name:24s} {len(df):5d} rows  <- {source_table}")
    df = country_electricity()
    df.to_csv(OUT / "country_electricity.csv", index=False)
    print(f"{'country_electricity':24s} {len(df):5d} rows  <- Our World in Data")


if __name__ == "__main__":
    main()
