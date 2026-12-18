"""HTTP API for the Next.js dashboard (web/).

    copilot serve            # http://localhost:8000, docs at /docs

Endpoints
  GET  /api/status                      configuration and readiness
  GET  /api/overview                    KPIs, risk by store, items needing attention, suppliers, sales trend
  POST /api/chat                        Server-Sent Events: one `step` per tool call, then `final`
  GET  /api/proposals                   purchase-order proposals
  POST /api/proposals/{id}/decision     human approval / rejection (never callable by the agent)

Public demo (DEMO_MODE=1): questions are rate-limited per visitor and per day, and long inputs are
refused, so a public URL cannot run up the LLM bill or quota. WEB_DIST=<folder> also serves the
statically exported dashboard from the same origin (one container, one URL).
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import deque
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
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


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


class DemoLimits:
    """In-memory limits for a public demo: N questions per visitor per hour and M per day in total."""

    def __init__(self, enabled: bool, per_hour: int = 10, per_day: int = 150, max_chars: int = 600,
                 max_messages: int = 12):
        self.enabled, self.per_hour, self.per_day = enabled, per_hour, per_day
        self.max_chars, self.max_messages = max_chars, max_messages
        self._visitors: dict[str, deque] = {}
        self._day, self._today = date.today(), 0
        self._lock = threading.Lock()

    def remaining_today(self) -> int:
        with self._lock:
            return self.per_day - (self._today if self._day == date.today() else 0)

    def check(self, visitor: str) -> None:
        if not self.enabled:
            return
        now = time.time()
        with self._lock:
            if self._day != date.today():
                self._day, self._today = date.today(), 0
            if self._today >= self.per_day:
                raise HTTPException(429, "The demo has answered its daily quota of questions. Please come back "
                                         "tomorrow, or run it yourself from the GitHub repo.")
            recent = self._visitors.setdefault(visitor, deque())
            while recent and now - recent[0] > 3600:
                recent.popleft()
            if len(recent) >= self.per_hour:
                wait = int(3600 - (now - recent[0])) // 60 + 1
                raise HTTPException(429, f"Demo limit: {self.per_hour} questions per hour. Try again in {wait} min.")
            recent.append(now)
            self._today += 1
            if len(self._visitors) > 10_000:  # forget idle visitors
                self._visitors = {k: v for k, v in self._visitors.items() if v and now - v[-1] < 3600}


limits = DemoLimits(os.getenv("DEMO_MODE", "") in {"1", "true", "yes"}, _env_int("DEMO_QUESTIONS_PER_HOUR", 10),
                    _env_int("DEMO_QUESTIONS_PER_DAY", 150))


def _visitor(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else "unknown")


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
        "version": os.getenv("GIT_SHA", "dev")[:7],
        "backend": settings.backend, "as_of": as_of, "currency": settings.currency,
        "llm_provider": settings.llm_provider, "llm_model": settings.llm_model,
        "agent_ready": a is not None, "agent_error": _state["agent_error"],
        "retriever": getattr(a.ctx.retriever, "kind", None) if a else None,
        "demo": {"questions_per_hour": limits.per_hour, "questions_left_today": limits.remaining_today(),
                 "max_question_chars": limits.max_chars} if limits.enabled else None,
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
def chat(req: ChatRequest, request: Request):
    a = agent()
    if a is None:
        raise HTTPException(503, _state["agent_error"] or "Agent unavailable")
    history = [m.model_dump() for m in req.messages]
    if limits.enabled:
        if history[-1]["role"] != "user" or len(history[-1]["content"]) > limits.max_chars:
            raise HTTPException(422, f"Questions are limited to {limits.max_chars} characters in the demo.")
        history = history[-limits.max_messages:]
        if history[0]["role"] != "user":
            history = history[1:]
        limits.check(_visitor(request))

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


# ----------------------------------------------------------------------------- dashboard (static export)
class DashboardFiles(StaticFiles):
    """Static export of the Next.js app. The client prefetches segment payloads as
    `__next.<segment>.__PAGE__.txt`, while the export writes them as `__next.<segment>/__PAGE__.txt`;
    serve the second for the first so client-side navigation works without a full reload."""

    _SEGMENT = re.compile(r"__next\.(.+)\.__PAGE__\.txt$")

    async def get_response(self, path, scope):
        alt = self._SEGMENT.sub(r"__next.\1/__PAGE__.txt", path)
        if alt != path:
            full, stat = self.lookup_path(path)
            if stat is None and self.lookup_path(alt)[1] is not None:
                path = alt
        return await super().get_response(path, scope)


_web_dist = os.getenv("WEB_DIST")
if _web_dist and Path(_web_dist).is_dir():
    app.mount("/", DashboardFiles(directory=_web_dist, html=True), name="web")
