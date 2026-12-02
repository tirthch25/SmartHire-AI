"""
SmartHire AI — Rate Limiting Configuration

Uses SlowAPI (Starlette/FastAPI adapter for limits library).
Backed by Redis for distributed rate limiting across multiple workers.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

# ── Limiter Instance ──────────────────────────────────────────────────────────
# key_func: use client IP address as the rate limit key.
# storage_uri: Redis backend so limits are shared across all API workers.
# in_memory_fallback_enabled + swallow_errors ensure that if Redis becomes
# unreachable (connection/DNS/TLS errors occur lazily on first request, not at
# __init__ time), SlowAPI degrades cleanly to per-process in-memory rate limits
# instead of crashing requests with ConnectionError / AttributeError.
try:
    limiter = Limiter(
        key_func=get_remote_address,
        storage_uri=settings.REDIS_URL,
        default_limits=[settings.RATE_LIMIT_DEFAULT],
        in_memory_fallback_enabled=True,
        swallow_errors=True,
    )
except Exception:  # noqa: BLE001
    limiter = Limiter(
        key_func=get_remote_address,
        storage_uri="memory://",
        default_limits=[settings.RATE_LIMIT_DEFAULT],
        swallow_errors=True,
    )

# ── Exported Limit Decorators ─────────────────────────────────────────────────
# Use these as decorators on route handlers:
#   @router.post("/login")
#   @rate_limit_auth
#   async def login(request: Request, ...):

# Import these in route files to apply targeted limits:
RATE_LIMIT_AUTH = settings.RATE_LIMIT_AUTH      # "10/minute" — auth endpoints
RATE_LIMIT_UPLOAD = settings.RATE_LIMIT_UPLOAD  # "5/minute"  — file upload
RATE_LIMIT_DEFAULT = settings.RATE_LIMIT_DEFAULT # "60/minute" — everything else
