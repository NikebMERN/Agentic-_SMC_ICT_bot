"""Daily discipline rules: loss cap, trade count, consecutive losses."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone


MAX_TRADES_PER_DAY = 3
MAX_CONSECUTIVE_LOSSES = 2
DEFAULT_DAILY_LOSS_CAP_PCT = 3.0


@dataclass
class DisciplineState:
    day_key: str
    signals_today: int
    consecutive_losses: int
    day_pnl_r: float
    daily_loss_cap_pct: float
    balance: float
    paused: bool
    reason: str | None = None
    daily_profit_target_pct: float = 2.0


@dataclass(frozen=True)
class DisciplineCheck:
    allowed: bool
    reason: str | None
    state: DisciplineState


def trading_day_key(now: datetime | None = None) -> str:
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    # Use US/Eastern trading day for FX sessions
    from zoneinfo import ZoneInfo

    return now.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d")


def reset_if_new_day(state: DisciplineState, now: datetime | None = None) -> DisciplineState:
    key = trading_day_key(now)
    if state.day_key == key:
        return state
    return DisciplineState(
        day_key=key,
        signals_today=0,
        consecutive_losses=0,
        day_pnl_r=0.0,
        daily_loss_cap_pct=state.daily_loss_cap_pct,
        balance=state.balance,
        paused=False,
        reason=None,
        daily_profit_target_pct=getattr(state, "daily_profit_target_pct", 2.0),
    )


def check_can_send_signal(state: DisciplineState, now: datetime | None = None) -> DisciplineCheck:
    state = reset_if_new_day(state, now)
    if state.paused and state.day_key == trading_day_key(now):
        return DisciplineCheck(False, state.reason or "Paused for the rest of the day.", state)

    loss_cap_r = -(abs(state.daily_loss_cap_pct) / 100.0) * 100  # express as R budget ~ cap%
    # day_pnl_r is sum of R-multiples; pause when cumulative R <= -daily_loss_cap_pct
    # Interpreting daily loss cap as: stop when day_pnl_r <= -daily_loss_cap_pct (e.g. -3.0R ≈ 3%)
    if state.day_pnl_r <= -abs(state.daily_loss_cap_pct):
        reason = (
            f"Daily loss cap reached ({state.day_pnl_r:.2f}R ≤ "
            f"-{abs(state.daily_loss_cap_pct):.1f}R). Signals resume next day."
        )
        state.paused = True
        state.reason = reason
        return DisciplineCheck(False, reason, state)

    profit_target = abs(getattr(state, "daily_profit_target_pct", 2.0) or 2.0)
    if state.day_pnl_r >= profit_target:
        reason = (
            f"Daily profit target reached ({state.day_pnl_r:.2f}R ≥ "
            f"{profit_target:.1f}R). Signals resume next day."
        )
        state.paused = True
        state.reason = reason
        return DisciplineCheck(False, reason, state)

    if state.signals_today >= MAX_TRADES_PER_DAY:
        reason = (
            f"Daily trade limit reached ({MAX_TRADES_PER_DAY} trades). "
            "Signals resume next day."
        )
        state.paused = True
        state.reason = reason
        return DisciplineCheck(False, reason, state)

    if state.consecutive_losses >= MAX_CONSECUTIVE_LOSSES:
        reason = (
            f"{MAX_CONSECUTIVE_LOSSES} consecutive losses. "
            "Signals paused until next day."
        )
        state.paused = True
        state.reason = reason
        return DisciplineCheck(False, reason, state)

    return DisciplineCheck(True, None, state)


def register_taken_trade(state: DisciplineState) -> DisciplineState:
    state = reset_if_new_day(state)
    state.signals_today += 1
    return state


def register_closed_trade(state: DisciplineState, r_multiple: float) -> DisciplineState:
    state = reset_if_new_day(state)
    state.day_pnl_r = round(state.day_pnl_r + r_multiple, 4)
    if r_multiple < 0:
        state.consecutive_losses += 1
    else:
        state.consecutive_losses = 0
    # Re-evaluate pause after update
    check = check_can_send_signal(state)
    return check.state
