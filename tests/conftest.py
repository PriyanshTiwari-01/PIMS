"""Shared pytest fixtures for PIMS tests."""

from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import models  # noqa: F401
from app.database import Base, create_db_engine, get_db
from app.main import create_app


@pytest.fixture()
def tmp_db_url(tmp_path: Path) -> str:
    """Return a file-backed SQLite URL inside pytest's temporary directory."""
    db_file = tmp_path / "test_pims.db"
    return f"sqlite:///{db_file.as_posix()}"


@pytest.fixture()
def db_engine(tmp_db_url: str) -> Generator[Engine, None, None]:
    """Create a fresh SQLite engine with schema created and dispose after test."""
    eng = create_db_engine(tmp_db_url)
    Base.metadata.create_all(bind=eng)
    try:
        yield eng
    finally:
        eng.dispose()


@pytest.fixture()
def db_session(db_engine: Engine) -> Generator[Session, None, None]:
    """Yield a SQLAlchemy session bound to the test engine."""
    testing_session_local = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    session = testing_session_local()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(tmp_db_url: str, db_engine: Engine) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient wired to the isolated test SQLite database."""
    application = create_app(database_url=tmp_db_url)
    testing_session_local = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )

    def _override_get_db() -> Generator[Session, None, None]:
        db = testing_session_local()
        try:
            yield db
        finally:
            db.close()

    application.dependency_overrides[get_db] = _override_get_db
    with TestClient(application) as test_client:
        yield test_client
    application.state.engine.dispose()
