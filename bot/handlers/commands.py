"""Telegram command handlers — signals only, no auto-trade."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from bot.config import DISCLAIMER, DEFAULT_PAIRS, get_settings
from bot.db.session import session_scope
from bot.engine_client import EngineClient, pairs_needing_pause
from bot.services.discipline import trading_day_key
from bot.services.formatting import format_daily_report, format_model_status, format_stats
from bot.services.news import high_impact_news_warning
from bot.services.outcomes import (
    REVIEW_LABELS,
    close_signal,
    mark_user_action,
    set_review_label,
)
from bot.services.rate_limit import get_rate_limiter
from bot.services.sessions import active_sessions
from bot.services.signals import check_pair_allowed, create_signal_from_analyze, get_signal_by_id
from bot.services.users import (
    apply_setup,
    ensure_day_and_check,
    get_or_create_user,
    get_pairs,
    get_sessions,
    note_taken,
    set_mode,
    set_pairs,
    set_paused_pairs,
    set_sessions,
    update_balance,
    update_risk,
    upsert_daily_stats,
)
from bot.services.validation import ValidationError, parse_symbol
from bot.db.models import AdminAudit, DailyStats, Signal
from sqlalchemy import select

log = logging.getLogger("bot.handlers")

SETUP_BALANCE, SETUP_CURRENCY, SETUP_LEVERAGE, SETUP_RISK, SETUP_MINLOT, SETUP_STEP = range(6)


def _engine() -> EngineClient:
    return EngineClient()


def _is_admin(telegram_id: int) -> bool:
    return telegram_id in get_settings().admin_telegram_ids


async def _safe_edit_message(message, text: str, **kwargs) -> None:
    """Edit a Telegram message, respecting RetryAfter / 429."""
    import asyncio

    from telegram.error import RetryAfter, TimedOut

    for attempt in range(4):
        try:
            await message.edit_text(text, **kwargs)
            return
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
        except TimedOut:
            await asyncio.sleep(1.0 + attempt)
        except Exception:
            if attempt >= 3:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))


async def _safe_reply(update: Update, text: str, **kwargs) -> None:
    import asyncio

    from telegram.error import RetryAfter, TimedOut

    assert update.message
    for attempt in range(4):
        try:
            await update.message.reply_text(text, **kwargs)
            return
        except RetryAfter as exc:
            await asyncio.sleep(float(getattr(exc, "retry_after", 1)) + 0.5)
        except TimedOut:
            await asyncio.sleep(1.0 + attempt)
        except Exception:
            if attempt >= 3:
                raise
            await asyncio.sleep(0.5 * (attempt + 1))


async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.effective_user and update.message
    with session_scope() as session:
        user = get_or_create_user(
            session,
            update.effective_user.id,
            update.effective_chat.id,
            update.effective_user.username,
        )
        setup = "complete" if user.setup_complete else "needed — run /setup"
    await update.message.reply_text(
        "SmartFlow Telegram client (signals only — never auto-trades).\n"
        f"Account setup: {setup}\n\n"
        "Commands: /setup /balance /setbalance /risk /setrisk /mode /pairs /sessions\n"
        "/signal /scan /target /pause /news /stats /model\n"
        f"\n{DISCLAIMER}"
    )


async def setup_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    assert update.message
    await update.message.reply_text("Account setup. Enter balance (e.g. 1250):")
    return SETUP_BALANCE


async def setup_balance(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["setup"] = {"balance": update.message.text}
    await update.message.reply_text("Account currency (USD/EUR/...):")
    return SETUP_CURRENCY


async def setup_currency(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["setup"]["currency"] = update.message.text
    await update.message.reply_text("Leverage (e.g. 100):")
    return SETUP_LEVERAGE


async def setup_leverage(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["setup"]["leverage"] = update.message.text
    await update.message.reply_text("Risk % per trade (default 0.5–1, e.g. 1):")
    return SETUP_RISK


async def setup_risk(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["setup"]["risk_pct"] = update.message.text
    await update.message.reply_text("Broker minimum lot (e.g. 0.01):")
    return SETUP_MINLOT


async def setup_minlot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["setup"]["min_lot"] = update.message.text
    await update.message.reply_text("Lot step (e.g. 0.01):")
    return SETUP_STEP


async def setup_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    assert update.message and update.effective_user
    data = context.user_data.get("setup", {})
    data["lot_step"] = update.message.text
    try:
        with session_scope() as session:
            user = get_or_create_user(
                session, update.effective_user.id, update.effective_chat.id, update.effective_user.username
            )
            apply_setup(user, **data)
        await update.message.reply_text("Setup saved. Use /signal EURUSD when ready.\n\n" + DISCLAIMER)
    except ValidationError as exc:
        await update.message.reply_text(f"Invalid input: {exc}\nRestart with /setup")
    context.user_data.pop("setup", None)
    return ConversationHandler.END


async def setup_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.pop("setup", None)
    await update.message.reply_text("Setup cancelled.")
    return ConversationHandler.END


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        await update.message.reply_text("Usage: /balance 1250")
        return
    try:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            update_balance(user, context.args[0])
            bal = user.balance
            cur = user.currency
        await update.message.reply_text(f"Balance updated to {bal} {cur}.")
    except ValidationError as exc:
        await update.message.reply_text(str(exc))


async def risk_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        await update.message.reply_text("Usage: /risk 3  (daily loss cap %)")
        return
    try:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            update_risk(user, context.args[0])
            cap = user.daily_loss_cap_pct
        await update.message.reply_text(f"Daily loss cap set to {cap}%.")
    except ValidationError as exc:
        await update.message.reply_text(str(exc))


async def mode_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    mode = (context.args[0] if context.args else "intraday").lower()
    try:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            set_mode(user, mode)
        await update.message.reply_text(f"Mode set to {mode}. Default kill-zone gating applies for intraday.")
    except ValidationError as exc:
        await update.message.reply_text(str(exc))


async def pairs_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            pairs = get_pairs(user)
        buttons = [[InlineKeyboardButton(p, callback_data=f"pair:{p}")] for p in DEFAULT_PAIRS]
        await update.message.reply_text(
            f"Current pairs: {', '.join(pairs)}\nToggle or send: /pairs EURUSD GBPJPY",
            reply_markup=InlineKeyboardMarkup(buttons),
        )
        return
    try:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            set_pairs(user, context.args)
            pairs = get_pairs(user)
        await update.message.reply_text(f"Pairs set: {', '.join(pairs)}")
    except ValidationError as exc:
        await update.message.reply_text(str(exc))


async def sessions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            sess = get_sessions(user)
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("London", callback_data="sess:London"),
                 InlineKeyboardButton("NewYork", callback_data="sess:NewYork")],
            ]
        )
        await update.message.reply_text(
            f"Current sessions: {', '.join(sess)}\nOr: /sessions London NewYork",
            reply_markup=keyboard,
        )
        return
    try:
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            set_sessions(user, context.args)
            sess = get_sessions(user)
        await update.message.reply_text(f"Sessions set: {', '.join(sess)}")
    except ValidationError as exc:
        await update.message.reply_text(str(exc))


def _management_keyboard(signal_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("Taken", callback_data=f"act:taken:{signal_id}"),
                InlineKeyboardButton("Skipped", callback_data=f"act:skipped:{signal_id}"),
                InlineKeyboardButton("Closed", callback_data=f"act:closed:{signal_id}"),
            ]
        ]
    )


def _review_keyboard(signal_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("clean setup", callback_data=f"rev:clean_setup:{signal_id}"),
                InlineKeyboardButton("messy", callback_data=f"rev:messy:{signal_id}"),
            ],
            [
                InlineKeyboardButton("late entry", callback_data=f"rev:late_entry:{signal_id}"),
                InlineKeyboardButton("wrong", callback_data=f"rev:wrong:{signal_id}"),
            ],
        ]
    )


async def signal_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        await update.message.reply_text("Usage: /signal EURUSD")
        return
    try:
        symbol = parse_symbol(context.args[0])
    except ValidationError as exc:
        await update.message.reply_text(str(exc))
        return

    ok, reason = get_rate_limiter().allow(update.effective_user.id)
    if not ok:
        await update.message.reply_text(reason or "Rate limited.")
        return

    with session_scope() as session:
        user = get_or_create_user(
            session, update.effective_user.id, update.effective_chat.id, update.effective_user.username
        )
        if not user.setup_complete:
            await update.message.reply_text("Run /setup first.")
            return
        if user.signals_paused:
            await update.message.reply_text("Signals paused. Use /pause off to resume.")
            return
        allowed, disc_reason = ensure_day_and_check(user)
        if not allowed:
            await update.message.reply_text(disc_reason or "Paused.")
            return
        pair_ok, pair_reason = check_pair_allowed(user, symbol)
        if not pair_ok:
            await update.message.reply_text(pair_reason or "Pair paused.")
            return
        if user.mode == "intraday":
            status = active_sessions(selected=get_sessions(user))
            if not status.allowed:
                await update.message.reply_text(status.message)
                return
        style = user.mode or "intraday"
        min_conf = float(getattr(user, "min_confidence", None) or 0.5)

    news = high_impact_news_warning()
    if news:
        await update.message.reply_text(news)

    status_msg = await update.message.reply_text(f"Requesting engine analysis for {symbol}…")
    try:
        with _engine() as client:
            result = client.analyze(symbol, trading_style=style)
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            signal, text = create_signal_from_analyze(
                session, user, result, symbol=symbol, min_confidence=min_conf
            )
            sid = signal.signal_id
            direction = signal.direction
        kb = _management_keyboard(sid) if direction in {"BUY", "SELL"} else None
        await _safe_edit_message(status_msg, text, parse_mode="Markdown", reply_markup=kb)
    except Exception as exc:
        log.exception("signal failed")
        await _safe_edit_message(status_msg, f"Engine request failed: {exc}")


async def scan_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Scan all selected pairs via engine /analyze (signals only)."""
    assert update.message and update.effective_user
    ok, reason = get_rate_limiter().allow(update.effective_user.id)
    if not ok:
        await update.message.reply_text(reason or "Rate limited.")
        return

    with session_scope() as session:
        user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
        if not user.setup_complete:
            await update.message.reply_text("Run /setup first.")
            return
        if user.signals_paused:
            await update.message.reply_text("Signals paused. Use /pause off to resume.")
            return
        allowed, disc_reason = ensure_day_and_check(user)
        if not allowed:
            await update.message.reply_text(disc_reason or "Paused.")
            return
        if user.mode == "intraday":
            status = active_sessions(selected=get_sessions(user))
            if not status.allowed:
                await update.message.reply_text(status.message)
                return
        pairs = get_pairs(user)
        style = user.mode or "intraday"
        min_conf = float(getattr(user, "min_confidence", None) or 0.5)

    await update.message.reply_text(f"Scanning {len(pairs)} pairs…")
    lines = []
    with _engine() as client:
        for pair in pairs[:8]:
            try:
                result = client.analyze(pair, trading_style=style)
                sig = result.get("signal") or {}
                direction = sig.get("direction") or (result.get("decision") or {}).get("action")
                conf = sig.get("confidence")
                conf_f = float(conf) / 100.0 if conf is not None and float(conf) > 1.5 else (
                    float(conf) if conf is not None else None
                )
                if (
                    direction in {"BUY", "SELL", "BUY_BIAS", "SELL_BIAS"}
                    and conf_f is not None
                    and conf_f < min_conf
                ):
                    lines.append(f"{pair}: below min confidence ({conf_f:.0%} < {min_conf:.0%})")
                    continue
                setup = sig.get("setup_name") or "—"
                lines.append(f"{pair}: {direction} · {setup} · conf={conf}")
            except Exception as exc:
                lines.append(f"{pair}: error ({exc})")
    await _safe_reply(update, "\n".join(lines) or "No results.")


async def target_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not context.args:
        await update.message.reply_text("Usage: /target 2  (daily profit target %)")
        return
    try:
        value = float(str(context.args[0]).removesuffix("%"))
        if not 0.5 <= value <= 20:
            raise ValueError("out of range")
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            user.daily_profit_target_pct = value
        await update.message.reply_text(f"Daily profit target set to {value}%.")
    except ValueError:
        await update.message.reply_text("Target must be a number between 0.5 and 20.")


async def pause_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    arg = (context.args[0].lower() if context.args else "on")
    paused = arg not in {"off", "0", "false", "resume"}
    with session_scope() as session:
        user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
        user.signals_paused = paused
    await update.message.reply_text("Signals paused." if paused else "Signals resumed.")


async def news_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message
    warn = high_impact_news_warning()
    await update.message.reply_text(warn or "No high-impact news configured/within 30 minutes.")


async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    days = 7
    if context.args:
        try:
            days = int(context.args[0])
        except ValueError:
            days = 7
    if days not in {7, 30}:
        days = 7 if days < 30 else 30
    cutoff = (datetime.utcnow() - timedelta(days=days)).strftime("%Y-%m-%d")
    with session_scope() as session:
        rows = session.scalars(
            select(DailyStats).where(
                DailyStats.telegram_id == update.effective_user.id,
                DailyStats.day_key >= cutoff,
            )
        ).all()
        payload = [
            {
                "trades": r.trades,
                "wins": r.wins,
                "losses": r.losses,
                "r_total": r.r_total,
                "pnl_amount": r.pnl_amount,
            }
            for r in rows
        ]
    await update.message.reply_text(format_stats(days, payload), parse_mode="Markdown")


async def model_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    try:
        with _engine() as client:
            status = client.model_status()
            paused = pairs_needing_pause(status)
        with session_scope() as session:
            user = get_or_create_user(session, update.effective_user.id, update.effective_chat.id)
            set_paused_pairs(user, paused)
        status["paused_pairs"] = paused
        await update.message.reply_text(format_model_status(status), parse_mode="Markdown")
        if paused:
            await update.message.reply_text(
                "Paused pairs: " + ", ".join(f"{k} ({v})" for k, v in paused.items())
            )
    except Exception as exc:
        await update.message.reply_text(f"Could not load model status: {exc}")


async def callback_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query or not query.data or not update.effective_user:
        return
    await query.answer()
    data = query.data
    if data.startswith("act:"):
        await _handle_action(query, update.effective_user.id)
    elif data.startswith("rev:"):
        await _handle_review(query, update.effective_user.id)
    elif data.startswith("admin:"):
        await _handle_admin_confirm(query, update.effective_user.id)
    elif data.startswith("pair:"):
        await query.edit_message_text(f"Use /pairs {data.split(':', 1)[1]} to set pairs.")
    elif data.startswith("sess:"):
        await query.edit_message_text(f"Use /sessions {data.split(':', 1)[1]} to set sessions.")


async def _handle_action(query: Any, telegram_id: int) -> None:
    _, action, signal_id = query.data.split(":", 2)
    with session_scope() as session:
        signal = get_signal_by_id(session, signal_id)
        if not signal or signal.telegram_id != telegram_id:
            await query.edit_message_text("Signal not found.")
            return
        if action in {"taken", "skipped"}:
            mark_user_action(session, signal, action)
            if action == "taken":
                user = get_or_create_user(session, telegram_id, telegram_id)
                note_taken(user)
            await query.edit_message_text(
                f"Marked {action} for {signal.symbol} `{signal.signal_id[:8]}`.",
                parse_mode="Markdown",
            )
        elif action == "closed":
            # Manual close at entry => flat unless prices known; user provides via market job later
            r_mult = 0.0
            close_signal(
                session,
                signal,
                exit_reason="manual",
                actual_exit=signal.actual_entry or signal.entry,
                r_multiple=r_mult,
                market_verified=False,
            )
            await query.message.reply_text(
                "Closed. Rate this setup:",
                reply_markup=_review_keyboard(signal.signal_id),
            )


async def _handle_review(query: Any, telegram_id: int) -> None:
    _, label, signal_id = query.data.split(":", 2)
    if label not in REVIEW_LABELS:
        await query.edit_message_text("Unknown label.")
        return
    with session_scope() as session:
        signal = get_signal_by_id(session, signal_id)
        if not signal or signal.telegram_id != telegram_id:
            await query.edit_message_text("Signal not found.")
            return
        set_review_label(session, signal, label)
    await query.edit_message_text(f"Saved review label: {label} (metadata only, not training truth).")


# ----- Admin commands -----

async def retrain_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Admin only.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /retrain EURUSD")
        return
    symbol = parse_symbol(context.args[0])
    kb = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Confirm retrain", callback_data=f"admin:retrain:{symbol}"),
            InlineKeyboardButton("Cancel", callback_data="admin:cancel:0"),
        ]]
    )
    await update.message.reply_text(f"Confirm retrain for {symbol}?", reply_markup=kb)


async def promote_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Admin only.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /promote <version_id>")
        return
    vid = context.args[0]
    kb = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Confirm promote", callback_data=f"admin:promote:{vid}"),
            InlineKeyboardButton("Cancel", callback_data="admin:cancel:0"),
        ]]
    )
    await update.message.reply_text(f"Confirm promote version {vid}?", reply_markup=kb)


async def rollback_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Admin only.")
        return
    if not context.args:
        await update.message.reply_text("Usage: /rollback <version_id>")
        return
    vid = context.args[0]
    kb = InlineKeyboardMarkup(
        [[
            InlineKeyboardButton("Confirm rollback", callback_data=f"admin:rollback:{vid}"),
            InlineKeyboardButton("Cancel", callback_data="admin:cancel:0"),
        ]]
    )
    await update.message.reply_text(f"Confirm rollback to version {vid}?", reply_markup=kb)


async def perf_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    assert update.message and update.effective_user
    if not _is_admin(update.effective_user.id):
        await update.message.reply_text("Admin only.")
        return
    symbol = context.args[0] if context.args else None
    session_name = context.args[1] if context.args and len(context.args) > 1 else None
    try:
        with _engine() as client:
            data = client.performance(symbol=symbol, session=session_name)
        await update.message.reply_text(format_model_status({"pairs": data.get("pairs", [])}), parse_mode="Markdown")
        with session_scope() as session:
            session.add(
                AdminAudit(
                    telegram_id=update.effective_user.id,
                    action="perf",
                    detail_json=json.dumps({"symbol": symbol, "session": session_name}),
                    confirmed=True,
                )
            )
    except Exception as exc:
        await update.message.reply_text(f"perf failed: {exc}")


async def _handle_admin_confirm(query: Any, telegram_id: int) -> None:
    if not _is_admin(telegram_id):
        await query.edit_message_text("Admin only.")
        return
    parts = query.data.split(":")
    action = parts[1]
    if action == "cancel":
        await query.edit_message_text("Cancelled.")
        return
    arg = parts[2] if len(parts) > 2 else ""
    try:
        with _engine() as client:
            if action == "retrain":
                result = client.retrain(arg)
            elif action == "promote":
                result = client.promote(int(arg))
            elif action == "rollback":
                result = client.rollback(int(arg))
            else:
                await query.edit_message_text("Unknown admin action.")
                return
        with session_scope() as session:
            session.add(
                AdminAudit(
                    telegram_id=telegram_id,
                    action=action,
                    detail_json=json.dumps({"arg": arg, "result_keys": list(result.keys())}),
                    confirmed=True,
                )
            )
        await query.edit_message_text(f"Admin {action} confirmed for {arg}.")
    except Exception as exc:
        await query.edit_message_text(f"Admin action failed: {exc}")


def register_handlers(application: Application) -> None:
    setup_conv = ConversationHandler(
        entry_points=[CommandHandler("setup", setup_start)],
        states={
            SETUP_BALANCE: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_balance)],
            SETUP_CURRENCY: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_currency)],
            SETUP_LEVERAGE: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_leverage)],
            SETUP_RISK: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_risk)],
            SETUP_MINLOT: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_minlot)],
            SETUP_STEP: [MessageHandler(filters.TEXT & ~filters.COMMAND, setup_step)],
        },
        fallbacks=[CommandHandler("cancel", setup_cancel)],
    )
    application.add_handler(CommandHandler("start", start_cmd))
    application.add_handler(setup_conv)
    application.add_handler(CommandHandler("balance", balance_cmd))
    application.add_handler(CommandHandler("risk", risk_cmd))
    application.add_handler(CommandHandler("mode", mode_cmd))
    application.add_handler(CommandHandler("pairs", pairs_cmd))
    application.add_handler(CommandHandler("sessions", sessions_cmd))
    application.add_handler(CommandHandler("signal", signal_cmd))
    application.add_handler(CommandHandler("predict", signal_cmd))  # alias
    application.add_handler(CommandHandler("scan", scan_cmd))
    application.add_handler(CommandHandler("target", target_cmd))
    application.add_handler(CommandHandler("setbalance", balance_cmd))
    application.add_handler(CommandHandler("setrisk", risk_cmd))
    application.add_handler(CommandHandler("pause", pause_cmd))
    application.add_handler(CommandHandler("news", news_cmd))
    application.add_handler(CommandHandler("stats", stats_cmd))
    application.add_handler(CommandHandler("model", model_cmd))
    application.add_handler(CommandHandler("retrain", retrain_cmd))
    application.add_handler(CommandHandler("promote", promote_cmd))
    application.add_handler(CommandHandler("rollback", rollback_cmd))
    application.add_handler(CommandHandler("perf", perf_cmd))
    application.add_handler(CallbackQueryHandler(callback_router))
