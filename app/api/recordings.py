"""Recording upload and download API endpoints."""

from pathlib import Path
import shutil
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.api.deps import get_session_manager, verify_api_key
from app.config import Settings, get_settings
from app.core.events import record_event
from app.core.session_manager import SessionManager
from app.database.models import MeetingSession, OperatingMode, ProviderType, SessionStatus
from app.database.session import get_db

router = APIRouter(prefix="/api/recordings", tags=["recordings"], dependencies=[Depends(verify_api_key)])


@router.post("/upload", status_code=status.HTTP_201_CREATED)
def upload_recording(
    file: UploadFile = File(...),
    title: str = Form("Uploaded Recording"),
    profile: str = Form("general-meeting"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    manager: SessionManager = Depends(get_session_manager),
):
    """Upload an audio recording and queue it for deferred transcription and summarization."""
    suffix = Path(file.filename or "recording.m4a").suffix or ".m4a"
    session = MeetingSession(
        title=title.strip() or "Uploaded Recording",
        meeting_url="https://meet.google.com/uploaded-recording",
        provider=ProviderType.GOOGLE_MEET.value,
        mode=OperatingMode.RECORD.value,
        profile=profile,
        status=SessionStatus.CREATED.value,
    )
    db.add(session)
    db.commit()
    db.refresh(session)

    settings.ensure_directories()
    dest = settings.recordings_dir / f"{session.id}{suffix}"
    with dest.open("wb") as out:
        shutil.copyfileobj(file.file, out)

    session.recording_path = str(dest)
    manager.enqueue_processing(db, session)
    record_event(db, session.id, "uploaded", f"Uploaded {dest.name} and queued for processing.")
    return {"id": session.id, "status": session.status, "recording_path": session.recording_path}


@router.get("/{session_id}/thumbnail")
def get_recording_thumbnail(
    session_id: str,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Return the captured meeting screenshot thumbnail if available."""
    session = db.get(MeetingSession, session_id)
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    thumb_path = settings.recordings_dir / f"{session_id}.jpg"
    if not thumb_path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Thumbnail not found")
    return FileResponse(path=thumb_path, media_type="image/jpeg")


@router.get("/{session_id}/download")
def download_recording(session_id: str, db: Session = Depends(get_db)):
    """Download the recorded audio file for a session."""
    session = db.get(MeetingSession, session_id)
    if session is None or not session.recording_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording not found")
    path = Path(session.recording_path)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recording file missing on disk")
    return FileResponse(path=path, filename=path.name, media_type="audio/mp4")
