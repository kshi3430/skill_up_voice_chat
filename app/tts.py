from __future__ import annotations

import asyncio
import base64
import io
import logging
import re
import wave

from app.config import settings

logger = logging.getLogger(__name__)

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_SYMBOLS_RE = re.compile(r"[*_~#>|]+")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")


def clean_text_for_speech(text: str, max_chars: int = 800) -> str:
    """마크다운·이모지 기호를 제거하고 TTS가 자연스럽게 읽도록 정리."""
    cleaned = _CODE_BLOCK_RE.sub(" ", text or "")
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_SYMBOLS_RE.sub(" ", cleaned)
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\n", ", ")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,")
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "."
    return cleaned


def make_silent_wav_base64(duration_sec: float = 0.25, sample_rate: int = 16000) -> str:
    """edge-tts 네트워크 단절·타임아웃 시 API가 500으로 죽지 않게 반환하는 짧은 무음 WAV data URI."""
    num_samples = max(1600, int(sample_rate * duration_sec))
    pcm_bytes = b"\x00\x00" * num_samples
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:audio/wav;base64,{b64}"


class TTSService:
    """edge-tts 기반 한·베트남어 뉴럴 음성 합성 서비스 (VRAM 0GB, 오프라인 무음 WAV 자동 폴백)."""

    def _voice_candidates(self, lang: str) -> list[str]:
        if lang == "vi":
            primary = settings.tts_voice_vi
            fallback = "vi-VN-NamMinhNeural"
        else:
            primary = settings.tts_voice_ko
            fallback = "ko-KR-InJoonNeural"
        return [primary] if primary == fallback else [primary, fallback]

    async def _synthesize_once(self, text: str, voice_id: str) -> bytes:
        import edge_tts

        comm = edge_tts.Communicate(text=text, voice=voice_id, rate="+3%")
        buf = bytearray()
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                buf.extend(chunk["data"])
        if not buf:
            raise RuntimeError("Empty audio buffer from edge-tts")
        return bytes(buf)

    async def synthesize_base64(self, raw_text: str, lang: str = "ko") -> str:
        """정상 시 data:audio/mpeg;base64,..., 실패·오프라인 시 무음 data:audio/wav;base64,... 반환."""
        spoken = clean_text_for_speech(raw_text)
        if not spoken:
            return make_silent_wav_base64()

        for voice_id in self._voice_candidates(lang):
            try:
                audio_bytes = await asyncio.wait_for(
                    self._synthesize_once(spoken, voice_id),
                    timeout=settings.tts_timeout_sec,
                )
                b64 = base64.b64encode(audio_bytes).decode("ascii")
                return f"data:audio/mpeg;base64,{b64}"
            except Exception as exc:
                logger.warning("TTS synthesis failed (lang=%s, voice=%s): %s", lang, voice_id, exc)

        logger.warning("All TTS voices failed for lang=%s; returning silent WAV fallback.", lang)
        return make_silent_wav_base64()

    def status_label(self) -> str:
        return "ready"


tts_service = TTSService()
