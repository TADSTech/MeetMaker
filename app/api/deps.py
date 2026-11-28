"""FastAPI shared dependencies (authentication and service access)."""

from fastapi import Depends, Header, HTTPException, Request, status

from app.config import Settings, get_settings
from app.core.session_manager import SessionManager


def verify_api_key(
    x_api_key: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> None:
    """Enforce optional API key authentication when MEETMAKER_API_KEY is configured."""
    expected = settings.api_key.strip()
    if not expected:
        return

    token = x_api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if token != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API key",
        )


def get_session_manager(request: Request) -> SessionManager:
    """Retrieve the application SessionManager from FastAPI state."""
    return request.app.state.session_manager
