from __future__ import annotations

import asyncio
import json
import os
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

from app.agent import run_agent, run_agent_stream  # noqa: E402
from app.llm import llm_service  # noqa: E402
from app.main import app  # noqa: E402
from app.stt import TranscriptionResult, stt_service  # noqa: E402
from app.tools import (  # noqa: E402
    TodoStore,
    ToolInputError,
    execute_tool,
    resolve_workspace_file,
    todo_store,
    tool_list_files,
    tool_read_file,
    tool_write_file,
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


class SandboxFileToolTests(unittest.TestCase):
    def test_blocks_path_traversal_and_unsafe_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir) / "workspace"
            ws.mkdir()
            outside = Path(tmpdir) / "secret.txt"
            outside.write_text("top-secret", encoding="utf-8")

            malicious_paths = [
                "../secret.txt",
                "..\\secret.txt",
                "sub/../../secret.txt",
                "/etc/passwd",
                "\\Windows\\System32\\drivers\\etc\\hosts",
                "C:\\Windows\\win.ini",
                "D:secret.txt",
                "~/secret.txt",
                ".env",
                "sub/.hidden.txt",
                "bad\x00name.txt",
                "   ",
            ]
            for bad in malicious_paths:
                with self.subTest(path=bad):
                    with self.assertRaises(ToolInputError):
                        resolve_workspace_file(bad, workspace_root=ws)

            # 심볼릭 링크를 통한 샌드박스 외부 탈출 차단 검증
            symlink_path = ws / "escape_link.txt"
            try:
                os.symlink(outside, symlink_path)
            except OSError:
                symlink_path = None

            if symlink_path is not None:
                with self.assertRaises(ToolInputError):
                    tool_read_file("escape_link.txt", workspace_root=ws)

    def test_file_crud_and_size_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            ws = Path(tmpdir) / "workspace"
            saved = tool_write_file("notes/meeting.txt", "회의 메모 내용", workspace_root=ws, max_bytes=128)
            self.assertTrue(saved["saved"])
            self.assertEqual(saved["filename"], "notes/meeting.txt")

            listed = tool_list_files(workspace_root=ws)
            self.assertEqual(listed["count"], 1)
            self.assertEqual(listed["files"][0]["filename"], "notes/meeting.txt")

            read_back = tool_read_file("notes/meeting.txt", workspace_root=ws, max_bytes=128)
            self.assertEqual(read_back["content"], "회의 메모 내용")

            # 크기 제한 초과 쓰기 차단
            with self.assertRaises(ToolInputError):
                tool_write_file("huge.txt", "가" * 200, workspace_root=ws, max_bytes=128)


class TodoStoreTests(unittest.TestCase):
    def test_todo_crud_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "data" / "todos.json"
            store = TodoStore(file_path=json_path)

            t1 = store.add_todo("시연 발표 준비", "내일 오후 3시")
            t2 = store.add_todo("코드 리뷰", "")
            self.assertEqual(t1["id"], 1)
            self.assertFalse(t1["done"])
            self.assertEqual(t2["id"], 2)

            done_t1 = store.complete_todo("1")  # 문자열 숫자 ID도 허용
            self.assertTrue(done_t1["done"])

            # 새 인스턴스로 디스크 영속성 검증
            reloaded = TodoStore(file_path=json_path)
            items = reloaded.list_todos()
            self.assertEqual(len(items), 2)
            self.assertTrue(items[0]["done"])
            self.assertEqual(items[0]["due"], "내일 오후 3시")

            removed = reloaded.delete_todo(2)
            self.assertEqual(removed["title"], "코드 리뷰")
            self.assertEqual(len(reloaded.list_todos()), 1)

            # 잘못된 입력 방어
            with self.assertRaises(ToolInputError):
                reloaded.add_todo("   ")
            with self.assertRaises(ToolInputError):
                reloaded.complete_todo(999)
            with self.assertRaises(ToolInputError):
                reloaded.delete_todo(True)


class AgentAndStreamingTests(unittest.IsolatedAsyncioTestCase):
    async def test_web_search_failure_returns_graceful_outcome(self) -> None:
        with patch("app.tools._sync_web_search", side_effect=RuntimeError("network blocked")):
            outcome = await execute_tool("web_search", {"query": "FastAPI 뉴스"})
            self.assertFalse(outcome.ok)
            self.assertIn("오류", outcome.result_summary)
            self.assertIn("UNTRUSTED_WEB_SEARCH_DATA", outcome.tool_content)

    async def test_agent_max_5_steps_guard(self) -> None:
        call_counter = 0

        async def infinite_tool_llm(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> dict[str, Any]:
            nonlocal call_counter
            call_counter += 1
            if tools is None:
                return {"role": "assistant", "content": "도구 한도에 도달해 수집된 내용으로 답변합니다."}
            return {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"function": {"name": "list_files", "arguments": {}}},
                    {"function": {"name": "list_files", "arguments": {}}},
                ],
            }

        with patch.object(llm_service, "call_chat_raw", side_effect=infinite_tool_llm):
            result = await run_agent([{"role": "user", "content": "파일 계속 확인해줘"}], max_steps=5)
            self.assertEqual(len(result.tool_events), 5)
            self.assertIn("답변합니다", result.reply)

    async def test_sse_voice_and_chat_stream_with_todos(self) -> None:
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
                            }
                        ],
                    }
                return {
                    "role": "assistant",
                    "content": "오늘 15시 클라우드플레어 시연 일정을 등록했습니다.",
                }

            fake_stt = TranscriptionResult(
                text="오늘 15시 클라우드플레어 시연 일정 추가해줘",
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
                    self.assertTrue(resp.headers["content-type"].startswith("text/event-stream"))

                    events = _parse_sse_text(resp.text)
                    names = [e[0] for e in events]
                    self.assertEqual(names, ["stt_done", "tool_start", "tool_end", "answer"])
                    self.assertEqual(events[1][1]["tool"], "add_todo")
                    self.assertTrue(events[2][1]["ok"])
                    self.assertTrue(events[2][1]["todos_changed"])
                    self.assertEqual(events[3][1]["tool_count"], 1)

                    todos_resp = await client.get("/api/todos")
                    self.assertEqual(todos_resp.status_code, 200)
                    todos_list = todos_resp.json()["todos"]
                    self.assertEqual(len(todos_list), 1)
                    self.assertEqual(todos_list[0]["title"], "클라우드플레어 시연")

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
