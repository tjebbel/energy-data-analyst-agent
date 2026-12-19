"""Rebuild the demo tables in data/demo from tjebbel/solar-storage-investment-lab.

The source repo computes market metrics for 37 European bidding zones from day-ahead
prices and generation data. This script downloads a few of its published tables,
gives the columns English snake_case names and writes them to data/demo/.

Run:  python scripts/build_demo_data.py
"""
from __future__ import annotations

import io
import urllib.request
from pathlib import Path

import pandas as pd

SOURCE = "https://raw.githubusercontent.com/tjebbel/solar-storage-investment-lab/main/tableau/data_en/{}.csv"
OUT = Path(__file__).resolve().parents[1] / "data" / "demo"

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
            "Lijn": "fitted_capture_rate",
            "Helling (per procentpunt)": "slope_per_pct_point",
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


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, (source_table, columns) in TABLES.items():
        df = fetch(source_table)
        missing = set(columns) - set(df.columns)
        if missing:
            raise SystemExit(f"{source_table}: columns not found in source: {sorted(missing)}")
        df = df[list(columns)].rename(columns=columns)
        df.to_csv(OUT / f"{name}.csv", index=False)
        print(f"{name:24s} {len(df):5d} rows  <- {source_table}")


if __name__ == "__main__":
    main()
