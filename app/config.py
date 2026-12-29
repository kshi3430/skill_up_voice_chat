from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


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


@dataclass(frozen=True)
class Settings:
    host: str = os.getenv("HOST", "127.0.0.1")
    port: int = _parse_int("PORT", 8000)

    whisper_model: str = os.getenv("WHISPER_MODEL", "large-v3-turbo")
    whisper_device: str = os.getenv("WHISPER_DEVICE", "auto")
    whisper_compute_type: str = os.getenv("WHISPER_COMPUTE_TYPE", "auto")
    whisper_language: str = os.getenv("WHISPER_LANGUAGE", "ko").strip()
    max_audio_bytes: int = _parse_int("MAX_AUDIO_MB", 20) * 1024 * 1024

    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
    ollama_timeout_sec: float = _parse_float("OLLAMA_TIMEOUT_SEC", 120.0)
    max_history_messages: int = _parse_int("MAX_HISTORY_MESSAGES", 16)

    system_prompt: str = os.getenv(
        "SYSTEM_PROMPT",
        "당신은 친절하고 명확하게 답변하는 한국어 음성 AI 어시스턴트입니다. 사용자의 질문에 핵심 위주로 간결하고 자연스럽게 답하세요.",
    )


settings = Settings()
