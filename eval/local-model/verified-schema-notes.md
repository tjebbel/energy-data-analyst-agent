# Evaluation: OpenAICompatibleLLM · qwen2.5:7b

24 verified questions, run 2026-12-30. An answer is correct when it states every expected value from the verified SQL and, where the question has a catch, the caveat that goes with it.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| schema | 75% | 1 | 26% | 60.7 | 11,920 | n/a |

## Wrong or incomplete answers

- **schema** · By how much did the Dutch solar capture rate change between 2019 and 2025? — missing: one of change_pct_points=-32.6289, change_relative_pct=-34.6529
- **schema** · How does the Netherlands rank among all bidding zones on realistic battery revenue per MW in 2025? — missing: rank=5
- **schema** · On how many days in 2025 did a battery in the Netherlands earn a daily margin above 100 euro per MW? — missing: days_margin_above_100=285
- **schema** · What is the average day-ahead price in the Netherlands in 2026 so far? — missing: avg_price_eur_mwh=121.035
- **schema** · Which European country was the largest net exporter of electricity in 2025, and how much did it export on balance? — missing: net_exports_twh=93.32, name France
- **schema** · Across the bidding zones in 2025, how strongly does the average day-ahead price correlate with the carbon intensity of the country's electricity? — missing: correlation=0.5388
