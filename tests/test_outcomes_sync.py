"""Outcome outbox: retries, duplicate prevention, privacy."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

import httpx
import pytest
import respx

from bot.db.models import OutcomeOutbox, Signal
from bot.engine_client import EngineClient
from bot.services.outcomes import (
    build_outcome_payload,
    close_signal,
    enqueue_outcome,
    sync_pending_outcomes,
)


def _signal(**kwargs) -> Signal:
    defaults = dict(
        signal_id=str(uuid4()),
        telegram_id=1,
        symbol="EURUSD",
        direction="BUY",
        entry=1.1,
        stop_loss=1.095,
        take_profit=1.11,
        status="taken",
        user_action="taken",
        engine_review_id=42,
        feature_snapshot_id="snap-1",
        created_at=datetime.utcnow() - timedelta(hours=1),
    )
    defaults.update(kwargs)
    return Signal(**defaults)


def test_payload_has_no_balances(db_session):
    sig = _signal(risk_amount=50.0, lot_size=0.2)
    db_session.add(sig)
    db_session.flush()
    close_signal(
        db_session,
        sig,
        exit_reason="TP",
        actual_exit=1.11,
        r_multiple=2.0,
        mae_r=0.3,
        mfe_r=2.1,
        market_verified=True,
    )
    payload = build_outcome_payload(sig)
    assert "balance" not in payload
    assert "risk_amount" not in payload
    assert "lot_size" not in payload
    assert payload["r_multiple"] == 2.0
    assert payload["signal_id"] == sig.signal_id


def test_enqueue_is_idempotent(db_session):
    sig = _signal()
    db_session.add(sig)
    db_session.flush()
    a = enqueue_outcome(db_session, sig)
    b = enqueue_outcome(db_session, sig)
    assert a.id == b.id
    rows = db_session.query(OutcomeOutbox).all()
    assert len(rows) == 1


@respx.mock
def test_sync_success_and_duplicate_409(db_session):
    sig = _signal()
    db_session.add(sig)
    db_session.flush()
    close_signal(
        db_session,
        sig,
        exit_reason="SL",
        actual_exit=1.095,
        r_multiple=-1.0,
        market_verified=True,
    )
    db_session.flush()

    # login
    respx.post("https://engine.test/login").mock(
        return_value=httpx.Response(200, json={"access_token": "tok"})
    )
    route = respx.post("https://engine.test/outcomes").mock(
        return_value=httpx.Response(200, json={"signal_id": sig.signal_id})
    )

    client = EngineClient(
        base_url="https://engine.test",
        email="bot@example.com",
        password="secret",
    )
    stats = sync_pending_outcomes(db_session, client)
    assert stats["sent"] == 1
    assert route.called
    assert "Authorization" in route.calls[0].request.headers
    assert route.calls[0].request.headers["Idempotency-Key"] == sig.signal_id

    # Second sync: mark pending again and get 409
    row = db_session.query(OutcomeOutbox).one()
    row.status = "pending"
    row.attempts = 0
    row.next_retry_at = datetime.utcnow() - timedelta(seconds=1)
    respx.post("https://engine.test/outcomes").mock(
        return_value=httpx.Response(409, json={"signal_id": sig.signal_id, "detail": "duplicate"})
    )
    stats2 = sync_pending_outcomes(db_session, client)
    assert stats2["sent"] == 1
    assert stats2["duplicate"] == 1
    assert db_session.query(OutcomeOutbox).one().status == "sent"
    client.close()


@respx.mock
def test_sync_retries_then_recovers(db_session):
    sig = _signal()
    db_session.add(sig)
    db_session.flush()
    enqueue_outcome(db_session, sig)
    db_session.flush()

    respx.post("https://engine.test/login").mock(
        return_value=httpx.Response(200, json={"access_token": "tok"})
    )
    respx.post("https://engine.test/outcomes").mock(
        return_value=httpx.Response(500, json={"error": "boom"})
    )

    client = EngineClient(base_url="https://engine.test", email="a", password="b")
    stats = sync_pending_outcomes(db_session, client)
    assert stats["failed"] == 1
    row = db_session.query(OutcomeOutbox).one()
    assert row.status == "failed"
    assert row.attempts == 1
    assert row.next_retry_at > datetime.utcnow() - timedelta(seconds=5)

    # Force retry window and succeed
    row.next_retry_at = datetime.utcnow() - timedelta(seconds=1)
    respx.post("https://engine.test/outcomes").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    stats2 = sync_pending_outcomes(db_session, client)
    assert stats2["sent"] == 1
    assert db_session.query(OutcomeOutbox).one().status == "sent"
    client.close()


def test_duplicate_prevention_same_idempotency_key(db_session):
    sig = _signal()
    db_session.add(sig)
    db_session.flush()
    enqueue_outcome(db_session, sig)
    # Attempt to insert duplicate key manually should be prevented by unique + helper
    again = enqueue_outcome(db_session, sig)
    assert again.idempotency_key == sig.signal_id
    assert db_session.query(OutcomeOutbox).count() == 1
