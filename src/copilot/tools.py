"""The agent's tools. Each tool has an OpenAI function schema and a Python implementation.

Read tools : list_tables, describe_table, run_sql, forecast_demand, search_documents
Write tool : draft_purchase_order (creates a PENDING_APPROVAL proposal only; a human decides)
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Callable

import numpy as np
import pandas as pd

from .config import Settings
from .forecasting import forecast_demand as _forecast, plan_replenishment, to_dict
from .guardrails import MAX_ROWS, UnsafeSQLError, validate_select
from .warehouse import Warehouse

SKU_RE = re.compile(r"^SKU-\d{3}$")
STORE_RE = re.compile(r"^ST\d{2}$")
PERISHABLE = {"Fresh Produce", "Dairy"}
UNRELIABLE_ON_TIME = 0.80
SENIOR_APPROVAL_THRESHOLD = 500_000

TABLE_DOCS = {
    "gold_inventory_health": "One row per store x SKU at the latest snapshot: on hand, on order, 7/28-day demand, "
                             "days of cover, lead time and stockout_risk (HIGH/MEDIUM/LOW/OVERSTOCK). Start here for stock questions.",
    "gold_sales_daily": "Daily units, revenue and gross margin per store x SKU with product, category, store and region names.",
    "gold_supplier_scorecard": "Per supplier: lead time, MOQ, payment terms, PO counts, on-time rate, average delay, spend.",
    "silver_sales": "Cleaned daily sales (sale_date, store_id, sku, units_sold, unit_price, discount_pct, on_promo, revenue).",
    "silver_inventory": "Cleaned on-hand inventory snapshot per store x SKU.",
    "silver_purchase_orders": "Purchase-order history: order/expected/received dates, delay_days, status OPEN/RECEIVED.",
    "silver_products": "Product master: sku, product_name, category, supplier_id, unit_cost, unit_price, shelf_life_days.",
    "silver_stores": "Store master: store_id, store_name, city, region, store_format.",
    "silver_suppliers": "Supplier master: lead_time_days, min_order_qty, payment_terms, contract_doc.",
    "proposed_purchase_orders": "Purchase orders proposed by the copilot and their approval status.",
}


@dataclass
class ToolContext:
    warehouse: Warehouse
    retriever: Any
    settings: Settings


def _records(df: pd.DataFrame) -> list[dict]:
    df = df.replace({np.nan: None})
    return json.loads(df.to_json(orient="records", date_format="iso"))


def _require(pattern: re.Pattern, value: str, label: str) -> str:
    value = (value or "").strip().upper()
    if not pattern.match(value):
        raise ValueError(f"{label} must look like {pattern.pattern.strip('^$')}, got {value!r}")
    return value


def approval_level(total: float, settings: Settings) -> str:
    if total <= settings.po_approval_threshold:
        return "Store Manager"
    if total <= SENIOR_APPROVAL_THRESHOLD:
        return "Regional Manager"
    return "Regional Manager + Head of Finance"


# ----------------------------------------------------------------------------- tools
def list_tables(ctx: ToolContext) -> dict:
    tables = ctx.warehouse.list_tables()
    return {"tables": [{"name": t, "description": TABLE_DOCS.get(t, "")} for t in tables]}


def describe_table(ctx: ToolContext, table: str) -> dict:
    df = ctx.warehouse.describe(table)
    return {"table": table, "description": TABLE_DOCS.get(table, ""), "columns": _records(df)}


def run_sql(ctx: ToolContext, query: str) -> dict:
    safe = validate_select(query, MAX_ROWS)
    df = ctx.warehouse.query(safe)
    truncated = len(df) > MAX_ROWS
    df = df.head(MAX_ROWS)
    return {"row_count": len(df), "truncated": truncated, "columns": list(df.columns), "rows": _records(df)}


def _item_context(ctx: ToolContext, sku: str, store_id: str) -> dict:
    wh = ctx.warehouse
    item = wh.query("SELECT * FROM gold_inventory_health WHERE sku = :sku AND store_id = :store",
                    {"sku": sku, "store": store_id})
    if item.empty:
        raise ValueError(f"No inventory record for {sku} at {store_id}.")
    supplier = wh.query("SELECT * FROM gold_supplier_scorecard WHERE supplier_id = :sid",
                        {"sid": item.iloc[0]["supplier_id"]})
    product = wh.query("SELECT unit_cost FROM silver_products WHERE sku = :sku", {"sku": sku})
    return {"item": item.iloc[0], "supplier": supplier.iloc[0], "unit_cost": float(product.iloc[0]["unit_cost"])}


def forecast_demand(ctx: ToolContext, sku: str, store_id: str, horizon_days: int = 28) -> dict:
    sku, store_id = _require(SKU_RE, sku, "sku"), _require(STORE_RE, store_id, "store_id")
    horizon = int(min(max(int(horizon_days), 7), 60))
    info = _item_context(ctx, sku, store_id)
    item, supplier = info["item"], info["supplier"]
    snapshot = pd.Timestamp(item["snapshot_date"]).normalize()

    hist = ctx.warehouse.query(
        "SELECT sale_date, units_sold FROM silver_sales WHERE sku = :sku AND store_id = :store "
        "ORDER BY sale_date", {"sku": sku, "store": store_id})
    hist["sale_date"] = pd.to_datetime(hist["sale_date"])
    idx = pd.date_range(end=snapshot, periods=84, freq="D")
    series = hist.groupby("sale_date")["units_sold"].sum().reindex(idx, fill_value=0).to_numpy()

    fc = _forecast(series, horizon=max(horizon, 60))
    open_pos = ctx.warehouse.query(
        "SELECT po_id, quantity, expected_date FROM silver_purchase_orders "
        "WHERE sku = :sku AND store_id = :store AND status = 'OPEN' ORDER BY expected_date",
        {"sku": sku, "store": store_id})
    incoming = [((pd.Timestamp(r.expected_date) - snapshot).days, float(r.quantity)) for r in open_pos.itertuples()]

    on_time = supplier["on_time_rate"]
    unreliable = on_time is not None and not pd.isna(on_time) and float(on_time) < UNRELIABLE_ON_TIME
    perishable = item["category"] in PERISHABLE
    plan = plan_replenishment(
        fc.daily, float(item["on_hand_units"]), incoming, int(item["lead_time_days"]), fc.sigma,
        int(supplier["min_order_qty"]), shelf_life_days=int(item["shelf_life_days"]) if perishable else None,
        lead_time_buffer=1.2 if unreliable else 1.0)
    stockout_date = (snapshot + pd.Timedelta(days=plan.projected_stockout_day)).date().isoformat() \
        if plan.projected_stockout_day else None
    est_cost = round(plan.recommended_qty * info["unit_cost"], 2)

    return {
        "sku": sku, "product_name": item["product_name"], "store_id": store_id, "store_name": item["store_name"],
        "as_of": snapshot.date().isoformat(),
        "inventory": {"on_hand_units": int(item["on_hand_units"]), "on_order_units": int(item["on_order_units"]),
                      "open_purchase_orders": _records(open_pos)},
        "recent_demand": {"avg_daily_7d": float(item["avg_daily_demand_7d"]),
                          "avg_daily_28d": float(item["avg_daily_demand_28d"]),
                          "trend_ratio_7d_vs_28d": None if pd.isna(item["demand_trend_ratio"]) else float(item["demand_trend_ratio"])},
        "forecast": {"horizon_days": horizon, "daily": fc.daily[:horizon],
                     f"total_next_{horizon}_days": round(sum(fc.daily[:horizon]), 1),
                     "total_next_7_days": round(sum(fc.daily[:7]), 1),
                     "daily_std_dev": fc.sigma, "trend_per_day": fc.trend_per_day,
                     "smoothing_alpha": fc.alpha,
                     "method": "exponential smoothing (alpha fitted per series), damped trend when significant, "
                               "day-of-week seasonality"},
        "supplier": {"supplier_id": item["supplier_id"], "supplier_name": item["supplier_name"],
                     "lead_time_days": int(item["lead_time_days"]), "min_order_qty": int(supplier["min_order_qty"]),
                     "on_time_rate": None if pd.isna(on_time) else float(on_time),
                     "high_risk_supplier": bool(unreliable)},
        "replenishment": {**to_dict(plan), "projected_stockout_date": stockout_date,
                          "perishable": perishable, "unit_cost": info["unit_cost"],
                          "estimated_cost": est_cost, "approval_level": approval_level(est_cost, ctx.settings),
                          "policy": "order-up-to: forecast over (lead time + 7-day review) + safety stock (z=1.65) "
                                    "- on hand - on order, rounded up to 10 and at least the MOQ"
                                    + ("; lead time +20% for high-risk supplier" if unreliable else "")
                                    + ("; capped at shelf life" if perishable else "")},
    }


def search_documents(ctx: ToolContext, query: str, k: int = 4) -> dict:
    hits = ctx.retriever.search(query, k=int(min(max(int(k), 1), 8)))
    return {"retriever": getattr(ctx.retriever, "kind", "unknown"), "results": hits}


def draft_purchase_order(ctx: ToolContext, sku: str, store_id: str, quantity: int, reason: str) -> dict:
    sku, store_id = _require(SKU_RE, sku, "sku"), _require(STORE_RE, store_id, "store_id")
    quantity = int(quantity)
    if quantity <= 0 or quantity > 100_000:
        raise ValueError("quantity must be between 1 and 100000")
    reason = (reason or "").strip()
    if len(reason) < 10:
        raise ValueError("Give a reason (at least a sentence) that cites the data behind the order.")

    info = _item_context(ctx, sku, store_id)
    item, supplier = info["item"], info["supplier"]
    moq = int(supplier["min_order_qty"])
    if quantity < moq:
        raise ValueError(f"Quantity {quantity} is below {supplier['supplier_name']}'s MOQ of {moq} units.")

    existing = ctx.warehouse.query(
        "SELECT proposal_id, quantity, total_cost, status FROM proposed_purchase_orders "
        "WHERE sku = :sku AND store_id = :store AND status = 'PENDING_APPROVAL'", {"sku": sku, "store": store_id})
    if not existing.empty:
        return {"created": False, "message": "A proposal for this store and SKU is already pending approval.",
                "existing": _records(existing)}

    total = round(quantity * info["unit_cost"], 2)
    level = approval_level(total, ctx.settings)
    proposal_id = f"PR-{uuid.uuid4().hex[:8].upper()}"
    ctx.warehouse.execute(
        "INSERT INTO proposed_purchase_orders (proposal_id, created_at, store_id, sku, supplier_id, quantity, "
        "unit_cost, total_cost, reason, approval_level, status, decided_by, decided_at, decision_note) "
        "VALUES (:pid, CURRENT_TIMESTAMP, :store, :sku, :sid, :qty, :cost, :total, :reason, :level, "
        "'PENDING_APPROVAL', NULL, NULL, NULL)",
        {"pid": proposal_id, "store": store_id, "sku": sku, "sid": item["supplier_id"], "qty": quantity,
         "cost": info["unit_cost"], "total": total, "reason": reason[:1000], "level": level})
    return {"created": True, "proposal_id": proposal_id, "status": "PENDING_APPROVAL",
            "sku": sku, "product_name": item["product_name"], "store_id": store_id,
            "supplier": item["supplier_name"], "quantity": quantity, "unit_cost": info["unit_cost"],
            "total_cost": total, "currency": ctx.settings.currency, "approval_required_from": level,
            "note": "Not sent to the supplier. A human must approve it in the Approvals tab."}


def review_proposal(warehouse: Warehouse, proposal_id: str, approve: bool, reviewer: str, note: str = "") -> None:
    """Human-in-the-loop decision. Deliberately NOT exposed to the agent."""
    warehouse.execute(
        "UPDATE proposed_purchase_orders SET status = :status, decided_by = :who, "
        "decided_at = CURRENT_TIMESTAMP, decision_note = :note "
        "WHERE proposal_id = :pid AND status = 'PENDING_APPROVAL'",
        {"status": "APPROVED" if approve else "REJECTED", "who": reviewer, "note": note, "pid": proposal_id})


# --------------------------------------------------------------------------- registry
def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required,
                       "additionalProperties": False}}}


TOOL_SCHEMAS = [
    _fn("list_tables", "List the lakehouse tables you can query, with what each contains.", {}, []),
    _fn("describe_table", "Get the columns and types of one table before writing SQL against it.",
        {"table": {"type": "string", "description": "Table name, e.g. gold_inventory_health"}}, ["table"]),
    _fn("run_sql", "Run one read-only SQL SELECT on the lakehouse (DuckDB/Spark SQL common subset). "
                   f"At most {MAX_ROWS} rows come back; aggregate and filter in SQL.",
        {"query": {"type": "string", "description": "A single SELECT or WITH query"}}, ["query"]),
    _fn("forecast_demand", "Forecast daily demand for one SKU at one store and compute the replenishment plan: "
                           "projected stockout date, recommended order quantity, cost and approval level.",
        {"sku": {"type": "string", "description": "e.g. SKU-028"},
         "store_id": {"type": "string", "description": "e.g. ST01"},
         "horizon_days": {"type": "integer", "description": "7-60, default 28"}}, ["sku", "store_id"]),
    _fn("search_documents", "Search supplier contracts and the internal replenishment policy (MOQ, lead times, "
                            "penalties, expedite terms, approval matrix, perishables rules). Cite what you use.",
        {"query": {"type": "string"}, "k": {"type": "integer", "description": "results, 1-8, default 4"}}, ["query"]),
    _fn("draft_purchase_order", "Create a purchase-order PROPOSAL with status PENDING_APPROVAL for a human to review. "
                                "It is never sent to a supplier automatically. Use forecast_demand first.",
        {"sku": {"type": "string"}, "store_id": {"type": "string"},
         "quantity": {"type": "integer", "description": "Units; must meet the supplier MOQ"},
         "reason": {"type": "string", "description": "Why, citing forecast, stock and policy numbers"}},
        ["sku", "store_id", "quantity", "reason"]),
]

TOOL_FUNCTIONS: dict[str, Callable[..., dict]] = {
    "list_tables": list_tables, "describe_table": describe_table, "run_sql": run_sql,
    "forecast_demand": forecast_demand, "search_documents": search_documents,
    "draft_purchase_order": draft_purchase_order,
}
WRITE_TOOLS = {"draft_purchase_order"}


def call_tool(ctx: ToolContext, name: str, arguments: str | dict) -> dict:
    """Run a tool and always return a JSON-able dict; errors go back to the LLM to self-correct."""
    if name not in TOOL_FUNCTIONS:
        return {"error": f"Unknown tool {name}"}
    try:
        args = json.loads(arguments or "{}") if isinstance(arguments, str) else dict(arguments or {})
        return TOOL_FUNCTIONS[name](ctx, **args)
    except UnsafeSQLError as exc:
        return {"error": f"Blocked by guardrail: {exc}"}
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        return {"error": str(exc)}
    except Exception as exc:  # noqa: BLE001  (SQL errors from the engine, etc.)
        msg = str(exc).splitlines()[0][:500]
        return {"error": f"{type(exc).__name__}: {msg}"}


def to_json(result: Any, limit: int = 12_000) -> str:
    text = json.dumps(result, default=lambda o: o.isoformat() if isinstance(o, date) else str(o))
    if len(text) > limit:
        text = text[:limit] + '... [truncated: narrow the query or aggregate in SQL]'
    return text
