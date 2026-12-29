from __future__ import annotations

import asyncio
import json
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


def _is_model_matched(target: str, installed_names: list[str]) -> bool:
    target_norm = target.strip()
    for name in installed_names:
        if name == target_norm:
            return True
        # 'llama3.2' 설정 시 'llama3.2:latest'와 매칭 허용
        if ":" not in target_norm and name == f"{target_norm}:latest":
            return True
    return False


class LLMService:
    """Ollama HTTP API 기반 대화 서비스."""

    def __init__(self) -> None:
        self._pull_task: asyncio.Task[None] | None = None
        self._pulling: bool = False
        self._pull_status: str | None = None
        self._pull_percent: int | None = None
        self._pull_error: str | None = None

    def pull_state(self) -> dict[str, Any]:
        return {
            "pulling": self._pulling,
            "pull_status": self._pull_status,
            "pull_percent": self._pull_percent,
            "pull_error": self._pull_error,
        }

    async def start_pull_configured_model(self) -> dict[str, Any]:
        """서버에 설정된 OLLAMA_MODEL만 백그라운드로 다운로드 (임의 외부 모델명 입력 차단)."""
        health = await self.check_health()
        if not health["reachable"]:
            raise LLMServiceError("Ollama 서버에 연결할 수 없습니다. Ollama가 실행 중인지 확인해 주세요.")
        if health["model_available"]:
            return {"already_installed": True, **self.pull_state()}
        if self._pulling and self._pull_task and not self._pull_task.done():
            return {"already_installed": False, **self.pull_state()}

        self._pulling = True
        self._pull_status = f"'{settings.ollama_model}' 다운로드 준비 중..."
        self._pull_percent = 0
        self._pull_error = None
        self._pull_task = asyncio.create_task(self._run_pull())
        return {"already_installed": False, **self.pull_state()}

    async def _run_pull(self) -> None:
        url = f"{settings.ollama_base_url}/api/pull"
        payload = {"model": settings.ollama_model, "stream": True}
        try:
            timeout = httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)
            async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
                async with client.stream("POST", url, json=payload) as resp:
                    resp.raise_for_status()
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        try:
                            chunk = json.loads(line)
                        except ValueError:
                            continue
                        if chunk.get("error"):
                            raise LLMServiceError(str(chunk["error"]))
                        status_text = chunk.get("status")
                        if isinstance(status_text, str) and status_text:
                            self._pull_status = status_text
                        total = chunk.get("total")
                        completed = chunk.get("completed")
                        if isinstance(total, (int, float)) and total > 0 and isinstance(completed, (int, float)):
                            self._pull_percent = min(100, int((completed / total) * 100))
            self._pull_status = "completed"
            self._pull_percent = 100
            self._pull_error = None
            logger.info("Finished pulling Ollama model=%s", settings.ollama_model)
        except Exception as exc:
            logger.exception("Failed to pull Ollama model=%s", settings.ollama_model)
            self._pull_error = f"모델 다운로드 실패: {exc}"
        finally:
            self._pulling = False

    async def check_health(self) -> dict[str, Any]:
        url = f"{settings.ollama_base_url}/api/tags"
        try:
            # trust_env=False: 시스템/VPN 프록시 환경변수가 로컬 Ollama(127.0.0.1) 요청을 가로채지 않도록 방지
            async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
            models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
            target_ready = _is_model_matched(settings.ollama_model, models)
            return {
                "reachable": True,
                "model": settings.ollama_model,
                "model_available": target_ready,
                "installed_models": models,
                "error": None,
                **self.pull_state(),
            }
        except Exception as exc:
            return {
                "reachable": False,
                "model": settings.ollama_model,
                "model_available": False,
                "installed_models": [],
                "error": f"Ollama에 연결할 수 없습니다: {type(exc).__name__}",
                **self.pull_state(),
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

        spoken_style_guard = (
            "\n\n[음성 대화 지침] 답변은 음성(TTS)으로 바로 읽힙니다. "
            "별표(*), 해시(#), 번호 목록 같은 마크다운 기호나 괄호 부연설명을 쓰지 말고, "
            "실제 사람이 마주 보고 말하듯 자연스럽고 부드러운 구어체로 1~3문장 내외로 답하세요. "
            "끝에 기계적인 '무엇을 도와드릴까요?' 같은 상투적인 문구를 반복하지 마세요."
        )
        effective_system_prompt = f"{settings.system_prompt.strip()}{spoken_style_guard}"

        payload = {
            "model": settings.ollama_model,
            "messages": [{"role": "system", "content": effective_system_prompt}, *sanitized],
            "stream": False,
        }
        url = f"{settings.ollama_base_url}/api/chat"
        start = time.perf_counter()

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
        except ValueError as exc:
            logger.warning("Invalid JSON from Ollama")
            raise LLMServiceError("대화 모델 서버가 올바르지 않은 응답 형식을 반환했습니다.") from exc

        message = data.get("message") if isinstance(data, dict) else None
        reply = ((message or {}).get("content") or "").strip() if isinstance(message, dict) else ""
        if not reply:
            raise LLMServiceError("대화 모델이 빈 응답을 반환했습니다.")

        elapsed = time.perf_counter() - start
        return ChatResult(reply=reply, model=settings.ollama_model, elapsed_sec=elapsed)


llm_service = LLMService()
