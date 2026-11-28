"""Transcript cleanup using the distilled LLM router with deterministic fallback."""

from app.config import Settings
from app.intelligence.llm_router import call_llm_with_fallback

CLEANUP_SYSTEM_PROMPT = (
    "You are a careful meeting transcript editor. Clean up obvious ASR transcription errors, "
    "restore punctuation and paragraph breaks, and preserve all [MM:SS] timestamps. "
    "NEVER invent missing information or guess unclear words; mark any uncertain passage as [uncertain]."
)


async def call_llm_chat(
    settings: Settings,
    system_prompt: str,
    user_prompt: str,
    temperature: float = 0.2,
) -> str | None:
    """Call the primary/fallback LLM router. Returns None if unconfigured or all fail."""
    return await call_llm_with_fallback(settings, system_prompt, user_prompt, temperature)


async def cleanup_transcript(settings: Settings, raw_transcript: str) -> str:
    """Clean raw timestamped transcript in chunks, preserving timestamps."""
    if not raw_transcript.strip():
        return ""

    if not settings.llm_api_key.strip() and not settings.llm_fallback_api_key.strip():
        lines = [" ".join(line.split()) for line in raw_transcript.splitlines() if line.strip()]
        return "\n".join(lines)

    lines = raw_transcript.splitlines()
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in lines:
        if current_len + len(line) > 6000 and current:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += len(line) + 1
    if current:
        chunks.append("\n".join(current))

    cleaned_parts: list[str] = []
    for chunk in chunks:
        cleaned = await call_llm_chat(settings, CLEANUP_SYSTEM_PROMPT, chunk)
        cleaned_parts.append(cleaned if cleaned else chunk)

    return "\n\n".join(cleaned_parts)
