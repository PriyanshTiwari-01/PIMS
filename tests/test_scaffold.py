"""Scaffold tests verifying config, SQLite PRAGMAs, and /health endpoint."""

from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app import database
from app.config import Settings, get_settings
from app.main import create_app


def test_settings_defaults() -> None:
    """Default settings reflect SQLite database, secure defaults, and v2.0.0 metadata."""
    s = Settings(_env_file=None)
    assert s.app_name == "PIMS"
    assert s.app_version == "2.0.0"
    assert s.database_url.startswith("sqlite:///")
    assert s.cookie_secure is False
    assert s.default_reorder_level == 10
    assert get_settings().app_name == "PIMS"


def test_settings_load_from_dotenv_and_startup_security_guards(
    tmp_path: Path, monkeypatch
) -> None:
    """App loads credentials from .env and refuses insecure secrets or obvious default admin passwords."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "SECRET_KEY=env-loaded-random-signing-secret-key-987654",
                "COOKIE_SECURE=true",
                "INITIAL_ADMIN_USERNAME=chief_admin",
                "INITIAL_ADMIN_PASSWORD=EnvStrong!AdminPass2026",
            ]
        ),
        encoding="utf-8",
    )
    for var in (
        "SECRET_KEY",
        "COOKIE_SECURE",
        "INITIAL_ADMIN_USERNAME",
        "INITIAL_ADMIN_PASSWORD",
    ):
        monkeypatch.delenv(var, raising=False)

    loaded = Settings(_env_file=env_file)
    assert loaded.secret_key == "env-loaded-random-signing-secret-key-987654"
    assert loaded.cookie_secure is True
    assert loaded.initial_admin_username == "chief_admin"
    assert loaded.initial_admin_password == "EnvStrong!AdminPass2026"

    for bad_secret in ("", "short", "change-me-in-production-use-a-long-random-string", "replace-with-a-long-random-secret-key"):
        with pytest.raises(RuntimeError, match="SECRET_KEY"):
            create_app(
                database_url=f"sqlite:///{(tmp_path / 'bad_secret.db').as_posix()}",
                app_settings=Settings(_env_file=None, secret_key=bad_secret),
            )

    for bad_admin_pw in ("admin123", "admin", "password", "changeme", "replace-with-strong-admin-password"):
        with pytest.raises(RuntimeError, match="INITIAL_ADMIN_PASSWORD"):
            create_app(
                database_url=f"sqlite:///{(tmp_path / 'bad_pw.db').as_posix()}",
                app_settings=Settings(
                    _env_file=None,
                    secret_key="valid-long-random-test-secret-key-123456",
                    initial_admin_password=bad_admin_pw,
                ),
            )


def test_sqlite_pragmas_enabled(db_session: Session) -> None:
    """SQLite connections must enable WAL journal mode and foreign_keys."""
    journal_mode = db_session.execute(text("PRAGMA journal_mode")).scalar_one()
    foreign_keys = db_session.execute(text("PRAGMA foreign_keys")).scalar_one()
    busy_timeout = db_session.execute(text("PRAGMA busy_timeout")).scalar_one()

    assert str(journal_mode).lower() == "wal"
    assert foreign_keys == 1
    assert busy_timeout == 5000


def test_foreign_key_enforcement(db_engine: Engine) -> None:
    """SQLite must reject invalid foreign key references when foreign_keys=ON."""
    with db_engine.begin() as conn:
        conn.execute(text("CREATE TABLE parent_test (id INTEGER PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE child_test ("
                "id INTEGER PRIMARY KEY, "
                "parent_id INTEGER NOT NULL REFERENCES parent_test(id)"
                ")"
            )
        )

    try:
        with db_engine.begin() as conn:
            conn.execute(text("INSERT INTO child_test (id, parent_id) VALUES (1, 999)"))
        raised = False
    except IntegrityError:
        raised = True

    assert raised is True


def test_health_endpoint_returns_ok_and_wal(client) -> None:
    """GET /health returns 200 with ok status, WAL mode, and foreign_keys enabled."""
    resp = client.get("/health")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload == {
        "status": "ok",
        "app": "PIMS",
        "version": "2.0.0",
        "database": "ok",
        "journal_mode": "wal",
        "foreign_keys": True,
    }


def test_create_app_with_custom_db_without_override(tmp_db_url: str) -> None:
    """create_app(database_url=...) serves /health directly without dependency overrides."""
    from fastapi.testclient import TestClient

    app = create_app(database_url=tmp_db_url)
    with TestClient(app) as c:
        resp = c.get("/health")
        assert resp.status_code == 200
        assert resp.json()["journal_mode"] == "wal"
    app.state.engine.dispose()


def test_get_db_generator_closes_session(db_engine: Engine, monkeypatch) -> None:
    """get_db yields an active SQLAlchemy Session and closes it on teardown."""
    testing_session_local = sessionmaker(
        bind=db_engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    monkeypatch.setattr(database, "SessionLocal", testing_session_local)

    gen = database.get_db()
    session = next(gen)
    assert isinstance(session, Session)
    assert session.execute(text("SELECT 1")).scalar_one() == 1
    gen.close()


def test_in_memory_sqlite_engine_and_dependency_fallbacks(monkeypatch) -> None:
    """In-memory SQLite uses StaticPool and dependency helpers handle missing state."""
    from types import SimpleNamespace

    from fastapi import FastAPI

    from app import seed
    from app.core.security import LoginRateLimiter
    from app.dependencies import get_client_ip, get_rate_limiter

    mem_engine = database.create_db_engine("sqlite:///:memory:")
    try:
        with mem_engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        mem_engine.dispose()

    fake_app = FastAPI()
    fake_request = SimpleNamespace(app=fake_app, client=None)
    assert get_client_ip(fake_request) == "unknown"  # type: ignore[arg-type]
    limiter = get_rate_limiter(fake_request)  # type: ignore[arg-type]
    assert isinstance(limiter, LoginRateLimiter)
    assert fake_app.state.rate_limiter is limiter

    # Test seed.main() CLI entrypoint against an isolated in-memory engine
    eng = database.create_db_engine("sqlite:///:memory:")
    database.Base.metadata.create_all(bind=eng)
    session_factory = sessionmaker(
        bind=eng, autocommit=False, autoflush=False, expire_on_commit=False
    )
    monkeypatch.setattr(seed, "SessionLocal", session_factory)
    seed.main()
    eng.dispose()
