"""Transcript and meeting summary retrieval endpoints."""

import json
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import verify_api_key
from app.database.models import MeetingSession, MeetingSummary, Transcript
from app.database.session import get_db

router = APIRouter(prefix="/api/transcripts", tags=["transcripts"], dependencies=[Depends(verify_api_key)])


@router.get("/{session_id}")
def get_transcript_and_summary(session_id: str, db: Session = Depends(get_db)):
    """Return transcript segments, cleaned text, and structured summary for a session."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting session not found")

    transcript = db.scalar(select(Transcript).where(Transcript.session_id == session_id))
    summary = db.scalar(select(MeetingSummary).where(MeetingSummary.session_id == session_id))

    return {
        "session_id": session.id,
        "title": session.title,
        "status": session.status,
        "transcript": None
        if transcript is None
        else {
            "language": transcript.language,
            "raw_text": transcript.raw_text,
            "cleaned_text": transcript.cleaned_text,
            "segments": json.loads(transcript.segments_json or "[]"),
        },
        "summary": None
        if summary is None
        else {
            "summary_text": summary.summary_text,
            "announcements": json.loads(summary.announcements_json or "[]"),
            "action_items": json.loads(summary.action_items_json or "[]"),
            "deadlines": json.loads(summary.deadlines_json or "[]"),
        },
    }
