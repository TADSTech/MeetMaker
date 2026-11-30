"""Base meeting provider interface and URL validation."""

from abc import ABC, abstractmethod
from enum import StrEnum
from pathlib import Path
import re
from urllib.parse import urlparse

from app.database.models import ProviderType


class ProviderStatus(StrEnum):
    """Real-time connection status reported by a meeting provider."""

    CONNECTING = "connecting"
    WAITING_ROOM = "waiting_room"
    IN_MEETING = "in_meeting"
    ENDED = "ended"
    FAILED = "failed"


GOOGLE_MEET_PATTERN = re.compile(r"^https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}(?:[/?#].*)?$", re.I)
ZOOM_PATTERN = re.compile(r"^https://(?:[a-z0-9-]+\.)?zoom\.us/[jw]/\d+(?:[/?#].*)?$", re.I)


def validate_meeting_url(url: str) -> ProviderType:
    """Validate a meeting URL and detect its provider."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError("Meeting URL must be a valid https:// URL")

    if GOOGLE_MEET_PATTERN.match(cleaned):
        return ProviderType.GOOGLE_MEET
    if ZOOM_PATTERN.match(cleaned):
        return ProviderType.ZOOM

    raise ValueError(
        "Unsupported meeting URL. Expected Google Meet (https://meet.google.com/xxx-xxxx-xxx) "
        "or Zoom (https://zoom.us/j/...)."
    )


class MeetingProvider(ABC):
    """Abstract interface for browser-based meeting automation providers."""

    @abstractmethod
    async def authenticate(self) -> bool:
        """Verify that an authenticated browser session is available."""

    @abstractmethod
    async def join(self, meeting_url: str) -> ProviderStatus:
        """Navigate to the meeting URL and attempt to join."""

    @abstractmethod
    async def get_status(self) -> ProviderStatus:
        """Inspect the current meeting state (waiting room, in meeting, ended)."""

    @abstractmethod
    async def leave(self) -> None:
        """Leave the active meeting gracefully."""

    @abstractmethod
    async def close(self) -> None:
        """Close the browser context and release resources."""

    async def capture_screenshot(self, output_path: Path) -> bool:
        """Capture a screenshot of the current meeting page if available."""
        return False
