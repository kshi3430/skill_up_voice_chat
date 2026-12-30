from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from typing import Any
from unittest.mock import patch

import av
import httpx
import numpy as np

# 빠른 로컬 검증을 위해 캐시된 base/cpu 설정을 기본값으로 사용
os.environ.setdefault("PRELOAD_MODELS_ON_STARTUP", "false")
os.environ.setdefault("WHISPER_MODEL", "base")
os.environ.setdefault("WHISPER_DEVICE", "cpu")
os.environ.setdefault("WHISPER_COMPUTE_TYPE", "int8")
os.environ.setdefault("MAX_AUDIO_MB", "2")
os.environ.setdefault("TTS_HTTP_FALLBACK", "false")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.config import settings  # noqa: E402
from app.guardrail import (  # noqa: E402
    enforce_safety_guardrail,
    find_missing_numbers,
    normalize_korean_unit_numbers,
    scan_risk_inputs,
)
from app.llm import LLMTimeoutError, llm_service, parse_json_object  # noqa: E402
from app.main import app  # noqa: E402
from app.rag import knowledge_base  # noqa: E402
from app.stt import STTService, decode_audio_bytes, stt_service  # noqa: E402
from app.tts import clean_text_for_speech, tts_service  # noqa: E402


def _make_wav_bytes(samples: np.ndarray, sample_rate: int = 16000) -> bytes:
    pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _transcode_to_webm(wav_bytes: bytes) -> bytes:
    in_buf = io.BytesIO(wav_bytes)
    out_buf = io.BytesIO()
    try:
        in_container = av.open(in_buf, mode="r", metadata_errors="ignore")
    except TypeError:
        in_buf.seek(0)
        in_container = av.open(in_buf, mode="r")

    with in_container:
        with av.open(out_buf, mode="w", format="webm") as out_container:
            out_stream = out_container.add_stream("libopus", rate=48000)
            resampler = av.audio.resampler.AudioResampler(
                format=out_stream.format or "fltp",
                layout="mono",
                rate=48000,
            )
            for frame in in_container.decode(audio=0):
                frame.pts = None
                for rframe in resampler.resample(frame):
                    for packet in out_stream.encode(rframe):
                        out_container.mux(packet)
            for rframe in resampler.resample(None):
                for packet in out_stream.encode(rframe):
                    out_container.mux(packet)
            for packet in out_stream.encode(None):
                out_container.mux(packet)
    return out_buf.getvalue()


def _build_speech_wav() -> tuple[bytes, bool]:
    env_sample = os.getenv("TEST_SPEECH_AUDIO_PATH", "/tmp/test_ko.aiff")
    if env_sample and Path(env_sample).is_file() and Path(env_sample).stat().st_size > 10000:
        pcm = decode_audio_bytes(Path(env_sample).read_bytes(), sampling_rate=16000)
        if len(pcm) > 8000:
            return _make_wav_bytes(pcm, sample_rate=16000), True

    say_bin = shutil.which("say")
    if say_bin:
        with tempfile.TemporaryDirectory() as tmpdir:
            aiff_path = Path(tmpdir) / "speech.aiff"
            res = subprocess.run(
                [say_bin, "-v", "Yuna", "사과밭 적과할 때 중심과 하나만 남기고 따주세요", "-o", str(aiff_path)],
                capture_output=True,
                timeout=15,
            )
            if res.returncode == 0 and aiff_path.exists() and aiff_path.stat().st_size > 10000:
                pcm = decode_audio_bytes(aiff_path.read_bytes(), sampling_rate=16000)
                if len(pcm) > 8000:
                    return _make_wav_bytes(pcm, sample_rate=16000), True

    t = np.linspace(0, 1.2, int(16000 * 1.2), endpoint=False)
    tone = (0.25 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    return _make_wav_bytes(tone), False


def test_rag_hybrid_search() -> None:
    # 1. STT 오타/별칭(적가, 중심가) + 경북 사투리(냉기소, 단디)
    hits_apple = knowledge_base.search_agri_terms("적가할 때 중심가만 냉기소 단디 따주이소", crop="사과", top_k=6)
    terms_apple = {h.item["term"] for h in hits_apple}
    assert "적과" in terms_apple, terms_apple
    assert "중심과" in terms_apple, terms_apple
    assert "냉기소" in terms_apple, terms_apple
    assert "단디" in terms_apple, terms_apple

    # 2. 오역 위험 농사 다의어 4종 모두 검색 검증
    for query, expected_term, crop in [
        ("사과나무 꽃눈 눈 따기 해주세요", "눈 따기", "사과"),
        ("마늘밭 골 타다 물길 내라", "골 타다", "마늘"),
        ("농약 물에 타서 치다", "타서 치다", "사과"),
        ("이랑 잡초 좀 매고 가세요", "매다", "마늘"),
        ("마늘쫑 뽑기 하고 콘티상자에 담아", "마늘종 뽑기", "마늘"),
    ]:
        hits = knowledge_base.search_agri_terms(query, crop=crop, top_k=5)
        found_terms = {h.item["term"] for h in hits}
        assert expected_term in found_terms, f"Expected '{expected_term}' for '{query}', got {found_terms}"

    # 3. 공공 안전 매뉴얼 RAG + 출처 확인
    safe_hits = knowledge_base.search_safety_manuals("농약이 손에 묻었는데 어떻게 해요?", top_k=2)
    assert safe_hits, "Expected safety manual hit"
    assert "15분" in safe_hits[0].item["guideline_ko"]
    assert "농촌진흥청" in safe_hits[0].item["source"]

    # 4. STT initial_prompt 동적 생성 (auto / ko / vi 분기)
    prompt_auto = knowledge_base.build_stt_initial_prompt(crop="auto", speaker="farmer")
    prompt_ko = knowledge_base.build_stt_initial_prompt(crop="마늘", speaker="farmer")
    prompt_vi = knowledge_base.build_stt_initial_prompt(crop="사과", speaker="worker")
    assert "사과·마늘·자두·복숭아" in prompt_auto and "식사하셨어요" in prompt_auto
    assert "마늘" in prompt_ko and "단디" in prompt_ko
    assert "tỉa quả" in prompt_vi

    # 5. 대화 기반 작목 자동 추론 검증
    assert knowledge_base.infer_crop_from_text("마늘쫑 뽑고 북주기 단디 하소") == "마늘"
    assert knowledge_base.infer_crop_from_text("중심과 하나만 냉기소") == "사과"
    assert knowledge_base.infer_crop_from_text("자두 껍질의 과분 닦지 마세요") == "자두"
    assert knowledge_base.infer_crop_from_text("식사하셨어요? 오늘 날씨 좋네요") is None
    print("[PASS] 1. RAG 하이브리드 검색 (사투리·전문용어·다의어 4종·안전 매뉴얼 출처·자동 작목 추론·STT 힌트)")


def test_guardrail_rules() -> None:
    # 1. 한글 배율 수사 보정 (오백배 -> 500배, 천배 -> 1000배, 십오분 -> 15분)
    norm, converted = normalize_korean_unit_numbers("농약은 오백배나 천배로 희석하고 십오분 씻으세요")
    assert "500배" in norm and "1000배" in norm and "15분" in norm, (norm, converted)

    # 2. 입력 강제 트리거 (LLM이 is_risk=False로 오판해도 코드에서 강제 True)
    alert_forced = enforce_safety_guardrail(
        source_text="농약은 오백배로 타서 치고 15분 안에 끝내세요.",
        normalized_ko="농약을 500배로 희석하여 살포하고 15분 안에 끝내세요.",
        translated_text="Pha loãng thuốc trừ sâu 500 lần và làm xong trong 15 phút.",
        target_lang="vi",
        llm_safety_alert={"is_risk": False, "category": "none"},
    )
    assert alert_forced.is_risk is True
    assert alert_forced.require_confirm is True
    assert alert_forced.category == "pesticide"
    assert "농촌진흥청" in alert_forced.warning_ko
    assert "누락" not in alert_forced.warning_ko

    # 3. 번역문 숫자 누락 감지 (500 보존, 15 누락)
    missing = find_missing_numbers("500배 희석 후 15분 세척", "Pha loãng 500 lần rồi rửa sạch.")
    assert missing == ["15"], missing

    alert_missing = enforce_safety_guardrail(
        source_text="농약은 500배로 희석하고 손에 묻으면 15분 동안 씻으세요.",
        normalized_ko="농약을 500배로 희석하고 손에 묻으면 15분 동안 씻으세요.",
        translated_text="Pha thuốc trừ sâu 500 lần và rửa tay sạch.",
        target_lang="vi",
        llm_safety_alert={"is_risk": True, "category": "pesticide"},
    )
    assert alert_missing.is_risk is True
    assert alert_missing.require_confirm is True
    assert "15" in alert_missing.warning_ko and "누락" in alert_missing.warning_ko
    assert "15" in alert_missing.warning_target

    # 4. 베트남어 근로자 발화 역방향 위험 감지 (한국어 번역문 기준 포함)
    vi_scan = scan_risk_inputs("Thuốc trừ sâu dính vào tay tôi rồi.", "농약이 손에 묻었습니다.")
    assert vi_scan.is_risk is True and vi_scan.category == "emergency"

    # 5. 안전 일반 대화 (키 구조 고정, is_risk=False)
    alert_safe = enforce_safety_guardrail(
        source_text="오늘 날씨 좋네요, 쉬엄쉬엄 하세요.",
        normalized_ko="오늘 날씨가 좋습니다. 천천히 쉬면서 하세요.",
        translated_text="Hôm nay thời tiết đẹp, hãy làm từ từ và nghỉ ngơi nhé.",
        target_lang="vi",
        llm_safety_alert=None,
    )
    assert alert_safe.model_dump() == {
        "is_risk": False,
        "category": "none",
        "detected_values": [],
        "warning_ko": "",
        "warning_target": "",
        "require_confirm": False,
    }
    print("[PASS] 2. 규칙 기반 안전 가드레일 (한글 수사 보정·강제 트리거·숫자 누락 감지·베트남어 역감지)")


def test_json_parser() -> None:
    parsed = parse_json_object('앞 설명\n```json\n{"normalized_ko": "적과하세요", "translated_text": "Tỉa quả"}\n```\n뒤 설명')
    assert parsed["normalized_ko"] == "적과하세요"
    print("[PASS] 3. LLM JSON 복구 파서")


async def test_audio_and_api_integration() -> None:
    speech_wav, is_real_speech = _build_speech_wav()
    speech_webm = _transcode_to_webm(speech_wav)
    silence_wav = _make_wav_bytes(np.zeros(16000, dtype=np.float32))

    # PyAV 디코딩 단독 검증
    pcm = decode_audio_bytes(speech_webm, sampling_rate=16000)
    assert len(pcm) > 4000

    # 베트남어 TTS 한글 병기 제거 및 숫자·성조 보존 검증
    vi_cleaned = clean_text_for_speech("Chỉ giữ lại 1 quả chính (중심과) ở giữa / kiểm tra -> 500 lần.", lang="vi")
    assert "중심과" not in vi_cleaned, vi_cleaned
    assert "1" in vi_cleaned and "500" in vi_cleaned and "Chỉ giữ lại" in vi_cleaned, vi_cleaned
    assert "/" not in vi_cleaned and "->" not in vi_cleaned, vi_cleaned

    # edge-tts 1차 일시 실패 후 재시도 성공 시 MP3 반환 검증 + 동일 텍스트 2회 호출 LRU 캐시 히트 검증
    tts_service.clear_cache()
    synth_calls = 0

    async def flaky_tts_once(text: str, voice_id: str) -> bytes:
        nonlocal synth_calls
        synth_calls += 1
        if synth_calls == 1:
            raise RuntimeError("Transient websocket disconnect")
        return b"ID3-fake-mp3-bytes"

    with patch.object(tts_service, "_synthesize_once", side_effect=flaky_tts_once):
        retry_uri = await tts_service.synthesize_base64("Chỉ giữ lại 1 quả chính (중심과).", lang="vi")
        assert retry_uri.startswith("data:audio/mpeg;base64,"), retry_uri[:40]
        assert synth_calls == 2, synth_calls
        # 두 번째 호출은 인메모리 LRU 캐시 히트로 _synthesize_once를 추가 호출하지 않아야 함
        cached_uri = await tts_service.synthesize_base64("Chỉ giữ lại 1 quả chính (중심과).", lang="vi")
        assert cached_uri == retry_uri
        assert synth_calls == 2, f"Expected cache hit (2 calls), got {synth_calls}"
        assert tts_service.cache_size() == 1

    # edge-tts 오프라인/실패 시 무음 WAV base64 자동 폴백 검증 (500 중단 방지, 캐시 미저장)
    tts_service.clear_cache()
    with patch.object(tts_service, "_synthesize_once", side_effect=RuntimeError("Network down")):
        fallback_uri = await tts_service.synthesize_base64("테스트 음성", lang="vi")
        assert fallback_uri.startswith("data:audio/wav;base64,"), fallback_uri[:40]
        assert tts_service.cache_size() == 0

    # edge-tts 1006 연결 끊김 시 서킷브레이커 즉시 차단 + Google HTTP MP3 폴백 검증
    tts_service.clear_cache()
    drop_calls = 0

    async def drop_1006(text: str, voice_id: str) -> bytes:
        nonlocal drop_calls
        drop_calls += 1
        raise RuntimeError("ConnectionClosedBeforeAudio: close code 1006")

    async def fake_google_mp3(spoken: str, lang: str) -> bytes:
        assert lang == "vi" and "500" in spoken
        return b"ID3-google-fallback-mp3"

    from dataclasses import replace

    with (
        patch("app.tts.settings", replace(settings, tts_http_fallback=True)),
        patch.object(tts_service, "_synthesize_once", side_effect=drop_1006),
        patch.object(tts_service, "_synthesize_google_http_mp3", side_effect=fake_google_mp3),
    ):
        fb_uri = await tts_service.synthesize_real_base64("Pha 500 lần.", lang="vi")
        assert fb_uri and fb_uri.startswith("data:audio/mpeg;base64,"), fb_uri
        # 베트남어는 1차 보이스 1006/타임아웃 즉시 vi 전체 보이스가 쿨다운되어 Google 폴백으로 직행(1회만 시도)
        assert drop_calls == 1, f"Expected immediate vi-wide circuit break (1 call), got {drop_calls}"
        # 다른 문장 재호출 시 쿨다운 덕분에 edge-tts를 건너뛰고 즉시 Google 폴백으로 이동
        fb_uri2 = await tts_service.synthesize_real_base64("Pha 500 lần nữa.", lang="vi")
        assert fb_uri2 and fb_uri2.startswith("data:audio/mpeg;base64,"), fb_uri2
        assert drop_calls == 1, f"Expected cooldown skip (still 1 call), got {drop_calls}"
    tts_service.clear_cache()
    print("[PASS] 4. PyAV WebM/WAV 디코딩, 베트남어 TTS 정제·재시도·서킷브레이커·HTTP 폴백·LRU 캐시")

    # LLM 모킹 및 기본 설정 검증 (Ollama 미가동 샌드박스에서도 전체 API 스키마·흐름 검증)
    assert settings.ollama_model == "gemma3:12b", settings.ollama_model
    assert settings.ollama_timeout_sec == 55.0, settings.ollama_timeout_sec
    assert settings.ollama_num_ctx == 4096, settings.ollama_num_ctx
    assert settings.ollama_num_predict == 768, settings.ollama_num_predict
    assert settings.whisper_beam_size == 1, settings.whisper_beam_size
    assert settings.cors_origins == ("*",), settings.cors_origins

    async def fake_health():
        return {"reachable": True, "model": settings.ollama_model, "model_available": True, "status": "ready"}

    async def fake_chat_json(messages, temperature=0.1, **_kwargs):
        sys_msg = messages[0]["content"]
        usr_msg = messages[1]["content"]
        if "오늘의 작업노트" in sys_msg:
            return {
                "title_ko": "사과밭 열매솎기(적과) 작업 지시",
                "title_vi": "Hướng dẫn tỉa quả táo",
                "tasks": [
                    {"step": 1, "text_ko": "중심과 1개만 남기기", "text_vi": "Chỉ giữ lại 1 quả lớn nhất ở giữa"},
                    {"step": 2, "text_ko": "적과가위로 나머지 제거", "text_vi": "Dùng kéo tỉa bỏ các quả còn lại"},
                ],
                "tools_ko": ["적과가위", "콘티상자"],
                "tools_vi": ["Kéo tỉa quả", "Thùng nhựa"],
                "cautions_ko": ["중심과 상처 주의"],
                "cautions_vi": ["Tránh làm hỏng quả chính"],
                "done_criteria_ko": "지정 줄 중심과 1개씩만 남으면 완료",
                "done_criteria_vi": "Mỗi cành chỉ còn 1 quả chính là hoàn thành",
            }
        if "일손 요청서" in sys_msg:
            if "아침 8시" in usr_msg:
                return {
                    "updated_slots": {
                        "date": "내일 (10월 31일)",
                        "location": "의성군 안계면",
                        "crop": "사과",
                        "headcount": 3,
                        "work_time": "08:00~17:00",
                        "experience_level": "초보 가능",
                    },
                    "reply_text": "모든 조건이 접수되었습니다. 추천 인력 3명을 확인하세요.",
                }
            return {
                "updated_slots": {
                    "date": "내일 (10월 31일)",
                    "location": "의성군 안계면",
                    "crop": "사과",
                    "headcount": 3,
                    "work_time": None,
                    "experience_level": None,
                },
                "reply_text": "네, 내일 안계면 사과밭 3명 확인했습니다. 작업 시간과 숙련도 필요 여부를 말씀해 주세요.",
            }
        # 양방향 통역
        if "농가 한국어 발화" in usr_msg:
            assert "사과" in usr_msg
            return {
                "normalized_ko": "이 줄의 사과 열매솎기 시 중심과 1개만 남기고 나머지 열매는 꼼꼼히 따세요. 농약은 500배로 희석해 살포하세요.",
                "translated_text": "Ở hàng này, khi tỉa quả táo chỉ giữ lại 1 quả lớn nhất ở giữa. Thuốc trừ sâu pha loãng 500 lần rồi phun.",
                "korean_summary": "중심과 1개 유지 적과 + 농약 500배 희석 살포",
                "action_guide": ["중심과 1개만 남기기", "농약 500배 희석 후 보호구 착용 살포"],
                "terms_explained": [{"term": "적과", "meaning": "열매솎기 작업"}],
                # LLM이 실수로 False를 주더라도 가드레일이 True로 강제 덮어쓰는지 검증
                "safety_alert": {"is_risk": False, "category": "none"},
            }
        return {
            "normalized_ko": "농약이 손에 묻었는데 어떻게 해야 합니까?",
            "translated_text": "농약이 손에 묻었는데 어떻게 해야 합니까?",
            "korean_summary": "근로자 농약 피부 접촉 응급 문의",
            "action_guide": ["흐르는 물과 비누로 15분 이상 세척 안내"],
            "terms_explained": [],
            "safety_alert": {"is_risk": False, "category": "none"},
        }

    # 로컬 캐시 faster-whisper 인식 확인 (있을 때 실제 호출, 없으면 모킹)
    captured_stt_args: list[tuple[str, str | None]] = []
    orig_transcribe = stt_service.transcribe_bytes

    def spy_transcribe(raw_bytes: bytes, language: str = "ko", initial_prompt: str | None = None, beam_size: int | None = None):
        captured_stt_args.append((language, initial_prompt))
        return orig_transcribe(raw_bytes, language=language, initial_prompt=initial_prompt, beam_size=beam_size)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        with (
            patch.object(llm_service, "check_health", side_effect=fake_health),
            patch.object(llm_service, "chat_json", side_effect=fake_chat_json),
            patch.object(tts_service, "_synthesize_once", side_effect=RuntimeError("Offline sandbox")),
            patch.object(stt_service, "transcribe_bytes", side_effect=spy_transcribe),
        ):
            # 1. 루트 정식 React 프론트엔드, 정적 자산(/mark.svg, /assets/*.js), /console 및 404 JSON 응답
            r_idx = await client.get("/")
            assert r_idx.status_code == 200
            assert "<title>오늘밭 AI · 현장 통역</title>" in r_idx.text
            assert "/assets/" in r_idx.text
            import re as _re
            m_js = _re.search(r'src="(/assets/[^"]+\.js)"', r_idx.text)
            assert m_js is not None, r_idx.text
            assert (await client.get(m_js.group(1))).status_code == 200
            assert (await client.get("/mark.svg")).status_code == 200
            r_con = await client.get("/console")
            assert r_con.status_code == 200 and "text_override" in r_con.text
            assert (await client.get("/static/app.js")).status_code == 200
            r_missing = await client.get("/api/nonexistent")
            assert r_missing.status_code == 404

            # 2. GET /api/health
            r_health = await client.get("/api/health", headers={"Origin": "http://localhost:5173"})
            assert r_health.status_code == 200
            assert r_health.headers.get("access-control-allow-origin") == "*"
            assert r_health.headers.get("access-control-allow-private-network") == "true"
            h_body = r_health.json()
            assert h_body["status"] == "ok" and set(h_body["models"].keys()) == {"stt", "llm", "tts"}
            assert isinstance(h_body.get("diagnostics"), dict)
            assert h_body["diagnostics"]["stt_beam_size"] == settings.whisper_beam_size
            assert h_body["diagnostics"]["llm_model"] == settings.ollama_model

            # 3. POST /api/translate-voice (text_override: 농가)
            r_tr = await client.post(
                "/api/translate-voice",
                data={
                    "speaker": "farmer",
                    "crop": "사과",
                    "context": "",
                    "text_override": "이 줄은 적과할 때 중심과 하나만 냉기소 단디 따주세요. 농약은 오백배로 타서 치고요.",
                },
            )
            assert r_tr.status_code == 200, r_tr.text
            tr_body = r_tr.json()
            expected_keys = {
                "message_id", "speaker", "source_lang", "target_lang", "detected_crop", "source_text",
                "normalized_ko", "translated_text", "korean_summary", "action_guide",
                "terms_explained", "safety_alert", "audio_base64",
            }
            assert set(tr_body.keys()) == expected_keys
            assert tr_body["detected_crop"] == "사과"
            assert tr_body["safety_alert"]["is_risk"] is True
            assert tr_body["safety_alert"]["require_confirm"] is True
            assert tr_body["audio_base64"].startswith("data:audio/wav;base64,")

            # 4. POST /api/translate-voice (text_override: 근로자 베트남어 -> 역방향 응급 감지)
            r_tr_vi = await client.post(
                "/api/translate-voice",
                data={
                    "speaker": "worker",
                    "crop": "사과",
                    "text_override": "Thuốc trừ sâu dính vào tay tôi rồi!",
                },
            )
            assert r_tr_vi.status_code == 200
            vi_body = r_tr_vi.json()
            assert vi_body["source_lang"] == "vi" and vi_body["target_lang"] == "ko"
            assert vi_body["safety_alert"]["is_risk"] is True
            assert vi_body["safety_alert"]["category"] == "emergency"

            # 5. POST /api/translate-voice (실제 WebM 오디오 + 무음 에러 코드 확인)
            r_sil = await client.post(
                "/api/translate-voice",
                files={"audio": ("silence.wav", silence_wav, "audio/wav")},
                data={"speaker": "farmer", "crop": "사과"},
            )
            assert r_sil.status_code == 400
            assert r_sil.json()["error_code"] == "STT_EMPTY_AUDIO"

            if is_real_speech:
                r_audio = await client.post(
                    "/api/translate-voice",
                    files={"audio": ("rec.webm", speech_webm, "audio/webm")},
                    data={"speaker": "farmer", "crop": "사과"},
                )
                assert r_audio.status_code == 200, r_audio.text
                assert captured_stt_args[-1][0] == "ko"
                assert "적과" in (captured_stt_args[-1][1] or "")

            # 6. POST /api/work-note
            r_note = await client.post(
                "/api/work-note",
                json={
                    "crop": "사과",
                    "messages": [
                        {
                            "speaker": "farmer",
                            "source_text": tr_body["source_text"],
                            "translated_text": tr_body["translated_text"],
                        }
                    ],
                },
            )
            assert r_note.status_code == 200, r_note.text
            note_body = r_note.json()
            expected_note_keys = {
                "note_id", "crop", "title_ko", "title_vi", "tasks",
                "tools_ko", "tools_vi", "cautions_ko", "cautions_vi",
                "done_criteria_ko", "done_criteria_vi", "tts_summary_base64",
            }
            assert set(note_body.keys()) == expected_note_keys
            assert len(note_body["tasks"]) == 2
            assert note_body["tts_summary_base64"].startswith("data:audio/wav;base64,")

            # 7. POST /api/job-request (1턴 미완료 -> 2턴 완료 + 상위 3명 추천)
            init_slots = json.dumps({
                "date": None, "location": None, "crop": None,
                "headcount": None, "work_time": None, "experience_level": None,
            })
            r_job1 = await client.post(
                "/api/job-request",
                data={"current_slots": init_slots, "text_override": "내일 안계면 사과밭에 세 명 보내줘"},
            )
            assert r_job1.status_code == 200, r_job1.text
            j1 = r_job1.json()
            assert j1["is_completed"] is False
            assert j1["missing_fields"] == ["work_time", "experience_level"]
            assert j1["recommended_workers"] == []

            r_job2 = await client.post(
                "/api/job-request",
                data={
                    "current_slots": json.dumps(j1["updated_slots"], ensure_ascii=False),
                    "text_override": "아침 8시부터 오후 5시까지고 초보도 괜찮아",
                },
            )
            assert r_job2.status_code == 200, r_job2.text
            j2 = r_job2.json()
            assert j2["is_completed"] is True
            assert j2["missing_fields"] == []
            assert len(j2["recommended_workers"]) == 3
            scores = [w["match_score"] for w in j2["recommended_workers"]]
            assert scores == sorted(scores, reverse=True)

            # 8. LLM 타임아웃 공통 에러 형식 확인
            with patch.object(llm_service, "chat_json", side_effect=LLMTimeoutError("응답 시간 초과")):
                r_to = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "crop": "사과", "text_override": "테스트"},
                )
                assert r_to.status_code == 504
                assert r_to.json()["error_code"] == "LLM_TIMEOUT"

            # 8-2. Zod min(1) 방어 검증: 불완전 LLM 출력(빈 meaning, 빈 text_vi/done_criteria) 보정
            async def incomplete_llm(messages, temperature=0.1, **_kwargs):
                sys_msg = messages[0]["content"]
                if "오늘의 작업노트" in sys_msg:
                    return {
                        "title_ko": "적과 정리",
                        "title_vi": "Tỉa quả",
                        "tasks": [{"step": 1, "text_ko": "중심과 남기기", "text_vi": ""}],
                        "done_criteria_ko": "",
                        "done_criteria_vi": "",
                    }
                return {
                    "normalized_ko": "적과 작업을 하세요.",
                    "translated_text": "Hãy tỉa quả.",
                    "korean_summary": "적과 작업",
                    "action_guide": ["적과하기"],
                    "terms_explained": [{"term": "적과", "meaning": ""}, {"term": "알수없음", "meaning": ""}],
                    "safety_alert": {"is_risk": False, "category": "none"},
                }

            with patch.object(llm_service, "chat_json", side_effect=incomplete_llm):
                r_z1 = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "crop": "사과", "text_override": "적과 하세요"},
                )
                assert r_z1.status_code == 200
                for term_item in r_z1.json()["terms_explained"]:
                    assert term_item["term"].strip() and term_item["meaning"].strip()

                r_z2 = await client.post(
                    "/api/work-note",
                    json={"crop": "사과", "messages": [{"speaker": "farmer", "source_text": "적과 하세요", "translated_text": "Hãy tỉa quả."}]},
                )
                assert r_z2.status_code == 200
                z2_body = r_z2.json()
                assert len(z2_body["tasks"]) >= 1
                assert z2_body["tasks"][0]["text_ko"].strip() and z2_body["tasks"][0]["text_vi"].strip()
                assert z2_body["done_criteria_ko"].strip() and z2_body["done_criteria_vi"].strip()

            # 8-3. crop 파라미터 없이 일상대화 & 마늘 자동 판별 & work-note 자동 작목 확정 검증
            async def auto_crop_llm(messages, temperature=0.1, **_kwargs):
                sys_msg = messages[0]["content"]
                usr_msg = messages[1]["content"]
                if "오늘의 작업노트" in sys_msg:
                    return {
                        "crop": "마늘",
                        "title_ko": "마늘종 뽑기 및 북주기",
                        "title_vi": "Rút ngồng tỏi và vun đất",
                        "tasks": [{"step": 1, "text_ko": "마늘종 뽑기", "text_vi": "Rút ngồng tỏi"}],
                        "done_criteria_ko": "마늘밭 전체 완료",
                        "done_criteria_vi": "Hoàn thành toàn bộ ruộng tỏi",
                    }
                if "식사" in usr_msg:
                    return {
                        "detected_crop": "일상",
                        "normalized_ko": "식사하셨어요? 물 좀 마시고 쉬었다 합시다.",
                        "translated_text": "Bạn ăn cơm chưa? Uống chút nước rồi nghỉ một chút nhé.",
                        "korean_summary": "식사 안부 및 휴식 제안",
                        "action_guide": [],
                        "terms_explained": [],
                        "safety_alert": {"is_risk": False, "category": "none"},
                    }
                return {
                    "detected_crop": "마늘",
                    "normalized_ko": "마늘종을 뽑고 흙을 꼼꼼히 덮어 주세요.",
                    "translated_text": "Hãy rút ngồng tỏi và vun đất phủ gốc cẩn thận.",
                    "korean_summary": "마늘종 뽑기 및 북주기",
                    "action_guide": ["마늘종 뽑기", "북주기"],
                    "terms_explained": [{"term": "북주기", "meaning": "작물 밑동에 흙 덮어 주기"}],
                    "safety_alert": {"is_risk": False, "category": "none"},
                }

            with patch.object(llm_service, "chat_json", side_effect=auto_crop_llm):
                r_daily = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "text_override": "식사하셨어요? 물 좀 마시고 쉬었다 합시다."},
                )
                assert r_daily.status_code == 200
                daily_body = r_daily.json()
                assert daily_body["detected_crop"] == "일상"
                assert daily_body["action_guide"] == []
                assert daily_body["safety_alert"]["is_risk"] is False

                r_garlic = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "text_override": "마늘쫑 뽑고 북주기 단디 하소."},
                )
                assert r_garlic.status_code == 200
                assert r_garlic.json()["detected_crop"] == "마늘"

                r_auto_note = await client.post(
                    "/api/work-note",
                    json={"crop": "auto", "messages": [{"speaker": "farmer", "source_text": "마늘쫑 뽑고 북주기 단디 하소", "translated_text": "Hãy rút ngồng tỏi."}]},
                )
                assert r_auto_note.status_code == 200
                assert r_auto_note.json()["crop"] == "마늘"

            # 8-4. POST /api/tts 온디맨드 재합성 성공(200 MP3) 및 완전 실패(503 TTS_UNAVAILABLE) 검증
            tts_service.clear_cache()

            async def ok_tts_once(text: str, voice_id: str) -> bytes:
                assert "중심과" not in text
                return b"ID3-ondemand-mp3"

            with patch.object(tts_service, "_synthesize_once", side_effect=ok_tts_once):
                r_tts_ok = await client.post(
                    "/api/tts",
                    json={"text": "Chỉ giữ lại 1 quả chính (중심과).", "lang": "vi"},
                )
                assert r_tts_ok.status_code == 200, r_tts_ok.text
                tts_body = r_tts_ok.json()
                assert tts_body["lang"] == "vi"
                assert tts_body["audio_base64"].startswith("data:audio/mpeg;base64,")

            tts_service.clear_cache()
            r_tts_fail = await client.post(
                "/api/tts",
                json={"text": "Hãy kiểm tra lại.", "lang": "vi"},
            )
            assert r_tts_fail.status_code == 503, r_tts_fail.text
            assert r_tts_fail.json()["error_code"] == "TTS_UNAVAILABLE"

            # 8-5. 슬림 JSON(4키/3키) + skip_tts=true 비동기 분리 + 타이밍 헤더 검증
            async def slim_llm(messages, temperature=0.1, **_kwargs):
                sys_msg = messages[0]["content"]
                if "오늘의 작업노트" in sys_msg:
                    return {
                        "crop": "사과",
                        "title_ko": "적과 작업",
                        "title_vi": "Tỉa quả táo",
                        "tasks": [{"step": 1, "text_ko": "중심과 1개 남기기", "text_vi": "Giữ lại 1 quả chính"}],
                        "done_criteria_ko": "지정 줄 완료",
                        "done_criteria_vi": "Hoàn thành hàng chỉ định",
                    }
                if "일손 요청서" in sys_msg:
                    return {
                        "updated_slots": {"date": "내일", "location": "안계면", "crop": "사과", "headcount": 2, "work_time": None, "experience_level": None},
                        "reply_text": "작업 시간과 숙련도만 알려 주세요.",
                    }
                if "근로자 베트남어 발화" in messages[1]["content"]:
                    return {
                        "detected_crop": "기타",
                        "translated_text": "농약이 손에 묻었습니다. 몇 분 씻어야 합니까?",
                        "action_guide": ["15분 이상 흐르는 물로 세척"],
                    }
                return {
                    "detected_crop": "사과",
                    "normalized_ko": "적과할 때 중심과 하나만 남기고 농약은 500배로 희석하세요.",
                    "translated_text": "Khi tỉa quả táo giữ lại 1 quả chính và pha thuốc trừ sâu 500 lần.",
                    "action_guide": ["중심과 1개만 남기기", "농약 500배 희석 확인"],
                }

            with patch.object(llm_service, "chat_json", side_effect=slim_llm):
                r_slim_f = await client.post(
                    "/api/translate-voice",
                    data={
                        "speaker": "farmer",
                        "skip_tts": "true",
                        "text_override": "적가할 때 중심가 하나만 냉기소 농약 오백배로 타서 치소.",
                    },
                )
                assert r_slim_f.status_code == 200, r_slim_f.text
                sf = r_slim_f.json()
                assert sf["audio_base64"] == ""
                assert sf["detected_crop"] == "사과"
                assert sf["safety_alert"]["is_risk"] is True
                assert sf["safety_alert"]["require_confirm"] is True
                assert sf["korean_summary"] == sf["normalized_ko"]
                assert len(sf["terms_explained"]) >= 1
                assert "server-timing" in r_slim_f.headers and "x-pipeline-timing" in r_slim_f.headers
                t_meta = json.loads(r_slim_f.headers["x-pipeline-timing"])
                assert t_meta["skip_tts"] is True and t_meta["tts_ms"] == 0.0

                r_slim_w = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "worker", "skip_tts": "true", "text_override": "Thuốc trừ sâu dính vào tay tôi."},
                )
                assert r_slim_w.status_code == 200, r_slim_w.text
                sw = r_slim_w.json()
                assert sw["audio_base64"] == ""
                assert sw["normalized_ko"] == sw["translated_text"]
                assert sw["safety_alert"]["is_risk"] is True

                r_slim_note = await client.post(
                    "/api/work-note",
                    json={"crop": "auto", "skip_tts": True, "messages": [{"speaker": "farmer", "source_text": "적과", "translated_text": "Tỉa quả"}]},
                )
                assert r_slim_note.status_code == 200, r_slim_note.text
                assert r_slim_note.json()["tts_summary_base64"] == ""

                r_slim_job = await client.post(
                    "/api/job-request",
                    data={"current_slots": "{}", "skip_tts": "true", "text_override": "내일 안계면 사과밭 2명"},
                )
                assert r_slim_job.status_code == 200, r_slim_job.text
                assert r_slim_job.json()["reply_audio_base64"] == ""

            # 8-6. 위험·농작업 발화가 LLM에서 "일상"으로 오분류돼도 파이썬이 "기타"로 0ms 보정, 순수 인사는 "일상" 유지
            async def daily_misclassify_llm(messages, temperature=0.1, **_kwargs):
                if "근로자 베트남어 발화" in messages[1]["content"]:
                    return {
                        "detected_crop": "일상",
                        "translated_text": "농약이 손에 묻었습니다.",
                        "action_guide": [],
                    }
                return {
                    "detected_crop": "일상",
                    "normalized_ko": "테스트 발화",
                    "translated_text": "Câu kiểm tra",
                    "action_guide": [],
                }

            with patch.object(llm_service, "chat_json", side_effect=daily_misclassify_llm):
                r_pest = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "skip_tts": "true", "text_override": "농약은 오백배로 타서 치고 15분 안에 끝내세요."},
                )
                assert r_pest.status_code == 200
                assert r_pest.json()["detected_crop"] == "기타", r_pest.json()["detected_crop"]
                assert len(r_pest.json()["terms_explained"]) >= 1

                r_heat = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "skip_tts": "true", "text_override": "35도 폭염이라 예초기 작업은 50분 하고 10분 쉬세요."},
                )
                assert r_heat.status_code == 200
                assert r_heat.json()["detected_crop"] == "기타", r_heat.json()["detected_crop"]

                r_emg = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "worker", "skip_tts": "true", "text_override": "Thuốc trừ sâu dính vào tay tôi rồi."},
                )
                assert r_emg.status_code == 200
                assert r_emg.json()["detected_crop"] == "기타", r_emg.json()["detected_crop"]

                r_pure_daily = await client.post(
                    "/api/translate-voice",
                    data={"speaker": "farmer", "skip_tts": "true", "text_override": "식사하셨어요? 오늘 날씨 좋네요."},
                )
                assert r_pure_daily.status_code == 200
                assert r_pure_daily.json()["detected_crop"] == "일상", r_pure_daily.json()["detected_crop"]

    # 9. CUDA DLL 추론 오류 -> CPU int8 자동 폴백 확인
    if is_real_speech:
        fb_stt = STTService()
        fb_stt._model = stt_service._model
        fb_stt._resolved_device = "cuda"
        fb_stt._resolved_compute_type = "float16"
        orig_run = fb_stt._run_transcribe_locked
        calls = 0

        def flaky_cuda(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("Library cublas64_12.dll is not found")
            return orig_run(*args, **kwargs)

        with patch.object(fb_stt, "_run_transcribe_locked", side_effect=flaky_cuda):
            res = fb_stt.transcribe_bytes(speech_webm, language="ko", initial_prompt="사과, 적과, 중심과")
            assert res.text != ""
            assert fb_stt.status()["device"] == "cpu"
            assert fb_stt.status()["compute_type"] == "int8"

    print("[PASS] 5. API 4종 E2E 스키마·멀티턴 접수·CORS·에러 형식·CUDA 폴백 통합 검증")


class BackendTestSuite(unittest.TestCase):
    def test_rag_hybrid_search(self) -> None:
        test_rag_hybrid_search()

    def test_guardrail_rules(self) -> None:
        test_guardrail_rules()

    def test_json_parser(self) -> None:
        test_json_parser()

    def test_audio_and_api_integration(self) -> None:
        asyncio.run(test_audio_and_api_integration())


async def main() -> None:
    test_rag_hybrid_search()
    test_guardrail_rules()
    test_json_parser()
    await test_audio_and_api_integration()
    print("\nALL_BACKEND_TESTS_PASSED")


if __name__ == "__main__":
    asyncio.run(main())
