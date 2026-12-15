"""
SmartHire AI — Security Utilities

Handles:
- Password hashing and verification (bcrypt)
- JWT access token creation and decoding
- JWT refresh token creation
- Current user dependency injection
"""

from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import UUID

import structlog
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db

logger = structlog.get_logger(__name__)

# ── Password Hashing ──────────────────────────────────────────────────────────
_pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12)


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password using bcrypt (12 rounds)."""
    return _pwd_context.hash(plain_password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plain-text password against a bcrypt hash."""
    return _pwd_context.verify(plain_password, hashed_password)


# ── JWT Tokens ────────────────────────────────────────────────────────────────
def create_access_token(
    subject: str | UUID,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Create a short-lived JWT access token.

    Args:
        subject: The user's UUID (stored in 'sub' claim).
        expires_delta: Custom expiry override.

    Returns:
        Signed JWT string.
    """
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload = {
        "sub": str(subject),
        "type": "access",
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(
    subject: str | UUID,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Create a long-lived JWT refresh token.

    Args:
        subject: The user's UUID.
        expires_delta: Custom expiry override.

    Returns:
        Signed JWT string.
    """
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    payload = {
        "sub": str(subject),
        "type": "refresh",
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str, expected_type: str = "access") -> dict:
    """
    Decode and validate a JWT token.

    Args:
        token: The JWT string.
        expected_type: 'access' or 'refresh'.

    Returns:
        Decoded payload dict.

    Raises:
        HTTPException 401 if token is invalid, expired, or wrong type.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )

    try:
        payload = jwt.decode(
            token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
    except JWTError as e:
        logger.warning("JWT decode failed", error=str(e))
        raise credentials_exception

    token_type: str = payload.get("type", "")
    if token_type != expected_type:
        logger.warning(
            "JWT wrong type", expected=expected_type, received=token_type
        )
        raise credentials_exception

    user_id: str | None = payload.get("sub")
    if not user_id:
        raise credentials_exception

    return payload


# ── HTTP Bearer Dependency ────────────────────────────────────────────────────
_bearer_scheme = HTTPBearer(auto_error=True)


async def get_current_user_id(
    credentials: HTTPAuthorizationCredentials = Depends(_bearer_scheme),
) -> str:
    """
    FastAPI dependency — extract and validate Bearer token, return user_id string.

    Usage:
        @router.get("/protected")
        async def endpoint(user_id: str = Depends(get_current_user_id)):
            ...
    """
    token = credentials.credentials
    payload = decode_token(token, expected_type="access")
    return payload["sub"]


def is_user_developer(user) -> bool:
    """Return True if the user is a developer/super-admin owner with full admin control."""
    if getattr(user, "role", "user") == "developer":
        return True
    email = (getattr(user, "email", "") or "").strip().lower()
    return bool(email and email in settings.developer_email_set)


def is_user_admin(user) -> bool:
    """Return True if the user holds developer/admin privileges or matches ADMIN_EMAILS."""
    if is_user_developer(user) or getattr(user, "role", "user") == "admin":
        return True
    email = (getattr(user, "email", "") or "").strip().lower()
    return bool(email and email in settings.admin_email_set)


def get_effective_role(user) -> str:
    """Resolve effective role ('developer', 'admin', or 'user') including email allowlists."""
    if is_user_developer(user):
        return "developer"
    return "admin" if is_user_admin(user) else "user"


async def require_admin(
    user_id: str = Depends(get_current_user_id),
    db: AsyncSession = Depends(get_db),
):
    """
    FastAPI dependency — ensure the authenticated user exists, is active,
    and holds admin privileges. Returns the User ORM instance.
    """
    from app.models.user import User

    try:
        uid = UUID(user_id)
    except ValueError:
        uid = user_id

    result = await db.execute(select(User).where(User.id == uid))
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive",
        )
    if not is_user_admin(user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user
