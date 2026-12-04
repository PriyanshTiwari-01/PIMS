"""Application configuration loaded from environment variables or .env."""

from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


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

    secret_key: str = "change-me-in-production-use-a-long-random-string"
    session_cookie_name: str = "pims_session"
    session_max_age_seconds: int = 8 * 60 * 60
    cookie_secure: bool = False

    default_reorder_level: int = 10
    login_rate_limit_attempts: int = 5
    login_rate_limit_window_seconds: int = 300


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
