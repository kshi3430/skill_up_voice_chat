from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.guardrail import enforce_safety_guardrail, scan_risk_inputs
from app.llm import LLMServiceError, LLMTimeoutError, llm_service
from app.matcher import worker_matcher
from app.prompts import (
    build_job_request_messages,
    build_translate_messages,
    build_work_note_messages,
)
from app.rag import knowledge_base
from app.schemas import (
    REQUIRED_JOB_SLOTS,
    VALID_CROPS,
    VALID_DETECTED_CROPS,
    HealthModels,
    HealthResponse,
    JobRequestResponse,
    JobSlots,
    RuntimeDiagnostics,
    TermExplanation,
    TranslateVoiceResponse,
    TTSRequest,
    TTSResponse,
    WorkNoteRequest,
    WorkNoteResponse,
    WorkNoteTask,
)
from app.stt import AudioDecodeError, stt_service
from app.tts import tts_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
FRONTEND_DIST_DIR = BASE_DIR / "frontend" / "dist"
PREBUILT_FRONTEND_DIR = STATIC_DIR / "frontend_dist"


def _get_active_frontend_dir() -> Path | None:
    """로컬 재빌드본(frontend/dist) → Git 포함 사전 빌드본(static/frontend_dist) 순으로 탐색."""
    if (FRONTEND_DIST_DIR / "index.html").is_file():
        return FRONTEND_DIST_DIR
    if (PREBUILT_FRONTEND_DIR / "index.html").is_file():
        return PREBUILT_FRONTEND_DIR
    return None


class APIError(Exception):
    """공통 에러 응답 형식({"error_code": ..., "message": ...})용 예외."""

    def __init__(self, status_code: int, error_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.error_code = error_code
        self.message = message


def _preload_stt_background() -> None:
    try:
        stt_service.ensure_loaded()
        logger.info("STT model auto-preloaded.")
    except Exception as exc:
        logger.warning("STT preload failed (will retry on first request): %s", exc)


_last_timings_ms: dict[str, float] = {}


def _record_pipeline_timing(
    response: Response,
    *,
    endpoint: str,
    stt_ms: float = 0.0,
    llm_ms: float = 0.0,
    guardrail_ms: float = 0.0,
    tts_ms: float = 0.0,
    total_ms: float = 0.0,
    skip_tts: bool = False,
) -> None:
    stt_status = stt_service.status()
    stt_device = str(stt_status.get("device") or "auto")
    timing_payload: dict[str, Any] = {
        "endpoint": endpoint,
        "stt_ms": round(stt_ms, 1),
        "llm_ms": round(llm_ms, 1),
        "guardrail_ms": round(guardrail_ms, 1),
        "tts_ms": round(tts_ms, 1),
        "total_ms": round(total_ms, 1),
        "skip_tts": skip_tts,
        "stt_device": stt_device,
    }
    _last_timings_ms.clear()
    _last_timings_ms.update(
        {
            "stt_ms": round(stt_ms, 1),
            "llm_ms": round(llm_ms, 1),
            "guardrail_ms": round(guardrail_ms, 1),
            "tts_ms": round(tts_ms, 1),
            "total_ms": round(total_ms, 1),
        }
    )
    server_timing = (
        f"stt;dur={stt_ms:.1f}, llm;dur={llm_ms:.1f}, "
        f"guardrail;dur={guardrail_ms:.1f}, tts;dur={tts_ms:.1f}, total;dur={total_ms:.1f}"
    )
    response.headers["Server-Timing"] = server_timing
    response.headers["X-Pipeline-Timing"] = json.dumps(timing_payload, ensure_ascii=True)
    logger.info(
        "[timing] %s stt=%.1fms(%s) llm=%.1fms guardrail=%.1fms tts=%.1fms(skip=%s) total=%.1fms",
        endpoint,
        stt_ms,
        stt_device,
        llm_ms,
        guardrail_ms,
        tts_ms,
        skip_tts,
        total_ms,
    )


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info(
        "오늘밭 AI 서버 설정 — HOST=%s PORT=%s STT=%s(beam=%d) LLM=%s (ctx=%d, keep_alive=%s) TTS=%s/%s PRELOAD=%s",
        settings.host,
        settings.port,
        settings.whisper_model,
        settings.whisper_beam_size,
        settings.ollama_model,
        settings.ollama_num_ctx,
        settings.ollama_keep_alive,
        settings.tts_voice_ko,
        settings.tts_voice_vi,
        settings.preload_models_on_startup,
    )
    warmup_task: asyncio.Task[bool] | None = None
    if settings.preload_models_on_startup:
        threading.Thread(target=_preload_stt_background, daemon=True).start()
        warmup_task = asyncio.create_task(llm_service.warmup_model())
    try:
        yield
    finally:
        if warmup_task is not None and not warmup_task.done():
            warmup_task.cancel()
        await llm_service.aclose()


app = FastAPI(
    title="오늘밭 AI 백엔드",
    description="의성군 특화 온프레미스 로컬 음성대화(한국어·경북 사투리 ↔ 베트남어) AI 서빙 API",
    version="1.0.0",
    lifespan=lifespan,
)

# 팀원(권태욱) 로컬/외부 프론트엔드 연동을 위해 CORS_ORIGINS 설정값 적용 (기본: "*")
_cors_origins = list(settings.cors_origins)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False if "*" in _cors_origins else True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Server-Timing", "X-Pipeline-Timing"],
)


@app.middleware("http")
async def add_private_network_access_header(request: Request, call_next):
    """Chrome Private Network Access(PNA) 정책으로 로컬 IP 호출이 차단되지 않도록 응답 헤더 허용."""
    response = await call_next(request)
    response.headers["Access-Control-Allow-Private-Network"] = "true"
    return response

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(APIError)
async def api_error_handler(_request: Request, exc: APIError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error_code": exc.error_code, "message": exc.message},
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    code = "STT_EMPTY_AUDIO" if exc.status_code == 400 and "음성" in str(exc.detail) else "INTERNAL_ERROR"
    return JSONResponse(
        status_code=exc.status_code,
        content={"error_code": code, "message": str(exc.detail)},
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error_code": "INVALID_REQUEST",
            "message": "요청 필드 형식 또는 필수 값을 확인해 주세요.",
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.exception("Unhandled server error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={
            "error_code": "INTERNAL_ERROR",
            "message": "서버 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.",
        },
    )


def _normalize_crop(crop: str) -> str:
    cleaned = (crop or "").strip()
    return cleaned if cleaned in VALID_CROPS else "기타"


def _normalize_detected_crop(raw_value: str, fallback: str | None, has_agri_hits: bool) -> str:
    cleaned = (raw_value or "").strip()
    if cleaned in VALID_DETECTED_CROPS:
        return cleaned
    if fallback and fallback in VALID_CROPS:
        return fallback
    return "기타" if has_agri_hits else "일상"


def _normalize_speaker(speaker: str) -> str:
    cleaned = (speaker or "farmer").strip().lower()
    return "worker" if cleaned == "worker" else "farmer"


async def _resolve_input_text(
    *,
    audio: UploadFile | None,
    text_override: str | None,
    language: str,
    initial_prompt: str | None,
) -> tuple[str, float]:
    """text_override가 있으면 즉시 반환하고, 없으면 업로드 오디오를 STT로 변환해 (text, stt_ms)를 반환한다."""
    if text_override is not None and text_override.strip():
        return text_override.strip(), 0.0

    if audio is None:
        raise APIError(
            status_code=400,
            error_code="STT_EMPTY_AUDIO",
            message="음성이 인식되지 않았습니다. 버튼을 누른 상태로 다시 말씀해 주세요.",
        )

    raw_bytes = await audio.read(settings.max_audio_bytes + 1)
    await audio.close()
    if not raw_bytes:
        raise APIError(
            status_code=400,
            error_code="STT_EMPTY_AUDIO",
            message="음성이 인식되지 않았습니다. 버튼을 누른 상태로 다시 말씀해 주세요.",
        )
    if len(raw_bytes) > settings.max_audio_bytes:
        raise APIError(
            status_code=413,
            error_code="INTERNAL_ERROR",
            message=f"오디오 파일 크기는 최대 {settings.max_audio_bytes // (1024 * 1024)}MB까지 가능합니다.",
        )

    t0 = time.perf_counter()
    try:
        stt_res = await run_in_threadpool(
            stt_service.transcribe_bytes,
            raw_bytes,
            language,
            initial_prompt,
        )
    except AudioDecodeError as exc:
        raise APIError(
            status_code=400,
            error_code="STT_EMPTY_AUDIO",
            message=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("STT failed")
        raise APIError(
            status_code=500,
            error_code="INTERNAL_ERROR",
            message=f"음성 인식 처리 중 오류가 발생했습니다: {exc}",
        ) from exc
    stt_ms = (time.perf_counter() - t0) * 1000.0

    if not stt_res.text.strip():
        raise APIError(
            status_code=400,
            error_code="STT_EMPTY_AUDIO",
            message="음성이 인식되지 않았습니다. 버튼을 누른 상태로 다시 말씀해 주세요.",
        )
    return stt_res.text.strip(), stt_ms


def _parse_job_slots(raw_slots: str) -> JobSlots:
    if not raw_slots or not raw_slots.strip():
        return JobSlots()
    try:
        data = json.loads(raw_slots)
    except json.JSONDecodeError as exc:
        raise APIError(
            status_code=400,
            error_code="INVALID_REQUEST",
            message="current_slots JSON 형식이 올바르지 않습니다.",
        ) from exc
    if not isinstance(data, dict):
        raise APIError(
            status_code=400,
            error_code="INVALID_REQUEST",
            message="current_slots는 JSON 객체여야 합니다.",
        )
    return _coerce_slots(data)


def _coerce_slots(data: dict[str, Any], fallback: JobSlots | None = None) -> JobSlots:
    base = fallback.model_dump() if fallback else {}
    merged: dict[str, Any] = {}
    for field_name in REQUIRED_JOB_SLOTS:
        val = data.get(field_name)
        if isinstance(val, str):
            val = val.strip() or None
        if val is None:
            val = base.get(field_name)
        if isinstance(val, str):
            val = val.strip() or None
        if field_name == "headcount" and val is not None:
            try:
                val = int(float(str(val).replace("명", "").strip()))
                if val <= 0:
                    val = None
            except ValueError:
                val = base.get("headcount")
        merged[field_name] = val
    return JobSlots(**merged)


@app.get("/")
async def index() -> FileResponse:
    active_dir = _get_active_frontend_dir()
    if active_dir is not None:
        return FileResponse(
            active_dir / "index.html",
            headers={"Cache-Control": "no-cache, must-revalidate"},
        )
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/console")
async def debug_console() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    llm_health = await llm_service.check_health()
    stt_info = stt_service.status()
    return HealthResponse(
        status="ok",
        models=HealthModels(
            stt=stt_service.status_label(),
            llm=str(llm_health.get("status", "offline")),
            tts=tts_service.status_label(),
        ),
        diagnostics=RuntimeDiagnostics(
            stt_model=str(stt_info.get("model", settings.whisper_model)),
            stt_device=str(stt_info.get("device", "auto")),
            stt_compute_type=str(stt_info.get("compute_type", "auto")),
            stt_beam_size=int(stt_info.get("beam_size", settings.whisper_beam_size)),
            stt_fallback_reason=stt_info.get("fallback_reason"),
            llm_model=settings.ollama_model,
            tts_cache_size=tts_service.cache_size(),
            last_timings_ms=dict(_last_timings_ms),
        ),
    )


@app.post("/api/tts", response_model=TTSResponse)
async def synthesize_tts(req: TTSRequest, response: Response) -> TTSResponse:
    """무음 폴백 WAV이거나 캐시가 유실된 카드·비동기 재생 요청에서 실제 뉴럴 MP3를 합성한다."""
    t0 = time.perf_counter()
    audio_base64 = await tts_service.synthesize_real_base64(req.text, lang=req.lang)
    tts_ms = (time.perf_counter() - t0) * 1000.0
    response.headers["Server-Timing"] = f"tts;dur={tts_ms:.1f}"
    if not audio_base64:
        raise APIError(
            status_code=503,
            error_code="TTS_UNAVAILABLE",
            message="음성 합성에 일시적으로 실패했습니다. 잠시 후 듣기를 다시 눌러 주세요.",
        )
    return TTSResponse(lang=req.lang, audio_base64=audio_base64)


@app.post("/api/translate-voice", response_model=TranslateVoiceResponse)
async def translate_voice(
    response: Response,
    speaker: str = Form("farmer"),
    crop: str = Form("auto"),
    context: str = Form(""),
    skip_tts: bool = Form(False),
    audio: UploadFile | None = File(None),
    text_override: str | None = Form(None),
) -> TranslateVoiceResponse:
    total_t0 = time.perf_counter()
    spk = _normalize_speaker(speaker)
    requested_crop = (crop or "auto").strip()
    explicit_crop = requested_crop if requested_crop in VALID_CROPS and requested_crop != "기타" else None

    # 1단: 수동 선택 없이도 4대 작목·사투리·일상 표현이 담긴 압축 initial_prompt 주입 후 STT 수행
    stt_prompt = knowledge_base.build_stt_initial_prompt(crop=explicit_crop or "auto", speaker=spk)
    source_lang = "ko" if spk == "farmer" else "vi"
    target_lang = "vi" if spk == "farmer" else "ko"
    source_text, stt_ms = await _resolve_input_text(
        audio=audio,
        text_override=text_override,
        language=source_lang,
        initial_prompt=stt_prompt,
    )

    # 2단: 발화 + 직전 맥락에서 작목 자동 추론 → 상위 3개 용어만 압축 검색 (안전매뉴얼은 가드레일에서 0ms 처리)
    inferred_crop = explicit_crop or knowledge_base.infer_crop_from_text(source_text, context)
    agri_hits = knowledge_base.search_agri_terms(query=source_text, crop=inferred_crop or "auto", top_k=3)

    # 3단: 슬림 JSON 생성 (농가 4필드 / 근로자 3필드) — 나머지 필드는 파이썬이 0ms 조립
    messages = build_translate_messages(
        source_text=source_text,
        speaker=spk,
        crop=inferred_crop,
        context=context,
        agri_hits=agri_hits,
        slim=True,
    )
    llm_t0 = time.perf_counter()
    try:
        llm_out = await llm_service.chat_json(
            messages=messages,
            temperature=0.1,
            num_ctx=2048,
            num_predict=450,
        )
    except LLMTimeoutError as exc:
        raise APIError(status_code=504, error_code="LLM_TIMEOUT", message=str(exc)) from exc
    except LLMServiceError as exc:
        raise APIError(status_code=503, error_code="INTERNAL_ERROR", message=str(exc)) from exc
    llm_ms = (time.perf_counter() - llm_t0) * 1000.0

    guardrail_t0 = time.perf_counter()
    detected_crop = _normalize_detected_crop(
        str(llm_out.get("detected_crop") or ""),
        fallback=inferred_crop,
        has_agri_hits=any(h.item.get("category") in ("agri_term", "ambiguous_verb") for h in agri_hits),
    )

    if spk == "worker":
        translated_text = str(llm_out.get("translated_text") or llm_out.get("normalized_ko") or source_text).strip()
        normalized_ko = str(llm_out.get("normalized_ko") or translated_text).strip()
    else:
        normalized_ko = str(llm_out.get("normalized_ko") or source_text).strip()
        translated_text = str(llm_out.get("translated_text") or normalized_ko).strip()
    korean_summary = str(llm_out.get("korean_summary") or normalized_ko).strip()

    # 규칙 기반 안전 가드레일 먼저 계산해, 위험·농작업 발화가 "일상"으로 오분류되지 않도록 0ms 보정
    llm_alert = llm_out.get("safety_alert") if isinstance(llm_out.get("safety_alert"), dict) else None
    safety_alert = enforce_safety_guardrail(
        source_text=source_text,
        normalized_ko=normalized_ko,
        translated_text=translated_text,
        target_lang=target_lang,
        llm_safety_alert=llm_alert,
    )

    direct_crop = knowledge_base.infer_crop_from_text(source_text)
    has_direct_agri_term = any(
        bool(h.matched_alias) and h.item.get("category") in ("agri_term", "ambiguous_verb")
        for h in agri_hits
    )
    has_work_safety_risk = safety_alert.is_risk and safety_alert.category in (
        "pesticide",
        "machinery",
        "emergency",
        "heatwave",
    )
    if detected_crop == "일상" and (direct_crop or has_direct_agri_term or has_work_safety_risk):
        detected_crop = direct_crop or inferred_crop or "기타"

    raw_actions = llm_out.get("action_guide")
    action_guide = [str(a).strip() for a in raw_actions if str(a).strip()] if isinstance(raw_actions, list) else []

    # Zod min(1) 계약 방어: LLM이 terms_explained를 생략하면 파이썬 사전 매칭 결과로 0ms 조립
    agri_meaning_map = {str(h.item["term"]).strip(): str(h.item["meaning_ko"]).strip() for h in agri_hits}
    raw_terms = llm_out.get("terms_explained")
    terms_explained: list[TermExplanation] = []
    if isinstance(raw_terms, list):
        for t in raw_terms:
            if not isinstance(t, dict):
                continue
            term = str(t.get("term") or "").strip()
            meaning = str(t.get("meaning") or "").strip()
            if not term:
                continue
            if not meaning:
                meaning = agri_meaning_map.get(term, "")
            if not meaning:
                continue
            terms_explained.append(TermExplanation(term=term, meaning=meaning))
    if not terms_explained and agri_hits and detected_crop != "일상":
        qualified_hits = [h for h in agri_hits if h.matched_alias or h.score >= 3.0]
        for h in qualified_hits[:3]:
            term = str(h.item.get("term") or "").strip()
            meaning = str(h.item.get("meaning_ko") or "").strip()
            if term and meaning:
                terms_explained.append(TermExplanation(term=term, meaning=meaning))
    guardrail_ms = (time.perf_counter() - guardrail_t0) * 1000.0

    tts_t0 = time.perf_counter()
    audio_base64 = "" if skip_tts else await tts_service.synthesize_base64(translated_text, lang=target_lang)
    tts_ms = 0.0 if skip_tts else (time.perf_counter() - tts_t0) * 1000.0
    total_ms = (time.perf_counter() - total_t0) * 1000.0

    _record_pipeline_timing(
        response,
        endpoint="/api/translate-voice",
        stt_ms=stt_ms,
        llm_ms=llm_ms,
        guardrail_ms=guardrail_ms,
        tts_ms=tts_ms,
        total_ms=total_ms,
        skip_tts=skip_tts,
    )

    return TranslateVoiceResponse(
        message_id=f"msg_{uuid.uuid4().hex[:8]}",
        speaker=spk,  # type: ignore[arg-type]
        source_lang=source_lang,  # type: ignore[arg-type]
        target_lang=target_lang,  # type: ignore[arg-type]
        detected_crop=detected_crop,
        source_text=source_text,
        normalized_ko=normalized_ko,
        translated_text=translated_text,
        korean_summary=korean_summary,
        action_guide=action_guide,
        terms_explained=terms_explained,
        safety_alert=safety_alert,
        audio_base64=audio_base64,
    )


@app.post("/api/work-note", response_model=WorkNoteResponse)
async def create_work_note(req: WorkNoteRequest, response: Response) -> WorkNoteResponse:
    total_t0 = time.perf_counter()
    msg_dicts = [m.model_dump() for m in req.messages if m.source_text.strip() or m.translated_text.strip()]
    joined_msgs = " ".join(f"{m['source_text']} {m['translated_text']}" for m in msg_dicts)
    requested_crop = (req.crop or "auto").strip()
    hint_crop = (
        requested_crop
        if requested_crop in VALID_CROPS and requested_crop != "기타"
        else (knowledge_base.infer_crop_from_text(joined_msgs) or "auto")
    )
    messages = build_work_note_messages(crop=hint_crop, messages=msg_dicts)

    llm_t0 = time.perf_counter()
    try:
        llm_out = await llm_service.chat_json(messages=messages, temperature=0.1)
    except LLMTimeoutError as exc:
        raise APIError(status_code=504, error_code="LLM_TIMEOUT", message=str(exc)) from exc
    except LLMServiceError as exc:
        raise APIError(status_code=503, error_code="INTERNAL_ERROR", message=str(exc)) from exc
    llm_ms = (time.perf_counter() - llm_t0) * 1000.0

    llm_crop = str(llm_out.get("crop") or "").strip()
    if llm_crop in VALID_CROPS:
        crop_norm = llm_crop
    elif hint_crop in VALID_CROPS:
        crop_norm = hint_crop
    else:
        crop_norm = "기타"

    # Zod min(1) 계약 방어: text_ko와 text_vi가 모두 비어 있지 않도록 보완하고 최소 1개 보장
    tasks: list[WorkNoteTask] = []
    raw_tasks = llm_out.get("tasks")
    if isinstance(raw_tasks, list):
        for idx, t in enumerate(raw_tasks, start=1):
            if not isinstance(t, dict):
                continue
            step_val = t.get("step")
            try:
                step = int(step_val) if step_val is not None else idx
            except (ValueError, TypeError):
                step = idx
            text_ko = str(t.get("text_ko") or "").strip()
            text_vi = str(t.get("text_vi") or "").strip()
            if not text_ko and not text_vi:
                continue
            if not text_ko:
                text_ko = text_vi
            if not text_vi:
                text_vi = text_ko
            tasks.append(WorkNoteTask(step=step, text_ko=text_ko, text_vi=text_vi))

    if not tasks:
        if msg_dicts:
            first_msg = msg_dicts[0]
            fb_ko = (first_msg.get("source_text") or first_msg.get("translated_text") or f"{crop_norm} 작업 진행").strip()
            fb_vi = (first_msg.get("translated_text") or fb_ko).strip()
        else:
            fb_ko = f"{crop_norm} 현장 지시 내용 확인 및 작업 진행"
            fb_vi = f"Xác nhận hướng dẫn và thực hiện công việc ({crop_norm})"
        tasks.append(WorkNoteTask(step=1, text_ko=fb_ko, text_vi=fb_vi))

    def _str_list(key: str) -> list[str]:
        val = llm_out.get(key)
        if not isinstance(val, list):
            return []
        return [str(x).strip() for x in val if str(x).strip()]

    title_ko = str(llm_out.get("title_ko") or f"{crop_norm} 농작업 지시").strip() or f"{crop_norm} 농작업 지시"
    title_vi = str(llm_out.get("title_vi") or f"Hướng dẫn làm việc ({crop_norm})").strip() or f"Hướng dẫn làm việc ({crop_norm})"
    done_ko = str(llm_out.get("done_criteria_ko") or "").strip() or "지정된 구역의 작업 지시를 모두 마치면 완료"
    done_vi = str(llm_out.get("done_criteria_vi") or "").strip() or "Hoàn thành khi thực hiện xong toàn bộ hướng dẫn tại khu vực được giao"

    # 근로자 재확인용 베트남어 요약 음성 생성 (skip_tts=True면 비동기 후속 합성)
    tts_parts = [title_vi]
    for task in tasks[:4]:
        if task.text_vi:
            tts_parts.append(f"Bước {task.step}: {task.text_vi}")
    if done_vi:
        tts_parts.append(done_vi)
    tts_t0 = time.perf_counter()
    tts_summary_base64 = "" if req.skip_tts else await tts_service.synthesize_base64(". ".join(tts_parts), lang="vi")
    tts_ms = 0.0 if req.skip_tts else (time.perf_counter() - tts_t0) * 1000.0
    total_ms = (time.perf_counter() - total_t0) * 1000.0
    _record_pipeline_timing(
        response,
        endpoint="/api/work-note",
        stt_ms=0.0,
        llm_ms=llm_ms,
        guardrail_ms=0.0,
        tts_ms=tts_ms,
        total_ms=total_ms,
        skip_tts=req.skip_tts,
    )

    date_tag = datetime.now().strftime("%Y%m%d")
    return WorkNoteResponse(
        note_id=f"note_{date_tag}_{uuid.uuid4().hex[:4]}",
        crop=crop_norm,
        title_ko=title_ko,
        title_vi=title_vi,
        tasks=tasks,
        tools_ko=_str_list("tools_ko"),
        tools_vi=_str_list("tools_vi"),
        cautions_ko=_str_list("cautions_ko"),
        cautions_vi=_str_list("cautions_vi"),
        done_criteria_ko=done_ko,
        done_criteria_vi=done_vi,
        tts_summary_base64=tts_summary_base64,
    )


@app.post("/api/job-request", response_model=JobRequestResponse)
async def job_request(
    response: Response,
    current_slots: str = Form("{}"),
    skip_tts: bool = Form(False),
    audio: UploadFile | None = File(None),
    text_override: str | None = Form(None),
) -> JobRequestResponse:
    total_t0 = time.perf_counter()
    existing_slots = _parse_job_slots(current_slots)

    stt_prompt = (
        "경북 의성군 농가 일손 요청: 사과, 마늘, 자두, 복숭아, 안계면, 의성읍, 봉양면, "
        "내일, 모레, 세 명, 네 명, 8시부터 5시, 초보 가능, 숙련자."
    )
    transcript, stt_ms = await _resolve_input_text(
        audio=audio,
        text_override=text_override,
        language="ko",
        initial_prompt=stt_prompt,
    )

    messages = build_job_request_messages(transcript=transcript, current_slots=existing_slots)
    llm_t0 = time.perf_counter()
    try:
        llm_out = await llm_service.chat_json(
            messages=messages,
            temperature=0.1,
            num_ctx=1536,
            num_predict=220,
        )
    except LLMTimeoutError as exc:
        raise APIError(status_code=504, error_code="LLM_TIMEOUT", message=str(exc)) from exc
    except LLMServiceError as exc:
        raise APIError(status_code=503, error_code="INTERNAL_ERROR", message=str(exc)) from exc
    llm_ms = (time.perf_counter() - llm_t0) * 1000.0

    raw_updated = llm_out.get("updated_slots")
    updated_slots = _coerce_slots(
        raw_updated if isinstance(raw_updated, dict) else {},
        fallback=existing_slots,
    )

    # 코드 레벨에서 필수 6개 슬롯 검증으로 missing_fields와 is_completed를 확정
    slot_dump = updated_slots.model_dump()
    missing_fields = [f for f in REQUIRED_JOB_SLOTS if slot_dump.get(f) is None or slot_dump.get(f) == ""]
    is_completed = len(missing_fields) == 0

    recommended_workers = worker_matcher.recommend(updated_slots, top_k=3) if is_completed else []

    reply_text = str(llm_out.get("reply_text") or "").strip()
    if not reply_text:
        if is_completed:
            reply_text = (
                f"네, {updated_slots.date} {updated_slots.crop} 작업 {updated_slots.headcount}명 요청이 완료되었습니다. "
                "추천 인력 후보 3명을 확인해 주세요."
            )
        else:
            field_labels = {
                "date": "작업 날짜",
                "location": "작업지 위치",
                "crop": "작목",
                "headcount": "필요 인원",
                "work_time": "작업 시간",
                "experience_level": "숙련도 필요 여부",
            }
            missing_ko = ", ".join(field_labels.get(f, f) for f in missing_fields)
            reply_text = f"확인했습니다. 추가로 {missing_ko}만 말씀해 주세요."

    tts_t0 = time.perf_counter()
    reply_audio_base64 = "" if skip_tts else await tts_service.synthesize_base64(reply_text, lang="ko")
    tts_ms = 0.0 if skip_tts else (time.perf_counter() - tts_t0) * 1000.0
    total_ms = (time.perf_counter() - total_t0) * 1000.0
    _record_pipeline_timing(
        response,
        endpoint="/api/job-request",
        stt_ms=stt_ms,
        llm_ms=llm_ms,
        guardrail_ms=0.0,
        tts_ms=tts_ms,
        total_ms=total_ms,
        skip_tts=skip_tts,
    )

    return JobRequestResponse(
        transcript=transcript,
        updated_slots=updated_slots,
        missing_fields=missing_fields,
        is_completed=is_completed,
        reply_text=reply_text,
        reply_audio_base64=reply_audio_base64,
        recommended_workers=recommended_workers,
    )


@app.get("/{asset_path:path}", include_in_schema=False)
async def serve_frontend_asset(asset_path: str) -> Response:
    """정식 프론트엔드(frontend/dist 또는 static/frontend_dist) 정적 자산 서빙 (경로 탈출 방지 및 /api/* 미매칭 시 JSON 404)."""
    active_dir = _get_active_frontend_dir()
    if asset_path.startswith("api/") or asset_path == "api" or active_dir is None:
        return JSONResponse(
            status_code=404,
            content={"error_code": "NOT_FOUND", "message": "요청한 경로를 찾을 수 없습니다."},
        )

    dist_root = active_dir.resolve()
    candidate = (dist_root / asset_path).resolve()
    if candidate.is_relative_to(dist_root) and candidate.is_file():
        return FileResponse(candidate)

    return JSONResponse(
        status_code=404,
        content={"error_code": "NOT_FOUND", "message": "요청한 리소스를 찾을 수 없습니다."},
    )
