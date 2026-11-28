"""Application configuration and logging setup."""

import logging
from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_prefix="MEETMAKER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = "development"
    data_dir: Path = Path("./data/meetmaker")
    database_url: str = ""
    config_dir: Path = Path("./config")
    host: str = "0.0.0.0"
    port: int = 8000

    api_key: str = ""
    vps_ip: str = ""
    cors_origins: str = ""
    max_concurrent_meetings: int = 1

    # Audio capture
    pulse_sink: str = "meetmaker_sink"
    audio_sample_rate: int = 16000
    audio_channels: int = 1
    audio_bitrate: str = "64k"
    segment_seconds: int = 300

    # Transcription (faster-whisper)
    whisper_model: str = "base"
    whisper_compute_type: str = "int8"
    whisper_device: str = "cpu"
    whisper_language: str = ""

    # Primary LLM (Gemini OpenAI-compatible or any OpenAI-compatible endpoint)
    llm_api_base: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    llm_api_key: str = ""
    llm_model: str = "gemma-3-27b-it"
    llm_preferred_families: str = "hydrogen,gemma,flash-lite,flash"

    # Fallback LLM (OpenRouter / opencode/free)
    llm_fallback_api_base: str = "https://openrouter.ai/api/v1"
    llm_fallback_api_key: str = ""
    llm_fallback_model: str = "opencode/free"

    # Notifications (ntfy)
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    ntfy_token: str = ""

    # Worker polling & reliability
    worker_poll_interval: float = 2.0
    max_job_attempts: int = 3
    retention_days: int = 30

    @property
    def resolved_database_url(self) -> str:
        """Return explicit database URL or default SQLite path inside data_dir."""
        if self.database_url:
            return self.database_url
        db_path = self.data_dir.resolve() / "meetmaker.db"
        return f"sqlite:///{db_path.as_posix()}"

    @property
    def recordings_dir(self) -> Path:
        return self.data_dir / "recordings"

    @property
    def profiles_dir(self) -> Path:
        return self.data_dir / "profiles"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure_directories(self) -> None:
        """Create required persistent storage directories if they do not exist."""
        for directory in (
            self.data_dir,
            self.recordings_dir,
            self.profiles_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def configure_logging(settings: Settings) -> None:
    """Configure root logging to stdout and a rotating-ready log file."""
    settings.ensure_directories()
    log_file = settings.logs_dir / "meetmaker.log"
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        logging.FileHandler(log_file, encoding="utf-8"),
    ]
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        handlers=handlers,
        force=True,
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
