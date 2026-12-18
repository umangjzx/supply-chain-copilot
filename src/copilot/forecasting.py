"""Lightweight, explainable demand forecasting and replenishment maths.

Damped-trend exponential smoothing on a day-of-week de-seasonalised series. It is fast
enough to run inside a tool call for any store x SKU, and every number it returns can be
explained to a planner. (On Databricks you can swap in a model trained with MLflow
across all series; the tool contract stays the same.)
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

SERVICE_LEVEL_Z = {0.90: 1.28, 0.95: 1.65, 0.98: 2.05, 0.99: 2.33}


@dataclass
class Forecast:
    daily: list[float]          # forecast for day 1..horizon after the last observed day
    level: float                # de-seasonalised demand level today
    trend_per_day: float
    sigma: float                # daily demand standard deviation (recent)
    seasonality: list[float]    # 7 multipliers, aligned so index 0 = day 1 of the forecast


def forecast_demand(history: np.ndarray, horizon: int = 28, alpha: float = 0.35, phi: float = 0.85) -> Forecast:
    """`history` is daily units, oldest first, with zeros for days without sales."""
    y = np.asarray(history, dtype=float)
    if len(y) < 14:
        raise ValueError("Need at least 14 days of history to forecast.")
    y = y[-84:]
    n = len(y)

    # Day-of-week factors from the last 8 weeks, normalised to mean 1.
    recent = y[-56:]
    pos = (np.arange(n - len(recent), n)) % 7
    factors = np.array([recent[pos == k].mean() if np.any(pos == k) else 1.0 for k in range(7)])
    mean = factors.mean()
    factors = factors / mean if mean > 0 else np.ones(7)
    factors = np.where(factors <= 0, 1.0, factors)

    deseason = y / factors[np.arange(n) % 7]
    level = deseason[0]
    for value in deseason[1:]:
        level = alpha * value + (1 - alpha) * level
    # Trend from the last 21 days, damped so it never runs away.
    window = deseason[-21:]
    slope = float(np.polyfit(np.arange(len(window)), window, 1)[0])

    daily, cumulative = [], 0.0
    for h in range(1, horizon + 1):
        cumulative += phi ** h * slope
        daily.append(max(0.0, (level + cumulative) * factors[(n - 1 + h) % 7]))

    sigma = float(np.std(y[-28:], ddof=1))
    season_aligned = [float(factors[(n - 1 + h) % 7]) for h in range(1, 8)]
    return Forecast([round(d, 2) for d in daily], round(float(level), 2), round(slope, 3),
                    round(sigma, 2), season_aligned)


@dataclass
class Replenishment:
    projected_stockout_day: int | None   # days from today; None = no stockout within horizon
    reorder_needed: bool
    recommended_qty: int
    safety_stock: int
    demand_over_protection_period: float
    protection_period_days: int
    capped_by_shelf_life: bool


def plan_replenishment(
    forecast: list[float],
    on_hand: float,
    incoming: list[tuple[int, float]],
    lead_time_days: int,
    sigma: float,
    moq: int,
    review_period_days: int = 7,
    service_level: float = 0.95,
    shelf_life_days: int | None = None,
    lead_time_buffer: float = 1.0,
) -> Replenishment:
    """Order-up-to policy: cover demand over lead time + review period plus safety stock.

    incoming: (arrival day offset, qty) for open purchase orders.
    lead_time_buffer: e.g. 1.2 for an unreliable supplier (adds 20% to lead time).
    """
    effective_lt = max(1, math.ceil(lead_time_days * lead_time_buffer))
    arrivals: dict[int, float] = {}
    for day, qty in incoming:
        arrivals[max(day, 0)] = arrivals.get(max(day, 0), 0.0) + qty

    stock, stockout_day = on_hand + arrivals.get(0, 0.0), None
    for day, demand in enumerate(forecast, start=1):
        stock += arrivals.get(day, 0.0) - demand
        if stock < 0 and stockout_day is None:
            stockout_day = day

    protection = effective_lt + review_period_days
    extended = list(forecast) + [forecast[-1]] * max(0, protection - len(forecast))
    demand_p = float(sum(extended[:protection]))
    z = SERVICE_LEVEL_Z.get(service_level, 1.65)
    safety = math.ceil(z * sigma * math.sqrt(effective_lt))
    on_order = sum(q for _, q in incoming)
    need = demand_p + safety - on_hand - on_order

    capped = False
    if shelf_life_days:
        # Never order more than can be sold before it expires.
        max_sellable = float(sum((list(forecast) + [forecast[-1]] * shelf_life_days)[:shelf_life_days]))
        if need > max_sellable:
            need, capped = max_sellable, True

    reorder = need > 0 or (stockout_day is not None and stockout_day <= effective_lt + review_period_days)
    qty = 0
    if reorder:
        qty = max(int(moq), int(math.ceil(max(need, 0) / 10.0) * 10))
    return Replenishment(stockout_day, reorder, qty, safety, round(demand_p, 1), protection, capped)


def to_dict(obj) -> dict:
    return asdict(obj)
