const { BrowserWindow, globalShortcut, ipcMain, screen } = require("electron");
const { join } = require("node:path");
const { pathToFileURL } = require("node:url");

// One 22 x 18 sprite cell at 6x scale.
const width = 132, height = 108;
const clips = new Set(["idle", "chat", "think", "build", "laptop", "plan", "search", "meme"]);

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

module.exports = function createPet({ assets, title, newChat, savePosition, updateTray }) {
  let pet, shortcut, timeout;
  let clip = "idle";
  const url = pathToFileURL(join(__dirname, "pet.html"));
  url.searchParams.set("css", pathToFileURL(join(assets, "avatar", "avatar.css")).href);
  url.searchParams.set("title", title);

  function valid(event) {
    return pet && event.sender === pet.webContents && event.senderFrame === event.sender.mainFrame
      && event.senderFrame.url === url.href;
  }
  ipcMain.on("pet:chat", event => { if (valid(event)) newChat(); });
  ipcMain.on("pet:move", (event, x, y) => {
    if (!valid(event) || !Number.isInteger(x) || !Number.isInteger(y)) return;
    pet.setPosition(x, y, false);
  });
  function fit() {
    if (!pet) return;
    const { x, y } = position(pet.getBounds());
    pet.setPosition(x, y, false);
    return { x, y };
  }
  ipcMain.on("pet:drop", event => {
    if (valid(event)) savePosition(fit());
  });
  screen.on("display-removed", fit);
  screen.on("display-metrics-changed", fit);

  function animate(next) {
    clearTimeout(timeout);
    if (!clips.has(next)) next = "idle";
    if (next !== "idle") timeout = setTimeout(() => animate("idle"), 5000);
    if (clip === next) return;
    clip = next;
    pet?.webContents.send("pet:clip", clip);
  }

  function configure({ petEnabled, petPosition, petShortcut }) {
    const desired = petEnabled && petShortcut;
    if (shortcut && shortcut !== desired) {
      globalShortcut.unregister(shortcut);
      shortcut = undefined;
    }
    if (desired && !shortcut && globalShortcut.register(desired, newChat)) shortcut = desired;
    if (!petEnabled) {
      animate("idle");
      pet?.destroy();
      return;
    }
    if (pet) return;
    const view = new BrowserWindow({
      ...position(petPosition), width, height, show: false, transparent: true,
      frame: false, alwaysOnTop: true, skipTaskbar: true, resizable: false,
      fullscreenable: false, hasShadow: false, acceptFirstMouse: true,
      webPreferences: {
        preload: join(__dirname, "pet-preload.cjs"),
        contextIsolation: true, nodeIntegration: false, sandbox: true,
      },
    });
    pet = view;
    view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
    view.webContents.on("will-navigate", event => event.preventDefault());
    view.on("close", event => {
      event.preventDefault();
      view.hide();
      updateTray();
    });
    view.once("closed", () => { pet = undefined; });
    view.webContents.on("did-finish-load", () => {
      view.webContents.send("pet:clip", clip);
      view.showInactive();
      updateTray();
    });
    void view.loadURL(url.href).catch(console.error);
  }

  return {
    configure, animate,
    shortcutActive: () => Boolean(shortcut),
    visible: () => pet?.isVisible(),
    toggle() {
      if (pet?.isVisible()) pet.hide();
      else pet?.showInactive();
      updateTray();
    },
  };
};
