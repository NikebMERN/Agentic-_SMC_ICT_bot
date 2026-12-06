"""Shared fixtures — isolated SQLite DB per test."""
from __future__ import annotations

import os

import pytest
from sqlalchemy.orm import sessionmaker

# Ensure test env before imports that cache settings
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("ENGINE_API_URL", "https://engine.test")
os.environ.setdefault("ENGINE_EMAIL", "bot@example.com")
os.environ.setdefault("ENGINE_PASSWORD", "secret")
os.environ.setdefault("ADMIN_TELEGRAM_IDS", "999")
os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")

from bot.config import reset_settings_cache
from bot.db.models import Base
from bot.db.session import reset_engine


@pytest.fixture(autouse=True)
def _reset_settings(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setenv("ENGINE_API_URL", "https://engine.test")
    monkeypatch.setenv("ENGINE_EMAIL", "bot@example.com")
    monkeypatch.setenv("ENGINE_PASSWORD", "secret")
    monkeypatch.setenv("ENGINE_OUTCOMES_PATH", "/outcomes")
    monkeypatch.setenv("ADMIN_TELEGRAM_IDS", "999")
    reset_settings_cache()
    reset_engine()
    yield
    reset_settings_cache()
    reset_engine()


@pytest.fixture
def db_session():
    from sqlalchemy import create_engine

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    session = Session()
    try:
        yield session
        session.commit()
    finally:
        session.close()
        engine.dispose()
