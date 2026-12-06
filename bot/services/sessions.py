"""Kill-zone / session gating for intraday mode (client-side, no SMC logic)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from bot.config import DEFAULT_KILLZONES, get_settings

EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class SessionStatus:
    allowed: bool
    active: list[str]
    message: str
    now_eastern: datetime


def _in_window(t: time, start: time, end: time) -> bool:
    if start <= end:
        return start <= t < end
    return t >= start or t < end


def active_sessions(
    now: datetime | None = None,
    *,
    selected: list[str] | None = None,
    killzones: dict[str, tuple[time, time]] | None = None,
) -> SessionStatus:
    """Return whether signals are allowed inside configured kill zones."""
    zones = killzones if killzones is not None else get_settings().killzones
    if not zones:
        zones = dict(DEFAULT_KILLZONES)

    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    eastern = now.astimezone(EASTERN)
    t = eastern.time()

    active = [name for name, (start, end) in zones.items() if _in_window(t, start, end)]
    selected_set = {s.strip() for s in (selected or list(zones.keys())) if s.strip()}
    matched = [s for s in active if s in selected_set]

    if matched:
        return SessionStatus(
            allowed=True,
            active=matched,
            message=f"Inside kill zone: {', '.join(matched)}",
            now_eastern=eastern,
        )

    names = ", ".join(sorted(selected_set)) or ", ".join(zones.keys())
    return SessionStatus(
        allowed=False,
        active=active,
        message=(
            f"Outside selected kill zones ({names}). "
            f"Current US/Eastern time: {eastern.strftime('%H:%M')}. "
            "No intraday signal will be sent."
        ),
        now_eastern=eastern,
    )


def countdown_to_time_stop(opened_at: datetime, hold_hours: float = 4.0, now: datetime | None = None) -> str:
    if opened_at.tzinfo is None:
        opened_at = opened_at.replace(tzinfo=timezone.utc)
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    from datetime import timedelta

    deadline = opened_at + timedelta(hours=hold_hours)
    remaining = deadline - now
    if remaining.total_seconds() <= 0:
        return "0m (time stop reached)"
    hours, rem = divmod(int(remaining.total_seconds()), 3600)
    minutes = rem // 60
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"
