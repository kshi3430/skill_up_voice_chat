# 음성 AI 에이전트 웹앱 (STT + Ollama Tool Calling + Neural TTS)

마이크 음성 입력(STT) → 로컬 에이전트(Ollama `qwen2.5:7b` 네이티브 Tool Calling) → 실시간 도구 실행 카드 스트리밍(SSE) & 뉴럴 음성 답변(TTS)을 단일 서버로 제공하고, **Cloudflare Tunnel / Pinggy**로 외부 `https://` 시연 링크를 띄우기 위한 프로젝트입니다.

- **STT**: `faster-whisper` (기본 `large-v3-turbo`, CUDA 자동 감지 / CPU 폴백)
- **Agent & LLM**: 프레임워크 없이 Ollama `/api/chat` 네이티브 `tools` 파라미터로 직접 구현 (`qwen2.5:7b`, 요청당 최대 5회 도구 실행 제한)
- **Tools**: 웹 검색(`ddgs`), 전용 샌드박스 파일 작업(`workspace/`), 영구 일정 관리(`data/todos.json`)
- **TTS**: `edge-tts` 한국어/다국어 뉴럴 음성 4종 (`선희`, `인준`, `브라이언`, `아바` — ON/OFF 토글 지원)
- **웹 UI**: Node 빌드 없이 순수 `static/`(HTML/CSS/JS) + SSE 실시간 도구 실행 카드 + 실시간 일정 리스트 패널

## 파일 및 폴더 구조

```text
voice-chat-demo/
├── app/
│   ├── config.py        # .env 환경변수 관리
│   ├── stt.py           # faster-whisper 음성 인식 서비스
│   ├── llm.py           # Ollama /api/chat 호출 및 모델 다운로드 서비스
│   ├── tools.py         # 웹 검색, workspace 파일 샌드박스, 일정 CRUD 도구
│   ├── agent.py         # 최대 5회 제한 Tool Calling 에이전트 루프
│   ├── tts.py           # edge-tts 뉴럴 음성 합성 서비스
│   └── main.py          # FastAPI 정적 서빙, REST 및 SSE 스트리밍 엔드포인트
├── workspace/           # 파일 도구 전용 샌드박스 폴더 (외부 경로 접근 차단)
├── data/                # 로컬 영구 데이터 폴더 (data/todos.json 자동 생성)
├── static/
│   ├── index.html       # 중앙 AI 캐릭터 + 도구 실행 피드 + 일정 리스트 패널
│   ├── styles.css       # 반응형 다크 테마 스타일
│   └── app.js           # 마이크 녹음, SSE 스트림 파서, 도구 카드, XSS 방지 렌더링
├── tests/
│   ├── test_tools_and_agent.py  # 파일 샌드박스·일정 CRUD·에이전트·SSE 단위 테스트
│   └── test_e2e.py              # 오디오 포맷별 STT·폴백·동시성 통합 테스트
├── scripts/
│   ├── setup_windows.ps1
│   └── start_windows.ps1
├── .env.example
└── requirements.txt
```

## 제공 도구 및 보안 범위

| 분류 | 도구 이름 | 동작 및 보안 제약 |
|---|---|---|
| **웹 검색** | `web_search(query)` | API 키 없이 DuckDuckGo(`ddgs`) 상위 3~5개 결과(제목, URL, 요약) 조회. 타임아웃/네트워크 오류 시 예외 중단 없이 실패 안내를 모델에 반환 |
| **파일 작업** | `list_files()`, `read_file(filename)`, `write_file(filename, content)` | 오직 `workspace/` 내부 상대 경로만 허용. `../`, 절대 경로, Windows 드라이브 문자, 숨김 파일(`.`), 심볼릭 링크 탈출 차단 및 파일 크기(기본 64KB)/개수 제한 적용 |
| **일정 관리** | `add_todo(title, due)`, `list_todos()`, `complete_todo(todo_id)`, `delete_todo(todo_id)` | `data/todos.json`에 임시 파일 교체(`os.replace`) 방식으로 원자적 영구 저장 |
| **프롬프트·XSS 보안** | 에이전트 루프 & 웹 UI | 외부 `system`/`tool` 역할 주입 차단, 검색 결과·파일 내용을 비신뢰 데이터로 태깅하여 프롬프트 인젝션 방어, 한 요청당 최대 5회 도구 실행 제한, 프론트엔드 전 영역 `textContent` 전용 렌더링 |

## 주요 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/` | 웹 에이전트 UI |
| `GET` | `/api/health` | STT, Ollama, TTS 및 등록된 에이전트 도구 상태 |
| `GET` | `/api/todos` | 현재 저장된 일정 리스트 조회 |
| `POST` | `/api/todos` | 웹 UI에서 새 일정 직접 추가 |
| `PATCH` | `/api/todos/{todo_id}` | 웹 UI에서 일정 완료/미완료 토글 |
| `DELETE` | `/api/todos/{todo_id}` | 웹 UI에서 일정 직접 삭제 |
| `POST` | `/api/voice-chat/stream` | 오디오 업로드 → SSE 실시간 이벤트(`stt_done`, `tool_start`, `tool_end`, `answer`, `error`) |
| `POST` | `/api/chat/stream` | 텍스트 입력 → SSE 실시간 이벤트(`tool_start`, `tool_end`, `answer`, `error`) |
| `POST` | `/api/voice-chat` / `/api/chat` | 기존 비스트리밍 JSON 호환 엔드포인트 (`tool_events` 포함) |
| `POST` | `/api/tts` | 텍스트 → 뉴럴 음성(`audio/mpeg`) 합성 |

## Windows PC(A4000)에서 실행하기

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1

# Cloudflare Tunnel 실행 (기본)
.\scripts\start_windows.ps1

# 학교/회사망에서 trycloudflare.com 차단 시 Pinggy 터널 실행
.\scripts\start_windows.ps1 -Tunnel pinggy
```

## 문법 검사 및 테스트 실행

```bash
python3 -m py_compile app/*.py tests/*.py
node --check static/app.js
./.venv/bin/python tests/test_tools_and_agent.py
./.venv/bin/python tests/test_e2e.py
```
