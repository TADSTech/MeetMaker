"""SQLite-backed deferred processing worker."""

import asyncio
import json
import logging
from pathlib import Path
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from app.audio.segmenter import probe_audio_duration, segment_audio
from app.config import Settings
from app.core.events import record_event
from app.core.state_machine import transition_session
from app.database.models import (
    JobStatus,
    MeetingSession,
    MeetingSummary,
    ProcessingJob,
    SessionStatus,
    Transcript,
    utcnow,
)
from app.intelligence.extractor import extract_meeting_info
from app.intelligence.rules_engine import RulesEngine
from app.intelligence.summarizer import summarize_transcript
from app.notifications.ntfy import NtfyClient
from app.transcription.assembler import assemble_segments
from app.transcription.cleanup import cleanup_transcript
from app.transcription.whisper import WhisperTranscriber

logger = logging.getLogger(__name__)


class ProcessingWorker:
    """Polls SQLite for pending transcription/summarization jobs and executes them."""

    def __init__(
        self,
        settings: Settings,
        session_factory: sessionmaker,
        transcriber: WhisperTranscriber | None = None,
    ) -> None:
        self.settings = settings
        self.session_factory = session_factory
        self.transcriber = transcriber or WhisperTranscriber(settings)
        self.rules_engine = RulesEngine(settings.config_dir)
        self.ntfy = NtfyClient(settings)
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    def recover_interrupted_jobs(self) -> int:
        """Reset any RUNNING jobs left over from a crash/restart back to PENDING."""
        with self.session_factory() as db:
            running_jobs = db.scalars(
                select(ProcessingJob).where(ProcessingJob.status == JobStatus.RUNNING.value)
            ).all()
            count = 0
            for job in running_jobs:
                job.status = JobStatus.PENDING.value
                session = db.get(MeetingSession, job.session_id)
                if session and session.status == SessionStatus.PROCESSING.value:
                    session.status = SessionStatus.QUEUED.value
                count += 1
            if count:
                db.commit()
                logger.info("Recovered %d interrupted processing job(s).", count)
            return count

    async def start(self) -> None:
        """Start the background worker polling loop."""
        self.recover_interrupted_jobs()
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run_loop(), name="meetmaker-worker")

    async def stop(self) -> None:
        """Signal the worker loop to stop and wait for completion."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                processed = await self.process_next_job()
                if not processed:
                    await asyncio.sleep(self.settings.worker_poll_interval)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.exception("Unexpected error in worker loop: %s", exc)
                await asyncio.sleep(self.settings.worker_poll_interval)

    async def process_next_job(self) -> bool:
        """Claim and process the oldest PENDING job. Returns True if a job was found."""
        job_id: str | None = None
        session_id: str | None = None

        with self.session_factory() as db:
            job = db.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.status == JobStatus.PENDING.value)
                .order_by(ProcessingJob.created_at.asc())
            )
            if job is None:
                return False

            session = db.get(MeetingSession, job.session_id)
            if session is None:
                job.status = JobStatus.FAILED.value
                job.last_error = "Associated session not found."
                db.commit()
                return True

            job.status = JobStatus.RUNNING.value
            job.attempts += 1
            job.started_at = utcnow()
            if session.status == SessionStatus.QUEUED.value:
                transition_session(session, SessionStatus.PROCESSING)
            db.commit()
            job_id = job.id
            session_id = session.id

        try:
            await self._execute_pipeline(session_id)
            with self.session_factory() as db:
                job = db.get(ProcessingJob, job_id)
                session = db.get(MeetingSession, session_id)
                if job:
                    job.status = JobStatus.COMPLETED.value
                    job.completed_at = utcnow()
                if session and session.status == SessionStatus.PROCESSING.value:
                    transition_session(session, SessionStatus.COMPLETED)
                db.commit()
            return True
        except Exception as exc:
            logger.exception("Processing failed for session %s: %s", session_id, exc)
            with self.session_factory() as db:
                job = db.get(ProcessingJob, job_id)
                session = db.get(MeetingSession, session_id)
                if job:
                    job.last_error = str(exc)
                    if job.attempts < job.max_attempts:
                        job.status = JobStatus.PENDING.value
                        if session and session.status == SessionStatus.PROCESSING.value:
                            session.status = SessionStatus.QUEUED.value
                    else:
                        job.status = JobStatus.FAILED.value
                        job.completed_at = utcnow()
                        if session and session.status == SessionStatus.PROCESSING.value:
                            transition_session(session, SessionStatus.PROCESSING_FAILED, error_message=str(exc))
                db.commit()
            return True

    async def _execute_pipeline(self, session_id: str) -> None:
        with self.session_factory() as db:
            session = db.get(MeetingSession, session_id)
            if session is None:
                raise RuntimeError(f"Session {session_id} disappeared")
            if not session.recording_path:
                raise RuntimeError("No recording path associated with session")
            audio_path = Path(session.recording_path)
            title = session.title
            profile_name = session.profile

        if not audio_path.exists():
            raise FileNotFoundError(f"Recording file missing: {audio_path}")

        duration = await probe_audio_duration(audio_path)
        chunks_dir = audio_path.parent / f"{audio_path.stem}_chunks"
        chunks = await segment_audio(audio_path, chunks_dir, self.settings.segment_seconds)

        chunk_results = []
        offset = 0.0
        detected_language = self.settings.whisper_language or "en"
        for chunk in chunks:
            res = await asyncio.to_thread(self.transcriber.transcribe, chunk)
            detected_language = res.language
            chunk_results.append((offset, res.segments))
            chunk_dur = await probe_audio_duration(chunk)
            offset += float(chunk_dur if chunk_dur is not None else self.settings.segment_seconds)

        raw_text, segments_data = assemble_segments(chunk_results)
        cleaned_text = await cleanup_transcript(self.settings, raw_text)
        summary_text = await summarize_transcript(self.settings, cleaned_text, title=title)
        extracted = await extract_meeting_info(self.settings, cleaned_text)

        # Evaluate declarative rules against cleaned transcript
        rule_matches = self.rules_engine.evaluate_text(cleaned_text, profile_name)

        with self.session_factory() as db:
            session = db.get(MeetingSession, session_id)
            if session is None:
                return
            if duration is not None:
                session.duration_seconds = duration

            existing_t = db.scalar(select(Transcript).where(Transcript.session_id == session_id))
            if existing_t:
                existing_t.raw_text = raw_text
                existing_t.cleaned_text = cleaned_text
                existing_t.segments_json = json.dumps(segments_data)
                existing_t.language = detected_language
            else:
                db.add(
                    Transcript(
                        session_id=session_id,
                        raw_text=raw_text,
                        cleaned_text=cleaned_text,
                        segments_json=json.dumps(segments_data),
                        language=detected_language,
                    )
                )

            existing_s = db.scalar(select(MeetingSummary).where(MeetingSummary.session_id == session_id))
            if existing_s:
                existing_s.summary_text = summary_text
                existing_s.announcements_json = json.dumps(extracted.announcements)
                existing_s.action_items_json = json.dumps(extracted.action_items)
                existing_s.deadlines_json = json.dumps(extracted.deadlines)
            else:
                db.add(
                    MeetingSummary(
                        session_id=session_id,
                        summary_text=summary_text,
                        announcements_json=json.dumps(extracted.announcements),
                        action_items_json=json.dumps(extracted.action_items),
                        deadlines_json=json.dumps(extracted.deadlines),
                    )
                )
            db.commit()

        for match in rule_matches:
            notified = False
            if match.notification:
                notified = await self.ntfy.send(
                    title=f"MeetMaker Rule [{match.severity.upper()}]: {match.phrase}",
                    message=f"{title}\n\nContext: {match.context}",
                    severity=match.severity,
                    tags=["bell"],
                )
            with self.session_factory() as db:
                record_event(
                    db,
                    session_id=session_id,
                    event_type="rule_triggered",
                    severity=match.severity,
                    message=f"Matched phrase '{match.phrase}'",
                    context=match.context,
                    notified=notified,
                )

        global_cfg = self.rules_engine.load_global()
        if global_cfg.get("notifications", {}).get("notify_on_completed", True):
            await self.ntfy.send(
                title=f"MeetMaker Ready: {title}",
                message=summary_text[:400],
                severity="info",
                tags=["white_check_mark"],
            )
