# Energy Data Analyst Agent

**Ask a question about energy-market data in plain English. The agent writes the SQL, runs the Python, draws the chart and checks its own numbers.**

![tests](https://github.com/tjebbel/energy-data-analyst-agent/actions/workflows/ci.yml/badge.svg)

**[See recorded answers to all 24 evaluation questions](https://huggingface.co/spaces/Tjebbe/energy-data-analyst-agent)** (recordings; the page does not call a model).

It ships with six tables: power prices, the value of solar and battery revenue for the 15 European bidding zones with openly licensed prices (2019 to November 2026), and the electricity mix of 31 countries. A semantic model defines their metrics, and 24 verified questions evaluate the agent. It works just as well on your own CSV files or a database.

> *"How does the Netherlands rank among the zones on realistic battery revenue per MW in 2025? Show a chart."*
>
> The agent queries `zone_year`, ranks the 15 zones, draws a bar chart with the Netherlands in orange, and answers with the numbers and the result ids they came from. Click **How I got this** to see every SQL query and Python cell.

**In short**

| Question | Answer so far |
|---|---|
| How often is it right? | A frontier model answered all 24 verified questions correctly; a free 7B model 18 to 20 of them, and 4 or 5 of 14 [hard ones](#measured-results) |
| Does the semantic model help? | No gain measured yet. The hard questions still have to be run with a frontier model |
| Is it safe to run model-written code? | On macOS the kernel keeps that code away from your files and the network; for more than one user, use the Docker executor ([security](#security)) |

## What makes it more than a demo

| Problem with AI analysts | What this project does | Where |
|---|---|---|
| Text-to-SQL looks great on benchmarks and gets worse on real business data, and it fails quietly: a wrong column still returns a confident number | A **semantic model** gives the agent agreed metric definitions, units, synonyms and rules, plus **verified queries** as worked examples | [`data/demo/semantic_model.yaml`](data/demo/semantic_model.yaml), [`analyst/semantic.py`](analyst/semantic.py) |
| Nobody knows how often the answers are right | `analyst eval` checks the agent against the 24 verified queries by running their SQL, in three configurations, with steps, tokens and cost | [`analyst/evaluate.py`](analyst/evaluate.py) |
| Model-written Python is untrusted code: a prompt injection can turn it into an attack | The code runs in a separate process with no secrets, resource limits and an audit hook that blocks processes, network, native libraries and any file outside its folder; on macOS the kernel enforces the file and network limits as well (`sandbox-exec`). Or it runs in a locked-down container | [`analyst/sandbox.py`](analyst/sandbox.py), [`tests/test_sandbox_security.py`](tests/test_sandbox_security.py) |
| LLMs make arithmetic slips | Every number in the answer must appear in a tool result; if not, the agent has to verify it with a tool | [`analyst/numbers.py`](analyst/numbers.py) |

## How it works

```mermaid
flowchart TD
    Q["User question<br/>plain-language data ask"] --> O["Agent orchestrator<br/>plans analysis steps"]
    S["Semantic model<br/>definitions, rules,<br/>verified queries"] -.-> O
    O --> D["Query database<br/>SQL against source data"]
    O --> P["Run code<br/>stats, transforms, models"]
    O --> C["Generate chart<br/>plots and tables"]
    D --> I["Interpret results<br/>finds patterns, checks numbers"]
    P --> I
    C --> I
    I -. "may re-analyze" .-> O
    I --> A["Answer + visualization"]
```

| Box in the diagram | Where it lives | What it does |
|---|---|---|
| Agent orchestrator | [`analyst/agent.py`](analyst/agent.py) | Tool-calling loop: the LLM picks a tool, sees the result, decides the next step (max 10) |
| Semantic model | [`analyst/semantic.py`](analyst/semantic.py) | Metric definitions and rules in the prompt; the three verified queries most similar to the question as examples |
| Notes with a result | [`analyst/notes.py`](analyst/notes.py) | Code reads the query: a filter on a value that is not in the data, a partial year, or one zone that stands for part of a country comes back as a note next to the numbers |
| Report and draft | [`analyst/report.py`](analyst/report.py), [`analyst/draft.py`](analyst/draft.py) | An analysis as one HTML file with its calculations; a first draft of a semantic model from the data |
| Query database | [`analyst/data.py`](analyst/data.py) | Every source becomes a DuckDB table. Only single `SELECT` statements on loaded tables, checked on the parsed query; the connection itself has no file or URL access; 30 s timeout, row limit |
| Run code | [`analyst/sandbox.py`](analyst/sandbox.py) | Python away from the app, with layered limits (see Security) |
| Generate chart | [`analyst/charts.py`](analyst/charts.py) | Plotly charts with a title, a subtitle (unit and source) and one highlighted category in orange |
| Interpret results, checks numbers | [`analyst/numbers.py`](analyst/numbers.py) | Numbers in the answer must come from tool results |
| Interface | [`app.py`](app.py), [`analyst/cli.py`](analyst/cli.py) | Streamlit chat app and a command line |

## The semantic model, by example

The demo data has two battery revenue columns. `zone_year.battery_revenue_eur_per_mw` is a realistic estimate: each day's trades are planned on yesterday's prices. `battery_arbitrage.revenue_eur_per_mw` is the perfect-foresight upper bound. For the Netherlands in 2025 they are €61,041 and €71,110 per MW, 16% apart. An agent that only sees column names picks one at random and reports it with confidence. The semantic model states the difference as a rule, so the agent uses the right one and says which.

The same file holds rules such as "annual comparisons use complete years only" and "rates are ratios: report them as percentages, and changes as percentage points", synonyms ("value factor" means capture rate), and 24 verified queries. Snowflake Cortex Analyst and dbt's semantic layer use the same two ideas; in dbt's 2026 benchmark, the semantic layer raised accuracy on the same questions from 90% to 98% for a frontier model, and its failures became refusals instead of wrong numbers.

## Evaluation

```bash
analyst eval                                  # all 24 questions, 3 configurations
analyst eval --questions hard --configs schema,semantic --out eval/hard
analyst eval --configs semantic+examples --limit 5
```

Each verified query has a question and reviewed SQL. The harness runs the SQL, asks the agent the question, and counts the answer as correct when it states every expected value (at the precision the answer shows; ratios may appear as percentages) and names the expected zones or countries. The agent may take any route to get there. Three configurations show what each layer adds:

| Configuration | The agent sees |
|---|---|
| `schema` | table and column descriptions with sample rows |
| `semantic` | plus metric definitions and rules |
| `semantic+examples` | plus the three most similar verified queries, with the question under test left out |

Results go to `eval/results.md` and `eval/results.json`: accuracy, median steps, tool error rate, median latency, tokens and cost per question. Set `LLM_PRICE_INPUT_EUR_PER_MTOK` and `LLM_PRICE_OUTPUT_EUR_PER_MTOK` in `.env` to see cost. With `LLM_PROVIDER=ollama` the evaluation runs free on your own machine.

The harness itself is tested without an API key: a scripted model that runs the verified SQL scores 100%, a model that guesses scores 0%, and every verified query is checked to run and return the columns its check needs.

### Measured results

Run on 26 December 2026 with `claude-sonnet-5-5`, all 24 questions in each configuration ([`eval/results.md`](eval/results.md), every answer in [`eval/results.json`](eval/results.json)):

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question |
|---|---|---|---|---|---|
| `schema` | 100% (24 of 24) | 2 | 0% | 9.6 | 23,561 |
| `semantic` | 100% (24 of 24) | 2 | 0% | 10.0 | 31,076 |
| `semantic+examples` | 100% (24 of 24) | 2 | 0% | 12.5 | 30,415 |

How to read this:

* **A perfect score mostly says the set is too easy.** Six clean tables and 24 questions with one clear answer do not challenge a frontier model. The three configurations cannot be told apart: schema descriptions alone are enough here, and the semantic model adds about a third more tokens without a measurable gain. It should matter more with a weaker model, a larger schema or ambiguous questions; this run does not show it. A harder set now exists for that (`analyst eval --questions hard`): 14 questions the data cannot answer, with a false premise, with a hidden catch such as a partial year, or with several steps. A frontier model has not been run on it yet.
* **Correct is not the same as well written.** In roughly half of the 72 answers, the agent talked about its own checking: "my earlier answer", "the figure you flagged", "corrected answer". The user never saw that earlier answer. It came from the number check, which sends unverified figures back to the model. The check now asks for a clean final answer that leaves its own work out. A rerun of the `semantic` configuration the same day again scored 24 of 24, and the number of such answers fell from 14 to 1 ([`eval/clean_answers/`](eval/clean_answers/results.json)). The table above was recorded before the change.
* **The number check still flagged 10 of the 72 answers** after that second round. Some are harmless, such as the "22" in "2021-22" or the "37" in a table description. They have not all been sorted into slips and false alarms.
* **An earlier run found an error in the data.** On 25 December the same model scored 95%, 100% and 95% on 20 questions and an older dataset of 37 zones. Both misses were the checker's: it looked for the digit 7 where the agent wrote "Seven", and it now accepts number words. More important, one verified value was wrong. The table stored one slope for all of Europe (-0.0113) in a column labelled as fitted per zone. The agent repeated it, but also refitted the line and reported -0.0161 for the Netherlands. The column is now fitted per zone, a test refits it, and -0.0161 is the correct value. Verified queries are only as good as the check behind them: the SQL had been checked, the column had not.
* **A free local model shows what the frontier model hides.** On 29 and 30 December the open model `qwen2.5:7b` ran the same questions through Ollama on a GitHub machine ([workflow](.github/workflows/local-model.yml), results in [`eval/local-model/`](eval/local-model)):

  | Prompt | Verified (24) | Hard (14) |
  |---|---|---|
  | `schema`, tables and columns only | 20 (83%) | 4 (29%) |
  | `semantic`, first run | 19 (79%) | 5 (36%) |
  | `semantic`, second run | 18 (75%) | 4 (29%) |
  | `schema`, with notes at the result | 18 (75%) | 5 (36%) |
  | `semantic`, with notes at the result | 20 (83%) | 5 (36%) |

  On the hard set it mostly misses the catch, for example that 2026 is a partial year. So the hard questions are hard for a small model, and a local model is not a safe default for this agent.
* **Notes next to the numbers fixed one question and did not move the score.** After these runs the agent got [notes](analyst/notes.py) that travel with a query result, such as "2026 is a partial year". With the semantic model, which holds that caveat, the question that compares 2026 with 2025 went right for the first time. The Italian one, where the note says that IT-North is not the whole country, still went wrong. The totals stay within the one or two questions that two equal runs differ by. The notes were written after seeing these mistakes, so even a gain here would not have been independent proof. They stay on, because what they say is true and costs a line.
* **The semantic model did not help the small model.** Without the notes, the two `semantic` runs differ from each other by one question per set, and `schema` differs from them by at most two, so this shows no gain and no clear loss. It did make the prompt longer and the answers slower (92 against 40 seconds per verified question). Whether the semantic model helps a stronger model on the hard questions has not been measured: the frontier model has not been run on them yet.
* **Cost:** the run used 1.96 million input and 80 thousand output tokens, about $4.70 at $2 and $10 per million tokens, or 6 to 7 cents per question.

## Security

LLM-generated code has to be treated as untrusted output. In 2025 PandasAI, a popular library for exactly this kind of agent, was found to allow remote code execution through prompt injection (CVE-2024-12366), and NVIDIA's AI red team showed how such guards get bypassed. So the Python tool has two executors:

* **`process` (default):** a separate `python -I` process in a temporary folder, with only allowlisted environment variables (no API keys can leak), `HOME` pointed at that folder, CPU, memory and file-size limits, a wall-clock timeout, and a [PEP 578](https://peps.python.org/pep-0578/) audit hook that blocks starting processes, opening sockets, loading native libraries with ctypes, and reading, listing, writing or deleting anything outside the folder. The only files it may read elsewhere are Python, its packages and the time zone database. Audit hooks are a tripwire, not a security boundary, so this mode is for one user on their own machine.
* **`docker`:** the same runner in a container with no network, a read-only root filesystem, all capabilities dropped, and memory, CPU and process limits. Use it whenever other people can send questions:

  ```bash
  docker build -t analyst-sandbox -f sandbox.Dockerfile .
  ANALYST_SANDBOX=docker streamlit run app.py
  ```

[`tests/test_sandbox_security.py`](tests/test_sandbox_security.py) holds red-team tests: ordinary pandas and scipy work still runs, while subprocesses, `os.system`, `fork`, raw `_posixsubprocess`, sockets, HTTP, ctypes, reads, links, writes and deletes outside the folder, endless loops and memory bombs are stopped, and API keys never reach the child. CI runs them on Linux and macOS. `ANALYST_SANDBOX=docker pytest tests/test_sandbox_security.py` runs them against the container.

**SQL has two guards.** The check reads DuckDB's own parse tree, not the text of the query: a query may name loaded tables, its own CTEs and a few table functions such as `unnest`, so quoted function names, comments inside a call and `FROM 'file.csv'` do not get past it. Behind it, the connection that runs the query has `enable_external_access` switched off and its configuration locked, which DuckDB cannot undo. CSV files are read by a separate connection, and an attached DuckDB or SQLite file stays readable after the lock. If a server database refuses to work that way, the connection stays unlocked and only the first guard applies. An earlier version matched function names with a regular expression; [`tests/test_data.py`](tests/test_data.py) holds the queries that slipped through it.

## Run it

You need Python 3.11 or newer.

```bash
git clone https://github.com/tjebbel/energy-data-analyst-agent.git
cd energy-data-analyst-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env        # then add your API key to .env
streamlit run app.py
```

Or from the terminal:

```bash
analyst ask "How did the Dutch solar capture rate develop from 2019 to 2025?"
analyst ask "Average order value per month" --csv orders.csv --no-demo
analyst ask "Which customers bought most last year?" --db shop.sqlite --semantic my_model.yaml
```

Charts from the command line are saved as HTML in `charts/`. `--report answer.html`, or **Save as report** in the app, writes one file with the answer, the charts and every query and calculation behind them. It opens in any browser without a connection, so a colleague can check the numbers without the app.

For your own data, a semantic model is optional. It records what a schema cannot say, such as which of two revenue columns to use; the demo evaluation has not shown a gain from it. Let the tool write the first draft:

```bash
analyst draft-model --csv sales.csv --csv customers.csv --out my_model.yaml
```

It reads the data, not a model: which columns add up and which are averages, date ranges and an unfinished last year, empty and negative values, columns that link tables. Everything it cannot know is marked `CHECK`, and its example queries stay unused until you have compared their result with what you know.

### Choose a model

Set `LLM_PROVIDER` in `.env`:

| Provider | Setting | Default model | Cost |
|---|---|---|---|
| Anthropic | `LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` | pay per use |
| OpenAI | `LLM_PROVIDER=openai` + `OPENAI_API_KEY` | `gpt-5-mini` | pay per use |
| Ollama | `LLM_PROVIDER=ollama`, then `ollama pull qwen2.5:7b` | `qwen2.5:7b` | free, runs on your Mac |

Ollama reads only 4,096 tokens of a prompt by default and drops the rest without saying so; this app sends more. Start it with a larger window: `OLLAMA_CONTEXT_LENGTH=16384 ollama serve`. The app warns when a prompt was probably cut.

`LLM_MODEL` overrides the default model. Smaller local models make more SQL mistakes; the error loop and the number check catch some of them, and `analyst eval` tells you how many.

## Questions to try

* How did the Dutch solar capture rate develop from 2019 to 2025, compared with the median zone?
* How does the Netherlands rank on realistic battery revenue per MW in 2025? Show a chart.
* For the Netherlands in 2025, how much higher is the perfect-foresight battery revenue than the realistic estimate?
* Does the daily price spread or the number of negative hours explain battery revenue better?
* In which countries did a solar PPA pay more than the market in 2025?
* Which zones moved from "Solar holds value" to "Solar-saturated", and when?

## The demo data

| Table | Rows | What it holds |
|---|---|---|
| `zone_year` | 120 | Price, solar capture rate, negative hours, daily spread and realistic battery revenue per zone and year |
| `zone_month` | 1,425 | The same metrics per month, plus the wind capture rate |
| `battery_arbitrage` | 120 | Perfect-foresight upper bound of 2-hour battery arbitrage, one cycle a day |
| `solar_cannibalisation` | 105 | Solar share against capture rate, with a line fitted per zone and its R² |
| `ppa_vs_merchant` | 6 | Solar PPA prices (LevelTen offers or KYOS estimates) against what solar earned in the market in 2025 |
| `country_electricity` | 217 | Demand, generation mix, net imports and carbon intensity for 31 countries, 2019 to 2025 |

Column descriptions are in [`data/demo/dictionary.json`](data/demo/dictionary.json) and are given to the model. The tables come from my [Solar + Storage Investment Lab](https://github.com/tjebbel/solar-storage-investment-lab), which derives them from day-ahead prices and generation data; its README explains the methods. `country_electricity` comes from Our World in Data. Rebuild everything with `python scripts/build_demo_data.py`.

**Data licences.** The repository keeps to openly licensed prices:

* **Prices, and everything derived from them:** Bundesnetzagentur | SMARD.de via [Energy-Charts](https://api.energy-charts.info/), CC BY 4.0, aggregated in this repository. Energy-Charts applies that licence to AT, BE, CH, CZ, DE-LU, DK1, DK2, FR, HU, IT-North, NL, NO2, PL, SE4 and SI, and limits other zones, derived data included, to private and internal use. An earlier version shipped 37 zones; the other 22 are gone.
* **Electricity mix:** [Our World in Data](https://github.com/owid/energy-data), CC BY 4.0, mainly based on Ember.
* **PPA prices:** single figures quoted from LevelTen and KYOS with the source per row. Their reuse terms are not confirmed, so check them before you reuse this table.
* `market_segment` was assigned by clustering all 37 zones in the source project; the labels were not recomputed for 15.

### How the data compares with the literature

Solar losing value as its share grows is an established effect. A comparison of 37 markets found that solar's captured revenue falls by 1.94% per percentage point of solar share, against 0.23% for wind ([Halttunen et al. 2020](https://doi.org/10.2139/ssrn.3741232), working paper). For 30 European bidding zones, a one-point rise in solar share at home and in neighbouring markets together lowers the value factor by almost 4 points, and interconnection does not protect solar ([Stiewe et al. 2025](https://doi.org/10.1016/j.eneco.2025.108251)).

The Dutch line in this data falls 1.6 points per point of solar share. That is the same direction and order of magnitude, but not the same measure: it uses seven yearly points, has an R² of 0.54, and ignores neighbours, gas prices and the 2022 crisis. For NO2, with almost no solar, the slope means nothing (R² 0.02). These summaries are based on the abstracts; the 2025 paper also has an [erratum](https://doi.org/10.1016/j.eneco.2026.109167) that has not been checked.

## Tests

```bash
pytest          # 137 tests, no API key needed
ruff check .
```

A scripted stand-in for the LLM drives the agent loop, including SQL errors, the number check, the step limit, the semantic model in the prompt, the evaluation harness and a full chat turn in the Streamlit app. The sandbox tests run real escape attempts.

## Trade-offs and what to change next

* **DuckDB for everything.** Every CSV and database table becomes a DuckDB table, so the agent learns one SQL dialect and file access is blocked in one place. The cost: questions run on a copy, not on the live source database.
* **A curated semantic model.** Two dozen verified queries are small enough to check one by one and are the reason the evaluation exists. They do not scale to hundreds of tables. `analyst draft-model` writes the part that follows from the data; the meaning still takes a person.
* **An audit hook instead of a container by default.** The process sandbox starts in milliseconds and needs no Docker, which suits one user on a laptop. The hook is a tripwire, not a boundary: native code such as `pyarrow.OSFile` reads files without passing it. On macOS the child also runs under `sandbox-exec`, where the kernel stops that; on Linux and Windows it does not, so anything multi-user should run the Docker executor.
* **Execution-based scoring.** Comparing the answer with the verified SQL result is cheap and objective, but it rewards stating the right numbers, not explaining them well. A small human-rated set would fill that gap.
* **First in line:** run the evaluation in CI on a small local model, so a prompt change that lowers accuracy fails the build.

## Limits

* The number check catches numbers that appear in no tool result. It cannot catch a correct number used for the wrong conclusion; the step log is there so a person can check.
* The evaluation answers "did it state the verified values?", not "was the explanation good". Read `eval/results.json` for the answers themselves.
* 24 verified and 14 hard questions are enough to compare configurations, not to estimate accuracy within a few percent. Add your own to the YAML file.
* Conversation state lives in the Streamlit session: one user, one browser tab.

## Ideas to extend

* Save an analysis as a notebook that can be run again.
* Run the evaluation in CI with a small local model, so a prompt change that lowers accuracy fails the build.

## Sources

* Enterprise data is where text-to-SQL breaks: the best agent solved 21% of [Spider 2.0](https://arxiv.org/abs/2411.07763)'s 632 enterprise tasks, against 91% on Spider 1.0 for the same framework (ICLR 2025). On an insurance schema, GPT-4 went from 16% to 54% correct when it queried a knowledge graph instead of raw SQL tables ([Sequeda et al. 2024](https://doi.org/10.1145/3661304.3661901), abstract). Six clean tables are far easier than either, so the scores above say nothing about enterprise schemas.
* Text-to-SQL accuracy drops from academic benchmarks to enterprise data: [APEX-SQL (2026)](https://arxiv.org/abs/2602.16720), [Reimagining Text-to-SQL: a survey (2026)](https://arxiv.org/pdf/2611.00171)
* Semantic layers and verified queries: [dbt Labs, Semantic Layer vs. Text-to-SQL: 2026 Benchmark](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026), [Snowflake Cortex Analyst verified queries](https://docs.snowflake.com/en/user-guide/views-semantic/verified-query-repository) and [evaluations](https://docs.snowflake.com/user-guide/snowflake-cortex/cortex-analyst-evaluations)
* Code execution risks: [CERT/CC VU#148244 (PandasAI)](https://kb.cert.org/vuls/id/148244), [NVIDIA: How code execution drives key risks in agentic AI systems](https://developer.nvidia.com/blog/how-code-execution-drives-key-risks-in-agentic-ai-systems)

## License

MIT
