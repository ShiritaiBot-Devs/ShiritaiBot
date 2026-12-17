const { contextBridge, ipcRenderer } = require("electron");

ipcRenderer.on("desktop:inactive-traffic-lights", (_event, appearance) => {
  const root = document.documentElement;
  if (appearance === "native") root?.removeAttribute("data-inactive-traffic-lights");
  else root?.setAttribute("data-inactive-traffic-lights", appearance);
});

contextBridge.exposeInMainWorld("shiritaiDesktop", {
  platform: process.platform,
  nativeCaption: process.platform === "win32",
  action: (name) => ipcRenderer.send("desktop:action", name),
  updateState: () => ipcRenderer.invoke("desktop:update-state"),
  checkUpdate: () => ipcRenderer.invoke("desktop:check-update"),
  installUpdate: () => ipcRenderer.invoke("desktop:install-update"),
  onUpdateState: (listener) => {
    const receive = (_event, state) => listener(state);
    ipcRenderer.on("desktop:update-state", receive);
    return () => ipcRenderer.removeListener("desktop:update-state", receive);
  },
  preferences: () => ipcRenderer.invoke("desktop:preferences"),
  recordShortcut: active => ipcRenderer.send("desktop:record-shortcut", active),
  onShortcutStatus: listener => {
    const receive = () => listener();
    ipcRenderer.on("desktop:shortcut-status", receive);
    return () => ipcRenderer.removeListener("desktop:shortcut-status", receive);
  },
  savePreference: (key, value) => ipcRenderer.invoke("desktop:save-preferences", key, value),
  selectFolder: (current) => ipcRenderer.invoke("desktop:folder", "workspace", current),
  selectDataFolder: (current) => ipcRenderer.invoke("desktop:folder", "data", current),
  copyText: (text) => ipcRenderer.invoke("desktop:copy-text", text),
  petSession: (session) => ipcRenderer.send("desktop:pet-session", session),
  forgetPetSession: (session) => ipcRenderer.send("desktop:pet-forget", session),
  onPetAction: (listener) => {
    const receive = (_event, action, session) => listener(action, session);
    ipcRenderer.on("desktop:pet-action", receive);
    return () => ipcRenderer.removeListener("desktop:pet-action", receive);
  },
  onStartupProgress: (listener) => {
    ipcRenderer.on("desktop:startup-progress", (_event, stage, indexHost) => listener(stage, indexHost));
  },
  onMaximized: (listener) => {
    const receive = (_event, maximized) => listener(maximized);
    ipcRenderer.on("desktop:maximized", receive);
    return () => ipcRenderer.removeListener("desktop:maximized", receive);
  },
});
