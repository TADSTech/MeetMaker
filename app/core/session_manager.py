"""Session lifecycle orchestrator managing browser providers and audio recording."""

import asyncio
import logging
from pathlib import Path
import time
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.audio.recorder import AudioRecorder
from app.audio.segmenter import probe_audio_duration
from app.config import Settings
from app.core.events import record_event
from app.core.state_machine import ACTIVE_MEETING_STATUSES, transition_session
from app.database.models import (
    JobStatus,
    MeetingSession,
    OperatingMode,
    ProcessingJob,
    ProviderType,
    SessionStatus,
)
from app.intelligence.rules_engine import RulesEngine
from app.notifications.ntfy import NtfyClient
from app.providers.base import MeetingProvider, ProviderStatus, validate_meeting_url
from app.providers.google_meet import GoogleMeetProvider
from app.providers.zoom import ZoomProvider

logger = logging.getLogger(__name__)


class ConcurrencyLimitError(RuntimeError):
    """Raised when the maximum number of concurrent active meetings is reached."""


class DuplicateSessionError(ValueError):
    """Raised when an active session already exists for the same meeting URL."""


class SessionManager:
    """Coordinates meeting creation, browser joining, audio recording, and queueing."""

    def __init__(self, settings: Settings, session_factory: sessionmaker) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.ntfy = NtfyClient(settings)
        self.rules_engine = RulesEngine(settings.config_dir)
        self._active_tasks: dict[str, asyncio.Task] = {}
        self._stop_signals: dict[str, asyncio.Event] = {}

    def _build_provider(self, provider_type: ProviderType) -> MeetingProvider:
        profile_dir = self.settings.profiles_dir / provider_type.value
        if provider_type == ProviderType.GOOGLE_MEET:
            return GoogleMeetProvider(profile_dir=profile_dir, headless=True)
        return ZoomProvider(profile_dir=profile_dir, headless=True)

    def create_session(
        self,
        db: Session,
        meeting_url: str,
        title: str = "Untitled Meeting",
        mode: str = OperatingMode.RECORD.value,
        profile: str = "general-meeting",
        max_duration_minutes: int | None = None,
        auto_start: bool = True,
    ) -> MeetingSession:
        """Validate URL, enforce concurrency/duplicate guards, and persist a new session."""
        provider_type = validate_meeting_url(meeting_url)
        cleaned_url = meeting_url.strip()

        active_count = db.scalar(
            select(func.count(MeetingSession.id)).where(
                MeetingSession.status.in_(ACTIVE_MEETING_STATUSES)
            )
        ) or 0
        if active_count >= self.settings.max_concurrent_meetings:
            raise ConcurrencyLimitError(
                f"Active meeting limit ({self.settings.max_concurrent_meetings}) reached. "
                "Stop the current meeting before starting another."
            )

        duplicate = db.scalar(
            select(MeetingSession).where(
                MeetingSession.meeting_url == cleaned_url,
                MeetingSession.status.in_(ACTIVE_MEETING_STATUSES),
            )
        )
        if duplicate is not None:
            raise DuplicateSessionError("An active session already exists for this meeting URL.")

        session = MeetingSession(
            title=title.strip() or "Untitled Meeting",
            meeting_url=cleaned_url,
            provider=provider_type.value,
            mode=mode,
            profile=profile,
            max_duration_minutes=max_duration_minutes,
            status=SessionStatus.CREATED.value,
        )
        db.add(session)
        db.commit()
        db.refresh(session)
        record_event(db, session.id, "session_created", f"Session created ({provider_type.value}, {mode} mode).")

        if auto_start:
            self.start_session_background(session.id)

        return session

    def start_session_background(self, session_id: str) -> None:
        """Launch the async meeting lifecycle task for a session."""
        if session_id in self._active_tasks:
            return
        stop_event = asyncio.Event()
        self._stop_signals[session_id] = stop_event
        task = asyncio.create_task(
            self._run_meeting_lifecycle(session_id, stop_event),
            name=f"meeting-{session_id}",
        )
        self._active_tasks[session_id] = task
        task.add_done_callback(lambda _t: self._cleanup_task_refs(session_id))

    def _cleanup_task_refs(self, session_id: str) -> None:
        self._active_tasks.pop(session_id, None)
        self._stop_signals.pop(session_id, None)

    async def stop_session(self, session_id: str) -> None:
        """Request an active meeting session to leave and finalize, or clean up orphaned sessions."""
        if session_id in self._stop_signals:
            self._stop_signals[session_id].set()
            # If still in JOINING/WAITING (before recording), cancel task so it exits immediately
            with self.session_factory() as db:
                session = db.get(MeetingSession, session_id)
                if session and session.status in {
                    SessionStatus.CREATED.value,
                    SessionStatus.JOINING.value,
                    SessionStatus.WAITING.value,
                }:
                    task = self._active_tasks.get(session_id)
                    if task and not task.done():
                        task.cancel()
                    await self._cancel_session(session_id)
            return

        # Orphaned active session (e.g., after container restart): transition cleanly
        with self.session_factory() as db:
            session = db.get(MeetingSession, session_id)
            if session is None or session.status not in ACTIVE_MEETING_STATUSES:
                return
            if session.status == SessionStatus.RECORDING.value and session.recording_path and Path(session.recording_path).exists():
                transition_session(session, SessionStatus.FINALIZING)
                self.enqueue_processing(db, session)
                record_event(db, session_id, "queued", "Orphaned recording finalized and queued.")
            else:
                try:
                    transition_session(session, SessionStatus.CANCELLED)
                except Exception:
                    session.status = SessionStatus.CANCELLED.value
                db.commit()
                record_event(db, session_id, "cancelled", "Session cancelled.")

    def recover_orphaned_sessions(self) -> int:
        """Clean up active sessions left behind by a previous process/container restart."""
        with self.session_factory() as db:
            orphans = db.scalars(
                select(MeetingSession).where(MeetingSession.status.in_(ACTIVE_MEETING_STATUSES))
            ).all()
            count = 0
            for session in orphans:
                if session.status == SessionStatus.RECORDING.value and session.recording_path and Path(session.recording_path).exists():
                    transition_session(session, SessionStatus.FINALIZING)
                    self.enqueue_processing(db, session)
                else:
                    try:
                        transition_session(session, SessionStatus.CANCELLED, error_message="Interrupted by server restart.")
                    except Exception:
                        session.status = SessionStatus.CANCELLED.value
                    db.commit()
                count += 1
            if count:
                logger.info("Recovered %d orphaned active session(s) on startup.", count)
            return count

    async def shutdown_all(self) -> None:
        """Stop all active meeting tasks during application shutdown."""
        for ev in self._stop_signals.values():
            ev.set()
        tasks = list(self._active_tasks.values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def enqueue_processing(self, db: Session, session: MeetingSession) -> ProcessingJob:
        """Transition session to QUEUED and create a persistent ProcessingJob."""
        if session.status != SessionStatus.QUEUED.value:
            transition_session(session, SessionStatus.QUEUED)
        job = ProcessingJob(
            session_id=session.id,
            status=JobStatus.PENDING.value,
            max_attempts=self.settings.max_job_attempts,
        )
        db.add(job)
        db.commit()
        db.refresh(job)
        return job

    async def _run_meeting_lifecycle(self, session_id: str, stop_event: asyncio.Event) -> None:
        provider: MeetingProvider | None = None
        recorder: AudioRecorder | None = None

        thumb_path = self.settings.recordings_dir / f"{session_id}.jpg"
        try:
            with self.session_factory() as db:
                session = db.get(MeetingSession, session_id)
                if session is None:
                    return
                transition_session(session, SessionStatus.JOINING)
                db.commit()
                record_event(db, session_id, "joining_started", "Launching browser and navigating to meeting.")
                meeting_url = session.meeting_url
                provider_type = ProviderType(session.provider)
                title = session.title
                max_duration_minutes = session.max_duration_minutes

            provider = self._build_provider(provider_type)
            try:
                join_status = await asyncio.wait_for(provider.join(meeting_url), timeout=75.0)
            except asyncio.TimeoutError:
                await provider.capture_screenshot(thumb_path)
                await self._fail_session(
                    session_id,
                    SessionStatus.JOIN_FAILED,
                    "Timed out after 75s while trying to join the meeting.",
                )
                return

            await provider.capture_screenshot(thumb_path)

            if join_status == ProviderStatus.FAILED:
                err = getattr(provider, "last_error", None) or "Failed to join meeting."
                await self._fail_session(session_id, SessionStatus.JOIN_FAILED, err)
                return

            if join_status == ProviderStatus.WAITING_ROOM:
                with self.session_factory() as db:
                    session = db.get(MeetingSession, session_id)
                    if session:
                        transition_session(session, SessionStatus.WAITING)
                        db.commit()
                        record_event(db, session_id, "waiting_room", "Waiting to be admitted by host.")

                while not stop_event.is_set():
                    await asyncio.sleep(3)
                    status = await provider.get_status()
                    if status == ProviderStatus.IN_MEETING:
                        break
                    if status in {ProviderStatus.ENDED, ProviderStatus.FAILED}:
                        await self._fail_session(session_id, SessionStatus.JOIN_FAILED, "Meeting ended while waiting.")
                        return

            if stop_event.is_set():
                await self._cancel_session(session_id)
                return

            # Start recording
            recording_path = self.settings.recordings_dir / f"{session_id}.m4a"
            recorder = AudioRecorder(self.settings, recording_path)
            await recorder.start()
            recording_started_at = time.monotonic()

            await provider.capture_screenshot(thumb_path)

            with self.session_factory() as db:
                session = db.get(MeetingSession, session_id)
                if session:
                    session.recording_path = str(recording_path)
                    transition_session(session, SessionStatus.RECORDING)
                    db.commit()
                    msg = f"Recording audio to {recording_path.name}."
                    if max_duration_minutes:
                        msg += f" Auto-leave in {max_duration_minutes} min."
                    record_event(db, session_id, "recording_started", msg)

            await self.ntfy.send(
                title=f"MeetMaker Joined: {title}",
                message="Recording started."
                + (f" Auto-leave in {max_duration_minutes} min." if max_duration_minutes else ""),
                severity="info",
                tags=["studio_microphone"],
            )

            # Monitor meeting, recording health, and auto-leave timer
            while not stop_event.is_set():
                await asyncio.sleep(5)
                if max_duration_minutes and (time.monotonic() - recording_started_at) >= max_duration_minutes * 60:
                    logger.info("Auto-leave timer reached (%d min) for session %s", max_duration_minutes, session_id)
                    with self.session_factory() as db:
                        record_event(
                            db,
                            session_id,
                            "auto_leave",
                            f"Auto-leave timer reached ({max_duration_minutes} min). Leaving meeting.",
                        )
                    break

                p_status = await provider.get_status()
                if p_status == ProviderStatus.ENDED:
                    logger.info("Meeting ended for session %s", session_id)
                    break
                if not await recorder.check_health():
                    logger.warning("Audio recorder health check failed for session %s", session_id)
                    await self._fail_session(
                        session_id,
                        SessionStatus.RECORDING_FAILED,
                        "Audio capture stream stalled or terminated unexpectedly.",
                    )
                    return

            # Finalize recording and queue processing
            with self.session_factory() as db:
                session = db.get(MeetingSession, session_id)
                if session and session.status == SessionStatus.RECORDING.value:
                    transition_session(session, SessionStatus.FINALIZING)
                    db.commit()

            await recorder.stop()
            duration = await probe_audio_duration(recording_path)

            with self.session_factory() as db:
                session = db.get(MeetingSession, session_id)
                if session:
                    if duration is not None:
                        session.duration_seconds = duration
                    self.enqueue_processing(db, session)
                    record_event(db, session_id, "queued", "Recording finalized and queued for transcription.")

        except Exception as exc:
            logger.exception("Unhandled lifecycle error for session %s: %s", session_id, exc)
            await self._fail_session(session_id, SessionStatus.RECORDING_FAILED, str(exc))
        finally:
            if recorder is not None and recorder.is_running:
                await recorder.stop()
            if provider is not None:
                await provider.leave()
                await provider.close()

    async def _fail_session(self, session_id: str, failure_status: SessionStatus, error_message: str) -> None:
        with self.session_factory() as db:
            session = db.get(MeetingSession, session_id)
            if session is None:
                return
            title = session.title
            try:
                transition_session(session, failure_status, error_message=error_message)
                db.commit()
            except Exception:
                session.status = failure_status.value
                session.error_message = error_message
                db.commit()
            record_event(db, session_id, failure_status.value.lower(), error_message, severity="high")

        await self.ntfy.send(
            title=f"MeetMaker Alert: {failure_status.value}",
            message=f"{title}\n{error_message}",
            severity="high",
            tags=["warning"],
        )

    async def _cancel_session(self, session_id: str) -> None:
        with self.session_factory() as db:
            session = db.get(MeetingSession, session_id)
            if session is None:
                return
            try:
                transition_session(session, SessionStatus.CANCELLED)
                db.commit()
            except Exception:
                session.status = SessionStatus.CANCELLED.value
                db.commit()
            record_event(db, session_id, "cancelled", "Session cancelled by user.")
