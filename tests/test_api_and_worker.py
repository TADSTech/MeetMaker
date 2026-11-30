"""End-to-end API, URL validation, and deferred processing worker tests."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.config import Settings, get_settings
from app.core.session_manager import SessionManager
from app.database.models import Base, ProviderType, SessionStatus
from app.database.session import build_engine, get_db
from app.main import app
from app.providers.base import validate_meeting_url
from app.transcription.whisper import TranscriptSegment, TranscriptionResult
from app.workers.processor import ProcessingWorker


class FakeTranscriber:
    """Deterministic transcriber stub for unit tests."""

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        return TranscriptionResult(
            language="en",
            segments=[
                TranscriptSegment(
                    start=0.0,
                    end=4.5,
                    text="Important announcement: there will be a pop quiz on Friday.",
                ),
                TranscriptSegment(
                    start=4.5,
                    end=9.0,
                    text="Action item: submit by Friday at 5pm.",
                ),
            ],
        )


@pytest.fixture()
def test_env(tmp_path: Path):
    data_dir = tmp_path / "meetmaker_data"
    settings = Settings(
        _env_file=None,
        data_dir=data_dir,
        database_url=f"sqlite:///{(tmp_path / 'test.db').as_posix()}",
        config_dir=Path("config"),
        api_key="",
        ntfy_topic="",
        llm_api_key="",
        llm_fallback_api_key="",
    )
    settings.ensure_directories()
    engine = build_engine(settings.resolved_database_url)
    Base.metadata.create_all(bind=engine)
    TestSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    def override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_db] = override_get_db
    app.state.session_manager = SessionManager(settings=settings, session_factory=TestSessionLocal)

    yield settings, TestSessionLocal

    app.dependency_overrides.clear()


def test_validate_meeting_url():
    assert validate_meeting_url("https://meet.google.com/abc-defg-hij") == ProviderType.GOOGLE_MEET
    assert validate_meeting_url("https://zoom.us/j/1234567890") == ProviderType.ZOOM
    with pytest.raises(ValueError):
        validate_meeting_url("http://example.com/not-a-meeting")


def test_create_meeting_concurrency_and_duplicate_guards(test_env):
    settings, TestSessionLocal = test_env
    with TestClient(app) as client:
        app.state.session_manager = SessionManager(settings=settings, session_factory=TestSessionLocal)
        # Health check
        r = client.get("/health")
        assert r.status_code == 200
        assert r.json()["status"] == "ok"

        # Create first meeting (auto_start=False for deterministic test)
        r1 = client.post(
            "/api/meetings",
            json={
                "meeting_url": "https://meet.google.com/abc-defg-hij",
                "title": "Math Lecture",
                "mode": "record",
                "profile": "online-class",
                "auto_start": False,
            },
        )
        assert r1.status_code == 201
        data = r1.json()
        assert data["status"] == SessionStatus.CREATED.value

        # Second active meeting hits single-meeting concurrency limit (409)
        r2 = client.post(
            "/api/meetings",
            json={
                "meeting_url": "https://meet.google.com/xyz-pqrs-tuv",
                "auto_start": False,
            },
        )
        assert r2.status_code == 409

        # Stopping an orphaned active session (no background task) cancels it cleanly
        stop_resp = client.post(f"/api/meetings/{data['id']}/stop")
        assert stop_resp.status_code == 200
        assert stop_resp.json()["status"] == SessionStatus.CANCELLED.value


@pytest.mark.asyncio
async def test_upload_and_deferred_worker_pipeline(test_env):
    settings, TestSessionLocal = test_env
    with TestClient(app) as client:
        upload_resp = client.post(
            "/api/recordings/upload",
            data={"title": "CS101 Lecture", "profile": "online-class"},
            files={"file": ("lecture.m4a", b"fake-m4a-bytes", "audio/mp4")},
        )
        assert upload_resp.status_code == 201
        session_id = upload_resp.json()["id"]
        assert upload_resp.json()["status"] == SessionStatus.QUEUED.value

        # Run worker once with FakeTranscriber
        worker = ProcessingWorker(
            settings=settings,
            session_factory=TestSessionLocal,
            transcriber=FakeTranscriber(),
        )
        processed = await worker.process_next_job()
        assert processed is True

        # Verify transcript, summary, and rule event
        report_resp = client.get(f"/api/transcripts/{session_id}")
        assert report_resp.status_code == 200
        report = report_resp.json()
        assert report["status"] == SessionStatus.COMPLETED.value
        assert "pop quiz" in report["transcript"]["cleaned_text"].lower()
        assert report["summary"] is not None
        assert len(report["summary"]["action_items"]) >= 1

        detail_resp = client.get(f"/api/meetings/{session_id}")
        assert detail_resp.status_code == 200
        events = detail_resp.json()["events"]
        assert any(ev["event_type"] == "rule_triggered" for ev in events)
