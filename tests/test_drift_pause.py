"""Drift / DISABLE pair pause behavior."""
from __future__ import annotations

import httpx
import respx

from bot.db.models import UserAccount
from bot.engine_client import EngineClient, pairs_needing_pause
from bot.services.model_status import is_pair_paused, refresh_paused_pairs
from bot.services.signals import check_pair_allowed
from bot.services.users import get_or_create_user, get_paused_pairs, set_paused_pairs


def test_pairs_needing_pause_from_disable():
    status = {
        "pairs": [
            {"symbol": "EURUSD", "status_recommendation": "ACTIVE", "win_rate": 0.55},
            {"symbol": "GBPJPY", "status_recommendation": "DISABLE", "win_rate": 0.3},
            {"symbol": "USDJPY", "paused": True, "reason": "drift detected"},
        ]
    }
    paused = pairs_needing_pause(status)
    assert "GBPJPY" in paused
    assert "USDJPY" in paused
    assert "EURUSD" not in paused
    assert "drift" in paused["USDJPY"].lower() or paused["USDJPY"]


@respx.mock
def test_refresh_paused_pairs_stops_signals(db_session):
    respx.post("https://engine.test/login").mock(
        return_value=httpx.Response(200, json={"access_token": "admin-tok"})
    )
    respx.get("https://engine.test/admin/api/performance/pairs").mock(
        return_value=httpx.Response(
            200,
            json={
                "pairs": [
                    {"symbol": "EURUSD", "status_recommendation": "DISABLE", "win_rate": 0.2},
                    {"symbol": "GBPUSD", "status_recommendation": "ACTIVE", "win_rate": 0.6},
                ]
            },
        )
    )
    respx.get("https://engine.test/admin/api/models/versions").mock(
        return_value=httpx.Response(
            200,
            json={"versions": [{"id": 7, "is_active": True, "trained_at": "2026-01-01T00:00:00Z"}]},
        )
    )

    client = EngineClient(
        base_url="https://engine.test",
        email="bot@example.com",
        password="secret",
        admin_email="bot@example.com",
        admin_password="secret",
    )
    paused = refresh_paused_pairs(db_session, client, telegram_id=1, chat_id=1)
    assert "EURUSD" in paused
    assert "GBPUSD" not in paused

    paused_flag, reason = is_pair_paused(db_session, 1, "EURUSD")
    assert paused_flag is True
    assert reason

    user = db_session.query(UserAccount).filter_by(telegram_id=1).one()
    ok, msg = check_pair_allowed(user, "EURUSD")
    assert ok is False
    assert "EURUSD" in (msg or "")
    ok2, _ = check_pair_allowed(user, "GBPUSD")
    assert ok2 is True
    client.close()


def test_local_paused_pairs_block(db_session):
    user = get_or_create_user(db_session, 42, 42)
    set_paused_pairs(user, {"AUDUSD": "Engine reports pair status DISABLE"})
    ok, reason = check_pair_allowed(user, "AUDUSD")
    assert not ok
    assert "DISABLE" in (reason or "")
    assert get_paused_pairs(user)["AUDUSD"]
