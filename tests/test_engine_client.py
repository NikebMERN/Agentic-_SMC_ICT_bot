"""Engine client normalize + analyze mocking."""
from __future__ import annotations

import httpx
import respx

from bot.engine_client import EngineClient, extract_decision


def test_extract_decision_buy():
    payload = {
        "review_id": 99,
        "decision": {
            "action": "BUY_BIAS",
            "entry": 1.1,
            "stop_loss": 1.09,
            "take_profit": 1.12,
            "confidence": 0.7,
            "reasoning": ["BOS", "FVG"],
        },
        "ml": {"meta_ml_probability": 0.62, "model_version_id": 3},
    }
    d = extract_decision(payload)
    assert d["direction"] == "BUY"
    assert d["entry"] == 1.1
    assert d["p_win"] == 0.62
    assert d["engine_review_id"] == 99
    assert "BOS" in d["reasoning"]


def test_extract_decision_prefers_signal_contract():
    payload = {
        "decision": {"action": "SELL_BIAS", "entry": 1.2, "confidence": 0.4},
        "signal": {
            "direction": "BUY",
            "setup_id": "smc.bos_ob",
            "setup_name": "BOS pullback to OB",
            "entry": 1.1005,
            "sl": 1.0980,
            "tp1": 1.1030,
            "tp2": 1.1060,
            "confidence": 72,
            "tier": "high",
            "rr": 2.1,
            "lot_size": 0.05,
            "sample_size": 12,
            "history": {"n": 12, "note": None},
            "news": {"risk": 0.1, "bias": "aligned", "items": []},
            "reasons": ["BOS bullish", "OB pullback"],
        },
        "ml": {"meta_ml_probability": 0.55},
    }
    d = extract_decision(payload)
    assert d["direction"] == "BUY"
    assert d["setup_id"] == "smc.bos_ob"
    assert d["tp1"] == 1.1030
    assert d["tp2"] == 1.1060
    assert abs(d["confidence"] - 0.72) < 1e-9
    assert d["tier"] == "high"
    assert d["lot_size"] == 0.05


@respx.mock
def test_analyze_calls_engine_with_jwt():
    respx.post("https://engine.test/login").mock(
        return_value=httpx.Response(200, json={"access_token": "abc"})
    )
    route = respx.post("https://engine.test/analyze").mock(
        return_value=httpx.Response(
            200,
            json={
                "decision": {"action": "NO_TRADE", "confidence": 0.2, "reasoning": []},
                "ml": {},
                "review_id": 1,
            },
        )
    )
    client = EngineClient(base_url="https://engine.test", email="a@b.c", password="x")
    result = client.analyze("EURUSD", trading_style="intraday")
    assert result["review_id"] == 1
    assert route.called
    body = route.calls[0].request.read()
    assert b"EURUSD" in body
    assert "Bearer abc" in route.calls[0].request.headers["Authorization"]
    client.close()
