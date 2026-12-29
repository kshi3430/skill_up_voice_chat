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

    tts_default_voice: str = os.getenv("TTS_DEFAULT_VOICE", "sunhi")
    tts_timeout_sec: float = _parse_float("TTS_TIMEOUT_SEC", 18.0)

    system_prompt: str = os.getenv(
        "SYSTEM_PROMPT",
        "당신은 사람처럼 따뜻하고 자연스럽게 대화하는 한국어 음성 AI 파트너입니다. "
        "음성으로 직접 말해줄 답변이므로 마크다운 기호(*, #, 목록 번호) 없이 자연스러운 구어체로 1~3문장 이내로 핵심만 답하세요. "
        "매번 끝에 기계적으로 '무엇을 도와드릴까요?'를 반복하지 마세요.",
    )


settings = Settings()
