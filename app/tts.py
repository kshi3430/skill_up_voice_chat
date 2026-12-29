from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class VoicePreset:
    key: str
    label: str
    voice_id: str
    rate: str
    pitch: str


# 실측 검증을 통과한 자연스러운 뉴럴 보이스 프리셋 (기계음 느낌을 줄이기 위해 일상 대화 호흡으로 rate/pitch 미세 튜닝)
VOICE_PRESETS: dict[str, VoicePreset] = {
    "sunhi": VoicePreset(
        key="sunhi",
        label="선희 (자연스러운 여성)",
        voice_id="ko-KR-SunHiNeural",
        rate="+4%",
        pitch="-2Hz",
    ),
    "injoon": VoicePreset(
        key="injoon",
        label="인준 (차분한 남성)",
        voice_id="ko-KR-InJoonNeural",
        rate="+4%",
        pitch="-1Hz",
    ),
    "brian": VoicePreset(
        key="brian",
        label="브라이언 (부드러운 대화형 남성)",
        voice_id="en-US-BrianMultilingualNeural",
        rate="+3%",
        pitch="+0Hz",
    ),
    "ava": VoicePreset(
        key="ava",
        label="아바 (감성 대화형 여성)",
        voice_id="en-US-AvaMultilingualNeural",
        rate="+3%",
        pitch="+0Hz",
    ),
}

FALLBACK_ORDER = ["sunhi", "injoon"]


class TTSServiceError(RuntimeError):
    """TTS 음성 합성 실패 시 사용자 안내 가능한 오류."""


_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_MD_SYMBOLS_RE = re.compile(r"[*_~#>|]+")
_LIST_PREFIX_RE = re.compile(r"(?m)^\s*(?:[-•]|\d+[.)])\s*")
# 이모지 및 읽기에 부자연스러운 장식 특수문자 제거
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")


def clean_text_for_speech(text: str, max_chars: int = 900) -> str:
    """마크다운·코드·기호를 제거하고 사람이 읽듯 자연스러운 구어 호흡 문장으로 정제."""
    cleaned = _CODE_BLOCK_RE.sub(" ", text or "")
    cleaned = _MD_LINK_RE.sub(r"\1", cleaned)
    cleaned = _URL_RE.sub(" 링크 ", cleaned)
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _LIST_PREFIX_RE.sub("", cleaned)
    cleaned = _MD_SYMBOLS_RE.sub(" ", cleaned)
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\n", ", ")
    cleaned = re.sub(r"(,\s*){2,}", ", ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,")

    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "."
    return cleaned


@dataclass
class SynthesisResult:
    audio_bytes: bytes
    voice_key: str
    voice_id: str
    elapsed_sec: float


class TTSService:
    """edge-tts 기반 한국어 뉴럴 음성 합성 서비스 (타임아웃 및 보이스 자동 폴백 포함)."""

    def list_presets(self) -> list[dict[str, str]]:
        return [
            {"key": p.key, "label": p.label, "voice_id": p.voice_id}
            for p in VOICE_PRESETS.values()
        ]

    def resolve_preset(self, voice_key: str | None) -> VoicePreset:
        key = (voice_key or settings.tts_default_voice or "sunhi").strip().lower()
        return VOICE_PRESETS.get(key, VOICE_PRESETS["sunhi"])

    async def _synthesize_once(self, text: str, preset: VoicePreset) -> bytes:
        import edge_tts

        comm = edge_tts.Communicate(
            text=text,
            voice=preset.voice_id,
            rate=preset.rate,
            pitch=preset.pitch,
        )
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        if not buf:
            raise TTSServiceError("음성 오디오 데이터가 생성되지 않았습니다.")
        return bytes(buf)

    async def synthesize(self, raw_text: str, voice_key: str | None = None) -> SynthesisResult:
        spoken_text = clean_text_for_speech(raw_text)
        if not spoken_text:
            raise TTSServiceError("읽을 수 있는 텍스트 내용이 없습니다.")

        primary = self.resolve_preset(voice_key)
        candidates: list[VoicePreset] = [primary]
        for fb_key in FALLBACK_ORDER:
            if fb_key != primary.key:
                candidates.append(VOICE_PRESETS[fb_key])

        start = time.perf_counter()
        last_exc: Exception | None = None
        for idx, preset in enumerate(candidates):
            try:
                audio_bytes = await asyncio.wait_for(
                    self._synthesize_once(spoken_text, preset),
                    timeout=settings.tts_timeout_sec,
                )
                elapsed = time.perf_counter() - start
                if idx > 0:
                    logger.warning(
                        "Primary TTS voice '%s' failed; succeeded with fallback '%s'",
                        primary.voice_id,
                        preset.voice_id,
                    )
                return SynthesisResult(
                    audio_bytes=audio_bytes,
                    voice_key=preset.key,
                    voice_id=preset.voice_id,
                    elapsed_sec=elapsed,
                )
            except Exception as exc:
                last_exc = exc
                logger.warning("TTS synthesis attempt failed (voice=%s): %s", preset.voice_id, exc)

        raise TTSServiceError(f"음성 합성에 실패했습니다: {last_exc}") from last_exc

    def status(self) -> dict[str, Any]:
        default_preset = self.resolve_preset(None)
        return {
            "engine": "edge-tts",
            "default_voice": default_preset.key,
            "voices": self.list_presets(),
        }


tts_service = TTSService()
