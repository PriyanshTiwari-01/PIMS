"""Application configuration loaded from environment variables or .env."""

from functools import lru_cache

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.security import is_insecure_secret_key, is_obvious_default_password


class Settings(BaseSettings):
    """Runtime settings for the PIMS FastAPI application."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PIMS"
    app_title: str = "Pharmacy Inventory Management System"
    app_version: str = "2.0.0"
    debug: bool = False

    database_url: str = "sqlite:///./pims.db"

    secret_key: str = ""
    session_cookie_name: str = "pims_session"
    session_max_age_seconds: int = 8 * 60 * 60
    cookie_secure: bool = False

    initial_admin_username: str = "admin"
    initial_admin_password: str = Field(
        default="",
        validation_alias=AliasChoices(
            "INITIAL_ADMIN_PASSWORD", "PIMS_SEED_ADMIN_PASSWORD"
        ),
    )
    initial_pharmacist_username: str = "pharmacist"
    initial_pharmacist_password: str = Field(
        default="",
        validation_alias=AliasChoices(
            "INITIAL_PHARMACIST_PASSWORD", "PIMS_SEED_PHARMACIST_PASSWORD"
        ),
    )

    default_reorder_level: int = 10
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 300


def validate_startup_security(runtime_settings: Settings) -> None:
    """Refuse insecure session secrets or obvious default initial passwords."""
    if is_insecure_secret_key(runtime_settings.secret_key):
        raise RuntimeError(
            "Refusing to start: SECRET_KEY must be set in .env or environment "
            "to a random string of at least 16 characters (not a placeholder/default)."
        )
    if runtime_settings.initial_admin_password and is_obvious_default_password(
        runtime_settings.initial_admin_password
    ):
        raise RuntimeError(
            "Refusing to start: INITIAL_ADMIN_PASSWORD is set to an obvious "
            "default or placeholder. Set a strong password in .env."
        )
    if runtime_settings.initial_pharmacist_password and is_obvious_default_password(
        runtime_settings.initial_pharmacist_password
    ):
        raise RuntimeError(
            "Refusing to start: INITIAL_PHARMACIST_PASSWORD is set to an obvious "
            "default or placeholder. Set a strong password in .env."
        )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
