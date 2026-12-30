from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", flags=re.IGNORECASE)


class LLMServiceError(RuntimeError):
    """Ollama 호출 실패 (연결 오류·HTTP 오류·파싱 실패)."""


class LLMTimeoutError(LLMServiceError):
    """Ollama 응답 시간 초과."""


def _is_model_matched(target: str, installed_names: list[str]) -> bool:
    target_norm = target.strip()
    for name in installed_names:
        if name == target_norm:
            return True
        if ":" not in target_norm and name == f"{target_norm}:latest":
            return True
    return False


def parse_json_object(raw_text: str) -> dict[str, Any]:
    """LLM 출력 문자열에서 JSON 객체를 안전하게 파싱한다 (코드 펜스·앞뒤 잡텍스트 복구)."""
    text = (raw_text or "").strip()
    if not text:
        raise LLMServiceError("대화 모델이 빈 응답을 반환했습니다.")

    # 1) 순수 JSON 파싱 시도
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2) ```json ... ``` 코드 펜스 내부 추출
    fence_match = _CODE_FENCE_RE.search(text)
    if fence_match:
        try:
            parsed = json.loads(fence_match.group(1).strip())
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    # 3) 첫 '{' ~ 마지막 '}' 구간 추출
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    raise LLMServiceError("대화 모델이 유효한 JSON 형식을 반환하지 않았습니다.")


class LLMService:
    """Ollama /api/chat 클라이언트 (keep_alive=-1 상시 로드, format='json' 구조화 출력 강제)."""

    async def check_health(self) -> dict[str, Any]:
        url = f"{settings.ollama_base_url}/api/tags"
        try:
            async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            available = _is_model_matched(settings.ollama_model, models)
            return {
                "reachable": True,
                "model": settings.ollama_model,
                "model_available": available,
                "status": "ready" if available else "model_missing",
            }
        except Exception as exc:
            return {
                "reachable": False,
                "model": settings.ollama_model,
                "model_available": False,
                "status": "offline",
                "error": type(exc).__name__,
            }

    async def warmup_model(self) -> bool:
        """0토큰 요청으로 설정된 Ollama 모델을 GPU VRAM에 미리 상주시킨다 (실패 시 서버 기동 중단 없음)."""
        url = f"{settings.ollama_base_url}/api/generate"
        payload: dict[str, Any] = {
            "model": settings.ollama_model,
            "prompt": "",
            "stream": False,
            "keep_alive": settings.ollama_keep_alive,
            "options": {"num_ctx": settings.ollama_num_ctx},
        }
        try:
            async with httpx.AsyncClient(timeout=90.0, trust_env=False) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
            logger.info("Ollama model '%s' warmed up (keep_alive=%s).", settings.ollama_model, settings.ollama_keep_alive)
            return True
        except Exception as exc:
            logger.warning("Ollama warmup skipped for '%s': %s", settings.ollama_model, exc)
            return False

    async def chat_json(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.1,
    ) -> dict[str, Any]:
        """Ollama /api/chat을 호출해 구조화된 JSON 객체를 반환한다."""
        payload: dict[str, Any] = {
            "model": settings.ollama_model,
            "messages": messages,
            "stream": False,
            "format": "json",
            "keep_alive": settings.ollama_keep_alive,
            "options": {
                "temperature": temperature,
                "num_ctx": settings.ollama_num_ctx,
                "num_predict": settings.ollama_num_predict,
            },
        }
        url = f"{settings.ollama_base_url}/api/chat"
        try:
            async with httpx.AsyncClient(
                timeout=settings.ollama_timeout_sec,
                trust_env=False,
            ) as client:
                resp = await client.post(url, json=payload)
                resp.raise_for_status()
                data = resp.json()
        except httpx.TimeoutException as exc:
            logger.warning("Ollama timeout after %.1fs", settings.ollama_timeout_sec)
            raise LLMTimeoutError("대화 모델 응답 시간이 초과되었습니다. 잠시 후 다시 시도해 주세요.") from exc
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
            raise LLMServiceError("Ollama 서버에 연결할 수 없습니다. Ollama가 실행 중인지 확인해 주세요.") from exc
        except ValueError as exc:
            logger.warning("Invalid HTTP JSON from Ollama")
            raise LLMServiceError("대화 모델 서버가 올바르지 않은 응답을 반환했습니다.") from exc

        message = data.get("message") if isinstance(data, dict) else None
        content = message.get("content", "") if isinstance(message, dict) else ""
        return parse_json_object(str(content))


llm_service = LLMService()
