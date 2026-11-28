"""Unit tests for audio command builder, transcript assembler, LLM fallbacks, ntfy, and API auth."""

from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app.api.deps import reset_auth_rate_limiter
from app.audio.capture import build_pulse_capture_command
from app.config import Settings, get_settings
from app.core.session_manager import SessionManager
from app.database.models import Base
from app.database.session import build_engine, get_db
from app.intelligence.extractor import extract_meeting_info
from app.intelligence.summarizer import summarize_transcript
from app.main import app
from app.notifications.ntfy import NtfyClient
from app.transcription.assembler import assemble_segments, format_timestamp
from app.transcription.cleanup import cleanup_transcript
from app.transcription.whisper import TranscriptSegment


def test_build_pulse_capture_command():
    out_path = Path("/data/meetmaker/recordings/abc.m4a")
    cmd = build_pulse_capture_command(
        output_path=out_path,
        pulse_sink="meetmaker_sink",
        sample_rate=16000,
        channels=1,
        bitrate="64k",
    )
    assert cmd[0] == "ffmpeg"
    assert "meetmaker_sink.monitor" in cmd
    assert "aac" in cmd
    assert "64k" in cmd
    assert cmd[-1] == str(out_path)


def test_assemble_segments_with_offsets():
    assert format_timestamp(65) == "01:05"
    assert format_timestamp(3661) == "01:01:01"

    raw_text, segments = assemble_segments([
        (0.0, [TranscriptSegment(start=1.0, end=3.0, text="Hello world")]),
        (300.0, [TranscriptSegment(start=2.5, end=5.0, text="Second chunk")]),
    ])
    assert "[00:01] Hello world" in raw_text
    assert "[05:02] Second chunk" in raw_text
    assert segments[1]["start"] == 302.5


@pytest.mark.asyncio
async def test_llm_fallbacks_without_api_key(tmp_path: Path):
    settings = Settings(_env_file=None, data_dir=tmp_path, llm_api_key="", llm_fallback_api_key="")
    raw = "[00:01]  Important   announcement:   exam on Monday.\n[00:10] Action item: send slides."
    cleaned = await cleanup_transcript(settings, raw)
    assert "[00:01] Important announcement: exam on Monday." in cleaned

    summary = await summarize_transcript(settings, cleaned, title="Weekly Sync")
    assert "Weekly Sync" in summary

    extracted = await extract_meeting_info(settings, cleaned)
    assert any("announcement" in a.lower() for a in extracted.announcements)
    assert any("action item" in i.lower() for i in extracted.action_items)


@pytest.mark.asyncio
async def test_ntfy_client_disabled_and_enabled(monkeypatch, tmp_path: Path):
    disabled = NtfyClient(Settings(data_dir=tmp_path, ntfy_topic=""))
    assert disabled.enabled is False
    assert await disabled.send("Test", "Hello") is False

    captured = {}

    class MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return None

        async def post(self, url, content, headers):
            captured["url"] = url
            captured["content"] = content
            captured["headers"] = headers
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)
    enabled = NtfyClient(Settings(data_dir=tmp_path, ntfy_url="https://ntfy.sh", ntfy_topic="my-topic"))
    assert await enabled.send("Alert", "Quiz announced", severity="critical", tags=["bell"]) is True
    assert captured["url"] == "https://ntfy.sh/my-topic"
    assert captured["headers"]["Priority"] == "5"
    assert captured["headers"]["Tags"] == "bell"


def test_api_key_authentication_and_rules_endpoints(tmp_path: Path):
    reset_auth_rate_limiter()
    settings = Settings(
        _env_file=None,
        data_dir=tmp_path,
        database_url=f"sqlite:///{(tmp_path / 'auth.db').as_posix()}",
        config_dir=Path("config"),
        api_key="secret-token",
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

    try:
        with TestClient(app) as client:
            assert client.get("/api/meetings").status_code == 401
            assert client.get("/api/meetings", headers={"X-API-Key": "wrong"}).status_code == 401
            assert client.get("/api/meetings", headers={"X-API-Key": "secret-token"}).status_code == 200
            profiles = client.get("/api/rules/profiles", headers={"Authorization": "Bearer secret-token"})
            assert profiles.status_code == 200
            assert len(profiles.json()) >= 3

            # Verify brute-force rate limiter triggers 429 after 5 failed attempts
            for _ in range(5):
                client.get("/api/meetings", headers={"X-API-Key": "bad"})
            assert client.get("/api/meetings", headers={"X-API-Key": "bad"}).status_code == 429
    finally:
        reset_auth_rate_limiter()
        app.dependency_overrides.clear()
