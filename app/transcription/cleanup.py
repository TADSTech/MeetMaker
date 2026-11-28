"""Transcript cleanup using a small API-hosted LLM with deterministic fallback."""

import logging
import httpx

from app.config import Settings

logger = logging.getLogger(__name__)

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
    """Call an OpenAI-compatible chat completions endpoint. Returns None if unconfigured or failed."""
    if not settings.llm_api_key.strip():
        return None

    url = f"{settings.llm_api_base.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.llm_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.llm_model,
        "temperature": temperature,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        logger.warning("LLM API call failed: %s", exc)
        return None


async def cleanup_transcript(settings: Settings, raw_transcript: str) -> str:
    """Clean raw timestamped transcript in chunks, preserving timestamps."""
    if not raw_transcript.strip():
        return ""

    if not settings.llm_api_key.strip():
        # Deterministic fallback: normalize whitespace while preserving lines
        lines = [" ".join(line.split()) for line in raw_transcript.splitlines() if line.strip()]
        return "\n".join(lines)

    # Process in ~6000-char chunks to stay well within small-model context limits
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
