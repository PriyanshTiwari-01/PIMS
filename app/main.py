"""FastAPI application factory and core health routes."""

from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings, get_settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    InactiveUserError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitExceededError,
    ValidationDomainError,
)
from app.core.security import LoginRateLimiter
from app.database import SessionLocal, create_db_engine, get_db
from app.routers import alerts as alerts_router
from app.routers import auth as auth_router
from app.routers import batches as batches_router
from app.routers import data as data_router
from app.routers import medicines as medicines_router
from app.routers import stock as stock_router
from app.routers import suppliers as suppliers_router
from app.routers import ui as ui_router
from app.routers import users as users_router
from app.services.data_service import CsvImportValidationError

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _register_exception_handlers(application: FastAPI) -> None:
    @application.exception_handler(AuthenticationError)
    async def _auth_error(_request: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @application.exception_handler(InactiveUserError)
    async def _inactive_error(_request: Request, exc: InactiveUserError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @application.exception_handler(PermissionDeniedError)
    async def _perm_error(_request: Request, exc: PermissionDeniedError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @application.exception_handler(RateLimitExceededError)
    async def _rate_limit_error(
        _request: Request, exc: RateLimitExceededError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"detail": str(exc)},
            headers={"Retry-After": str(exc.retry_after)},
        )

    @application.exception_handler(NotFoundError)
    async def _not_found_error(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @application.exception_handler(ConflictError)
    async def _conflict_error(_request: Request, exc: ConflictError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @application.exception_handler(CsvImportValidationError)
    async def _csv_validation_error(
        _request: Request, exc: CsvImportValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "detail": str(exc),
                "errors": [err.model_dump() for err in exc.report.errors],
                "report": exc.report.model_dump(),
            },
        )

    @application.exception_handler(ValidationDomainError)
    async def _validation_error(
        _request: Request, exc: ValidationDomainError
    ) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @application.exception_handler(ui_router.UiAuthRequiredError)
    async def _ui_auth_required(
        request: Request, exc: ui_router.UiAuthRequiredError
    ):
        return ui_router.build_login_redirect_response(request, exc.next_url)


def create_app(
    database_url: str | None = None,
    *,
    app_settings: Settings | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application."""
    runtime_settings = app_settings or get_settings()
    application = FastAPI(
        title=runtime_settings.app_title,
        version=runtime_settings.app_version,
        debug=runtime_settings.debug,
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    application.state.settings = runtime_settings
    application.state.rate_limiter = LoginRateLimiter(
        max_attempts=runtime_settings.login_rate_limit_attempts,
        window_seconds=runtime_settings.login_rate_limit_window_seconds,
    )

    if database_url is not None:
        custom_engine = create_db_engine(database_url)
        custom_session_factory = sessionmaker(
            bind=custom_engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
        application.state.engine = custom_engine
        application.state.session_factory = custom_session_factory

        def _override_get_db():
            db = custom_session_factory()
            try:
                yield db
            finally:
                db.close()

        application.dependency_overrides[get_db] = _override_get_db
    else:
        application.state.session_factory = SessionLocal

    _register_exception_handlers(application)

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    application.include_router(auth_router.router)
    application.include_router(medicines_router.router)
    application.include_router(batches_router.router)
    application.include_router(stock_router.router)
    application.include_router(suppliers_router.router)
    application.include_router(alerts_router.router)
    application.include_router(data_router.router)
    application.include_router(users_router.router)
    application.include_router(ui_router.router)

    @application.get("/health", tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> dict[str, object]:
        """Verify application and SQLite database health including WAL and FK pragmas."""
        db.execute(text("SELECT 1")).scalar_one()
        journal_mode = db.execute(text("PRAGMA journal_mode")).scalar_one()
        foreign_keys = db.execute(text("PRAGMA foreign_keys")).scalar_one()
        return {
            "status": "ok",
            "app": runtime_settings.app_name,
            "version": runtime_settings.app_version,
            "database": "ok",
            "journal_mode": str(journal_mode).lower(),
            "foreign_keys": bool(foreign_keys),
        }

    return application


app = create_app()
