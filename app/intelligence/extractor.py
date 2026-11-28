"""Structured extraction of announcements, deadlines, and action items."""

import json
import re
from dataclasses import dataclass, field

from app.config import Settings
from app.transcription.cleanup import call_llm_chat

EXTRACTION_SYSTEM_PROMPT = (
    "Extract key announcements, deadlines, and action items from the meeting transcript. "
    "Return ONLY valid JSON with keys: "
    '"announcements" (list of strings), '
    '"deadlines" (list of strings), '
    '"action_items" (list of strings). '
    "Do NOT invent items; return empty lists if none are present."
)


@dataclass
class ExtractedInfo:
    """Structured information extracted from a meeting transcript."""

    announcements: list[str] = field(default_factory=list)
    deadlines: list[str] = field(default_factory=list)
    action_items: list[str] = field(default_factory=list)


def _heuristic_extract(text: str) -> ExtractedInfo:
    """Fallback keyword-based extraction when no LLM API key is configured."""
    announcements: list[str] = []
    deadlines: list[str] = []
    action_items: list[str] = []

    for line in text.splitlines():
        clean = line.strip()
        lower = clean.lower()
        if not clean:
            continue
        if any(k in lower for k in ("announce", "announcement", "please note", "important")):
            announcements.append(clean)
        if any(k in lower for k in ("deadline", "due ", "submit by", "by friday", "by monday")):
            deadlines.append(clean)
        if any(k in lower for k in ("action item", "todo", "to-do", "follow up", "will send", "need to")):
            action_items.append(clean)

    return ExtractedInfo(
        announcements=announcements[:10],
        deadlines=deadlines[:10],
        action_items=action_items[:10],
    )


async def extract_meeting_info(settings: Settings, cleaned_transcript: str) -> ExtractedInfo:
    """Extract announcements, deadlines, and action items from transcript."""
    if not cleaned_transcript.strip():
        return ExtractedInfo()

    raw = await call_llm_chat(
        settings,
        EXTRACTION_SYSTEM_PROMPT,
        cleaned_transcript[:14000],
        temperature=0.1,
    )
    if raw:
        # Strip optional markdown code fences
        cleaned_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.I)
        try:
            data = json.loads(cleaned_json)
            return ExtractedInfo(
                announcements=[str(x) for x in data.get("announcements", [])],
                deadlines=[str(x) for x in data.get("deadlines", [])],
                action_items=[str(x) for x in data.get("action_items", [])],
            )
        except Exception:
            pass

    return _heuristic_extract(cleaned_transcript)
