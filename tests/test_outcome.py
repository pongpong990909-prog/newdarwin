from darwin2.core.horizons import Horizon
from darwin2.core.outcome import settle_symmetric_outcome


def horizon() -> Horizon:
    return Horizon(
        name="ultra",
        label="超短线",
        min_minutes=15,
        max_minutes=120,
        take_profit_pct=0.01,
        stop_loss_pct=0.01,
    )


def test_long_tp_hit():
    result = settle_symmetric_outcome(
        direction="long",
        entry_price=100.0,
        future_bars=[{"open_time": 0, "close_time": 899999, "high": 101.2, "low": 99.5, "close": 101.0}],
        horizon=horizon(),
        entry_time_ms=0,
    )
    assert result.outcome == "tp_hit"
    assert round(result.return_pct, 4) == 0.01
    assert result.elapsed_minutes == 14


def test_short_tp_hit():
    result = settle_symmetric_outcome(
        direction="short",
        entry_price=100.0,
        future_bars=[{"high": 100.4, "low": 98.8, "close": 99.0}],
        horizon=horizon(),
    )
    assert result.outcome == "tp_hit"
    assert round(result.return_pct, 4) == 0.01


def test_same_bar_is_conservative():
    result = settle_symmetric_outcome(
        direction="long",
        entry_price=100.0,
        future_bars=[{"high": 101.5, "low": 98.5, "close": 100.5}],
        horizon=horizon(),
    )
    assert result.outcome == "sl_hit"
