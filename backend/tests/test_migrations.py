from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, inspect

import app.main as main_module
from alembic import command
from app.core.config import settings

BACKEND_DIR = Path(__file__).resolve().parent.parent
EXPECTED_TABLES = {"users", "workflows", "executions", "node_executions"}


@pytest.fixture
def migration_db(monkeypatch, tmp_path):
    """A fresh SQLite file that alembic/env.py will use through settings.DATABASE_URL."""
    db_file = tmp_path / "migration_test.db"
    monkeypatch.setattr(settings, "DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    return create_engine(f"sqlite:///{db_file}")


def alembic_config() -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return config


def table_names(engine) -> set[str]:
    with engine.connect() as conn:
        return set(inspect(conn).get_table_names()) - {"alembic_version"}


def test_upgrade_creates_every_table_and_downgrade_removes_them(migration_db):
    config = alembic_config()

    command.upgrade(config, "head")
    assert table_names(migration_db) == EXPECTED_TABLES

    command.downgrade(config, "base")
    assert table_names(migration_db) == set()


def test_migrations_match_the_models(migration_db):
    """Fails when a model is changed without adding a migration for it."""
    config = alembic_config()

    command.upgrade(config, "head")

    command.check(config)


@pytest.mark.asyncio
async def test_app_startup_does_not_create_tables(monkeypatch, tmp_path):
    from sqlalchemy.ext.asyncio import create_async_engine

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'startup_test.db'}")
    monkeypatch.setattr(main_module, "engine", engine)

    async with main_module.lifespan(main_module.app):
        pass

    async with engine.connect() as conn:
        tables = await conn.run_sync(lambda sync_conn: inspect(sync_conn).get_table_names())
    assert tables == []
