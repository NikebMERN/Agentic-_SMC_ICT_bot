"""Signal and report message formatting."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from bot.config import DISCLAIMER
from bot.services.sessions import countdown_to_time_stop


def format_signal_message(
    *,
    pair: str,
    direction: str,
    entry: float | None,
    stop_loss: float | None,
    take_profit: float | None,
    lots: float | None,
    risk_amount: float | None,
    reward_amount: float | None,
    risk_reward: float | None,
    margin: float | None,
    expected_hold_hours: float,
    opened_at: datetime,
    reasoning: str,
    confidence: float | None = None,
    p_win: float | None = None,
    signal_id: str | None = None,
    no_trade_reason: str | None = None,
    session_note: str | None = None,
    setup_name: str | None = None,
    tier: str | None = None,
    tp1: float | None = None,
    tp2: float | None = None,
    sample_size: int | None = None,
    history_note: str | None = None,
    news_warning: str | None = None,
) -> str:
    lines: list[str] = []
    if signal_id:
        lines.append(f"Signal `{signal_id[:8]}`")
    lines.append(f"*{pair}* — *{direction}*")
    if setup_name:
        lines.append(f"Setup: {setup_name}")
    if no_trade_reason:
        lines.append(f"NO_TRADE: {no_trade_reason}")
    if session_note:
        lines.append(session_note)
    if entry is not None:
        lines.append(f"Entry: `{entry}`")
    if stop_loss is not None:
        lines.append(f"SL: `{stop_loss}`")
    if tp1 is not None:
        lines.append(f"TP1: `{tp1}`")
    if tp2 is not None:
        lines.append(f"TP2: `{tp2}`")
    elif take_profit is not None:
        lines.append(f"TP: `{take_profit}`")
    if lots is not None:
        lines.append(f"Lots: `{lots}`")
    if risk_amount is not None:
        lines.append(f"Risk $: `{risk_amount:.2f}`")
    if reward_amount is not None:
        lines.append(f"Potential profit $: `{reward_amount:.2f}`")
    if risk_reward is not None:
        lines.append(f"RR: `{risk_reward}`")
    if margin is not None:
        lines.append(f"Margin: `{margin:.2f}`")
    hold_lo = max(1.0, min(expected_hold_hours, 4.0) - 1) if expected_hold_hours else 1.0
    hold_hi = min(4.0, max(expected_hold_hours, 1.0))
    lines.append(f"Expected hold: {hold_lo:.0f}–{hold_hi:.0f}h")
    lines.append(f"Time-stop countdown: {countdown_to_time_stop(opened_at, 4.0)}")
    if confidence is not None:
        tier_s = f" ({tier})" if tier else ""
        lines.append(f"Confidence: {confidence:.0%}{tier_s}")
    if sample_size is not None:
        lines.append(f"Comparable samples: {sample_size}")
    if history_note:
        lines.append(history_note)
    if news_warning:
        lines.append(news_warning)
    if p_win is not None:
        lines.append(f"P(win): {p_win:.0%}")
    why = (reasoning or "").strip() or "No reasoning provided by engine."
    lines.append("")
    lines.append("*Why:*")
    for part in why.replace("\n", ". ").split(". "):
        part = part.strip(" .")
        if part:
            lines.append(f"- {part}")
    lines.append("")
    lines.append(DISCLAIMER)
    return "\n".join(lines)


def format_daily_report(
    *,
    day_key: str,
    trades: int,
    wins: int,
    losses: int,
    r_total: float,
    pnl_amount: float,
    rules_broken: list[str] | str,
) -> str:
    if isinstance(rules_broken, str):
        rules = [r for r in rules_broken.split("|") if r]
    else:
        rules = list(rules_broken)
    wr = (wins / trades * 100.0) if trades else 0.0
    lines = [
        f"*Daily report* — {day_key}",
        f"Trades: {trades}",
        f"Win rate: {wr:.0f}% ({wins}W / {losses}L)",
        f"R total: {r_total:+.2f}R",
        f"P&L: ${pnl_amount:+.2f}",
        f"Rules broken: {', '.join(rules) if rules else 'none'}",
        "",
        DISCLAIMER,
    ]
    return "\n".join(lines)


def format_stats(period_days: int, rows: list[dict[str, Any]]) -> str:
    trades = sum(int(r.get("trades", 0)) for r in rows)
    wins = sum(int(r.get("wins", 0)) for r in rows)
    losses = sum(int(r.get("losses", 0)) for r in rows)
    r_total = sum(float(r.get("r_total", 0)) for r in rows)
    pnl = sum(float(r.get("pnl_amount", 0)) for r in rows)
    wr = (wins / trades * 100.0) if trades else 0.0
    return "\n".join(
        [
            f"*{period_days}-day performance*",
            f"Trades: {trades}",
            f"Win rate: {wr:.0f}%",
            f"R total: {r_total:+.2f}R",
            f"P&L: ${pnl:+.2f}",
            "",
            DISCLAIMER,
        ]
    )


def format_model_status(payload: dict[str, Any]) -> str:
    lines = ["*Model status*"]
    champ = payload.get("champion") or payload.get("active_version") or {}
    if isinstance(champ, dict):
        lines.append(f"Champion: `{champ.get('id') or champ.get('version') or 'n/a'}`")
        trained = champ.get("trained_at") or champ.get("last_trained") or "n/a"
        lines.append(f"Last trained: {trained}")
    pairs = payload.get("pairs") or []
    for p in pairs[:15]:
        sym = p.get("symbol", "?")
        wr = p.get("win_rate")
        exp = p.get("expectancy")
        status = p.get("status_recommendation") or p.get("status") or "ACTIVE"
        wr_s = f"{wr:.0%}" if isinstance(wr, float) else str(wr or "n/a")
        exp_s = f"{exp:+.2f}R" if isinstance(exp, (int, float)) else str(exp or "n/a")
        lines.append(f"- {sym}: WR {wr_s}, expectancy {exp_s}, status {status}")
    if payload.get("paused_pairs"):
        lines.append("")
        lines.append("*Paused pairs:*")
        for sym, reason in payload["paused_pairs"].items():
            lines.append(f"- {sym}: {reason}")
    return "\n".join(lines)
