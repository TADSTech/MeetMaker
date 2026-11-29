"""FastAPI shared dependencies: constant-time auth, brute-force rate limiting, and service access."""

from collections import defaultdict
import hmac
import time
from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings, get_settings
from app.core.session_manager import SessionManager


class AuthRateLimiter:
    """In-memory sliding-window rate limiter for failed authentication attempts."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 60.0) -> None:
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, list[float]] = defaultdict(list)

    def _prune(self, client_ip: str, now: float) -> list[float]:
        recent = [ts for ts in self._failures[client_ip] if (now - ts) < self.window_seconds]
        self._failures[client_ip] = recent
        return recent

    def is_blocked(self, client_ip: str) -> bool:
        return len(self._prune(client_ip, time.monotonic())) >= self.max_failures

    def record_failure(self, client_ip: str) -> None:
        now = time.monotonic()
        recent = self._prune(client_ip, now)
        recent.append(now)

    def clear(self, client_ip: str) -> None:
        self._failures.pop(client_ip, None)


_auth_limiter = AuthRateLimiter()


def reset_auth_rate_limiter() -> None:
    """Clear rate limiter state (for tests)."""
    _auth_limiter._failures.clear()


def verify_api_key(
    request: Request,
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce constant-time API key authentication with brute-force rate limiting."""
    expected = settings.api_key.strip()
    if not expected:
        if settings.env.lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Server API key is not configured for production.",
            )
        return

    forwarded_for = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    client_ip = forwarded_for or (request.client.host if request.client else "unknown")

    token = x_api_key or ""
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )

    if _auth_limiter.is_blocked(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed authentication attempts. Try again in 60 seconds.",
        )

    if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        _auth_limiter.record_failure(client_ip)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )

    _auth_limiter.clear(client_ip)


def get_session_manager(request: Request) -> SessionManager:
    """Retrieve the application SessionManager from FastAPI state."""
    return request.app.state.session_manager
