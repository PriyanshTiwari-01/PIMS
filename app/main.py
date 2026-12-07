"""FastAPI application factory and core health routes."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings, validate_startup_security
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    InactiveUserError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitExceededError,
    ValidationDomainError,
)
from app.core.security import LoginRateLimiter, matches_obvious_default_password
from app.database import SessionLocal, create_db_engine, engine, get_db
from app.models import AuditLog, User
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


def _wants_html_error(request: Request) -> bool:
    path = request.url.path
    if path.startswith("/api/") or path == "/health":
        return False
    accept = request.headers.get("accept", "").lower()
    if "application/json" in accept and "text/html" not in accept:
        return False
    return True


def _render_html_error(
    request: Request,
    *,
    status_code: int,
    title: str,
    message: str,
):
    return ui_router.templates.TemplateResponse(
        request,
        "error.html",
        {
            "status_code": status_code,
            "title": title,
            "message": message,
            "app_version": request.app.state.settings.app_version,
        },
        status_code=status_code,
    )


def _register_exception_handlers(application: FastAPI) -> None:
    @application.exception_handler(StarletteHTTPException)
    async def _http_exception(request: Request, exc: StarletteHTTPException):
        if _wants_html_error(request):
            titles = {
                400: "Bad Request",
                403: "Access Denied",
                404: "Page Not Found",
                405: "Method Not Allowed",
            }
            defaults = {
                404: "The requested page or record could not be found.",
                403: "You do not have permission to access this page.",
                405: "This action is not supported on this route.",
            }
            detail = exc.detail if isinstance(exc.detail, str) and exc.detail != "Not Found" else defaults.get(exc.status_code, str(exc.detail))
            return _render_html_error(
                request,
                status_code=exc.status_code,
                title=titles.get(exc.status_code, f"HTTP {exc.status_code}"),
                message=detail,
            )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail},
            headers=getattr(exc, "headers", None),
        )

    @application.exception_handler(AuthenticationError)
    async def _auth_error(_request: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=401, content={"detail": str(exc)})

    @application.exception_handler(InactiveUserError)
    async def _inactive_error(_request: Request, exc: InactiveUserError) -> JSONResponse:
        return JSONResponse(status_code=403, content={"detail": str(exc)})

    @application.exception_handler(PermissionDeniedError)
    async def _perm_error(request: Request, exc: PermissionDeniedError):
        if _wants_html_error(request):
            return _render_html_error(
                request, status_code=403, title="Access Denied", message=str(exc)
            )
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
    async def _not_found_error(request: Request, exc: NotFoundError):
        if _wants_html_error(request):
            return _render_html_error(
                request, status_code=404, title="Record Not Found", message=str(exc)
            )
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

    @application.exception_handler(ui_router.UiPasswordResetRequiredError)
    async def _ui_password_reset_required(
        request: Request, _exc: ui_router.UiPasswordResetRequiredError
    ):
        return ui_router.build_force_password_redirect_response(request)


def _enforce_admin_default_password_reset(application: FastAPI) -> None:
    """Force password reset on startup if any active admin uses an obvious default password."""
    session_factory = getattr(application.state, "session_factory", None)
    db_engine = getattr(application.state, "engine", None)
    if session_factory is None or db_engine is None:
        return
    if not inspect(db_engine).has_table("users"):
        return

    with session_factory() as db:
        admins = list(
            db.scalars(
                select(User).where(
                    User.role == "admin",
                    User.is_active.is_(True),
                    User.must_reset_password.is_(False),
                )
            ).all()
        )
        flagged_any = False
        for admin in admins:
            if matches_obvious_default_password(admin.password_hash):
                admin.must_reset_password = True
                db.add(
                    AuditLog(
                        user_id=admin.id,
                        action="auth.default_password_reset_forced",
                        entity_type="user",
                        entity_id=str(admin.id),
                        details='{"reason": "obvious_default_password_detected_at_startup"}',
                    )
                )
                flagged_any = True
        if flagged_any:
            db.commit()


@asynccontextmanager
async def _lifespan(application: FastAPI):
    _enforce_admin_default_password_reset(application)
    yield


def create_app(
    database_url: str | None = None,
    *,
    app_settings: Settings | None = None,
) -> FastAPI:
    """Build and configure the FastAPI application."""
    runtime_settings = app_settings or get_settings()
    validate_startup_security(runtime_settings)

    application = FastAPI(
        title=runtime_settings.app_title,
        version=runtime_settings.app_version,
        debug=runtime_settings.debug,
        telemetry={"tracing": False, "metrics": False, "logs": False},
        lifespan=_lifespan,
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
        application.state.engine = engine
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
