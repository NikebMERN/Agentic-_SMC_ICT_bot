"""User account persistence helpers."""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from bot.config import DEFAULT_PAIRS
from bot.db.models import DailyStats, UserAccount
from bot.services.discipline import (
    DisciplineState,
    check_can_send_signal,
    register_closed_trade,
    register_taken_trade,
    reset_if_new_day,
    trading_day_key,
)
from bot.services.validation import (
    ValidationError,
    parse_balance,
    parse_currency,
    parse_daily_loss_cap,
    parse_leverage,
    parse_lot,
    parse_risk_pct,
    parse_symbol,
)


def get_or_create_user(session: Session, telegram_id: int, chat_id: int, username: str | None = None) -> UserAccount:
    user = session.scalar(select(UserAccount).where(UserAccount.telegram_id == telegram_id))
    if user:
        user.chat_id = chat_id
        if username:
            user.username = username
        return user
    user = UserAccount(
        telegram_id=telegram_id,
        chat_id=chat_id,
        username=username,
        pairs_json=json.dumps(list(DEFAULT_PAIRS[:5])),
        sessions_json=json.dumps(["London", "NewYork"]),
        day_key=trading_day_key(),
    )
    session.add(user)
    session.flush()
    return user


def apply_setup(
    user: UserAccount,
    *,
    balance: Any,
    currency: Any,
    leverage: Any,
    risk_pct: Any,
    min_lot: Any,
    lot_step: Any,
) -> UserAccount:
    user.balance = parse_balance(balance)
    user.currency = parse_currency(currency)
    user.leverage = parse_leverage(leverage)
    user.risk_pct = parse_risk_pct(risk_pct)
    user.min_lot = parse_lot(min_lot, name="min_lot")
    user.lot_step = parse_lot(lot_step, name="lot_step")
    if user.lot_step > user.min_lot:
        raise ValidationError("lot_step cannot be greater than min_lot.")
    user.setup_complete = True
    user.updated_at = datetime.utcnow()
    return user


def update_balance(user: UserAccount, raw: Any) -> UserAccount:
    user.balance = parse_balance(raw)
    user.updated_at = datetime.utcnow()
    return user


def update_risk(user: UserAccount, raw: Any) -> UserAccount:
    # /risk sets daily loss cap per plan
    user.daily_loss_cap_pct = parse_daily_loss_cap(raw)
    user.updated_at = datetime.utcnow()
    return user


def set_mode(user: UserAccount, mode: str) -> UserAccount:
    mode = mode.strip().lower()
    if mode not in {"intraday", "scalping", "swing"}:
        raise ValidationError("Mode must be intraday, scalping, or swing.")
    user.mode = mode
    return user


def set_pairs(user: UserAccount, pairs: list[str]) -> UserAccount:
    cleaned = [parse_symbol(p) for p in pairs]
    if not cleaned:
        raise ValidationError("Select at least one pair.")
    user.pairs_json = json.dumps(cleaned)
    return user


def set_sessions(user: UserAccount, sessions: list[str]) -> UserAccount:
    cleaned = [s.strip() for s in sessions if s.strip()]
    if not cleaned:
        raise ValidationError("Select at least one session.")
    user.sessions_json = json.dumps(cleaned)
    return user


def get_pairs(user: UserAccount) -> list[str]:
    try:
        return list(json.loads(user.pairs_json or "[]"))
    except json.JSONDecodeError:
        return list(DEFAULT_PAIRS[:5])


def get_sessions(user: UserAccount) -> list[str]:
    try:
        return list(json.loads(user.sessions_json or '["London","NewYork"]'))
    except json.JSONDecodeError:
        return ["London", "NewYork"]


def get_paused_pairs(user: UserAccount) -> dict[str, str]:
    try:
        data = json.loads(user.paused_pairs_json or "{}")
        return {str(k).upper(): str(v) for k, v in data.items()}
    except json.JSONDecodeError:
        return {}


def set_paused_pairs(user: UserAccount, paused: dict[str, str]) -> UserAccount:
    user.paused_pairs_json = json.dumps(paused)
    return user


def to_discipline_state(user: UserAccount) -> DisciplineState:
    return DisciplineState(
        day_key=user.day_key or "",
        signals_today=user.signals_today or 0,
        consecutive_losses=user.consecutive_losses or 0,
        day_pnl_r=user.day_pnl_r or 0.0,
        daily_loss_cap_pct=user.daily_loss_cap_pct or 3.0,
        balance=user.balance or 0.0,
        paused=bool(user.discipline_paused),
        reason=user.discipline_reason,
        daily_profit_target_pct=getattr(user, "daily_profit_target_pct", None) or 2.0,
    )


def apply_discipline_state(user: UserAccount, state: DisciplineState) -> UserAccount:
    user.day_key = state.day_key
    user.signals_today = state.signals_today
    user.consecutive_losses = state.consecutive_losses
    user.day_pnl_r = state.day_pnl_r
    user.discipline_paused = state.paused
    user.discipline_reason = state.reason
    return user


def ensure_day_and_check(user: UserAccount) -> tuple[bool, str | None]:
    state = reset_if_new_day(to_discipline_state(user))
    check = check_can_send_signal(state)
    apply_discipline_state(user, check.state)
    return check.allowed, check.reason


def note_taken(user: UserAccount) -> None:
    state = register_taken_trade(to_discipline_state(user))
    apply_discipline_state(user, state)


def note_closed(user: UserAccount, r_multiple: float) -> None:
    state = register_closed_trade(to_discipline_state(user), r_multiple)
    apply_discipline_state(user, state)


def upsert_daily_stats(
    session: Session,
    telegram_id: int,
    *,
    r_multiple: float,
    pnl_amount: float,
    win: bool,
    rule_broken: str | None = None,
) -> DailyStats:
    day = trading_day_key()
    row = session.scalar(
        select(DailyStats).where(DailyStats.telegram_id == telegram_id, DailyStats.day_key == day)
    )
    if not row:
        row = DailyStats(telegram_id=telegram_id, day_key=day)
        session.add(row)
    row.trades += 1
    if win:
        row.wins += 1
    else:
        row.losses += 1
    row.r_total = round(row.r_total + r_multiple, 4)
    row.pnl_amount = round(row.pnl_amount + pnl_amount, 2)
    if rule_broken:
        existing = [x for x in (row.rules_broken or "").split("|") if x]
        if rule_broken not in existing:
            existing.append(rule_broken)
        row.rules_broken = "|".join(existing)
    return row
