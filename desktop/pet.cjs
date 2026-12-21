const { app, BrowserWindow, ipcMain, Menu, screen } = require("electron");
const { randomUUID } = require("node:crypto");
const { join } = require("node:path");
const { pathToFileURL } = require("node:url");
const createPetVoice = require("./pet-voice.cjs");
const createPetSpeech = require("./pet-speech.cjs");
const windowsFocus = process.platform === "win32" ? require("./pet-focus.cjs") : null;

// Reserve the full bubble from the start. The saved point still anchors the 148 x 150 pet.
const width = 300, height = 180;
const petWidth = 148, petHeight = 150;
const top = height - petHeight;
const clips = new Set(["idle", "chat", "think", "build", "laptop", "plan", "search", "meme", "watch", "approval"]);

function position(point) {
  const display = point ? screen.getDisplayNearestPoint(point) : screen.getPrimaryDisplay();
  const area = display.workArea;
  const right = area.x + area.width - petWidth;
  const bottom = area.y + area.height - petHeight;
  return {
    x: Math.max(area.x, Math.min(point?.x ?? right - 32, right)),
    y: Math.max(area.y + top, Math.min(point?.y ?? bottom - 32, bottom)),
  };
}

module.exports = function createPet({ assets, tr, open, submit, connection, savePosition, updateTray }) {
  let pet, timeout, focusRetry;
  let anchor, offset, expanded = false, composing = false;
  let screenshot, pending, submitting = false;
  let voiceStatus = { ready: false };
  let voiceWake = false;
  let voiceId, heldVoice;
  const voice = createPetVoice(connection, (id, event) => {
    pet?.webContents.send("pet:voice-event", id, event);
    if (["done", "error"].includes(event.type) && voiceId === id) voiceId = undefined;
  });
  let clip = "idle";
  let result, resultTimer;
  const speech = createPetSpeech(connection, (...args) => pet?.webContents.send(...args));
  const unread = new Set();
  const url = pathToFileURL(join(__dirname, "pet.html"));
  url.searchParams.set("css", pathToFileURL(join(assets, "avatar", "avatar.css")).href);
  url.searchParams.set("lang", tr("zh-CN", "en"));

  function valid(event) {
    return pet && event.sender === pet.webContents && event.senderFrame === event.sender.mainFrame
      && event.senderFrame.url === url.href;
  }
  function setScreenshot(png) {
    if (!png && !screenshot) return;
    screenshot = png && { id: randomUUID(), png };
    pending = undefined;
  }
  function compose(png, useVoice = voiceStatus.ready && voiceStatus.pet_default_voice, held = false) {
    if (!pet) return;
    if (useVoice && voiceId && !png) {
      pet.webContents.send("pet:voice-stop", voiceId);
      return;
    }
    voice.close();
    voiceId = undefined;
    voiceWake = useVoice;
    if (useVoice) speech.stop();
    clearTimeout(focusRetry);
    const view = pet;
    const previous = windowsFocus?.foreground();
    const hidden = !view.isVisible();
    if (png) setScreenshot(png);
    composing = true;
    render();
    // Finish any native focus transitions before opening the bubble. A transient
    // blur while switching input queues would otherwise immediately dismiss it.
    if (hidden) view.showInactive();
    if (useVoice) {
      if (!view.webContents.isLoadingMainFrame()) {
        voiceId = randomUUID();
        if (held) heldVoice = voiceId;
        view.webContents.send("pet:compose", screenshot?.id, screenshot?.png, false,
          held ? { ...voiceStatus, silence_auto_stop_ms: 0, auto_send: true } : voiceStatus, voiceId);
      }
      if (hidden) updateTray();
      return;
    }
    if (process.platform === "darwin") app.focus({ steal: true });
    function openInput() {
      if (view !== pet || !composing || !view.isVisible()) return;
      const ready = !windowsFocus || windowsFocus.activatePet(view, previous);
      view.webContents.send("pet:compose", screenshot?.id, screenshot?.png, ready, voiceStatus);
      if (ready) {
        if (!windowsFocus) view.focus();
        view.webContents.focus();
      }
      return ready;
    }
    if (openInput() === false) focusRetry = setTimeout(openInput, 60);
    if (hidden) updateTray();
  }
  function cancel() {
    if (!composing) return;
    clearTimeout(focusRetry);
    composing = false;
    voice.close();
    voiceId = undefined;
    setScreenshot();
    pet.webContents.send("pet:cancel");
    render();
  }
  function activate() {
    const session = [...unread].at(-1);
    if (!session) return compose();
    cancel();
    open("chat", session);
  }
  ipcMain.handle("pet:voice-request", event => {
    if (!valid(event) || !composing || !voiceStatus.ready || voiceId) return;
    speech.stop();
    voiceId = randomUUID();
    return { id: voiceId, status: voiceStatus };
  });
  ipcMain.on("pet:voice-start", (event, id) => {
    if (valid(event) && composing && voiceStatus.ready && voiceId === id && !voice.active()) {
      const limit = Math.min(voiceStatus.max_duration_seconds * 32000, voiceStatus.max_audio_mb * 1024 ** 2);
      void voice.start(id, tr("zh-CN", "en"), limit);
    }
  });
  ipcMain.on("pet:voice-chunk", (event, id, frame) => {
    if (valid(event) && voiceId === id) voice.chunk(id, frame);
  });
  ipcMain.on("pet:voice-stop", (event, id) => {
    if (valid(event) && voiceId === id) voice.stop(id);
  });
  ipcMain.on("pet:voice-cancel", (event, id) => {
    if (valid(event) && voiceId === id) {
      voice.close();
      voiceId = undefined;
    }
  });
  ipcMain.on("pet:chat", event => { if (valid(event)) activate(); });
  // A new capture can arrive while the previous bubble's IPC is still in transit.
  ipcMain.on("pet:cancel", (event, imageId) => {
    if (valid(event) && imageId === screenshot?.id) cancel();
  });
  ipcMain.on("pet:remove-image", (event, imageId) => {
    if (valid(event) && imageId === screenshot?.id) setScreenshot();
  });
  ipcMain.on("pet:tts-ended", (event, id) => {
    if (valid(event)) speech.played(id);
  });
  ipcMain.handle("pet:submit", async (event, text, imageId, fromVoice) => {
    if (!valid(event) || !composing || submitting || imageId !== screenshot?.id ||
        typeof text !== "string" || (!text.trim() && !screenshot) || text.length > 32000) return false;
    // An acknowledgement may be lost after the inbox has already accepted a message.
    if (pending?.text !== text) {
      pending = { text, id: randomUUID(), attachment: screenshot && { png: screenshot.png } };
    }
    const session = "web:" + pending.id;
    submitting = true;
    speech.begin(session, fromVoice === true);
    try {
      if (!await submit(text, pending.id, pending.attachment)) {
        speech.cancel(session);
        return false;
      }
      pending = undefined;
      return true;
    } catch {
      speech.cancel(session);
      return false;
    } finally {
      submitting = false;
    }
  });
  ipcMain.on("pet:review", event => {
    if (valid(event) && clip === "approval") open("approvals");
  });
  ipcMain.on("pet:menu", event => {
    if (!valid(event)) return;
    Menu.buildFromTemplate([
      ...(voiceStatus.ready ? [{ label: tr("语音提问", "Voice ask"), click: () => compose(undefined, true) }] : []),
      { label: tr("文字提问", "Type message"), click: () => compose(undefined, false) },
      { label: tr("打开工作台", "Open workspace"), click: () => open() },
      { label: tr("查看待审批", "Review approvals"), click: () => open("approvals") },
      { type: "separator" },
      { label: tr("逗一逗", "Play"), enabled: clip === "idle" && !result,
        click: () => pet?.webContents.send("pet:play") },
      { label: tr("暂时隐藏桌宠", "Hide desktop pet"), click: () => {
        cancel();
        pet?.hide();
        updateTray();
      } },
    ]).popup({ window: pet });
  });
  function shape() {
    if (process.platform === "darwin") return;
    const regions = [{ x: offset, y: top, width: petWidth, height: petHeight }];
    if (expanded) regions.push({ x: 0, y: 0, width, height: 76 });
    pet.setShape(regions);
  }

  function needsWideBubble() {
    return composing || (clip !== "approval" && Boolean(result?.text));
  }

  // setShape clips painting too. Keep the wide region until the renderer has folded the bubble.
  ipcMain.on("pet:collapsed", event => {
    if (!valid(event) || !expanded || needsWideBubble()) return;
    expanded = false;
    shape();
  });

  function move(point) {
    anchor = point;
    const area = screen.getDisplayNearestPoint(point).workArea;
    const left = Math.max(area.x, Math.min(point.x - (width - petWidth) / 2, area.x + area.width - width));
    const dx = Math.max(0, Math.min(point.x - left, width - petWidth));
    // setPosition can accumulate rounding errors on Windows at fractional display scales.
    pet.setBounds({ x: point.x - dx, y: point.y - top, width, height }, false);
    if (dx !== offset) {
      offset = dx;
      shape();
      pet.webContents.send("pet:layout", petWidth / 2 + offset, top);
    }
  }
  ipcMain.on("pet:move", (event, x, y) => {
    if (!valid(event) || !Number.isInteger(x) || !Number.isInteger(y)) return;
    move({ x, y });
  });
  function fit() {
    if (!pet) return;
    move(position(anchor));
    return anchor;
  }
  ipcMain.on("pet:drop", event => {
    if (valid(event)) savePosition(fit());
  });
  screen.on("display-removed", fit);
  screen.on("display-metrics-changed", fit);

  function render() {
    if (!pet) return;
    const preview = clip === "approval" ? undefined : result;
    if (!expanded && needsWideBubble()) {
      expanded = true;
      shape();
    }
    pet.webContents.send("pet:clip", preview?.state ?? clip, preview?.text, unread.size > 0);
  }

  function output({ session, id, text }) {
    if (!pet || (!text && id !== result?.id)) return;
    clearTimeout(resultTimer);
    result = text ? { state: "chat", session, id, text } : undefined;
    render();
  }

  function finish({ taskFinished: state, session, id, text }, viewed) {
    if (!pet) return;
    if (state === "failed" || !["completed", "waiting_input"].includes(state))
      speech.cancel(session);
    if (!["completed", "failed", "waiting_input"].includes(state)) {
      if (id === result?.id) output({ session, id, text: "" });
      return;
    }
    if (session && session !== viewed) {
      unread.delete(session);
      unread.add(session);
    }
    clearTimeout(resultTimer);
    result = { state, session, id, text };
    resultTimer = setTimeout(() => {
      result = undefined;
      render();
    }, text ? 8000 : 4500);
    render();
  }

  function read(session) {
    if (!unread.delete(session)) return;
    if (result?.session === session && result.state !== "chat") {
      clearTimeout(resultTimer);
      result = undefined;
    }
    render();
  }

  function resetActivity() {
    clearTimeout(timeout);
    clearTimeout(resultTimer);
    clip = "idle";
    result = undefined;
    render();
  }

  function animate(next) {
    clearTimeout(timeout);
    if (!clips.has(next)) next = "idle";
    if (next !== "idle") timeout = setTimeout(() => animate("idle"), 5000);
    if (clip === next) return;
    clip = next;
    render();
  }

  function configure({ petEnabled, petPosition }) {
    if (!petEnabled) {
      clearTimeout(focusRetry);
      composing = false;
      voice.close();
      voiceId = undefined;
      screenshot = undefined;
      pending = undefined;
      unread.clear();
      speech.stop();
      resetActivity();
      pet?.destroy();
      return;
    }
    if (pet) return;
    anchor = position(petPosition);
    const view = new BrowserWindow({
      ...anchor, width, height, show: false, transparent: true,
      minWidth: width, maxWidth: width, minHeight: height, maxHeight: height,
      frame: false, alwaysOnTop: true, skipTaskbar: true, resizable: false,
      maximizable: false, fullscreenable: false, hasShadow: false, acceptFirstMouse: true,
      webPreferences: {
        preload: join(__dirname, "pet-preload.cjs"),
        contextIsolation: true, nodeIntegration: false, sandbox: true, autoplayPolicy: "no-user-gesture-required",
      },
    });
    pet = view;
    expanded = false;
    offset = undefined;
    fit();
    view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    view.webContents.on("will-navigate", event => event.preventDefault());
    view.on("close", event => {
      event.preventDefault();
      cancel();
      view.hide();
      updateTray();
    });
    view.once("closed", () => { pet = undefined; });
    view.webContents.on("did-finish-load", () => {
      if (view !== pet) return;
      view.webContents.send("pet:layout", petWidth / 2 + offset, top);
      render();
      if (composing) compose(undefined, voiceWake && voiceStatus.ready);
      else view.showInactive();
      updateTray();
    });
    void view.loadURL(url.href).catch(console.error);
  }

  return {
    configure, compose, animate, output, finish, read, resetActivity,
    speechStatus: speech.status, speak: speech.update,
    openVoice() {
      if (voiceStatus.ready) compose(undefined, true);
    },
    holdVoice() {
      if (!voiceId && voiceStatus.ready && pet && !pet.webContents.isLoadingMainFrame())
        compose(undefined, true, true);
    },
    releaseVoice(cancelled) {
      if (heldVoice && voiceId === heldVoice) {
        pet?.webContents.send(cancelled ? "pet:voice-abort" : "pet:voice-stop", heldVoice);
      }
      heldVoice = undefined;
    },
    voiceStatus(status) {
      voiceStatus = status;
      pet?.webContents.send("pet:voice-status", status);
    },
    allowsMicrophone(contents, requestingUrl) {
      if (!voiceId || !voiceStatus.ready || !pet || contents !== pet.webContents || contents.getURL() !== url.href)
        return false;
      try {
        const request = new URL(requestingUrl);
        return request.protocol === "file:" && request.host === url.host && request.pathname === url.pathname;
      } catch {
        return false;
      }
    },
    visible: () => pet?.isVisible(),
    toggle() {
      cancel();
      if (pet?.isVisible()) pet.hide();
      else pet?.showInactive();
      updateTray();
    },
  };
};
