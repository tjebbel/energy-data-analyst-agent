"""Streamlit chat UI for the energy data analyst agent.

    streamlit run app.py
"""
from __future__ import annotations

import streamlit as st
from dotenv import load_dotenv

from analyst.agent import AgentResult, AnalystAgent
from analyst.data import DataStore
from analyst.llm import LLMConfigError, get_llm
from analyst.report import build as build_report
from analyst.semantic import SemanticModel
from analyst.tools import AnalysisSession

load_dotenv()
st.set_page_config(page_title="Energy Data Analyst Agent", page_icon="⚡", layout="wide")

EXAMPLES = [
    "How did the Dutch solar capture rate develop from 2019 to 2025, compared with the median zone?",
    "How does the Netherlands rank on battery revenue per MW in 2025? Show a chart.",
    "Does the daily price spread or the number of negative hours explain battery revenue better?",
    "In which countries did a solar PPA pay more than the market in 2025?",
]
CODE_LANGUAGE = {"query_database": "sql", "run_python": "python", "make_chart": "json"}


def start_session() -> None:
    store = DataStore()
    store.load_demo()
    session = AnalysisSession(store)
    st.session_state.store = store
    st.session_state.session = session
    st.session_state.turns = []
    st.session_state.loaded = set()  # uploads in this store; a new conversation starts a new store and loads them again
    st.session_state.llm_error = None
    try:
        st.session_state.agent = AnalystAgent(get_llm(), session, semantic=SemanticModel.load())
    except LLMConfigError as exc:
        st.session_state.agent = None
        st.session_state.llm_error = str(exc)


if "store" not in st.session_state:
    start_session()
store: DataStore = st.session_state.store
session: AnalysisSession = st.session_state.session
agent: AnalystAgent | None = st.session_state.agent

# ---------------------------------------------------------------- sidebar: data
with st.sidebar:
    st.header("Data")
    for upload in st.file_uploader("Upload CSV files", type=["csv"], accept_multiple_files=True) or []:
        key = (upload.name, upload.size)
        if key not in st.session_state.loaded:
            try:
                info = store.add_csv(upload)
                st.session_state.loaded.add(key)
                st.success(f"Loaded {info.name} ({info.rows:,} rows)")
            except Exception as exc:
                st.error(f"{upload.name}: {exc}")

    with st.form("connect"):
        url = st.text_input("Connect a database (read-only)", placeholder="shop.sqlite or postgresql://user@host/db")
        alias = st.text_input("Short name", value="db")
        if st.form_submit_button("Connect") and url:
            try:
                attached = store.attach_database(url, alias)
                st.success(f"Attached {len(attached)} tables as {alias}")
            except Exception as exc:
                st.error(str(exc))

    st.subheader("Tables")
    for info in store.tables.values():
        with st.expander(f"{info.name} · {info.rows:,} rows"):
            if info.description:
                st.caption(info.description)
            st.markdown("\n".join(f"- `{column}` {dtype}" for column, dtype in info.columns))

    st.divider()
    if agent:
        st.caption(f"Model: `{agent.llm.model}`")
    if agent and st.session_state.turns:
        st.download_button(
            "Save as report (HTML)",
            build_report([(t["question"], t["result"]) for t in st.session_state.turns], session, agent.llm.model),
            file_name="analysis.html",
            mime="text/html",
        )
    if st.button("New conversation"):
        start_session()
        st.rerun()

# ---------------------------------------------------------------- main: chat
st.title("⚡ Energy Data Analyst Agent")
st.caption(
    "Ask about European power prices, the value of solar and battery revenue in plain language. "
    "The agent writes SQL and Python, draws charts and checks its own numbers."
)
if st.session_state.llm_error:
    st.error(f"{st.session_state.llm_error} Copy .env.example to .env, add your key and restart.")


def render(result: AgentResult) -> None:
    st.markdown(result.answer)
    for cid in result.chart_ids:
        st.plotly_chart(session.charts[cid], key=f"chart-{cid}")
    if result.unverified:
        st.warning("Numbers not found in any tool result: " + ", ".join(result.unverified))
    with st.expander(f"How I got this · {len(result.steps)} steps"):
        for number, step in enumerate(result.steps, 1):
            st.markdown(f"**{number}. {step.tool}** · {step.purpose}" + ("" if step.ok else " · failed"))
            st.code(step.code, language=CODE_LANGUAGE.get(step.tool, "text"))
            if step.result_id:
                st.dataframe(session.results[step.result_id].frame.head(200), hide_index=True)
            elif not step.ok:
                st.text(step.output[:2000])


for turn in st.session_state.turns:
    with st.chat_message("user"):
        st.markdown(turn["question"])
    with st.chat_message("assistant"):
        render(turn["result"])

question = st.chat_input("Ask a question about the data", disabled=agent is None)
if not st.session_state.turns and agent is not None:
    st.markdown("**Try one of these:**")
    columns = st.columns(2)
    for index, example in enumerate(EXAMPLES):
        if columns[index % 2].button(example, key=f"example-{index}"):
            question = example

if question and agent is not None:
    with st.chat_message("user"):
        st.markdown(question)
    with st.chat_message("assistant"):
        with st.status("Analysing...", expanded=True) as status:

            def on_event(kind: str, payload) -> None:
                if kind == "thinking":
                    st.write(payload)
                elif kind == "tool_start":
                    note = payload.arguments.get("purpose") or payload.arguments.get("title", "")
                    st.write(f"Running **{payload.name}** · {note}")
                elif kind == "tool_end" and not payload.ok:
                    st.write(f"Retrying after an error: {payload.output.splitlines()[0][:200]}")
                elif kind == "number_check":
                    st.write("Checking numbers: " + ", ".join(payload))

            try:
                result = agent.ask(question, on_event)
            except Exception as exc:
                status.update(label="Failed", state="error")
                st.error(str(exc))
                st.stop()
            status.update(label=f"Done · {len(result.steps)} steps", state="complete", expanded=False)
        render(result)
    st.session_state.turns.append({"question": question, "result": result})
