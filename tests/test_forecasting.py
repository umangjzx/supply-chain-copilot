import numpy as np

from copilot.forecasting import forecast_demand, plan_replenishment


def test_forecast_tracks_level_and_weekly_pattern():
    rng = np.random.default_rng(0)
    weekly = np.array([1, 1, 1, 1, 1.1, 1.4, 1.3])
    history = rng.poisson(20 * np.tile(weekly, 12)).astype(float)
    fc = forecast_demand(history, horizon=14)
    assert len(fc.daily) == 14
    assert 15 < np.mean(fc.daily) < 28
    assert max(fc.seasonality) > 1.15  # weekend uplift learned


def test_stockout_and_order_quantity():
    plan = plan_replenishment([10.0] * 30, on_hand=25, incoming=[], lead_time_days=5, sigma=3, moq=50)
    assert plan.projected_stockout_day == 3
    assert plan.reorder_needed
    # 12 days x 10 + safety stock (ceil(1.65 * 3 * sqrt 5) = 12) - 25 on hand = 107 -> 110
    assert plan.recommended_qty == 110


def test_moq_and_incoming_orders():
    plan = plan_replenishment([2.0] * 30, on_hand=10, incoming=[(3, 20)], lead_time_days=2, sigma=1, moq=100)
    assert plan.projected_stockout_day is None or plan.projected_stockout_day > 10
    assert plan.recommended_qty in (0, 100)


def test_shelf_life_cap():
    plan = plan_replenishment([30.0] * 30, on_hand=0, incoming=[], lead_time_days=3, sigma=5, moq=10,
                              shelf_life_days=5)
    assert plan.capped_by_shelf_life
    assert plan.recommended_qty == 150
