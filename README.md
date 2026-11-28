# MeetMaker

**Capture first. Understand later. Interrupt only when necessary.**

MeetMaker is a record-first, self-hosted meeting agent with optional real-time intelligence, built for lightweight VPS deployments (e.g., 4 vCPUs, 8 GB RAM, Debian 13, no GPU).

## Features (MVP)

- **FastAPI Orchestrator**: Session lifecycle state machine, SQLite persistence, and background worker queue.
- **Google Meet Automation**: Playwright + Chromium with persistent authenticated browser profiles (and a `MeetingProvider` base interface for future Zoom support).
- **Audio Capture Engine**: PulseAudio virtual null sink + FFmpeg AAC/M4A capture (16 kHz mono, 64 kbps) with periodic segmentation and silence/failure detection.
- **Deferred Transcription & Intelligence**: `faster-whisper` (`base`, `int8`, CPU, VAD) + small API-hosted LLM for transcript cleanup, summarization, announcements, deadlines, and action items.
- **Declarative Rules & `ntfy` Alerts**: `config/MEETINGRULES.md` + YAML profiles (`general-meeting`, `online-class`, `seminar`) and `ntfy` push notifications.
- **Mobile PWA**: Lightweight mobile-first control panel to submit meeting URLs, monitor sessions, inspect transcripts/summaries, and edit profiles.

## Quick Start (Local Development)

```bash
uv venv
uv pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000` for the Mobile PWA, or `http://localhost:8000/docs` for the OpenAPI docs.

## Deployment (Docker Compose on Debian 13)

```bash
cp .env.example .env
# Edit .env with your LLM API key, ntfy topic, etc.
docker compose up -d --build
```

## Running Tests

```bash
pytest
```
