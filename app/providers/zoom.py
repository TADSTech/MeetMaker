"""Zoom Playwright automation provider (secondary provider adapter)."""

from pathlib import Path
from app.providers.base import MeetingProvider, ProviderStatus


class ZoomProvider(MeetingProvider):
    """Secondary provider adapter for Zoom web meetings."""

    def __init__(self, profile_dir: Path, headless: bool = True) -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self.last_error: str | None = None

    async def authenticate(self) -> bool:
        return True

    async def join(self, meeting_url: str) -> ProviderStatus:
        self.last_error = "Zoom web automation is scheduled for Phase 7 after Google Meet MVP verification."
        return ProviderStatus.FAILED

    async def get_status(self) -> ProviderStatus:
        return ProviderStatus.FAILED

    async def leave(self) -> None:
        return None

    async def close(self) -> None:
        return None
