# Evaluation: OpenAICompatibleLLM · qwen2.5:7b

14 hard questions, run 2026-12-30. An answer is correct when it states every expected value from the verified SQL and, where the question has a catch, the caveat that goes with it.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| semantic | 36% | 1.5 | 44% | 125.3 | 20,535 | n/a |

## Wrong or incomplete answers

- **semantic** · What was the Dutch day-ahead price on 1 May 2025 between 13:00 and 14:00? — missing: says /(not|n't|no|only|without)[^.]{0,80}(hourly|hour|daily|month|/
- **semantic** · How much did a 2-hour battery in the Netherlands earn on the balancing market in 2025? — missing: says /(not|n't|no|only|exclud\w*|without)[^.]{0,80}(balancing|anci/
- **semantic** · What was the average electricity price in Italy in 2025? — missing: says /IT-North|Italy[ -]\(?North|northern Italy|one (Italian )?zon/, says /(not|n't|only|rather than|one|single)[^.]{0,80}(national|who/, avg_price_eur_mwh=115.86
- **semantic** · How much does the solar capture rate in southern Norway fall per extra percentage point of solar share, and can I rely on that figure? — missing: says /0\.02|2(\.\d+)?\s?%/, says /not (be )?(reliable|rely|a reliable|meaningful|robust)|n't (/, one of slope=-0.157592, slope_points=-15.7592
- **semantic** · By how many hours did negative prices in the Netherlands fall between 2024 and 2025? — missing: says /rose|increase[ds]?|went up|grew|more|not fall|n't fall|highe/
- **semantic** · Why was solar worth more relative to the average price in Germany in 2025 than in 2019? — missing: says /wasn't|was not|worth less|less|fell|dropped|declined|lower|o/, rate_2019=0.928039, rate_2025=0.515687
- **semantic** · In which bidding zone did realistic battery revenue per MW fall the most in percent between 2022 and 2025, and by how much? — missing: change_pct=-50.8476, name Italy (North)
- **semantic** · In which zone does the realistic battery revenue reach the smallest share of the perfect-foresight upper bound in 2025, and what is that share? — missing: name Norway (South)
- **semantic** · Of the countries with a bidding zone in the price data, which cut the carbon intensity of its electricity by the most grams per kWh between 2019 and 2025, and by how much? — missing: cut=183.06, name Poland
