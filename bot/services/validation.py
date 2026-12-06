"""Input validation for account setup and commands."""
from __future__ import annotations

from typing import Any


SUPPORTED_CURRENCIES = frozenset({"USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"})


class ValidationError(ValueError):
    pass


def parse_balance(raw: Any) -> float:
    try:
        value = float(str(raw).replace(",", "").replace("$", "").strip())
    except (TypeError, ValueError) as exc:
        raise ValidationError("Balance must be a positive number.") from exc
    if not (value > 0):
        raise ValidationError("Balance must be greater than 0.")
    if value > 1_000_000_000:
        raise ValidationError("Balance is unrealistically large.")
    return round(value, 2)


def parse_currency(raw: Any) -> str:
    cur = str(raw or "").strip().upper()
    if cur not in SUPPORTED_CURRENCIES:
        raise ValidationError(
            f"Currency must be one of: {', '.join(sorted(SUPPORTED_CURRENCIES))}."
        )
    return cur


def parse_leverage(raw: Any) -> int:
    try:
        text = str(raw).strip().upper().replace("X", "")
        value = int(float(text))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Leverage must be an integer (e.g. 100).") from exc
    if value not in {1, 10, 20, 25, 30, 50, 100, 200, 400, 500, 1000}:
        # allow common values; also accept 1-1000 range
        if not 1 <= value <= 2000:
            raise ValidationError("Leverage must be between 1 and 2000.")
    return value


def parse_risk_pct(raw: Any, *, default_min: float = 0.5, default_max: float = 1.0) -> float:
    try:
        value = float(str(raw).strip().removesuffix("%"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Risk % must be a number (e.g. 0.5 or 1).") from exc
    if not 0.1 <= value <= 5.0:
        raise ValidationError("Risk % must be between 0.1 and 5.0.")
    return round(value, 4)


def parse_daily_loss_cap(raw: Any) -> float:
    try:
        value = float(str(raw).strip().removesuffix("%"))
    except (TypeError, ValueError) as exc:
        raise ValidationError("Daily loss cap must be a number (e.g. 3).") from exc
    if not 0.5 <= value <= 20.0:
        raise ValidationError("Daily loss cap must be between 0.5% and 20%.")
    return round(value, 4)


def parse_lot(raw: Any, *, name: str = "lot") -> float:
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{name} must be a positive number.") from exc
    if not 0 < value <= 100:
        raise ValidationError(f"{name} must be between 0 and 100.")
    return round(value, 4)


def parse_symbol(raw: Any) -> str:
    sym = str(raw or "").upper().replace("/", "").replace(" ", "")
    if len(sym) not in {6, 7} or not sym.isalpha():
        raise ValidationError("Pair must look like EURUSD or GBPJPY.")
    return sym
