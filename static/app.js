(() => {
  const state = {
    speaker: "farmer",
    messages: [],
    slots: {
      date: null,
      location: null,
      crop: null,
      headcount: null,
      work_time: null,
      experience_level: null,
    },
    recorder: null,
    recordingTarget: null,
  };

  const el = (id) => document.getElementById(id);

  function makeEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function isSilentWavDataUri(dataUri) {
    if (!dataUri || !dataUri.startsWith("data:audio/wav;base64,")) return false;
    try {
      const bin = atob(dataUri.slice("data:audio/wav;base64,".length));
      if (bin.length <= 44 || bin.length > 24000) return false;
      for (let i = 44; i < bin.length; i++) {
        if (bin.charCodeAt(i) !== 0) return false;
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  function appendAudioWithRetry(card, dataUri, text, lang) {
    if (!dataUri && !text) return;
    const row = makeEl("div", "audio-row");
    const audioEl = makeEl("audio");
    audioEl.controls = true;
    if (dataUri) audioEl.src = dataUri;
    row.append(audioEl);

    if (text && (!dataUri || isSilentWavDataUri(dataUri))) {
      const retryBtn = makeEl("button", "btn-ghost", "음성 다시 생성");
      retryBtn.type = "button";
      retryBtn.style.marginTop = "6px";
      retryBtn.addEventListener("click", async () => {
        retryBtn.disabled = true;
        retryBtn.textContent = "음성 생성 중...";
        try {
          const res = await fetch("/api/tts", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text, lang }),
          });
          const body = await res.json();
          if (!res.ok) throw new Error(body.message || "음성 생성 실패");
          audioEl.src = body.audio_base64;
          audioEl.play().catch(() => {});
          retryBtn.remove();
        } catch (err) {
          retryBtn.textContent = `재시도 (${err.message})`;
          retryBtn.disabled = false;
        }
      });
      row.append(retryBtn);
    }
    card.append(row);
  }

  function playAudioDataUri(dataUri) {
    if (!dataUri || isSilentWavDataUri(dataUri)) return;
    try {
      const audio = new Audio(dataUri);
      audio.play().catch(() => {});
    } catch (_) {}
  }

  function setPill(id, label, status) {
    const pill = el(id);
    pill.textContent = `${label} · ${status}`;
    pill.className = "pill";
    if (status === "ready") pill.classList.add("pill-ok");
    else if (status === "not_loaded" || status === "model_missing") pill.classList.add("pill-warn");
    else pill.classList.add("pill-err");
  }

  async function refreshHealth() {
    try {
      const res = await fetch("/api/health");
      const data = await res.json();
      setPill("pillStt", "STT", data.models?.stt || "offline");
      setPill("pillLlm", "LLM", data.models?.llm || "offline");
      setPill("pillTts", "TTS", data.models?.tts || "offline");
    } catch (_) {
      setPill("pillStt", "STT", "offline");
      setPill("pillLlm", "LLM", "offline");
      setPill("pillTts", "TTS", "offline");
    }
  }

  // 탭 전환
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      document.querySelectorAll(".tab-btn").forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === `panel-${target}`));
    });
  });

  // 화자 선택
  document.querySelectorAll(".spk-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.speaker = btn.dataset.speaker;
      document.querySelectorAll(".spk-btn").forEach((b) => b.classList.toggle("active", b === btn));
    });
  });

  // 통역 프리셋 버튼
  document.querySelectorAll(".chip:not(.job-chip)").forEach((chip) => {
    chip.addEventListener("click", () => {
      el("cropSelect").value = chip.dataset.crop || "사과";
      state.speaker = chip.dataset.speaker || "farmer";
      document.querySelectorAll(".spk-btn").forEach((b) => {
        b.classList.toggle("active", b.dataset.speaker === state.speaker);
      });
      el("translateTextInput").value = chip.dataset.text || "";
    });
  });

  // 접수 프리셋 버튼
  document.querySelectorAll(".job-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      el("jobTextInput").value = chip.dataset.text || "";
    });
  });

  async function toggleRecording(target) {
    const statusEl = target === "translate" ? el("translateStatus") : el("jobStatus");
    const btn = target === "translate" ? el("translatePttBtn") : el("jobPttBtn");
    const label = target === "translate" ? el("translatePttLabel") : el("jobPttLabel");

    if (state.recorder && state.recorder.state === "recording") {
      state.recorder.stop();
      btn.classList.remove("recording");
      label.textContent = target === "translate" ? "누르고 말하기 (녹음 시작)" : "말로 일손 요청하기 (녹음)";
      statusEl.textContent = "AI 처리 중...";
      return;
    }

    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      statusEl.textContent = "브라우저 마이크 권한을 사용할 수 없습니다. HTTPS 환경이거나 텍스트 입력을 사용해 주세요.";
      return;
    }

    try {
      let stream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
        });
      } catch (_) {
        stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      }
      const chunks = [];
      let recorder;
      try {
        recorder = new MediaRecorder(stream, { audioBitsPerSecond: 24000 });
      } catch (_) {
        recorder = new MediaRecorder(stream);
      }
      state.recorder = recorder;
      state.recordingTarget = target;

      recorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) chunks.push(e.data);
      };

      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks, { type: recorder.mimeType || "audio/webm" });
        if (target === "translate") {
          await sendTranslate({ audioBlob: blob });
        } else {
          await sendJobRequest({ audioBlob: blob });
        }
      };

      recorder.start();
      btn.classList.add("recording");
      label.textContent = "녹음 중... 다시 눌러 전송";
      statusEl.textContent = "말씀해 주세요.";
    } catch (err) {
      statusEl.textContent = `마이크 시작 실패: ${err.message}`;
    }
  }

  function renderErrorCard(container, errObj) {
    const card = makeEl("div", "error-card");
    const code = errObj?.error_code || "ERROR";
    const msg = errObj?.message || "요청 처리에 실패했습니다.";
    card.textContent = `[${code}] ${msg}`;
    container.prepend(card);
  }

  function renderTranslateCard(data) {
    const feed = el("translateFeed");
    const card = makeEl("div", "card");

    const meta = makeEl("div", "card-meta");
    const topicLabel = data.detected_crop === "일상" ? "일상 대화" : data.detected_crop ? `자동 판별: ${data.detected_crop}` : "";
    meta.append(
      makeEl("span", "", `${data.speaker === "farmer" ? "농가(KO)" : "근로자(VI)"} → ${data.target_lang.toUpperCase()}${topicLabel ? " · " + topicLabel : ""}`),
      makeEl("span", "", data.message_id)
    );
    card.append(meta);

    card.append(makeEl("p", "source-line", `원문: ${data.source_text}`));
    card.append(makeEl("p", "norm-line", `표준어 복원: ${data.normalized_ko}`));
    card.append(makeEl("p", "translated-line", data.translated_text));

    if (Array.isArray(data.action_guide) && data.action_guide.length > 0) {
      const box = makeEl("div", "sub-block");
      box.append(makeEl("strong", "", "행동 지시 체크리스트"));
      const ul = makeEl("ul");
      data.action_guide.forEach((step) => ul.append(makeEl("li", "", step)));
      box.append(ul);
      card.append(box);
    }

    if (Array.isArray(data.terms_explained) && data.terms_explained.length > 0) {
      const box = makeEl("div", "sub-block");
      box.append(makeEl("strong", "", "용어·사투리 풀이"));
      const ul = makeEl("ul");
      data.terms_explained.forEach((t) => ul.append(makeEl("li", "", `${t.term}: ${t.meaning}`)));
      box.append(ul);
      card.append(box);
    }

    if (data.safety_alert && data.safety_alert.is_risk) {
      const alertBox = makeEl("div", "safety-card");
      alertBox.append(makeEl("h4", "", `안전 확인 필요 (${data.safety_alert.category})`));
      if (Array.isArray(data.safety_alert.detected_values) && data.safety_alert.detected_values.length > 0) {
        alertBox.append(makeEl("p", "", `감지 항목: ${data.safety_alert.detected_values.join(", ")}`));
      }
      if (data.safety_alert.warning_ko) {
        alertBox.append(makeEl("p", "", data.safety_alert.warning_ko));
      }
      if (data.safety_alert.warning_target && data.safety_alert.warning_target !== data.safety_alert.warning_ko) {
        alertBox.append(makeEl("p", "", data.safety_alert.warning_target));
      }
      if (data.safety_alert.require_confirm) {
        const confirmBtn = makeEl("button", "confirm-btn", "수치·안전 수칙을 확인했습니다");
        confirmBtn.type = "button";
        confirmBtn.addEventListener("click", () => {
          confirmBtn.textContent = "확인 완료";
          confirmBtn.classList.add("confirmed");
          confirmBtn.disabled = true;
        });
        alertBox.append(confirmBtn);
      }
      card.append(alertBox);
    }

    appendAudioWithRetry(card, data.audio_base64, data.translated_text, data.target_lang);

    feed.prepend(card);
  }

  async function sendTranslate({ audioBlob = null, textOverride = "" }) {
    const statusEl = el("translateStatus");
    const btn = el("translatePttBtn");
    btn.disabled = true;
    statusEl.textContent = "로컬 AI 분석·통역 중...";

    const fd = new FormData();
    fd.append("speaker", state.speaker);
    fd.append("crop", el("cropSelect").value);
    const recentCtx = state.messages.slice(-2).map((m) => `${m.speaker}: ${m.source_text}`).join(" | ");
    fd.append("context", recentCtx);
    if (textOverride) {
      fd.append("text_override", textOverride);
    } else if (audioBlob) {
      fd.append("audio", audioBlob, "recording.webm");
    }

    try {
      const res = await fetch("/api/translate-voice", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        renderErrorCard(el("translateFeed"), data);
        statusEl.textContent = data.message || "오류 발생";
        return;
      }
      state.messages.push({
        speaker: data.speaker,
        source_text: data.source_text,
        translated_text: data.translated_text,
      });
      el("msgCount").textContent = String(state.messages.length);
      renderTranslateCard(data);
      playAudioDataUri(data.audio_base64);
      const tHeader = res.headers.get("X-Pipeline-Timing");
      if (tHeader) {
        try {
          const t = JSON.parse(tHeader);
          statusEl.textContent = `완료 (STT ${Math.round(t.stt_ms)}ms · LLM ${Math.round(t.llm_ms)}ms · 총 ${Math.round(t.total_ms)}ms)`;
        } catch (_) {
          statusEl.textContent = "완료되었습니다.";
        }
      } else {
        statusEl.textContent = "완료되었습니다.";
      }
    } catch (err) {
      renderErrorCard(el("translateFeed"), { error_code: "NETWORK", message: err.message });
      statusEl.textContent = "서버 연결 실패";
    } finally {
      btn.disabled = false;
      refreshHealth();
    }
  }

  async function createWorkNote() {
    const resultEl = el("workNoteResult");
    const btn = el("createWorkNoteBtn");
    if (state.messages.length === 0) {
      renderErrorCard(resultEl, { error_code: "EMPTY", message: "먼저 양방향 통역 탭에서 대화를 1건 이상 진행해 주세요." });
      return;
    }

    btn.disabled = true;
    btn.textContent = "요약 중...";
    try {
      const res = await fetch("/api/work-note", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          crop: el("cropSelect").value,
          messages: state.messages,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        renderErrorCard(resultEl, data);
        return;
      }

      const card = makeEl("div", "card");
      card.append(makeEl("div", "card-meta", `${data.note_id} · ${data.crop}`));
      card.append(makeEl("h3", "", `${data.title_ko} / ${data.title_vi}`));

      if (Array.isArray(data.tasks) && data.tasks.length > 0) {
        const box = makeEl("div", "sub-block");
        box.append(makeEl("strong", "", "작업 순서"));
        const ul = makeEl("ul");
        data.tasks.forEach((t) => ul.append(makeEl("li", "", `${t.step}. ${t.text_ko} (${t.text_vi})`)));
        box.append(ul);
        card.append(box);
      }

      const addPair = (label, koArr, viArr) => {
        if ((koArr || []).length === 0 && (viArr || []).length === 0) return;
        const box = makeEl("div", "sub-block");
        box.append(makeEl("strong", "", label));
        box.append(makeEl("p", "", `KO: ${(koArr || []).join(", ")}`));
        box.append(makeEl("p", "", `VI: ${(viArr || []).join(", ")}`));
        card.append(box);
      };
      addPair("필요 도구", data.tools_ko, data.tools_vi);
      addPair("주의사항", data.cautions_ko, data.cautions_vi);

      if (data.done_criteria_ko || data.done_criteria_vi) {
        const box = makeEl("div", "sub-block");
        box.append(makeEl("strong", "", "완료 기준"));
        box.append(makeEl("p", "", `${data.done_criteria_ko} / ${data.done_criteria_vi}`));
        card.append(box);
      }

      const noteVi = [
        data.title_vi,
        ...(data.tasks || []).slice(0, 4).map((t) => (t.text_vi ? `Bước ${t.step}: ${t.text_vi}` : "")).filter(Boolean),
        data.done_criteria_vi,
      ].filter(Boolean).join(". ");
      appendAudioWithRetry(card, data.tts_summary_base64, noteVi, "vi");

      const ackBtn = makeEl("button", "btn-primary", "이해했어요");
      ackBtn.type = "button";
      ackBtn.style.marginTop = "10px";
      ackBtn.addEventListener("click", () => {
        ackBtn.textContent = "이해 확인 완료";
        ackBtn.disabled = true;
      });
      card.append(ackBtn);

      resultEl.prepend(card);
    } catch (err) {
      renderErrorCard(resultEl, { error_code: "NETWORK", message: err.message });
    } finally {
      btn.disabled = false;
      btn.textContent = "작업노트 생성";
    }
  }

  const SLOT_LABELS = {
    date: "날짜",
    location: "작업지",
    crop: "작목",
    headcount: "인원",
    work_time: "작업 시간",
    experience_level: "숙련도",
  };

  function renderSlots() {
    const grid = el("slotsGrid");
    grid.replaceChildren();
    Object.keys(SLOT_LABELS).forEach((key) => {
      const val = state.slots[key];
      const item = makeEl("div", val !== null && val !== "" ? "slot-item filled" : "slot-item");
      item.append(makeEl("span", "slot-label", SLOT_LABELS[key]));
      item.append(makeEl("span", "", val !== null && val !== "" ? String(val) : "미입력"));
      grid.append(item);
    });
  }

  async function sendJobRequest({ audioBlob = null, textOverride = "" }) {
    const statusEl = el("jobStatus");
    const area = el("jobReplyArea");
    const btn = el("jobPttBtn");
    btn.disabled = true;
    statusEl.textContent = "요청 조건 분석 중...";

    const fd = new FormData();
    fd.append("current_slots", JSON.stringify(state.slots));
    if (textOverride) {
      fd.append("text_override", textOverride);
    } else if (audioBlob) {
      fd.append("audio", audioBlob, "job.webm");
    }

    try {
      const res = await fetch("/api/job-request", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        renderErrorCard(area, data);
        statusEl.textContent = data.message || "오류 발생";
        return;
      }

      state.slots = data.updated_slots || state.slots;
      renderSlots();

      const card = makeEl("div", "card");
      card.append(makeEl("p", "source-line", `인식 발화: ${data.transcript}`));
      card.append(makeEl("p", "translated-line", data.reply_text));

      if (data.is_completed && Array.isArray(data.recommended_workers) && data.recommended_workers.length > 0) {
        card.append(makeEl("strong", "", "AI 추천 인력 후보 (상위 3명, 최종 배치는 담당자 승인)"));
        data.recommended_workers.forEach((w) => {
          const wCard = makeEl("div", "worker-card");
          wCard.append(makeEl("strong", "", `${w.name} · 적합도 ${w.match_score}점 (${w.distance_km}km)`));
          wCard.append(makeEl("p", "", `경력: ${w.experience}`));
          wCard.append(makeEl("p", "", `추천 사유: ${w.reason}`));
          card.append(wCard);
        });
      }

      appendAudioWithRetry(card, data.reply_audio_base64, data.reply_text, "ko");

      area.prepend(card);
      playAudioDataUri(data.reply_audio_base64);
      const tHeader = res.headers.get("X-Pipeline-Timing");
      let suffix = "";
      if (tHeader) {
        try {
          const t = JSON.parse(tHeader);
          suffix = ` (STT ${Math.round(t.stt_ms)}ms · LLM ${Math.round(t.llm_ms)}ms · 총 ${Math.round(t.total_ms)}ms)`;
        } catch (_) {}
      }
      statusEl.textContent = (data.is_completed ? "접수 완료! 추천 후보가 표시되었습니다." : "추가 항목을 말씀해 주세요.") + suffix;
    } catch (err) {
      renderErrorCard(area, { error_code: "NETWORK", message: err.message });
      statusEl.textContent = "서버 연결 실패";
    } finally {
      btn.disabled = false;
    }
  }

  // 이벤트 바인딩
  el("translatePttBtn").addEventListener("click", () => toggleRecording("translate"));
  el("translateTextBtn").addEventListener("click", () => {
    const val = el("translateTextInput").value.trim();
    if (!val) return;
    sendTranslate({ textOverride: val });
  });
  el("createWorkNoteBtn").addEventListener("click", createWorkNote);
  el("clearHistoryBtn").addEventListener("click", () => {
    state.messages = [];
    el("msgCount").textContent = "0";
    el("translateFeed").replaceChildren();
    el("workNoteResult").replaceChildren();
  });

  el("jobPttBtn").addEventListener("click", () => toggleRecording("job"));
  el("jobTextBtn").addEventListener("click", () => {
    const val = el("jobTextInput").value.trim();
    if (!val) return;
    sendJobRequest({ textOverride: val });
  });
  el("resetSlotsBtn").addEventListener("click", () => {
    state.slots = {
      date: null,
      location: null,
      crop: null,
      headcount: null,
      work_time: null,
      experience_level: null,
    };
    renderSlots();
    el("jobReplyArea").replaceChildren();
    el("jobStatus").textContent = "초기화되었습니다.";
  });

  renderSlots();
  refreshHealth();
})();
