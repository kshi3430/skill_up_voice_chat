from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.agent import run_agent  # noqa: E402
from app.llm import build_agent_system_prompt, llm_service  # noqa: E402
from app.main import app  # noqa: E402
from app.stt import TranscriptionResult, stt_service  # noqa: E402
from app.tools import (  # noqa: E402
    OLLAMA_TOOLS_SCHEMA,
    TOOL_LABELS,
    TodoStore,
    ToolInputError,
    execute_tool,
    now_kst,
)


def _parse_sse_text(raw_text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw_text.split("\n\n"):
        if not block.strip():
            continue
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


class ToolSchemaAndTimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_server_file_write_tools_and_kst_time_works(self) -> None:
        schema_names = {t["function"]["name"] for t in OLLAMA_TOOLS_SCHEMA}
        self.assertNotIn("write_file", schema_names)
        self.assertNotIn("read_file", schema_names)
        self.assertNotIn("list_files", schema_names)
        self.assertIn("get_current_time", schema_names)
        self.assertIn("download_conversation_txt", schema_names)

        # 시스템 프롬프트에 현재 KST 연도가 주입되어 과거(2023년) 환각을 방지하는지 검증
        prompt = build_agent_system_prompt()
        self.assertIn(f"{now_kst().year}년", prompt)

        time_outcome = await execute_tool("get_current_time", {})
        self.assertTrue(time_outcome.ok)
        self.assertIn(f"{now_kst().year}년", time_outcome.result_summary)

        dl_outcome = await execute_tool("download_conversation_txt", {})
        self.assertTrue(dl_outcome.ok)
        self.assertTrue(dl_outcome.download_txt)


class TodoStoreTests(unittest.TestCase):
    def test_todo_crud_and_flexible_id_coercion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "data" / "todos.json"
            store = TodoStore(file_path=json_path)

            t1 = store.add_todo("시연 발표 준비", "내일 오후 3시")
            t2 = store.add_todo("클라우드플레어 최종 시연", "모레 10시")
            self.assertEqual(t1["id"], 1)
            self.assertFalse(t1["done"])
            self.assertEqual(t2["id"], 2)

            # 모델이 "1번" 또는 "#1" 같은 문자열로 넘겨도 유연하게 처리
            done_t1 = store.complete_todo("#1번")
            self.assertTrue(done_t1["done"])

            # 숫자 ID 없이 제목 키워드만으로 완료·삭제 처리 검증
            done_t2 = store.complete_todo_by_ref(title="클라우드플레어 최종 시연")
            self.assertTrue(done_t2["done"])
            del_t2 = store.delete_todo_by_ref(todo_id="클라우드플레어 최종 시연")
            self.assertEqual(del_t2["id"], 2)

            reloaded = TodoStore(file_path=json_path)
            items = reloaded.list_todos()
            self.assertEqual(len(items), 1)
            self.assertTrue(items[0]["done"])

            with self.assertRaises(ToolInputError):
                reloaded.add_todo("   ")
            with self.assertRaises(ToolInputError):
                reloaded.complete_todo(999)
            with self.assertRaises(ToolInputError):
                reloaded.delete_todo(True)


class AgentAndStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_schema_wrapped_arguments_and_multi_json_inline_calls(self) -> None:
        """모델이 스키마 모양({'type':'string','description':'...'}) 인자와 2개 연속 인라인 JSON을 내뱉어도 정상 실행되는지 검증."""
        turn = 0

        async def multi_json_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
            nonlocal turn
            turn += 1
            if turn == 1:
                return {
                    "role": "assistant",
                    "content": (
                        '{"name": "get_current_time", "arguments": {}}\n'
                        '{"name": "web_search", "arguments": {"query": {"type": "string", "description": "오늘 서울 날씨"}}}'
                    ),
                }
            return {"role": "assistant", "content": "2026년 12월 29일 기준 서울 날씨 검색을 마쳤습니다."}

        with (
            patch("app.tools._sync_web_search", return_value=[{"title": "서울 날씨", "url": "https://example.com", "snippet": "맑음"}]),
            patch.object(llm_service, "call_chat_raw", side_effect=multi_json_llm),
        ):
            res = await run_agent([{"role": "user", "content": "오늘 날짜랑 서울 날씨 검색해줘"}])
            self.assertEqual(len(res.tool_events), 2)
            self.assertTrue(res.tool_events[0]["ok"])
            self.assertTrue(res.tool_events[1]["ok"])
            self.assertEqual(res.tool_events[1]["args"]["query"], "오늘 서울 날씨")
            self.assertNotIn("{", res.reply)
    async def test_web_search_failure_returns_graceful_outcome(self) -> None:
        with patch("app.tools._sync_web_search", side_effect=RuntimeError("network blocked")):
            outcome = await execute_tool("web_search", {"query": "FastAPI 뉴스"})
            self.assertFalse(outcome.ok)
            self.assertIn("오류", outcome.result_summary)
            self.assertIn("UNTRUSTED_WEB_SEARCH_DATA", outcome.tool_content)

    async def test_inline_tool_call_tag_fallback_parser(self) -> None:
        """Qwen2.5 4-bit가 tool_calls 배열 대신 <tool_call> 텍스트로 출력해도 정상 실행되는지 검증."""
        turn = 0

        async def inline_tag_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
            nonlocal turn
            turn += 1
            if turn == 1:
                return {
                    "role": "assistant",
                    "content": '<tool_call>{"name": "get_current_time", "arguments": {}}</tool_call>',
                }
            return {"role": "assistant", "content": "현재 한국 시각을 확인해 안내드립니다."}

        with patch.object(llm_service, "call_chat_raw", side_effect=inline_tag_llm):
            res = await run_agent([{"role": "user", "content": "지금 몇 시야?"}])
            self.assertEqual(len(res.tool_events), 1)
            self.assertEqual(res.tool_events[0]["tool"], "get_current_time")
            self.assertIn("안내드립니다", res.reply)

    async def test_agent_max_5_steps_guard(self) -> None:
        async def infinite_tool_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
            if tools is None:
                return {"role": "assistant", "content": "도구 한도에 도달해 수집된 내용으로 답변합니다."}
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "get_current_time", "arguments": {}}},
                    {"function": {"name": "get_current_time", "arguments": {}}},
                ],
            }

        with patch.object(llm_service, "call_chat_raw", side_effect=infinite_tool_llm):
            result = await run_agent([{"role": "user", "content": "시간 계속 확인해줘"}], max_steps=5)
            self.assertEqual(len(result.tool_events), 5)
            self.assertIn("답변합니다", result.reply)

    async def test_sse_voice_stream_todos_and_txt_download_signal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            temp_store = TodoStore(file_path=Path(tmpdir) / "todos.json")
            step_idx = 0

            async def scripted_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
                nonlocal step_idx
                step_idx += 1
                if step_idx == 1:
                    return {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "add_todo",
                                    "arguments": {"title": "클라우드플레어 시연", "due": "오늘 15시"},
                                }
                            },
                            {
                                "function": {
                                    "name": "download_conversation_txt",
                                    "arguments": {},
                                }
                            },
                        ],
                    }
                return {
                    "role": "assistant",
                    "content": "일정을 등록하고 대화 내용 txt 다운로드를 시작했습니다.",
                }

            fake_stt = TranscriptionResult(
                text="오늘 15시 시연 일정 추가하고 대화 내용 저장해줘",
                language="ko",
                duration_sec=2.1,
                elapsed_sec=0.45,
            )

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                with (
                    patch("app.tools.todo_store", temp_store),
                    patch("app.main.todo_store", temp_store),
                    patch.object(stt_service, "transcribe_bytes", return_value=fake_stt),
                    patch.object(llm_service, "call_chat_raw", side_effect=scripted_llm),
                ):
                    resp = await client.post(
                        "/api/voice-chat/stream",
                        files={"audio": ("rec.webm", b"fake-audio-bytes", "audio/webm")},
                        data={"history": "[]"},
                    )
                    self.assertEqual(resp.status_code, 200)
                    events = _parse_sse_text(resp.text)
                    names = [e[0] for e in events]
                    self.assertEqual(
                        names,
                        ["stt_done", "tool_start", "tool_end", "tool_start", "tool_end", "answer"],
                    )
                    self.assertTrue(events[-1][1]["download_txt"])

                    # UI 직접 일정 추가(POST), 완료 토글(PATCH), 삭제(DELETE) REST API 검증
                    r_create = await client.post("/api/todos", json={"title": "직접 추가한 일정", "due": "내일 10시"})
                    self.assertEqual(r_create.status_code, 200)
                    created_id = r_create.json()["todo"]["id"]
                    self.assertEqual(len(r_create.json()["todos"]), 2)

                    r_patch = await client.patch(f"/api/todos/{created_id}", json={"done": True})
                    self.assertEqual(r_patch.status_code, 200)
                    self.assertTrue(r_patch.json()["todo"]["done"])

                    r_del = await client.delete(f"/api/todos/{created_id}")
                    self.assertEqual(r_del.status_code, 200)
                    self.assertEqual(len(r_del.json()["todos"]), 1)

                    r_del_missing = await client.delete(f"/api/todos/{created_id}")
                    self.assertEqual(r_del_missing.status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
