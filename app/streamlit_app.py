"""Streamlit UI: chat with the copilot, watch its tool calls, review risk, approve proposals.

Run:  streamlit run app/streamlit_app.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from copilot.agent import SupplyChainAgent  # noqa: E402
from copilot.config import get_settings  # noqa: E402
from copilot.llm import LLMNotConfigured, get_llm_client  # noqa: E402
from copilot.rag import build_retriever  # noqa: E402
from copilot.tools import ToolContext, review_proposal  # noqa: E402
from copilot.warehouse import get_warehouse  # noqa: E402

st.set_page_config(page_title="Supply Chain Copilot", page_icon="📦", layout="wide")
settings = get_settings()

EXAMPLES = [
    "Which store-SKU combinations are at HIGH stockout risk right now?",
    "Which supplier is least reliable, and what does their contract say about late deliveries?",
    "Forecast Chocolate Bar (SKU-028) at ST01 for 14 days. When do we run out?",
    "Replenish Coconut Water (SKU-014) at ST02 following our policy.",
    "Which items are overstocked and what should we do about them?",
]


@st.cache_resource(show_spinner="Opening the lakehouse...")
def load_warehouse():
    return get_warehouse(settings)


@st.cache_resource(show_spinner="Connecting to the LLM...")
def load_agent():
    client = get_llm_client(settings)
    ctx = ToolContext(load_warehouse(), build_retriever(settings, client), settings)
    return SupplyChainAgent(client, ctx, settings=settings)


try:
    warehouse = load_warehouse()
except FileNotFoundError as exc:
    st.error(f"{exc}\n\nRun `copilot setup` in a terminal, then refresh this page.")
    st.stop()

agent, agent_error = None, None
try:
    agent = load_agent()
except LLMNotConfigured as exc:
    agent_error = str(exc)
except Exception as exc:  # noqa: BLE001
    agent_error = f"{type(exc).__name__}: {exc}"

# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.title("📦 Supply Chain Copilot")
    st.caption("Agentic AI on a lakehouse: SQL + forecasting + contract RAG + human-approved orders.")
    st.markdown(f"**Data backend:** `{settings.backend}`  \n**LLM:** `{settings.llm_provider}` / `{settings.llm_model}`")
    if agent:
        st.markdown(f"**Document search:** `{getattr(agent.ctx.retriever, 'kind', '?')}`")
    st.divider()
    st.subheader("Try asking")
    for q in EXAMPLES:
        if st.button(q, use_container_width=True):
            st.session_state.pending_question = q
    st.divider()
    if st.button("Clear chat", use_container_width=True):
        st.session_state.messages = []
        st.rerun()

chat_tab, risk_tab, approvals_tab = st.tabs(["💬 Copilot", "📊 Inventory risk", "✅ Approvals"])


def render_steps(steps: list[dict]) -> None:
    if not steps:
        return
    with st.expander(f"🔧 {len(steps)} tool call(s)", expanded=False):
        for s in steps:
            icon = "✅" if s["ok"] else "⚠️"
            st.markdown(f"{icon} **{s['tool']}** · {s['seconds']}s")
            try:
                st.code(json.dumps(json.loads(s["arguments"] or "{}"), indent=2), language="json")
            except json.JSONDecodeError:
                st.code(s["arguments"])
            st.json(s["result"], expanded=False)


# ------------------------------------------------------------------ chat
with chat_tab:
    if agent_error:
        st.warning(f"The chat needs an LLM: {agent_error}\n\nThe risk dashboard and approvals still work.")
    st.session_state.setdefault("messages", [])
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            render_steps(m.get("steps", []))

    typed = st.chat_input("Ask about stock, demand, suppliers, contracts, or ask it to replenish...",
                          disabled=agent is None)
    question = typed or st.session_state.pop("pending_question", None)
    if question and agent:
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            status = st.status("Thinking...", expanded=True)

            def on_step(step):
                status.write(f"{'✅' if step.ok else '⚠️'} `{step.tool}` {step.arguments[:160]}")

            history = [{"role": m["role"], "content": m["content"]} for m in st.session_state.messages]
            try:
                result = agent.run(history, on_step=on_step)
                status.update(label=f"Done: {len(result.steps)} tool call(s) in {result.seconds:.1f}s",
                              state="complete", expanded=False)
                steps = [{"tool": s.tool, "arguments": s.arguments, "result": s.result, "ok": s.ok,
                          "seconds": s.seconds} for s in result.steps]
                st.markdown(result.answer)
                render_steps(steps)
                st.session_state.messages.append({"role": "assistant", "content": result.answer, "steps": steps})
                if "draft_purchase_order" in result.tools_used:
                    st.info("A purchase-order proposal is waiting in the **Approvals** tab.")
            except Exception as exc:  # noqa: BLE001
                status.update(label="Failed", state="error")
                st.error(f"{type(exc).__name__}: {exc}")

# ------------------------------------------------------------------ risk dashboard
with risk_tab:
    health = warehouse.query("SELECT * FROM gold_inventory_health")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("HIGH risk items", int((health["stockout_risk"] == "HIGH").sum()))
    c2.metric("MEDIUM risk items", int((health["stockout_risk"] == "MEDIUM").sum()))
    c3.metric("Overstocked items", int((health["stockout_risk"] == "OVERSTOCK").sum()))
    c4.metric("Inventory value", f"₹{health['inventory_value'].sum():,.0f}")

    st.subheader("Items needing attention")
    order = {"HIGH": 0, "MEDIUM": 1, "OVERSTOCK": 2, "LOW": 3}
    attention = health[health["stockout_risk"] != "LOW"].copy()
    attention["_o"] = attention["stockout_risk"].map(order)
    attention = attention.sort_values(["_o", "days_of_cover"])
    st.dataframe(attention[["stockout_risk", "store_id", "store_name", "sku", "product_name", "on_hand_units",
                            "on_order_units", "avg_daily_demand_7d", "demand_trend_ratio", "days_of_cover",
                            "lead_time_days", "supplier_name"]],
                 use_container_width=True, hide_index=True)

    left, right = st.columns(2)
    with left:
        st.subheader("Risk by store")
        pivot = health.pivot_table(index="store_id", columns="stockout_risk", values="sku", aggfunc="count", fill_value=0)
        st.bar_chart(pivot)
    with right:
        st.subheader("Supplier scorecard")
        st.dataframe(warehouse.query("SELECT supplier_name, lead_time_days, min_order_qty, on_time_rate, "
                                     "avg_delay_days, total_pos FROM gold_supplier_scorecard ORDER BY on_time_rate"),
                     use_container_width=True, hide_index=True)

    st.subheader("Daily units sold (all stores)")
    daily = warehouse.query("SELECT sale_date, category, SUM(units_sold) AS units FROM gold_sales_daily "
                            "GROUP BY 1, 2 ORDER BY 1")
    st.line_chart(daily.pivot(index="sale_date", columns="category", values="units"))

# ------------------------------------------------------------------ approvals (human in the loop)
with approvals_tab:
    st.caption("The copilot can only propose. Nothing reaches a supplier until a person approves it here.")
    reviewer = st.text_input("Your name (recorded as approver)", value="Store Manager")
    proposals = warehouse.query("SELECT * FROM proposed_purchase_orders ORDER BY created_at DESC")
    pending = proposals[proposals["status"] == "PENDING_APPROVAL"]
    if pending.empty:
        st.info("No proposals waiting. Ask the copilot to replenish an at-risk item.")
    for row in pending.itertuples():
        with st.container(border=True):
            a, b = st.columns([4, 1])
            a.markdown(f"**{row.proposal_id}** · {row.sku} at {row.store_id} · {row.quantity:,} units · "
                       f"**₹{row.total_cost:,.0f}** · needs **{row.approval_level}**")
            a.caption(row.reason)
            note = a.text_input("Note", key=f"note_{row.proposal_id}", label_visibility="collapsed",
                                placeholder="Optional note")
            if b.button("Approve", key=f"ok_{row.proposal_id}", type="primary", use_container_width=True):
                review_proposal(warehouse, row.proposal_id, True, reviewer, note)
                st.rerun()
            if b.button("Reject", key=f"no_{row.proposal_id}", use_container_width=True):
                review_proposal(warehouse, row.proposal_id, False, reviewer, note)
                st.rerun()
    decided = proposals[proposals["status"] != "PENDING_APPROVAL"]
    if not decided.empty:
        st.subheader("History")
        st.dataframe(pd.DataFrame(decided), use_container_width=True, hide_index=True)
