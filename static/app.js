(() => {
  const chatContainer = document.getElementById("chatContainer");
  const emptyState = document.getElementById("emptyState");
  const statusBanner = document.getElementById("statusBanner");
  const sttBadge = document.getElementById("sttBadge");
  const llmBadge = document.getElementById("llmBadge");
  const voiceSelect = document.getElementById("voiceSelect");
  const ttsToggleBtn = document.getElementById("ttsToggleBtn");
  const pullLlmBtn = document.getElementById("pullLlmBtn");
  const preloadBtn = document.getElementById("preloadBtn");
  const clearBtn = document.getElementById("clearBtn");
  const micBtn = document.getElementById("micBtn");
  const micLabel = document.getElementById("micLabel");
  const recordTimer = document.getElementById("recordTimer");
  const levelCanvas = document.getElementById("levelCanvas");
  const textForm = document.getElementById("textForm");
  const textInput = document.getElementById("textInput");
  const sendBtn = document.getElementById("sendBtn");

  // 캐릭터 스테이지 & 드로어 관련 요소
  const characterStage = document.getElementById("characterStage");
  const characterAvatarBtn = document.getElementById("characterAvatarBtn");
  const characterStateText = document.getElementById("characterStateText");
  const auraOuter = document.getElementById("auraOuter");
  const auraInner = document.getElementById("auraInner");
  const userSpeechPill = document.getElementById("userSpeechPill");
  const lastUserText = document.getElementById("lastUserText");
  const latestReplyBox = document.getElementById("latestReplyBox");
  const latestReplyText = document.getElementById("latestReplyText");
  const latestReplyMeta = document.getElementById("latestReplyMeta");
  const replayTtsBtn = document.getElementById("replayTtsBtn");
  const historyToggleBtn = document.getElementById("historyToggleBtn");
  const historyDrawer = document.getElementById("historyDrawer");
  const closeHistoryBtn = document.getElementById("closeHistoryBtn");
  const keyboardToggleBtn = document.getElementById("keyboardToggleBtn");

  const canvasCtx = levelCanvas.getContext("2d");
  const MIN_RECORD_MS = 350;

  // 브라우저 자동재생(Autoplay) 잠금 해제용 1프레임 무음 WAV
  const SILENT_WAV_URI =
    "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";

  /** @type {{ role: "user" | "assistant", content: string }[]} */
  let conversation = [];
  let isRecording = false;
  let isBusy = false;
  let sttLoaded = false;
  let ttsEnabled = true;
  let isTtsPlaying = false;
  let audioUnlocked = false;
  let lastReplyForTts = "";
  let pullPollTimer = null;
  let speakingResetTimer = null;
  let activeAbortController = null;
  let ttsAbortController = null;
  let currentAudioUrl = null;
  const ttsPlayer = new Audio();
  ttsPlayer.preload = "auto";

  let mediaRecorder = null;
  let mediaStream = null;
  let audioChunks = [];
  let audioCtx = null;
  let analyser = null;
  let animFrameId = null;
  let timerId = null;
  let recordStartMs = 0;

  // 저장된 목소리 / TTS 설정 복원
  try {
    const savedVoice = localStorage.getItem("voiceChat_voice");
    if (savedVoice && [...voiceSelect.options].some((o) => o.value === savedVoice)) {
      voiceSelect.value = savedVoice;
    }
    const savedTts = localStorage.getItem("voiceChat_ttsEnabled");
    if (savedTts === "false") {
      ttsEnabled = false;
    }
  } catch {}

  function syncTtsToggleUi() {
    ttsToggleBtn.setAttribute("aria-pressed", String(ttsEnabled));
    ttsToggleBtn.textContent = ttsEnabled ? "음성 켜짐" : "음성 꺼짐";
    ttsToggleBtn.classList.toggle("active-toggle", ttsEnabled);
  }
  syncTtsToggleUi();

  function unlockAudioPlayback() {
    if (audioUnlocked) return;
    audioUnlocked = true;
    try {
      ttsPlayer.src = SILENT_WAV_URI;
      const p = ttsPlayer.play();
      if (p && typeof p.then === "function") {
        p.then(() => {
          ttsPlayer.pause();
          ttsPlayer.currentTime = 0;
        }).catch(() => {});
      }
    } catch {}
  }

  function updateReplayButtonUi() {
    replayTtsBtn.textContent = isTtsPlaying ? "음성 정지" : "다시 듣기";
  }

  function stopTtsPlayback(resetCharacter = true) {
    if (ttsAbortController) {
      ttsAbortController.abort();
      ttsAbortController = null;
    }
    try {
      ttsPlayer.pause();
      ttsPlayer.removeAttribute("src");
      ttsPlayer.load();
    } catch {}
    if (currentAudioUrl) {
      URL.revokeObjectURL(currentAudioUrl);
      currentAudioUrl = null;
    }
    if (typeof window.speechSynthesis !== "undefined") {
      try {
        window.speechSynthesis.cancel();
      } catch {}
    }
    isTtsPlaying = false;
    updateReplayButtonUi();
    if (resetCharacter && !isRecording && !isBusy) {
      setCharacterState("idle");
    }
  }

  /**
   * 캐릭터 시각 상태 전환: 'idle' | 'listening' | 'thinking' | 'speaking'
   */
  function setCharacterState(state, caption) {
    if (speakingResetTimer) {
      clearTimeout(speakingResetTimer);
      speakingResetTimer = null;
    }
    characterStage.dataset.state = state;
    characterStage.className = `character-stage state-${state}`;

    const defaultCaptions = {
      idle: "대기 중 · 마이크를 눌러 말을 걸어보세요",
      listening: "귀 기울여 듣고 있어요... 다 말씀하셨으면 마이크를 다시 눌러주세요",
      thinking: "목소리를 분석하고 답변을 생각하고 있어요...",
      speaking: "캐릭터가 이야기하고 있어요...",
    };
    characterStateText.textContent = caption || defaultCaptions[state] || defaultCaptions.idle;

    if (state !== "listening") {
      auraOuter.style.transform = "scale(1)";
      auraInner.style.transform = "scale(1)";
    }
  }

  function fallbackBrowserSpeak(text) {
    if (typeof window.speechSynthesis === "undefined") {
      setCharacterState("idle");
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.lang = "ko-KR";
      utter.rate = 1.02;
      const voices = window.speechSynthesis.getVoices();
      const preferred =
        voices.find((v) => v.lang.startsWith("ko") && /Google|Natural|Online|Yuna/i.test(v.name)) ||
        voices.find((v) => v.lang.startsWith("ko"));
      if (preferred) utter.voice = preferred;

      isTtsPlaying = true;
      updateReplayButtonUi();
      setCharacterState("speaking");
      utter.onend = () => {
        isTtsPlaying = false;
        updateReplayButtonUi();
        if (!isRecording && !isBusy) setCharacterState("idle");
      };
      utter.onerror = () => {
        isTtsPlaying = false;
        updateReplayButtonUi();
        if (!isRecording && !isBusy) setCharacterState("idle");
      };
      window.speechSynthesis.speak(utter);
    } catch {
      isTtsPlaying = false;
      updateReplayButtonUi();
      setCharacterState("idle");
    }
  }

  async function playNeuralTts(text, forcePlay = false) {
    if ((!ttsEnabled && !forcePlay) || !text) {
      // 음성이 꺼져 있을 때는 짧게 미소 리액션 후 대기 상태로 전환
      setCharacterState("speaking", "답변이 도착했어요! 이어서 말씀해 보세요");
      speakingResetTimer = setTimeout(() => {
        if (!isRecording && !isBusy && !isTtsPlaying) {
          setCharacterState("idle");
        }
      }, 2400);
      return;
    }

    stopTtsPlayback(false);
    const controller = new AbortController();
    ttsAbortController = controller;
    replayTtsBtn.disabled = true;
    setCharacterState("thinking", "목소리를 가다듬고 있어요...");

    try {
      const res = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text,
          voice: voiceSelect.value,
        }),
        signal: controller.signal,
      });

      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `TTS HTTP ${res.status}`);
      }

      const audioBlob = await res.blob();
      if (controller.signal.aborted) return;

      currentAudioUrl = URL.createObjectURL(audioBlob);
      ttsPlayer.src = currentAudioUrl;
      isTtsPlaying = true;
      replayTtsBtn.disabled = false;
      updateReplayButtonUi();
      setCharacterState("speaking");

      await ttsPlayer.play();
    } catch (err) {
      replayTtsBtn.disabled = false;
      if (err.name === "AbortError") return;
      if (err.name === "NotAllowedError") {
        isTtsPlaying = false;
        updateReplayButtonUi();
        setCharacterState("idle");
        setBanner("브라우저 자동재생이 제한되었습니다. '다시 듣기'를 눌러 음성을 들어보세요.");
        return;
      }
      // 서버 뉴럴 TTS 네트워크 오류 시 브라우저 한국어 음성으로 조용히 폴백
      fallbackBrowserSpeak(text);
    } finally {
      if (ttsAbortController === controller) {
        ttsAbortController = null;
      }
    }
  }

  ttsPlayer.addEventListener("ended", () => {
    isTtsPlaying = false;
    updateReplayButtonUi();
    if (currentAudioUrl) {
      URL.revokeObjectURL(currentAudioUrl);
      currentAudioUrl = null;
    }
    if (!isRecording && !isBusy) {
      setCharacterState("idle");
    }
  });

  ttsPlayer.addEventListener("error", () => {
    if (!isTtsPlaying) return;
    isTtsPlaying = false;
    updateReplayButtonUi();
    if (!isRecording && !isBusy) {
      setCharacterState("idle");
    }
  });

  function updateHistoryCount() {
    const turnCount = Math.floor(conversation.length / 2);
    historyToggleBtn.textContent = `대화 기록 (${turnCount})`;
  }

  function showUserUtterance(text) {
    lastUserText.textContent = text;
    userSpeechPill.classList.remove("hidden");
  }

  function showCharacterReply(reply, metaText = "") {
    lastReplyForTts = reply;
    emptyState.classList.add("hidden");
    latestReplyText.textContent = reply;
    latestReplyMeta.textContent = metaText;
    latestReplyBox.classList.remove("hidden");
    playNeuralTts(reply, false);
  }

  function setBanner(message, isError = false) {
    if (!message) {
      statusBanner.classList.add("hidden");
      statusBanner.classList.remove("error");
      statusBanner.textContent = "";
      return;
    }
    statusBanner.textContent = message;
    statusBanner.classList.remove("hidden");
    statusBanner.classList.toggle("error", isError);
  }

  function setBusy(busy, label) {
    isBusy = busy;
    micBtn.disabled = busy;
    characterAvatarBtn.disabled = busy;
    sendBtn.disabled = busy;
    textInput.disabled = busy;
    preloadBtn.disabled = busy || sttLoaded;
    if (busy && label) {
      setBanner(label, false);
    }
  }

  function formatDuration(ms) {
    const totalSec = Math.floor(ms / 1000);
    const min = String(Math.floor(totalSec / 60)).padStart(2, "0");
    const sec = String(totalSec % 60).padStart(2, "0");
    return `${min}:${sec}`;
  }

  function appendMessage(role, content, metaText = "") {
    const wrapper = document.createElement("div");
    wrapper.className = `message ${role}`;

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    // XSS 방지를 위해 textContent로만 삽입
    bubble.textContent = content;
    wrapper.appendChild(bubble);

    if (metaText) {
      const meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = metaText;
      wrapper.appendChild(meta);
    }

    chatContainer.appendChild(wrapper);
    chatContainer.scrollTop = chatContainer.scrollHeight;
    return wrapper;
  }

  function drawIdleLine() {
    const { width, height } = levelCanvas;
    canvasCtx.clearRect(0, 0, width, height);
    canvasCtx.strokeStyle = "rgba(148, 163, 184, 0.28)";
    canvasCtx.lineWidth = 2;
    canvasCtx.beginPath();
    canvasCtx.moveTo(0, height / 2);
    canvasCtx.lineTo(width, height / 2);
    canvasCtx.stroke();
  }

  function drawAudioLevel() {
    if (!analyser || !isRecording) {
      drawIdleLine();
      return;
    }
    const bufferLen = analyser.frequencyBinCount;
    const data = new Uint8Array(bufferLen);
    analyser.getByteFrequencyData(data);

    const { width, height } = levelCanvas;
    canvasCtx.clearRect(0, 0, width, height);

    const barCount = 28;
    const gap = 3;
    const barWidth = Math.max(2, (width - gap * (barCount - 1)) / barCount);
    const step = Math.max(1, Math.floor(bufferLen / barCount));

    let energySum = 0;
    for (let i = 0; i < barCount; i++) {
      let sum = 0;
      for (let j = 0; j < step; j++) {
        sum += data[i * step + j] || 0;
      }
      const norm = sum / step / 255;
      energySum += norm;
      const barH = Math.max(4, norm * (height - 6));
      const x = i * (barWidth + gap);
      const y = (height - barH) / 2;
      canvasCtx.fillStyle = `rgba(251, 113, 133, ${0.45 + norm * 0.55})`;
      canvasCtx.fillRect(x, y, barWidth, barH);
    }

    // 캐릭터 주변 오라가 실시간 목소리 크기에 맞춰 숨쉬듯 반응
    const avgEnergy = energySum / barCount;
    auraOuter.style.transform = `scale(${(1 + avgEnergy * 0.42).toFixed(3)})`;
    auraInner.style.transform = `scale(${(1 + avgEnergy * 0.26).toFixed(3)})`;

    animFrameId = requestAnimationFrame(drawAudioLevel);
  }

  function cleanupAudioStream() {
    if (animFrameId) {
      cancelAnimationFrame(animFrameId);
      animFrameId = null;
    }
    if (timerId) {
      clearInterval(timerId);
      timerId = null;
    }
    if (mediaStream) {
      mediaStream.getTracks().forEach((t) => t.stop());
      mediaStream = null;
    }
    if (audioCtx) {
      audioCtx.close().catch(() => {});
      audioCtx = null;
    }
    analyser = null;
    recordTimer.textContent = "00:00";
    drawIdleLine();
  }

  function pickMimeType() {
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ];
    for (const mime of candidates) {
      if (typeof MediaRecorder !== "undefined" && MediaRecorder.isTypeSupported(mime)) {
        return mime;
      }
    }
    return "";
  }

  async function startRecording() {
    if (isBusy || isRecording) return;
    unlockAudioPlayback();
    // 내가 말하기 시작하면 캐릭터 음성을 즉시 멈춰 하울링(재녹음) 방지
    stopTtsPlayback(false);

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setBanner("이 브라우저/주소에서는 마이크 API를 사용할 수 없습니다. https:// 링크로 접속해 주세요.", true);
      return;
    }

    setBanner("");
    try {
      mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch {
      setBanner("마이크 권한이 필요합니다. 브라우저 주소창에서 마이크를 허용해 주세요.", true);
      return;
    }

    try {
      audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      const source = audioCtx.createMediaStreamSource(mediaStream);
      analyser = audioCtx.createAnalyser();
      analyser.fftSize = 128;
      source.connect(analyser);
    } catch {
      // 시각화 실패 시 녹음은 계속 진행
    }

    audioChunks = [];
    try {
      const mimeType = pickMimeType();
      mediaRecorder = mimeType
        ? new MediaRecorder(mediaStream, { mimeType })
        : new MediaRecorder(mediaStream);
    } catch {
      cleanupAudioStream();
      setBanner("이 브라우저에서 오디오 녹음기를 초기화할 수 없습니다.", true);
      return;
    }

    mediaRecorder.ondataavailable = (event) => {
      if (event.data && event.data.size > 0) {
        audioChunks.push(event.data);
      }
    };

    mediaRecorder.onstop = () => {
      const elapsedMs = Date.now() - recordStartMs;
      const type = mediaRecorder.mimeType || "audio/webm";
      const blob = new Blob(audioChunks, { type });
      cleanupAudioStream();

      if (elapsedMs < MIN_RECORD_MS || blob.size === 0) {
        setCharacterState("idle");
        setBanner("녹음이 너무 짧습니다. 마이크를 누른 뒤 말씀하고 종료를 눌러 주세요.", true);
        return;
      }
      sendVoiceBlob(blob);
    };

    mediaRecorder.start();
    isRecording = true;
    micBtn.classList.add("recording");
    micBtn.setAttribute("aria-label", "녹음 종료");
    micLabel.textContent = "전송";
    setCharacterState("listening");

    recordStartMs = Date.now();
    timerId = setInterval(() => {
      recordTimer.textContent = formatDuration(Date.now() - recordStartMs);
    }, 250);
    drawAudioLevel();
  }

  function stopRecording() {
    if (!isRecording || !mediaRecorder) return;
    unlockAudioPlayback();
    isRecording = false;
    micBtn.classList.remove("recording");
    micBtn.setAttribute("aria-label", "녹음 시작");
    micLabel.textContent = "말하기";
    if (mediaRecorder.state !== "inactive") {
      mediaRecorder.stop();
    }
  }

  function toggleRecording() {
    if (isRecording) {
      stopRecording();
    } else {
      startRecording();
    }
  }

  async function sendVoiceBlob(blob) {
    const controller = new AbortController();
    activeAbortController = controller;
    setCharacterState("thinking");
    setBusy(true, "음성을 인식하고 캐릭터가 답변을 생성하는 중입니다...");

    const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
    const formData = new FormData();
    formData.append("audio", blob, `recording.${ext}`);
    formData.append("history", JSON.stringify(conversation));

    try {
      const res = await fetch("/api/voice-chat", {
        method: "POST",
        body: formData,
        signal: controller.signal,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `요청 실패 (HTTP ${res.status})`);
      }

      if (data.empty_speech) {
        setCharacterState("idle");
        setBanner("음성이 감지되지 않았습니다. 조금 더 크게 말씀해 주세요.", true);
        return;
      }

      showUserUtterance(data.transcript);

      if (data.llm_error) {
        appendMessage("user", data.transcript, `음성 인식 ${data.stt_elapsed_sec}s (답변 실패)`);
        setCharacterState("idle");
        setBanner(data.llm_error, true);
        refreshHealth();
        return;
      }

      const metaText = `${data.model || "LLM"} · STT ${data.stt_elapsed_sec}s · LLM ${data.llm_elapsed_sec}s`;
      conversation.push({ role: "user", content: data.transcript });
      appendMessage("user", data.transcript, `음성 인식 ${data.stt_elapsed_sec}s`);

      conversation.push({ role: "assistant", content: data.reply });
      appendMessage("assistant", data.reply, metaText);
      updateHistoryCount();

      setBanner("");
      showCharacterReply(data.reply, metaText);
      refreshHealth();
    } catch (err) {
      if (err.name === "AbortError") return;
      setCharacterState("idle");
      setBanner(err.message || "처리 중 오류가 발생했습니다.", true);
    } finally {
      if (activeAbortController === controller) {
        activeAbortController = null;
        setBusy(false);
      }
    }
  }

  async function sendTextMessage(text) {
    const trimmed = text.trim();
    if (!trimmed || isBusy || isRecording) return;

    unlockAudioPlayback();
    stopTtsPlayback(false);

    const controller = new AbortController();
    activeAbortController = controller;
    setCharacterState("thinking", "질문을 읽고 답변을 생각하고 있어요...");
    setBusy(true, "답변을 생성하는 중입니다...");

    const nextConversation = [...conversation, { role: "user", content: trimmed }];
    const userNode = appendMessage("user", trimmed, "텍스트 입력");
    showUserUtterance(trimmed);
    textInput.value = "";

    try {
      const res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: nextConversation }),
        signal: controller.signal,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `요청 실패 (HTTP ${res.status})`);
      }

      const metaText = `${data.model || "LLM"} · LLM ${data.llm_elapsed_sec}s`;
      conversation = [...nextConversation, { role: "assistant", content: data.reply }];
      appendMessage("assistant", data.reply, metaText);
      updateHistoryCount();

      setBanner("");
      showCharacterReply(data.reply, metaText);
    } catch (err) {
      if (err.name === "AbortError") return;
      if (userNode && userNode.parentNode) {
        userNode.remove();
      }
      setCharacterState("idle");
      textInput.value = trimmed;
      setBanner(err.message || "답변 생성 중 오류가 발생했습니다.", true);
    } finally {
      if (activeAbortController === controller) {
        activeAbortController = null;
        setBusy(false);
        if (!textForm.classList.contains("collapsed")) {
          textInput.focus();
        }
      }
    }
  }

  async function refreshHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();

      sttLoaded = Boolean(data.stt.loaded);
      if (data.stt.loaded) {
        sttBadge.className = "status-badge ok";
        sttBadge.textContent = `STT 준비됨 (${data.stt.device})`;
        preloadBtn.disabled = true;
      } else if (data.stt.error) {
        sttBadge.className = "status-badge error";
        sttBadge.textContent = "STT 오류";
        preloadBtn.disabled = isBusy;
      } else {
        sttBadge.className = "status-badge warn";
        sttBadge.textContent = `STT 대기 (${data.stt.device})`;
        preloadBtn.disabled = isBusy;
      }

      if (data.llm.reachable && data.llm.model_available) {
        llmBadge.className = "status-badge ok";
        llmBadge.textContent = `LLM 준비됨 (${data.llm.model})`;
        pullLlmBtn.classList.add("hidden");
        if (pullPollTimer) {
          clearInterval(pullPollTimer);
          pullPollTimer = null;
          setBanner(`'${data.llm.model}' 모델 설치가 완료되었습니다. 이제 대화할 수 있습니다!`);
        }
      } else if (data.llm.pulling) {
        const pct = typeof data.llm.pull_percent === "number" ? ` ${data.llm.pull_percent}%` : "";
        llmBadge.className = "status-badge warn";
        llmBadge.textContent = `LLM 설치 중${pct}`;
        pullLlmBtn.classList.remove("hidden");
        pullLlmBtn.disabled = true;
        pullLlmBtn.textContent = `설치 중${pct}`;
        setBanner(`Ollama 모델(${data.llm.model}) 다운로드 중${pct}: ${data.llm.pull_status || ""}`);
        ensurePullPolling();
      } else if (data.llm.reachable) {
        llmBadge.className = "status-badge warn";
        llmBadge.textContent = `모델 미설치 (${data.llm.model})`;
        pullLlmBtn.classList.remove("hidden");
        pullLlmBtn.disabled = isBusy;
        pullLlmBtn.textContent = "LLM 모델 설치";
        if (pullPollTimer) {
          clearInterval(pullPollTimer);
          pullPollTimer = null;
          if (data.llm.pull_error) {
            setBanner(data.llm.pull_error, true);
          }
        }
      } else {
        llmBadge.className = "status-badge error";
        llmBadge.textContent = "Ollama 미연결";
        pullLlmBtn.classList.add("hidden");
      }
    } catch {
      sttBadge.className = "status-badge error";
      sttBadge.textContent = "서버 미연결";
      llmBadge.className = "status-badge error";
      llmBadge.textContent = "서버 미연결";
    }
  }

  function ensurePullPolling() {
    if (pullPollTimer) return;
    pullPollTimer = setInterval(() => {
      refreshHealth();
    }, 2500);
  }

  micBtn.addEventListener("click", toggleRecording);
  characterAvatarBtn.addEventListener("click", toggleRecording);

  voiceSelect.addEventListener("change", () => {
    try {
      localStorage.setItem("voiceChat_voice", voiceSelect.value);
    } catch {}
    if (lastReplyForTts && ttsEnabled) {
      unlockAudioPlayback();
      playNeuralTts(lastReplyForTts, true);
    }
  });

  ttsToggleBtn.addEventListener("click", () => {
    ttsEnabled = !ttsEnabled;
    try {
      localStorage.setItem("voiceChat_ttsEnabled", String(ttsEnabled));
    } catch {}
    syncTtsToggleUi();
    if (!ttsEnabled) {
      stopTtsPlayback(true);
    }
  });

  replayTtsBtn.addEventListener("click", () => {
    unlockAudioPlayback();
    if (isTtsPlaying) {
      stopTtsPlayback(true);
    } else if (lastReplyForTts) {
      playNeuralTts(lastReplyForTts, true);
    }
  });

  keyboardToggleBtn.addEventListener("click", () => {
    const collapsed = textForm.classList.toggle("collapsed");
    keyboardToggleBtn.textContent = collapsed ? "키보드 입력" : "입력창 닫기";
    if (!collapsed) {
      textInput.focus();
    }
  });

  historyToggleBtn.addEventListener("click", () => {
    const hidden = historyDrawer.classList.toggle("hidden");
    historyToggleBtn.setAttribute("aria-expanded", String(!hidden));
  });

  closeHistoryBtn.addEventListener("click", () => {
    historyDrawer.classList.add("hidden");
    historyToggleBtn.setAttribute("aria-expanded", "false");
  });

  textForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendTextMessage(textInput.value);
  });

  pullLlmBtn.addEventListener("click", async () => {
    if (isBusy || isRecording) return;
    pullLlmBtn.disabled = true;
    setBanner("Ollama 대화 모델 다운로드를 시작합니다...");
    try {
      const res = await fetch("/api/llm/pull", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "모델 다운로드 요청 실패");
      }
      if (data.already_installed) {
        setBanner("모델이 이미 설치되어 있습니다.");
      } else {
        ensurePullPolling();
      }
      await refreshHealth();
    } catch (err) {
      pullLlmBtn.disabled = false;
      setBanner(err.message || "모델 다운로드 시작에 실패했습니다.", true);
    }
  });

  preloadBtn.addEventListener("click", async () => {
    if (isBusy || isRecording) return;
    setCharacterState("thinking", "음성 인식 모델을 준비하고 있어요...");
    setBusy(true, "STT 모델을 메모리에 미리 불러오는 중입니다 (최초 1회 다운로드 포함)...");
    try {
      const res = await fetch("/api/stt/preload", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "모델 로드 실패");
      }
      sttLoaded = true;
      setBanner("STT 모델 준비가 완료되었습니다.");
      await refreshHealth();
    } catch (err) {
      setBanner(err.message || "STT 모델 로드에 실패했습니다.", true);
    } finally {
      setCharacterState("idle");
      setBusy(false);
    }
  });

  clearBtn.addEventListener("click", () => {
    if (isRecording) stopRecording();
    stopTtsPlayback(false);
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
      setBusy(false);
    }
    conversation = [];
    lastReplyForTts = "";
    chatContainer.innerHTML = "";
    userSpeechPill.classList.add("hidden");
    lastUserText.textContent = "";
    latestReplyBox.classList.add("hidden");
    latestReplyText.textContent = "";
    latestReplyMeta.textContent = "";
    emptyState.classList.remove("hidden");
    updateHistoryCount();
    setCharacterState("idle");
    setBanner("");
  });

  document.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "BUTTON" || tag === "SELECT") return;
    e.preventDefault();
    if (isRecording) {
      stopRecording();
    } else if (!isBusy) {
      startRecording();
    }
  });

  drawIdleLine();
  updateHistoryCount();
  refreshHealth();
})();
