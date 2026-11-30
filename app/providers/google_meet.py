"""Google Meet Playwright automation provider."""

import json
import logging
import os
from pathlib import Path

from app.providers.base import MeetingProvider, ProviderStatus

logger = logging.getLogger(__name__)


class GoogleMeetProvider(MeetingProvider):
    """Joins Google Meet using a persistent authenticated Chromium profile."""

    def __init__(self, profile_dir: Path, headless: bool = True) -> None:
        self.profile_dir = profile_dir
        self.headless = headless
        self._playwright = None
        self._context = None
        self._page = None
        self.last_error: str | None = None

    async def _ensure_browser(self) -> None:
        if self._context is not None:
            return
        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        for lock_name in ("SingletonLock", "SingletonSocket", "SingletonCookie"):
            lock_file = self.profile_dir / lock_name
            if lock_file.exists() or lock_file.is_symlink():
                lock_file.unlink(missing_ok=True)

        logger.info("Launching Chromium with profile %s", self.profile_dir)
        self._playwright = await async_playwright().start()
        pulse_env = dict(os.environ)
        pulse_env.setdefault("PULSE_SINK", "meetmaker_sink")
        launch_args = [
            "--use-fake-ui-for-media-stream",
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-blink-features=AutomationControlled",
            "--autoplay-policy=no-user-gesture-required",
        ]
        if self.headless:
            launch_args.append("--headless=new")

        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
            env=pulse_env,
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            args=launch_args,
            permissions=["microphone", "camera"],
        )
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()

        state_file = self.profile_dir / "storage_state.json"
        if state_file.exists():
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
                cookies = state.get("cookies", [])
                if cookies:
                    await self._context.add_cookies(cookies)
                    logger.info("Loaded %d cookie(s) from storage_state.json", len(cookies))
            except Exception as exc:
                logger.warning("Failed to load storage_state.json: %s", exc)

    async def capture_screenshot(self, output_path: Path) -> bool:
        """Save a JPEG screenshot of the current browser tab."""
        if self._page is None or self._page.is_closed():
            return False
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            await self._page.screenshot(path=str(output_path), type="jpeg", quality=75)
            return True
        except Exception as exc:
            logger.debug("Screenshot capture failed: %s", exc)
            return False

    async def _has_google_auth_cookies(self) -> bool:
        if self._context is None:
            return False
        cookies = await self._context.cookies("https://meet.google.com")
        names = {c.get("name") for c in cookies}
        return bool(names & {"SID", "HSID", "SSID", "__Secure-1PSID", "__Secure-3PSID"})

    async def authenticate(self) -> bool:
        """Check whether the persistent profile is signed into Google."""
        await self._ensure_browser()
        assert self._page is not None
        await self._page.goto("https://meet.google.com/", wait_until="domcontentloaded", timeout=30000)
        url = self._page.url.lower()
        if "accounts.google.com" in url or "workspace.google.com" in url or not await self._has_google_auth_cookies():
            self.last_error = "Google account not signed in. Run scripts/meet_login.py --sync <vps>."
            return False
        return True

    async def _ensure_mic_and_cam_off(self) -> None:
        """Explicitly turn off mic and camera only if currently on (never toggle blindly)."""
        if self._page is None or self._page.is_closed():
            return
        for label in ("Turn off microphone", "Turn off camera"):
            btn = self._page.locator(
                f'button[aria-label*="{label}" i], [role="button"][aria-label*="{label}" i]'
            ).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                await self._page.wait_for_timeout(300)

    async def join(self, meeting_url: str) -> ProviderStatus:
        """Navigate to Google Meet, mute mic/cam, and click Join / Ask to join."""
        await self._ensure_browser()
        assert self._page is not None

        try:
            await self._page.goto(meeting_url, wait_until="domcontentloaded", timeout=45000)
            await self._page.wait_for_timeout(3000)

            if "accounts.google.com" in self._page.url.lower():
                self.last_error = "Authentication required (redirected to Google Sign-In). Run scripts/meet_login.py --sync."
                return ProviderStatus.FAILED

            body_text = (await self._page.locator("body").inner_text(timeout=5000)).lower()
            if "you can't join this video call" in body_text:
                is_signed_in = await self._has_google_auth_cookies()
                hint = (
                    "Signed-in Google account is not invited or allowed by the host."
                    if is_signed_in
                    else "Browser is NOT signed into Google (only marketing cookies found). Run: python scripts/meet_login.py --sync instabox"
                )
                self.last_error = f"Google Meet: 'You can't join this video call'. {hint}"
                return ProviderStatus.FAILED
            if "check your meeting code" in body_text or "invalid video call name" in body_text:
                self.last_error = "Invalid or expired Google Meet link."
                return ProviderStatus.FAILED

            # Ensure microphone and camera are explicitly turned off (never toggle blindly)
            await self._ensure_mic_and_cam_off()
            await self._page.wait_for_timeout(400)

            # Click "Join now", "Ask to join", or "Switch here"
            join_selectors = [
                'button:has-text("Join now")',
                'button:has-text("Ask to join")',
                'button:has-text("Switch here")',
                'button:has-text("Join anyway")',
                '[role="button"]:has-text("Join now")',
                '[role="button"]:has-text("Ask to join")',
            ]
            clicked = False
            for selector in join_selectors:
                locator = self._page.locator(selector).first
                if await locator.count() > 0 and await locator.is_visible():
                    await locator.click()
                    clicked = True
                    break

            if not clicked:
                self.last_error = "Could not find Join button on Google Meet page."
                return ProviderStatus.FAILED

            await self._page.wait_for_timeout(2000)
            await self._ensure_mic_and_cam_off()
            return await self.get_status()
        except Exception as exc:
            logger.exception("Google Meet join error: %s", exc)
            self.last_error = str(exc)
            return ProviderStatus.FAILED

    async def get_status(self) -> ProviderStatus:
        """Inspect page DOM to determine waiting room, in-meeting, or ended state."""
        if self._page is None or self._page.is_closed():
            return ProviderStatus.ENDED

        try:
            body_text = (await self._page.locator("body").inner_text(timeout=3000)).lower()
        except Exception:
            return ProviderStatus.ENDED

        ended_phrases = (
            "you left the meeting",
            "the call ended",
            "you've been removed from the meeting",
            "return to home screen",
        )
        if any(phrase in body_text for phrase in ended_phrases):
            return ProviderStatus.ENDED

        waiting_phrases = (
            "asking to be let in",
            "you'll join the call when someone lets you in",
            "someone will let you in soon",
            "waiting for the host",
        )
        if any(phrase in body_text for phrase in waiting_phrases):
            return ProviderStatus.WAITING_ROOM

        leave_btn = self._page.locator('button[aria-label*="Leave call" i]').first
        if await leave_btn.count() > 0:
            return ProviderStatus.IN_MEETING

        return ProviderStatus.CONNECTING

    async def leave(self) -> None:
        """Click the Leave call button if still in the meeting."""
        if self._page is None or self._page.is_closed():
            return
        try:
            leave_btn = self._page.locator('button[aria-label*="Leave call" i]').first
            if await leave_btn.count() > 0:
                await leave_btn.click()
                await self._page.wait_for_timeout(1000)
        except Exception as exc:
            logger.debug("Ignoring leave error: %s", exc)

    async def close(self) -> None:
        """Gracefully shut down Chromium context and Playwright."""
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
            self._page = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception:
                pass
            self._playwright = None
