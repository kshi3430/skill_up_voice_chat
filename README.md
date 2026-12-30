# 오늘밭 AI 백엔드 (온프레미스 로컬 AI 음성대화 서버)

의성군 농촌 현장을 위한 **한국어(경북·의성 사투리 포함) ↔ 베트남어(`vi`)** 양방향 음성대화 AI 모델 서빙 백엔드입니다.  
단일 GPU(**Windows / NVIDIA RTX A4000 VRAM 16GB**) 환경에서 안정적으로 동작하며, 외부 벡터DB나 클라우드 LLM API 없이 **CPU 인메모리 RAG + 규칙 기반 안전 가드레일**을 결합했습니다.

## 핵심 AI 구성

| 구성 요소 | 사용 기술 | VRAM 사용 | 비고 |
| :--- | :--- | :--- | :--- |
| **STT** | `faster-whisper` (`large-v3-turbo`) | 약 1.5~2.0 GB | Windows CUDA DLL 자동 등록, `PyAV` 디코딩, 실패 시 CPU `int8` 폴백, `ko`/`vi` 고정 + 작목별 `initial_prompt` 주입 |
| **LLM** | `Ollama` (`gemma3:12b` Q4) | 약 8.0~9.0 GB | `keep_alive: -1` 상시 로드, `format: "json"` 강제 출력, 2단계(`normalized_ko` → 번역·행동지시) 생성 |
| **TTS** | `edge-tts` (`ko-KR-SunHiNeural` / `vi-VN-HoaiMyNeural`) | 0 GB | `data:audio/mpeg;base64,...` 반환, 오프라인 시 무음 WAV `base64` 자동 폴백 |
| **RAG & 가드레일** | 순수 Python CPU 인메모리 | 0 GB (RAM) | `aliases` + 음절 2·3-gram BM25, 농촌진흥청·농업인안전365 안전 매뉴얼, 한글 수사 보정 및 번역문 숫자 보존 검증 |

## 폴더 구조

```text
skill_up_음성대화/
├── app/
│   ├── config.py        # .env 환경변수 관리
│   ├── schemas.py       # 확정 API 4종 Pydantic 스키마
│   ├── rag.py           # aliases + 음절 2·3-gram BM25 하이브리드 검색기 & STT 힌트 빌더
│   ├── guardrail.py     # 한글 수사 보정, 위험 키워드 강제 트리거, 숫자 누락 검증기
│   ├── prompts.py       # 2단계 통역(normalized_ko 선 복원)·작업노트·멀티턴 접수 프롬프트
│   ├── stt.py           # Windows CUDA DLL 등록 + PyAV 디코더 + faster-whisper
│   ├── llm.py           # Ollama /api/chat JSON 클라이언트
│   ├── tts.py           # edge-tts + 오프라인 무음 WAV 폴백
│   ├── matcher.py       # 가상 인력풀 적합도 점수 추천기 (상위 3명)
│   └── main.py          # FastAPI 서버, CORS(*), 확정 API 4종 & 테스트 UI 서빙
├── data/
│   ├── gyeongbuk_dialect_agri.json  # 의성 4대 작목 용어·다의어·경북 사투리 사전
│   ├── safety_manuals.json          # 농촌진흥청·농업인안전365 안전 매뉴얼 청크
│   └── mock_workers.json            # 가상 계절근로자 인력풀 (시연용)
├── static/              # 백엔드 단독 테스트 & 비상 시연용 모바일 반응형 웹 UI (/)
├── scripts/
│   ├── setup_windows.ps1
│   └── start_windows.ps1
├── tests/
│   └── test_backend.py  # RAG·가드레일·폴백·API 4종 통합 테스트
├── .env.example
├── .gitignore
└── requirements.txt
```

## Windows PC(RTX A4000 16GB) 실행 가이드

### 1. 저장소 클론 및 자동 세팅
```powershell
git clone https://github.com/kshi3430/skill_up_voice_chat.git
cd skill_up_voice_chat

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1
```
`setup_windows.ps1`은 지원되는 Python(`3.12 → 3.11 → 3.10 → 3.13`)을 탐색해 `.venv`를 생성하고, `requirements.txt`(Windows용 `nvidia-cublas-cu12`, `nvidia-cudnn-cu12` 포함), `.env`, Ollama 기본 모델(`gemma3:12b`)을 자동 준비합니다.

### 2. 서버 실행
```powershell
# 같은 네트워크(Wi-Fi/LAN) 팀원 프론트엔드 연동용 (기본)
.\scripts\start_windows.ps1

# 외부 HTTPS 시연 링크가 필요한 경우 (Cloudflare Tunnel)
.\scripts\start_windows.ps1 -Tunnel cloudflared

# 학교/기관망에서 trycloudflare.com 차단 시 (Pinggy SSH 터널)
.\scripts\start_windows.ps1 -Tunnel pinggy
```
기동 시 콘솔에 출력되는 팀원 연동용 IP(`http://<로컬_IP>:8000`)를 프론트엔드 `.env`의 `VITE_API_BASE_URL`에 설정합니다.

### 3. 수동 실행 (macOS / Linux 포함)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
ollama pull gemma3:12b
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

## 확정 API 엔드포인트 (4종)

모든 응답은 CORS(`*`)를 허용하며, 에러 시 항상 `{"error_code": "...", "message": "..."}` JSON으로 응답합니다.

| 메서드 | 경로 | 설명 |
| :--- | :--- | :--- |
| `GET` | `/api/health` | STT / LLM / TTS 상태 확인 (`{"status":"ok","models":{...}}`) |
| `POST` | `/api/translate-voice` | `multipart/form-data`: `audio` 또는 `text_override`, `speaker`(`farmer`\|`worker`), `crop`, `context` → `normalized_ko` 포함 통역·행동지시·안전 경고·음성 반환 |
| `POST` | `/api/work-note` | `application/json`: `crop`, `messages` → 한·베 병기 작업노트 + 베트남어 요약 음성 |
| `POST` | `/api/job-request` | `multipart/form-data`: `audio` 또는 `text_override`, `current_slots` → 멀티턴 슬롯 필링, 완료 시 `recommended_workers` 상위 3명 |
| `GET` | `/` | 백엔드 단독 테스트 & 비상 시연용 모바일 반응형 웹 콘솔 |

## 검증 및 테스트 실행

```bash
python3 -m py_compile app/*.py tests/*.py
node --check static/app.js
./.venv/bin/python tests/test_backend.py
```

### 참고
- `.env`는 Git에 커밋되지 않습니다. 설정 변경이 필요하면 `.env.example`을 복사해 사용하세요.
- `data/*.json`은 RAG·안전 가드레일·가상 인력 추천을 위한 필수 정적 데이터이므로 Git 저장소에 함께 포함됩니다.
- 본 시연 환경에서는 실제 개인정보 대신 가상 인력풀(`data/mock_workers.json`)과 공공 안전자료만 사용합니다.
