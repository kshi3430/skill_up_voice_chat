from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Optional

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class TranscriptionResult:
    text: str
    language: str
    duration_sec: float
    elapsed_sec: float


class STTService:
    """faster-whisper 기반 음성 인식 서비스 (GPU 자동 감지 및 지연 로딩)."""

    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()
        self._resolved_device: Optional[str] = None
        self._resolved_compute_type: Optional[str] = None
        self._load_error: Optional[str] = None

    def _resolve_device(self) -> tuple[str, str]:
        device = settings.whisper_device.lower()
        compute_type = settings.whisper_compute_type.lower()

        if device == "auto":
            try:
                import ctranslate2

                cuda_count = ctranslate2.get_cuda_device_count()
                device = "cuda" if cuda_count > 0 else "cpu"
            except Exception:
                device = "cpu"

        if compute_type == "auto":
            compute_type = "float16" if device == "cuda" else "int8"

        return device, compute_type

    def ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            try:
                from faster_whisper import WhisperModel

                device, compute_type = self._resolve_device()
                logger.info(
                    "Loading Whisper model=%s device=%s compute_type=%s",
                    settings.whisper_model,
                    device,
                    compute_type,
                )
                self._model = WhisperModel(
                    settings.whisper_model,
                    device=device,
                    compute_type=compute_type,
                )
                self._resolved_device = device
                self._resolved_compute_type = compute_type
                self._load_error = None
            except Exception as exc:
                self._load_error = str(exc)
                logger.exception("Failed to load Whisper model")
                raise

    def status(self) -> dict:
        device, compute_type = (
            (self._resolved_device, self._resolved_compute_type)
            if self._resolved_device
            else self._resolve_device()
        )
        return {
            "loaded": self._model is not None,
            "model": settings.whisper_model,
            "device": device,
            "compute_type": compute_type,
            "language": settings.whisper_language or "auto",
            "error": self._load_error,
        }

    def transcribe_file(self, file_path: str) -> TranscriptionResult:
        self.ensure_loaded()
        assert self._model is not None

        start = time.perf_counter()
        language = settings.whisper_language or None
        segments, info = self._model.transcribe(
            file_path,
            language=language,
            beam_size=5,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
        )
        text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        elapsed = time.perf_counter() - start
        return TranscriptionResult(
            text=text,
            language=getattr(info, "language", settings.whisper_language or "unknown"),
            duration_sec=float(getattr(info, "duration", 0.0)),
            elapsed_sec=elapsed,
        )


stt_service = STTService()
