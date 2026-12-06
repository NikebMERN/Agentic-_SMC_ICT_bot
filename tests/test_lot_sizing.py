"""Lot sizing tests: EURUSD, USDJPY, GBPJPY, and $100 account."""
from __future__ import annotations

import math

import pytest

from bot.services.lot_sizing import calculate_lot, floor_to_step, pip_size_for, pip_value_per_lot_usd


def test_pip_sizes():
    assert pip_size_for("EURUSD") == 0.0001
    assert pip_size_for("USDJPY") == 0.01
    assert pip_size_for("GBPJPY") == 0.01


def test_floor_to_step():
    assert floor_to_step(0.037, 0.01) == 0.03
    assert floor_to_step(0.01, 0.01) == 0.01
    assert floor_to_step(0.009, 0.01) == 0.0


def test_eurusd_lot_sizing():
    # 20 pip SL, pip value ~$10/lot, balance 10_000, risk 1% => $100 risk
    # exact lot = 100 / (20 * 10) = 0.5
    result = calculate_lot(
        "EURUSD",
        balance=10_000,
        risk_pct=1.0,
        entry=1.1000,
        stop_loss=1.0980,
        take_profit=1.1040,
        min_lot=0.01,
        lot_step=0.01,
        leverage=100,
    )
    assert result.sl_pips == 20.0
    assert result.lot_size == 0.5
    assert result.risk_amount == 100.0
    assert result.risk_reward == 2.0
    assert not result.no_trade


def test_usdjpy_lot_sizing():
    # USDJPY entry 150.00, SL 149.50 = 50 pips
    # pip value per lot ≈ 0.01 * 100000 / 150 ≈ 6.6667
    result = calculate_lot(
        "USDJPY",
        balance=5_000,
        risk_pct=1.0,
        entry=150.00,
        stop_loss=149.50,
        take_profit=151.00,
        min_lot=0.01,
        lot_step=0.01,
        leverage=100,
    )
    assert result.sl_pips == 50.0
    assert result.pip_value_per_lot == pytest.approx(100000 * 0.01 / 150.0, rel=1e-3)
    assert result.lot_size == floor_to_step(result.exact_lot, 0.01)
    assert result.lot_size > 0
    assert result.risk_amount <= result.requested_risk + 0.05


def test_gbpjpy_with_quote_to_usd():
    # GBPJPY with explicit USD per JPY (= 1/150)
    result = calculate_lot(
        "GBPJPY",
        balance=10_000,
        risk_pct=1.0,
        entry=190.00,
        stop_loss=189.50,
        take_profit=191.00,
        min_lot=0.01,
        lot_step=0.01,
        leverage=100,
        quote_to_usd=1.0 / 150.0,
    )
    assert result.sl_pips == 50.0
    assert result.lot_size == floor_to_step(result.exact_lot, 0.01)
    assert not result.no_trade


def test_hundred_dollar_account_too_small():
    # $100 account, 1% risk = $1; 30 pip SL on EURUSD needs min 0.01 lot ≈ $3 risk
    result = calculate_lot(
        "EURUSD",
        balance=100,
        risk_pct=1.0,
        entry=1.1000,
        stop_loss=1.0970,
        take_profit=1.1060,
        min_lot=0.01,
        lot_step=0.01,
        leverage=100,
    )
    assert result.no_trade is True
    assert result.no_trade_reason == "account too small for this setup"
    assert result.lot_size == 0.0


def test_rounds_down_never_over_risk():
    result = calculate_lot(
        "EURUSD",
        balance=1234,
        risk_pct=0.75,
        entry=1.0850,
        stop_loss=1.0825,
        take_profit=1.0900,
        min_lot=0.01,
        lot_step=0.01,
        leverage=100,
    )
    assert result.lot_size == math.floor(result.exact_lot * 100 + 1e-9) / 100
    if not result.no_trade and not result.risk_exceeds_requested:
        assert result.risk_amount <= result.requested_risk + 0.02
