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


def test_stable_noisy_series_gets_slow_smoothing_and_no_trend():
    history = np.random.default_rng(3).poisson(20, 84).astype(float)
    fc = forecast_demand(history, horizon=14)
    assert fc.alpha <= 0.1
    assert fc.trend_per_day == 0.0
    assert abs(np.mean(fc.daily) - 20) < 3


def test_level_shift_gets_fast_smoothing_and_is_followed():
    rng = np.random.default_rng(4)
    history = np.concatenate([rng.poisson(20, 70), rng.poisson(50, 14)]).astype(float)
    fc = forecast_demand(history, horizon=7)
    assert fc.alpha >= 0.3
    assert np.mean(fc.daily) > 40  # a 28-day average would say ~35


def test_fixed_alpha_is_respected():
    history = np.random.default_rng(5).poisson(10, 60).astype(float)
    assert forecast_demand(history, alpha=0.35).alpha == 0.35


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
