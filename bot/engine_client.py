"""HTTP client for the Agentic SMC/ICT engine — JWT auth, no local SMC/ML."""
from __future__ import annotations

import logging
from typing import Any

import httpx

from bot.config import get_settings

log = logging.getLogger("bot.engine_client")


class EngineAuthError(RuntimeError):
    pass


class EngineAPIError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class EngineClient:
    """Thin API client. Never logs passwords or bearer tokens."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        email: str | None = None,
        password: str | None = None,
        outcomes_path: str | None = None,
        admin_email: str | None = None,
        admin_password: str | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 60.0,
    ):
        settings = get_settings()
        self.base_url = (base_url or settings.engine_base).rstrip("/")
        self.email = email if email is not None else settings.engine_email
        self.password = password if password is not None else settings.engine_password
        self.outcomes_path = outcomes_path or settings.engine_outcomes_path
        self.admin_email = admin_email if admin_email is not None else settings.engine_admin_email
        self.admin_password = admin_password if admin_password is not None else settings.engine_admin_password
        self._token: str | None = None
        self._admin_token: str | None = None
        self._client = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> EngineClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def login(self, *, admin: bool = False) -> str:
        email = self.admin_email or self.email if admin else self.email
        password = self.admin_password or self.password if admin else self.password
        if not email or not password:
            raise EngineAuthError("Engine credentials are not configured.")
        resp = self._client.post("/login", json={"email": email, "password": password})
        if resp.status_code >= 400:
            raise EngineAuthError(f"Login failed with status {resp.status_code}")
        data = resp.json()
        token = data.get("access_token") or data.get("token")
        if not token:
            raise EngineAuthError("Login response missing access token.")
        if admin:
            self._admin_token = token
        else:
            self._token = token
        return token

    def _auth_headers(self, *, admin: bool = False) -> dict[str, str]:
        token = self._admin_token if admin else self._token
        if not token:
            token = self.login(admin=admin)
        return {"Authorization": f"Bearer {token}"}

    def _request(
        self,
        method: str,
        path: str,
        *,
        admin: bool = False,
        json: dict | None = None,
        headers: dict[str, str] | None = None,
        retry_auth: bool = True,
    ) -> httpx.Response:
        hdrs = dict(self._auth_headers(admin=admin))
        if headers:
            hdrs.update(headers)
        resp = self._client.request(method, path, json=json, headers=hdrs)
        if resp.status_code == 401 and retry_auth:
            if admin:
                self._admin_token = None
            else:
                self._token = None
            return self._request(method, path, admin=admin, json=json, headers=headers, retry_auth=False)
        return resp

    def analyze(
        self,
        symbol: str,
        *,
        trading_style: str = "intraday",
        strategy: str = "both",
        fetch: bool = True,
    ) -> dict[str, Any]:
        payload = {
            "symbol": symbol.upper(),
            "tradingStyle": trading_style,
            "horizon": trading_style,
            "strategy": strategy,
            "fetch": fetch,
        }
        resp = self._request("POST", "/analyze", json=payload)
        if resp.status_code >= 400:
            raise EngineAPIError(
                f"analyze failed: {resp.status_code}",
                status_code=resp.status_code,
                body=_safe_json(resp),
            )
        return resp.json()

    def post_outcome(self, payload: dict[str, Any], *, idempotency_key: str) -> tuple[int, dict[str, Any]]:
        """POST outcome. Returns (status_code, body). 409 => already applied (success)."""
        # Privacy: never include balances
        clean = {k: v for k, v in payload.items() if k not in {"balance", "risk_amount", "password", "token"}}
        resp = self._request(
            "POST",
            self.outcomes_path,
            json=clean,
            headers={"Idempotency-Key": idempotency_key},
        )
        body = _safe_json(resp)
        if resp.status_code in {200, 201, 409}:
            return resp.status_code, body if isinstance(body, dict) else {"ok": True}
        raise EngineAPIError(
            f"outcomes failed: {resp.status_code}",
            status_code=resp.status_code,
            body=body,
        )

    def model_status(self) -> dict[str, Any]:
        """Fetch champion + pair performance. Tries admin performance endpoint."""
        # Prefer admin performance pairs; fall back to empty structure
        try:
            resp = self._request("GET", "/admin/api/performance/pairs", admin=True)
            if resp.status_code < 400:
                pairs = resp.json().get("pairs", [])
            else:
                pairs = []
        except Exception as exc:
            log.warning("model performance fetch failed: %s", exc)
            pairs = []

        champion: dict[str, Any] = {}
        try:
            resp = self._request("GET", "/admin/api/models/versions", admin=True)
            if resp.status_code < 400:
                versions = resp.json().get("versions") or resp.json().get("models") or []
                active = [v for v in versions if v.get("is_active") or v.get("status") == "ACTIVE"]
                champion = active[0] if active else (versions[0] if versions else {})
        except Exception as exc:
            log.warning("model versions fetch failed: %s", exc)

        return {"champion": champion, "pairs": pairs}

    def retrain(self, symbol: str) -> dict[str, Any]:
        resp = self._request("POST", "/admin/api/models/retrain", admin=True, json={"symbol": symbol.upper()})
        if resp.status_code >= 400:
            # fallback ML retrain-now
            resp = self._request(
                "POST",
                "/admin/api/ml/retrain-now",
                admin=True,
                json={"pairs": [symbol.upper()]},
            )
        if resp.status_code >= 400:
            raise EngineAPIError("retrain failed", status_code=resp.status_code, body=_safe_json(resp))
        return resp.json()

    def promote(self, version_id: int) -> dict[str, Any]:
        resp = self._request(
            "POST",
            f"/admin/api/models/versions/{version_id}/promote",
            admin=True,
        )
        if resp.status_code >= 400:
            raise EngineAPIError("promote failed", status_code=resp.status_code, body=_safe_json(resp))
        return resp.json()

    def rollback(self, version_id: int) -> dict[str, Any]:
        """Rollback = promote a prior registered version."""
        return self.promote(version_id)

    def performance(self, symbol: str | None = None, session: str | None = None) -> dict[str, Any]:
        resp = self._request("GET", "/admin/api/performance/pairs", admin=True)
        if resp.status_code >= 400:
            raise EngineAPIError("perf failed", status_code=resp.status_code, body=_safe_json(resp))
        data = resp.json()
        pairs = data.get("pairs", [])
        if symbol:
            pairs = [p for p in pairs if str(p.get("symbol", "")).upper() == symbol.upper()]
        if session:
            pairs = [p for p in pairs if session.lower() in str(p.get("trading_style", "")).lower()
                     or session.lower() in str(p.get("session", "")).lower()]
        return {"pairs": pairs}


def _safe_json(resp: httpx.Response) -> Any:
    try:
        return resp.json()
    except Exception:
        return {"raw": (resp.text or "")[:200]}


def extract_decision(analyze_result: dict[str, Any]) -> dict[str, Any]:
    """Normalize engine /analyze payload into bot-facing fields.

    Prefers the shared `signal` contract (setup_id, TP1/TP2, calibrated
    confidence, history, news) when present.
    """
    decision = analyze_result.get("decision") or {}
    ml = analyze_result.get("ml") or {}
    prediction = analyze_result.get("prediction") or {}
    entry_plan = prediction.get("entryPlan") or {}
    signal = analyze_result.get("signal") or {}

    if signal.get("direction"):
        direction = str(signal["direction"]).upper()
    else:
        action = decision.get("action") or prediction.get("direction") or "NO_TRADE"
        action_u = str(action).upper()
        if action_u in {"BUY_BIAS", "BUY"}:
            direction = "BUY"
        elif action_u in {"SELL_BIAS", "SELL"}:
            direction = "SELL"
        elif "WAIT" in action_u or action_u == "NO_TRADE":
            direction = "NO_TRADE"
        else:
            direction = action_u

    entry = signal.get("entry") or decision.get("entry") or entry_plan.get("entryZoneLow")
    sl = signal.get("sl") or decision.get("stop_loss") or decision.get("invalidation_price") or entry_plan.get("invalidationPrice")
    tp = signal.get("tp2") or signal.get("tp1") or decision.get("take_profit") or decision.get("target_liquidity") or entry_plan.get("targetLiquidityPrice")
    reasoning = decision.get("reasoning") or prediction.get("reasoning") or ""
    if isinstance(reasoning, list):
        reasoning = ". ".join(str(r) for r in reasoning)
    if signal.get("reasons"):
        reasoning = ". ".join(str(r) for r in signal["reasons"]) + ((". " + reasoning) if reasoning else "")

    conf = signal.get("confidence")
    if conf is not None and float(conf) > 1.5:
        conf = float(conf) / 100.0
    elif conf is not None:
        conf = float(conf)
    else:
        conf = float(decision.get("confidence") or prediction.get("confidence") or 0.0)

    return {
        "direction": direction,
        "raw_action": direction,
        "entry": float(entry) if entry is not None else None,
        "stop_loss": float(sl) if sl is not None else None,
        "take_profit": float(tp) if tp is not None else None,
        "tp1": signal.get("tp1"),
        "tp2": signal.get("tp2"),
        "confidence": conf,
        "tier": signal.get("tier") or prediction.get("confidenceTier"),
        "setup_id": signal.get("setup_id") or prediction.get("setupId"),
        "setup_name": signal.get("setup_name") or prediction.get("setupName"),
        "p_win": ml.get("meta_ml_probability"),
        "reasoning": reasoning,
        "risk_reward": signal.get("rr") or decision.get("risk_reward") or entry_plan.get("riskReward"),
        "lot_size": signal.get("lot_size"),
        "risk_pct": signal.get("risk_pct"),
        "risk_money": signal.get("risk_money"),
        "history": signal.get("history") or prediction.get("history"),
        "news": signal.get("news") or prediction.get("news"),
        "sample_size": signal.get("sample_size"),
        "confidence_breakdown": signal.get("confidence_breakdown") or prediction.get("confidenceBreakdown"),
        "warnings": signal.get("warnings") or [],
        "engine_review_id": analyze_result.get("review_id"),
        "feature_snapshot_id": _feature_snapshot_id(analyze_result),
        "killzone": (analyze_result.get("analysis_summary") or {}).get("killzone")
        or decision.get("killzone"),
    }


def _feature_snapshot_id(result: dict[str, Any]) -> str | None:
    meta = result.get("meta_feature_snapshot") or {}
    if isinstance(meta, dict) and meta.get("schema_hash"):
        return str(meta["schema_hash"])
    ml = result.get("ml") or {}
    if ml.get("model_version_id") is not None:
        return f"mv-{ml['model_version_id']}"
    if result.get("review_id") is not None:
        return f"review-{result['review_id']}"
    return None


def pairs_needing_pause(model_status: dict[str, Any]) -> dict[str, str]:
    """Return symbol -> reason for pairs the bot must stop."""
    paused: dict[str, str] = {}
    for p in model_status.get("pairs") or []:
        sym = str(p.get("symbol", "")).upper()
        if not sym:
            continue
        status = str(p.get("status_recommendation") or p.get("status") or "").upper()
        drift = p.get("drift") or p.get("paused")
        if status in {"DISABLE", "DISABLED", "PAUSED"} or drift is True:
            reason = p.get("reason") or f"Engine reports pair status {status or 'PAUSED'}"
            paused[sym] = str(reason)
    return paused
