import pytest
from pydantic import ValidationError

from app.core.config import Settings

GOOD_SECRET = "a-long-random-test-secret-value-0123456789"
GOOD_DB = "sqlite+aiosqlite:///:memory:"


def make_settings(**overrides):
    values = {"JWT_SECRET_KEY": GOOD_SECRET, "DATABASE_URL": GOOD_DB}
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_settings_accept_strong_secret():
    assert make_settings().JWT_SECRET_KEY == GOOD_SECRET


def test_settings_reject_short_secret():
    with pytest.raises(ValidationError):
        make_settings(JWT_SECRET_KEY="too-short")


def test_settings_reject_placeholder_secret():
    with pytest.raises(ValidationError):
        make_settings(JWT_SECRET_KEY="change-me-to-a-random-64-char-string-in-production")


def test_settings_refuse_to_start_without_secret(monkeypatch):
    monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, DATABASE_URL=GOOD_DB)


def test_settings_refuse_to_start_without_database_url(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JWT_SECRET_KEY=GOOD_SECRET)
