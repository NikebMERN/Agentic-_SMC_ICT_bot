"""Confidence threshold gating for signal creation."""
from __future__ import annotations

from bot.db.models import UserAccount
from bot.db.session import session_scope
from bot.services.signals import create_signal_from_analyze


def test_min_confidence_forces_no_trade(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/t.db")
    from bot.db.session import init_db

    init_db()
    payload = {
        "signal": {
            "direction": "BUY",
            "entry": 1.1,
            "sl": 1.09,
            "tp1": 1.11,
            "tp2": 1.12,
            "confidence": 40,
            "tier": "low",
            "setup_name": "test",
            "reasons": ["demo"],
        },
        "decision": {},
        "ml": {},
    }
    with session_scope() as session:
        user = UserAccount(
            telegram_id=42,
            chat_id=42,
            balance=1000,
            risk_pct=1.0,
            setup_complete=True,
            min_confidence=0.5,
        )
        session.add(user)
        session.flush()
        signal, text = create_signal_from_analyze(
            session, user, payload, symbol="EURUSD", min_confidence=0.5
        )
        assert signal.direction == "NO_TRADE"
        assert "below your minimum" in text.lower() or "NO_TRADE" in text
