(() => {
  const chatContainer = document.getElementById("chatContainer");
  const emptyState = document.getElementById("emptyState");
  const statusBanner = document.getElementById("statusBanner");
  const sttBadge = document.getElementById("sttBadge");
  const llmBadge = document.getElementById("llmBadge");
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

  const canvasCtx = levelCanvas.getContext("2d");
  const MIN_RECORD_MS = 350;

  /** @type {{ role: "user" | "assistant", content: string }[]} */
  let conversation = [];
  let isRecording = false;
  let isBusy = false;
  let sttLoaded = false;
  let pullPollTimer = null;
  let activeAbortController = null;
  let mediaRecorder = null;
  let mediaStream = null;
  let audioChunks = [];
  let audioCtx = null;
  let analyser = null;
  let animFrameId = null;
  let timerId = null;
  let recordStartMs = 0;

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
    if (emptyState && emptyState.parentNode) {
      emptyState.remove();
    }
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
    canvasCtx.strokeStyle = "rgba(148, 163, 184, 0.3)";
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

    const barCount = 36;
    const gap = 3;
    const barWidth = Math.max(2, (width - gap * (barCount - 1)) / barCount);
    const step = Math.max(1, Math.floor(bufferLen / barCount));

    for (let i = 0; i < barCount; i++) {
      let sum = 0;
      for (let j = 0; j < step; j++) {
        sum += data[i * step + j] || 0;
      }
      const norm = sum / step / 255;
      const barH = Math.max(4, norm * (height - 6));
      const x = i * (barWidth + gap);
      const y = (height - barH) / 2;
      canvasCtx.fillStyle = `rgba(239, 68, 68, ${0.45 + norm * 0.55})`;
      canvasCtx.fillRect(x, y, barWidth, barH);
    }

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
        setBanner("녹음이 너무 짧습니다. 버튼을 누른 뒤 말씀하고 종료를 눌러 주세요.", true);
        return;
      }
      sendVoiceBlob(blob);
    };

    mediaRecorder.start();
    isRecording = true;
    micBtn.classList.add("recording");
    micBtn.setAttribute("aria-label", "녹음 종료");
    micLabel.textContent = "종료";

    recordStartMs = Date.now();
    timerId = setInterval(() => {
      recordTimer.textContent = formatDuration(Date.now() - recordStartMs);
    }, 250);
    drawAudioLevel();
  }

  function stopRecording() {
    if (!isRecording || !mediaRecorder) return;
    isRecording = false;
    micBtn.classList.remove("recording");
    micBtn.setAttribute("aria-label", "녹음 시작");
    micLabel.textContent = "말하기";
    if (mediaRecorder.state !== "inactive") {
      mediaRecorder.stop();
    }
  }

  async function sendVoiceBlob(blob) {
    const controller = new AbortController();
    activeAbortController = controller;
    setBusy(true, "음성을 인식하고 답변을 생성하는 중입니다...");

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
        setBanner("음성이 감지되지 않았습니다. 조금 더 크게 말씀해 주세요.", true);
        return;
      }

      if (data.llm_error) {
        appendMessage("user", data.transcript, `음성 인식 ${data.stt_elapsed_sec}s (답변 실패)`);
        setBanner(data.llm_error, true);
        refreshHealth();
        return;
      }

      conversation.push({ role: "user", content: data.transcript });
      appendMessage("user", data.transcript, `음성 인식 ${data.stt_elapsed_sec}s`);

      conversation.push({ role: "assistant", content: data.reply });
      appendMessage(
        "assistant",
        data.reply,
        `${data.model || "LLM"} · STT ${data.stt_elapsed_sec}s · LLM ${data.llm_elapsed_sec}s`
      );
      setBanner("");
      refreshHealth();
    } catch (err) {
      if (err.name === "AbortError") return;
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

    const controller = new AbortController();
    activeAbortController = controller;
    setBusy(true, "답변을 생성하는 중입니다...");

    const nextConversation = [...conversation, { role: "user", content: trimmed }];
    const userNode = appendMessage("user", trimmed, "텍스트 입력");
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

      conversation = [...nextConversation, { role: "assistant", content: data.reply }];
      appendMessage("assistant", data.reply, `${data.model || "LLM"} · LLM ${data.llm_elapsed_sec}s`);
      setBanner("");
    } catch (err) {
      if (err.name === "AbortError") return;
      // 실패 시 화면의 미완성 말풍선을 제거하고 입력창에 텍스트 복원
      if (userNode && userNode.parentNode) {
        userNode.remove();
      }
      if (conversation.length === 0 && emptyState && !emptyState.parentNode) {
        chatContainer.appendChild(emptyState);
      }
      textInput.value = trimmed;
      setBanner(err.message || "답변 생성 중 오류가 발생했습니다.", true);
    } finally {
      if (activeAbortController === controller) {
        activeAbortController = null;
        setBusy(false);
        textInput.focus();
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

  micBtn.addEventListener("click", () => {
    if (isRecording) {
      stopRecording();
    } else {
      startRecording();
    }
  });

  textForm.addEventListener("submit", (e) => {
    e.preventDefault();
    sendTextMessage(textInput.value);
  });

  function ensurePullPolling() {
    if (pullPollTimer) return;
    pullPollTimer = setInterval(() => {
      refreshHealth();
    }, 2500);
  }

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
      setBusy(false);
    }
  });

  clearBtn.addEventListener("click", () => {
    if (isRecording) stopRecording();
    if (activeAbortController) {
      activeAbortController.abort();
      activeAbortController = null;
      setBusy(false);
    }
    conversation = [];
    chatContainer.innerHTML = "";
    if (emptyState) {
      chatContainer.appendChild(emptyState);
    }
    setBanner("");
  });

  document.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "BUTTON") return;
    e.preventDefault();
    if (isRecording) {
      stopRecording();
    } else if (!isBusy) {
      startRecording();
    }
  });

  drawIdleLine();
  refreshHealth();
})();
