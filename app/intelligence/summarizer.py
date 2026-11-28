"""Meeting summarization using a small API-hosted LLM."""

from app.config import Settings
from app.transcription.cleanup import call_llm_chat

SUMMARY_SYSTEM_PROMPT = (
    "You summarize meeting transcripts concisely and accurately. "
    "Use bullet points for key topics discussed and decisions made. "
    "Do NOT invent any facts, names, or numbers not present in the transcript. "
    "If something is unclear, mark it as [uncertain]."
)


async def summarize_transcript(settings: Settings, cleaned_transcript: str, title: str = "") -> str:
    """Generate a concise structured meeting summary."""
    if not cleaned_transcript.strip():
        return "No speech was detected in this recording."

    prompt = f"Meeting title: {title or 'Untitled Meeting'}\n\nTranscript:\n{cleaned_transcript[:14000]}"
    llm_summary = await call_llm_chat(settings, SUMMARY_SYSTEM_PROMPT, prompt)
    if llm_summary:
        return llm_summary

    # Deterministic fallback when LLM API key is not configured
    lines = [line.strip() for line in cleaned_transcript.splitlines() if line.strip()]
    preview = "\n".join(f"- {line}" for line in lines[:5])
    return (
        f"Summary for {title or 'Untitled Meeting'} (LLM API key not configured; showing transcript highlights):\n"
        f"{preview}"
    )
