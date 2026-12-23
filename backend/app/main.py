from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import settings
from app.db.session import clean_db_url, engine


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Tables are created by Alembic migrations (alembic upgrade head), never at startup.
    yield
    # Cleanup database engine on shutdown
    try:
        await engine.dispose()
    except Exception:
        pass


app = FastAPI(
    title=settings.APP_NAME,
    description="FlowForge Visual Workflow Automation Engine API",
    version="1.0.0",
    lifespan=lifespan,
)

# Added before CORS so that CORS is the outer layer and a 413 answer still carries CORS headers.
app.add_middleware(BodySizeLimitMiddleware)

# CORS Middleware: only the origins listed in BACKEND_CORS_ORIGINS are allowed.
# An empty list means no browser origin is allowed (never "*" together with credentials).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", tags=["root"])
async def root() -> dict:
    return {
        "app": settings.APP_NAME,
        "status": "online",
        "docs": "/docs",
        "health": "/health",
        "version": "1.0.0",
    }


@app.get("/health", tags=["health"])
async def health_check() -> dict:
    db_status = "ok"
    db_type = "sqlite" if "sqlite" in clean_db_url else "postgresql"
    try:
        from sqlalchemy import text

        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:
        # Do not return the exception text: it can contain the database host or user name.
        db_status = "unreachable"

    return {
        "status": "ok" if db_status == "ok" else "degraded",
        "app": settings.APP_NAME,
        "environment": settings.ENVIRONMENT,
        "database_type": db_type,
        "database_status": db_status,
    }


app.include_router(api_router)
