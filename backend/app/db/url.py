"""Database URL clean-up shared by the application and Alembic."""

from urllib.parse import parse_qs, urlencode, urlparse, urlunparse


def normalize_database_url(url: str) -> str:
    """Return a SQLAlchemy URL that the asyncpg driver accepts (for example a Neon URL)."""
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)

    parsed = urlparse(url)
    if "asyncpg" in parsed.scheme:
        query_params = parse_qs(parsed.query)
        # asyncpg does not accept channel_binding
        query_params.pop("channel_binding", None)
        # asyncpg requires ssl instead of sslmode
        if "sslmode" in query_params:
            query_params.pop("sslmode")
            query_params["ssl"] = ["require"]
        new_query = urlencode([(k, v[0]) for k, v in query_params.items()])
        url = urlunparse(parsed._replace(query=new_query))
    return url
