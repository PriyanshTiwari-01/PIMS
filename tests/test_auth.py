"""Tests for Phase 4 authentication, session cookies, RBAC, and login rate limiting."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.security import (
    LoginRateLimiter,
    create_session_token,
    hash_password,
    needs_rehash,
    verify_password,
    verify_session_token,
)
from app.models import AuditLog, User


def test_password_hashing_and_verification() -> None:
    """Argon2 password hashing verifies matching secrets and rejects mismatches or corrupt hashes."""
    hashed = hash_password("SecurePharma#2026")
    assert hashed.startswith("$argon2")
    assert verify_password(hashed, "SecurePharma#2026") is True
    assert verify_password(hashed, "wrong-password") is False
    assert verify_password(hashed, "") is False
    assert verify_password("not-a-valid-hash", "anything") is False
    assert needs_rehash(hashed) is False
    assert needs_rehash("corrupt") is False


def test_session_token_signing_tamper_and_expiry() -> None:
    """Signed session tokens validate cleanly and reject tampered or expired payloads."""
    secret = "test-secret-key-for-unit-tests"
    token = create_session_token(user_id=42, role="admin", secret_key=secret)

    payload = verify_session_token(token, secret_key=secret, max_age_seconds=3600)
    assert payload is not None
    assert payload["uid"] == 42
    assert payload["role"] == "admin"

    assert verify_session_token(token, secret_key="wrong-secret", max_age_seconds=3600) is None
    assert verify_session_token(token + "tamper", secret_key=secret, max_age_seconds=3600) is None
    assert verify_session_token("", secret_key=secret, max_age_seconds=3600) is None
    assert verify_session_token(token, secret_key=secret, max_age_seconds=-1) is None


def test_login_sets_httponly_cookie_and_me_logout_flow(
    client, db_session: Session, admin_user: User
) -> None:
    """Successful login sets an httpOnly signed cookie, /me returns user, logout clears it."""
    resp = client.post(
        "/api/auth/login",
        json={"username": "  admin  ", "password": "AdminPass!123"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["user"]["username"] == "admin"
    assert body["user"]["role"] == "admin"
    assert "password_hash" not in body["user"]

    set_cookie_header = resp.headers.get("set-cookie", "")
    assert "pims_session=" in set_cookie_header
    assert "HttpOnly" in set_cookie_header

    me_resp = client.get("/api/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "admin"

    logout_resp = client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    assert logout_resp.json()["detail"] == "Logged out"

    me_after = client.get("/api/auth/me")
    assert me_after.status_code == 401

    actions = list(
        db_session.scalars(select(AuditLog.action).order_by(AuditLog.id.asc())).all()
    )
    assert actions == ["auth.login", "auth.logout"]


def test_login_rejects_invalid_credentials_and_inactive_user(
    client, db_session: Session
) -> None:
    """Wrong passwords return 401 and deactivated accounts return 403."""
    inactive = User(
        username="locked",
        full_name="Locked User",
        password_hash=hash_password("ValidPass!123"),
        role="pharmacist",
        is_active=False,
    )
    db_session.add(inactive)
    db_session.commit()

    bad_resp = client.post(
        "/api/auth/login",
        json={"username": "nonexistent", "password": "ValidPass!123"},
    )
    assert bad_resp.status_code == 401

    inactive_resp = client.post(
        "/api/auth/login",
        json={"username": "locked", "password": "ValidPass!123"},
    )
    assert inactive_resp.status_code == 403
    assert "deactivated" in inactive_resp.json()["detail"].lower()


def test_login_rate_limiter_blocks_and_recovers_with_window() -> None:
    """Sliding-window rate limiter blocks after max_attempts and resets after window."""
    now = [1000.0]
    limiter = LoginRateLimiter(max_attempts=3, window_seconds=60, clock=lambda: now[0])

    for _ in range(2):
        limited, retry = limiter.record_failure("127.0.0.1:admin")
        assert limited is False
        assert retry == 0

    limited, retry = limiter.record_failure("127.0.0.1:admin")
    assert limited is True
    assert retry == 60

    # Other keys remain unaffected
    assert limiter.is_limited("127.0.0.1:pharmacist") == (False, 0)

    # Advance 30s: still limited with ~30s remaining
    now[0] += 30.0
    limited, retry = limiter.is_limited("127.0.0.1:admin")
    assert limited is True
    assert retry == 30

    # Advance past full window: unblocked
    now[0] += 31.0
    assert limiter.is_limited("127.0.0.1:admin") == (False, 0)


def test_login_endpoint_rate_limiting_and_reset_on_success(
    client, admin_user: User, pharmacist_user: User
) -> None:
    """Five failed attempts trigger 429 with Retry-After; successful login resets counter."""
    settings = Settings()
    for _ in range(settings.login_rate_limit_attempts):
        resp = client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "WrongPassword"},
        )
        assert resp.status_code == 401

    # Even the correct password is blocked while rate-limited
    blocked = client.post(
        "/api/auth/login",
        json={"username": admin_user.username, "password": "AdminPass!123"},
    )
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1

    # A different user can still authenticate normally
    other = client.post(
        "/api/auth/login",
        json={"username": pharmacist_user.username, "password": "PharmPass!123"},
    )
    assert other.status_code == 200

    # Clear limiter and verify failed attempts reset after a successful login
    client.app.state.rate_limiter.clear_all()
    for _ in range(settings.login_rate_limit_attempts - 1):
        resp = client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "WrongPassword"},
        )
        assert resp.status_code == 401

    ok = client.post(
        "/api/auth/login",
        json={"username": admin_user.username, "password": "AdminPass!123"},
    )
    assert ok.status_code == 200

    # Failure counter should have been reset so one failure does not trigger 429
    after_reset_fail = client.post(
        "/api/auth/login",
        json={"username": admin_user.username, "password": "WrongPassword"},
    )
    assert after_reset_fail.status_code == 401


def test_change_password_clears_must_reset_flag(
    client, db_session: Session
) -> None:
    """Changing password verifies old password, updates hash, and clears must_reset_password."""
    user = User(
        username="temp_user",
        full_name="Temp User",
        password_hash=hash_password("InitialPass!1"),
        role="pharmacist",
        must_reset_password=True,
    )
    db_session.add(user)
    db_session.commit()

    login_resp = client.post(
        "/api/auth/login",
        json={"username": "temp_user", "password": "InitialPass!1"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["user"]["must_reset_password"] is True

    wrong_curr = client.post(
        "/api/auth/change-password",
        json={"current_password": "WrongOldPass", "new_password": "NewStrongPass!2"},
    )
    assert wrong_curr.status_code == 401

    same_pwd = client.post(
        "/api/auth/change-password",
        json={"current_password": "InitialPass!1", "new_password": "InitialPass!1"},
    )
    assert same_pwd.status_code == 400

    changed = client.post(
        "/api/auth/change-password",
        json={"current_password": "InitialPass!1", "new_password": "NewStrongPass!2"},
    )
    assert changed.status_code == 200
    assert changed.json()["must_reset_password"] is False

    # Old password fails, new password succeeds
    client.post("/api/auth/logout")
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "temp_user", "password": "InitialPass!1"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login",
            json={"username": "temp_user", "password": "NewStrongPass!2"},
        ).status_code
        == 200
    )


def test_role_based_access_and_user_management(
    client, db_session: Session, admin_user: User, pharmacist_user: User
) -> None:
    """Admin-only user routes reject unauthenticated (401) and pharmacist (403) callers."""
    assert client.get("/api/users").status_code == 401

    # Login as pharmacist -> 403
    assert (
        client.post(
            "/api/auth/login",
            json={"username": pharmacist_user.username, "password": "PharmPass!123"},
        ).status_code
        == 200
    )
    assert client.get("/api/users").status_code == 403
    assert (
        client.post(
            "/api/users",
            json={
                "username": "newpharm",
                "full_name": "New Pharm",
                "password": "Password!123",
                "role": "pharmacist",
            },
        ).status_code
        == 403
    )

    # Login as admin -> full user management
    assert (
        client.post(
            "/api/auth/login",
            json={"username": admin_user.username, "password": "AdminPass!123"},
        ).status_code
        == 200
    )
    list_resp = client.get("/api/users")
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 2

    create_resp = client.post(
        "/api/users",
        json={
            "username": "junior_pharm",
            "full_name": "Junior Pharmacist",
            "password": "JuniorPass!123",
            "role": "pharmacist",
        },
    )
    assert create_resp.status_code == 201
    new_user_id = create_resp.json()["id"]

    # Duplicate username rejected (case-insensitive)
    dup_resp = client.post(
        "/api/users",
        json={
            "username": "JUNIOR_PHARM",
            "full_name": "Duplicate",
            "password": "JuniorPass!123",
            "role": "pharmacist",
        },
    )
    assert dup_resp.status_code == 409

    # Cannot deactivate self or demote last admin
    self_deact = client.patch(
        f"/api/users/{admin_user.id}", json={"is_active": False}
    )
    assert self_deact.status_code == 400

    demote_last_admin = client.patch(
        f"/api/users/{admin_user.id}", json={"role": "pharmacist"}
    )
    assert demote_last_admin.status_code == 400

    # Deactivating junior_pharm invalidates their active session immediately
    patch_resp = client.patch(
        f"/api/users/{new_user_id}", json={"is_active": False}
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["is_active"] is False

    # Forged/valid session cookie for deactivated user fails /api/auth/me
    token = create_session_token(
        user_id=new_user_id,
        role="pharmacist",
        secret_key=Settings().secret_key,
    )
    client.cookies.set(Settings().session_cookie_name, token)
    assert client.get("/api/auth/me").status_code == 401


def test_auth_edge_cases_and_admin_user_updates(
    client, db_session: Session, admin_user: User, monkeypatch
) -> None:
    """Cover invalid tokens, disabled rate limiter, unauthenticated logout, rehash, and user updates."""
    from itsdangerous import URLSafeTimedSerializer

    from app.services import auth_service

    # Token missing integer 'uid' is rejected
    serializer = URLSafeTimedSerializer(secret_key=Settings().secret_key, salt="pims.session.v1")
    bad_payload_token = serializer.dumps({"role": "admin"})
    assert verify_session_token(bad_payload_token, Settings().secret_key, 3600) is None

    # Tampered cookie on /api/auth/me returns 401
    client.cookies.set(Settings().session_cookie_name, "tampered-token-value")
    assert client.get("/api/auth/me").status_code == 401
    client.cookies.clear()

    # Unauthenticated logout succeeds cleanly without writing audit log
    unauth_logout = client.post("/api/auth/logout")
    assert unauth_logout.status_code == 200
    assert db_session.scalar(select(AuditLog)) is None

    # Rate limiter with max_attempts <= 0 never limits
    disabled_limiter = LoginRateLimiter(max_attempts=0, window_seconds=60)
    assert disabled_limiter.is_limited("127.0.0.1:admin") == (False, 0)
    assert disabled_limiter.record_failure("127.0.0.1:admin") == (False, 0)

    # Blank username in login schema fails with 422
    blank_login = client.post(
        "/api/auth/login",
        json={"username": "   ", "password": "AdminPass!123"},
    )
    assert blank_login.status_code == 422

    # Trigger needs_rehash during login
    monkeypatch.setattr(auth_service, "needs_rehash", lambda _h: True)
    login_resp = client.post(
        "/api/auth/login",
        json={"username": admin_user.username, "password": "AdminPass!123"},
    )
    assert login_resp.status_code == 200

    # Updating nonexistent user returns 404
    assert (
        client.patch(
            "/api/users/99999",
            json={"full_name": "Nobody"},
        ).status_code
        == 404
    )

    # Create a second admin, update fields, then demote the first admin safely
    second_admin = client.post(
        "/api/users",
        json={
            "username": "admin2",
            "full_name": "Second Admin",
            "password": "AdminTwo!123",
            "role": "admin",
            "must_reset_password": False,
        },
    )
    assert second_admin.status_code == 201
    second_id = second_admin.json()["id"]

    updated = client.patch(
        f"/api/users/{second_id}",
        json={"full_name": "  Updated Admin  ", "must_reset_password": True},
    )
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Updated Admin"
    assert updated.json()["must_reset_password"] is True

    # Now demoting admin_user is permitted because another active admin exists
    demote_ok = client.patch(
        f"/api/users/{admin_user.id}",
        json={"role": "pharmacist"},
    )
    assert demote_ok.status_code == 200
    assert demote_ok.json()["role"] == "pharmacist"


def test_cookie_secure_flag_configurable_via_settings(
    tmp_path: Path, db_engine, db_session: Session, admin_user: User
) -> None:
    """Session cookie Secure flag defaults to False and turns on when COOKIE_SECURE=true."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.database import get_db
    from app.main import create_app

    db_url = f"sqlite:///{(tmp_path / 'secure_cookie.db').as_posix()}"
    secure_settings = Settings(
        _env_file=None,
        secret_key="test-only-session-signing-secret-key-at-least-32-chars",
        cookie_secure=True,
    )
    app = create_app(database_url=db_url, app_settings=secure_settings)
    session_local = sessionmaker(
        bind=db_engine, autocommit=False, autoflush=False, expire_on_commit=False
    )

    def _override():
        db = session_local()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app) as secure_client:
            login_resp = secure_client.post(
                "/api/auth/login",
                json={"username": admin_user.username, "password": "AdminPass!123"},
            )
            assert login_resp.status_code == 200
            set_cookie = login_resp.headers.get("set-cookie", "")
            assert "HttpOnly" in set_cookie
            assert "Secure" in set_cookie

            logout_resp = secure_client.post("/api/auth/logout")
            assert logout_resp.status_code == 200
            assert "Secure" in logout_resp.headers.get("set-cookie", "")
    finally:
        app.state.engine.dispose()


def test_admin_with_obvious_default_password_is_flagged_and_blocked_until_reset(
    tmp_path: Path,
) -> None:
    """Startup check flags admin with obvious default password and API blocks operational routes until changed."""
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker

    from app.database import Base, create_db_engine
    from app.main import create_app

    db_url = f"sqlite:///{(tmp_path / 'default_admin_pw.db').as_posix()}"
    eng = create_db_engine(db_url)
    Base.metadata.create_all(bind=eng)
    session_local = sessionmaker(
        bind=eng, autocommit=False, autoflush=False, expire_on_commit=False
    )
    with session_local() as db:
        db.add(
            User(
                username="admin",
                full_name="Legacy Admin",
                password_hash=hash_password("admin123"),
                role="admin",
                is_active=True,
                must_reset_password=False,
            )
        )
        db.commit()
    eng.dispose()

    app = create_app(
        database_url=db_url,
        app_settings=Settings(
            _env_file=None,
            secret_key="test-only-session-signing-secret-key-at-least-32-chars",
        ),
    )
    try:
        with TestClient(app) as c:
            # Startup lifespan should have flagged must_reset_password=True
            login_resp = c.post(
                "/api/auth/login",
                json={"username": "admin", "password": "admin123"},
            )
            assert login_resp.status_code == 200
            assert login_resp.json()["user"]["must_reset_password"] is True

            # Operational endpoints must be blocked until password is changed
            meds_resp = c.get("/api/medicines")
            assert meds_resp.status_code == 403
            assert "Password change required" in meds_resp.json()["detail"]

            # Changing to another obvious default must be rejected
            weak_change = c.post(
                "/api/auth/change-password",
                json={"current_password": "admin123", "new_password": "password123"},
            )
            assert weak_change.status_code == 400

            # Changing to a strong password clears must_reset_password and unlocks API
            good_change = c.post(
                "/api/auth/change-password",
                json={"current_password": "admin123", "new_password": "StrongAdmin!2026"},
            )
            assert good_change.status_code == 200
            assert good_change.json()["must_reset_password"] is False

            assert c.get("/api/medicines").status_code == 200
    finally:
        app.state.engine.dispose()
