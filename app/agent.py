from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator

from app.config import settings
from app.llm import (
    LLMServiceError,
    build_agent_system_prompt,
    llm_service,
    sanitize_user_history,
)
from app.tools import (
    OLLAMA_TOOLS_SCHEMA,
    TOOL_LABELS,
    execute_tool,
    parse_tool_arguments,
    summarize_tool_args,
)

logger = logging.getLogger(__name__)

_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*(\{[\s\S]*?\})\s*</tool_call>", re.IGNORECASE)
_CODE_JSON_RE = re.compile(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", re.IGNORECASE)


@dataclass
class AgentResult:
    reply: str
    model: str
    elapsed_sec: float
    tool_events: list[dict[str, Any]] = field(default_factory=list)


def _try_parse_inline_tool_json(raw_json: str) -> dict[str, Any] | None:
    try:
        obj = json.loads(raw_json)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None

    # {"name": "add_todo", "arguments": {...}} 또는 {"function": {"name": ..., "arguments": ...}}
    if isinstance(obj.get("function"), dict):
        fn = obj["function"]
        name = fn.get("name")
        args = fn.get("arguments", {})
    else:
        name = obj.get("name") or obj.get("tool")
        args = obj.get("arguments", obj.get("parameters", {}))

    if isinstance(name, str) and name.strip() in TOOL_LABELS:
        return {"function": {"name": name.strip(), "arguments": args}}
    return None


def _extract_tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    """표준 tool_calls 배열과 Qwen2.5 4-bit의 <tool_call> 텍스트 출력을 모두 인식."""
    raw_calls = message.get("tool_calls")
    valid: list[dict[str, Any]] = []
    if isinstance(raw_calls, list):
        for item in raw_calls:
            if not isinstance(item, dict):
                continue
            fn = item.get("function")
            if isinstance(fn, dict) and isinstance(fn.get("name"), str) and fn["name"].strip():
                valid.append(item)
    if valid:
        return valid

    content = (message.get("content") or "").strip()
    if not content:
        return []

    # 1) <tool_call>{...}</tool_call> 태그 감지
    for match in _TOOL_CALL_TAG_RE.findall(content):
        parsed = _try_parse_inline_tool_json(match)
        if parsed:
            valid.append(parsed)
    if valid:
        return valid

    # 2) 코드블록 또는 순수 JSON 단일 도구 호출 감지
    candidates = _CODE_JSON_RE.findall(content)
    if not candidates and content.startswith("{") and content.endswith("}"):
        candidates = [content]
    for cand in candidates:
        parsed = _try_parse_inline_tool_json(cand)
        if parsed:
            valid.append(parsed)

    return valid


def _clean_final_reply(text: str) -> str:
    cleaned = _TOOL_CALL_TAG_RE.sub("", text or "").strip()
    return cleaned


async def run_agent_stream(
    history: list[dict[str, str]],
    *,
    max_steps: int | None = None,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Ollama 네이티브 tool_calls 기반 에이전트 루프 (최대 max_steps회 도구 실행 제한).

    Yields:
      ("tool_start", {...})
      ("tool_end", {...})
      ("answer", {...})
    """
    sanitized = sanitize_user_history(history)
    if not sanitized:
        raise LLMServiceError("전달할 대화 내용이 비어 있습니다.")

    step_limit = max_steps if max_steps is not None else settings.max_agent_steps
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_agent_system_prompt()},
        *sanitized,
    ]

    start_time = time.perf_counter()
    tool_exec_count = 0
    limit_reached = False
    download_txt_requested = False

    while True:
        active_tools = None if limit_reached else OLLAMA_TOOLS_SCHEMA
        assistant_msg = await llm_service.call_chat_raw(messages=messages, tools=active_tools)
        tool_calls = [] if limit_reached else _extract_tool_calls(assistant_msg)

        if not tool_calls:
            reply = _clean_final_reply(assistant_msg.get("content") or "")
            if not reply:
                raise LLMServiceError("대화 모델이 빈 응답을 반환했습니다.")
            yield (
                "answer",
                {
                    "reply": reply,
                    "model": settings.ollama_model,
                    "llm_elapsed_sec": round(time.perf_counter() - start_time, 2),
                    "tool_count": tool_exec_count,
                    "download_txt": download_txt_requested,
                },
            )
            return

        messages.append(
            {
                "role": "assistant",
                "content": _clean_final_reply(assistant_msg.get("content") or ""),
                "tool_calls": tool_calls,
            }
        )

        for tc in tool_calls:
            fn = tc["function"]
            tool_name = fn["name"].strip()
            raw_args = fn.get("arguments")

            if tool_exec_count >= step_limit:
                limit_reached = True
                messages.append(
                    {
                        "role": "tool",
                        "name": tool_name,
                        "content": (
                            f'{{"ok": false, "error": "도구 최대 실행 횟수({step_limit}회)에 도달했습니다. '
                            '추가 도구를 호출하지 말고 지금까지 얻은 결과만으로 최종 답변을 정리하세요."}'
                        ),
                    }
                )
                continue

            tool_exec_count += 1
            call_id = f"tc_{tool_exec_count}"
            parsed_args, _ = parse_tool_arguments(raw_args)
            preview_args = parsed_args if parsed_args is not None else {"raw": str(raw_args)[:200]}
            preview_summary = (
                summarize_tool_args(tool_name, parsed_args)
                if parsed_args is not None
                else "(인자 확인 중)"
            )

            yield (
                "tool_start",
                {
                    "call_id": call_id,
                    "step": tool_exec_count,
                    "tool": tool_name,
                    "label": TOOL_LABELS.get(tool_name, tool_name),
                    "args_summary": preview_summary,
                    "args": preview_args,
                },
            )

            outcome = await execute_tool(tool_name, raw_args)
            if outcome.download_txt:
                download_txt_requested = True

            yield (
                "tool_end",
                {
                    "call_id": call_id,
                    "step": tool_exec_count,
                    "tool": tool_name,
                    "label": outcome.label,
                    "ok": outcome.ok,
                    "elapsed_sec": round(outcome.elapsed_sec, 2),
                    "args_summary": outcome.args_summary,
                    "args": outcome.args,
                    "result_summary": outcome.result_summary,
                    "detail": outcome.detail,
                    "todos_changed": outcome.todos_changed,
                    "download_txt": outcome.download_txt,
                },
            )

            messages.append(
                {
                    "role": "tool",
                    "name": tool_name,
                    "content": outcome.tool_content,
                }
            )

        if tool_exec_count >= step_limit:
            limit_reached = True


async def run_agent(
    history: list[dict[str, str]],
    *,
    max_steps: int | None = None,
) -> AgentResult:
    """비스트리밍 엔드포인트(/api/chat, /api/voice-chat)용 에이전트 실행 래퍼."""
    tool_events: list[dict[str, Any]] = []
    final_payload: dict[str, Any] | None = None

    async for event_type, data in run_agent_stream(history, max_steps=max_steps):
        if event_type == "tool_end":
            tool_events.append(data)
        elif event_type == "answer":
            final_payload = data

    if not final_payload:
        raise LLMServiceError("에이전트가 최종 응답을 생성하지 못했습니다.")

    return AgentResult(
        reply=final_payload["reply"],
        model=final_payload["model"],
        elapsed_sec=float(final_payload["llm_elapsed_sec"]),
        tool_events=tool_events,
    )
