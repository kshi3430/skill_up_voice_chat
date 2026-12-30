from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_int(key: str, default: int) -> int:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _parse_float(key: str, default: float) -> float:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _parse_bool(key: str, default: bool) -> bool:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "y", "on")


def _parse_csv(key: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    return items if items else default


def _parse_keep_alive(key: str, default: int | str = -1) -> int | str:
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return default
    val = raw.strip()
    try:
        return int(val)
    except ValueError:
        return val


@dataclass(frozen=True)
class Settings:
    # Server & Security
    host: str = os.getenv("HOST", "0.0.0.0")
    port: int = _parse_int("PORT", 8000)
    cors_origins: tuple[str, ...] = _parse_csv("CORS_ORIGINS", ("*",))
    preload_models_on_startup: bool = _parse_bool("PRELOAD_MODELS_ON_STARTUP", True)

    # STT (faster-whisper)
    whisper_model: str = os.getenv("WHISPER_MODEL", "large-v3-turbo")
    whisper_device: str = os.getenv("WHISPER_DEVICE", "auto")
    whisper_compute_type: str = os.getenv("WHISPER_COMPUTE_TYPE", "auto")
    whisper_beam_size: int = max(1, _parse_int("WHISPER_BEAM_SIZE", 1))
    max_audio_bytes: int = _parse_int("MAX_AUDIO_MB", 20) * 1024 * 1024

    # LLM (Ollama)
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "gemma3:12b")
    ollama_keep_alive: int | str = _parse_keep_alive("OLLAMA_KEEP_ALIVE", -1)
    ollama_timeout_sec: float = _parse_float("OLLAMA_TIMEOUT_SEC", 55.0)
    ollama_num_ctx: int = _parse_int("OLLAMA_NUM_CTX", 4096)
    ollama_num_predict: int = _parse_int("OLLAMA_NUM_PREDICT", 768)

    # TTS (edge-tts — 로컬 VRAM 0GB, 장애 시 Google HTTP MP3 및 무음 WAV 자동 폴백)
    tts_voice_ko: str = os.getenv("TTS_VOICE_KO", "ko-KR-SunHiNeural")
    tts_voice_vi: str = os.getenv("TTS_VOICE_VI", "vi-VN-HoaiMyNeural")
    tts_timeout_sec: float = _parse_float("TTS_TIMEOUT_SEC", 15.0)
    tts_http_fallback: bool = _parse_bool("TTS_HTTP_FALLBACK", True)

    # Data paths (CPU 인메모리 RAG & 가상 인력풀)
    data_dir: Path = BASE_DIR / "data"
    agri_dict_path: Path = BASE_DIR / "data" / "gyeongbuk_dialect_agri.json"
    safety_manuals_path: Path = BASE_DIR / "data" / "safety_manuals.json"
    mock_workers_path: Path = BASE_DIR / "data" / "mock_workers.json"


settings = Settings()
