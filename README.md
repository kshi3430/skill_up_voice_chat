# 오늘밭 AI (`skill_up_voice_chat`)

> 말로 통하고, 사고를 막고, 기록으로 남는 **의성군 특화 온프레미스 로컬 AI 음성대화 서비스 (풀스택)**

고령 농가와 외국인 계절근로자가 화면 입력 없이 **음성대화만으로** 일손을 요청하고, **경북·의성 사투리 및 농업 전문용어를 작업 행동 단위로 통역**하며, **농약·수치 이중 확인과 작업노트 자동 기록**까지 연결하는 서비스입니다.

**[오늘밭 AI 발표자료 다운로드 (PPTX)](docs/오늘밭_AI_발표자료.pptx?raw=true)** · **[3분 발표 + 2분 시연 대본 보기](docs/오늘밭_AI_3분발표_2분시연_대본.md)**

* **백엔드 (`app/`)**: FastAPI + `faster-whisper` + `Ollama gemma3:12b` + CPU 인메모리 하이브리드 RAG + 규칙 기반 안전 가드레일 (Windows / NVIDIA RTX A4000 16GB 기준)
* **프론트엔드 (`frontend/`)**: React + TypeScript + Vite 기반 정식 현장 통역·안전 확인·작업노트·일손 접수 웹 (상세 안내는 [frontend/README.md](frontend/README.md) 참고)
* **디버그 콘솔 (`static/`)**: 백엔드 단독 텍스트/음성 테스트용 `/console` 페이지

---

## 사용 화면 (시연 모드)

![현장 통역 화면에 표시된 사과 적과 지시와 베트남어 통역, 작업 순서, 농업 용어 풀이](docs/screenshots/interpretation.png)

| 안전 확인 | 작업노트 | 일손 접수 |
| :---: | :---: | :---: |
| ![위험 발화의 원문과 통역문을 대조하는 안전 확인 창](docs/screenshots/safety.png) | ![작업 순서와 준비 도구를 한국어와 베트남어로 정리한 작업노트](docs/screenshots/work-note.png) | ![접수 조건을 모두 입력하고 가상 인력 추천을 받은 화면](docs/screenshots/job-request.png) |

---

## 기존 번역기·범용 AI 대비 4대 차별점

1. **단어 직역 → ‘작업 행동 지시’로 번역**: 의성 4대 작목(사과·마늘·자두·복숭아) 맥락과 경북 사투리를 반영해 `적과`, `중심과`, `눈 따기`, `골 타다`, `단디`, `냉기소` 등을 **무엇을·어떻게·도구·완료 기준**으로 풀어 설명합니다.
2. **휘발성 대화 → 작업노트 자동 기록**: 대화 종료 시 한국어·베트남어 병기 작업노트(`작업 순서`, `준비 도구`, `주의사항`, `완료 기준`)와 베트남어 요약 음성을 자동 생성합니다.
3. **고위험 지시 ‘규칙 기반 안전 가드레일’**: 농약·희석 배율·농기계·폭염 키워드 및 한글 배율 수사(`오백배` → `500배`) 감지 시 LLM 응답과 무관하게 경고를 강제하고, 원문의 핵심 숫자가 번역문에서 누락·변조되면 자동으로 재확인 경고를 추가합니다.
4. **온프레미스 보안·저비용**: 농가·근로자 음성과 도메인 검색, LLM 추론이 모두 로컬 PC 내부에서 처리됩니다.

---

## 시스템 아키텍처 & VRAM 예산 (RTX A4000 16GB)

```mermaid
flowchart LR
    U["모바일 웹 / 프론트엔드\n(Push-to-Talk, text_override)"] --> API["FastAPI Server\n(:8000, CORS *)"]
    API --> STT["PyAV 16kHz 디코딩 +\nfaster-whisper (large-v3-turbo)"]
    STT --> RAG["CPU 인메모리 하이브리드 RAG\n(Aliases + 음절 2·3-gram BM25)"]
    RAG --> LLM["Ollama (gemma3:12b Q4)\nkeep_alive=-1, format='json'"]
    LLM --> GR["규칙 기반 안전 가드레일\n(수사 보정 · 강제 경고 · 숫자 검증)"]
    GR --> TTS["edge-tts (ko/vi)\n오프라인 시 무음 WAV 폴백"]
    TTS --> OUT["JSON + audio_base64 응답\n(통역 / 작업노트 / 추천 인력)"]
```

| 구성 요소 | 모델 / 기술 | 예상 VRAM | 핵심 최적화 |
| :--- | :--- | :--- | :--- |
| **STT** | `faster-whisper` (`large-v3-turbo`) | 약 1.5 ~ 2.0 GB | Windows CUDA DLL 자동 등록, `PyAV` 버전 독립 디코딩, 오류 시 CPU `int8` 자동 폴백, `ko`/`vi` 고정 + 작목별 `initial_prompt` 동적 주입 |
| **LLM** | `Ollama` (`gemma3:12b` Q4) | 약 8.0 ~ 9.0 GB | `keep_alive=-1` 상시 로드, 서버 기동 시 0토큰 웜업, `num_ctx=4096`, `format="json"` 강제 출력, 2단계(`normalized_ko` → 번역·행동지시) 생성 |
| **TTS** | `edge-tts` (`ko-KR-SunHiNeural` / `vi-VN-HoaiMyNeural`) | 0 GB | `data:audio/mpeg;base64,...` 반환, 네트워크 단절·타임아웃 시 짧은 무음 `data:audio/wav;base64,...` 자동 폴백 |
| **RAG & 가드레일** | 순수 Python CPU 인메모리 | 0 GB (RAM) | 외부 벡터DB 없음, `data/*.json` 기동 시 1회 로드 |

> 총 VRAM 점유 약 **9.5 ~ 11.0 GB**로 RTX A4000(16GB) 내 **5GB 이상 여유**를 확보해 OOM을 방지합니다.

---

## 핵심 AI 엔지니어링 상세

### 1. 경북 사투리 & 의성 농작업 용어 3단 처리
* **1단 (STT 힌트)**: `speaker="farmer"`(`language="ko"`) / `speaker="worker"`(`language="vi"`)를 고정하고, 선택 작목 용어와 경북 사투리를 `initial_prompt`로 동적 주입합니다.
* **2단 (하이브리드 검색 `data/gyeongbuk_dialect_agri.json`)**: 발음 오타·활용형(`적가`, `중심가`, `마늘쫑`, `속아내라`, `냉기소` 등) `aliases` 직접 매칭 부스트 + 음절 2·3-gram Okapi BM25 + 작목 가중치를 CPU 인메모리로 수행합니다.
  * 의성 4대 작목 전문용어: `적과`, `중심과`, `순치기`, `도장지`, `적엽`, `반사필름`, `봉지씌우기`, `마늘종 뽑기`, `북주기`, `멀칭`, `꼭지치기`, `콘티상자`, `선과`, `압상`, `과분` 등
  * 오역 위험 농사 다의어: `눈 따기`(꽃눈 제거), `골 타다`(밭고랑 파기), `타서 치다`(희석 살포), `매다`(잡초 김매기)
  * 경북 빈출 사투리: `단디`, `퍼뜩`, `냉기소`, `솎아내라`, `마카`, `쪼매`, `디비소`, `가마이`, `치우소`, `마이`, `고마`
* **3단 (2단계 LLM 생성)**: 사투리를 바로 번역하지 않고 JSON 내 `normalized_ko`(표준 한국어 작업 지시문)를 먼저 복원한 뒤 이를 기반으로 `translated_text`, `action_guide`, `terms_explained`를 생성합니다.

### 2. 공공 안전 매뉴얼 경량 RAG (`data/safety_manuals.json`)
* 농촌진흥청·농업인안전365 기준 농약 희석/보호구 착용, 피부·눈 접촉 및 흡입 응급처치, 폭염(물·그늘·휴식)·온열질환, 예초기·사다리·경운기 안전 수칙 청크 9종을 음절 BM25로 검색해 출처(`source`)와 함께 반영합니다.

### 3. 규칙 기반 안전 가드레일 (`app/guardrail.py`)
* **한글 배율·수사 정규화**: `오백배` → `500배`, `천배` → `1000배`, `십오분` → `15분` 등 변환
* **입력 강제 트리거**: 위험 키워드(한국어·베트남어 양방향) 및 수치+단위 정규식 감지 시 LLM 오판 여부와 무관하게 `is_risk=true`, `require_confirm=true` 확정
* **출력 숫자 보존 검증**: 원문의 핵심 숫자가 번역문(`translated_text`)에서 누락·변조되면 자동으로 재확인 경고 문구를 추가

---

## 폴더 구조

```text
skill_up_voice_chat/
├── app/
│   ├── __init__.py
│   ├── config.py        # .env 환경변수 관리 (CORS, 프리로드, LLM ctx/timeout 포함)
│   ├── schemas.py       # 확정 API 4종 Pydantic 스키마 및 공통 에러 스키마
│   ├── rag.py           # aliases + 음절 2·3-gram BM25 하이브리드 검색기 & STT 힌트 빌더
│   ├── guardrail.py     # 한글 수사 보정, 위험 키워드 강제 트리거, 숫자 누락 검증기
│   ├── prompts.py       # 2단계 통역(normalized_ko 선 복원)·작업노트·멀티턴 접수 프롬프트
│   ├── stt.py           # Windows CUDA DLL 등록 + PyAV 디코딩 + faster-whisper
│   ├── llm.py           # Ollama /api/chat JSON 클라이언트 & 0토큰 VRAM 웜업
│   ├── tts.py           # edge-tts(ko/vi) + 오프라인 무음 WAV 자동 폴백
│   ├── matcher.py       # data/mock_workers.json 기반 적합도 점수 추천기 (상위 3명)
│   └── main.py          # FastAPI 서버, CORS, 공통 에러 핸들러, API 4종 & 테스트 UI
├── data/
│   ├── gyeongbuk_dialect_agri.json  # 의성 4대 작목 용어·다의어·경북 사투리 사전 (Git 포함)
│   ├── safety_manuals.json          # 농촌진흥청·농업인안전365 안전 매뉴얼 청크 (Git 포함)
│   └── mock_workers.json            # 가상 계절근로자 인력풀 (시연용, Git 포함)
├── frontend/            # 정식 현장 통역 웹 (React + TypeScript + Vite, frontend/README.md)
├── static/              # 백엔드 단독 테스트 & 비상 시연 콘솔 (/console)
├── scripts/
│   ├── setup_windows.ps1            # Python 탐색, .venv, pip, .env 마이그레이션, ollama pull, frontend 빌드
│   └── start_windows.ps1            # 포트 정리, 활성 모델/로컬 IP 표시, 터널, uvicorn 기동
├── tests/
│   └── test_backend.py              # RAG·가드레일·폴백·설정·API 4종 통합 테스트
├── .env.example
├── .gitignore
├── pyproject.toml                   # 프로젝트 메타데이터 & pytest 설정
├── requirements.txt
└── README.md
```

---

## 설치 및 실행 가이드

### A. Windows PC (RTX A4000 16GB) — 신규 클론 & 원클릭 통합 빌드
```powershell
git clone https://github.com/kshi3430/skill_up_voice_chat.git
cd skill_up_voice_chat

Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1
```
`setup_windows.ps1`이 Python(`3.12 → 3.11 → 3.10 → 3.13`) 탐색, `.venv` 생성, Windows용 CUDA/cuDNN 패키지 설치, `.env` 생성, `ollama pull gemma3:12b`, 그리고 **`npm` 설치 시 `frontend/dist`(`VITE_API_BASE_URL=.`) 자동 빌드**까지 수행합니다.

### B. 기존 `skill_up_voice_chat` 클론 PC 업데이트
```powershell
cd skill_up_voice_chat
git fetch origin
git reset --hard origin/main

# 레거시 .env 자동 마이그레이션 + 패키지 점검 + frontend/dist 재빌드
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\scripts\setup_windows.ps1
```
> `.env`를 무조건 새 기본값으로 초기화하려면 `.\scripts\setup_windows.ps1 -ForceEnv`를 사용하세요.

### C. 실행 방법 1 (권장 — 단일 포트 통합 & 휴대폰 HTTPS 터널 시연)
`frontend/dist`가 빌드되어 있으면 FastAPI 서버 하나가 **`/`(정식 현장 통역 웹)**, **`/console`(백엔드 디버그 콘솔)**, **`/api/*`(AI API)** 를 모두 서빙합니다.

```powershell
# 1) 로컬 실행 / 같은 네트워크(Wi-Fi/LAN) 팀원 연동용 (기본)
.\scripts\start_windows.ps1

# 2) 휴대폰 마이크 및 외부 HTTPS 시연 (Cloudflare Tunnel)
.\scripts\start_windows.ps1 -Tunnel cloudflared

# 3) 학교/기관망에서 trycloudflare.com TLS 차단 시 (Pinggy SSH 터널)
.\scripts\start_windows.ps1 -Tunnel pinggy
```
* **방화벽**: 최초 실행 시 Windows 보안 경고 창이 뜨면 **액세스 허용**을 선택하세요.
* **휴대폰 마이크 테스트**: `http://192.168.x.x`에서는 브라우저 정책상 마이크가 차단되므로 `-Tunnel cloudflared` 또는 `-Tunnel pinggy`로 출력된 **`https://...` 주소** 하나로 웹과 마이크·API를 동시에 사용하세요.

### D. 실행 방법 2 (프론트·백엔드 분리 개발 및 시연 모드)
프론트엔드를 별도 개발 서버로 띄울 때는 [frontend/README.md](frontend/README.md) 절차에 따라 `frontend/`에서 실행합니다 (`http://localhost:5186`).

```bash
cd frontend
npm ci
# 시연 모드(예시 데이터) 실행
npm run dev

# 실서버 연결 시 frontend/.env.local에 아래 값 추가 후 재시작
# VITE_API_BASE_URL=http://127.0.0.1:8000
```

### E. 백엔드 수동 실행 (macOS / Linux 포함)
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
ollama pull gemma3:12b
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

---

## 환경변수 (`.env`) 설정 레퍼런스

| 키 | 기본값 | 설명 |
| :--- | :--- | :--- |
| `HOST` | `0.0.0.0` | 바인딩 호스트 (`0.0.0.0` = 같은 네트워크 접속 허용) |
| `PORT` | `8000` | 서버 포트 |
| `CORS_ORIGINS` | `*` | 쉼표 구분 허용 Origin (`*`는 전체 허용) |
| `PRELOAD_MODELS_ON_STARTUP` | `true` | 기동 시 STT 백그라운드 로드 및 Ollama 0토큰 VRAM 웜업 여부 |
| `WHISPER_MODEL` | `large-v3-turbo` | `faster-whisper` 모델명 (`medium`, `small`, `base` 가능) |
| `WHISPER_DEVICE` | `auto` | `auto` \| `cuda` \| `cpu` |
| `WHISPER_COMPUTE_TYPE` | `auto` | `auto` \| `float16` \| `int8` \| `int8_float16` |
| `MAX_AUDIO_MB` | `20` | 업로드 오디오 최대 용량 (MB) |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Ollama API 주소 |
| `OLLAMA_MODEL` | `gemma3:12b` | 로컬 LLM 모델명 |
| `OLLAMA_KEEP_ALIVE` | `-1` | VRAM 상시 로드 (`-1` = 언로드 방지) |
| `OLLAMA_TIMEOUT_SEC` | `42` | Ollama 응답 타임아웃 (초, 프론트 45초 제한 이내) |
| `OLLAMA_NUM_CTX` | `4096` | 컨텍스트 길이 한도 (16GB VRAM KV 캐시 보호) |
| `OLLAMA_NUM_PREDICT` | `768` | 단일 JSON 응답 최대 생성 토큰 수 |
| `TTS_VOICE_KO` | `ko-KR-SunHiNeural` | 한국어 `edge-tts` 보이스 |
| `TTS_VOICE_VI` | `vi-VN-HoaiMyNeural` | 베트남어 `edge-tts` 보이스 |
| `TTS_TIMEOUT_SEC` | `15` | TTS 합성 타임아웃 (초, 초과 시 무음 WAV 폴백) |

---

## 확정 API 4종 명세 (프론트엔드 연동용)

* **공통 규격**: CORS `*` 허용, 모든 오디오 출력은 `data:audio/mpeg;base64,...` (폴백 시 `data:audio/wav;base64,...`) 문자열 반환.
* **공통 에러 응답**:
  ```json
  { "error_code": "STT_EMPTY_AUDIO", "message": "음성이 인식되지 않았습니다. 버튼을 누른 상태로 다시 말씀해 주세요." }
  ```
  * 코드 종류: `STT_EMPTY_AUDIO`(400), `INVALID_REQUEST`(400/422), `LLM_TIMEOUT`(504), `INTERNAL_ERROR`(500/503)

### 1. `GET /api/health`
서버 기동 상태 및 STT / LLM / TTS 준비 상태를 반환합니다.
```json
{ "status": "ok", "models": { "stt": "ready", "llm": "ready", "tts": "ready" } }
```

### 2. `POST /api/translate-voice` (`multipart/form-data`)
* **입력 필드**: `audio`(녹음 파일, 선택), `text_override`(비상 시연/디버깅 텍스트, 선택), `speaker`(`farmer` | `worker`), `crop`(`사과` | `마늘` | `자두` | `복숭아` | `기타`), `context`(직전 대화 맥락 문자열, 선택)
* **응답 JSON** (`normalized_ko` 포함 고정 키 보장):
```json
{
  "message_id": "msg_a1b2c3d4",
  "speaker": "farmer",
  "source_lang": "ko",
  "target_lang": "vi",
  "source_text": "이 줄은 적과할 때 중심과 하나만 냉기소 단디 따주세요. 농약은 오백배로 타서 치고요.",
  "normalized_ko": "이 줄은 열매솎기할 때 중심과 1개만 남기고 나머지 열매는 꼼꼼히 따세요. 농약은 500배로 희석해 살포하세요.",
  "translated_text": "Ở hàng này khi tỉa quả, chỉ giữ lại 1 quả lớn nhất ở giữa. Thuốc trừ sâu pha loãng 500 lần rồi phun.",
  "korean_summary": "중심과 1개 유지 적과 및 농약 500배 희석 살포",
  "action_guide": ["중심과 1개만 남기기", "농약 500배 희석 후 보호구 착용 살포"],
  "terms_explained": [{ "term": "적과", "meaning": "열매솎기 작업" }],
  "safety_alert": {
    "is_risk": true,
    "category": "pesticide",
    "detected_values": ["농약", "500배"],
    "warning_ko": "[농약 희석 및 보호구 착용 수칙] ... (출처: 농촌진흥청 농업인안전365 농약 안전사용 매뉴얼)",
    "warning_target": "[농약 희석 및 보호구 착용 수칙] ... (Nguồn: 농촌진흥청 농업인안전365 농약 안전사용 매뉴얼)",
    "require_confirm": true
  },
  "audio_base64": "data:audio/mpeg;base64,..."
}
```

### 3. `POST /api/work-note` (`application/json`)
* **입력 JSON**: `{ "crop": "사과", "messages": [{ "speaker": "farmer", "source_text": "...", "translated_text": "..." }] }`
* **응답 JSON**: `note_id`, `crop`, `title_ko`, `title_vi`, `tasks[{step, text_ko, text_vi}]`, `tools_ko`, `tools_vi`, `cautions_ko`, `cautions_vi`, `done_criteria_ko`, `done_criteria_vi`, `tts_summary_base64`

### 4. `POST /api/job-request` (`multipart/form-data`)
* **입력 필드**: `audio`(선택) 또는 `text_override`(선택), `current_slots`(JSON 문자열)
* **필수 슬롯 6개**: `date`, `location`, `crop`, `headcount`, `work_time`, `experience_level`
* **응답 JSON**: `transcript`, `updated_slots`, `missing_fields`, `is_completed`, `reply_text`, `reply_audio_base64`, `recommended_workers`(완료 시 적합도 상위 3명)

---

## 속도 최적화 아키텍처 (품질 무손실)

1. **텍스트 선반환 + 비동기 TTS 분리 (`skip_tts=true` + `POST /api/tts`)**: 프론트엔드는 통역·작업노트·일손 접수 시 텍스트·안전 확인 모달을 즉시 띄우고, 백그라운드로 `/api/tts`(인메모리 MP3 LRU 캐시 + 중복 요청 병합)를 호출합니다. (`skip_tts` 미지정 시 기존 인라인 `audio_base64` 반환으로 하위 호환 유지)
2. **LLM 슬림 JSON 생성 + 파이썬 0ms 조립**: `gemma3:12b` 모델은 그대로 유지하면서, 파이썬 사전·가드레일이 0ms로 정확히 채우는 `safety_alert`, `terms_explained`, `korean_summary` 및 근로자 발화 중복 필드를 LLM 출력에서 제외하고 `num_ctx=2048`/`num_predict=320`과 `httpx.AsyncClient` 커넥션 풀을 재사용합니다.
3. **STT `beam_size=1` + 저비트레이트 녹음**: `large-v3-turbo`에 최적화된 `WHISPER_BEAM_SIZE=1`, 압축 `initial_prompt`, 브라우저 `MediaRecorder` 24kbps 모노 녹음으로 지연과 터널 업로드 용량을 함께 줄입니다.
4. **실시간 진단**: 응답 헤더(`Server-Timing`, `X-Pipeline-Timing`), `/api/health`의 `diagnostics`, 설정 모달에서 STT 디바이스(`cuda`/`cpu`)와 구간별 소요 시간을 바로 확인할 수 있습니다.

## 테스트 및 벤치마크 검증

```bash
# 문법 및 정적 검사
python3 -m py_compile app/*.py tests/*.py scripts/benchmark_optimization.py
node --check static/app.js

# 백엔드 통합 테스트 실행 (셋 중 편한 방법 사용)
pytest -v
python3 -m unittest discover -s tests -v
python3 tests/test_backend.py

# 최적화 전·후 품질·속도 비교 벤치마크 (Windows RTX A4000 실측)
python scripts/benchmark_optimization.py

# Ollama 없이 파이프라인·채점 로직만 검증
python scripts/benchmark_optimization.py --dry-run
```

---

## 참고 및 데이터 보안
* `.env`, `.venv/`, `_legacy_voice_chat/`, 임시 오디오 파일(`*.wav`, `*.webm`, `*.mp3` 등)은 `.gitignore`로 Git 추적에서 제외됩니다.
* `data/*.json`은 RAG·안전 가드레일·가상 인력 추천을 위한 필수 정적 리소스이므로 저장소에 포함됩니다.
* 시연 환경에서는 실제 개인정보 대신 가상 인력풀(`data/mock_workers.json`)과 공공 안전자료만 사용합니다.
