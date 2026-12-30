from __future__ import annotations

import gc
import io
import itertools
import logging
import os
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import av
import numpy as np

from app.config import settings

logger = logging.getLogger(__name__)

# Windows os.add_dll_directory 핸들이 GC로 해제되지 않도록 모듈 전역에 유지
_WINDOWS_DLL_HANDLES: list[Any] = []
_WINDOWS_DLL_REGISTERED = False


def _register_windows_cuda_dlls() -> None:
    """pip로 설치된 nvidia-cublas-cu12 / nvidia-cudnn-cu12 DLL 경로를 자동 등록."""
    global _WINDOWS_DLL_REGISTERED
    if _WINDOWS_DLL_REGISTERED or sys.platform != "win32":
        return
    _WINDOWS_DLL_REGISTERED = True

    candidate_bins: list[Path] = []
    for entry in sys.path:
        if not entry:
            continue
        nvidia_root = Path(entry) / "nvidia"
        if nvidia_root.is_dir():
            for bin_dir in nvidia_root.glob("*/bin"):
                if bin_dir.is_dir():
                    candidate_bins.append(bin_dir.resolve())

    if not candidate_bins:
        return

    current_path = os.environ.get("PATH", "")
    added_paths: list[str] = []
    for bin_dir in candidate_bins:
        bin_str = str(bin_dir)
        if hasattr(os, "add_dll_directory"):
            try:
                handle = os.add_dll_directory(bin_str)
                _WINDOWS_DLL_HANDLES.append(handle)
            except OSError:
                pass
        if bin_str not in current_path:
            added_paths.append(bin_str)

    if added_paths:
        os.environ["PATH"] = os.pathsep.join([*added_paths, current_path])
        logger.info("Registered Windows NVIDIA DLL directories: %s", added_paths)


class AudioDecodeError(ValueError):
    """업로드된 오디오 바이트를 디코딩할 수 없을 때 발생하는 예외."""


def decode_audio_bytes(raw_bytes: bytes, sampling_rate: int = 16000) -> np.ndarray:
    """PyAV 버전(12~18+)에 관계없이 브라우저 녹음 오디오를 16kHz mono float32 파형으로 디코딩.

    faster-whisper 내장 decode_audio()는 av.open(..., metadata_errors="ignore")를 고정 호출해
    최신 PyAV(av>=14~18)에서 TypeError가 발생하므로 직접 디코딩해 ndarray로 전달한다.
    """
    if not raw_bytes:
        raise AudioDecodeError("빈 오디오 데이터입니다.")

    buf = io.BytesIO(raw_bytes)
    try:
        try:
            container = av.open(buf, mode="r", metadata_errors="ignore")
        except TypeError:
            buf.seek(0)
            container = av.open(buf, mode="r")
    except Exception as exc:
        raise AudioDecodeError("오디오 형식을 읽을 수 없거나 녹음이 너무 짧습니다.") from exc

    resampler = av.audio.resampler.AudioResampler(
        format="s16",
        layout="mono",
        rate=sampling_rate,
    )
    chunks: list[np.ndarray] = []

    try:
        with container:
            if not container.streams.audio:
                raise AudioDecodeError("오디오 트랙이 포함되어 있지 않습니다.")

            fifo = av.audio.fifo.AudioFifo()
            iterator = iter(container.decode(audio=0))

            def _safe_frames():
                while True:
                    try:
                        yield next(iterator)
                    except StopIteration:
                        break
                    except av.FFmpegError:
                        continue

            def _grouped_frames():
                for frame in _safe_frames():
                    frame.pts = None
                    fifo.write(frame)
                    if fifo.samples >= 500000:
                        yield fifo.read()
                if fifo.samples > 0:
                    yield fifo.read()

            for frame in itertools.chain(_grouped_frames(), [None]):
                for resampled in resampler.resample(frame):
                    arr = resampled.to_ndarray()
                    if arr.size > 0:
                        chunks.append(arr.reshape(-1))
    except AudioDecodeError:
        raise
    except Exception as exc:
        raise AudioDecodeError("오디오 디코딩 중 오류가 발생했습니다. 다시 녹음해 주세요.") from exc
    finally:
        del resampler
        gc.collect()

    if not chunks:
        return np.zeros((0,), dtype=np.float32)

    return np.concatenate(chunks).astype(np.float32) / 32768.0


@dataclass
class TranscriptionResult:
    text: str
    language: str
    duration_sec: float
    elapsed_sec: float


class STTService:
    """faster-whisper 기반 한·베트남어 음성 인식 서비스 (CUDA 자동 감지 + CPU int8 폴백)."""

    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()
        self._resolved_device: Optional[str] = None
        self._resolved_compute_type: Optional[str] = None
        self._load_error: Optional[str] = None
        self._fallback_reason: Optional[str] = None

    def _resolve_device(self, force_cpu: bool = False) -> tuple[str, str]:
        _register_windows_cuda_dlls()

        if force_cpu:
            return "cpu", "int8"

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

    def _instantiate_whisper(self, device: str, compute_type: str):
        from faster_whisper import WhisperModel

        try:
            return WhisperModel(
                settings.whisper_model,
                device=device,
                compute_type=compute_type,
            )
        except Exception as exc:
            # 외부 네트워크가 차단된 시연 환경을 대비해 로컬 캐시 전용으로 재시도
            logger.warning(
                "Whisper online load failed (%s). Retrying with local_files_only=True.",
                exc,
            )
            try:
                return WhisperModel(
                    settings.whisper_model,
                    device=device,
                    compute_type=compute_type,
                    local_files_only=True,
                )
            except Exception:
                raise exc

    def _load_model_locked(self, force_cpu: bool = False) -> None:
        device, compute_type = self._resolve_device(force_cpu=force_cpu)
        logger.info(
            "Loading Whisper model=%s device=%s compute_type=%s",
            settings.whisper_model,
            device,
            compute_type,
        )
        try:
            self._model = self._instantiate_whisper(device=device, compute_type=compute_type)
            self._resolved_device = device
            self._resolved_compute_type = compute_type
            self._load_error = None
        except Exception as exc:
            if device == "cuda" and not force_cpu:
                logger.warning("CUDA Whisper load failed (%s). Falling back to CPU int8.", exc)
                self._fallback_reason = f"CUDA 로드 실패로 CPU 전환됨: {exc}"
                self._model = self._instantiate_whisper(device="cpu", compute_type="int8")
                self._resolved_device = "cpu"
                self._resolved_compute_type = "int8"
                self._load_error = None
                return

            self._load_error = str(exc)
            logger.exception("Failed to load Whisper model")
            raise

    def ensure_loaded(self) -> None:
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            self._load_model_locked(force_cpu=False)

    def status_label(self) -> str:
        if self._model is not None:
            return "ready"
        if self._load_error:
            return "error"
        return "not_loaded"

    def status(self) -> dict[str, Any]:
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
            "beam_size": settings.whisper_beam_size,
            "error": self._load_error,
            "fallback_reason": self._fallback_reason,
        }

    def _run_transcribe_locked(
        self,
        waveform: np.ndarray,
        language: str,
        initial_prompt: str | None = None,
        beam_size: int | None = None,
    ) -> tuple[str, str, float]:
        assert self._model is not None
        active_beam = max(1, int(beam_size if beam_size is not None else settings.whisper_beam_size))
        segments, info = self._model.transcribe(
            waveform,
            language=language,
            initial_prompt=initial_prompt,
            beam_size=active_beam,
            condition_on_previous_text=False,
            no_speech_threshold=0.6,
            log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
            vad_filter=True,
            vad_parameters={
                "threshold": 0.5,
                "min_speech_duration_ms": 200,
                "min_silence_duration_ms": 400,
            },
        )
        valid_texts: list[str] = []
        for seg in segments:
            t = seg.text.strip()
            if not t:
                continue
            if getattr(seg, "no_speech_prob", 0.0) > 0.75:
                continue
            if getattr(seg, "avg_logprob", 0.0) < -1.35:
                continue
            valid_texts.append(t)

        text = " ".join(valid_texts).strip()
        detected_lang = getattr(info, "language", language)
        duration_sec = float(getattr(info, "duration", len(waveform) / 16000.0))
        return text, detected_lang, duration_sec

    def transcribe_bytes(
        self,
        raw_bytes: bytes,
        language: str = "ko",
        initial_prompt: str | None = None,
        beam_size: int | None = None,
    ) -> TranscriptionResult:
        start = time.perf_counter()
        waveform = decode_audio_bytes(raw_bytes, sampling_rate=16000)
        duration_sec = len(waveform) / 16000.0

        # 0.15초 미만 또는 미세 노이즈 수준 무음 필터링 (환각 방지)
        peak = float(np.max(np.abs(waveform))) if len(waveform) > 0 else 0.0
        rms = float(np.sqrt(np.mean(waveform * waveform))) if len(waveform) > 0 else 0.0
        if len(waveform) < 2400 or peak < 0.012 or rms < 0.002:
            return TranscriptionResult(
                text="",
                language=language,
                duration_sec=duration_sec,
                elapsed_sec=time.perf_counter() - start,
            )

        self.ensure_loaded()

        with self._lock:
            try:
                text, detected_lang, duration_sec = self._run_transcribe_locked(
                    waveform=waveform,
                    language=language,
                    initial_prompt=initial_prompt,
                    beam_size=beam_size,
                )
            except RuntimeError as exc:
                if self._resolved_device == "cuda":
                    logger.warning(
                        "CUDA inference failed (%s). Reloading Whisper on CPU int8 and retrying.",
                        exc,
                    )
                    self._fallback_reason = f"CUDA 추론 오류로 CPU 전환됨: {exc}"
                    self._model = None
                    self._load_model_locked(force_cpu=True)
                    text, detected_lang, duration_sec = self._run_transcribe_locked(
                        waveform=waveform,
                        language=language,
                        initial_prompt=initial_prompt,
                        beam_size=beam_size,
                    )
                else:
                    raise

        return TranscriptionResult(
            text=text,
            language=detected_lang,
            duration_sec=duration_sec,
            elapsed_sec=time.perf_counter() - start,
        )


stt_service = STTService()
