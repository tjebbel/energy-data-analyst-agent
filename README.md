# Energy Data Analyst Agent

**Ask a question about energy-market data in plain English. The agent writes the SQL, runs the Python, draws the chart and checks its own numbers.**

![tests](https://github.com/tjebbel/energy-data-analyst-agent/actions/workflows/ci.yml/badge.svg)

It ships with five tables on European power prices, the value of solar and battery revenue (37 bidding zones, 2019 to November 2026), and works just as well on your own CSV files or a database.

> *"How does the Netherlands rank on battery revenue per MW in 2025? Show a chart."*
>
> The agent queries `zone_year`, ranks all 37 zones, draws a bar chart with the Netherlands in orange, and answers with the numbers and the result ids they came from. Click **How I got this** to see every SQL query and Python cell.

## How it works

```mermaid
flowchart TD
    Q["User question<br/>plain-language data ask"] --> O["Agent orchestrator<br/>plans analysis steps"]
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
| Query database | [`analyst/data.py`](analyst/data.py) | Every source becomes a DuckDB table. Only single `SELECT` statements, no file or URL access, 30 s timeout, row limit |
| Run code | [`analyst/sandbox.py`](analyst/sandbox.py) | Python in a separate process with a time limit and without your API keys |
| Generate chart | [`analyst/charts.py`](analyst/charts.py) | Plotly charts with a title, a subtitle (unit and source) and one highlighted category in orange |
| Interpret results, checks numbers | [`analyst/numbers.py`](analyst/numbers.py) | Every number in the answer must appear in a tool result. If not, the agent is sent back to verify it with a tool |
| Interface | [`app.py`](app.py), [`analyst/cli.py`](analyst/cli.py) | Streamlit chat app and a command line |

### Design choices

* **One SQL dialect for every source.** CSV uploads, SQLite and PostgreSQL are all reached through DuckDB (databases attached `READ_ONLY`), so the model only has to write DuckDB SQL.
* **Data stays out of the prompt.** A query stores its full result as `r1`, `r2`...; the model sees a preview and summary statistics. Python and charts refer to those ids, so a 10,000-row result never travels through the LLM.
* **The model never does arithmetic in its head.** The number check compares the answer with all tool outputs (allowing for rounding, `62%` versus `0.62` and `61k` versus `61,041`) and makes the agent compute anything it cannot find.
* **Errors are input, not crashes.** A failing query or Python cell goes back to the model as a tool result, and it fixes its own mistake.
* **Provider-neutral.** [`analyst/llm.py`](analyst/llm.py) talks to Claude, OpenAI or a free local model through Ollama behind one small interface.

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
analyst ask "Which customers bought most last year?" --db shop.sqlite
```

Charts from the command line are saved as HTML in `charts/`.

### Choose a model

Set `LLM_PROVIDER` in `.env`:

| Provider | Setting | Default model | Cost |
|---|---|---|---|
| Anthropic | `LLM_PROVIDER=anthropic` + `ANTHROPIC_API_KEY` | `claude-sonnet-5-5` | pay per use |
| OpenAI | `LLM_PROVIDER=openai` + `OPENAI_API_KEY` | `gpt-5-mini` | pay per use |
| Ollama | `LLM_PROVIDER=ollama`, then `ollama pull qwen2.5:7b` | `qwen2.5:7b` | free, runs on your Mac |

`LLM_MODEL` overrides the default model. Smaller local models make more SQL mistakes; the error loop and the number check catch many of them.

## Questions to try

* How did the Dutch solar capture rate develop from 2019 to 2025, compared with the median zone?
* How does the Netherlands rank on battery revenue per MW in 2025? Show a chart.
* Which five zones had the highest battery revenue per MW in 2025?
* Does the daily price spread or the number of negative hours explain battery revenue better?
* In which countries did a solar PPA pay more than the market in 2025?
* Which zones moved from "Solar holds value" to "Solar-saturated", and when?

## The demo data

| Table | Rows | What it holds |
|---|---|---|
| `zone_year` | 296 | Price, solar capture rate, negative hours, daily spread and battery revenue per zone and year |
| `zone_month` | 3,515 | The same metrics per month, plus the wind capture rate |
| `battery_arbitrage` | 296 | Modelled revenue of a 2-hour battery doing one cycle a day |
| `solar_cannibalisation` | 258 | Solar share against capture rate, with a fitted slope per zone |
| `ppa_vs_merchant` | 11 | Solar PPA prices (Q4 2025) against what solar earned in the market in 2025 |

Column descriptions are in [`data/demo/dictionary.json`](data/demo/dictionary.json) and are given to the model. The tables come from my [Solar + Storage Investment Lab](https://github.com/tjebbel/solar-storage-investment-lab), which derives them from day-ahead prices and generation data (Energy-Charts, ENTSO-E, Ember); its README explains the methods and sources. Rebuild them with `python scripts/build_demo_data.py`.

## Tests

```bash
pytest
```

The tests run without an API key: a scripted stand-in for the LLM drives the agent loop, including SQL errors, the number check, the step limit and a full chat turn in the Streamlit app.

## Limits

* The Python sandbox isolates crashes and endless loops, but it is not a security boundary: the code runs as your user. A multi-user deployment should run it in a container or microVM.
* The number check catches numbers that appear in no tool result. It cannot catch a correct number used for the wrong conclusion; the step log is there so a person can check.
* Conversation state lives in the Streamlit session: one user, one browser tab.

## Ideas to extend

* Save and share an analysis as a notebook or a PDF report.
* Let the agent write a dbt-style view for a question you ask often.
* Add an evaluation set of questions with known answers and track accuracy per model.

## License

MIT
