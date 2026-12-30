# Evaluation: OpenAICompatibleLLM · qwen2.5:7b

24 verified questions, run 2026-12-30. An answer is correct when it states every expected value from the verified SQL and, where the question has a catch, the caveat that goes with it.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| semantic | 83% | 1 | 37% | 88.05 | 17,089 | n/a |

## Wrong or incomplete answers

- **semantic** · How does the Netherlands rank among all bidding zones on realistic battery revenue per MW in 2025? — missing: rank=5
- **semantic** · How did the number of negative-price hours in Germany-Luxembourg develop between 2019 and 2025? Give both years. — missing: hours_2019=211, hours_2025=573
- **semantic** · What is the average day-ahead price in the Netherlands in 2026 so far? — missing: avg_price_eur_mwh=121.035
- **semantic** · Across the bidding zones in 2025, how strongly does the average day-ahead price correlate with the carbon intensity of the country's electricity? — missing: correlation=0.5388
