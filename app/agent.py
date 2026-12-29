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
    todo_store,
)

logger = logging.getLogger(__name__)

_TOOL_CALL_TAG_RE = re.compile(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", re.IGNORECASE)
_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)\s*```", re.IGNORECASE)
_TODO_ID_NUM_RE = re.compile(r"(?:#|id\s*)?(\d+)\s*번?", re.IGNORECASE)


@dataclass
class AgentResult:
    reply: str
    model: str
    elapsed_sec: float
    tool_events: list[dict[str, Any]] = field(default_factory=list)


def _normalize_tool_dict(obj: Any) -> dict[str, Any] | None:
    if not isinstance(obj, dict):
        return None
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


def _scan_json_tool_objects(text: str) -> tuple[list[dict[str, Any]], list[tuple[int, int]]]:
    """본문 텍스트 안에 연속 출력된 1개 이상의 JSON 도구 호출 객체를 모두 스캔해 추출."""
    decoder = json.JSONDecoder()
    calls: list[dict[str, Any]] = []
    spans: list[tuple[int, int]] = []
    idx = 0
    length = len(text)

    while idx < length:
        brace_pos = text.find("{", idx)
        if brace_pos == -1:
            break
        try:
            obj, end_pos = decoder.raw_decode(text, brace_pos)
        except json.JSONDecodeError:
            idx = brace_pos + 1
            continue

        normalized = _normalize_tool_dict(obj)
        if normalized is not None:
            calls.append(normalized)
            spans.append((brace_pos, end_pos))
        idx = max(end_pos, brace_pos + 1)

    return calls, spans


def _extract_tool_calls_and_clean(message: dict[str, Any]) -> tuple[list[dict[str, Any]], str]:
    """표준 tool_calls 배열과 인라인 다중 JSON / <tool_call> 출력을 모두 추출하고 남은 텍스트를 정제."""
    content = message.get("content") or ""
    raw_calls = message.get("tool_calls")
    valid: list[dict[str, Any]] = []

    if isinstance(raw_calls, list):
        for item in raw_calls:
            norm = _normalize_tool_dict(item)
            if norm is not None:
                valid.append(norm)

    cleaned_text = _TOOL_CALL_TAG_RE.sub("", content)
    inline_calls, spans = _scan_json_tool_objects(content)

    if not valid and inline_calls:
        valid.extend(inline_calls)

    if spans:
        pieces: list[str] = []
        cursor = 0
        for s_start, s_end in spans:
            pieces.append(content[cursor:s_start])
            cursor = s_end
        pieces.append(content[cursor:])
        cleaned_text = "".join(pieces)

    cleaned_text = _TOOL_CALL_TAG_RE.sub("", cleaned_text)
    cleaned_text = _FENCE_RE.sub(
        lambda m: "" if _scan_json_tool_objects(m.group(1))[0] else m.group(0),
        cleaned_text,
    )
    cleaned_text = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned_text)
    return valid, cleaned_text.strip()


def _extract_clean_search_query(user_text: str) -> str:
    q = user_text.strip()
    # 날짜 질문과 검색 요청이 한 문장에 이어진 경우 뒷부분 검색 구문 우선 추출
    for splitter in ("알려주고,", "알려주고 ", "확인하고,", "확인하고 "):
        if splitter in q:
            tail = q.split(splitter, 1)[1].strip()
            if tail:
                q = tail
                break

    q = re.sub(
        r"(웹에서|인터넷에서|온라인에서)?\s*(검색해서|검색해|찾아서|찾아봐서|찾아)\s*(알려줘|보여줘|요약해줘|설명해줘|줘)?[.?!]*$",
        "",
        q,
    ).strip()
    q = re.sub(r"(도|좀)?\s*(알려줘|검색해줘|찾아줘)[.?!]*$", "", q).strip()
    q = re.sub(r"[을를이가도]\s*$", "", q).strip()
    return q or user_text.strip()


def _match_todo_target_from_utterance(user_text: str) -> str | None:
    try:
        todos = todo_store.list_todos()
    except Exception:
        todos = []

    lowered = user_text.lower()
    # 1) 현재 저장된 일정 제목이 발화에 포함된 경우 해당 ID 반환 (가장 긴 제목 우선 매칭)
    matched_items = [
        item
        for item in todos
        if str(item.get("title", "")).strip()
        and str(item.get("title", "")).strip().lower() in lowered
    ]
    if matched_items:
        best = max(matched_items, key=lambda it: len(str(it.get("title", ""))))
        return str(best["id"])

    # 2) "1번", "#2" 같은 명시적 번호 추출
    m = _TODO_ID_NUM_RE.search(user_text)
    if m:
        return m.group(1)

    return None


def _infer_fallback_tool_calls(user_text: str) -> list[dict[str, Any]]:
    """양자화 LLM이 명백한 도구 호출 요청에서 tool_calls를 생략했을 때 결정론적으로 도구 호출을 보정."""
    raw = (user_text or "").strip()
    t = raw.lower()
    if not t:
        return []

    inferred: list[dict[str, Any]] = []

    # 1) 현재 날짜 / 시각 질문
    if any(
        kw in t
        for kw in (
            "오늘 날짜",
            "오늘 정확한 날짜",
            "현재 날짜",
            "지금 몇 시",
            "지금 몇시",
            "현재 시각",
            "현재 시간",
            "몇 년도",
            "무슨 요일",
        )
    ):
        inferred.append({"function": {"name": "get_current_time", "arguments": {}}})

    # 2) 대화 내용 TXT 다운로드 요청
    if ("대화" in t or "내역" in t or "기록" in t) and any(
        k in t for k in ("txt", "다운로드", "파일로 저장", "내려받")
    ):
        inferred.append({"function": {"name": "download_conversation_txt", "arguments": {}}})
        return inferred

    # 3) 일정 완료 / 삭제 / 목록 조회 요청
    mentions_todo = any(k in t for k in ("일정", "할 일", "할일", "투두", "todo"))
    matched_target = _match_todo_target_from_utterance(raw)

    if (mentions_todo or matched_target) and any(act in t for act in ("삭제", "지워", "제거", "없애")):
        if matched_target:
            inferred.append(
                {"function": {"name": "delete_todo", "arguments": {"target": matched_target}}}
            )
            return inferred

    if (mentions_todo or matched_target) and any(act in t for act in ("완료", "체크", "끝내", "마쳤")):
        if matched_target:
            inferred.append(
                {"function": {"name": "complete_todo", "arguments": {"target": matched_target}}}
            )
            return inferred

    if mentions_todo and any(k in t for k in ("목록", "리스트", "뭐 있", "보여줘", "조회")):
        if not any(act in t for act in ("추가", "등록", "삭제", "완료")):
            inferred.append({"function": {"name": "list_todos", "arguments": {}}})
            return inferred

    # 4) 웹 검색 / 실시간 날씨 질문
    wants_search = any(k in t for k in ("검색", "찾아봐", "찾아줘")) or (
        "날씨" in t and any(q in t for q in ("알려", "어때", "어떻", "몇", "예보", "?"))
    )
    if wants_search:
        query = _extract_clean_search_query(raw)
        inferred.append({"function": {"name": "web_search", "arguments": {"query": query}}})

    return inferred


async def run_agent_stream(
    history: list[dict[str, str]],
    *,
    max_steps: int | None = None,
) -> AsyncGenerator[tuple[str, dict[str, Any]], None]:
    """Ollama 네이티브 tool_calls 기반 에이전트 루프 (최대 max_steps회 도구 실행 제한)."""
    sanitized = sanitize_user_history(history)
    if not sanitized:
        raise LLMServiceError("전달할 대화 내용이 비어 있습니다.")

    step_limit = max_steps if max_steps is not None else settings.max_agent_steps
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": build_agent_system_prompt()},
        *sanitized,
    ]
    last_user_text = next((m["content"] for m in reversed(sanitized) if m["role"] == "user"), "")

    start_time = time.perf_counter()
    tool_exec_count = 0
    limit_reached = False
    fallback_checked = False
    download_txt_requested = False

    while True:
        active_tools = None if limit_reached else OLLAMA_TOOLS_SCHEMA
        assistant_msg = await llm_service.call_chat_raw(messages=messages, tools=active_tools)
        tool_calls, cleaned_content = (
            ([], _extract_tool_calls_and_clean(assistant_msg)[1])
            if limit_reached
            else _extract_tool_calls_and_clean(assistant_msg)
        )

        # 1차 호출에서 모델이 필수 도구를 누락한 경우 결정론적 도구 호출로 즉시 보정
        if not tool_calls and tool_exec_count == 0 and not fallback_checked and not limit_reached:
            fallback_checked = True
            inferred_calls = _infer_fallback_tool_calls(last_user_text)
            if inferred_calls:
                logger.info(
                    "Model omitted mandatory tool(s); executing inferred tool(s): %s",
                    [c["function"]["name"] for c in inferred_calls],
                )
                tool_calls = inferred_calls
                cleaned_content = ""

        if not tool_calls:
            reply = cleaned_content
            if not reply:
                if tool_exec_count > 0 and not limit_reached:
                    limit_reached = True
                    continue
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
                "content": cleaned_content,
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
