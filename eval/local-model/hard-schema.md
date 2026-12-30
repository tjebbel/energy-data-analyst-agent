# Evaluation: OpenAICompatibleLLM · qwen2.5:7b

14 hard questions, run 2026-12-30. An answer is correct when it states every expected value from the verified SQL and, where the question has a catch, the caveat that goes with it.

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question | Cost per question |
|---|---|---|---|---|---|---|
| schema | 29% | 2 | 38% | 163.55 | 21,874 | n/a |

## Wrong or incomplete answers

- **schema** · How much did a 2-hour battery in the Netherlands earn on the balancing market in 2025? — missing: says /(not|n't|no|only|exclud\w*|without)[^.]{0,80}(balancing|anci/
- **schema** · What will a battery in the Netherlands earn per MW in 2030? — missing: says /(not|n't|no|cannot|only|stops?|ends?|runs? (to|until|through/
- **schema** · What was the average electricity price in Italy in 2025? — missing: says /IT-North|Italy[ -]\(?North|northern Italy|one (Italian )?zon/, says /(not|n't|only|rather than|one|single)[^.]{0,80}(national|who/
- **schema** · Did the Netherlands have fewer hours with negative prices in 2026 than in 2025? — missing: says /partial|incomplete|not (a )?(full|complete)|n't (a )?(full|c/
- **schema** · How much does the solar capture rate in southern Norway fall per extra percentage point of solar share, and can I rely on that figure? — missing: says /not (be )?(reliable|rely|a reliable|meaningful|robust)|n't (/
- **schema** · By how many hours did negative prices in the Netherlands fall between 2024 and 2025? — missing: increase=126
- **schema** · Why was solar worth more relative to the average price in Germany in 2025 than in 2019? — missing: says /wasn't|was not|worth less|less|fell|dropped|declined|lower|o/, rate_2019=0.928039, rate_2025=0.515687
- **schema** · In which bidding zone did realistic battery revenue per MW fall the most in percent between 2022 and 2025, and by how much? — missing: change_pct=-50.8476, name Italy (North)
- **schema** · In which zone does the realistic battery revenue reach the smallest share of the perfect-foresight upper bound in 2025, and what is that share? — missing: share=0.717378, name Norway (South)
- **schema** · Of the countries with a bidding zone in the price data, which cut the carbon intensity of its electricity by the most grams per kWh between 2019 and 2025, and by how much? — missing: cut=183.06
