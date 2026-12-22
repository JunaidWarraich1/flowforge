from pathlib import Path

import pytest
from alembic.config import Config

from alembic import command
from app.core.config import settings
from app.db.url import normalize_database_url

BACKEND_DIR = Path(__file__).resolve().parent.parent
NEON_URL = (
    "postgresql://user:secret@ep-example-123456.us-east-2.aws.neon.tech/neondb"
    "?sslmode=require&channel_binding=require"
)
CLEAN_URL = (
    "postgresql+asyncpg://user:secret@ep-example-123456.us-east-2.aws.neon.tech/neondb?ssl=require"
)


def test_neon_url_becomes_an_asyncpg_url():
    assert normalize_database_url(NEON_URL) == CLEAN_URL


def test_postgres_scheme_is_rewritten():
    assert normalize_database_url("postgres://u:p@host/db").startswith("postgresql+asyncpg://")


def test_asyncpg_url_with_ssl_is_left_alone():
    assert normalize_database_url(CLEAN_URL) == CLEAN_URL


def test_channel_binding_is_removed_without_sslmode():
    url = "postgresql+asyncpg://u:p@host/db?channel_binding=require"
    assert normalize_database_url(url) == "postgresql+asyncpg://u:p@host/db"


def test_sqlite_url_is_unchanged():
    url = "sqlite+aiosqlite:///./flowforge.db"
    assert normalize_database_url(url) == url


@pytest.mark.parametrize("url", [NEON_URL, CLEAN_URL])
def test_alembic_uses_the_cleaned_url(monkeypatch, url):
    """Alembic used the raw DATABASE_URL and failed on Neon's ?sslmode=... ending."""
    monkeypatch.setattr(settings, "DATABASE_URL", url)
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))

    # Offline mode only writes SQL, so no database connection is needed.
    command.upgrade(config, "head", sql=True)

    assert config.get_main_option("sqlalchemy.url") == CLEAN_URL
