"""Async FFmpeg audio recorder with health checks and graceful finalization."""

import asyncio
import logging
from pathlib import Path

from app.audio.capture import build_pulse_capture_command, is_ffmpeg_available
from app.config import Settings

logger = logging.getLogger(__name__)


class AudioRecorder:
    """Manages an FFmpeg recording subprocess for a single meeting session."""

    def __init__(self, settings: Settings, output_path: Path) -> None:
        self.settings = settings
        self.output_path = output_path
        self._process: asyncio.subprocess.Process | None = None
        self._last_size: int = 0
        self._stalled_checks: int = 0

    @property
    def is_running(self) -> bool:
        return self._process is not None and self._process.returncode is None

    async def start(self) -> None:
        """Start the FFmpeg recording subprocess."""
        if not is_ffmpeg_available():
            raise RuntimeError("ffmpeg binary is not installed or not on PATH")

        self.output_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = build_pulse_capture_command(
            output_path=self.output_path,
            pulse_sink=self.settings.pulse_sink,
            sample_rate=self.settings.audio_sample_rate,
            channels=self.settings.audio_channels,
            bitrate=self.settings.audio_bitrate,
        )
        logger.info("Starting audio recording: %s", " ".join(cmd))
        self._process = await asyncio.create_subprocess_exec(
            *cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._last_size = 0
        self._stalled_checks = 0

    async def check_health(self) -> bool:
        """Return True while FFmpeg is alive; log stderr if it exited unexpectedly."""
        if not self.is_running:
            if self._process is not None and self._process.stderr is not None:
                try:
                    err = (await asyncio.wait_for(self._process.stderr.read(), timeout=1.0)).decode("utf-8", "ignore")
                    if err.strip():
                        logger.error("FFmpeg exited (%s): %s", self._process.returncode, err[-500:])
                except Exception:
                    pass
            return False

        if self.output_path.exists():
            self._last_size = self.output_path.stat().st_size
        return True

    async def stop(self) -> Path:
        """Gracefully finalize the M4A container by sending 'q' to FFmpeg."""
        if self._process is None:
            return self.output_path

        if self._process.returncode is None:
            try:
                if self._process.stdin is not None:
                    self._process.stdin.write(b"q")
                    await self._process.stdin.drain()
                await asyncio.wait_for(self._process.wait(), timeout=10.0)
            except Exception:
                self._process.terminate()
                try:
                    await asyncio.wait_for(self._process.wait(), timeout=5.0)
                except Exception:
                    self._process.kill()

        return self.output_path
