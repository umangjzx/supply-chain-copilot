"""HTTP API for the Next.js dashboard (web/).

    copilot serve            # http://localhost:8000, docs at /docs

Endpoints
  GET  /api/status                      configuration and readiness
  GET  /api/overview                    KPIs, risk by store, items needing attention, suppliers, sales trend
  POST /api/chat                        Server-Sent Events: one `step` per tool call, then `final`
  GET  /api/proposals                   purchase-order proposals
  POST /api/proposals/{id}/decision     human approval / rejection (never callable by the agent)
"""

from __future__ import annotations

import json
import os
import threading
from datetime import date, datetime

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from .agent import SupplyChainAgent
from .config import get_settings
from .tools import ToolContext, _records, review_proposal

settings = get_settings()
app = FastAPI(title="Supply Chain Copilot API", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(","),
    allow_methods=["*"], allow_headers=["*"],
)

_lock = threading.Lock()
_state: dict = {"warehouse": None, "agent": None, "agent_error": None}


def warehouse():
    with _lock:
        if _state["warehouse"] is None:
            from .warehouse import get_warehouse

            try:
                _state["warehouse"] = get_warehouse(settings)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(503, f"Data backend unavailable: {exc}") from exc
        return _state["warehouse"]


def agent() -> SupplyChainAgent | None:
    wh = warehouse()
    with _lock:
        if _state["agent"] is None and _state["agent_error"] is None:
            from .llm import get_llm_client
            from .rag import build_retriever

            try:
                client = get_llm_client(settings)
                ctx = ToolContext(wh, build_retriever(settings, client), settings)
                _state["agent"] = SupplyChainAgent(client, ctx, settings=settings)
            except Exception as exc:  # noqa: BLE001
                _state["agent_error"] = f"{type(exc).__name__}: {exc}"
        return _state["agent"]


def _json(obj) -> str:
    return json.dumps(obj, default=lambda o: o.isoformat() if isinstance(o, (date, datetime)) else str(o))


# ----------------------------------------------------------------------------- read endpoints
@app.get("/api/status")
def status():
    wh = warehouse()
    a = agent()
    as_of = str(wh.query("SELECT MAX(snapshot_date) AS d FROM silver_inventory").iloc[0]["d"])[:10]
    return {
        "backend": settings.backend, "as_of": as_of, "currency": settings.currency,
        "llm_provider": settings.llm_provider, "llm_model": settings.llm_model,
        "agent_ready": a is not None, "agent_error": _state["agent_error"],
        "retriever": getattr(a.ctx.retriever, "kind", None) if a else None,
    }


@app.get("/api/overview")
def overview():
    wh = warehouse()
    health = wh.query("SELECT * FROM gold_inventory_health")
    counts = health["stockout_risk"].value_counts().to_dict()
    revenue = wh.query("""
        WITH m AS (SELECT MAX(sale_date) AS d FROM gold_sales_daily)
        SELECT SUM(CASE WHEN s.sale_date > m.d - INTERVAL 30 DAYS THEN s.revenue ELSE 0 END) AS last_30,
               SUM(CASE WHEN s.sale_date <= m.d - INTERVAL 30 DAYS AND s.sale_date > m.d - INTERVAL 60 DAYS
                        THEN s.revenue ELSE 0 END) AS prev_30,
               SUM(CASE WHEN s.sale_date > m.d - INTERVAL 30 DAYS THEN s.gross_margin ELSE 0 END) AS margin_30
        FROM gold_sales_daily s CROSS JOIN m""").iloc[0]

    by_store = (health.pivot_table(index=["store_id", "store_name"], columns="stockout_risk", values="sku",
                                   aggfunc="count", fill_value=0).reset_index())
    for level in ["HIGH", "MEDIUM", "LOW", "OVERSTOCK"]:
        if level not in by_store:
            by_store[level] = 0

    order = {"HIGH": 0, "MEDIUM": 1, "OVERSTOCK": 2}
    attention = health[health["stockout_risk"].isin(order.keys())].copy()
    attention["_o"] = attention["stockout_risk"].map(order)
    attention = attention.sort_values(["_o", "days_of_cover"]).drop(columns="_o")

    daily = wh.query("""
        WITH m AS (SELECT MAX(sale_date) AS d FROM gold_sales_daily)
        SELECT s.sale_date, s.category, SUM(s.units_sold) AS units, SUM(s.revenue) AS revenue
        FROM gold_sales_daily s CROSS JOIN m
        WHERE s.sale_date > m.d - INTERVAL 90 DAYS
        GROUP BY s.sale_date, s.category ORDER BY s.sale_date""")
    trend = (daily.pivot(index="sale_date", columns="category", values="revenue").round(0).reset_index())
    trend["sale_date"] = trend["sale_date"].astype(str).str[:10]

    suppliers = wh.query("SELECT * FROM gold_supplier_scorecard ORDER BY on_time_rate")
    pending = wh.query("SELECT COUNT(*) AS n FROM proposed_purchase_orders WHERE status = 'PENDING_APPROVAL'")
    return {
        "kpis": {
            "high": int(counts.get("HIGH", 0)), "medium": int(counts.get("MEDIUM", 0)),
            "overstock": int(counts.get("OVERSTOCK", 0)), "items": int(len(health)),
            "inventory_value": float(health["inventory_value"].sum()),
            "revenue_30d": float(revenue["last_30"] or 0), "revenue_prev_30d": float(revenue["prev_30"] or 0),
            "margin_30d": float(revenue["margin_30"] or 0), "pending_proposals": int(pending.iloc[0]["n"]),
        },
        "risk_by_store": _records(by_store[["store_id", "store_name", "HIGH", "MEDIUM", "LOW", "OVERSTOCK"]]),
        "attention": _records(attention),
        "suppliers": _records(suppliers),
        "categories": sorted(daily["category"].unique().tolist()),
        "revenue_trend": _records(trend),
    }


@app.get("/api/proposals")
def proposals():
    df = warehouse().query("SELECT * FROM proposed_purchase_orders ORDER BY created_at DESC")
    return {"proposals": _records(df)}


class Decision(BaseModel):
    approve: bool
    reviewer: str = Field(min_length=2, max_length=80)
    note: str = Field(default="", max_length=500)


@app.post("/api/proposals/{proposal_id}/decision")
def decide(proposal_id: str, decision: Decision):
    wh = warehouse()
    row = wh.query("SELECT status FROM proposed_purchase_orders WHERE proposal_id = :pid", {"pid": proposal_id})
    if row.empty:
        raise HTTPException(404, "Proposal not found")
    if row.iloc[0]["status"] != "PENDING_APPROVAL":
        raise HTTPException(409, f"Proposal is already {row.iloc[0]['status']}")
    review_proposal(wh, proposal_id, decision.approve, decision.reviewer, decision.note)
    return proposals()


# ----------------------------------------------------------------------------- chat (SSE)
class ChatMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=8000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(min_length=1, max_length=40)


@app.post("/api/chat")
def chat(req: ChatRequest):
    a = agent()
    if a is None:
        raise HTTPException(503, _state["agent_error"] or "Agent unavailable")
    history = [m.model_dump() for m in req.messages]

    def events():
        try:
            for kind, payload in a.stream(history):
                if kind == "step":
                    data = {"tool": payload.tool, "arguments": payload.arguments, "result": payload.result,
                            "ok": payload.ok, "seconds": payload.seconds}
                else:
                    data = {"answer": payload.answer, "seconds": round(payload.seconds, 2),
                            "usage": payload.usage, "tools_used": payload.tools_used}
                yield f"event: {kind}\ndata: {_json(data)}\n\n"
        except Exception as exc:  # noqa: BLE001
            yield f"event: error\ndata: {_json({'message': f'{type(exc).__name__}: {exc}'})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
