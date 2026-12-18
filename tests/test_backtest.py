import numpy as np
import pandas as pd

from copilot.backtest import METHODS, daily_matrix, format_report, run_backtest


def test_daily_matrix_fills_missing_days():
    sales = pd.DataFrame({"sale_date": ["2026-01-01", "2026-01-03", "2026-01-03"],
                          "store_id": ["ST01", "ST01", "ST01"], "sku": ["SKU-001"] * 3, "units_sold": [2, 3, 4]})
    wide = daily_matrix(sales)
    assert wide.shape == (1, 3)
    assert wide.iloc[0].tolist() == [2.0, 0.0, 7.0]


def test_backtest_on_lakehouse(ctx):
    sales = ctx.warehouse.query("SELECT sale_date, store_id, sku, units_sold FROM silver_sales")
    result = run_backtest(sales)
    scores = {s["method"]: s for s in result["scores"]}
    ours, v1 = scores["copilot forecast (fitted per series)"], scores["copilot v1 (fixed alpha 0.35, always-on trend)"]
    baselines = [s for name, s in scores.items() if name not in (ours["method"], v1["method"])]

    assert result["series"] == 320 and len(result["origins"]) == 4
    # The surges in the data must be among the shifted series the scenario scores.
    assert {"SKU-028@ST01", "SKU-028@ST03", "SKU-014@ST02", "SKU-017@ST05"} <= set(result["shifted_series"])
    # Fitted model: best day-by-day, best when demand shifts, within 1 point of the best baseline overall,
    # and clearly better than the first version.
    assert ours["wape"] < min(b["wape"] for b in baselines)
    assert ours["shift_period_wape"] < min(b["shift_period_wape"] for b in baselines)
    assert ours["period_wape"] < min(b["period_wape"] for b in baselines) + 0.01
    assert ours["period_wape"] < v1["period_wape"]
    assert "daily WAPE" in format_report(result)


def test_every_method_returns_horizon_non_negative():
    history = np.random.default_rng(1).poisson(5, 84).astype(float)
    for fn in METHODS.values():
        fc = fn(history, 14)
        assert len(fc) == 14 and (fc >= 0).all()
