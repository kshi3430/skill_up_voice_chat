# 트러블슈팅 노트 (`docs/troubleshooting-notes.md`)

작업 및 원격 Windows PC(RTX A4000) 배포·시연 준비 과정에서 발생했거나 사전 점검으로 확인해 해결한 이슈들을 기록합니다.

---

## 1. PyAV 최신 버전 호환성 오류 (`metadata_errors`)

- **증상**: `/api/voice-chat` 호출 시 `500 Internal Server Error` 및  
  `음성 인식 처리 중 오류가 발생했습니다: open() got an unexpected keyword argument 'metadata_errors'` 발생
- **확인한 원인**:
  - `faster-whisper` (`1.1.1` 및 `1.2.1` 모두) 내부의 `faster_whisper/audio.py`가 `av.open(input_file, mode="r", metadata_errors="ignore")`를 고정 호출함.
  - `faster-whisper`의 의존성 선언이 `av>=11`(상한 미지정)로 되어 있어 최신 `av 18.x`가 설치되었고, 최신 PyAV의 `av.open()`에서는 `metadata_errors` 키워드 인자가 제거됨.
- **해결 방법**:
  - `app/stt.py`에 버전 독립적인 메모리 디코더 `decode_audio_bytes()`를 구현하여 `av.open(..., metadata_errors="ignore")`가 `TypeError`를 던지면 `av.open(..., mode="r")`로 자동 폴백해 `16kHz mono float32` `np.ndarray`로 변환 후 `WhisperModel.transcribe(waveform)`에 직접 전달하도록 수정 (`faster_whisper` 내장 `decode_audio` 우회).
  - 빈 오디오·깨진 스트림은 `500` 대신 `400 Bad Request` 또는 `empty_speech: true`로 안전하게 처리.

---

## 2. `huggingface_hub 2.x` 업그레이드에 따른 `No module named 'requests'`

- **증상**: 첫 음성 인식(모델 다운로드) 시 `No module named 'requests'` 오류로 `500` 발생
- **확인한 원인**:
  - `faster-whisper==1.1.1`의 `utils.py`는 `import requests`를 직접 수행하나, 함께 설치된 `huggingface-hub 2.8.0`은 내부 HTTP 클라이언트를 `httpx2`로 전환하면서 `requests`를 전이 의존성에서 제외함.
- **해결 방법**:
  - `faster-whisper==1.2.1`(`huggingface-hub 2.x` 호환)로 업그레이드하고 `requirements.txt`에 `requests>=2.31.0`도 명시해 하위 호환성 유지.
  - 외부 네트워크(Hugging Face)가 차단된 오프라인 시연 환경을 대비해 `local_files_only=True` 자동 재시도 로직 추가.

---

## 3. Windows Python 3.15 환경에서 `onnxruntime` 설치 실패

- **증상**: `pip install -r requirements.txt` 실행 시  
  `ERROR: No matching distribution found for onnxruntime<2,>=1.14`
- **확인한 원인**:
  - 원격 Windows PC의 기본 `python`이 `3.15`(`cp315`)로 잡혀 있어, 아직 `cp315` wheel이 배포되지 않은 `onnxruntime` 설치가 실패함.
- **해결 방법**:
  - `scripts/setup_windows.ps1`에서 `py -3.12`, `3.11`, `3.10`, `3.13` 순으로 지원 버전을 자동 탐색해 `.venv`를 생성하고, 기존 `.venv`가 비호환 버전이면 자동으로 재생성하도록 수정.

---

## 4. Windows GPU 환경의 CUDA / cuDNN 런타임 DLL 누락 예방

- **증상 / 위험**:
  - GPU 드라이버만 설치되고 CUDA Toolkit 12 / cuDNN 9가 시스템에 수동 설치되지 않은 Windows PC에서는 `ctranslate2`가 첫 GPU 추론 시 `Library cublas64_12.dll is not found` 또는 `cudnn_ops64_9.dll` 오류를 발생시킴.
- **해결 방법**:
  - `requirements.txt`에 Windows 조건부 의존성(`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`)을 추가하고, `app/stt.py`에서 `site-packages/nvidia/*/bin` 경로를 `os.add_dll_directory()` 및 `PATH`에 자동 등록.
  - 그럼에도 드라이버 호환성 등으로 CUDA 로드/추론에서 `RuntimeError`가 발생하면 서버 중단 없이 즉시 `CPU (int8)` 모드로 자동 폴백해 해당 요청까지 정상 처리하도록 구현.

---

## 5. 기관/학교 네트워크의 `trycloudflare.com` TLS 차단

- **증상**:
  - `cloudflared tunnel --url http://127.0.0.1:8000` 실행 시  
    `Post "https://api.trycloudflare.com/tunnel": http: server gave HTTP response to HTTPS client`
  - `curl.exe https://api.trycloudflare.com/tunnel` 실행 시 `SEC_E_INVALID_TOKEN (0x80090308)`
- **확인한 원인**:
  - 프록시 환경변수는 없으나, 해당 네트워크 방화벽이 `trycloudflare.com`에 대한 TLS 핸드셰이크를 차단/가로챔.
- **해결 방법**:
  - SSH 포트 443 기반 터널(`free.pinggy.io`)로 우회하여 외부 HTTPS 시연 링크 정상 개통 확인.
  - `scripts/start_windows.ps1`에 `-Tunnel cloudflared|pinggy|none` 옵션을 추가하고, 로컬 Ollama(`127.0.0.1:11434`) 호출 시 VPN/시스템 프록시 간섭을 막기 위해 `httpx.AsyncClient(trust_env=False)` 적용.

---

## 6. LLM 과거 날짜(`2023년`) 환각, 도구 미호출 및 한국 네트워크 DuckDuckGo 타임아웃

- **증상**:
  - 오늘 날짜를 물었을 때 `qwen2.5:7b`가 사전학습 시점인 `2023년 9월`로 답하고 도구가 기대대로 호출되지 않음.
  - 한국어 쿼리로 `ddgs` 기본 백엔드(`html.duckduckgo.com`) 호출 시 8초 타임아웃 발생.
- **확인한 원인**:
  - 시스템 프롬프트에 현재 한국 표준시(KST)가 주입되지 않았고, `"일상 질문에는 도구를 호출하지 말라"`는 문구와 높은 기본 `temperature`로 인해 4비트 양자화 모델이 도구 호출을 생략함.
  - `ddgs`의 `duckduckgo` HTML 엔드포인트가 현재 네트워크에서 타임아웃됨.
- **해결 방법**:
  - 매 요청 시 시스템 프롬프트에 실시간 한국 표준시(KST)를 자동 주입하고 `get_current_time` 도구를 추가했으며, `temperature=0.2` 및 `<tool_call>` 인라인 JSON 폴백 파서를 적용.
  - `web_search`에서 타임아웃을 유발하는 `duckduckgo` HTML 백엔드를 제외(`yahoo,startpage,wikipedia`, `region="ko-kr"`)하고 Google News 한국어 RSS 및 한국어 위키백과 API 다중 폴백을 결합해 `1.5~3.7초` 내 검색 성공 확인.
  - 서버 파일 작성 도구를 제거하고 사용자 브라우저 `.txt` 다운로드(`download_conversation_txt` 및 UI 버튼)로 단순화했으며, `start_windows.ps1`에서 기존 `8000`번 포트 구버전 프로세스를 자동 종료 후 기동하도록 개선.
