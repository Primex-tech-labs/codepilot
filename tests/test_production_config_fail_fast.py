"""Regression tests for ProductionConfig fail-fast startup validation (#43)."""

import pytest

from app.config import ProductionConfig, config_by_name


def test_production_config_fails_without_secret_key(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/codepilot")
    with pytest.raises(RuntimeError, match="SECRET_KEY must be set"):
        ProductionConfig()


def test_production_config_fails_without_database_url(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "a-strong-production-secret-key")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="DATABASE_URL must be set"):
        ProductionConfig()


@pytest.mark.parametrize(
    "bad_url",
    [
        "sqlite:///instance/app.db",
        "sqlite:///:memory:",
        "mysql://user:pass@localhost/db",
    ],
)
def test_production_config_rejects_non_postgresql_database_url(monkeypatch, bad_url):
    monkeypatch.setenv("SECRET_KEY", "a-strong-production-secret-key")
    monkeypatch.setenv("DATABASE_URL", bad_url)
    with pytest.raises(RuntimeError, match="Production must use PostgreSQL"):
        ProductionConfig()


def test_production_config_accepts_valid_secret_and_postgresql_url(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "a-strong-production-secret-key")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/codepilot")
    cfg = config_by_name["production"]()
    assert isinstance(cfg, ProductionConfig)
    assert cfg.DEBUG is False
    assert cfg.SESSION_COOKIE_SECURE is True
    assert cfg.SESSION_COOKIE_HTTPONLY is True
    assert cfg.SESSION_COOKIE_SAMESITE == "Lax"


def test_production_config_registry_fails_fast_when_secret_missing(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pass@localhost:5432/codepilot")
    with pytest.raises(RuntimeError, match="SECRET_KEY must be set"):
        config_by_name["production"]()
