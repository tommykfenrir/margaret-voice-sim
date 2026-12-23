(() => {
  const $ = (id) => document.getElementById(id);

  const state = {
    sessionId: null,
    muted: false,
    handsFree: false,
    hudOpen: false,
    transcriptOpen: false,
    listening: false,
    busy: false,
    speaking: false,
    sessionActive: false,
    currentAudio: null,
    audioResolve: null,
    mediaRecorder: null,
    mediaStream: null,
    audioChunks: [],
    recordTimer: null,
    recordStartedAt: 0,
    audioCtx: null,
    meterRaf: null,
    startingMic: false,
    recognition: null,
    sttMode: "recorder", // "recorder" (Whisper /api/stt) | "webspeech" | "none"
    lastFeedbackSpoken: "",
    spaceHeld: false,
    finalTranscriptBuffer: "",
    interimTranscriptBuffer: "",
  };

  // Elements
  const healthDot = $("healthDot");
  const welcomeCard = $("welcomeCard");
  const welcomeStatus = $("welcomeStatus");
  const startBtn = $("startBtn");
  const sessionView = $("sessionView");
  const feedbackView = $("feedbackView");
  const transcript = $("transcript");
  const endBtn = $("endBtn");
  const muteBtn = $("muteBtn");
  const muteIcon = $("muteIcon");
  const muteLabel = $("muteLabel");
  const hudToggleBtn = $("hudToggleBtn");
  const transcriptToggleBtn = $("transcriptToggleBtn");
  const transcriptToggleLabel = $("transcriptToggleLabel");
  const observerHud = $("observerHud");
  const hudCloseBtn = $("hudCloseBtn");
  const avatarRing = $("avatarRing");
  const avatarInitial = $("avatarInitial");
  const personaName = $("personaName");
  const personaDesc = $("personaDesc");
  const liveStatus = $("liveStatus");
  const micBtn = $("micBtn");
  const micLabel = $("micLabel");
  const interimBar = $("interimBar");
  const interimText = $("interimText");
  const micLevelFill = $("micLevelFill");
  const handsFreeBtn = $("handsFreeBtn");
  const typeToggleBtn = $("typeToggleBtn");
  const textForm = $("textForm");
  const textInput = $("textInput");
  const distressBanner = $("distressBanner");
  const distressText = $("distressText");
  const resumeBtn = $("resumeBtn");
  const distressEndBtn = $("distressEndBtn");
  const toast = $("toast");

  function showToast(msg, ms = 4200) {
    toast.textContent = msg;
    toast.classList.remove("hidden");
    clearTimeout(showToast._t);
    showToast._t = setTimeout(() => toast.classList.add("hidden"), ms);
  }

  function setPersonaMode(mode, statusText) {
    avatarRing.dataset.state = mode;
    if (mode === "facilitator") {
      avatarInitial.textContent = "F";
      personaName.textContent = "Facilitator (Out of Character)";
      personaDesc.textContent = "Simulation paused • Student wellbeing check-in";
    } else {
      avatarInitial.textContent = "M";
      personaName.textContent = "Margaret";
      personaDesc.textContent = "82 · Mild memory loss · Room 14";
    }
    if (statusText) {
      liveStatus.textContent = statusText;
    }
  }

  function stopAllAudio() {
    if (state.currentAudio) {
      const a = state.currentAudio;
      state.currentAudio = null;
      a.onended = null;
      a.onerror = null;
      a.onabort = null;
      try {
        a.pause();
        a.src = "";
      } catch {
        // Ignore cleanup errors
      }
    }
    if (state.audioResolve) {
      const resolve = state.audioResolve;
      state.audioResolve = null;
      resolve();
    }
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    state.speaking = false;
  }

  function fallbackBrowserSpeak(text, speaker) {
    return new Promise((resolve) => {
      if (!("speechSynthesis" in window) || state.muted) {
        resolve();
        return;
      }
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        state.audioResolve = null;
        resolve();
      };
      state.audioResolve = done;

      const utter = new SpeechSynthesisUtterance(text);
      utter.rate = speaker === "margaret" ? 0.88 : 0.98;
      utter.pitch = speaker === "margaret" ? 0.92 : 1.0;
      const voices = window.speechSynthesis.getVoices();
      const preferred =
        speaker === "margaret"
          ? voices.find((v) => /en[-_]GB/i.test(v.lang) && /female|sonia|libby|serena|kate/i.test(v.name)) ||
            voices.find((v) => /female|samantha|victoria|karen|moira/i.test(v.name))
          : voices.find((v) => /en[-_]GB/i.test(v.lang) && /male|ryan|daniel|arthur/i.test(v.name)) ||
            voices.find((v) => /en/i.test(v.lang));
      if (preferred) utter.voice = preferred;
      utter.onend = done;
      utter.onerror = done;
      window.speechSynthesis.speak(utter);
    });
  }

  async function speakText(text, speaker = "margaret", { onAfter = null } = {}) {
    if (!text) return;
    stopAllAudio();
    if (state.muted) {
      if (onAfter) onAfter();
      return;
    }

    state.speaking = true;
    setPersonaMode(
      speaker === "facilitator" ? "facilitator" : "speaking",
      speaker === "facilitator" ? "Facilitator speaking (out of character)..." : "Margaret is speaking..."
    );

    let interrupted = false;
    try {
      const resp = await fetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, speaker }),
      });
      if (!state.speaking) {
        interrupted = true;
        return;
      }
      if (!resp.ok) throw new Error("TTS fallback");
      const blob = await resp.blob();
      if (!state.speaking) {
        interrupted = true;
        return;
      }
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      state.currentAudio = audio;

      await new Promise((resolve) => {
        let settled = false;
        const done = () => {
          if (settled) return;
          settled = true;
          state.audioResolve = null;
          URL.revokeObjectURL(url);
          resolve();
        };
        state.audioResolve = done;
        audio.onended = done;
        audio.onerror = done;
        audio.onabort = done;
        audio.play().catch(done);
      });
    } catch {
      if (state.speaking) {
        await fallbackBrowserSpeak(text, speaker);
      }
    } finally {
      state.speaking = false;
      state.currentAudio = null;
      state.audioResolve = null;
      if (state.sessionActive && !state.listening && !state.busy) {
        setPersonaMode(
          speaker === "facilitator" && !distressBanner.classList.contains("hidden") ? "facilitator" : "idle",
          distressBanner.classList.contains("hidden")
            ? "Your turn — tap Speak or hold Space"
            : "Simulation paused — contact your trainer if needed"
        );
      }
      if (!interrupted && onAfter) onAfter();
    }
  }

  function addMessage(speaker, text, { replayable = false } = {}) {
    const row = document.createElement("div");
    row.className = `msg ${speaker}`;

    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const label = document.createElement("span");
    label.textContent =
      speaker === "student" ? "You (Student)" : speaker === "facilitator" ? "Facilitator · Out of Character" : "Margaret";
    meta.appendChild(label);

    if (replayable) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "replay-btn";
      btn.textContent = "🔊 Replay";
      btn.addEventListener("click", () => speakText(text, speaker));
      meta.appendChild(btn);
    }

    const body = document.createElement("div");
    body.textContent = text;

    row.appendChild(meta);
    row.appendChild(body);
    transcript.appendChild(row);
    transcript.scrollTop = transcript.scrollHeight;
  }

  function renderSparkline(container, history) {
    if (!container) return;
    const pts = history && history.length ? history : [2];
    const w = 260;
    const h = 58;
    const padX = 10;
    const padY = 8;
    const innerW = w - padX * 2;
    const innerH = h - padY * 2;

    const coords = pts.map((v, i) => {
      const x = pts.length === 1 ? w / 2 : padX + (i / (pts.length - 1)) * innerW;
      const y = padY + ((5 - Math.max(1, Math.min(5, v))) / 4) * innerH;
      return [x, y, v];
    });
    const pathD = coords.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const dots = coords
      .map(([x, y, v]) => {
        const col = v >= 4 ? "#4c6b5a" : v <= 1 ? "#a5423d" : "#b9754d";
        return `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="3.4" fill="${col}" />`;
      })
      .join("");

    container.innerHTML = `
      <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" preserveAspectRatio="none">
        <line x1="${padX}" y1="${padY}" x2="${w - padX}" y2="${padY}" stroke="#e1d8c9" stroke-dasharray="3 3"/>
        <line x1="${padX}" y1="${h / 2}" x2="${w - padX}" y2="${h / 2}" stroke="#e1d8c9" stroke-dasharray="3 3"/>
        <line x1="${padX}" y1="${h - padY}" x2="${w - padX}" y2="${h - padY}" stroke="#e1d8c9" stroke-dasharray="3 3"/>
        <path d="${pathD}" fill="none" stroke="#4c6b5a" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        ${dots}
      </svg>
    `;
  }

  function updateHud(hud) {
    if (!hud) return;
    $("hudComfortVal").textContent = `${hud.comfort} / 5`;
    const fill = $("hudComfortFill");
    fill.style.width = `${(hud.comfort / 5) * 100}%`;
    fill.style.background =
      hud.comfort >= 4 ? "#4c6b5a" : hud.comfort === 3 ? "#b9754d" : hud.comfort === 2 ? "#c9872a" : "#a5423d";

    $("hudTrust").textContent = hud.trust_state || "uneasy";
    $("hudWillingness").textContent = hud.willingness || "hesitant";

    const toneEl = $("hudTone");
    const lastTurn = hud.turn_log && hud.turn_log.length ? hud.turn_log[hud.turn_log.length - 1] : null;
    const toneDisplay = lastTurn && lastTurn.distress ? "distress" : hud.last_tone || "neutral";
    toneEl.textContent = toneDisplay;
    toneEl.dataset.tone = toneDisplay;
    $("hudToneReason").textContent = hud.last_tone_reason || "";

    renderSparkline($("hudSparkline"), hud.comfort_history);

    const memList = $("hudMemory");
    memList.innerHTML = "";
    if (!hud.memory_notes || !hud.memory_notes.length) {
      const li = document.createElement("li");
      li.className = "empty-note";
      li.textContent = "Nothing promised or remembered yet.";
      memList.appendChild(li);
    } else {
      hud.memory_notes.forEach((n) => {
        const li = document.createElement("li");
        li.textContent = n;
        memList.appendChild(li);
      });
    }

    const turnsEl = $("hudTurns");
    turnsEl.innerHTML = "";
    if (!hud.turn_log || !hud.turn_log.length) {
      const d = document.createElement("div");
      d.className = "empty-note";
      d.textContent = "Waiting for first student turn.";
      turnsEl.appendChild(d);
    } else {
      [...hud.turn_log].reverse().forEach((t) => {
        const item = document.createElement("div");
        item.className = "turn-item";
        const delta = t.comfort_after - t.comfort_before;
        const deltaStr = t.distress ? "PAUSED" : delta > 0 ? `+${delta}` : `${delta}`;
        item.innerHTML = `<span><strong>T${t.turn}</strong> · ${t.tone}</span><span>${t.comfort_before}→${t.comfort_after} (${deltaStr})</span>`;
        turnsEl.appendChild(item);
      });
    }
  }

  function renderFeedback(feedback) {
    state.sessionActive = false;
    stopListening(false);
    sessionView.classList.add("hidden");
    feedbackView.classList.remove("hidden");
    endBtn.disabled = true;

    $("feedbackOverall").textContent = feedback.overall_summary || "";
    $("feedbackNextTip").textContent = feedback.try_next_time || "";
    state.lastFeedbackSpoken = feedback.spoken_summary || feedback.overall_summary || "";

    const grid = $("feedbackGrid");
    grid.innerHTML = "";
    const sections = [
      ["Communication", feedback.communication],
      ["Consent", feedback.consent],
      ["Dignity", feedback.dignity],
    ];
    sections.forEach(([title, sec]) => {
      if (!sec) return;
      const card = document.createElement("div");
      card.className = "fb-card";
      const score = sec.score || "Developing";
      card.innerHTML = `
        <div class="fb-top">
          <span class="fb-title">${title}</span>
          <span class="score-pill" data-score="${score}">${score}</span>
        </div>
        <p></p>
        ${sec.example_quote ? `<div class="fb-quote"></div>` : ""}
      `;
      card.querySelector("p").textContent = sec.feedback || "";
      if (sec.example_quote) {
        card.querySelector(".fb-quote").textContent = `“${sec.example_quote}”`;
      }
      grid.appendChild(card);
    });

    renderSparkline($("feedbackSparkline"), feedback.comfort_trajectory || [2]);
    speakText(state.lastFeedbackSpoken, "facilitator");
  }

  async function checkHealth() {
    try {
      const r = await fetch("/api/health");
      const data = await r.json();
      const personaLabel = data.margaret_model_available ? data.margaret_model : data.model;
      if (data.ollama_connected && data.model_available) {
        healthDot.className = "brand-dot online";
        welcomeStatus.textContent = `Ready · ${personaLabel} + Whisper (${data.stt_model || "turbo"})`;
      } else if (data.ollama_connected) {
        healthDot.className = "brand-dot";
        welcomeStatus.textContent = `Ollama running, model ${data.model} not found.`;
      } else {
        healthDot.className = "brand-dot offline";
        welcomeStatus.textContent = "Ollama isn't running yet — run ./start.sh";
      }
      $("hudMeta").textContent = `Persona: ${personaLabel} · Evaluator: ${data.model} · STT: Whisper ${data.stt_model || "turbo"}`;
    } catch {
      healthDot.className = "brand-dot offline";
      welcomeStatus.textContent = "Cannot reach server.";
    }
  }

  async function startSession() {
    startBtn.disabled = true;
    try {
      const r = await fetch("/api/session/start", { method: "POST" });
      if (!r.ok) throw new Error("Failed to start session");
      const data = await r.json();

      state.sessionId = data.session_id;
      state.sessionActive = true;
      state.busy = false;
      micBtn.disabled = false;
      transcript.innerHTML = "";
      distressBanner.classList.add("hidden");
      welcomeCard.classList.add("hidden");
      feedbackView.classList.add("hidden");
      sessionView.classList.remove("hidden");
      endBtn.disabled = false;

      updateHud(data.hud);
      addMessage("margaret", data.reply, { replayable: true });
      await speakText(data.reply, "margaret", {
        onAfter: () => {
          if (state.handsFree && state.sessionActive && distressBanner.classList.contains("hidden")) {
            startListening();
          }
        },
      });
    } catch (err) {
      showToast(err.message || "Could not start session");
    } finally {
      startBtn.disabled = false;
    }
  }

  async function sendStudentMessage(text) {
    const clean = text.trim();
    if (!clean || !state.sessionId || state.busy || !state.sessionActive) return;

    stopListening(false);
    stopAllAudio();
    state.busy = true;
    micBtn.disabled = true;
    addMessage("student", clean);
    setPersonaMode("thinking", "Margaret is thinking...");

    try {
      const r = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: state.sessionId, message: clean }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Chat error");

      updateHud(data.hud);

      if (data.event === "ended" && data.feedback) {
        renderFeedback(data.feedback);
        return;
      }

      if (data.event === "distress") {
        distressText.textContent = data.reply;
        distressBanner.classList.remove("hidden");
        addMessage("facilitator", data.reply, { replayable: true });
        state.busy = false;
        micBtn.disabled = false;
        await speakText(data.reply, "facilitator");
        return;
      }

      distressBanner.classList.add("hidden");
      addMessage("margaret", data.reply, { replayable: true });
      // Release busy BEFORE playback so the user can interrupt Margaret anytime with Tap to Speak
      state.busy = false;
      micBtn.disabled = false;
      await speakText(data.reply, "margaret", {
        onAfter: () => {
          if (state.handsFree && state.sessionActive && distressBanner.classList.contains("hidden")) {
            startListening();
          }
        },
      });
    } catch (err) {
      setPersonaMode("idle", "Could not reach Ollama — try again");
      showToast(err.message || "Error sending message", 5000);
    } finally {
      state.busy = false;
      micBtn.disabled = false;
    }
  }

  async function endSession() {
    if (!state.sessionId || state.busy) return;
    stopListening(false);
    stopAllAudio();
    state.busy = true;
    endBtn.disabled = true;
    setPersonaMode("thinking", "Preparing your feedback...");

    try {
      const r = await fetch("/api/session/end", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: state.sessionId }),
      });
      const data = await r.json();
      if (!r.ok) throw new Error(data.detail || "Could not generate feedback");
      updateHud(data.hud);
      renderFeedback(data.feedback);
    } catch (err) {
      showToast(err.message || "Failed to end session", 5000);
      endBtn.disabled = false;
    } finally {
      state.busy = false;
    }
  }

  // ---- Voice Input (MediaRecorder -> local Whisper /api/stt, works in Firefox/Chrome/Brave/Edge/Safari) ----
  function pickAudioMimeType() {
    if (!window.MediaRecorder) return "";
    const candidates = [
      "audio/webm;codecs=opus",
      "audio/webm",
      "audio/ogg;codecs=opus",
      "audio/mp4",
    ];
    return candidates.find((t) => MediaRecorder.isTypeSupported(t)) || "";
  }

  function releaseMediaStream() {
    clearInterval(state.recordTimer);
    state.recordTimer = null;
    if (state.meterRaf) {
      cancelAnimationFrame(state.meterRaf);
      state.meterRaf = null;
    }
    if (state.audioCtx) {
      try {
        state.audioCtx.close();
      } catch {
        // Ignore close errors
      }
      state.audioCtx = null;
    }
    if (micLevelFill) micLevelFill.style.width = "4%";
    if (state.mediaStream) {
      state.mediaStream.getTracks().forEach((t) => t.stop());
      state.mediaStream = null;
    }
  }

  function startMicMeter(stream) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC || !micLevelFill) return;
      const ctx = new AC();
      const src = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      src.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);
      state.audioCtx = ctx;
      const tick = () => {
        if (!state.listening) return;
        analyser.getByteTimeDomainData(data);
        let peak = 0;
        for (let i = 0; i < data.length; i++) {
          const v = Math.abs(data[i] - 128) / 128;
          if (v > peak) peak = v;
        }
        const pct = Math.min(100, Math.max(4, Math.round(peak * 220)));
        micLevelFill.style.width = `${pct}%`;
        state.meterRaf = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      // Ignore meter errors
    }
  }

  function formatElapsed(ms) {
    const s = Math.max(0, Math.floor(ms / 1000));
    const m = Math.floor(s / 60);
    return `${m}:${String(s % 60).padStart(2, "0")}`;
  }

  async function startRecorderListening() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showToast("Microphone requires HTTPS (Tailscale) or localhost.");
      textForm.classList.remove("hidden");
      textInput.focus();
      return;
    }

    stopAllAudio();
    state.startingMic = true;
    micLabel.textContent = "Opening mic...";

    let stream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });
    } catch (err) {
      state.startingMic = false;
      micLabel.textContent = "Tap to Speak";
      const msg =
        err?.name === "NotAllowedError"
          ? "Microphone permission denied — allow mic access in your browser bar."
          : err?.name === "NotFoundError"
          ? "No microphone detected on this device."
          : `Could not access microphone: ${err?.message || err}`;
      showToast(msg, 5500);
      textForm.classList.remove("hidden");
      return;
    }

    state.mediaStream = stream;
    state.audioChunks = [];
    const mimeType = pickAudioMimeType();
    let recorder;
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch (err) {
      state.startingMic = false;
      releaseMediaStream();
      micLabel.textContent = "Tap to Speak";
      showToast(`Recorder error: ${err?.message || err}`);
      return;
    }

    recorder._shouldSend = true;
    recorder.ondataavailable = (e) => {
      if (e.data && e.data.size > 0) state.audioChunks.push(e.data);
    };

    recorder.onstop = async () => {
      const shouldSend = recorder._shouldSend;
      const chunks = state.audioChunks;
      const actualMime = recorder.mimeType || mimeType || "audio/webm";
      state.audioChunks = [];
      state.mediaRecorder = null;
      state.listening = false;
      releaseMediaStream();

      micBtn.classList.remove("recording");
      micLabel.textContent = "Tap to Speak";
      interimBar.classList.add("hidden");

      if (!shouldSend || !chunks.length || !state.sessionActive) {
        if (state.sessionActive && !state.speaking && !state.busy) {
          setPersonaMode("idle", "Your turn — tap Speak or hold Space");
        }
        return;
      }

      const blob = new Blob(chunks, { type: actualMime });
      const ext = actualMime.includes("ogg") ? "ogg" : actualMime.includes("mp4") ? "mp4" : "webm";
      const form = new FormData();
      form.append("audio", blob, `speech.${ext}`);

      state.busy = true;
      micBtn.disabled = true;
      setPersonaMode("thinking", "Transcribing your voice...");

      try {
        const r = await fetch("/api/stt", { method: "POST", body: form });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || "Transcription failed");
        const spoken = (data.text || "").trim();
        state.busy = false;
        micBtn.disabled = false;
        if (!spoken) {
          const tooQuiet = typeof data.mean_db === "number" && data.mean_db < -50;
          setPersonaMode(
            "idle",
            tooQuiet
              ? "Your mic looked silent — check your input device!"
              : "Didn't catch that — try speaking a bit closer"
          );
          showToast(
            tooQuiet
              ? `No sound detected (${data.mean_db.toFixed(0)} dB). Check browser/system mic input.`
              : "Didn't hear any clear speech — try again.",
            5500
          );
          return;
        }
        await sendStudentMessage(spoken);
      } catch (err) {
        state.busy = false;
        micBtn.disabled = false;
        setPersonaMode("idle", "Voice transcription failed — you can retry or type");
        showToast(err.message || "STT error", 5500);
      }
    };

    state.mediaRecorder = recorder;
    state.startingMic = false;
    state.listening = true;
    state.recordStartedAt = Date.now();
    recorder.start(250);
    startMicMeter(stream);

    micBtn.classList.add("recording");
    micLabel.textContent = "Stop & Send";
    interimBar.classList.remove("hidden");
    interimText.textContent = "Recording 0:00 — speak now, then tap Stop & Send";
    setPersonaMode("listening", "Listening to you...");

    state.recordTimer = setInterval(() => {
      interimText.textContent = `Recording ${formatElapsed(Date.now() - state.recordStartedAt)} — tap Stop & Send when done`;
    }, 250);
  }

  function initSpeechMode() {
    if (window.MediaRecorder && navigator.mediaDevices) {
      state.sttMode = "recorder";
      $("dockHint").innerHTML = "Works in every browser (local Whisper). Tap <strong>Tap to Speak</strong> or hold <strong>Space</strong>.";
      return;
    }

    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (SR) {
      state.sttMode = "webspeech";
      const rec = new SR();
      rec.lang = "en-US";
      rec.continuous = true;
      rec.interimResults = true;
      rec.onstart = () => {
        state.listening = true;
        state.finalTranscriptBuffer = "";
        state.interimTranscriptBuffer = "";
        micBtn.classList.add("recording");
        micLabel.textContent = "Stop & Send";
        interimBar.classList.remove("hidden");
        interimText.textContent = "Listening...";
        setPersonaMode("listening", "Listening to you...");
      };
      rec.onresult = (event) => {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const res = event.results[i];
          if (res.isFinal) state.finalTranscriptBuffer += res[0].transcript + " ";
          else interim += res[0].transcript;
        }
        state.interimTranscriptBuffer = interim.trim();
        interimText.textContent = (state.finalTranscriptBuffer + state.interimTranscriptBuffer).trim() || "Listening...";
      };
      rec.onerror = (event) => {
        if (event.error === "aborted") return;
        showToast(`Mic error: ${event.error}. Use Type below if needed.`, 5000);
      };
      rec.onend = () => {
        const captured = (state.finalTranscriptBuffer + " " + state.interimTranscriptBuffer).trim();
        state.finalTranscriptBuffer = "";
        state.interimTranscriptBuffer = "";
        state.listening = false;
        micBtn.classList.remove("recording");
        micLabel.textContent = "Tap to Speak";
        interimBar.classList.add("hidden");
        if (captured && state.sessionActive && !state.busy) sendStudentMessage(captured);
        else if (state.sessionActive && !state.speaking && !state.busy) setPersonaMode("idle", "Your turn — tap Speak or hold Space");
      };
      state.recognition = rec;
      return;
    }

    state.sttMode = "none";
    textForm.classList.remove("hidden");
    typeToggleBtn.setAttribute("aria-expanded", "true");
    $("dockHint").textContent = "Voice recording isn't available in this browser — type below.";
  }

  function startListening() {
    if (state.busy || state.listening || state.startingMic || !state.sessionActive) {
      if (!state.sessionActive) showToast("Click Start Conversation first.");
      return;
    }
    if (state.sttMode === "recorder") {
      startRecorderListening();
    } else if (state.sttMode === "webspeech" && state.recognition) {
      stopAllAudio();
      try {
        state.recognition.start();
      } catch (err) {
        showToast(`Could not start mic: ${err?.message || err}`);
      }
    } else {
      textForm.classList.remove("hidden");
      textInput.focus();
      showToast("Voice input needs HTTPS/localhost with mic support. Use typing below.");
    }
  }

  function stopListening(send = true) {
    if (state.sttMode === "recorder" && state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
      state.mediaRecorder._shouldSend = send;
      try {
        state.mediaRecorder.stop();
      } catch {
        releaseMediaStream();
        state.listening = false;
      }
      return;
    }
    if (state.sttMode === "webspeech" && state.recognition && state.listening) {
      if (!send) {
        state.finalTranscriptBuffer = "";
        state.interimTranscriptBuffer = "";
      }
      try {
        state.recognition.stop();
      } catch {
        state.listening = false;
      }
    }
  }

  // Event Listeners
  startBtn.addEventListener("click", startSession);
  $("restartBtn").addEventListener("click", startSession);
  endBtn.addEventListener("click", endSession);
  distressEndBtn.addEventListener("click", endSession);

  resumeBtn.addEventListener("click", async () => {
    if (!state.sessionId) return;
    await fetch("/api/session/resume", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: state.sessionId }),
    });
    distressBanner.classList.add("hidden");
    setPersonaMode("idle", "Back with Margaret — take your time.");
  });

  micBtn.addEventListener("click", () => {
    if (state.listening) stopListening(true);
    else startListening();
  });

  handsFreeBtn.addEventListener("click", () => {
    state.handsFree = !state.handsFree;
    handsFreeBtn.setAttribute("aria-pressed", String(state.handsFree));
    handsFreeBtn.classList.toggle("active", state.handsFree);
    handsFreeBtn.textContent = `Hands-free: ${state.handsFree ? "On" : "Off"}`;
  });

  typeToggleBtn.addEventListener("click", () => {
    const isHidden = textForm.classList.toggle("hidden");
    typeToggleBtn.setAttribute("aria-expanded", String(!isHidden));
    if (!isHidden) textInput.focus();
  });

  textForm.addEventListener("submit", (e) => {
    e.preventDefault();
    const val = textInput.value.trim();
    if (!val) return;
    textInput.value = "";
    sendStudentMessage(val);
  });

  muteBtn.addEventListener("click", () => {
    state.muted = !state.muted;
    if (state.muted) stopAllAudio();
    muteIcon.textContent = state.muted ? "🔇" : "🔊";
    muteLabel.textContent = state.muted ? "Muted" : "Voice On";
  });

  function setTranscriptOpen(open) {
    state.transcriptOpen = open;
    transcript.classList.toggle("hidden", !open);
    sessionView.classList.toggle("voice-only", !open);
    transcriptToggleBtn.classList.toggle("active", open);
    transcriptToggleBtn.setAttribute("aria-expanded", String(open));
    transcriptToggleLabel.textContent = open ? "Hide Text" : "Show Text";
    if (open) transcript.scrollTop = transcript.scrollHeight;
  }

  transcriptToggleBtn.addEventListener("click", () => setTranscriptOpen(!state.transcriptOpen));

  function setHudOpen(open) {
    state.hudOpen = open;
    observerHud.classList.toggle("hidden", !open);
    hudToggleBtn.classList.toggle("active", open);
    hudToggleBtn.setAttribute("aria-expanded", String(open));
  }

  hudToggleBtn.addEventListener("click", () => setHudOpen(!state.hudOpen));
  hudCloseBtn.addEventListener("click", () => setHudOpen(false));

  $("replayFeedbackBtn").addEventListener("click", () => {
    if (state.lastFeedbackSpoken) speakText(state.lastFeedbackSpoken, "facilitator");
  });

  // Push-to-talk via Spacebar (when not typing in an input)
  window.addEventListener("keydown", (e) => {
    if (e.code !== "Space" || e.repeat) return;
    const tag = document.activeElement?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "BUTTON") return;
    if (!state.sessionActive || state.busy) return;
    e.preventDefault();
    state.spaceHeld = true;
    startListening();
  });

  window.addEventListener("keyup", (e) => {
    if (e.code !== "Space" || !state.spaceHeld) return;
    e.preventDefault();
    state.spaceHeld = false;
    stopListening(true);
  });

  // Init
  initSpeechMode();
  checkHealth();
})();
