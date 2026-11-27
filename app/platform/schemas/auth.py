"""
Pydantic v2 schemas for authentication.
"""

from __future__ import annotations

import re
from typing import Optional

from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

from app.platform.services import email_check


# ── Validators ────────────────────────────────────────────────────────────────

# Sign-up names: upper- and lower-case letters, numbers and spaces, with at least one letter (client feedback, Nov 2026).
# A hyphen is allowed between two parts (Mary-Jane, Smith-Jones), as on the IRS name line. Apostrophes aren't (IRS e-file).
# Was: first name letters and numbers, last name letters only, no spaces.
_NAME_RE = re.compile(r"^[A-Za-z0-9]+(?:[ -][A-Za-z0-9]+)*$")


def clean_name(v: str | None, label: str, required: bool) -> str | None:
    """Trim, fold runs of spaces into one, and check the characters."""
    v = " ".join((v or "").split())
    if not v:
        if required:
            raise ValueError(f"Enter your {label.lower()}.")
        return None
    if not _NAME_RE.match(v):
        raise ValueError(f"{label} can only have letters, numbers, spaces and hyphens (no apostrophes or other symbols).")
    if not re.search(r"[A-Za-z]", v):
        raise ValueError(f"{label} must have at least one letter.")
    return v


_PHONE_CHARS = re.compile(r"^\+?[0-9 ().\-]+$")


def clean_phone(v: str | None, required: bool) -> str | None:
    """One phone rule for every form (FIX-16): digits with optional + and separators ( ) . - and spaces,
    7 to 15 digits in all (the international E.164 limit). Returns the number with spaces folded."""
    v = " ".join((v or "").split())
    if not v:
        if required:
            raise ValueError("Please enter a phone number.")
        return None
    digits = sum(ch.isdigit() for ch in v)
    if not _PHONE_CHARS.match(v) or not 7 <= digits <= 15:
        raise ValueError("Please enter a valid phone number (7 to 15 digits, with the country code).")
    return v


def validate_password_strength(v: str) -> str:
    errors = []
    if len(v) < 8:
        errors.append("at least 8 characters")
    if not re.search(r"[A-Z]", v):
        errors.append("one uppercase letter")
    if not re.search(r"[a-z]", v):
        errors.append("one lowercase letter")
    if not re.search(r"\d", v):
        errors.append("one number")
    if not re.search(r"[\W_]", v):
        errors.append("one special character")
    if errors:
        raise ValueError(f"Password must contain: {', '.join(errors)}")
    return v


# ── Register ──────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    first_name: str = Field(min_length=1, max_length=15)
    last_name: Optional[str] = Field(default=None, max_length=15)
    email: EmailStr
    phone: Optional[str] = Field(default=None, pattern=r"^\+\d{1,3}\d{10}$")
    password: str = Field(min_length=8)
    password_confirmation: str

    @field_validator("first_name")
    @classmethod
    def validate_first_name(cls, v: str) -> str:
        return clean_name(v, "First name", required=True)

    @field_validator("last_name")
    @classmethod
    def validate_last_name(cls, v: Optional[str]) -> Optional[str]:
        return clean_name(v, "Last name", required=False)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        # Misspelt domains (gmil.com), dummy/throwaway domains and odd characters are refused (client feedback, Nov 2026)
        if (why := email_check.problem(v)):
            raise ValueError(why)
        return v.strip().lower()  # Ravi@Gmail.com is saved and signs in as ravi@gmail.com

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def passwords_match(self) -> "RegisterRequest":
        if self.password != self.password_confirmation:
            raise ValueError("Passwords do not match")
        return self


# ── Login ─────────────────────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: EmailStr
    password: str


# ── Forgot / Reset password ───────────────────────────────────────────────────

class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8)
    confirm_password: str

    @field_validator("new_password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode="after")
    def passwords_match(self) -> "ResetPasswordRequest":
        if self.new_password != self.confirm_password:
            raise ValueError("Passwords do not match")
        return self


# ── Email verification ────────────────────────────────────────────────────────

class VerifyEmailRequest(BaseModel):
    token: str


class ResendVerificationRequest(BaseModel):
    email: EmailStr


# ── Responses ─────────────────────────────────────────────────────────────────

class AuthTokenResponse(BaseModel):
    account_type: str
    access_token: str
    token_type: str = "bearer"


class MeResponse(BaseModel):
    account_id: str
    account_number: str
    email: str
    account_type: str
    is_verified: bool

    model_config = {"from_attributes": True}


class GenericResponse(BaseModel):
    message: str


class UserOut(BaseModel):
    id: str
    email: str
    first_name: str
    last_name: Optional[str]
    phone: str
    role: str
    is_active: bool
    model_config = {"from_attributes": True}
