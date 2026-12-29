# E2E 및 동시성 테스트 보고서 (`docs/e2e-test-report.md`)

- **실행 스크립트**: `tests/test_e2e.py`
- **실행 명령**: `./.venv/bin/python tests/test_e2e.py`
- **테스트 환경**: Python `3.11.6`, `faster-whisper==1.2.1`, `av==18.1.1`, `ctranslate2==4.9.5`, `onnxruntime==1.32.0`, Whisper 모델 `base` (`cpu`, `int8`), 모의(Mock) Ollama 서비스 결합

---

## 1. 테스트 항목 및 결과

| 번호 | 구분 | 테스트 조건 | 기대 결과 | 실제 결과 |
|---|---|---|---|---|
| 1 | 정적 서빙 | `GET /`, `/static/styles.css`, `/static/app.js`, `/favicon.ico` | 정적 파일 `200 OK`, 파비콘 `204 No Content` | **통과** (`200`, `204`) |
| 2 | 상태 및 사전 로드 | `GET /api/health` → `POST /api/stt/preload` → `GET /api/health` | 모델 로드 완료 후 `stt.loaded=true` | **통과** |
| 3-1 | 음성 대화 (Chrome 포맷) | 한국어 음성("안녕하세요 오늘 날씨가 정말 좋네요") `WebM(Opus)` 업로드 | `av 18.1.1`에서 `metadata_errors` 오류 없이 한국어 인식 및 답변 반환 | **통과** (`안녕하세요. 오늘 날씨가 정말 좋네요`) |
| 3-2 | 음성 대화 (Safari 포맷) | 동일 한국어 음성 `M4A(AAC)` 업로드 | 정상 디코딩, 한국어 인식 및 답변 반환 | **통과** (`안녕하세요! 오늘 날씨가 정말 좋네요`) |
| 3-3 | 음성 대화 (WAV + 멀티턴) | 동일 한국어 음성 `WAV(PCM)` + 이전 `history` 전달 | 히스토리 병합 후 한국어 인식 및 답변 반환 | **통과** (`안녕하세요. 오늘 날씨가 정말 좋네요`) |
| 4 | 경계 및 오류 입력 | 완전 무음 / `0.025s` 초단기 / `0B` 빈 파일 / 깨진 바이너리 / 용량 초과(`>2MB`) / 잘못된 `history` JSON | 무음·초단기는 `200`(`empty_speech=true`), 빈 파일·깨진 파일·깨진 JSON은 `400`, 용량 초과는 `413` (`500` 미발생) | **통과** |
| 5 | 보안 (역할 주입 차단) | `/api/chat` 및 `/api/voice-chat` `history`에 `"role": "system"` 주입 시도 | `/api/chat`은 `422` 거부, `/api/voice-chat`은 외부 `system` 항목을 제거하고 서버 시스템 프롬프트만 유지 | **통과** |
| 6 | 텍스트 대화 | `POST /api/chat` 정상 메시지 전송 | `200 OK` 및 모델 응답 반환 | **통과** |
| 7 | 동시성 테스트 | `asyncio.gather`로 음성 채팅 3건 + 텍스트 채팅 2건 동시 요청 | 스레드 경합·크래시 없이 5건 모두 `200 OK` | **통과** (5/5 `200 OK`) |
| 8 | 부분 장애 복원력 | Ollama 연결 실패 상태에서 `POST /api/voice-chat` 및 `POST /api/chat` | 음성 채팅은 `200 OK`로 인식된 `transcript`를 보존하고 `llm_error` 반환, 텍스트 채팅은 `503` 반환 | **통과** |
| 8-3 | 뉴럴 TTS 및 폴백 | `POST /api/tts` 구어체 정제(마크다운·이모지 제거), 주 보이스 오류 시 폴백 보이스 자동 전환, 실제 `edge-tts` MP3 합성 → Whisper STT 역인식(Loopback) | `200 OK` (`audio/mpeg`), 폴백 성공, 역인식 텍스트 일치 | **통과** (`안녕하세요. 만나서 정말 반가워요 오늘 어떤 이야기를 해볼까요?`) |
| 9 | GPU → CPU 폴백 | CUDA 추론 중 `RuntimeError("Library cublas64_12.dll is not found")` 발생 시뮬레이션 | 서버 중단 없이 즉시 `cpu`/`int8`로 모델을 재로드하여 해당 음성 인식을 완료하고 `fallback_reason` 기록 | **통과** |
| 10 | 파일 샌드박스 & 일정 CRUD (`test_tools_and_agent.py`) | `../`, `..\\`, 절대 경로, 드라이브 경로, 숨김 파일, 심볼릭 링크 탈출 차단 / 파일 크기 한도 / `TodoStore` CRUD 및 `todos.json` 영속성 | 비허용 경로 100% `ToolInputError` 차단, 일정 추가·완료·삭제 및 재로드 일치 | **통과** |
| 11 | 에이전트 루프 & SSE 스트리밍 (`test_tools_and_agent.py`) | 웹 검색 예외 복구, 무한 `tool_calls` 최대 5회 제한, `POST /api/voice-chat/stream` SSE 이벤트 순서(`stt_done` → `tool_start` → `tool_end` → `answer`) 및 `GET /api/todos` 연동 | 예외 중단 없음, 도구 5회 실행 후 종료, SSE 순서 및 일정 반영 일치 | **통과** |
| 12 | 실서버 + 실제 로컬 Ollama(`qwen2.5-coder:3b`) 브라우저 전 기능 E2E | `1280x800` 뷰포트에서 초기 4개 기능 카드 폴드 노출, 현재 날짜(`2026-12-29`) + 웹 검색 다중 호출 및 `.search-results-list` 스크롤, 날씨 검색, 자연어 일정 `추가 → 완료 → 삭제`, 좌측 패널 직접 CRUD, 무음 마이크 환각 억제, TTS 보이스 전환, `.txt` 다운로드(버튼 + 에이전트 명령), 기록 드로어·초기화 | 9개 전 기능 그룹 HTTP 오류 0건, 콘솔 오류 0건, 도구 호출 및 UI 갱신 일치 | **통과 (9/9 ALL PASS)** |

---

## 2. Windows 의존성 해석 시뮬레이션

- **검증 명령**: `pip install --dry-run --target /tmp/win_dryrun3 --platform win_amd64 --python-version 3.12 --only-binary=:all: fastapi==0.115.12 uvicorn==0.34.2 python-multipart==0.0.20 python-dotenv==1.1.0 httpx==0.28.1 "requests>=2.31.0" faster-whisper==1.2.1 "av>=13.0.0,<19.0.0" nvidia-cublas-cu12 nvidia-cudnn-cu12`
- **결과**: `faster-whisper==1.2.1`, `av==18.1.1`, `ctranslate2==4.9.5`, `onnxruntime==1.32.0`, `nvidia-cublas-cu12-12.9.2.10`, `nvidia-cudnn-cu12-9.29.0.40` 등 전 패키지 바이너리 wheel 충돌 없음 확인.

---

## 3. 원격 Windows PC (RTX A4000 16GB) 라이브 터널 E2E 검증 결과

- **접속 경로**: 외부 HTTPS 터널 (`free.pinggy.net` → Windows PC `127.0.0.1:8000`)
- **검증 항목 및 실측 수치**:
  - `GET /api/health`: `stt.loaded=true`, `stt.model="large-v3-turbo"`, `stt.device="cuda"`, `stt.compute_type="float16"`, `llm.reachable=true`, `llm.model="qwen2.5:7b"`, `llm.model_available=true`
  - `POST /api/llm/pull`: 웹 UI `LLM 모델 설치` 버튼으로 `qwen2.5:7b` 원격 다운로드 및 `100%` 완료 확인
  - `POST /api/voice-chat`: 브라우저 마이크 녹음(`1.68s`) 멀티파트 업로드 → `HTTP 200 OK`, GPU STT 소요 시간 **`0.58s`** (`500` 및 `metadata_errors` 완전 해소)
  - `POST /api/chat` 3턴 멀티턴 대화: 웜업 완료 후 LLM 응답 지연 **`1.22s ~ 1.31s`**, 이전 턴 사용자 정보 문맥 유지 확인
  - 브라우저 콘솔 및 네트워크 오류: **0건**

## 4. 남은 참고 사항

- 실제 사람 음성 발화 품질은 마이크 입력 볼륨 및 주변 소음 환경에 따라 달라질 수 있으므로 시연 장소의 실제 마이크로 1회 발화 테스트를 권장합니다.
