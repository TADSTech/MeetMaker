"""MeetMaker FastAPI application entrypoint with security headers and CORS."""

from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.api import meetings, recordings, rules, transcripts
from app.config import configure_logging, get_settings
from app.core.session_manager import SessionManager
from app.database.session import SessionLocal, init_db
from app.workers.processor import ProcessingWorker


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings)
    init_db()

    session_manager = SessionManager(settings=settings, session_factory=SessionLocal)
    session_manager.recover_orphaned_sessions()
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

_settings = get_settings()
_allowed_origins = [o.strip() for o in _settings.cors_origins.split(",") if o.strip()]
if _allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "Authorization"],
    )


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response


app.include_router(meetings.router)
app.include_router(recordings.router)
app.include_router(transcripts.router)
app.include_router(rules.router)


@app.get("/health", tags=["system"])
def health_check():
    """Minimal liveness probe without exposing internal session counts."""
    return {"status": "ok"}


frontend_dir = Path(__file__).resolve().parent.parent / "frontend"
if frontend_dir.exists():
    app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")
