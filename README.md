# Agentic SMC/ICT Telegram Bot

Thin Telegram **client** for the [Agentic SMC/ICT FX Predicter](https://github.com/NikebMERN/Agentic-SMC-FX-Predicter) engine.

- **No SMC/ICT or ML logic in this repo.** Predictions come from `POST /analyze` with JWT auth.
- **Signals only** — never auto-trades by default. Clear disclaimer on every signal.
- Local SQLite stores users, account settings, signals, discipline state, and an outcome outbox.
- Outcomes sync to the engine via authenticated `POST /outcomes` (idempotent, queued retries).

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # fill TELEGRAM_BOT_TOKEN + ENGINE_* credentials
python3 -m bot.main
```

## Production (Render)

Blueprint: [`render.yaml`](render.yaml). Deploys a Docker worker with a 1 GB disk at `/app/data` for SQLite.

Required secrets in Render: `TELEGRAM_BOT_TOKEN`, `ENGINE_EMAIL` + `ENGINE_PASSWORD`, and optionally admin credentials. Point `ENGINE_API_URL` at the SmartFlow API service URL. Keep the engine’s built-in Telegram worker disabled (`TELEGRAM_BOT_ENABLED=false`) when this client is the sole bot.

## Commands

| Command | Purpose |
|---------|---------|
| `/setup` | Balance, currency, leverage, risk %, min lot, lot step |
| `/balance 1250` | Update balance |
| `/risk 3` | Daily loss cap % (default 3) |
| `/mode intraday` | Trading mode (default intraday + kill-zone gate) |
| `/pairs EURUSD GBPJPY` | Selected pairs |
| `/sessions London NewYork` | Kill zones to trade |
| `/signal EURUSD` | Request engine analysis + sized signal |
| `/scan` | Analyze all selected pairs (summary) |
| `/target 2` | Daily profit target % (stop after hit) |
| `/pause` / `/pause off` | Pause or resume all signals |
| `/news` | High-impact news warning window |
| `/setbalance` `/setrisk` | Aliases for balance / daily loss cap |
| `/stats 7` or `/stats 30` | Performance |
| `/model` | Champion version + pair health; pauses drifted pairs |
| `/retrain` `/promote` `/rollback` `/perf` | Admin-only (confirm required) |

Inline buttons on tradeable signals: **Taken / Skipped / Closed**, then a one-tap review label (`clean setup / messy / late entry / wrong`) stored as metadata — **not** training truth.

## Engine contracts used

### Predictions — `POST /analyze`

Body: `{ "symbol": "EURUSD", "tradingStyle": "intraday", "horizon": "intraday" }`  
Auth: `Authorization: Bearer <JWT>` from `POST /login`.

Prefers the shared `signal` contract when present: `setup_id` / `setup_name`,
`direction`, `entry`, `sl`, `tp1` / `tp2`, calibrated `confidence` + `tier`,
`confidence_breakdown`, `history`, `news`, `lot_size`, `rr`, `sample_size`.
Falls back to legacy `decision` / `prediction` fields for older engines.

### Outcomes — `POST /outcomes` (configurable via `ENGINE_OUTCOMES_PATH`)

```json
{
  "signal_id": "uuid",
  "engine_review_id": 123,
  "feature_snapshot_id": "…",
  "symbol": "EURUSD",
  "direction": "BUY",
  "user_action": "taken|skipped|shadow_no_trade",
  "exit_reason": "TP|SL|breakeven|time_stop|manual|expired",
  "r_multiple": 1.2,
  "mae_r": 0.4,
  "mfe_r": 1.5,
  "hold_minutes": 95,
  "market_verified": true,
  "review_label": "clean_setup|messy|late_entry|wrong|null",
  "shadow": false
}
```

Headers: `Authorization: Bearer …`, `Idempotency-Key: <signal_id>`.

- `200` / `201` — accepted  
- `409` — already applied (treated as success; prevents duplicates)  
- Other errors — queued for exponential backoff retry (dead-letter after max attempts)

**Privacy:** payloads use R-multiples only — never raw balances, lots, or tokens. Tokens are never written to logs.

> Note: if the engine does not yet expose `/outcomes`, keep the path configured; the outbox retains rows until the endpoint exists.

### Admin (mapped to existing engine admin API)

- Retrain → `POST /admin/api/models/retrain` (fallback ` /admin/api/ml/retrain-now`)
- Promote / rollback → `POST /admin/api/models/versions/<id>/promote`
- Perf → `GET /admin/api/performance/pairs`

## Discipline (intraday)

Stops new signals until the next US/Eastern day when any of:

- Daily loss cap (default 3% / −3R)
- 3 taken trades
- 2 consecutive losses

Outside London/NY kill zones (US/Eastern, configurable via `KILLZONES`), `/signal` replies with a clear skip message.

## Tests

```bash
python3 -m pytest -q
```

Coverage includes lot sizing (EURUSD, USDJPY, GBPJPY, $100 account), daily limits, message formatting, outcome sync retries, duplicate prevention, and drift-pause.

## Disclaimer

Signals only — never auto-traded by this bot. Probabilistic market bias only — not financial advice. No guaranteed profit. Past patterns do not ensure future results.
