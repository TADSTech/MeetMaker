"""FFmpeg + PulseAudio capture command builder and binary checks."""

from pathlib import Path
import shutil


def is_ffmpeg_available() -> bool:
    """Return True if ffmpeg is available on PATH."""
    return shutil.which("ffmpeg") is not None


def build_pulse_capture_command(
    output_path: Path,
    pulse_sink: str = "meetmaker_sink",
    sample_rate: int = 16000,
    channels: int = 1,
    bitrate: str = "64k",
) -> list[str]:
    """Build the FFmpeg command to record PulseAudio sink monitor to M4A/AAC."""
    return [
        "ffmpeg",
        "-y",
        "-thread_queue_size",
        "1024",
        "-f",
        "pulse",
        "-i",
        f"{pulse_sink}.monitor",
        "-ac",
        str(channels),
        "-ar",
        str(sample_rate),
        "-c:a",
        "aac",
        "-b:a",
        bitrate,
        "-flush_packets",
        "1",
        "-movflags",
        "+faststart",
        str(output_path),
    ]
