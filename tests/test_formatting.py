"""Signal message formatting tests."""
from __future__ import annotations

from datetime import datetime, timezone

from bot.config import DISCLAIMER
from bot.services.formatting import format_daily_report, format_signal_message, format_stats


def test_signal_message_contains_required_fields():
    text = format_signal_message(
        pair="EURUSD",
        direction="BUY",
        entry=1.1,
        stop_loss=1.095,
        take_profit=1.11,
        lots=0.25,
        risk_amount=12.5,
        reward_amount=25.0,
        risk_reward=2.0,
        margin=275.0,
        expected_hold_hours=3.0,
        opened_at=datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc),
        reasoning="BOS with FVG fill. Liquidity sweep confirmed.",
        confidence=0.72,
        p_win=0.61,
        signal_id="abcdef12-3456-7890",
    )
    assert "EURUSD" in text
    assert "BUY" in text
    assert "Entry:" in text
    assert "SL:" in text
    assert "TP:" in text
    assert "Lots:" in text
    assert "Risk $:" in text
    assert "Potential profit $:" in text
    assert "RR:" in text
    assert "Margin:" in text
    assert "Expected hold:" in text
    assert "Time-stop countdown:" in text
    assert "Why:" in text
    assert "BOS with FVG fill" in text
    assert DISCLAIMER in text
    assert "never auto-traded" in DISCLAIMER.lower() or "Signals only" in DISCLAIMER


def test_no_trade_message():
    text = format_signal_message(
        pair="EURUSD",
        direction="NO_TRADE",
        entry=1.1,
        stop_loss=1.09,
        take_profit=1.12,
        lots=None,
        risk_amount=None,
        reward_amount=None,
        risk_reward=None,
        margin=None,
        expected_hold_hours=4.0,
        opened_at=datetime.now(timezone.utc),
        reasoning="Low confluence",
        no_trade_reason="account too small for this setup",
    )
    assert "NO_TRADE: account too small for this setup" in text


def test_daily_report_and_stats():
    report = format_daily_report(
        day_key="2026-01-15",
        trades=3,
        wins=2,
        losses=1,
        r_total=1.5,
        pnl_amount=42.0,
        rules_broken=["daily_cap"],
    )
    assert "Win rate: 67%" in report
    assert "Rules broken: daily_cap" in report

    stats = format_stats(7, [{"trades": 2, "wins": 1, "losses": 1, "r_total": 0.5, "pnl_amount": 10}])
    assert "7-day performance" in stats
    assert "Win rate: 50%" in stats
