"""Outcome capture, outbox enqueue, and sync worker."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from bot.db.models import OutcomeOutbox, Signal
from bot.engine_client import EngineAPIError, EngineClient

log = logging.getLogger("bot.outcomes")

EXIT_REASONS = frozenset({"TP", "SL", "breakeven", "time_stop", "manual", "expired"})
REVIEW_LABELS = frozenset({"clean_setup", "messy", "late_entry", "wrong"})
MAX_ATTEMPTS = 8


def build_outcome_payload(signal: Signal) -> dict[str, Any]:
    """Privacy-safe payload: R-multiples only, no balances/tokens."""
    return {
        "signal_id": signal.signal_id,
        "engine_review_id": signal.engine_review_id,
        "feature_snapshot_id": signal.feature_snapshot_id,
        "symbol": signal.symbol,
        "direction": signal.direction,
        "user_action": signal.user_action or ("shadow_no_trade" if signal.shadow else None),
        "exit_reason": signal.exit_reason,
        "r_multiple": signal.r_multiple,
        "mae_r": signal.mae_r,
        "mfe_r": signal.mfe_r,
        "hold_minutes": signal.hold_minutes,
        "market_verified": bool(signal.market_verified),
        "review_label": signal.review_label,
        "shadow": bool(signal.shadow),
    }


def enqueue_outcome(session: Session, signal: Signal) -> OutcomeOutbox:
    payload = build_outcome_payload(signal)
    # Validate: no balance keys
    forbidden = {"balance", "password", "token", "risk_amount", "authorization"}
    for key in payload:
        if key.lower() in forbidden:
            raise ValueError(f"Forbidden key in outcome payload: {key}")

    existing = session.scalar(
        select(OutcomeOutbox).where(OutcomeOutbox.idempotency_key == signal.signal_id)
    )
    if existing:
        return existing

    row = OutcomeOutbox(
        signal_id=signal.signal_id,
        idempotency_key=signal.signal_id,
        payload_json=json.dumps(payload, default=str),
        status="pending",
        attempts=0,
        next_retry_at=datetime.utcnow(),
    )
    session.add(row)
    session.flush()
    return row


def close_signal(
    session: Session,
    signal: Signal,
    *,
    exit_reason: str,
    actual_exit: float | None,
    r_multiple: float | None,
    mae_r: float | None = None,
    mfe_r: float | None = None,
    market_verified: bool = False,
    hold_minutes: int | None = None,
    review_label: str | None = None,
) -> Signal:
    if exit_reason not in EXIT_REASONS:
        raise ValueError(f"invalid exit_reason: {exit_reason}")
    if review_label is not None and review_label not in REVIEW_LABELS:
        raise ValueError(f"invalid review_label: {review_label}")

    now = datetime.utcnow()
    signal.status = "closed"
    signal.exit_reason = exit_reason
    signal.actual_exit = actual_exit
    signal.r_multiple = r_multiple
    signal.mae_r = mae_r
    signal.mfe_r = mfe_r
    signal.market_verified = market_verified
    if hold_minutes is None and signal.created_at:
        hold_minutes = max(0, int((now - signal.created_at).total_seconds() // 60))
    signal.hold_minutes = hold_minutes
    if review_label:
        signal.review_label = review_label
    signal.closed_at = now
    enqueue_outcome(session, signal)
    return signal


def mark_user_action(session: Session, signal: Signal, action: str) -> Signal:
    action = action.lower()
    if action not in {"taken", "skipped"}:
        raise ValueError("action must be taken or skipped")
    signal.user_action = action
    if action == "taken":
        signal.status = "taken"
        signal.actual_entry = signal.entry
        signal.shadow = False
    else:
        signal.status = "skipped"
        signal.shadow = True
        # Shadow outcomes still sync after market verify / time horizon
    return signal


def set_review_label(session: Session, signal: Signal, label: str) -> Signal:
    if label not in REVIEW_LABELS:
        raise ValueError(f"invalid review_label: {label}")
    signal.review_label = label
    # Update outbox payload if present
    row = session.scalar(
        select(OutcomeOutbox).where(OutcomeOutbox.idempotency_key == signal.signal_id)
    )
    if row and row.status == "pending":
        payload = json.loads(row.payload_json)
        payload["review_label"] = label
        row.payload_json = json.dumps(payload)
    elif row is None and signal.status == "closed":
        enqueue_outcome(session, signal)
    return signal


def _backoff_seconds(attempts: int) -> int:
    return min(3600, 2 ** max(0, attempts))


def sync_pending_outcomes(
    session: Session,
    client: EngineClient,
    *,
    now: datetime | None = None,
    limit: int = 50,
) -> dict[str, int]:
    """Process outbox. Idempotent: 409 counts as sent. Retries with backoff."""
    now = now or datetime.utcnow()
    rows = session.scalars(
        select(OutcomeOutbox)
        .where(
            OutcomeOutbox.status.in_(("pending", "failed")),
            OutcomeOutbox.next_retry_at <= now,
            OutcomeOutbox.attempts < MAX_ATTEMPTS,
        )
        .order_by(OutcomeOutbox.id)
        .limit(limit)
    ).all()

    stats = {"sent": 0, "failed": 0, "dead": 0, "duplicate": 0}
    for row in rows:
        payload = json.loads(row.payload_json)
        try:
            status, _body = client.post_outcome(payload, idempotency_key=row.idempotency_key)
            row.attempts += 1
            if status == 409:
                row.status = "sent"
                row.sent_at = datetime.utcnow()
                stats["duplicate"] += 1
                stats["sent"] += 1
            else:
                row.status = "sent"
                row.sent_at = datetime.utcnow()
                stats["sent"] += 1
            row.last_error = None
        except EngineAPIError as exc:
            row.attempts += 1
            row.last_error = str(exc)[:500]
            # Never log tokens — message is already sanitized
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "dead"
                stats["dead"] += 1
            else:
                row.status = "failed"
                row.next_retry_at = datetime.utcnow() + timedelta(seconds=_backoff_seconds(row.attempts))
                stats["failed"] += 1
            log.warning(
                "outcome sync failed signal_id=%s attempt=%s status=%s",
                row.signal_id,
                row.attempts,
                exc.status_code,
            )
        except Exception as exc:
            row.attempts += 1
            row.last_error = str(exc)[:500]
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "dead"
                stats["dead"] += 1
            else:
                row.status = "failed"
                row.next_retry_at = datetime.utcnow() + timedelta(seconds=_backoff_seconds(row.attempts))
                stats["failed"] += 1
    return stats


def compute_r_multiple(
    *,
    direction: str,
    entry: float,
    stop_loss: float,
    exit_price: float,
) -> float:
    risk = abs(entry - stop_loss)
    if risk <= 0:
        return 0.0
    if direction.upper() == "BUY":
        return round((exit_price - entry) / risk, 4)
    return round((entry - exit_price) / risk, 4)


def verify_from_price_path(
    *,
    direction: str,
    entry: float,
    stop_loss: float,
    take_profit: float | None,
    highs: list[float],
    lows: list[float],
    time_stop: bool = False,
) -> dict[str, Any]:
    """Simple path check: first hit TP or SL; track MAE/MFE in R."""
    risk = abs(entry - stop_loss)
    if risk <= 0:
        return {"exit_reason": "expired", "r_multiple": 0.0, "mae_r": 0.0, "mfe_r": 0.0, "market_verified": False}

    mae = 0.0
    mfe = 0.0
    direction_u = direction.upper()
    for hi, lo in zip(highs, lows):
        if direction_u == "BUY":
            mfe = max(mfe, (hi - entry) / risk)
            mae = max(mae, (entry - lo) / risk)
            if lo <= stop_loss:
                return {
                    "exit_reason": "SL",
                    "exit_price": stop_loss,
                    "r_multiple": -1.0,
                    "mae_r": round(mae, 4),
                    "mfe_r": round(mfe, 4),
                    "market_verified": True,
                }
            if take_profit is not None and hi >= take_profit:
                return {
                    "exit_reason": "TP",
                    "exit_price": take_profit,
                    "r_multiple": round((take_profit - entry) / risk, 4),
                    "mae_r": round(mae, 4),
                    "mfe_r": round(mfe, 4),
                    "market_verified": True,
                }
        else:
            mfe = max(mfe, (entry - lo) / risk)
            mae = max(mae, (hi - entry) / risk)
            if hi >= stop_loss:
                return {
                    "exit_reason": "SL",
                    "exit_price": stop_loss,
                    "r_multiple": -1.0,
                    "mae_r": round(mae, 4),
                    "mfe_r": round(mfe, 4),
                    "market_verified": True,
                }
            if take_profit is not None and lo <= take_profit:
                return {
                    "exit_reason": "TP",
                    "exit_price": take_profit,
                    "r_multiple": round((entry - take_profit) / risk, 4),
                    "mae_r": round(mae, 4),
                    "mfe_r": round(mfe, 4),
                    "market_verified": True,
                }

    # 1R touch for management (not exit)
    hit_1r = mfe >= 1.0
    reason = "time_stop" if time_stop else "expired"
    # Mark-to-market at last close approx mid of last bar
    last_mid = (highs[-1] + lows[-1]) / 2 if highs and lows else entry
    return {
        "exit_reason": reason,
        "exit_price": last_mid,
        "r_multiple": compute_r_multiple(
            direction=direction_u, entry=entry, stop_loss=stop_loss, exit_price=last_mid
        ),
        "mae_r": round(mae, 4),
        "mfe_r": round(mfe, 4),
        "market_verified": True,
        "hit_1r": hit_1r,
    }


PricePathFn = Callable[[str], tuple[list[float], list[float]]]
