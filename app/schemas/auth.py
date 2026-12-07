"""Authentication and user management schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

UserRole = Literal["admin", "pharmacist"]


class LoginRequest(BaseModel):
    """Payload for user login."""

    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)

    @field_validator("username")
    @classmethod
    def strip_username(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Username must not be blank.")
        return cleaned


class ChangePasswordRequest(BaseModel):
    """Payload for changing the current user's password."""

    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


class UserCreateRequest(BaseModel):
    """Admin payload for creating a new user account."""

    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9._-]+$")
    full_name: str = Field(default="", max_length=120)
    password: str = Field(min_length=8, max_length=256)
    role: UserRole = "pharmacist"
    must_reset_password: bool = True

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str) -> str:
        return value.strip()


class UserUpdateRequest(BaseModel):
    """Admin payload for updating an existing user account."""

    full_name: str | None = Field(default=None, max_length=120)
    role: UserRole | None = None
    is_active: bool | None = None
    must_reset_password: bool | None = None

    @field_validator("full_name")
    @classmethod
    def strip_full_name(cls, value: str | None) -> str | None:
        return value.strip() if value is not None else None


class UserResponse(BaseModel):
    """Public representation of a user account (never exposes password_hash)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    full_name: str
    role: str
    is_active: bool
    must_reset_password: bool
    created_at: datetime


class LoginResponse(BaseModel):
    """Response returned after a successful login."""

    user: UserResponse
    message: str = "Login successful"


class MessageResponse(BaseModel):
    """Generic status message response."""

    detail: str
