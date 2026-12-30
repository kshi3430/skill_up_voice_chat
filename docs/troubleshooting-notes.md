# 트러블슈팅 기록 (오늘밭 AI)

실측 벤치마크 및 통합 검증 과정에서 확인한 문제와 해결 내역을 기록합니다.

---

## 1. `edge-tts` 베트남어 보이스 `close code 1006` 지연 및 블로킹

- **발생한 문제와 상황**: 2026-12-30 속도 최적화 실측 중 `edge-tts` 호출 시 한국어(`ko-KR-SunHiNeural`)는 `0.88~1.76초` 내 정상 합성되었으나, 베트남어 보이스(`vi-VN-HoaiMyNeural`, `vi-VN-NamMinhNeural`)가 요청당 약 12초 대기 후 끊기며 재시도·문장 분할과 맞물려 25~48초 블로킹 및 음성 실패를 유발함.
- **오류 메시지 / 증상**:
  ```text
  ConnectionClosedBeforeAudio: The service closed the connection before sending any audio (close code 1006, received: turn.start, response).
  ```
- **확인한 원인**: MS Bing `edge-tts` 서비스 측 베트남어 보이스에서 간헐적/지속적 연결 종료(1006)가 발생하며, 기존 로직은 재시도(2회) + 문장 분할 합성 + 보조 보이스 재시도를 모두 순차 실행해 누적 대기 시간이 과도하게 늘어남.
- **시도한 방법과 결과**:
  - `rate=+3%` 옵션 제거 여부 비교 → 동일하게 `1006`으로 11~12초 지연 후 종료.
  - 대체 HTTP MP3 엔드포인트(`translate.googleapis.com/translate_tts`, `client=tw-ob`) 테스트 → `HTTP 200`, `637ms`, `44,544 bytes` 정상 베트남어 MP3 수신 확인.
- **해결 방법**:
  1. `app/tts.py`에서 단일 시도 타임아웃을 `4.5초`로 제한하고 `1006`/`ConnectionClosedBeforeAudio`/`TimeoutError` 감지 시 해당 보이스에 **180초 서킷 브레이커 쿨다운**을 걸어 즉시 우회.
  2. 모든 `edge-tts` 보이스 실패 시 Google HTTP TTS MP3 자동 폴백(`TTS_HTTP_FALLBACK=true`, 기본 활성) 및 성공 MP3 LRU 캐시 저장 적용.
  3. 일반 일시 오류는 기존처럼 2회차 재시도를 유지해 단위 테스트 호환성 보존.
  4. `tests/test_backend.py`에서는 `TTS_HTTP_FALLBACK=false`를 기본 지정해 네트워크 유무와 무관하게 오프라인 폴백/503 테스트가 결정론적으로 동작하도록 격리.

---

## 2. 슬림 JSON `num_predict=320` 상한에서 간헐적 JSON 잘림

- **발생한 문제와 상황**: 로컬 Ollama(`qwen2.5-coder:3b`) 대상 10건 전·후 비교 벤치마크 중 `C03_garlic_ambiguous` 1건이 320토큰 상한에 도달하며 JSON 닫는 괄호가 잘려 파싱 실패(`LLMServiceError`) 발생.
- **오류 메시지 / 증상**:
  ```text
  app.llm.LLMServiceError: 대화 모델이 유효한 JSON 형식을 반환하지 않았습니다.
  C03_garlic_ambiguous | After 10099.7ms (in=683, out=320, json_ok=False)
  ```
- **확인한 원인**: 정상 케이스(9/10건)는 `49~98 토큰`에 즉시 종료되었으나, 반복 억제(`repeat_penalty`) 미지정 상태에서 `action_guide` 배열이 반복 생성되며 `num_predict=320` 한도를 채워버림.
- **시도한 방법과 결과**: `app/llm.py`의 Ollama 옵션에 `"repeat_penalty": 1.1`을 추가하고 `app/main.py` `/api/translate-voice` 및 벤치마크 `After` 모드의 `num_predict`를 `320 → 450`으로 상향 조정. (정상 응답은 80토큰 내외에서 EOS 종료하므로 속도 저하 없음)
- **해결 방법 / 남은 확인 사항**: `scripts/benchmark_optimization.py`에서 파싱 실패 시에도 중단되지 않고 `JSON유효` 지표로 채점하도록 보강 후 재측정 완료. 운영 모델 `gemma3:12b`(Windows RTX A4000) 실측은 Windows PC에서 `python scripts/benchmark_optimization.py`로 추가 확인 필요.
