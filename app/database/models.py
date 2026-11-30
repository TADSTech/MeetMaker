"""SQLAlchemy ORM models and enums for MeetMaker."""

from datetime import datetime, timezone
from enum import StrEnum
import uuid

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.session import Base


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class SessionStatus(StrEnum):
    """Lifecycle states for a meeting session."""

    CREATED = "CREATED"
    JOINING = "JOINING"
    WAITING = "WAITING"
    RECORDING = "RECORDING"
    FINALIZING = "FINALIZING"
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"

    # Failure / terminal states
    JOIN_FAILED = "JOIN_FAILED"
    RECORDING_FAILED = "RECORDING_FAILED"
    PROCESSING_FAILED = "PROCESSING_FAILED"
    CANCELLED = "CANCELLED"


class OperatingMode(StrEnum):
    """Meeting operating modes."""

    RECORD = "record"
    LIVE = "live"


class ProviderType(StrEnum):
    """Supported meeting providers."""

    GOOGLE_MEET = "google_meet"
    ZOOM = "zoom"


class JobStatus(StrEnum):
    """Background processing job states."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class MeetingSession(Base):
    """Represents a single meeting capture and processing lifecycle."""

    __tablename__ = "meeting_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    title: Mapped[str] = mapped_column(String(255), default="Untitled Meeting")
    meeting_url: Mapped[str] = mapped_column(String(1024), nullable=False)
    provider: Mapped[str] = mapped_column(String(32), default=ProviderType.GOOGLE_MEET.value)
    mode: Mapped[str] = mapped_column(String(16), default=OperatingMode.RECORD.value)
    profile: Mapped[str] = mapped_column(String(64), default="general-meeting")
    status: Mapped[str] = mapped_column(String(32), default=SessionStatus.CREATED.value, index=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    recording_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    max_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    jobs: Mapped[list["ProcessingJob"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    transcript: Mapped["Transcript | None"] = relationship(
        back_populates="session", uselist=False, cascade="all, delete-orphan"
    )
    summary: Mapped["MeetingSummary | None"] = relationship(
        back_populates="session", uselist=False, cascade="all, delete-orphan"
    )
    events: Mapped[list["SessionEvent"]] = relationship(
        back_populates="session", cascade="all, delete-orphan", order_by="SessionEvent.created_at"
    )


class ProcessingJob(Base):
    """Persistent SQLite-backed deferred processing job."""

    __tablename__ = "processing_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("meeting_sessions.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(32), default=JobStatus.PENDING.value, index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    session: Mapped["MeetingSession"] = relationship(back_populates="jobs")


class Transcript(Base):
    """Raw and cleaned transcript for a meeting session."""

    __tablename__ = "transcripts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        ForeignKey("meeting_sessions.id", ondelete="CASCADE"), unique=True, index=True
    )
    raw_text: Mapped[str] = mapped_column(Text, default="")
    cleaned_text: Mapped[str] = mapped_column(Text, default="")
    segments_json: Mapped[str] = mapped_column(Text, default="[]")
    language: Mapped[str] = mapped_column(String(16), default="en")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped["MeetingSession"] = relationship(back_populates="transcript")


class MeetingSummary(Base):
    """Structured meeting summary, announcements, deadlines, and action items."""

    __tablename__ = "meeting_summaries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(
        ForeignKey("meeting_sessions.id", ondelete="CASCADE"), unique=True, index=True
    )
    summary_text: Mapped[str] = mapped_column(Text, default="")
    announcements_json: Mapped[str] = mapped_column(Text, default="[]")
    action_items_json: Mapped[str] = mapped_column(Text, default="[]")
    deadlines_json: Mapped[str] = mapped_column(Text, default="[]")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped["MeetingSession"] = relationship(back_populates="summary")


class SessionEvent(Base):
    """Audit trail and live attention events for a meeting session."""

    __tablename__ = "session_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    session_id: Mapped[str] = mapped_column(ForeignKey("meeting_sessions.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    notified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    session: Mapped["MeetingSession"] = relationship(back_populates="events")
