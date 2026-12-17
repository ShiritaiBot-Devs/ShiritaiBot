const { BrowserWindow, globalShortcut, ipcMain, Menu, screen } = require("electron");
const { randomUUID } = require("node:crypto");
const { join } = require("node:path");
const { pathToFileURL } = require("node:url");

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

module.exports = function createPet({ assets, tr, open, submit, savePosition, updateTray }) {
  let pet, shortcut, timeout;
  let anchor, offset, expanded = false, composing = false;
  let pending, submitting = false;
  let clip = "idle";
  let result, resultTimer;
  const unread = new Set();
  const url = pathToFileURL(join(__dirname, "pet.html"));
  url.searchParams.set("css", pathToFileURL(join(assets, "avatar", "avatar.css")).href);
  url.searchParams.set("lang", tr("zh-CN", "en"));

  function valid(event) {
    return pet && event.sender === pet.webContents && event.senderFrame === event.sender.mainFrame
      && event.senderFrame.url === url.href;
  }
  function compose() {
    if (!pet) return;
    composing = true;
    render();
    if (!pet.isVisible()) {
      pet.show();
      updateTray();
    }
    if (!pet.isFocused()) pet.focus();
    pet.webContents.send("pet:compose");
  }
  function cancel() {
    if (!composing) return;
    composing = false;
    pet.webContents.send("pet:cancel");
    render();
  }
  function activate() {
    const session = [...unread].at(-1);
    if (!session) return compose();
    cancel();
    open("chat", session);
  }
  ipcMain.on("pet:chat", event => { if (valid(event)) activate(); });
  ipcMain.on("pet:cancel", event => { if (valid(event)) cancel(); });
  ipcMain.handle("pet:submit", async (event, text) => {
    if (!valid(event) || !composing || submitting || typeof text !== "string" ||
        !text.trim() || text.length > 32000) return false;
    // An acknowledgement may be lost after the inbox has already accepted a message.
    if (pending?.text !== text) pending = { text, id: randomUUID() };
    submitting = true;
    try {
      if (!await submit(text, pending.id)) return false;
      pending = undefined;
      return true;
    } catch {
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
      { label: tr("新对话", "New chat"), click: compose },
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

  function configure({ petEnabled, petPosition, petShortcut }) {
    const desired = petEnabled && petShortcut;
    if (shortcut && shortcut !== desired) {
      globalShortcut.unregister(shortcut);
      shortcut = undefined;
    }
    if (desired && !shortcut && globalShortcut.register(desired, activate)) shortcut = desired;
    if (!petEnabled) {
      composing = false;
      pending = undefined;
      unread.clear();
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
        contextIsolation: true, nodeIntegration: false, sandbox: true,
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
      if (composing) compose();
      else view.showInactive();
      updateTray();
    });
    void view.loadURL(url.href).catch(console.error);
  }

  return {
    configure, animate, output, finish, read, resetActivity,
    shortcutActive: () => Boolean(shortcut),
    visible: () => pet?.isVisible(),
    toggle() {
      cancel();
      if (pet?.isVisible()) pet.hide();
      else pet?.showInactive();
      updateTray();
    },
  };
};
