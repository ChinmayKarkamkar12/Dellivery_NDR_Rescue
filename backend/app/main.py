"""Application factory. Run with: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import health, webhooks
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.core.redis import create_redis
from app.core.security import PiiCipher
from app.core.settings import Environment, Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Both connect lazily, so the app still starts while a dependency is down.
        app.state.engine = create_engine(settings)
        app.state.sessions = create_session_factory(app.state.engine)
        app.state.redis = create_redis(settings)
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()

    docs_enabled = settings.env is not Environment.PRODUCTION
    app = FastAPI(
        title="NDR Rescue",
        lifespan=lifespan,
        openapi_url="/openapi.json" if docs_enabled else None,
    )
    app.state.settings = settings
    app.state.cipher = PiiCipher.from_settings(settings)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    app.include_router(webhooks.router)
    return app
