# Energy Data Analyst Agent

**Ask a question about energy-market data in plain English. The agent writes the SQL, runs the Python, draws the chart and checks its own numbers.**

![tests](https://github.com/tjebbel/energy-data-analyst-agent/actions/workflows/ci.yml/badge.svg)

**[See recorded answers to the 20 evaluation questions](https://huggingface.co/spaces/Tjebbe/energy-data-analyst-agent)** (recordings from the evaluation run; the page does not call a model).

It ships with five tables on European power prices, the value of solar and battery revenue (37 bidding zones, 2019 to November 2026), a semantic model that defines their metrics, and 20 verified questions to evaluate it on. It works just as well on your own CSV files or a database.

> *"How does the Netherlands rank among all zones on realistic battery revenue per MW in 2025? Show a chart."*
>
> The agent queries `zone_year`, ranks all 37 zones, draws a bar chart with the Netherlands in orange, and answers with the numbers and the result ids they came from. Click **How I got this** to see every SQL query and Python cell.

## What makes it more than a demo

| Problem with AI analysts | What this project does | Where |
|---|---|---|
| Text-to-SQL looks great on benchmarks and gets worse on real business data, and it fails quietly: a wrong column still returns a confident number | A **semantic model** gives the agent agreed metric definitions, units, synonyms and rules, plus **verified queries** as worked examples | [`data/demo/semantic_model.yaml`](data/demo/semantic_model.yaml), [`analyst/semantic.py`](analyst/semantic.py) |
| Nobody knows how often the answers are right | `analyst eval` checks the agent against the 20 verified queries by running their SQL, in three configurations, with steps, tokens and cost | [`analyst/evaluate.py`](analyst/evaluate.py) |
| Model-written Python is untrusted code: a prompt injection can turn it into an attack | The code runs in a separate process with no secrets, resource limits and an audit hook that blocks processes, network, native libraries and writes outside its folder, or in a locked-down container | [`analyst/sandbox.py`](analyst/sandbox.py), [`tests/test_sandbox_security.py`](tests/test_sandbox_security.py) |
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
| Query database | [`analyst/data.py`](analyst/data.py) | Every source becomes a DuckDB table. Only single `SELECT` statements, no file or URL access, 30 s timeout, row limit |
| Run code | [`analyst/sandbox.py`](analyst/sandbox.py) | Python away from the app, with layered limits (see Security) |
| Generate chart | [`analyst/charts.py`](analyst/charts.py) | Plotly charts with a title, a subtitle (unit and source) and one highlighted category in orange |
| Interpret results, checks numbers | [`analyst/numbers.py`](analyst/numbers.py) | Numbers in the answer must come from tool results |
| Interface | [`app.py`](app.py), [`analyst/cli.py`](analyst/cli.py) | Streamlit chat app and a command line |

## The semantic model, by example

The demo data has two battery revenue columns. `zone_year.battery_revenue_eur_per_mw` is a realistic estimate: each day's trades are planned on yesterday's prices. `battery_arbitrage.revenue_eur_per_mw` is the perfect-foresight upper bound. For the Netherlands in 2025 they are €61,041 and €71,110 per MW, 16% apart. An agent that only sees column names picks one at random and reports it with confidence. The semantic model states the difference as a rule, so the agent uses the right one and says which.

The same file holds rules such as "annual comparisons use complete years only" and "rates are ratios: report them as percentages, and changes as percentage points", synonyms ("value factor" means capture rate), and 20 verified queries. Snowflake Cortex Analyst and dbt's semantic layer use the same two ideas; in dbt's 2026 benchmark, the semantic layer raised accuracy on the same questions from 90% to 98% for a frontier model, and its failures became refusals instead of wrong numbers.

## Evaluation

```bash
analyst eval                                  # all 20 questions, 3 configurations
analyst eval --configs semantic+examples --limit 5
```

Each verified query has a question and SQL I checked. The harness runs the SQL, asks the agent the question, and counts the answer as correct when it states every expected value (at the precision the answer shows; ratios may appear as percentages) and names the expected zones or countries. The agent may take any route to get there. Three configurations show what each layer adds:

| Configuration | The agent sees |
|---|---|
| `schema` | table and column descriptions with sample rows |
| `semantic` | plus metric definitions and rules |
| `semantic+examples` | plus the three most similar verified queries, with the question under test left out |

Results go to `eval/results.md` and `eval/results.json`: accuracy, median steps, tool error rate, median latency, tokens and cost per question. Set `LLM_PRICE_INPUT_EUR_PER_MTOK` and `LLM_PRICE_OUTPUT_EUR_PER_MTOK` in `.env` to see cost. With `LLM_PROVIDER=ollama` the evaluation runs free on your own machine.

The harness itself is tested without an API key: a scripted model that runs the verified SQL scores 100%, a model that guesses scores 0%, and every verified query is checked to run and return the columns its check needs.

### Measured results

Run on 25 December 2026 with `claude-sonnet-5-5`, all 20 questions in each configuration ([`eval/results.md`](eval/results.md), every answer in [`eval/results.json`](eval/results.json)):

| Configuration | Accuracy | Median steps | Tool errors | Median seconds | Tokens per question |
|---|---|---|---|---|---|
| `schema` | 95% (19 of 20) | 2.5 | 0% | 9.4 | 21,761 |
| `semantic` | 100% (20 of 20) | 2 | 0% | 11.3 | 24,537 |
| `semantic+examples` | 95% (19 of 20) | 2 | 0% | 10.6 | 27,578 |

How to read this:

* **The two misses are the checker's, not the agent's.** Both are the same question (zones with more than 500 negative-price hours). The agent answered "Seven bidding zones" and listed the right seven; the checker looked for the digit 7. Counted by hand, all 60 answers state the verified values. The checker now accepts counts up to twenty written as words; the table shows the run as it was scored.
* **The three configurations cannot be told apart on this set.** With a frontier model and 20 questions on five tables, schema descriptions alone are enough. The semantic model should matter more with a weaker model or a larger schema; this run does not show it.
* **The number check flagged 14 of the 60 answers** for a figure it could not trace to a tool result. I have not yet sorted these into real slips and derived figures such as differences and rounded shares.
* **Cost:** the whole run used 1.41 million input and 70 thousand output tokens, about $3.50 at $2 and $10 per million tokens, or 5 to 6 cents per question.

## Security

LLM-generated code has to be treated as untrusted output. In 2025 PandasAI, a popular library for exactly this kind of agent, was found to allow remote code execution through prompt injection (CVE-2024-12366), and NVIDIA's AI red team showed how such guards get bypassed. So the Python tool has two executors:

* **`process` (default):** a separate `python -I` process in a temporary folder, with only allowlisted environment variables (no API keys can leak), `HOME` pointed at that folder, CPU, memory and file-size limits, a wall-clock timeout, and a [PEP 578](https://peps.python.org/pep-0578/) audit hook that blocks starting processes, opening sockets, loading native libraries with ctypes, reading credential files (`~/.ssh`, `.env`, cloud configs) and writing or deleting anything outside the folder. Audit hooks are a tripwire, not a security boundary, so this mode is for one user on their own machine.
* **`docker`:** the same runner in a container with no network, a read-only root filesystem, all capabilities dropped, and memory, CPU and process limits. Use it whenever other people can send questions:

  ```bash
  docker build -t analyst-sandbox -f sandbox.Dockerfile .
  ANALYST_SANDBOX=docker streamlit run app.py
  ```

[`tests/test_sandbox_security.py`](tests/test_sandbox_security.py) holds red-team tests: ordinary pandas and scipy work still runs, while subprocesses, `os.system`, `fork`, raw `_posixsubprocess`, sockets, HTTP, ctypes, credential files, writes and deletes outside the folder, endless loops and memory bombs are stopped, and API keys never reach the child. CI runs them on Linux and macOS. `ANALYST_SANDBOX=docker pytest tests/test_sandbox_security.py` runs them against the container. SQL is limited to single `SELECT` statements on read-only connections, with DuckDB's file-reading functions blocked.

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

Charts from the command line are saved as HTML in `charts/`. For your own data, a semantic model is optional: copy the structure of `data/demo/semantic_model.yaml` and pass it with `--semantic`.

### Choose a model

Set `LLM_PROVIDER` in `.env`:

| Provider | Setting | Default model | Cost |
|---|---|---|---|
| Anthropic | `LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` | pay per use |
| OpenAI | `LLM_PROVIDER=openai` + `OPENAI_API_KEY` | `gpt-5-mini` | pay per use |
| Ollama | `LLM_PROVIDER=ollama`, then `ollama pull qwen2.5:7b` | `qwen2.5:7b` | free, runs on your Mac |

`LLM_MODEL` overrides the default model. Smaller local models make more SQL mistakes; the error loop, the semantic model and the number check catch many of them, and `analyst eval` tells you how many.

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
| `zone_year` | 296 | Price, solar capture rate, negative hours, daily spread and realistic battery revenue per zone and year |
| `zone_month` | 3,515 | The same metrics per month, plus the wind capture rate |
| `battery_arbitrage` | 296 | Perfect-foresight upper bound of 2-hour battery arbitrage, one cycle a day |
| `solar_cannibalisation` | 258 | Solar share against capture rate, with a fitted slope per zone |
| `ppa_vs_merchant` | 11 | Solar PPA prices (Q4 2025) against what solar earned in the market in 2025 |

Column descriptions are in [`data/demo/dictionary.json`](data/demo/dictionary.json) and are given to the model. The tables come from my [Solar + Storage Investment Lab](https://github.com/tjebbel/solar-storage-investment-lab), which derives them from day-ahead prices and generation data (Energy-Charts, ENTSO-E, Ember); its README explains the methods and sources. Rebuild them with `python scripts/build_demo_data.py`.

## Tests

```bash
pytest          # 70 tests, no API key needed
ruff check .
```

A scripted stand-in for the LLM drives the agent loop, including SQL errors, the number check, the step limit, the semantic model in the prompt, the evaluation harness and a full chat turn in the Streamlit app. The sandbox tests run real escape attempts.

## Trade-offs and what I would change

* **DuckDB for everything.** Every CSV and database table becomes a DuckDB table, so the agent learns one SQL dialect and I can block file access in one place. The cost: questions run on a copy, not on the live source database.
* **A hand-written semantic model.** Twenty verified queries are small enough to check by hand and are the reason the evaluation exists. They do not scale to hundreds of tables; drafting the model automatically and reviewing it by hand is the next step.
* **An audit hook instead of a container by default.** The process sandbox starts in milliseconds and needs no Docker, which suits one user on a laptop. It is a tripwire, not a boundary, so anything multi-user should run the Docker executor.
* **Execution-based scoring.** Comparing the answer with the verified SQL result is cheap and objective, but it rewards stating the right numbers, not explaining them well. With more time I would add a small human-rated set.
* **What I would change first:** run the evaluation in CI on a small local model, so a prompt change that lowers accuracy fails the build.

## Limits

* The number check catches numbers that appear in no tool result. It cannot catch a correct number used for the wrong conclusion; the step log is there so a person can check.
* The evaluation answers "did it state the verified values?", not "was the explanation good". Read `eval/results.json` for the answers themselves.
* 20 verified questions are enough to compare configurations, not to estimate accuracy within a few percent. Add your own to the YAML file.
* Conversation state lives in the Streamlit session: one user, one browser tab.

## Ideas to extend

* Draft a semantic model for a new database automatically (columns, likely metrics, questions to verify), for a person to review.
* Save and share an analysis as a notebook or a PDF report.
* Run the evaluation in CI with a small local model, so a prompt change that lowers accuracy fails the build.

## Sources

* Text-to-SQL accuracy drops from academic benchmarks to enterprise data: [APEX-SQL (2026)](https://arxiv.org/abs/2602.16720), [Reimagining Text-to-SQL: a survey (2026)](https://arxiv.org/pdf/2611.00171)
* Semantic layers and verified queries: [dbt Labs, Semantic Layer vs. Text-to-SQL: 2026 Benchmark](https://docs.getdbt.com/blog/semantic-layer-vs-text-to-sql-2026), [Snowflake Cortex Analyst verified queries](https://docs.snowflake.com/en/user-guide/views-semantic/verified-query-repository) and [evaluations](https://docs.snowflake.com/user-guide/snowflake-cortex/cortex-analyst-evaluations)
* Code execution risks: [CERT/CC VU#148244 (PandasAI)](https://kb.cert.org/vuls/id/148244), [NVIDIA: How code execution drives key risks in agentic AI systems](https://developer.nvidia.com/blog/how-code-execution-drives-key-risks-in-agentic-ai-systems)

## License

MIT
