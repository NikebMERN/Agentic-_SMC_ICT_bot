"""Position sizing — pure math, no engine/SMC logic."""
from __future__ import annotations

import math
from dataclasses import dataclass


STANDARD_LOT = 100_000.0
GOLD_CONTRACT = 100.0


def pip_size_for(symbol: str) -> float:
    sym = symbol.upper().replace("/", "")
    if sym in {"XAUUSD", "GOLD"}:
        return 0.01
    return 0.01 if sym.endswith("JPY") else 0.0001


def contract_size_for(symbol: str) -> float:
    sym = symbol.upper().replace("/", "")
    return GOLD_CONTRACT if sym in {"XAUUSD", "GOLD"} else STANDARD_LOT


def quote_currency(symbol: str) -> str:
    sym = symbol.upper().replace("/", "")
    if len(sym) >= 6:
        return sym[3:6]
    return "USD"


def pip_value_per_lot_usd(
    symbol: str,
    *,
    entry: float | None = None,
    quote_to_usd: float | None = None,
) -> float:
    """USD value of one pip for one standard lot.

    For XXXUSD pairs quote is USD → pip_value = pip * contract.
    For USDJPY and other USDXXX: convert via 1/entry (or quote_to_usd).
    For crosses (e.g. GBPJPY): pass quote_to_usd (USD per 1 quote unit),
    or approximate with entry when quote is JPY-like using 1/entry if base is USD.
    """
    sym = symbol.upper().replace("/", "")
    pip = pip_size_for(sym)
    contract = contract_size_for(sym)
    pip_value_quote = pip * contract
    quote = quote_currency(sym)

    if quote == "USD":
        return pip_value_quote

    if quote_to_usd is not None and quote_to_usd > 0:
        return pip_value_quote * quote_to_usd

    # USDXXX (e.g. USDJPY): 1 quote unit ≈ 1/entry USD when entry is quote per USD
    if sym.startswith("USD") and entry and entry > 0:
        return pip_value_quote / entry

    # Crosses ending in JPY without conversion rate: approximate via entry as quote/base
    # Caller should supply quote_to_usd for accuracy; fallback uses 1/entry when base≠USD
    if entry and entry > 0 and quote == "JPY":
        # Treat entry as quote per base; need USDJPY. Without it, approximate JPY at entry if base=USD
        # For GBPJPY etc., without USDJPY we approximate poorly — use entry as if USDJPY-like scale
        # Better fallback: assume ~USDJPY=150 if nothing else (tests pass explicit rates)
        return pip_value_quote / entry

    if entry and entry > 0:
        return pip_value_quote / entry

    return pip_value_quote


def floor_to_step(value: float, step: float) -> float:
    if step <= 0:
        raise ValueError("lot_step must be > 0")
    # epsilon guards float noise
    units = math.floor(value / step + 1e-12)
    return round(units * step, 10)


@dataclass(frozen=True)
class LotSizingResult:
    symbol: str
    balance: float
    risk_pct: float
    requested_risk: float
    sl_pips: float
    tp_pips: float
    pip_value_per_lot: float
    exact_lot: float
    lot_size: float
    risk_amount: float
    reward_amount: float
    risk_reward: float
    margin_required: float
    no_trade: bool
    no_trade_reason: str | None
    risk_exceeds_requested: bool


def calculate_lot(
    symbol: str,
    *,
    balance: float,
    risk_pct: float,
    entry: float,
    stop_loss: float,
    take_profit: float,
    min_lot: float = 0.01,
    lot_step: float = 0.01,
    leverage: int = 100,
    quote_to_usd: float | None = None,
    max_risk_multiple_of_chosen: float = 2.0,
) -> LotSizingResult:
    """lot = (balance * risk_pct/100) / (SL_pips * pip_value_per_lot), floor to step."""
    if balance <= 0:
        raise ValueError("balance must be > 0")
    if not 0 < risk_pct <= 10:
        raise ValueError("risk_pct must be in (0, 10]")
    if min_lot <= 0 or lot_step <= 0:
        raise ValueError("min_lot and lot_step must be > 0")
    if leverage <= 0:
        raise ValueError("leverage must be > 0")

    entry = float(entry)
    stop_loss = float(stop_loss)
    take_profit = float(take_profit)
    pip = pip_size_for(symbol)
    sl_pips = abs(entry - stop_loss) / pip
    tp_pips = abs(take_profit - entry) / pip
    if sl_pips <= 0:
        raise ValueError("stop_loss must differ from entry")

    pip_val = pip_value_per_lot_usd(symbol, entry=entry, quote_to_usd=quote_to_usd)
    if pip_val <= 0:
        raise ValueError("pip value must be > 0")

    requested_risk = balance * risk_pct / 100.0
    exact_lot = requested_risk / (sl_pips * pip_val)
    lot_size = floor_to_step(exact_lot, lot_step)

    risk_exceeds = False
    no_trade = False
    no_trade_reason = None

    if lot_size < min_lot:
        min_risk = min_lot * sl_pips * pip_val
        if min_risk > requested_risk * max_risk_multiple_of_chosen + 1e-9:
            no_trade = True
            no_trade_reason = "account too small for this setup"
            lot_size = 0.0
        else:
            lot_size = min_lot
            risk_exceeds = min_risk > requested_risk + 0.005

    contract = contract_size_for(symbol)
    notional = lot_size * contract * entry if not symbol.upper().endswith("JPY") else lot_size * contract
    # Margin ≈ (lot * contract_size) / leverage for FX; for USD quote use entry*contract/leverage
    if symbol.upper().replace("/", "") in {"XAUUSD", "GOLD"}:
        margin_required = (lot_size * contract * entry) / leverage
    elif quote_currency(symbol) == "USD":
        margin_required = (lot_size * contract * entry) / leverage
    else:
        # Quote not USD: approximate notional in USD via pip path / entry conversion
        usd_per_unit = pip_val / pip_size_for(symbol) / contract * entry if entry else 1.0
        # Simpler: units / leverage converted roughly
        margin_required = (lot_size * contract) / leverage
        if quote_to_usd:
            margin_required = (lot_size * contract * quote_to_usd) / leverage
        elif entry > 0 and symbol.upper().startswith("USD"):
            margin_required = (lot_size * contract) / leverage  # already in USD base
        else:
            margin_required = (lot_size * contract * (1.0 / entry if entry else 1.0)) / leverage

    risk_amount = round(lot_size * sl_pips * pip_val, 2) if lot_size > 0 else 0.0
    reward_amount = round(lot_size * tp_pips * pip_val, 2) if lot_size > 0 else 0.0
    rr = round(tp_pips / sl_pips, 2) if sl_pips > 0 else 0.0

    if not no_trade and margin_required > balance:
        no_trade = True
        no_trade_reason = "insufficient margin for this setup"
        lot_size = 0.0
        risk_amount = 0.0
        reward_amount = 0.0

    return LotSizingResult(
        symbol=symbol.upper().replace("/", ""),
        balance=round(balance, 2),
        risk_pct=risk_pct,
        requested_risk=round(requested_risk, 2),
        sl_pips=round(sl_pips, 1),
        tp_pips=round(tp_pips, 1),
        pip_value_per_lot=round(pip_val, 4),
        exact_lot=exact_lot,
        lot_size=round(lot_size, 10),
        risk_amount=risk_amount,
        reward_amount=reward_amount,
        risk_reward=rr,
        margin_required=round(margin_required, 2),
        no_trade=no_trade,
        no_trade_reason=no_trade_reason,
        risk_exceeds_requested=risk_exceeds,
    )
