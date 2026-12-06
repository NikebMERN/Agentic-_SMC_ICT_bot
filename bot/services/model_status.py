"""Model status helpers and drift-pause application."""
from __future__ import annotations

from sqlalchemy.orm import Session

from bot.engine_client import EngineClient, pairs_needing_pause
from bot.services.users import get_or_create_user, get_paused_pairs, set_paused_pairs


def refresh_paused_pairs(
    session: Session,
    client: EngineClient,
    *,
    telegram_id: int,
    chat_id: int,
) -> dict[str, str]:
    status = client.model_status()
    paused = pairs_needing_pause(status)
    user = get_or_create_user(session, telegram_id, chat_id)
    set_paused_pairs(user, paused)
    return paused


def is_pair_paused(session: Session, telegram_id: int, symbol: str) -> tuple[bool, str | None]:
    from sqlalchemy import select
    from bot.db.models import UserAccount

    user = session.scalar(select(UserAccount).where(UserAccount.telegram_id == telegram_id))
    if not user:
        return False, None
    paused = get_paused_pairs(user)
    sym = symbol.upper()
    if sym in paused:
        return True, paused[sym]
    return False, None
