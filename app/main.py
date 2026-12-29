from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import settings
from app.llm import LLMServiceError, llm_service
from app.stt import AudioDecodeError, stt_service
from app.tts import TTSServiceError, tts_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="Voice Chat Demo", version="0.2.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    voice: str | None = Field(default=None, max_length=32)


def _parse_history(raw_history: str) -> list[dict[str, str]]:
    if not raw_history or not raw_history.strip():
        return []
    try:
        parsed = json.loads(raw_history)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="history JSON 형식이 올바르지 않습니다.") from exc
    if not isinstance(parsed, list):
        raise HTTPException(status_code=400, detail="history는 배열이어야 합니다.")

    result: list[dict[str, str]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str) and content.strip():
            result.append({"role": role, "content": content.strip()[:4000]})
    return result


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "index.html",
        headers={"Cache-Control": "no-cache, must-revalidate"},
    )


@app.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@app.get("/api/health")
async def health() -> dict:
    ollama_status = await llm_service.check_health()
    return {
        "status": "ok",
        "stt": stt_service.status(),
        "llm": ollama_status,
        "tts": tts_service.status(),
    }


@app.post("/api/tts")
async def synthesize_speech(req: TTSRequest) -> Response:
    try:
        result = await tts_service.synthesize(req.text, voice_key=req.voice)
    except TTSServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return Response(
        content=result.audio_bytes,
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-store",
            "X-TTS-Voice": result.voice_key,
            "X-TTS-Elapsed": f"{result.elapsed_sec:.2f}",
        },
    )


@app.post("/api/stt/preload")
async def preload_stt() -> dict:
    try:
        await run_in_threadpool(stt_service.ensure_loaded)
    except Exception as exc:
        logger.exception("STT preload failed")
        raise HTTPException(status_code=500, detail=f"STT 모델 로드 실패: {exc}") from exc
    return {"status": "ok", "stt": stt_service.status()}


@app.post("/api/llm/pull")
async def pull_llm() -> dict:
    try:
        state = await llm_service.start_pull_configured_model()
    except LLMServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"status": "ok", "model": settings.ollama_model, **state}


@app.post("/api/chat")
async def chat(req: ChatRequest) -> dict:
    history = [m.model_dump() for m in req.messages]
    try:
        result = await llm_service.chat(history)
    except LLMServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "reply": result.reply,
        "model": result.model,
        "llm_elapsed_sec": round(result.elapsed_sec, 2),
    }


@app.post("/api/voice-chat")
async def voice_chat(
    audio: UploadFile = File(...),
    history: str = Form("[]"),
) -> dict:
    parsed_history = _parse_history(history)

    raw_bytes = await audio.read(settings.max_audio_bytes + 1)
    await audio.close()

    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="빈 오디오 파일입니다.")
    if len(raw_bytes) > settings.max_audio_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"오디오 파일이 너무 큽니다. 최대 {settings.max_audio_bytes // (1024 * 1024)}MB까지 가능합니다.",
        )

    try:
        stt_result = await run_in_threadpool(stt_service.transcribe_bytes, raw_bytes)
    except AudioDecodeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("STT failed")
        raise HTTPException(status_code=500, detail=f"음성 인식 처리 중 오류가 발생했습니다: {exc}") from exc

    if not stt_result.text:
        return {
            "empty_speech": True,
            "transcript": "",
            "reply": "",
            "llm_error": None,
            "language": stt_result.language,
            "audio_duration_sec": round(stt_result.duration_sec, 2),
            "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
            "llm_elapsed_sec": 0.0,
        }

    conversation = [*parsed_history, {"role": "user", "content": stt_result.text}]
    try:
        chat_result = await llm_service.chat(conversation)
    except LLMServiceError as exc:
        # STT 인식 결과는 보존해서 프론트엔드에서 사용자가 말한 내용은 확인할 수 있도록 반환
        return {
            "empty_speech": False,
            "transcript": stt_result.text,
            "reply": "",
            "llm_error": str(exc),
            "language": stt_result.language,
            "audio_duration_sec": round(stt_result.duration_sec, 2),
            "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
            "llm_elapsed_sec": 0.0,
            "model": settings.ollama_model,
        }

    return {
        "empty_speech": False,
        "transcript": stt_result.text,
        "reply": chat_result.reply,
        "llm_error": None,
        "language": stt_result.language,
        "audio_duration_sec": round(stt_result.duration_sec, 2),
        "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
        "llm_elapsed_sec": round(chat_result.elapsed_sec, 2),
        "model": chat_result.model,
    }
