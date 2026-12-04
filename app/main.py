"""FastAPI application factory and core health routes."""

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.database import SessionLocal, create_db_engine, get_db

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def create_app(database_url: str | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    application = FastAPI(
        title=settings.app_title,
        version=settings.app_version,
        debug=settings.debug,
        telemetry={"tracing": False, "metrics": False, "logs": False},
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

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/health", tags=["system"])
    def health_check(db: Session = Depends(get_db)) -> dict[str, object]:
        """Verify application and SQLite database health including WAL and FK pragmas."""
        db.execute(text("SELECT 1")).scalar_one()
        journal_mode = db.execute(text("PRAGMA journal_mode")).scalar_one()
        foreign_keys = db.execute(text("PRAGMA foreign_keys")).scalar_one()
        return {
            "status": "ok",
            "app": settings.app_name,
            "version": settings.app_version,
            "database": "ok",
            "journal_mode": str(journal_mode).lower(),
            "foreign_keys": bool(foreign_keys),
        }

    return application


app = create_app()
