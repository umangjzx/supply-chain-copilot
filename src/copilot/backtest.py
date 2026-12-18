"""Rolling-origin backtest: how accurate is `forecast_demand` compared with simple baselines?

For several cut-off dates we hide everything after the cut-off, forecast the next `horizon` days for
every store x SKU, and compare with what was actually sold. Each evaluation window starts after the
previous one ends, so no day is scored twice.

Metrics (all on units):
- WAPE, weighted absolute percentage error = sum|forecast - actual| / sum(actual), per day.
  Robust for slow movers with many zero days, unlike MAPE.
- Period WAPE: the same on the *total* over the horizon, per series. Order quantities depend on
  demand over the protection period (lead time + review), so this is the number that drives orders.
- Bias = sum(forecast - actual) / sum(actual). Positive means over-forecasting (extra stock),
  negative means under-forecasting (stockouts).
- Shift scenario: a separate cut-off one week before the end, scored only on series whose last
  week differs from the four weeks before it by more than 30% (demand surges or slumps), over
  the following 7 days. That is the moment a planner most needs the forecast to be right.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from .forecasting import forecast_demand

HISTORY_DAYS = 84  # what the tool gives the model in production


def _ours(history: np.ndarray, horizon: int) -> np.ndarray:
    return np.array(forecast_demand(history, horizon=horizon).daily)


def _previous(history: np.ndarray, horizon: int) -> np.ndarray:
    """The first version, kept for comparison: fixed alpha 0.35 and an always-on 21-day trend."""
    y = history[-84:]
    n = len(y)
    fc = forecast_demand(y, horizon=horizon, alpha=0.35)
    factors = np.array(fc.seasonality[(-n) % 7:] + fc.seasonality[:(-n) % 7])  # factors[k] for day index k
    deseason = y / factors[np.arange(n) % 7]
    level = deseason[0]
    for value in deseason[1:]:
        level = 0.35 * value + 0.65 * level
    slope = float(np.polyfit(np.arange(21), deseason[-21:], 1)[0])
    out, cumulative = [], 0.0
    for h in range(1, horizon + 1):
        cumulative += 0.85 ** h * slope
        out.append(max(0.0, (level + cumulative) * factors[(n - 1 + h) % 7]))
    return np.array(out)


def _mean_28(history: np.ndarray, horizon: int) -> np.ndarray:
    # What a planner's spreadsheet does: average daily sales over the last four weeks.
    return np.full(horizon, history[-28:].mean())


def _seasonal_naive(history: np.ndarray, horizon: int) -> np.ndarray:
    # Same weekday last week, repeated.
    last_week = history[-7:]
    return np.array([last_week[h % 7] for h in range(horizon)], dtype=float)


def _moving_average_7(history: np.ndarray, horizon: int) -> np.ndarray:
    return np.full(horizon, history[-7:].mean())


METHODS = {
    "copilot forecast (fitted per series)": _ours,
    "copilot v1 (fixed alpha 0.35, always-on trend)": _previous,
    "28-day average": _mean_28,
    "7-day average": _moving_average_7,
    "seasonal naive (last week)": _seasonal_naive,
}


@dataclass
class MethodScore:
    method: str
    wape: float
    period_wape: float
    bias: float
    shift_period_wape: float  # shift scenario: series whose demand just surged or slumped


def daily_matrix(sales: pd.DataFrame) -> pd.DataFrame:
    """Rows = (store_id, sku), columns = every calendar day, zeros where nothing sold."""
    sales = sales.assign(sale_date=pd.to_datetime(sales["sale_date"]))
    days = pd.date_range(sales["sale_date"].min(), sales["sale_date"].max(), freq="D")
    wide = sales.pivot_table(index=["store_id", "sku"], columns="sale_date", values="units_sold",
                             aggfunc="sum", fill_value=0)
    return wide.reindex(columns=days, fill_value=0).astype(float)


def _score(actual: np.ndarray, fc: np.ndarray) -> tuple[float, float, float]:
    err = fc - actual
    total = actual.sum()
    return (float(np.abs(err).sum() / total), float(np.abs(err.sum(axis=1)).sum() / total), float(err.sum() / total))


def run_backtest(sales: pd.DataFrame, horizon: int = 14, origins: int = 4) -> dict:
    """`sales`: columns sale_date, store_id, sku, units_sold (e.g. silver_sales)."""
    wide = daily_matrix(sales)
    values = wide.to_numpy()
    n_days = values.shape[1]
    cutoffs = [n_days - horizon * k for k in range(origins, 0, -1)]
    if cutoffs[0] < HISTORY_DAYS:
        raise ValueError(f"Need at least {HISTORY_DAYS + horizon * origins} days of sales for this backtest.")

    actual = np.vstack([values[:, c:c + horizon] for c in cutoffs])
    histories = [values[:, c - HISTORY_DAYS:c] for c in cutoffs]

    # Shift scenario: cut one week before the end, keep series whose last week moved by > 30%.
    shift_cut = n_days - 7
    shift_hist = values[:, shift_cut - HISTORY_DAYS:shift_cut]
    last_week, before = shift_hist[:, -7:].mean(axis=1), shift_hist[:, -35:-7].mean(axis=1)
    shifted = np.flatnonzero(np.abs(last_week - before) > 0.3 * np.maximum(before, 1e-9))
    shift_actual = values[shifted, shift_cut:]

    scores = []
    for name, fn in METHODS.items():
        fc = np.vstack([np.vstack([fn(row, horizon) for row in h]) for h in histories])
        wape, period_wape, bias = _score(actual, fc)
        shift = float("nan")
        if len(shifted):
            shift = _score(shift_actual, np.vstack([fn(shift_hist[i], 7) for i in shifted]))[1]
        scores.append(MethodScore(name, round(wape, 4), round(period_wape, 4), round(bias, 4), round(shift, 4)))

    ours, baselines = scores[0], scores[2:]
    best = min(baselines, key=lambda s: s.period_wape)
    return {
        "horizon_days": horizon,
        "origins": [str(wide.columns[c].date()) for c in cutoffs],
        "series": int(values.shape[0]),
        "forecasts_scored": int(actual.size),
        "shift_origin": str(wide.columns[shift_cut].date()),
        "shifted_series": [f"{wide.index[i][1]}@{wide.index[i][0]}" for i in shifted],
        "scores": [asdict(s) for s in scores],
        "best_baseline": best.method,
        "period_wape_vs_best_baseline_pts": round((best.period_wape - ours.period_wape) * 100, 2),
    }


def format_report(result: dict) -> str:
    lines = [
        f"Backtest: {result['series']} store x SKU series, cut-offs {', '.join(result['origins'])}, "
        f"{result['horizon_days']}-day horizon, {result['forecasts_scored']:,} daily forecasts scored.",
        f"Shift scenario: cut-off {result['shift_origin']}, 7 days ahead, "
        f"{len(result['shifted_series'])} series ({', '.join(result['shifted_series'])}).",
        "",
        f"{'method':<48}{'daily WAPE':>11}{'14-day WAPE':>13}{'bias':>8}{'shift WAPE':>12}",
    ]
    for s in result["scores"]:
        lines.append(f"{s['method']:<48}{s['wape']:>11.1%}{s['period_wape']:>13.1%}{s['bias']:>+8.1%}"
                     f"{s['shift_period_wape']:>12.1%}")
    return "\n".join(lines)
