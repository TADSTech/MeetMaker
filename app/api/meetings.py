"""Meeting session management API endpoints."""

from datetime import datetime
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_session_manager, verify_api_key
from app.config import Settings, get_settings
from app.core.session_manager import ConcurrencyLimitError, DuplicateSessionError, SessionManager
from app.core.state_machine import ACTIVE_MEETING_STATUSES, transition_session
from app.database.models import MeetingSession, OperatingMode, SessionEvent, SessionStatus
from app.database.session import get_db

router = APIRouter(prefix="/api/meetings", tags=["meetings"], dependencies=[Depends(verify_api_key)])


class CreateMeetingRequest(BaseModel):
    meeting_url: str = Field(..., min_length=10)
    title: str = Field(default="Untitled Meeting", max_length=255)
    mode: OperatingMode = OperatingMode.RECORD
    profile: str = Field(default="general-meeting", max_length=64)
    max_duration_minutes: int | None = Field(default=None, ge=1, le=600)
    auto_start: bool = True


class SessionEventResponse(BaseModel):
    id: str
    event_type: str
    severity: str
    message: str
    context: str | None
    notified: bool
    created_at: datetime


class MeetingResponse(BaseModel):
    id: str
    title: str
    meeting_url: str
    provider: str
    mode: str
    profile: str
    status: str
    error_message: str | None
    recording_path: str | None
    duration_seconds: int | None
    max_duration_minutes: int | None
    recording_size_bytes: int | None = None
    has_thumbnail: bool = False
    created_at: datetime
    started_at: datetime | None
    ended_at: datetime | None
    events: list[SessionEventResponse] = []


def _to_response(session: MeetingSession, settings: Settings | None = None, include_events: bool = False) -> MeetingResponse:
    events = []
    if include_events:
        events = [
            SessionEventResponse(
                id=ev.id,
                event_type=ev.event_type,
                severity=ev.severity,
                message=ev.message,
                context=ev.context,
                notified=ev.notified,
                created_at=ev.created_at,
            )
            for ev in session.events
        ]

    rec_size: int | None = None
    if session.recording_path:
        rec_path = Path(session.recording_path)
        if rec_path.exists():
            rec_size = rec_path.stat().st_size

    has_thumb = False
    if settings is not None:
        has_thumb = (settings.recordings_dir / f"{session.id}.jpg").exists()

    return MeetingResponse(
        id=session.id,
        title=session.title,
        meeting_url=session.meeting_url,
        provider=session.provider,
        mode=session.mode,
        profile=session.profile,
        status=session.status,
        error_message=session.error_message,
        recording_path=session.recording_path,
        duration_seconds=session.duration_seconds,
        max_duration_minutes=session.max_duration_minutes,
        recording_size_bytes=rec_size,
        has_thumbnail=has_thumb,
        created_at=session.created_at,
        started_at=session.started_at,
        ended_at=session.ended_at,
        events=events,
    )


@router.post("", response_model=MeetingResponse, status_code=status.HTTP_201_CREATED)
async def create_meeting(
    payload: CreateMeetingRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: SessionManager = Depends(get_session_manager),
):
    """Create a new meeting session and start joining."""
    try:
        session = manager.create_session(
            db=db,
            meeting_url=payload.meeting_url,
            title=payload.title,
            mode=payload.mode.value,
            profile=payload.profile,
            max_duration_minutes=payload.max_duration_minutes,
            auto_start=payload.auto_start,
        )
        return _to_response(session, settings=settings)
    except ConcurrencyLimitError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (ValueError, DuplicateSessionError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("", response_model=list[MeetingResponse])
def list_meetings(db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """List all meeting sessions ordered from newest to oldest."""
    sessions = db.scalars(select(MeetingSession).order_by(MeetingSession.created_at.desc())).all()
    return [_to_response(s, settings=settings) for s in sessions]


@router.get("/{session_id}", response_model=MeetingResponse)
def get_meeting(session_id: str, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Get details and events for a specific meeting session."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting session not found")
    return _to_response(session, settings=settings, include_events=True)


@router.post("/{session_id}/stop", response_model=MeetingResponse)
async def stop_meeting(
    session_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: SessionManager = Depends(get_session_manager),
):
    """Stop an active meeting session and finalize/cancel it."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting session not found")
    if session.status not in ACTIVE_MEETING_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Session is not active (status={session.status})",
        )
    await manager.stop_session(session_id)
    db.rollback()
    session = db.get(MeetingSession, session_id)
    return _to_response(session, settings=settings)


@router.post("/{session_id}/retry", response_model=MeetingResponse)
def retry_meeting_processing(
    session_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: SessionManager = Depends(get_session_manager),
):
    """Re-queue a failed processing session."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting session not found")
    if session.status != SessionStatus.PROCESSING_FAILED.value:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PROCESSING_FAILED sessions can be retried",
        )
    transition_session(session, SessionStatus.QUEUED, error_message="")
    manager.enqueue_processing(db, session)
    return _to_response(session, settings=settings)


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_meeting(session_id: str, db: Session = Depends(get_db), settings: Settings = Depends(get_settings)):
    """Delete a non-active meeting session and its recording file."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Meeting session not found")
    if session.status in ACTIVE_MEETING_STATUSES:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Stop active meeting before deleting")

    if session.recording_path:
        path = Path(session.recording_path)
        if path.exists():
            path.unlink(missing_ok=True)

    thumb_path = settings.recordings_dir / f"{session.id}.jpg"
    if thumb_path.exists():
        thumb_path.unlink(missing_ok=True)

    db.delete(session)
    db.commit()
