"""Create and manage local signal records from engine analyze results."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from bot.db.models import Signal, UserAccount
from bot.engine_client import extract_decision
from bot.services.lot_sizing import calculate_lot
from bot.services.formatting import format_signal_message
from bot.services.users import get_paused_pairs


def create_signal_from_analyze(
    session: Session,
    user: UserAccount,
    analyze_result: dict[str, Any],
    *,
    symbol: str,
    quote_to_usd: float | None = None,
    opened_at: datetime | None = None,
    min_confidence: float | None = None,
) -> tuple[Signal, str]:
    opened_at = opened_at or datetime.utcnow()
    decided = extract_decision(analyze_result)
    direction = decided["direction"]
    hold_hours = 4.0
    time_stop = opened_at + timedelta(hours=4)

    floor = min_confidence
    if floor is None:
        floor = float(getattr(user, "min_confidence", None) or 0.5)
    conf = decided.get("confidence")
    if (
        direction in {"BUY", "SELL"}
        and conf is not None
        and float(conf) < float(floor)
    ):
        direction = "NO_TRADE"
        no_trade_reason = (
            f"Confidence {float(conf):.0%} below your minimum {float(floor):.0%}"
        )
    else:
        no_trade_reason = None

    lot = None
    engine_lot = decided.get("lot_size")
    if direction in {"BUY", "SELL"} and decided["entry"] and decided["stop_loss"] and decided["take_profit"]:
        if engine_lot:
            class _EngineLot:
                no_trade = False
                lot_size = float(engine_lot)
                risk_amount = float(decided.get("risk_money") or 0)
                reward_amount = 0.0
                risk_reward = decided.get("risk_reward")
                margin_required = None
            lot = _EngineLot()
        else:
            lot = calculate_lot(
                symbol,
                balance=user.balance,
                risk_pct=user.risk_pct,
                entry=decided["entry"],
                stop_loss=decided["stop_loss"],
                take_profit=decided["take_profit"],
                min_lot=user.min_lot,
                lot_step=user.lot_step,
                leverage=user.leverage,
                quote_to_usd=quote_to_usd,
            )
            if lot.no_trade:
                direction = "NO_TRADE"
                no_trade_reason = lot.no_trade_reason

    hist = decided.get("history") or {}
    news = decided.get("news") or {}
    news_warning = None
    if news.get("unavailable") or news.get("bias") == "unavailable":
        news_warning = f"News unavailable: {news.get('unavailable_reason') or 'feed down — treat with caution'}"
    elif news.get("block") or news.get("bias") == "block":
        news_warning = "News block: high-impact event near trade horizon"
    elif news.get("items"):
        news_warning = "News: " + "; ".join(
            str(i.get("title") or i.get("event") or "event") for i in news["items"][:2]
        )

    signal = Signal(
        signal_id=str(uuid4()),
        telegram_id=user.telegram_id,
        symbol=symbol.upper(),
        direction=direction,
        entry=decided["entry"],
        stop_loss=decided["stop_loss"],
        take_profit=decided.get("tp2") or decided["take_profit"],
        confidence=decided["confidence"] or 0.0,
        p_win=float(decided["p_win"]) if decided["p_win"] is not None else None,
        reasoning=str(decided["reasoning"] or ""),
        expected_hold_hours=hold_hours,
        time_stop_at=time_stop,
        lot_size=None if not lot or lot.no_trade else lot.lot_size,
        risk_amount=None if not lot or lot.no_trade else lot.risk_amount,
        reward_amount=None if not lot or lot.no_trade else lot.reward_amount,
        risk_reward=None if not lot else lot.risk_reward,
        margin_required=None if not lot or lot.no_trade else lot.margin_required,
        engine_review_id=decided.get("engine_review_id"),
        feature_snapshot_id=decided.get("feature_snapshot_id"),
        engine_payload_json=json.dumps(
            {"decision": analyze_result.get("decision"), "signal": analyze_result.get("signal")},
            default=str,
        ),
        status="no_trade" if direction == "NO_TRADE" else "open",
        shadow=direction == "NO_TRADE",
        created_at=opened_at,
    )
    session.add(signal)
    session.flush()

    text = format_signal_message(
        pair=signal.symbol,
        direction=signal.direction,
        entry=signal.entry,
        stop_loss=signal.stop_loss,
        take_profit=signal.take_profit,
        lots=signal.lot_size,
        risk_amount=signal.risk_amount,
        reward_amount=signal.reward_amount,
        risk_reward=signal.risk_reward,
        margin=signal.margin_required,
        expected_hold_hours=signal.expected_hold_hours,
        opened_at=opened_at,
        reasoning=signal.reasoning,
        confidence=signal.confidence,
        p_win=signal.p_win,
        signal_id=signal.signal_id,
        no_trade_reason=no_trade_reason,
        session_note=f"Kill zone: {decided.get('killzone')}" if decided.get("killzone") else None,
        setup_name=decided.get("setup_name"),
        tier=decided.get("tier"),
        tp1=decided.get("tp1"),
        tp2=decided.get("tp2"),
        sample_size=decided.get("sample_size"),
        history_note=hist.get("note"),
        news_warning=news_warning,
    )
    return signal, text


def get_signal_by_id(session: Session, signal_id: str) -> Signal | None:
    return session.scalar(select(Signal).where(Signal.signal_id == signal_id))


def check_pair_allowed(user: UserAccount, symbol: str) -> tuple[bool, str | None]:
    paused = get_paused_pairs(user)
    sym = symbol.upper()
    if sym in paused:
        return False, f"Signals paused for {sym}: {paused[sym]}"
    return True, None
