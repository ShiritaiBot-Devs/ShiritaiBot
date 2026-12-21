const { ipcRenderer } = require("electron");

const states = {
  listening: ["wave", "正在聆听", "Listening"],
  transcribing: ["think", "正在识别", "Transcribing"],
  idle: ["idle", "我在呢", "Ready"],
  think: ["think", "思考中", "Thinking"],
  chat: ["chat", "回复中", "Replying"],
  search: ["search", "查找资料", "Searching"],
  watch: ["search", "检查监听", "Checking"],
  plan: ["plan", "整理计划", "Planning"],
  build: ["build", "调用工具", "Using tools"],
  laptop: ["laptop", "子代理工作中", "Agent at work"],
  meme: ["meme", "处理表情包", "Stickers"],
  approval: ["plan", "等你审批", "Review needed"],
  waiting_input: ["wave", "等你回复", "Your turn"],
  completed: ["hop", "我在呢", "Ready"],
  failed: ["think", "任务失败", "Task failed"],
};

window.addEventListener("DOMContentLoaded", () => {
  const params = new URLSearchParams(location.search);
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = params.get("css");
  document.head.append(css);
  const chinese = params.get("lang") !== "en";
  document.documentElement.lang = chinese ? "zh-CN" : "en";
  const sprite = document.querySelector("#pet");
  const bubble = sprite.querySelector(".speech");
  const message = bubble.querySelector(".message");
  const composer = document.querySelector("#compose");
  const avatar = sprite.querySelector(".pixel-avatar");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const gestures = ["idle", "wave", "flower", "spin", "meme", "hop", "sleep"];

  let timer, lastGesture;
  function play(clip) {
    clearTimeout(timer);
    if (document.hidden || motion.matches) {
      delete avatar.dataset.clip;
      return;
    }
    avatar.dataset.clip = clip;
    if (sprite.dataset.state === "idle") lastGesture = clip;
  }
  function gesture() {
    if (sprite.dataset.state !== "idle") return;
    const choices = gestures.filter(g => g !== lastGesture);
    play(choices[Math.floor(Math.random() * choices.length)]);
  }
  function playState() {
    play(states[sprite.dataset.state][0]);
  }
  avatar.addEventListener("animationend", () => {
    // Removing the clip restores the neutral frame between one-shot animations.
    delete avatar.dataset.clip;
    if (sprite.dataset.state === "idle") timer = setTimeout(gesture, 8000);
    else if (sprite.dataset.state !== "completed") timer = setTimeout(playState, 4000);
  });
  function finishBubble() {
    const current = composer.hidden ? bubble : composer;
    for (const animation of current.getAnimations({ subtree: true })) animation.finish();
  }
  function motionChanged() {
    if (document.hidden || motion.matches) finishBubble();
    playState();
  }
  document.addEventListener("visibilitychange", motionChanged);
  motion.addEventListener("change", motionChanged);

  function setBubble({ composing = !composer.hidden, preview = bubble.classList.contains("preview"), text }) {
    const current = composer.hidden ? bubble : composer;
    const next = composing ? composer : bubble;
    const wasWide = !composer.hidden || bubble.classList.contains("preview");
    const wide = composing || preview;
    // Streaming updates already have a fixed width. Only measure a mode or compact label change.
    const labelChanged = !wide && text !== undefined && message.textContent !== "" && text !== message.textContent;
    const resize = wide !== wasWide || labelChanged;
    const before = resize && current.querySelector(".frame").getBoundingClientRect();
    if (resize || current !== next) {
      for (const animation of current.getAnimations({ subtree: true })) animation.cancel();
    }
    if (current !== next) {
      current.hidden = true;
      next.hidden = false;
    }
    if (text !== undefined) {
      bubble.classList.toggle("preview", preview);
      message.textContent = text;
    }
    if (resize) animateBubble(next, before, wide);
  }

  // Keep the tail anchored and lay out text at its final width throughout the transition.
  function animateBubble(next, before, wide) {
    const frame = next.querySelector(".frame");
    const after = frame.getBoundingClientRect();
    const collapsed = () => ipcRenderer.send("pet:collapsed");
    if (document.hidden || motion.matches || (before.width === after.width && before.height === after.height)) {
      if (!wide) collapsed();
      return;
    }

    const duration = wide ? 180 : 140;
    const animation = frame.animate({
      left: [`${before.left - after.left}px`, "0px"],
      right: [`${after.right - before.right}px`, "0px"],
      top: [`${before.top - after.top}px`, "0px"],
    }, {
      duration, easing: "cubic-bezier(.2, .8, .25, 1)",
    });
    if (!wide) animation.onfinish = collapsed;
    for (const child of next.children) {
      if (child === frame || child.hidden) continue;
      child.animate([{ opacity: 0 }, { opacity: 1 }], {
        delay: duration * .35, duration: duration * .65, fill: "backwards",
      });
    }
  }

  function display(state, text, unread) {
    if (!Object.hasOwn(states, state)) return;
    if (state !== sprite.dataset.state) {
      sprite.dataset.state = state;
      playState();
    }
    const [, zh, en] = states[state];
    sprite.toggleAttribute("data-unread", Boolean(unread));
    sprite.title = unread
      ? (chinese ? "打开未读会话" : "Open unread chat")
      : (chinese ? "单击提问 · 拖动移动 · 右键菜单" : "Click to ask · Drag to move · Right-click for menu");
    setBubble({ preview: Boolean(text), text: text || (chinese ? zh : en) });
    bubble.title = state === "approval" ? (chinese ? "查看待审批" : "Review approvals") : sprite.title;
    sprite.setAttribute("aria-label", message.textContent + " · " + sprite.title);
  }
  display("idle");
  ipcRenderer.on("pet:clip", (_event, state, text, unread) => display(state, text, unread));
  ipcRenderer.on("pet:play", gesture);
  let offsetX = 0, offsetY = 0;
  ipcRenderer.on("pet:layout", (_event, centerX, top) => {
    finishBubble();
    offsetX = centerX - 74;
    offsetY = top;
    document.body.style.setProperty("--center", centerX + "px");
  });

  const input = composer.querySelector("input");
  const send = composer.querySelector("#send");
  const remove = composer.querySelector("#remove-image");
  const mic = composer.querySelector("#mic");
  const caption = composer.querySelector("#voice-caption");
  const meter = composer.querySelector("#voice-meter");
  const cancelMic = composer.querySelector("#voice-cancel");
  const tr = (zh, en) => chinese ? zh : en;
  const voiceError = tr("语音输入失败", "Voice input failed");
  let voiceStatus = { ready: false };
  let voice;
  let attempt = 0;
  let voiceDraft = false;
  let playback;
  function clearPlayback() {
    if (!playback) return;
    const current = playback;
    playback = undefined;
    current.audio.pause();
    URL.revokeObjectURL(current.url);
  }
  ipcRenderer.on("pet:tts-stop", (_event, id) => {
    if (playback?.id === id) clearPlayback();
  });
  ipcRenderer.on("pet:tts-play", (_event, id, mime, bytes) => {
    clearPlayback();
    const url = URL.createObjectURL(new Blob([bytes], { type: mime }));
    const audio = new Audio(url);
    const current = { id, url, audio };
    playback = current;
    const finished = () => {
      if (playback !== current) return;
      clearPlayback();
      ipcRenderer.send("pet:tts-ended", id);
    };
    audio.onended = audio.onerror = finished;
    void audio.play().catch(finished);
  });
  window.addEventListener("pagehide", clearPlayback, { once: true });
  cancelMic.title = tr("取消录音", "Cancel recording");
  cancelMic.setAttribute("aria-label", cancelMic.title);
  const thumbnail = remove.querySelector("img");
  let imageId;
  const error = composer.querySelector("#error");
  const placeholder = chinese ? "问问ShiritaiBot..." : "Ask ShiritaiBot...";
  input.placeholder = placeholder;
  input.setAttribute("aria-label", input.placeholder);
  send.title = chinese ? "发送" : "Send";
  send.setAttribute("aria-label", send.title);
  remove.title = chinese ? "移除截图" : "Remove screenshot";
  remove.setAttribute("aria-label", remove.title);
  error.textContent = chinese ? "发送失败，请重试" : "Failed. Try again.";

  function updateControls() {
    remove.disabled = input.readOnly;
    send.disabled = input.readOnly || (!input.value.trim() && !imageId);
    error.hidden = true;
    const listening = voice && !voice.stopped;
    mic.hidden = !voiceStatus.ready && !voice;
    mic.disabled = input.readOnly || !!voice?.stopped;
    mic.title = listening ? tr("完成录音", "Finish recording") : tr("语音输入", "Voice input");
    mic.setAttribute("aria-label", mic.title);
    input.hidden = Boolean(voice);
    send.hidden = Boolean(voice);
    caption.hidden = !voice;
    meter.hidden = !listening;
    cancelMic.hidden = !voice;
  }

  function release(run) {
    run.stream?.getTracks().forEach(track => track.stop());
    run.processor?.disconnect();
    run.source?.disconnect();
    if (run.context?.state !== "closed") void run.context?.close().catch(() => {});
  }
  function cancelVoice() {
    attempt++;
    if (!voice) return;
    const run = voice;
    voice = undefined;
    release(run);
    ipcRenderer.send("pet:voice-cancel", run.id);
    delete composer.dataset.voice;
    caption.textContent = "";
    updateControls();
  }
  function showVoice(state, text) {
    composer.dataset.voice = state;
    caption.textContent = text;
    sprite.dataset.state = state;
    playState();
  }
  function stopVoice() {
    const run = voice;
    if (!run || run.stopped) return;
    if (!run.processor) {
      cancelVoice();
      return;
    }
    run.stopped = true;
    if (run.offset) ipcRenderer.send("pet:voice-chunk", run.id, new Uint8Array(run.frame.buffer.slice(0, run.offset * 2)));
    release(run);
    ipcRenderer.send("pet:voice-stop", run.id);
    showVoice("transcribing", tr("正在识别…", "Transcribing…"));
    updateControls();
  }
  async function startVoice(id, status) {
    voiceStatus = status;
    const run = { id, status, frame: new Int16Array(1600), offset: 0, samples: 0, lastSpeech: 0, empty: !input.value.trim() && !imageId, final: new Map() };
    voice = run;
    showVoice("listening", tr("正在打开麦克风…", "Opening microphone…"));
    updateControls();
    try {
      run.stream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      if (voice !== run) return release(run);
      run.context = new AudioContext({ sampleRate: 16000 });
      await run.context.resume();
      if (voice !== run) return release(run);
      run.source = run.context.createMediaStreamSource(run.stream);
      // The isolated file preload captures PCM without loading an executable module into the pet page.
      run.processor = run.context.createScriptProcessor(1024, 1, 1);
      const limit = Math.min(status.max_duration_seconds * 16000, status.max_audio_mb * 524288);
      run.processor.onaudioprocess = ({ inputBuffer }) => {
        if (voice !== run || run.stopped) return;
        let energy = 0;
        const samples = inputBuffer.getChannelData(0);
        for (const sample of samples) {
          if (run.samples >= limit) break;
          const value = Math.max(-1, Math.min(1, sample));
          run.frame[run.offset++] = value * (value < 0 ? 32768 : 32767);
          run.samples++;
          energy += value * value;
          if (run.offset === run.frame.length) {
            ipcRenderer.send("pet:voice-chunk", run.id, new Uint8Array(run.frame.buffer));
            run.offset = 0;
          }
        }
        const rms = Math.sqrt(energy / samples.length);
        meter.style.opacity = String(Math.min(1, .2 + rms * 12));
        if (rms > .018) run.lastSpeech = run.samples;
        if (run.samples >= limit || (run.lastSpeech && status.silence_auto_stop_ms &&
            (run.samples - run.lastSpeech) / 16 >= status.silence_auto_stop_ms)) stopVoice();
      };
      for (const track of run.stream.getTracks()) track.addEventListener("ended", () => {
        if (voice !== run || run.stopped) return;
        cancelVoice();
        error.textContent = voiceError;
        error.hidden = false;
      }, { once: true });
      ipcRenderer.send("pet:voice-start", run.id);
      run.source.connect(run.processor);
      run.processor.connect(run.context.destination);
      showVoice("listening", tr("正在聆听…", "Listening…"));
    } catch {
      if (voice !== run) return;
      cancelVoice();
      error.textContent = tr("无法使用麦克风", "Microphone unavailable");
      error.hidden = false;
    }
  }
  mic.onclick = async () => {
    if (voice) return stopVoice();
    const request = ++attempt;
    const session = await ipcRenderer.invoke("pet:voice-request").catch(() => undefined);
    if (!session) return;
    if (composer.hidden || attempt !== request) {
      ipcRenderer.send("pet:voice-cancel", session.id);
      return;
    }
    void startVoice(session.id, session.status);
  };
  cancelMic.onclick = () => { cancelVoice(); input.focus(); };
  ipcRenderer.on("pet:voice-status", (_event, status) => {
    voiceStatus = status;
    if (!status.ready) cancelVoice();
    updateControls();
  });
  ipcRenderer.on("pet:voice-abort", (_event, id) => {
    if (voice?.id === id) cancelVoice();
  });
  ipcRenderer.on("pet:voice-stop", (_event, id) => {
    if (voice?.id === id) stopVoice();
  });
  ipcRenderer.on("pet:voice-event", (_event, id, event) => {
    const run = voice;
    if (!run || run.id !== id) return;
    if (event.type === "partial" || event.type === "final") {
      if (event.type === "final") run.final.set(event.segment_id, event.text);
      caption.textContent = [...run.final.values(), event.type === "partial" ? event.text : ""].filter(Boolean).join(" ").slice(-120);
    } else if (event.type === "reset") {
      run.final.clear();
      caption.textContent = tr("正在录音…", "Recording…");
    } else if (event.type === "ready" && !run.stopped && event.mode === "batch") {
      caption.textContent = tr("正在录音…", "Recording…");
    } else if (event.type === "done" || event.type === "error") {
      cancelVoice();
      if (event.type === "done" && event.text.trim()) {
        const sendNow = run.status.auto_send && run.empty && !input.value.trim() && !imageId;
        voiceDraft = true;
        input.value = [input.value.trimEnd(), event.text.trim()].filter(Boolean).join(" ").slice(0, 32000);
        updateControls();
        if (sendNow) void submit();
        else if (document.hasFocus()) input.focus();
      } else {
        error.textContent = event.message || (event.type === "done" ? tr("没有识别到语音", "No speech detected") : voiceError);
        error.hidden = false;
      }
    }
  });
  updateControls();
  function setImage(id, png) {
    if (imageId) URL.revokeObjectURL(thumbnail.src);
    imageId = id;
    remove.hidden = !id;
    if (id) thumbnail.src = URL.createObjectURL(new Blob([png], { type: "image/png" }));
    else thumbnail.removeAttribute("src");
    updateControls();
  }
  remove.onclick = () => {
    ipcRenderer.send("pet:remove-image", imageId);
    setImage();
    input.focus();
  };
  function hideComposer() {
    cancelVoice();
    setBubble({ composing: false });
    setImage();
  }
  function closeComposer() {
    if (composer.hidden) return;
    ipcRenderer.send("pet:cancel", imageId);
    hideComposer();
  }
  async function submit() {
    const text = input.value.trim();
    if (input.readOnly || (!text && !imageId)) return;
    const sentImage = imageId;
    input.readOnly = true;
    updateControls();
    const accepted = await ipcRenderer.invoke("pet:submit", text, sentImage, voiceDraft).catch(() => false);
    input.readOnly = false;
    if (accepted) {
      input.value = "";
      voiceDraft = false;
    }
    updateControls();
    if (sentImage !== imageId || composer.hidden) return;
    if (accepted) {
      closeComposer();
    } else {
      error.textContent = tr("发送失败，请重试", "Failed. Try again.");
      error.hidden = false;
      input.focus();
    }
  }
  input.addEventListener("focus", () => { input.placeholder = placeholder; });
  ipcRenderer.on("pet:compose", (_event, id, png, ready, status, voiceId) => {
    cancelVoice();
    voiceStatus = status;
    setImage(id, png);
    setBubble({ composing: true });
    if (voiceId) void startVoice(voiceId, status);
    else if (ready) input.focus();
    else {
      input.blur();
      input.placeholder = chinese ? "点击此处输入问题" : "Click here to type";
    }
  });
  window.addEventListener("focus", () => {
    if (!composer.hidden && !voice) input.focus();
  });
  ipcRenderer.on("pet:cancel", hideComposer);
  window.addEventListener("blur", () => { if (!voice) closeComposer(); });
  input.oninput = updateControls;
  send.onclick = submit;
  window.addEventListener("keydown", event => {
    if (composer.hidden || event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape") {
      if (voice) { cancelVoice(); input.focus(); }
      else closeComposer();
      return;
    }
    if (voice && event.key === "Enter" && event.target !== mic && event.target !== cancelMic) {
      event.preventDefault();
      if (!event.repeat) stopVoice();
      return;
    }
    if (voice && event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
      cancelVoice();
      input.focus();
    }
    if (event.key === "Enter" && event.target === input) {
      event.preventDefault();
      if (!event.repeat) void submit();
    }
  });
  sprite.oncontextmenu = event => {
    event.preventDefault();
    ipcRenderer.send("pet:menu");
  };

  let start, grabX, grabY;
  let dragged = false;
  sprite.onpointerdown = (event) => {
    if (event.button !== 0 || !event.isPrimary) return;
    sprite.setPointerCapture(event.pointerId);
    start = event;
    // Anchor the drag in the compact window even if a reply expands mid-drag.
    grabX = event.clientX - offsetX;
    grabY = event.clientY - offsetY;
    dragged = false;
  };
  sprite.onpointermove = (event) => {
    if (event.pointerId !== start?.pointerId) return;
    const dx = event.screenX - start.screenX;
    const dy = event.screenY - start.screenY;
    if (!dragged && Math.hypot(dx, dy) < 4) return;
    dragged = true;
    ipcRenderer.send("pet:move", Math.round(event.screenX - grabX), Math.round(event.screenY - grabY));
  };
  sprite.onlostpointercapture = () => {
    start = undefined;
    if (dragged) ipcRenderer.send("pet:drop");
  };
  sprite.onclick = (event) => {
    if (dragged && event.detail !== 0) return;
    const review = sprite.dataset.state === "approval" && event.detail !== 0 &&
      bubble.contains(document.elementFromPoint(event.clientX, event.clientY));
    ipcRenderer.send(review ? "pet:review" : "pet:chat");
  };
});
