"""Optional high-impact news warning within 30 minutes."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from bot.config import get_settings

log = logging.getLogger("bot.news")


def high_impact_news_warning(
    *,
    now: datetime | None = None,
    client: httpx.Client | None = None,
) -> str | None:
    settings = get_settings()
    url = settings.news_api_url
    if not url:
        return None
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    owns = client is None
    client = client or httpx.Client(timeout=10.0)
    try:
        resp = client.get(url)
        if resp.status_code >= 400:
            return None
        data = resp.json()
        events = data if isinstance(data, list) else data.get("events") or data.get("news") or []
        window_end = now + timedelta(minutes=30)
        hits: list[str] = []
        for ev in events:
            if not isinstance(ev, dict):
                continue
            impact = str(ev.get("impact") or ev.get("importance") or "").lower()
            if impact not in {"high", "3", "red"}:
                continue
            ts = _parse_ts(ev.get("time") or ev.get("datetime") or ev.get("date"))
            if ts is None:
                continue
            if now <= ts <= window_end:
                title = ev.get("title") or ev.get("event") or "high-impact news"
                hits.append(str(title))
        if hits:
            return "⚠ High-impact news within 30 minutes: " + "; ".join(hits[:3])
        return None
    except Exception as exc:
        log.warning("news check failed: %s", exc)
        return None
    finally:
        if owns:
            client.close()


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return datetime.fromtimestamp(raw, tz=timezone.utc)
    text = str(raw).strip()
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None
