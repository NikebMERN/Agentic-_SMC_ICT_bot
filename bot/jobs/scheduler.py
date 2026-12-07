"""Lightweight background loops (thread-based) for sync and alerts."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Callable

from sqlalchemy import select

from bot.db.models import DailyStats, Signal, UserAccount
from bot.db.session import session_scope
from bot.engine_client import EngineClient
from bot.services.discipline import trading_day_key
from bot.services.formatting import format_daily_report
from bot.services.outcomes import close_signal, sync_pending_outcomes, verify_from_price_path
from bot.services.users import get_or_create_user, note_closed, upsert_daily_stats

log = logging.getLogger("bot.jobs")

_stop = threading.Event()
_threads: list[threading.Thread] = []


def start_background_jobs(application, *, price_path_fn: Callable | None = None) -> None:
    """Start daemon threads. `application` is PTB Application for sending messages."""
    global _stop
    _stop = threading.Event()

    def sync_loop():
        while not _stop.is_set():
            try:
                with session_scope() as session:
                    with EngineClient() as client:
                        stats = sync_pending_outcomes(session, client)
                if any(stats.values()):
                    log.info("outcome sync: %s", stats)
            except Exception:
                log.exception("sync loop error")
            _stop.wait(30)

    def alert_loop():
        while not _stop.is_set():
            try:
                _process_open_signals(application, price_path_fn)
            except Exception:
                log.exception("alert loop error")
            _stop.wait(60)

    def report_loop():
        last_day = ""
        while not _stop.is_set():
            try:
                day = trading_day_key()
                # Rough session-end: after 16:00 US/Eastern once per day
                from zoneinfo import ZoneInfo

                now_et = datetime.now(ZoneInfo("America/New_York"))
                if now_et.hour >= 16 and day != last_day:
                    _send_daily_reports(application)
                    last_day = day
            except Exception:
                log.exception("report loop error")
            _stop.wait(300)

    for target, name in (
        (sync_loop, "outcome-sync"),
        (alert_loop, "signal-alerts"),
        (report_loop, "daily-report"),
    ):
        t = threading.Thread(target=target, name=name, daemon=True)
        t.start()
        _threads.append(t)
    log.info("Background jobs started")


def stop_background_jobs() -> None:
    _stop.set()
    for t in _threads:
        t.join(timeout=2)


def _process_open_signals(application, price_path_fn) -> None:
    with session_scope() as session:
        open_rows = session.scalars(
            select(Signal).where(Signal.status.in_(("open", "taken", "skipped", "shadow", "no_trade")))
        ).all()
        for signal in list(open_rows):
            if signal.direction not in {"BUY", "SELL"}:
                # Shadow NO_TRADE: after time stop, mark expired shadow outcome
                if signal.shadow and signal.time_stop_at and datetime.utcnow() >= signal.time_stop_at:
                    close_signal(
                        session,
                        signal,
                        exit_reason="expired",
                        actual_exit=signal.entry,
                        r_multiple=0.0,
                        market_verified=False,
                    )
                    signal.user_action = signal.user_action or "shadow_no_trade"
                continue

            if signal.entry is None or signal.stop_loss is None:
                continue

            time_stop_hit = bool(signal.time_stop_at and datetime.utcnow() >= signal.time_stop_at)
            highs: list[float] = []
            lows: list[float] = []
            if price_path_fn:
                try:
                    highs, lows = price_path_fn(signal.symbol)
                except Exception as exc:
                    log.warning("price path failed for %s: %s", signal.symbol, exc)

            if highs and lows:
                result = verify_from_price_path(
                    direction=signal.direction,
                    entry=signal.entry,
                    stop_loss=signal.stop_loss,
                    take_profit=signal.take_profit,
                    highs=highs,
                    lows=lows,
                    time_stop=time_stop_hit,
                )
                # 1R alert
                if result.get("hit_1r") and not signal.alert_1r_sent and signal.status == "taken":
                    signal.alert_1r_sent = True
                    _notify(
                        application,
                        signal.telegram_id,
                        f"{signal.symbol}: +1R reached — consider taking 50% and move SL to breakeven.",
                    )
                if result["exit_reason"] in {"TP", "SL", "time_stop", "expired"} and signal.status != "closed":
                    if result["exit_reason"] == "TP":
                        signal.alert_tp_sent = True
                    if result["exit_reason"] == "SL":
                        signal.alert_sl_sent = True
                    if result["exit_reason"] == "time_stop":
                        signal.alert_time_sent = True
                    close_signal(
                        session,
                        signal,
                        exit_reason=result["exit_reason"],
                        actual_exit=result.get("exit_price"),
                        r_multiple=result.get("r_multiple"),
                        mae_r=result.get("mae_r"),
                        mfe_r=result.get("mfe_r"),
                        market_verified=bool(result.get("market_verified")),
                    )
                    if signal.user_action == "taken" or signal.status == "closed":
                        user = session.scalar(
                            select(UserAccount).where(UserAccount.telegram_id == signal.telegram_id)
                        )
                        if user and signal.r_multiple is not None:
                            note_closed(user, signal.r_multiple)
                            pnl = (signal.risk_amount or 0) * signal.r_multiple
                            upsert_daily_stats(
                                session,
                                signal.telegram_id,
                                r_multiple=signal.r_multiple,
                                pnl_amount=pnl,
                                win=signal.r_multiple > 0,
                            )
                    _notify(
                        application,
                        signal.telegram_id,
                        f"{signal.symbol} closed ({signal.exit_reason}) R={signal.r_multiple}",
                    )
            elif time_stop_hit and signal.status != "closed":
                signal.alert_time_sent = True
                close_signal(
                    session,
                    signal,
                    exit_reason="time_stop",
                    actual_exit=signal.entry,
                    r_multiple=0.0,
                    market_verified=False,
                )
                _notify(
                    application,
                    signal.telegram_id,
                    f"{signal.symbol}: 4h time stop reached.",
                )


def _notify(application, telegram_id: int, text: str) -> None:
    if application is None:
        return
    try:
        with session_scope() as session:
            user = session.scalar(select(UserAccount).where(UserAccount.telegram_id == telegram_id))
            chat_id = user.chat_id if user else telegram_id

        async def _send():
            from telegram.error import RetryAfter, TimedOut

            for attempt in range(4):
                try:
                    await application.bot.send_message(chat_id=chat_id, text=text)
                    return
                except RetryAfter as exc:
                    await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
                except TimedOut:
                    await asyncio.sleep(1.0 + attempt)
                except Exception:
                    if attempt >= 3:
                        raise
                    await asyncio.sleep(0.5 * (attempt + 1))

        try:
            asyncio.get_event_loop().create_task(_send())
        except RuntimeError:
            if hasattr(application, "create_task"):
                application.create_task(_send())
            else:
                log.info("notify %s: %s", chat_id, text)
    except Exception:
        log.exception("notify failed")


def _send_daily_reports(application) -> None:
    day = trading_day_key()
    with session_scope() as session:
        rows = session.scalars(select(DailyStats).where(DailyStats.day_key == day)).all()
        for row in rows:
            user = session.scalar(select(UserAccount).where(UserAccount.telegram_id == row.telegram_id))
            if not user:
                continue
            text = format_daily_report(
                day_key=day,
                trades=row.trades,
                wins=row.wins,
                losses=row.losses,
                r_total=row.r_total,
                pnl_amount=row.pnl_amount,
                rules_broken=row.rules_broken or "",
            )
            _notify(application, user.telegram_id, text)
