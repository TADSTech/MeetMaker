"""Audio validation and segmentation using FFmpeg/FFprobe."""

import asyncio
import json
import logging
from pathlib import Path
import shutil

logger = logging.getLogger(__name__)


async def probe_audio_duration(audio_path: Path) -> int | None:
    """Return duration in whole seconds using ffprobe, or None if unavailable."""
    if not audio_path.exists() or shutil.which("ffprobe") is None:
        return None

    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        str(audio_path),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    stdout, _ = await proc.communicate()
    if proc.returncode != 0:
        return None

    try:
        data = json.loads(stdout.decode("utf-8"))
        duration = float(data.get("format", {}).get("duration", 0))
        return max(0, int(round(duration)))
    except Exception:
        return None


async def segment_audio(audio_path: Path, output_dir: Path, segment_seconds: int = 300) -> list[Path]:
    """Split an audio file into fixed-duration chunks for transcription."""
    if not audio_path.exists():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    if shutil.which("ffmpeg") is None:
        return [audio_path]

    output_dir.mkdir(parents=True, exist_ok=True)
    pattern = output_dir / f"{audio_path.stem}_part_%03d{audio_path.suffix}"
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(audio_path),
        "-f",
        "segment",
        "-segment_time",
        str(segment_seconds),
        "-c",
        "copy",
        str(pattern),
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        logger.warning("Audio segmentation failed (%s); using original file.", stderr.decode("utf-8", "ignore"))
        return [audio_path]

    chunks = sorted(output_dir.glob(f"{audio_path.stem}_part_*{audio_path.suffix}"))
    return chunks or [audio_path]
