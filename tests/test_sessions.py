"""Kill-zone session gating tests."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from bot.services.sessions import active_sessions, countdown_to_time_stop


def test_inside_london_killzone():
    # 03:30 US/Eastern = inside London 02:00-05:00
    eastern = ZoneInfo("America/New_York")
    now = datetime(2026, 1, 15, 3, 30, tzinfo=eastern).astimezone(timezone.utc)
    status = active_sessions(now, selected=["London", "NewYork"])
    assert status.allowed is True
    assert "London" in status.active


def test_outside_killzones():
    eastern = ZoneInfo("America/New_York")
    now = datetime(2026, 1, 15, 18, 0, tzinfo=eastern).astimezone(timezone.utc)
    status = active_sessions(now, selected=["London", "NewYork"])
    assert status.allowed is False
    assert "Outside selected kill zones" in status.message


def test_countdown():
    opened = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc)
    now = datetime(2026, 1, 15, 14, 30, tzinfo=timezone.utc)
    text = countdown_to_time_stop(opened, 4.0, now=now)
    assert "1h 30m" in text
