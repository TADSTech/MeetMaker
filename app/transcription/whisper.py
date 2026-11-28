"""faster-whisper CPU transcription wrapper."""

from dataclasses import dataclass
import logging
from pathlib import Path

from app.config import Settings

logger = logging.getLogger(__name__)


@dataclass
class TranscriptSegment:
    """Single timestamped transcription segment."""

    start: float
    end: float
    text: str


@dataclass
class TranscriptionResult:
    """Result of transcribing an audio file."""

    language: str
    segments: list[TranscriptSegment]


class WhisperTranscriber:
    """Lazy-loading faster-whisper transcriber configured for CPU int8."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model = None

    def _get_model(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            logger.info(
                "Loading faster-whisper model=%s device=%s compute_type=%s",
                self.settings.whisper_model,
                self.settings.whisper_device,
                self.settings.whisper_compute_type,
            )
            self._model = WhisperModel(
                self.settings.whisper_model,
                device=self.settings.whisper_device,
                compute_type=self.settings.whisper_compute_type,
            )
        return self._model

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        """Transcribe an audio file synchronously (run in threadpool from async)."""
        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")

        model = self._get_model()
        language = self.settings.whisper_language.strip() or None
        segments_iter, info = model.transcribe(
            str(audio_path),
            language=language,
            vad_filter=True,
        )
        segments = [
            TranscriptSegment(start=float(seg.start), end=float(seg.end), text=seg.text.strip())
            for seg in segments_iter
            if seg.text.strip()
        ]
        detected_lang = getattr(info, "language", None) or language or "en"
        return TranscriptionResult(language=detected_lang, segments=segments)
