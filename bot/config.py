"""Load and validate configuration from environment variables."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import time
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DISCLAIMER = (
    "Signals only — never auto-traded by this bot. "
    "Probabilistic market bias only — not financial advice. "
    "No guaranteed profit. Past patterns do not ensure future results."
)

DEFAULT_PAIRS = (
    "EURUSD",
    "GBPUSD",
    "USDJPY",
    "USDCHF",
    "AUDUSD",
    "USDCAD",
    "NZDUSD",
    "EURJPY",
    "GBPJPY",
    "EURGBP",
)

DEFAULT_KILLZONES = {
    "London": (time(2, 0), time(5, 0)),
    "NewYork": (time(7, 0), time(10, 0)),
}


def _parse_killzones(raw: str | None) -> dict[str, tuple[time, time]]:
    if not raw or not raw.strip():
        return dict(DEFAULT_KILLZONES)
    zones: dict[str, tuple[time, time]] = {}
    try:
        for part in raw.split(","):
            name, span = part.split("=")
            start, end = span.split("-")
            sh, sm = map(int, start.split(":"))
            eh, em = map(int, end.split(":"))
            zones[name.strip()] = (time(sh, sm), time(eh, em))
    except ValueError:
        return dict(DEFAULT_KILLZONES)
    return zones or dict(DEFAULT_KILLZONES)


def _parse_admin_ids(raw: str | None) -> frozenset[int]:
    if not raw or not raw.strip():
        return frozenset()
    ids: set[int] = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        ids.add(int(part))
    return frozenset(ids)


@dataclass(frozen=True)
class Settings:
    telegram_bot_token: str
    engine_api_url: str
    engine_email: str
    engine_password: str
    engine_outcomes_path: str = "/outcomes"
    engine_admin_email: str = ""
    engine_admin_password: str = ""
    admin_telegram_ids: frozenset[int] = field(default_factory=frozenset)
    database_url: str = "sqlite:///data/bot.db"
    killzones: dict[str, tuple[time, time]] = field(default_factory=lambda: dict(DEFAULT_KILLZONES))
    rate_limit_per_hour: int = 20
    news_api_url: str = ""
    log_level: str = "INFO"
    default_pairs: tuple[str, ...] = DEFAULT_PAIRS

    @property
    def engine_base(self) -> str:
        return self.engine_api_url.rstrip("/")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    db_url = os.getenv("DATABASE_URL", "sqlite:///data/bot.db").strip()
    if db_url.startswith("sqlite:///"):
        path = Path(db_url.removeprefix("sqlite:///"))
        if not path.is_absolute():
            path = Path.cwd() / path
        path.parent.mkdir(parents=True, exist_ok=True)

    return Settings(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
        engine_api_url=os.getenv("ENGINE_API_URL", "http://127.0.0.1:5000").strip(),
        engine_email=os.getenv("ENGINE_EMAIL", "").strip(),
        engine_password=os.getenv("ENGINE_PASSWORD", "").strip(),
        engine_outcomes_path=os.getenv("ENGINE_OUTCOMES_PATH", "/outcomes").strip() or "/outcomes",
        engine_admin_email=os.getenv("ENGINE_ADMIN_EMAIL", "").strip(),
        engine_admin_password=os.getenv("ENGINE_ADMIN_PASSWORD", "").strip(),
        admin_telegram_ids=_parse_admin_ids(os.getenv("ADMIN_TELEGRAM_IDS")),
        database_url=db_url,
        killzones=_parse_killzones(os.getenv("KILLZONES")),
        rate_limit_per_hour=max(1, int(os.getenv("RATE_LIMIT_PER_HOUR", "20"))),
        news_api_url=os.getenv("NEWS_API_URL", "").strip(),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
    )


def reset_settings_cache() -> None:
    get_settings.cache_clear()
