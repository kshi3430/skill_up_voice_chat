# 음성 AI 대화 시연 웹앱 (RTX A4000 16GB 기준)

마이크 음성 입력(STT) → 로컬 대화 모델(LLM) → 텍스트 답변 출력을 단일 웹페이지로 제공하고, **Cloudflare Tunnel**로 외부 `https://` 시연 링크를 띄우기 위한 프로젝트입니다.

- **STT**: `faster-whisper` (기본 `large-v3-turbo`, CUDA 자동 감지 / CPU 폴백)
- **LLM**: Ollama (기본 `qwen2.5:7b`, 자연스러운 구어체 대화 프롬프트 적용)
- **TTS**: `edge-tts` 한국어/다국어 뉴럴 음성 4종 (`선희`, `인준`, `브라이언`, `아바` — VRAM 추가 사용 0GB, 실시간 캐릭터 립싱크)
- **웹 서버**: FastAPI + 중앙 AI 캐릭터 UI (별도 Node 빌드 불필요)

## 파일 구조

```text
voice-chat-demo/
├── app/
│   ├── config.py        # .env 환경변수 관리
│   ├── stt.py           # faster-whisper 음성 인식 서비스
│   ├── llm.py           # Ollama 대화 서비스
│   └── main.py          # FastAPI 엔드포인트 및 정적 파일 서빙
├── static/
│   ├── index.html       # 시연용 채팅 UI
│   ├── styles.css       # 반응형 다크 테마 스타일
│   └── app.js           # 마이크 녹음, 파형 시각화, API 연동
├── scripts/
│   ├── setup_windows.ps1
│   └── start_windows.ps1
├── .env.example
└── requirements.txt
```

## Windows PC(A4000)에서 처음 실행하기

1. 이 폴더(`voice-chat-demo`)를 Windows PC로 복사합니다.
2. Windows PC에 아래 프로그램이 없다면 설치합니다 (PowerShell):
   ```powershell
   winget install Ollama.Ollama
   winget install --id Cloudflare.cloudflared
   ```
   (Python 3.10~3.12도 필요합니다.)
3. 프로젝트 폴더에서 PowerShell을 열고 초기 설정을 실행합니다:
   ```powershell
   Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
   .\scripts\setup_windows.ps1
   ```
4. 서버와 터널을 동시에 실행합니다:
   ```powershell
   # Cloudflare Tunnel 사용 시 (기본)
   .\scripts\start_windows.ps1

   # 학교/회사망에서 trycloudflare.com이 차단된 경우 Pinggy SSH 터널 사용
   .\scripts\start_windows.ps1 -Tunnel pinggy

   # 이미 별도 창에서 터널을 띄워둔 경우 서버만 실행
   .\scripts\start_windows.ps1 -NoTunnel
   ```
5. 새로 열린 터널 창에 출력되는 **`https://...`** 주소를 복사해 시연용으로 공유합니다.
   - HTTPS 주소이므로 외부 PC·스마트폰에서도 브라우저 마이크 권한이 정상 동작합니다.

## 로컬 E2E 테스트 실행

```bash
python -m venv .venv
# Windows: .\.venv\Scripts\python.exe tests\test_e2e.py
./.venv/bin/python tests/test_e2e.py
```

## 시연 전 팁

- 웹페이지 접속 후 상단의 **`모델 미리 로드`** 버튼을 한 번 눌러두면 첫 질문의 Whisper 모델 로딩 대기 시간을 줄일 수 있습니다.
- VRAM을 더 아끼거나 더 빠르게 반응하게 하려면 `.env`에서 아래 값을 조정할 수 있습니다:
  ```env
  WHISPER_MODEL=medium
  OLLAMA_MODEL=qwen2.5:7b
  ```
- 마이크가 없는 환경에서도 하단 텍스트 입력창으로 대화 모델을 바로 테스트할 수 있습니다.

## 주요 API

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/` | 웹 채팅 UI |
| `GET` | `/api/health` | STT 모델 및 Ollama 연결 상태 |
| `POST` | `/api/stt/preload` | Whisper 모델 사전 로드 |
| `POST` | `/api/voice-chat` | 오디오 업로드 → STT → LLM 답변 |
| `POST` | `/api/chat` | 텍스트 입력 → LLM 답변 |

## 문제 해결

- **Ollama 미연결 배지**: Ollama 앱/서비스가 켜져 있는지 확인하거나 PowerShell에서 `ollama serve`를 실행하세요.
- **CUDA/cuDNN 로드 오류**: NVIDIA 드라이버 최신 버전을 확인하고, 임시로 `.env`에 `WHISPER_COMPUTE_TYPE=int8` 또는 `WHISPER_DEVICE=cpu`로 동작 여부를 먼저 검증하세요.
- **마이크 권한 불가**: `http://` 외부 IP가 아니라 `cloudflared`가 발급한 **`https://*.trycloudflare.com`** 주소(또는 `http://localhost:8000`)로 접속해야 합니다.
