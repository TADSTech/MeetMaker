"""MeetMaker FastAPI application entrypoint."""

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select

from app.api import meetings, recordings, rules, transcripts
from app.config import configure_logging, get_settings
from app.core.session_manager import SessionManager
from app.core.state_machine import ACTIVE_MEETING_STATUSES
from app.database.models import MeetingSession
from app.database.session import SessionLocal, init_db
from app.workers.processor import ProcessingWorker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings)
    init_db()

    session_manager = SessionManager(settings=settings, session_factory=SessionLocal)
    worker = ProcessingWorker(settings=settings, session_factory=SessionLocal)
    app.state.session_manager = session_manager
    app.state.worker = worker

    await worker.start()
    try:
        yield
    finally:
        await worker.stop()
        await session_manager.shutdown_all()


app = FastAPI(
    title="MeetMaker",
    description="Record-first, self-hosted meeting agent with deferred intelligence.",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(meetings.router)
app.include_router(recordings.router)
app.include_router(transcripts.router)
app.include_router(rules.router)


@app.get("/health", tags=["system"])
def health_check():
    """Return service health and active meeting count."""
    with SessionLocal() as db:
        active_meetings = db.scalar(
            select(func.count(MeetingSession.id)).where(
                MeetingSession.status.in_(ACTIVE_MEETING_STATUSES)
            )
        ) or 0
    return {"status": "ok", "active_meetings": active_meetings}


frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
