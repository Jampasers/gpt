from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.cors import CORSMiddleware
from api.app.middleware import BoundaryMiddleware

from api.app.config import Settings
from api.app.database import Base, make_engine, make_session_factory
from api.app.envelopes import error
from api.app import models
from api.app.limiting import RateLimitError, RateLimiter
from api.app.security import ApiError
from api.app.jobs import JobManager
from api.app.routes.health import router as health_router
from api.app.routes.stats import router as stats_router
from api.app.routes.jobs import router as jobs_router


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    engine = make_engine(settings.database_url)
    session_factory = make_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        Base.metadata.create_all(engine)
        with session_factory.begin() as session:
            session.query(models.AuditEvent).filter(
                models.AuditEvent.created_at < datetime.now(timezone.utc) - timedelta(days=settings.audit_retention_days)
            ).delete(synchronize_session=False)
        await app.state.jobs.start()
        try:
            yield
        finally:
            await app.state.jobs.stop()
            engine.dispose()

    app = FastAPI(title="Isolated API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.limiter = RateLimiter(settings.rate_limit, settings.rate_window_seconds)
    app.state.jobs = JobManager(session_factory, settings.queue_size, settings.worker_count, settings.audit_max_rows)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
    )
    app.add_middleware(BoundaryMiddleware, settings=settings)
    app.include_router(health_router)
    app.include_router(stats_router)
    app.include_router(jobs_router)

    @app.exception_handler(ApiError)
    async def api_error_handler(request: Request, exc: ApiError):
        return error(exc.code, exc.message, request.state.request_id, exc.status_code)

    @app.exception_handler(RateLimitError)
    async def rate_limit_error_handler(request: Request, exc: RateLimitError):
        return error("RATE_LIMITED", "Rate limit exceeded", request.state.request_id, 429)

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(request: Request, exc: StarletteHTTPException):
        code, message = ("NOT_FOUND", "Resource not found") if exc.status_code == 404 else ("HTTP_ERROR", "Request could not be completed")
        return error(code, message, request.state.request_id, exc.status_code)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        return error("VALIDATION_ERROR", "Request validation failed", request.state.request_id, 422)

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(request: Request, exc: SQLAlchemyError):
        return error("INTERNAL_ERROR", "Request could not be completed", request.state.request_id, 500)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception):
        return error("INTERNAL_ERROR", "Request could not be completed", request.state.request_id, 500)

    return app


app = create_app()
