"""Daily discipline limit tests."""
from __future__ import annotations

from datetime import datetime, timezone

from freezegun import freeze_time

from bot.services.discipline import (
    DisciplineState,
    check_can_send_signal,
    register_closed_trade,
    register_taken_trade,
)


def _state(**kwargs) -> DisciplineState:
    base = DisciplineState(
        day_key="2026-01-15",
        signals_today=0,
        consecutive_losses=0,
        day_pnl_r=0.0,
        daily_loss_cap_pct=3.0,
        balance=1000.0,
        paused=False,
        reason=None,
    )
    for k, v in kwargs.items():
        setattr(base, k, v)
    return base


@freeze_time("2026-01-15 15:00:00", tz_offset=0)
def test_allows_when_fresh():
    check = check_can_send_signal(_state())
    assert check.allowed is True


@freeze_time("2026-01-15 15:00:00", tz_offset=0)
def test_pauses_after_three_trades():
    state = _state(signals_today=3)
    check = check_can_send_signal(state)
    assert check.allowed is False
    assert "Daily trade limit" in (check.reason or "")


@freeze_time("2026-01-15 15:00:00", tz_offset=0)
def test_pauses_after_two_consecutive_losses():
    state = _state()
    state = register_closed_trade(state, -1.0)
    state = register_closed_trade(state, -1.0)
    check = check_can_send_signal(state)
    assert check.allowed is False
    assert "consecutive losses" in (check.reason or "").lower()


@freeze_time("2026-01-15 15:00:00", tz_offset=0)
def test_pauses_on_daily_loss_cap():
    state = _state(day_pnl_r=-3.0)
    check = check_can_send_signal(state)
    assert check.allowed is False
    assert "loss cap" in (check.reason or "").lower()


@freeze_time("2026-01-15 15:00:00", tz_offset=0)
def test_win_resets_loss_streak():
    state = _state()
    state = register_closed_trade(state, -1.0)
    state = register_closed_trade(state, 1.5)
    assert state.consecutive_losses == 0
    check = check_can_send_signal(state)
    assert check.allowed is True


@freeze_time("2026-01-16 15:00:00", tz_offset=0)
def test_resets_next_day():
    state = _state(day_key="2026-01-15", signals_today=3, paused=True, reason="limit")
    check = check_can_send_signal(state)
    assert check.allowed is True
    assert check.state.signals_today == 0
