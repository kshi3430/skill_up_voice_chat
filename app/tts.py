from __future__ import annotations

import asyncio
import base64
from collections import OrderedDict
import io
import logging
import re
import time
import wave

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_MD_SYMBOLS_RE = re.compile(r"[*_~#>|]+")
_PAREN_HANGUL_RE = re.compile(r"[\(\[\{（][^\)\]\}）]*[가-힣ㄱ-ㅎㅏ-ㅣ]+[^\)\]\}）]*[\)\]\}）]")
_HANGUL_RE = re.compile(r"[가-힣ㄱ-ㅎㅏ-ㅣ]+")
_SEPARATOR_RE = re.compile(r"\s*(?:/|→|->)\s*")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")
_MULTI_COMMA_RE = re.compile(r"(?:,\s*){2,}")


def clean_text_for_speech(text: str, lang: str = "ko", max_chars: int = 800) -> str:
    """마크다운·이모지·혼용 기호를 제거하고 TTS가 안정적으로 읽도록 정리.

    베트남어(lang='vi') 단일 언어 뉴럴 보이스는 한글 병기(예: '(중심과)')나 슬래시/화살표가
    섞이면 간헐적으로 빈 오디오나 WebSocket 오류를 반환하므로 한글 병기와 특수 구분자를 제거한다.
    """
    cleaned = _CODE_BLOCK_RE.sub(" ", text or "")
    cleaned = _INLINE_CODE_RE.sub(r"\1", cleaned)
    cleaned = _MD_SYMBOLS_RE.sub(" ", cleaned)
    cleaned = _EMOJI_RE.sub(" ", cleaned)
    if lang == "vi":
        cleaned = _PAREN_HANGUL_RE.sub(" ", cleaned)
        cleaned = _HANGUL_RE.sub(" ", cleaned)
    cleaned = _SEPARATOR_RE.sub(", ", cleaned)
    cleaned = cleaned.replace("\r\n", "\n").replace("\n", ", ")
    cleaned = _MULTI_COMMA_RE.sub(", ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,")
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rsplit(" ", 1)[0] + "."
    return cleaned


def _split_sentences(text: str) -> list[str]:
    parts = [p.strip(" ,") for p in _SENTENCE_SPLIT_RE.split(text) if p.strip(" ,")]
    return parts if len(parts) > 1 else [text]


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


def _chunk_text_for_http_tts(text: str, max_len: int = 180) -> list[str]:
    """Google HTTP TTS URL 길이 제한에 맞춰 문장·쉼표·공백 경계로 180자 이하 청크를 분할한다."""
    remaining = text.strip()
    chunks: list[str] = []
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        window = remaining[:max_len]
        split_at = max(window.rfind(". "), window.rfind("! "), window.rfind("? "), window.rfind(", "), window.rfind(" "))
        if split_at < max_len // 3:
            split_at = max_len
        part = remaining[:split_at].strip(" ,")
        if part:
            chunks.append(part)
        remaining = remaining[split_at:].strip(" ,")
    return chunks


class TTSService:
    """edge-tts 기반 한·베트남어 뉴럴 음성 합성 서비스 (VRAM 0GB, 서킷브레이커·HTTP MP3 폴백·LRU 캐시)."""

    _MAX_CACHE_ITEMS = 128
    _VOICE_COOLDOWN_SEC = 180.0
    _ATTEMPT_TIMEOUT_CAP_SEC = 4.5
    _VI_ATTEMPT_TIMEOUT_CAP_SEC = 2.5

    def __init__(self) -> None:
        self._cache: OrderedDict[tuple[str, str], str] = OrderedDict()
        self._inflight: dict[tuple[str, str], asyncio.Future[str | None]] = {}
        self._voice_cooldown_until: dict[str, float] = {}

    def clear_cache(self) -> None:
        """인메모리 MP3 LRU 캐시, 진행 중 맵, 보이스 쿨다운을 초기화한다 (테스트 격리·운영 관리용)."""
        self._cache.clear()
        self._inflight.clear()
        self._voice_cooldown_until.clear()

    def cache_size(self) -> int:
        return len(self._cache)

    def _get_cached(self, key: tuple[str, str]) -> str | None:
        val = self._cache.get(key)
        if val is not None:
            self._cache.move_to_end(key)
        return val

    def _put_cached(self, key: tuple[str, str], uri: str) -> None:
        # 실제 MP3 data URI만 캐시하고 무음 폴백 WAV나 실패 결과는 캐시하지 않는다.
        if not uri.startswith("data:audio/mpeg;base64,"):
            return
        self._cache[key] = uri
        self._cache.move_to_end(key)
        while len(self._cache) > self._MAX_CACHE_ITEMS:
            self._cache.popitem(last=False)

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

    async def _try_synthesize_with_voice(self, spoken: str, voice_id: str, lang: str) -> bytes | None:
        now = time.monotonic()
        if self._voice_cooldown_until.get(voice_id, 0.0) > now:
            logger.info("Skipping voice %s (circuit breaker cooldown active).", voice_id)
            return None

        cap_sec = self._VI_ATTEMPT_TIMEOUT_CAP_SEC if lang == "vi" else self._ATTEMPT_TIMEOUT_CAP_SEC
        attempt_timeout = min(settings.tts_timeout_sec, cap_sec)

        # 1) 일시 순단 대비 최대 2회 시도 (단, 1006 연결종료/타임아웃은 즉시 서킷브레이커로 우회)
        for attempt in range(2):
            try:
                return await asyncio.wait_for(
                    self._synthesize_once(spoken, voice_id),
                    timeout=attempt_timeout,
                )
            except Exception as exc:
                err_msg = str(exc)
                is_hard_drop = (
                    isinstance(exc, asyncio.TimeoutError)
                    or "1006" in err_msg
                    or "ConnectionClosedBeforeAudio" in err_msg
                )
                logger.warning(
                    "TTS synthesis failed (lang=%s, voice=%s, attempt=%d, hard_drop=%s): %s",
                    lang,
                    voice_id,
                    attempt + 1,
                    is_hard_drop,
                    exc,
                )
                if is_hard_drop:
                    cooldown_until = time.monotonic() + self._VOICE_COOLDOWN_SEC
                    if lang == "vi":
                        # 베트남어 edge-tts 보이스는 같은 백엔드 장애를 공유하므로 전체 쿨다운 후 HTTP 폴백 직행
                        for cand_voice in self._voice_candidates("vi"):
                            self._voice_cooldown_until[cand_voice] = cooldown_until
                    else:
                        self._voice_cooldown_until[voice_id] = cooldown_until
                    return None
                if attempt == 0:
                    await asyncio.sleep(0.35)

        # 2) 여러 문장이 합쳐진 긴 텍스트가 실패할 경우 문장별 분할 합성 후 MP3 바이트 병합
        sentences = _split_sentences(spoken)
        if len(sentences) > 1:
            merged = bytearray()
            for idx, sentence in enumerate(sentences):
                try:
                    chunk_bytes = await asyncio.wait_for(
                        self._synthesize_once(sentence, voice_id),
                        timeout=attempt_timeout,
                    )
                    merged.extend(chunk_bytes)
                except Exception as exc:
                    logger.warning(
                        "TTS chunk synthesis failed (lang=%s, voice=%s, part=%d/%d): %s",
                        lang,
                        voice_id,
                        idx + 1,
                        len(sentences),
                        exc,
                    )
                    return None
            if merged:
                return bytes(merged)
        return None

    async def _synthesize_google_http_mp3(self, spoken: str, lang: str) -> bytes | None:
        """edge-tts WebSocket 장애 시 Google Translate HTTP TTS로 MP3 바이트를 합성한다."""
        chunks = _chunk_text_for_http_tts(spoken, max_len=180)
        if not chunks:
            return None
        tl = "vi" if lang == "vi" else "ko"
        merged = bytearray()
        try:
            async with httpx.AsyncClient(timeout=4.5, trust_env=False) as client:
                for chunk in chunks:
                    resp = await client.get(
                        "https://translate.googleapis.com/translate_tts",
                        params={"ie": "UTF-8", "client": "tw-ob", "tl": tl, "q": chunk},
                        headers={"User-Agent": "Mozilla/5.0"},
                    )
                    if resp.status_code != 200 or len(resp.content) <= 200:
                        logger.warning(
                            "Google HTTP TTS fallback failed (lang=%s, status=%s, bytes=%d)",
                            lang,
                            resp.status_code,
                            len(resp.content),
                        )
                        return None
                    merged.extend(resp.content)
        except Exception as exc:
            logger.warning("Google HTTP TTS fallback error (lang=%s): %s", lang, exc)
            return None
        return bytes(merged) if merged else None

    async def synthesize_real_base64(self, raw_text: str, lang: str = "ko") -> str | None:
        """실제 뉴럴 MP3 data URI 합성을 시도하고, 장애 시 HTTP MP3 폴백 후 성공 결과를 캐시한다."""
        spoken = clean_text_for_speech(raw_text, lang=lang)
        if not spoken:
            # 한글 병기만 제거되어 빈 문자열이 된 경우 원문(기호 정제)으로 1회 추가 시도
            if lang == "vi":
                spoken = clean_text_for_speech(raw_text, lang="ko")
            if not spoken:
                return None

        cache_key = (lang, spoken)
        cached = self._get_cached(cache_key)
        if cached is not None:
            return cached

        existing = self._inflight.get(cache_key)
        if existing is not None and not existing.done():
            return await asyncio.shield(existing)

        loop = asyncio.get_running_loop()
        future: asyncio.Future[str | None] = loop.create_future()
        self._inflight[cache_key] = future

        try:
            result: str | None = None
            for voice_id in self._voice_candidates(lang):
                audio_bytes = await self._try_synthesize_with_voice(spoken, voice_id, lang)
                if audio_bytes:
                    b64 = base64.b64encode(audio_bytes).decode("ascii")
                    result = f"data:audio/mpeg;base64,{b64}"
                    self._put_cached(cache_key, result)
                    break

            if result is None and settings.tts_http_fallback:
                fb_bytes = await self._synthesize_google_http_mp3(spoken, lang)
                if fb_bytes:
                    b64 = base64.b64encode(fb_bytes).decode("ascii")
                    result = f"data:audio/mpeg;base64,{b64}"
                    self._put_cached(cache_key, result)

            if not future.done():
                future.set_result(result)
            return result
        except Exception as exc:
            if not future.done():
                future.set_result(None)
            logger.warning("TTS unexpected failure (lang=%s): %s", lang, exc)
            return None
        finally:
            if self._inflight.get(cache_key) is future:
                self._inflight.pop(cache_key, None)

    async def synthesize_base64(self, raw_text: str, lang: str = "ko") -> str:
        """정상 시 data:audio/mpeg;base64,..., 실패·오프라인 시 무음 data:audio/wav;base64,... 반환."""
        real_uri = await self.synthesize_real_base64(raw_text, lang=lang)
        if real_uri:
            return real_uri
        logger.warning("All TTS voices failed for lang=%s; returning silent WAV fallback.", lang)
        return make_silent_wav_base64()

    def status_label(self) -> str:
        return "ready"


tts_service = TTSService()
