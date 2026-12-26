# Evaluation: AnthropicLLM · claude-sonnet-5-5

**Previous data version** (37 bidding zones, five tables). The data now holds 15 openly licensed zones and six tables, and has not been evaluated yet. `results.json` keeps the 31 of 60 answers that do not rank or quote the removed zones.

20 verified questions, run 2026-12-25. An answer is correct when it states every expected value from the verified SQL.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| schema | 95% | 2.5 | 0% | 9.4 | 21,761 | n/a |
| semantic | 100% | 2 | 0% | 11.3 | 24,537 | n/a |
| semantic+examples | 95% | 2 | 0% | 10.55 | 27,578 | n/a |

## Wrong or incomplete answers

- **schema** · How many bidding zones had more than 500 negative-price hours in 2025? — missing: zones=7
- **semantic+examples** · How many bidding zones had more than 500 negative-price hours in 2025? — missing: zones=7
