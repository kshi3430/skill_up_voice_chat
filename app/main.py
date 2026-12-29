from __future__ import annotations

import json
import logging
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator, Literal

from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent import run_agent, run_agent_stream
from app.config import settings
from app.llm import LLMServiceError, llm_service
from app.stt import AudioDecodeError, stt_service
from app.tools import TOOL_LABELS, ToolInputError, format_now_kst, todo_store
from app.tts import TTSServiceError, tts_service

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "X-Accel-Buffering": "no",
}

def _preload_stt_background() -> None:
    try:
        stt_service.ensure_loaded()
        logger.info("STT model auto-preloaded on startup.")
    except Exception as exc:
        logger.warning("STT startup preload failed (will retry on request): %s", exc)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # 서버 기동 응답을 막지 않으면서 첫 요청 대기 시간을 줄이기 위해 백그라운드에서 STT 모델을 미리 로드
    threading.Thread(target=_preload_stt_background, daemon=True).start()
    yield


app = FastAPI(title="Voice Agent Demo", version="0.4.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    messages: list[ChatMessage] = Field(..., min_length=1)


class TTSRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=4000)
    voice: str | None = Field(default=None, max_length=32)


class TodoCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    due: str = Field(default="", max_length=100)


class TodoUpdateRequest(BaseModel):
    done: bool | None = None


def _format_sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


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


async def _read_validated_audio(audio: UploadFile) -> bytes:
    raw_bytes = await audio.read(settings.max_audio_bytes + 1)
    await audio.close()
    if len(raw_bytes) == 0:
        raise HTTPException(status_code=400, detail="빈 오디오 파일입니다.")
    if len(raw_bytes) > settings.max_audio_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"오디오 파일이 너무 큽니다. 최대 {settings.max_audio_bytes // (1024 * 1024)}MB까지 가능합니다.",
        )
    return raw_bytes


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
        "version": "0.4.0",
        "server_time_kst": format_now_kst(),
        "stt": stt_service.status(),
        "llm": ollama_status,
        "tts": tts_service.status(),
        "agent": {
            "max_steps": settings.max_agent_steps,
            "tools": list(TOOL_LABELS.keys()),
        },
    }


@app.get("/api/todos")
async def get_todos() -> dict:
    todos = await run_in_threadpool(todo_store.list_todos)
    return {"status": "ok", "todos": todos}


@app.post("/api/todos")
async def create_todo(req: TodoCreateRequest) -> dict:
    try:
        item = await run_in_threadpool(todo_store.add_todo, req.title, req.due)
    except ToolInputError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    todos = await run_in_threadpool(todo_store.list_todos)
    return {"status": "ok", "todo": item, "todos": todos}


@app.patch("/api/todos/{todo_id}")
async def update_todo(todo_id: int, req: TodoUpdateRequest) -> dict:
    try:
        item = await run_in_threadpool(todo_store.set_todo_done, todo_id, req.done)
    except ToolInputError as exc:
        code = 404 if "찾을 수 없습니다" in str(exc) else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    todos = await run_in_threadpool(todo_store.list_todos)
    return {"status": "ok", "todo": item, "todos": todos}


@app.delete("/api/todos/{todo_id}")
async def remove_todo(todo_id: int) -> dict:
    try:
        removed = await run_in_threadpool(todo_store.delete_todo, todo_id)
    except ToolInputError as exc:
        code = 404 if "찾을 수 없습니다" in str(exc) else 400
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    todos = await run_in_threadpool(todo_store.list_todos)
    return {"status": "ok", "deleted": removed, "todos": todos}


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
        result = await run_agent(history)
    except LLMServiceError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "reply": result.reply,
        "model": result.model,
        "llm_elapsed_sec": round(result.elapsed_sec, 2),
        "tool_events": result.tool_events,
    }


@app.post("/api/chat/stream")
async def chat_stream(req: ChatRequest) -> StreamingResponse:
    history = [m.model_dump() for m in req.messages]

    async def event_gen() -> AsyncGenerator[str, None]:
        try:
            async for event_name, payload in run_agent_stream(history):
                yield _format_sse(event_name, payload)
        except LLMServiceError as exc:
            yield _format_sse("error", {"message": str(exc), "stage": "agent"})
        except Exception as exc:
            logger.exception("Unexpected error in /api/chat/stream")
            yield _format_sse("error", {"message": f"처리 중 오류가 발생했습니다: {exc}", "stage": "agent"})

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=SSE_HEADERS)


@app.post("/api/voice-chat")
async def voice_chat(
    audio: UploadFile = File(...),
    history: str = Form("[]"),
) -> dict:
    parsed_history = _parse_history(history)
    raw_bytes = await _read_validated_audio(audio)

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
            "tool_events": [],
            "language": stt_result.language,
            "audio_duration_sec": round(stt_result.duration_sec, 2),
            "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
            "llm_elapsed_sec": 0.0,
        }

    conversation = [*parsed_history, {"role": "user", "content": stt_result.text}]
    try:
        agent_result = await run_agent(conversation)
    except LLMServiceError as exc:
        return {
            "empty_speech": False,
            "transcript": stt_result.text,
            "reply": "",
            "llm_error": str(exc),
            "tool_events": [],
            "language": stt_result.language,
            "audio_duration_sec": round(stt_result.duration_sec, 2),
            "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
            "llm_elapsed_sec": 0.0,
            "model": settings.ollama_model,
        }

    return {
        "empty_speech": False,
        "transcript": stt_result.text,
        "reply": agent_result.reply,
        "llm_error": None,
        "tool_events": agent_result.tool_events,
        "language": stt_result.language,
        "audio_duration_sec": round(stt_result.duration_sec, 2),
        "stt_elapsed_sec": round(stt_result.elapsed_sec, 2),
        "llm_elapsed_sec": round(agent_result.elapsed_sec, 2),
        "model": agent_result.model,
    }


@app.post("/api/voice-chat/stream")
async def voice_chat_stream(
    audio: UploadFile = File(...),
    history: str = Form("[]"),
) -> StreamingResponse:
    parsed_history = _parse_history(history)
    raw_bytes = await _read_validated_audio(audio)

    async def event_gen() -> AsyncGenerator[str, None]:
        try:
            stt_result = await run_in_threadpool(stt_service.transcribe_bytes, raw_bytes)
        except AudioDecodeError as exc:
            yield _format_sse("error", {"message": str(exc), "stage": "stt"})
            return
        except Exception as exc:
            logger.exception("STT failed in stream")
            yield _format_sse("error", {"message": f"음성 인식 처리 중 오류가 발생했습니다: {exc}", "stage": "stt"})
            return

        stt_elapsed = round(stt_result.elapsed_sec, 2)
        empty_speech = not bool(stt_result.text)
        yield _format_sse(
            "stt_done",
            {
                "empty_speech": empty_speech,
                "transcript": stt_result.text,
                "language": stt_result.language,
                "audio_duration_sec": round(stt_result.duration_sec, 2),
                "stt_elapsed_sec": stt_elapsed,
            },
        )
        if empty_speech:
            return

        conversation = [*parsed_history, {"role": "user", "content": stt_result.text}]
        try:
            async for event_name, payload in run_agent_stream(conversation):
                if event_name == "answer":
                    payload = {
                        **payload,
                        "transcript": stt_result.text,
                        "stt_elapsed_sec": stt_elapsed,
                    }
                yield _format_sse(event_name, payload)
        except LLMServiceError as exc:
            yield _format_sse(
                "error",
                {
                    "message": str(exc),
                    "stage": "agent",
                    "transcript": stt_result.text,
                    "stt_elapsed_sec": stt_elapsed,
                },
            )
        except Exception as exc:
            logger.exception("Unexpected error in /api/voice-chat/stream")
            yield _format_sse(
                "error",
                {
                    "message": f"답변 생성 중 오류가 발생했습니다: {exc}",
                    "stage": "agent",
                    "transcript": stt_result.text,
                    "stt_elapsed_sec": stt_elapsed,
                },
            )

    return StreamingResponse(event_gen(), media_type="text/event-stream", headers=SSE_HEADERS)
