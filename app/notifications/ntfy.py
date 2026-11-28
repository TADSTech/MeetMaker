"""ntfy push notification client."""

import logging
import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

SEVERITY_TO_PRIORITY = {
    "critical": "5",
    "high": "4",
    "medium": "3",
    "low": "2",
    "info": "3",
}


class NtfyClient:
    """Async client for sending notifications to an ntfy server."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.ntfy_url.rstrip("/")
        self.topic = settings.ntfy_topic.strip()
        self.token = settings.ntfy_token.strip()

    @property
    def enabled(self) -> bool:
        return bool(self.topic)

    async def send(
        self,
        title: str,
        message: str,
        severity: str = "info",
        tags: list[str] | None = None,
    ) -> bool:
        """Send a push notification via ntfy. Returns True if delivered."""
        if not self.enabled:
            logger.debug("ntfy topic not configured; skipping notification: %s", title)
            return False

        url = f"{self.base_url}/{self.topic}"
        headers: dict[str, str] = {
            "Title": title[:200],
            "Priority": SEVERITY_TO_PRIORITY.get(severity.lower(), "3"),
        }
        if tags:
            headers["Tags"] = ",".join(tags)
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(url, content=message.encode("utf-8"), headers=headers)
                response.raise_for_status()
                return True
        except Exception as exc:
            logger.warning("Failed to send ntfy notification: %s", exc)
            return False
