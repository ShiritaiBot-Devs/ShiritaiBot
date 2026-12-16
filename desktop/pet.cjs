const { BrowserWindow, globalShortcut, ipcMain, Menu, screen } = require("electron");
const { join } = require("node:path");
const { pathToFileURL } = require("node:url");

// One 22 x 18 sprite cell at 6x scale with space for a status bubble.
const width = 148, height = 150;
const clips = new Set(["idle", "chat", "think", "build", "laptop", "plan", "search", "meme", "watch", "approval"]);

function position(point) {
  const display = point ? screen.getDisplayNearestPoint(point) : screen.getPrimaryDisplay();
  const area = display.workArea;
  const right = area.x + area.width - width;
  const bottom = area.y + area.height - height;
  return {
    x: Math.max(area.x, Math.min(point?.x ?? right - 32, right)),
    y: Math.max(area.y, Math.min(point?.y ?? bottom - 32, bottom)),
  };
}

module.exports = function createPet({ assets, tr, open, savePosition, updateTray }) {
  let pet, shortcut, timeout;
  let clip = "idle";
  let result, resultTimer;
  const newChat = () => open("chat");
  const url = pathToFileURL(join(__dirname, "pet.html"));
  url.searchParams.set("css", pathToFileURL(join(assets, "avatar", "avatar.css")).href);
  url.searchParams.set("lang", tr("zh-CN", "en"));

  function valid(event) {
    return pet && event.sender === pet.webContents && event.senderFrame === event.sender.mainFrame
      && event.senderFrame.url === url.href;
  }
  ipcMain.on("pet:chat", event => { if (valid(event)) newChat(); });
  ipcMain.on("pet:review", event => {
    if (valid(event) && clip === "approval") open("approvals");
  });
  ipcMain.on("pet:menu", event => {
    if (!valid(event)) return;
    Menu.buildFromTemplate([
      { label: tr("新对话", "New chat"), click: newChat },
      { label: tr("打开工作台", "Open workspace"), click: () => open() },
      { label: tr("查看待审批", "Review approvals"), click: () => open("approvals") },
      { type: "separator" },
      { label: tr("逗一逗", "Play"), enabled: clip === "idle" && !result,
        click: () => pet?.webContents.send("pet:play") },
      { label: tr("暂时隐藏桌宠", "Hide desktop pet"), click: () => {
        pet?.hide();
        updateTray();
      } },
    ]).popup({ window: pet });
  });
  function move(x, y) {
    // setPosition can accumulate rounding errors on Windows at fractional display scales.
    pet.setBounds({ x, y, width, height }, false);
  }
  ipcMain.on("pet:move", (event, x, y) => {
    if (!valid(event) || !Number.isInteger(x) || !Number.isInteger(y)) return;
    move(x, y);
  });
  function fit() {
    if (!pet) return;
    const { x, y } = position(pet.getBounds());
    move(x, y);
    return { x, y };
  }
  ipcMain.on("pet:drop", event => {
    if (valid(event)) savePosition(fit());
  });
  screen.on("display-removed", fit);
  screen.on("display-metrics-changed", fit);

  // Only surface a recent Web Chat result when no other activity needs attention.
  function render() {
    pet?.webContents.send("pet:clip", clip === "idle" && result ? result : clip);
  }

  function finish(state) {
    if (!pet || !["completed", "failed", "waiting_input"].includes(state)) return;
    clearTimeout(resultTimer);
    result = state;
    resultTimer = setTimeout(() => {
      result = undefined;
      render();
    }, 4500);
    render();
  }

  function animate(next) {
    clearTimeout(timeout);
    if (!clips.has(next)) next = "idle";
    if (next !== "idle") timeout = setTimeout(() => animate("idle"), 5000);
    if (clip === next) return;
    clip = next;
    if (clip !== "idle") {
      clearTimeout(resultTimer);
      result = undefined;
    }
    render();
  }

  function configure({ petEnabled, petPosition, petShortcut }) {
    const desired = petEnabled && petShortcut;
    if (shortcut && shortcut !== desired) {
      globalShortcut.unregister(shortcut);
      shortcut = undefined;
    }
    if (desired && !shortcut && globalShortcut.register(desired, newChat)) shortcut = desired;
    if (!petEnabled) {
      clearTimeout(resultTimer);
      result = undefined;
      animate("idle");
      pet?.destroy();
      return;
    }
    if (pet) return;
    const view = new BrowserWindow({
      ...position(petPosition), width, height, show: false, transparent: true,
      minWidth: width, maxWidth: width, minHeight: height, maxHeight: height,
      frame: false, alwaysOnTop: true, skipTaskbar: true, resizable: false,
      maximizable: false, fullscreenable: false, hasShadow: false, acceptFirstMouse: true,
      webPreferences: {
        preload: join(__dirname, "pet-preload.cjs"),
        contextIsolation: true, nodeIntegration: false, sandbox: true,
      },
    });
    pet = view;
    fit();
    view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    view.webContents.on("will-navigate", event => event.preventDefault());
    view.on("close", event => {
      event.preventDefault();
      view.hide();
      updateTray();
    });
    view.once("closed", () => { pet = undefined; });
    view.webContents.on("did-finish-load", () => {
      if (view !== pet) return;
      render();
      view.showInactive();
      updateTray();
    });
    void view.loadURL(url.href).catch(console.error);
  }

  return {
    configure, animate, finish,
    shortcutActive: () => Boolean(shortcut),
    visible: () => pet?.isVisible(),
    toggle() {
      if (pet?.isVisible()) pet.hide();
      else pet?.showInactive();
      updateTray();
    },
  };
};
