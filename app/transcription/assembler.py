"""Transcript assembly across audio chunks with timestamp formatting."""

from dataclasses import asdict

from app.transcription.whisper import TranscriptSegment


def format_timestamp(seconds: float) -> str:
    """Format seconds as MM:SS or HH:MM:SS."""
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def assemble_segments(chunk_results: list[tuple[float, list[TranscriptSegment]]]) -> tuple[str, list[dict]]:
    """Merge chunked transcription segments with cumulative time offsets."""
    merged: list[TranscriptSegment] = []
    for offset, segments in chunk_results:
        for seg in segments:
            merged.append(
                TranscriptSegment(
                    start=round(seg.start + offset, 2),
                    end=round(seg.end + offset, 2),
                    text=seg.text.strip(),
                )
            )

    lines = [f"[{format_timestamp(seg.start)}] {seg.text}" for seg in merged if seg.text]
    return "\n".join(lines), [asdict(seg) for seg in merged]
