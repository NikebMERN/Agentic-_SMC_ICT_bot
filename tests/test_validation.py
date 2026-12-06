"""Account input validation."""
from __future__ import annotations

import pytest

from bot.services.validation import (
    ValidationError,
    parse_balance,
    parse_currency,
    parse_daily_loss_cap,
    parse_leverage,
    parse_risk_pct,
)


def test_parse_balance_ok():
    assert parse_balance("1,250") == 1250.0


def test_parse_balance_rejects_zero():
    with pytest.raises(ValidationError):
        parse_balance(0)


def test_parse_currency_and_risk():
    assert parse_currency("usd") == "USD"
    assert parse_risk_pct("0.5") == 0.5
    assert parse_leverage("100") == 100
    assert parse_daily_loss_cap("3%") == 3.0


def test_invalid_currency():
    with pytest.raises(ValidationError):
        parse_currency("XXX")
