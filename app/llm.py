from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)


@dataclass
class ChatResult:
    reply: str
    model: str
    elapsed_sec: float


class LLMServiceError(RuntimeError):
    """LLM(Ollama) 호출 실패 시 사용자 안내 가능한 오류."""


class LLMService:
    """Ollama HTTP API 기반 대화 서비스."""

    async def check_health(self) -> dict[str, Any]:
        url = f"{settings.ollama_base_url}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
            models = [m.get("name", "") for m in data.get("models", [])]
            target_ready = any(
                name == settings.ollama_model or name.startswith(f"{settings.ollama_model}:")
                for name in models
            )
            return {
                "reachable": True,
                "model": settings.ollama_model,
                "model_available": target_ready,
                "installed_models": models,
                "error": None,
            }
        except Exception as exc:
            return {
                "reachable": False,
                "model": settings.ollama_model,
                "model_available": False,
                "installed_models": [],
                "error": f"Ollama에 연결할 수 없습니다: {type(exc).__name__}",
            }

    async def chat(self, history: list[dict[str, str]]) -> ChatResult:
        # 시스템 프롬프트는 항상 서버 설정을 우선 적용해 외부 입력이 지침을 덮어쓰지 않도록 함.
        sanitized: list[dict[str, str]] = []
        for item in history[-settings.max_history_messages :]:
            role = item.get("role")
            content = (item.get("content") or "").strip()
            if role in ("user", "assistant") and content:
                sanitized.append({"role": role, "content": content})

        if not sanitized:
            raise LLMServiceError("전달할 대화 내용이 비어 있습니다.")

        payload = {
            "model": settings.ollama_model,
            "messages": [{"role": "system", "content": settings.system_prompt}, *sanitized],
            "stream": False,
        }
        url = f"{settings.ollama_base_url}/api/chat"
        start = time.perf_counter()

        try:
            async with httpx.AsyncClient(timeout=settings.ollama_timeout_sec) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.TimeoutException as exc:
            logger.warning("Ollama timeout after %.1fs", settings.ollama_timeout_sec)
            raise LLMServiceError("대화 모델 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.") from exc
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            logger.warning("Ollama HTTP error status=%s", status)
            if status == 404:
                raise LLMServiceError(
                    f"Ollama에 '{settings.ollama_model}' 모델이 없습니다. 'ollama pull {settings.ollama_model}'을 먼저 실행하세요."
                ) from exc
            raise LLMServiceError(f"대화 모델 서버 오류가 발생했습니다 (HTTP {status}).") from exc
        except httpx.RequestError as exc:
            logger.warning("Ollama connection failed: %s", type(exc).__name__)
            raise LLMServiceError(
                "Ollama 서버에 연결할 수 없습니다. Ollama가 실행 중인지 확인해 주세요."
            ) from exc

        message = data.get("message") or {}
        reply = (message.get("content") or "").strip()
        if not reply:
            raise LLMServiceError("대화 모델이 빈 응답을 반환했습니다.")

        elapsed = time.perf_counter() - start
        return ChatResult(reply=reply, model=settings.ollama_model, elapsed_sec=elapsed)


llm_service = LLMService()
