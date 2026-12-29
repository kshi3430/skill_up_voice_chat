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

  // 캐릭터 스테이지 · 실시간 도구 피드 · 일정 패널 · 기록 드로어
  const characterStage = document.getElementById("characterStage");
  const characterAvatarBtn = document.getElementById("characterAvatarBtn");
  const characterStateText = document.getElementById("characterStateText");
  const auraOuter = document.getElementById("auraOuter");
  const auraInner = document.getElementById("auraInner");
  const userSpeechPill = document.getElementById("userSpeechPill");
  const lastUserText = document.getElementById("lastUserText");
  const liveToolFeed = document.getElementById("liveToolFeed");
  const latestReplyBox = document.getElementById("latestReplyBox");
  const latestReplyText = document.getElementById("latestReplyText");
  const latestReplyMeta = document.getElementById("latestReplyMeta");
  const replayTtsBtn = document.getElementById("replayTtsBtn");

  const todoToggleBtn = document.getElementById("todoToggleBtn");
  const todoPanel = document.getElementById("todoPanel");
  const todoCountBadge = document.getElementById("todoCountBadge");
  const todoAddForm = document.getElementById("todoAddForm");
  const todoTitleInput = document.getElementById("todoTitleInput");
  const todoDueInput = document.getElementById("todoDueInput");
  const todoAddBtn = document.getElementById("todoAddBtn");
  const todoList = document.getElementById("todoList");
  const refreshTodosBtn = document.getElementById("refreshTodosBtn");
  const collapseTodoBtn = document.getElementById("collapseTodoBtn");

  const historyToggleBtn = document.getElementById("historyToggleBtn");
  const downloadTxtBtn = document.getElementById("downloadTxtBtn");
  const historyDrawer = document.getElementById("historyDrawer");
  const closeHistoryBtn = document.getElementById("closeHistoryBtn");
  const keyboardToggleBtn = document.getElementById("keyboardToggleBtn");
  const guideToggleBtn = document.getElementById("guideToggleBtn");
  const promptChipBtns = document.querySelectorAll(".prompt-chip-btn");

  const canvasCtx = levelCanvas.getContext("2d");
  const MIN_RECORD_MS = 350;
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
  let todoFlashTimer = null;
  let activeAbortController = null;
  let ttsAbortController = null;
  let currentAudioUrl = null;
  const ttsPlayer = new Audio();
  ttsPlayer.preload = "auto";

  /** @type {Map<string, ReturnType<typeof createToolCardElement>[]>} */
  const toolCardsByCallId = new Map();

  let mediaRecorder = null;
  let mediaStream = null;
  let audioChunks = [];
  let audioCtx = null;
  let analyser = null;
  let animFrameId = null;
  let timerId = null;
  let recordStartMs = 0;

  // 모바일 화면에서는 초기 일정 패널을 접어 캐릭터가 중앙에 잘 보이게 함
  if (window.innerWidth <= 860) {
    todoPanel.classList.add("hidden");
    todoToggleBtn.classList.remove("active-toggle");
    todoToggleBtn.setAttribute("aria-expanded", "false");
  }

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
      thinking: "요청을 분석하고 필요한 도구를 확인하고 있어요...",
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

  function downloadConversationAsTxt() {
    if (!conversation || conversation.length === 0) {
      setBanner("아직 저장할 대화 내용이 없습니다. 먼저 대화를 시작해 보세요.", true);
      return false;
    }
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
    const readableTime = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;

    const lines = [
      "=== 음성 AI 에이전트 대화 기록 ===",
      `저장 시각: ${readableTime}`,
      `총 메시지 수: ${conversation.length}`,
      "",
    ];
    for (const msg of conversation) {
      const speaker = msg.role === "user" ? "[사용자]" : "[AI 에이전트]";
      lines.push(`${speaker}\n${msg.content}\n`);
    }

    const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `voice-chat-${stamp}.txt`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    return true;
  }

  function showUserUtterance(text) {
    lastUserText.textContent = text;
    userSpeechPill.classList.remove("hidden");
  }

  function syncGuideVisibility(show) {
    emptyState.classList.toggle("hidden", !show);
    guideToggleBtn.setAttribute("aria-expanded", String(show));
    guideToggleBtn.textContent = show ? "기능 카드 접기" : "기능 안내 보기";
  }

  function showCharacterReply(reply, metaText = "") {
    lastReplyForTts = reply;
    syncGuideVisibility(false);
    latestReplyText.textContent = reply;
    latestReplyMeta.textContent = metaText;
    latestReplyBox.classList.remove("hidden");
    latestReplyBox.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
    promptChipBtns.forEach((btn) => {
      btn.disabled = busy;
    });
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
    // XSS 방지: textContent 전용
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

  // -------------------------------------------------------------------------
  // 실시간 도구 실행 카드 (스피너 -> 완료/실패 배지 + 클릭 시 상세 토글, XSS 안전)
  // -------------------------------------------------------------------------

  function clearLiveToolFeed() {
    liveToolFeed.replaceChildren();
    liveToolFeed.classList.add("hidden");
    toolCardsByCallId.clear();
  }

  function createToolCardElement(payload) {
    const card = document.createElement("div");
    card.className = "tool-card running";

    const headerBtn = document.createElement("button");
    headerBtn.type = "button";
    headerBtn.className = "tool-card-header";
    headerBtn.setAttribute("aria-expanded", "false");

    const left = document.createElement("div");
    left.className = "tool-card-left";

    const spinner = document.createElement("span");
    spinner.className = "tool-spinner";
    spinner.setAttribute("aria-hidden", "true");

    const badge = document.createElement("span");
    badge.className = "tool-badge running";
    badge.textContent = "실행 중";

    const titleEl = document.createElement("span");
    titleEl.className = "tool-title-text";
    titleEl.textContent = `${payload.label || payload.tool} (${payload.tool})`;

    const summaryEl = document.createElement("span");
    summaryEl.className = "tool-summary-text";
    summaryEl.textContent = payload.args_summary || "";

    left.append(spinner, badge, titleEl, summaryEl);

    const right = document.createElement("div");
    right.className = "tool-card-right";

    const elapsedEl = document.createElement("span");
    elapsedEl.textContent = "";

    const toggleHintEl = document.createElement("span");
    toggleHintEl.textContent = "상세 ▾";

    right.append(elapsedEl, toggleHintEl);
    headerBtn.append(left, right);

    const details = document.createElement("div");
    details.className = "tool-card-details hidden";

    const inLabel = document.createElement("div");
    inLabel.className = "tool-detail-label";
    inLabel.textContent = "입력 인자";

    const inPre = document.createElement("pre");
    inPre.className = "tool-detail-pre";
    inPre.textContent = JSON.stringify(payload.args || {}, null, 2);

    const outLabel = document.createElement("div");
    outLabel.className = "tool-detail-label";
    outLabel.textContent = "실행 결과";

    const formattedResultsWrap = document.createElement("div");
    formattedResultsWrap.className = "search-results-list hidden";

    const outPre = document.createElement("pre");
    outPre.className = "tool-detail-pre";
    outPre.textContent = "실행 중...";

    details.append(inLabel, inPre, outLabel, formattedResultsWrap, outPre);
    card.append(headerBtn, details);

    headerBtn.addEventListener("click", () => {
      const hidden = details.classList.toggle("hidden");
      headerBtn.setAttribute("aria-expanded", String(!hidden));
      toggleHintEl.textContent = hidden ? "상세 ▾" : "접기 ▴";
      if (!hidden) {
        card.scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    });

    return {
      card,
      headerBtn,
      details,
      toggleHintEl,
      spinner,
      badge,
      summaryEl,
      elapsedEl,
      inPre,
      formattedResultsWrap,
      outPre,
    };
  }

  function renderFormattedSearchResults(container, detailJsonStr) {
    container.replaceChildren();
    let parsed = null;
    try {
      parsed = JSON.parse(detailJsonStr);
    } catch {
      container.classList.add("hidden");
      return false;
    }
    const items = parsed && Array.isArray(parsed.results) ? parsed.results : [];
    if (items.length === 0) {
      container.classList.add("hidden");
      return false;
    }

    for (const item of items) {
      const row = document.createElement("div");
      row.className = "search-result-item";

      const rawUrl = typeof item.url === "string" ? item.url.trim() : "";
      const isSafeHttpUrl = /^https?:\/\//i.test(rawUrl);

      if (isSafeHttpUrl) {
        const link = document.createElement("a");
        link.className = "search-result-title";
        link.href = rawUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = String(item.title || rawUrl);
        row.appendChild(link);
      } else {
        const titleSpan = document.createElement("div");
        titleSpan.className = "search-result-title";
        titleSpan.textContent = String(item.title || "(제목 없음)");
        row.appendChild(titleSpan);
      }

      if (item.snippet) {
        const snip = document.createElement("div");
        snip.className = "search-result-snippet";
        snip.textContent = String(item.snippet);
        row.appendChild(snip);
      }
      container.appendChild(row);
    }

    container.classList.remove("hidden");
    return true;
  }

  function handleToolStart(payload) {
    liveToolFeed.classList.remove("hidden");
    const stageEntry = createToolCardElement(payload);
    const historyEntry = createToolCardElement(payload);

    liveToolFeed.appendChild(stageEntry.card);
    liveToolFeed.scrollTop = liveToolFeed.scrollHeight;

    chatContainer.appendChild(historyEntry.card);
    chatContainer.scrollTop = chatContainer.scrollHeight;

    const callId = payload.call_id || `call_${Date.now()}`;
    toolCardsByCallId.set(callId, [stageEntry, historyEntry]);

    setCharacterState(
      "thinking",
      `도구 실행 중: ${payload.label || payload.tool} ${payload.args_summary || ""}`.trim()
    );
  }

  function handleToolEnd(payload) {
    const entries = toolCardsByCallId.get(payload.call_id) || [];
    const statusClass = payload.ok ? "done" : "failed";
    const badgeText = payload.ok ? "완료" : "실패";
    const summaryPieces = [payload.args_summary, payload.result_summary].filter(Boolean);
    const mergedSummary = summaryPieces.join(" → ");

    for (const entry of entries) {
      entry.card.className = `tool-card ${statusClass}`;
      if (entry.spinner.parentNode) {
        entry.spinner.remove();
      }
      entry.badge.className = `tool-badge ${statusClass}`;
      entry.badge.textContent = badgeText;
      entry.summaryEl.textContent = mergedSummary;
      entry.elapsedEl.textContent =
        typeof payload.elapsed_sec === "number" ? `${payload.elapsed_sec}s` : "";
      if (payload.args) {
        entry.inPre.textContent = JSON.stringify(payload.args, null, 2);
      }
      const rawDetail = payload.detail || payload.result_summary || "";
      if (payload.tool === "web_search" && renderFormattedSearchResults(entry.formattedResultsWrap, rawDetail)) {
        entry.outPre.classList.add("hidden");
      } else {
        entry.formattedResultsWrap.classList.add("hidden");
        entry.outPre.classList.remove("hidden");
        entry.outPre.textContent = rawDetail;
      }
    }

    if (payload.todos_changed) {
      refreshTodos(true);
    }
    setCharacterState("thinking", "도구 결과를 바탕으로 답변을 정리하고 있어요...");
  }

  // -------------------------------------------------------------------------
  // 실시간 일정 리스트 패널 (GET /api/todos 연동, XSS 안전)
  // -------------------------------------------------------------------------

  function renderTodos(todos) {
    const items = Array.isArray(todos) ? todos : [];
    const pendingCount = items.filter((t) => !t.done).length;
    todoCountBadge.textContent = `${pendingCount}/${items.length}`;
    todoToggleBtn.textContent = `일정 (${pendingCount})`;

    todoList.replaceChildren();
    if (items.length === 0) {
      const empty = document.createElement("div");
      empty.className = "todo-empty";
      empty.textContent = "등록된 일정이 없습니다.";
      todoList.appendChild(empty);
      return;
    }

    for (const item of items) {
      const row = document.createElement("div");
      row.className = `todo-item${item.done ? " done" : ""}`;

      const dot = document.createElement("button");
      dot.type = "button";
      dot.className = "todo-status-dot";
      dot.title = item.done ? "미완료로 변경" : "완료로 체크";
      dot.setAttribute("aria-label", item.done ? "미완료로 변경" : "완료로 체크");
      dot.textContent = item.done ? "✓" : String(item.id ?? "");
      dot.addEventListener("click", () => {
        dot.disabled = true;
        toggleTodoItemDone(item.id, !item.done).finally(() => {
          dot.disabled = false;
        });
      });

      const body = document.createElement("div");
      body.className = "todo-body";

      const title = document.createElement("div");
      title.className = "todo-item-title";
      title.textContent = String(item.title || "");
      body.appendChild(title);

      const metaParts = [`#${item.id}`];
      if (item.due) metaParts.push(String(item.due));
      if (item.done) metaParts.push("완료됨");

      const meta = document.createElement("div");
      meta.className = "todo-item-meta";
      meta.textContent = metaParts.join(" · ");
      body.appendChild(meta);

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "todo-delete-btn";
      delBtn.title = "일정 삭제";
      delBtn.setAttribute("aria-label", `일정 #${item.id} 삭제`);
      delBtn.textContent = "✕";
      delBtn.addEventListener("click", () => {
        delBtn.disabled = true;
        deleteTodoItem(item.id).finally(() => {
          delBtn.disabled = false;
        });
      });

      row.append(dot, body, delBtn);
      todoList.appendChild(row);
    }
  }

  async function addTodoFromUi(title, due) {
    const cleanTitle = title.trim();
    if (!cleanTitle) return;
    todoAddBtn.disabled = true;
    try {
      const res = await fetch("/api/todos", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: cleanTitle, due: due.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "일정 추가에 실패했습니다.");
      }
      todoTitleInput.value = "";
      todoDueInput.value = "";
      renderTodos(data.todos || []);
    } catch (err) {
      setBanner(err.message || "일정 추가 중 오류가 발생했습니다.", true);
    } finally {
      todoAddBtn.disabled = false;
      todoTitleInput.focus();
    }
  }

  async function toggleTodoItemDone(todoId, nextDone) {
    try {
      const res = await fetch(`/api/todos/${encodeURIComponent(todoId)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ done: nextDone }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "일정 상태 변경에 실패했습니다.");
      }
      renderTodos(data.todos || []);
    } catch (err) {
      setBanner(err.message || "일정 상태 변경 중 오류가 발생했습니다.", true);
    }
  }

  async function deleteTodoItem(todoId) {
    try {
      const res = await fetch(`/api/todos/${encodeURIComponent(todoId)}`, {
        method: "DELETE",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "일정 삭제에 실패했습니다.");
      }
      renderTodos(data.todos || []);
    } catch (err) {
      setBanner(err.message || "일정 삭제 중 오류가 발생했습니다.", true);
    }
  }

  async function refreshTodos(highlight = false) {
    try {
      const res = await fetch("/api/todos");
      if (!res.ok) return;
      const data = await res.json();
      renderTodos(data.todos || []);
      if (highlight) {
        if (todoFlashTimer) clearTimeout(todoFlashTimer);
        todoPanel.classList.add("flash");
        todoFlashTimer = setTimeout(() => {
          todoPanel.classList.remove("flash");
        }, 1400);
      }
    } catch {}
  }

  // -------------------------------------------------------------------------
  // SSE 스트림 파서 (fetch POST + ReadableStream)
  // -------------------------------------------------------------------------

  async function consumeSseResponse(res, onEvent) {
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || `요청 실패 (HTTP ${res.status})`);
    }
    if (!res.body) {
      throw new Error("스트리밍 응답 본문을 읽을 수 없습니다.");
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    function processBlock(block) {
      if (!block.trim()) return;
      let eventName = "message";
      const dataLines = [];
      for (const rawLine of block.split(/\r?\n/)) {
        if (rawLine.startsWith("event:")) {
          eventName = rawLine.slice(6).trim();
        } else if (rawLine.startsWith("data:")) {
          dataLines.push(rawLine.slice(5).trim());
        }
      }
      if (dataLines.length === 0) return;
      try {
        const parsed = JSON.parse(dataLines.join("\n"));
        onEvent(eventName, parsed);
      } catch {}
    }

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let sepIndex;
      while ((sepIndex = buffer.indexOf("\n\n")) !== -1) {
        const block = buffer.slice(0, sepIndex);
        buffer = buffer.slice(sepIndex + 2);
        processBlock(block);
      }
    }
    buffer += decoder.decode();
    if (buffer.trim()) {
      processBlock(buffer);
    }
  }

  // -------------------------------------------------------------------------
  // 오디오 시각화 및 녹음 제어
  // -------------------------------------------------------------------------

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
    } catch {}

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

  // -------------------------------------------------------------------------
  // 음성 / 텍스트 SSE 스트리밍 요청 처리
  // -------------------------------------------------------------------------

  async function sendVoiceBlob(blob) {
    const controller = new AbortController();
    activeAbortController = controller;
    clearLiveToolFeed();
    setCharacterState("thinking", "음성을 텍스트로 인식하고 있어요...");
    setBusy(true, "음성을 인식하고 에이전트가 요청을 처리하는 중입니다...");

    const ext = blob.type.includes("ogg") ? "ogg" : blob.type.includes("mp4") ? "m4a" : "webm";
    const formData = new FormData();
    formData.append("audio", blob, `recording.${ext}`);
    formData.append("history", JSON.stringify(conversation));

    let recognizedTranscript = "";
    let sttElapsedSec = 0;

    try {
      const res = await fetch("/api/voice-chat/stream", {
        method: "POST",
        body: formData,
        signal: controller.signal,
      });

      await consumeSseResponse(res, (eventName, data) => {
        if (eventName === "stt_done") {
          sttElapsedSec = data.stt_elapsed_sec ?? 0;
          if (data.empty_speech) {
            setCharacterState("idle");
            setBanner("음성이 감지되지 않았습니다. 조금 더 크게 말씀해 주세요.", true);
            return;
          }
          recognizedTranscript = data.transcript || "";
          showUserUtterance(recognizedTranscript);
          appendMessage("user", recognizedTranscript, `음성 인식 ${sttElapsedSec}s`);
          setCharacterState("thinking", "필요한 도구와 답변을 준비하고 있어요...");
        } else if (eventName === "tool_start") {
          handleToolStart(data);
        } else if (eventName === "tool_end") {
          handleToolEnd(data);
        } else if (eventName === "answer") {
          const toolInfo = data.tool_count > 0 ? ` · 도구 ${data.tool_count}회` : "";
          const metaText = `${data.model || "LLM"}${toolInfo} · STT ${sttElapsedSec}s · LLM ${data.llm_elapsed_sec}s`;
          if (recognizedTranscript) {
            conversation.push({ role: "user", content: recognizedTranscript });
          }
          conversation.push({ role: "assistant", content: data.reply });
          appendMessage("assistant", data.reply, metaText);
          updateHistoryCount();

          setBanner("");
          showCharacterReply(data.reply, metaText);
          if (data.download_txt) {
            downloadConversationAsTxt();
          }
          refreshHealth();
          refreshTodos(false);
        } else if (eventName === "error") {
          setCharacterState("idle");
          setBanner(data.message || "처리 중 오류가 발생했습니다.", true);
          refreshHealth();
        }
      });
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
    clearLiveToolFeed();

    const controller = new AbortController();
    activeAbortController = controller;
    setCharacterState("thinking", "질문을 분석하고 필요한 도구를 확인하고 있어요...");
    setBusy(true, "에이전트가 요청을 처리하는 중입니다...");

    const nextConversation = [...conversation, { role: "user", content: trimmed }];
    const userNode = appendMessage("user", trimmed, "텍스트 입력");
    showUserUtterance(trimmed);
    textInput.value = "";
    let answered = false;

    try {
      const res = await fetch("/api/chat/stream", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ messages: nextConversation }),
        signal: controller.signal,
      });

      await consumeSseResponse(res, (eventName, data) => {
        if (eventName === "tool_start") {
          handleToolStart(data);
        } else if (eventName === "tool_end") {
          handleToolEnd(data);
        } else if (eventName === "answer") {
          answered = true;
          const toolInfo = data.tool_count > 0 ? ` · 도구 ${data.tool_count}회` : "";
          const metaText = `${data.model || "LLM"}${toolInfo} · LLM ${data.llm_elapsed_sec}s`;
          conversation = [...nextConversation, { role: "assistant", content: data.reply }];
          appendMessage("assistant", data.reply, metaText);
          updateHistoryCount();

          setBanner("");
          showCharacterReply(data.reply, metaText);
          if (data.download_txt) {
            downloadConversationAsTxt();
          }
          refreshTodos(false);
        } else if (eventName === "error") {
          throw new Error(data.message || "답변 생성 중 오류가 발생했습니다.");
        }
      });
    } catch (err) {
      if (err.name === "AbortError") return;
      if (!answered) {
        if (userNode && userNode.parentNode) {
          userNode.remove();
        }
        textInput.value = trimmed;
      }
      setCharacterState("idle");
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

  function toggleTodoPanel(forceState) {
    const willShow = typeof forceState === "boolean" ? forceState : todoPanel.classList.contains("hidden");
    todoPanel.classList.toggle("hidden", !willShow);
    todoToggleBtn.classList.toggle("active-toggle", willShow);
    todoToggleBtn.setAttribute("aria-expanded", String(willShow));
  }

  micBtn.addEventListener("click", toggleRecording);
  characterAvatarBtn.addEventListener("click", toggleRecording);

  todoToggleBtn.addEventListener("click", () => toggleTodoPanel());
  collapseTodoBtn.addEventListener("click", () => toggleTodoPanel(false));
  refreshTodosBtn.addEventListener("click", () => refreshTodos(true));
  todoAddForm.addEventListener("submit", (e) => {
    e.preventDefault();
    addTodoFromUi(todoTitleInput.value, todoDueInput.value);
  });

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

  guideToggleBtn.addEventListener("click", () => {
    const isHidden = emptyState.classList.contains("hidden");
    syncGuideVisibility(isHidden);
  });

  promptChipBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = btn.getAttribute("data-prompt") || "";
      if (prompt) {
        sendTextMessage(prompt);
      }
    });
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

  downloadTxtBtn.addEventListener("click", () => {
    if (downloadConversationAsTxt()) {
      setBanner("대화 내용을 내 컴퓨터에 .txt 파일로 다운로드했습니다.");
    }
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
    chatContainer.replaceChildren();
    clearLiveToolFeed();
    userSpeechPill.classList.add("hidden");
    lastUserText.textContent = "";
    latestReplyBox.classList.add("hidden");
    latestReplyText.textContent = "";
    latestReplyMeta.textContent = "";
    syncGuideVisibility(true);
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
  refreshTodos(false);
})();
