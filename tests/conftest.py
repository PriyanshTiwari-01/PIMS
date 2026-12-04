"""Shared pytest fixtures for PIMS tests."""

from pathlib import Path
from typing import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app import models  # noqa: F401
from app.core.security import hash_password
from app.database import Base, create_db_engine, get_db
from app.main import create_app
from app.models import User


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


@pytest.fixture()
def admin_user(db_session: Session) -> User:
    """Create and persist an active admin user."""
    user = User(
        username="admin",
        full_name="Pharmacy Admin",
        password_hash=hash_password("AdminPass!123"),
        role="admin",
        is_active=True,
        must_reset_password=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def pharmacist_user(db_session: Session) -> User:
    """Create and persist an active pharmacist user."""
    user = User(
        username="pharmacist",
        full_name="Staff Pharmacist",
        password_hash=hash_password("PharmPass!123"),
        role="pharmacist",
        is_active=True,
        must_reset_password=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def admin_client(client: TestClient, admin_user: User) -> TestClient:
    """Return a TestClient logged in as the admin user."""
    resp = client.post(
        "/api/auth/login",
        json={"username": admin_user.username, "password": "AdminPass!123"},
    )
    assert resp.status_code == 200
    return client


@pytest.fixture()
def pharmacist_client(client: TestClient, pharmacist_user: User) -> TestClient:
    """Return a TestClient logged in as the pharmacist user."""
    resp = client.post(
        "/api/auth/login",
        json={"username": pharmacist_user.username, "password": "PharmPass!123"},
    )
    assert resp.status_code == 200
    return client
