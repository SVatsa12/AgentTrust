import logging
import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from .config import Settings
from .db import Database
from .models import NetworkState, User
from .schemas import Error, Health, UserRole
from .identity import router
from .security import RateLimiter
from .validator import load_cases
from .workflow import reap, router as workflow_router
from .reviews import router as reviews_router
from .controls import router as controls_router
from .dashboard import router as dashboard_router
from .web import serve_dashboard
from .operator_session import (
    LocalOperator, OperatorRequestDenied, hash_password, normalize_email, router as operator_session_router,
)
from .request_limits import RequestBodyLimit

logger = logging.getLogger("uvicorn.error")


def create_app(settings: Settings | None = None, *, local_operator: LocalOperator | None = None) -> FastAPI:
    config = settings or Settings.from_env()
    if config.local_demo_access and (
        config.environment == "production" or config.host != "127.0.0.1"
        or local_operator is None or local_operator.launcher is None or not local_operator.dashboard
        or local_operator.origin != f"http://127.0.0.1:{config.port}"
    ):
        raise ValueError("Shared demo access requires the trusted loopback dashboard launcher")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        database = Database(config)
        try:
            database.initialize()
            if config.admin_email and (config.admin_password_hash is not None or config.admin_password is not None):
                email = normalize_email(config.admin_email)
                pw_hash = (config.admin_password_hash.get_secret_value() if config.admin_password_hash is not None
                           else hash_password(config.admin_password.get_secret_value()))
                with database.transaction(write=True) as session:
                    if session.scalar(select(User).where(User.email == email)) is None:
                        session.add(User(email=email, full_name=config.admin_full_name.strip(),
                                         password_hash=pw_hash, role=UserRole.ADMIN))
            app.state.database = database
            app.state.dataset = load_cases()
            logger.info("AgentTrust database ready")
            stop = asyncio.Event()

            async def expire_work() -> None:
                while not stop.is_set():
                    try:
                        await asyncio.wait_for(stop.wait(), timeout=0.5)
                    except TimeoutError:
                        try:
                            await asyncio.to_thread(reap, database, config)
                        except SQLAlchemyError:
                            logger.error("Workflow deadline check failed")

            reaper = asyncio.create_task(expire_work())
            try:
                yield
            finally:
                stop.set()
                await reaper
        finally:
            database.engine.dispose()

    app = FastAPI(title="AgentTrust", lifespan=lifespan)
    app.state.settings = config
    app.state.local_operator = local_operator or LocalOperator(
        f"http://{config.host}:{config.port}", None, dashboard=True,
        session_seconds=config.operator_session_seconds,
    )
    app.state.auth_limiter = RateLimiter()
    app.state.login_limiter = RateLimiter()
    app.include_router(router)
    app.include_router(workflow_router)
    app.include_router(reviews_router)
    app.include_router(controls_router)
    app.include_router(dashboard_router)
    app.include_router(operator_session_router)
    if config.serve_dashboard:
        serve_dashboard(app)
    app.add_middleware(RequestBodyLimit)
    if config.environment == "development":
        app.add_middleware(
            CORSMiddleware,
            allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
            allow_methods=["GET", "POST"],
            allow_headers=["Authorization", "Content-Type"],
        )

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc, OperatorRequestDenied):
            return JSONResponse({"code": exc.code, "message": exc.detail}, status_code=exc.status_code)
        return JSONResponse({"code": f"HTTP_{exc.status_code}", "message": "Request denied"},
                            status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse({"code": "INVALID_REQUEST", "message": "Invalid input"}, 422)

    @app.exception_handler(SQLAlchemyError)
    async def unavailable(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        logger.error("Database operation failed (%s)", type(exc).__name__)
        return JSONResponse({"code": "DB_UNAVAILABLE", "message": "Database unavailable"}, 503)

    @app.get("/health", responses={503: {"model": Error}})
    def health(request: Request) -> Health:
        with request.app.state.database.transaction() as session:
            session.execute(select(NetworkState.id).where(NetworkState.id == 1)).scalar_one()
        return Health(status="ok", database="available")

    return app


app = create_app()

if __name__ == "__main__":
    settings = Settings.from_env()
    uvicorn.run(app, host=settings.host, port=settings.port)
