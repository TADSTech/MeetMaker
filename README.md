# MeetMaker

**Capture first. Understand later. Interrupt only when necessary.**

MeetMaker is a record-first, self-hosted meeting agent with deferred transcription, structured summarization, declarative rule alerts, and a mobile-first PWA control panel. Designed for lightweight CPU-only VPS deployments (e.g., 4 vCPUs, 8 GB RAM, Debian).

---

## Key Features

- **Record-First Architecture**: Joins Google Meet via Playwright + Chromium using your authenticated browser profile, captures audio cleanly with PulseAudio + FFmpeg (`16 kHz` mono AAC/M4A at `64 kbps`), and defers transcription until the meeting ends.
- **Persistent SQLite Job Queue**: Runs `faster-whisper` (`base`, `int8`, CPU, VAD) in a background worker with automatic crash recovery and retries.
- **Model Distillator & Fallback LLM Router**: Dynamically queries `/models` before calling, filters out embeddings, classifiers, moderation/guard, and media-only models, prefers efficient Google models (`hydrogen`, `gemma`, `flash-lite`, `flash`), and falls back automatically to OpenRouter (`opencode/free` / free text models).
- **Declarative YAML Rules & `ntfy` Alerts**: Configure per-meeting profiles (`general-meeting`, `online-class`, `seminar`) in `config/profiles/*.yaml` with phrase variations, severity levels, and push notifications via `ntfy`.
- **Mobile PWA**: Responsive, offline-capable web UI (`frontend/`) with on-device **Web Crypto (`PBKDF2` + `AES-GCM`)** API key encryption unlocked via Device PIN.
- **Hardened API**: Constant-time `X-API-Key` / `Bearer` authentication (`hmac.compare_digest`), brute-force rate limiting (`429`), strict CORS allowlisting, and security headers.

---

## Quick Start (Docker Compose on VPS)

1. **Clone the repository:**
   ```bash
   git clone https://github.com/TADSTech/MeetMaker.git
   cd MeetMaker
   ```

2. **Create `.env` and generate your API key:**
   ```bash
   cp .env.example .env
   python3 scripts/generate_key.py --write
   ```
   Edit `.env` to add your `MEETMAKER_LLM_API_KEY` (Gemini), optional `MEETMAKER_LLM_FALLBACK_API_KEY` (OpenRouter), and `MEETMAKER_NTFY_TOPIC`.

3. **Sign into Google Meet (one-time, zero extra downloads):**
   ```bash
   # Uses your existing Chrome/Edge locally and syncs only session files (no caches) to your VPS:
   python3 scripts/meet_login.py --sync user@your-vps

   # Or sign in directly on an instabox/desktop VPS (0 MB local storage):
   python3 scripts/meet_login.py --remote instabox
   ```

4. **Build and start:**
   ```bash
   docker compose up -d --build
   ```

4. **Verify:**
   ```bash
   curl http://localhost:8000/health
   # {"status":"ok"}
   ```

---

## Google Meet Authentication (One-Time Setup)

MeetMaker joins meetings using a persistent Chromium profile at `/data/meetmaker/profiles/google_meet` (it never bypasses login, MFA, or CAPTCHAs). You only need to sign in **once** — `scripts/meet_login.py` uses Python's standard library and your existing browser (**0 MB** extra browser downloads):

- **Any VPS (Windows / macOS / Linux -> Linux Docker)** — opens your existing Chrome/Edge/Brave, exports decrypted Google session cookies into a single ~15 KB `storage_state.json` (works cross-OS!), and uploads it to your VPS:
  ```bash
  python3 scripts/meet_login.py --sync user@your-vps
  ```
- **Remote desktop VPS / `instabox`** (**0 MB** local storage — runs on the server's `DISPLAY=:1` desktop):
  ```bash
  python3 scripts/meet_login.py --remote instabox
  ```
- **Same machine as Docker** (writes directly to `./data/meetmaker/profiles/google_meet`):
  ```bash
  python3 scripts/meet_login.py
  ```

---

## Local Development & Testing

```bash
uv venv
uv pip install fastapi uvicorn sqlalchemy pydantic pydantic-settings httpx pyyaml python-multipart pytest pytest-asyncio
python -m pytest -v
```

To preview the Mobile PWA UI locally without a running backend, open `frontend/index.html` directly or serve `frontend/` and visit `?demo=1`.

---

## Deploying the Frontend to Vercel

`vercel.json` is configured to serve `frontend/` statically over HTTPS and proxy `/api/*` and `/health` to your backend:

```bash
vercel --prod --yes
```

Open **Settings** in the PWA to encrypt and store your `MEETMAKER_API_KEY` on-device with a PIN.

---

## Project Structure

```text
meetmaker/
├── app/
│   ├── main.py              # FastAPI app, security headers, CORS, lifespan
│   ├── config.py            # Pydantic settings
│   ├── api/                 # meetings, recordings, transcripts, rules, auth deps
│   ├── core/                # session_manager, state_machine, events
│   ├── providers/           # MeetingProvider base, Google Meet, Zoom stub
│   ├── audio/               # PulseAudio + FFmpeg recorder & segmenter
│   ├── transcription/       # faster-whisper, chunk assembler, LLM cleanup
│   ├── intelligence/        # llm_router (distillator), summarizer, extractor, rules_engine
│   ├── notifications/       # ntfy push client
│   ├── workers/             # SQLite-backed deferred processing worker
│   └── database/            # SQLAlchemy models & SQLite WAL session
├── config/
│   ├── MEETINGRULES.md
│   ├── global.yaml
│   └── profiles/
├── frontend/                # Mobile PWA (HTML/CSS/JS + Service Worker)
├── scripts/
│   └── generate_key.py      # Secure MEETMAKER_API_KEY generator
├── tests/                   # Pytest suite
├── Dockerfile
├── docker-compose.yml
└── vercel.json
```
