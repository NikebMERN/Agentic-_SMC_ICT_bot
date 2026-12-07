"""SQLAlchemy models for local bot state (not engine training storage)."""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _uuid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class UserAccount(Base):
    __tablename__ = "user_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, unique=True, nullable=False, index=True)
    chat_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    username: Mapped[str | None] = mapped_column(String(128), nullable=True)

    balance: Mapped[float] = mapped_column(Float, default=0.0)
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    leverage: Mapped[int] = mapped_column(Integer, default=100)
    risk_pct: Mapped[float] = mapped_column(Float, default=1.0)  # percent, e.g. 1.0 = 1%
    daily_loss_cap_pct: Mapped[float] = mapped_column(Float, default=3.0)
    daily_profit_target_pct: Mapped[float] = mapped_column(Float, default=2.0)
    signals_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    min_confidence: Mapped[float] = mapped_column(Float, default=0.5)
    min_lot: Mapped[float] = mapped_column(Float, default=0.01)
    lot_step: Mapped[float] = mapped_column(Float, default=0.01)
    setup_complete: Mapped[bool] = mapped_column(Boolean, default=False)

    mode: Mapped[str] = mapped_column(String(16), default="intraday")
    pairs_json: Mapped[str] = mapped_column(Text, default="[]")
    sessions_json: Mapped[str] = mapped_column(Text, default='["London","NewYork"]')
    paused_pairs_json: Mapped[str] = mapped_column(Text, default="{}")  # symbol -> reason

    signals_today: Mapped[int] = mapped_column(Integer, default=0)
    consecutive_losses: Mapped[int] = mapped_column(Integer, default=0)
    day_pnl_r: Mapped[float] = mapped_column(Float, default=0.0)
    day_key: Mapped[str] = mapped_column(String(16), default="")  # YYYY-MM-DD in user trading day
    discipline_paused: Mapped[bool] = mapped_column(Boolean, default=False)
    discipline_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Signal(Base):
    __tablename__ = "signals"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(36), unique=True, default=_uuid, index=True)
    telegram_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)

    symbol: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)  # BUY/SELL/NO_TRADE
    entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    stop_loss: Mapped[float | None] = mapped_column(Float, nullable=True)
    take_profit: Mapped[float | None] = mapped_column(Float, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    p_win: Mapped[float | None] = mapped_column(Float, nullable=True)
    reasoning: Mapped[str] = mapped_column(Text, default="")
    expected_hold_hours: Mapped[float] = mapped_column(Float, default=4.0)
    time_stop_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    lot_size: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    reward_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    risk_reward: Mapped[float | None] = mapped_column(Float, nullable=True)
    margin_required: Mapped[float | None] = mapped_column(Float, nullable=True)

    engine_review_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    feature_snapshot_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    engine_payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    # open | taken | skipped | closed | shadow | no_trade
    user_action: Mapped[str | None] = mapped_column(String(24), nullable=True)
    actual_entry: Mapped[float | None] = mapped_column(Float, nullable=True)
    actual_exit: Mapped[float | None] = mapped_column(Float, nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(24), nullable=True)
    r_multiple: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    mfe_r: Mapped[float | None] = mapped_column(Float, nullable=True)
    hold_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    market_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    review_label: Mapped[str | None] = mapped_column(String(32), nullable=True)
    shadow: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_1r_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_tp_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_sl_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    alert_time_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class OutcomeOutbox(Base):
    __tablename__ = "outcome_outbox"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_outbox_idempotency"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    signal_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    # pending | sent | failed | dead
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    next_retry_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class DailyStats(Base):
    __tablename__ = "daily_stats"
    __table_args__ = (UniqueConstraint("telegram_id", "day_key", name="uq_daily_stats"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    day_key: Mapped[str] = mapped_column(String(16), nullable=False)
    trades: Mapped[int] = mapped_column(Integer, default=0)
    wins: Mapped[int] = mapped_column(Integer, default=0)
    losses: Mapped[int] = mapped_column(Integer, default=0)
    r_total: Mapped[float] = mapped_column(Float, default=0.0)
    pnl_amount: Mapped[float] = mapped_column(Float, default=0.0)
    rules_broken: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class AdminAudit(Base):
    __tablename__ = "admin_audit"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    telegram_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
