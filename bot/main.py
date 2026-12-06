"""Entrypoint: Telegram polling client for the Agentic SMC/ICT engine."""
from __future__ import annotations

import logging
import sys

from telegram.ext import ApplicationBuilder

from bot.config import get_settings
from bot.db.session import init_db
from bot.handlers import register_handlers
from bot.jobs import start_background_jobs


def configure_logging() -> None:
    settings = get_settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    # Never let httpx log Authorization headers
    logging.getLogger("httpx").setLevel(logging.WARNING)


def build_app():
    settings = get_settings()
    if not settings.telegram_bot_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is required")
    init_db()
    application = ApplicationBuilder().token(settings.telegram_bot_token).build()
    register_handlers(application)
    return application


def main() -> None:
    configure_logging()
    application = build_app()
    start_background_jobs(application)
    logging.getLogger("bot").info("Bot starting (signals only, no auto-trade).")
    application.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
