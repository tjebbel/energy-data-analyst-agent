# Evaluation: OpenAICompatibleLLM · qwen2.5:7b

24 verified questions, run 2026-12-29. An answer is correct when it states every expected value from the verified SQL and, where the question has a catch, the caveat that goes with it.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| semantic | 79% | 1 | 25% | 129.25 | 14,405 | n/a |

## Wrong or incomplete answers

- **semantic** · By how much did the Dutch solar capture rate change between 2019 and 2025? — missing: one of change_pct_points=-32.6289, change_relative_pct=-34.6529
- **semantic** · How does the Netherlands rank among all bidding zones on realistic battery revenue per MW in 2025? — missing: rank=5
- **semantic** · How did the number of negative-price hours in Germany-Luxembourg develop between 2019 and 2025? Give both years. — missing: hours_2019=211, hours_2025=573
- **semantic** · What is the average day-ahead price in the Netherlands in 2026 so far? — missing: avg_price_eur_mwh=121.035
- **semantic** · What share of Dutch electricity generation came from solar in 2025? — missing: solar_share_pct=21.111
