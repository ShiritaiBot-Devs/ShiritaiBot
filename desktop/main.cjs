const { app, BrowserWindow, clipboard, dialog, globalShortcut, ipcMain, Menu, nativeImage, nativeTheme, net, Notification, screen, shell, systemPreferences, Tray } = require("electron");
const { execFile, spawn } = require("node:child_process");
const { constants, existsSync, mkdirSync } = require("node:fs");
const { access, mkdir, readFile, readdir } = require("node:fs/promises");
const { promisify } = require("node:util");
const { createConnection } = require("node:net");
const { delimiter, dirname, join } = require("node:path");
const { pathToFileURL } = require("node:url");
const { createInterface } = require("node:readline");
const { setTimeout: delay } = require("node:timers/promises");
const { closeBehaviors, dataFolder, isValidAppearance, loadPreferences, writePreferences } = require("./preferences.cjs");
const { createShortcuts, globalDefaults, validShortcuts } = require("./shortcuts.cjs");
const createCapture = require("./capture.cjs");
const submitPetChat = require("./pet-submit.cjs");
const createPet = require("./pet.cjs");
const { createUpdater, launchWindowsInstaller } = require("./updates.cjs");
const createCopyTextHandler = require("./copy-text.cjs");

const mac = process.platform === "darwin";
const windows = process.platform === "win32";
const trafficLightPosition = { x: 18, y: 14 };
const dev = !app.isPackaged && app.commandLine.hasSwitch("desktop-dev");
const root = dirname(__dirname);
const runtime = join(app.isPackaged ? process.resourcesPath : join(__dirname, "build"), "runtime");
const macBundle = mac ? dirname(dirname(process.resourcesPath)) : undefined;
const bootstrap = join(dev ? __dirname : runtime, "backend.py");
const startup = join(__dirname, "startup.html");
const icon = dev ? join(root, "web", "public", "icon.png") : app.isPackaged
  ? join(process.resourcesPath, "icon.png")
  : join(__dirname, "build", "icons", "icon.png");
const startupUrl = pathToFileURL(startup);
startupUrl.searchParams.set("icon", pathToFileURL(icon).href);
const startupAssets = dev
  ? join(root, "web", "public")
  : join(runtime, "core", "web", "dist");
startupUrl.searchParams.set("brand", pathToFileURL(join(startupAssets, "brand.css")).href);
const downloads = "https://shiritaibot.dev/download";
const chinese = () => app.getLocale().startsWith("zh");
let window;
let child;
let origin;
let port = 0;
let quitting = false;
let stopped = false;
let finishUpdate;
let preferences;
let activeDirectory;
let tray;
let pet;
let currentChat = "";
let server;
let asking = false;
let saving = Promise.resolve();
let devWeb;
let restartBackend = () => {};
let exitCode = 0;
let startupStage = "checking";
let startupIndexHost;
const tr = (zh, en) => chinese() ? zh : en;

function showStartupStage(stage, indexHost) {
  startupStage = stage;
  startupIndexHost = indexHost;
  if (window && !window.isDestroyed() && window.webContents.getURL() === startupUrl.href) {
    window.webContents.send("desktop:startup-progress", stage, indexHost);
  }
}

if (dev) {
  const profile = join(root, ".local", "desktop-dev");
  mkdirSync(profile, { recursive: true });
  app.setPath("userData", profile);
  const endpoint = process.env.SHIRITAI_DESKTOP_DEV_SOCKET;
  if (endpoint) {
    const launcher = createConnection(endpoint);
    launcher.once("close", () => app.quit());
    launcher.once("error", (error) => console.error(error.message));
  }
}

function savePreferences(patch) {
  const update = saving.then(async () => {
    const next = { ...preferences, ...patch };
    await writePreferences(app.getPath("userData"), next);
    preferences = next;
    if (window && !window.isDestroyed()) updateWindowColors();
  });
  saving = update.catch(console.error);
  return update;
}

function showWindow() {
  if (window.isMinimized()) window.restore();
  window.show();
  window.focus();
}

function viewedChat() {
  return window.isVisible() && !window.isMinimized() && window.isFocused() ? currentChat : "";
}

const capture = createCapture({
  tr,
  onImage: png => pet.compose(png),
  onError: message => void dialog.showMessageBox({ type: "warning", title: "ShiritaiBot", message }),
});
let recording = false;
const shortcuts = createShortcuts({
  globalShortcut,
  trigger(action) {
    if (action === "voiceCancel") return pet?.releaseVoice(true);
    if (quitting || recording || !preferences.petEnabled) return;
    if (action === "pet") preferences.shortcuts?.voice ? pet.compose(undefined, false) : pet.compose();
    else if (action === "voice") pet.openVoice();
    else if (action === "voiceDown") pet.holdVoice();
    else if (action === "voiceUp") pet.releaseVoice(false);
    else void capture.start(action);
  },
});

function setRecording(active) {
  if (recording === active || quitting) return;
  recording = active;
  shortcuts.configure(recording ? {} : preferences, server);
}

function updateTray() {
  if (quitting) return;
  if (!tray) {
    tray = new Tray(nativeImage.createFromPath(icon).resize({ width: 20, height: 20 }));
    tray.setToolTip("ShiritaiBot");
    tray.on("click", showWindow);
  }
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: tr("打开工作台", "Open workspace"), click: showWindow },
    ...(preferences.petEnabled ? [{
      label: pet.visible() ? tr("隐藏桌宠", "Hide desktop pet") : tr("显示桌宠", "Show desktop pet"),
      click: pet.toggle,
    }] : []),
    { label: tr("退出", "Quit"), click: () => app.quit() },
  ]));
}

function hideInTray() {
  updateTray();
  window.hide();
}

function configurePet() {
  if (!preferences.petEnabled) capture.cancel();
  if (!recording) shortcuts.configure(preferences, server);
  pet.configure(preferences);
  server?.stdin.write(preferences.petEnabled ? "1" : "0");
  if (preferences.petEnabled || tray) updateTray();
}

async function closeWindow() {
  if (asking) return;
  let behavior = preferences.closeBehavior;
  if (behavior === "ask") {
    asking = true;
    try {
      const result = await dialog.showMessageBox(window, {
        title: "ShiritaiBot",
        message: tr("关闭窗口时要执行什么操作？", "What should happen when you close the window?"),
        buttons: [tr("最小化到托盘", "Minimize to tray"), tr("退出", "Quit"), tr("取消", "Cancel")],
        defaultId: 0,
        cancelId: 2,
        checkboxLabel: tr("将此操作设为默认", "Remember my choice"),
      });
      if (result.response === 2) return;
      behavior = result.response === 0 ? "tray" : "quit";
      if (result.checkboxChecked) await savePreferences({ closeBehavior: behavior });
    } finally {
      asking = false;
    }
  }
  if (behavior === "tray") hideInTray();
  else app.quit();
}

function notifyTask(status) {
  if (!preferences.notifications || !Notification.isSupported()) return;
  const notification = new Notification({
    title: "ShiritaiBot",
    body: status === "completed" ? tr("会话任务已完成", "Chat task completed") : tr("会话任务失败", "Chat task failed"),
    icon,
  });
  notification.on("click", showWindow);
  notification.show();
}

function external(url) {
  if (["https:", "http:", "mailto:"].includes(new URL(url).protocol)) {
    void shell.openExternal(url).catch(console.error);
  }
}

function trusted(url) {
  return url === startupUrl.href || Boolean(origin && new URL(url).origin === origin);
}

function captionOverlay() {
  const theme = preferences.theme;
  const dark = theme === "dark" || (theme === "system" && nativeTheme.shouldUseDarkColors);
  const palette = preferences.appearance && JSON.parse(preferences.appearance)[dark ? "dark" : "light"];
  if (typeof palette?.background === "string" && /^#[0-9a-f]{6}$/i.test(palette.background) &&
      typeof palette.foreground === "string" && /^#[0-9a-f]{6}$/i.test(palette.foreground)) {
    return { height: 44, color: palette.background, symbolColor: palette.foreground };
  }
  return { height: 44, color: dark ? "#121214" : "#ffffff",
    symbolColor: dark ? "#ececef" : "#242426" };
}

function updateWindowColors() {
  const colors = captionOverlay();
  window.setBackgroundColor(colors.color);
  if (windows) window.setTitleBarOverlay(colors);
}

function createWindow() {
  startupUrl.searchParams.set("theme", preferences.theme);
  const colors = captionOverlay();
  window = new BrowserWindow({
    width: 1340,
    height: 880,
    minWidth: 920,
    minHeight: 640,
    title: "ShiritaiBot",
    backgroundColor: colors.color,
    icon,
    roundedCorners: true,
    ...(mac
      ? { titleBarStyle: "hidden", trafficLightPosition }
      : windows ? { titleBarStyle: "hidden", titleBarOverlay: colors } : { frame: false }),
    webPreferences: {
      preload: join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  nativeTheme.on("updated", updateWindowColors);
  window.on("focus", () => pet.read(viewedChat()));
  window.on("blur", () => setRecording(false));
  window.webContents.on("render-process-gone", () => setRecording(false));
  window.webContents.on("did-start-navigation", (_event, _url, inPlace, mainFrame) => {
    if (mainFrame && !inPlace) {
      setRecording(false);
      currentChat = "";
    }
  });
  window.once("closed", () => nativeTheme.off("updated", updateWindowColors));
  window.on("close", (event) => {
    if (!quitting) {
      event.preventDefault();
      void closeWindow().catch((error) => dialog.showErrorBox("ShiritaiBot", error.message));
    }
  });
  window.webContents.on("will-navigate", (event, url) => {
    if (!trusted(url)) {
      event.preventDefault();
      external(url);
    }
  });
  window.webContents.setWindowOpenHandler(({ url }) => {
    external(url);
    return { action: "deny" };
  });

  const session = window.webContents.session;
  function allowMicrophone(contents, details) {
    if (!details.isMainFrame || !contents || contents.isDestroyed()) return false;
    const url = contents.getURL();
    if (pet?.allowsMicrophone(contents, details.requestingUrl)) return true;
    try {
      return contents === window.webContents && Boolean(origin) &&
        new URL(url).origin === origin && new URL(details.requestingUrl).origin === origin;
    } catch {
      return false;
    }
  }
  session.setPermissionCheckHandler((contents, permission, _origin, details) =>
    permission === "media" && details.mediaType === "audio" && allowMicrophone(contents, details));
  session.setPermissionRequestHandler((contents, permission, callback, details) => {
    if (permission !== "media" || details.mediaTypes?.length !== 1 ||
        details.mediaTypes[0] !== "audio" || !allowMicrophone(contents, details)) {
      callback(false);
      return;
    }
    if (process.platform === "darwin") {
      systemPreferences.askForMediaAccess("microphone").then(
        granted => callback(granted && allowMicrophone(contents, details)),
        () => callback(false),
      );
    } else callback(true);
  });
  const sendState = () => window.webContents.send("desktop:maximized", window.isMaximized());
  window.on("maximize", sendState);
  window.on("unmaximize", sendState);
  if (mac && Number.parseInt(process.getSystemVersion(), 10) >= 26) {
    const diameter = 14;
    const spacing = 23;
    let cursorPoll;
    let trafficLights = "native";
    const updateTrafficLights = () => {
      const inactive = window.isVisible() && !window.isMinimized()
        && !window.isFocused() && !window.isFullScreen();
      let appearance = "native";
      if (inactive) {
        const cursor = screen.getCursorScreenPoint();
        const bounds = window.getBounds();
        const x = cursor.x - bounds.x - trafficLightPosition.x;
        const y = cursor.y - bounds.y - trafficLightPosition.y;
        appearance = x >= 0 && x < spacing * 2 + diameter && y >= 0 && y < diameter
          ? "hover" : "idle";
      }
      if (trafficLights !== appearance) {
        if (trafficLights === "native" || appearance === "native") {
          window.setWindowButtonVisibility(appearance === "native");
          if (appearance === "native" && !window.isFullScreen()) {
            // AppKit can reset the custom position when the buttons become visible.
            window.setWindowButtonPosition(trafficLightPosition);
          }
        }
        trafficLights = appearance;
        window.webContents.send("desktop:inactive-traffic-lights", trafficLights);
      }
      if (inactive && !cursorPoll) {
        // A background window may not deliver mouse events to its web contents.
        cursorPoll = setInterval(updateTrafficLights, 60);
      } else if (!inactive && cursorPoll) {
        clearInterval(cursorPoll);
        cursorPoll = undefined;
      }
    };
    for (const event of ["focus", "blur", "show", "hide", "minimize", "restore", "enter-full-screen", "leave-full-screen"]) {
      window.on(event, updateTrafficLights);
    }
    window.once("closed", () => clearInterval(cursorPoll));
    window.webContents.on("dom-ready", () => {
      void window.webContents.insertCSS(`
        html[data-inactive-traffic-lights]::before {
          content: "";
          position: fixed;
          top: ${trafficLightPosition.y}px;
          left: ${trafficLightPosition.x}px;
          width: ${diameter}px;
          height: ${diameter}px;
          border-radius: 50%;
          color: #cfd3da;
          background: currentColor;
          box-shadow: ${spacing}px 0, ${spacing * 2}px 0;
          pointer-events: none;
          z-index: 101;
        }
        html[data-inactive-traffic-lights="hover"]::before {
          background: #ed6864;
          box-shadow: ${spacing}px 0 #f2ca48, ${spacing * 2}px 0 #65c566;
        }
      `).catch(console.error);
      updateTrafficLights();
      window.webContents.send("desktop:inactive-traffic-lights", trafficLights);
    });
  }
  window.webContents.on("did-finish-load", () => showStartupStage(startupStage, startupIndexHost));
  void window.loadURL(startupUrl.href);
}

function runPython(python, args, home, onReport, { sourceBootstrap = false, index = "" } = {}) {
  const script = ["-u", bootstrap, ...args];
  const uv = dev ? (process.env.UV || "uv") : join(runtime, windows ? "uv.exe" : "uv");
  const processHandle = spawn(sourceBootstrap ? uv : python, sourceBootstrap
    ? ["run", "--locked", "--project", root, "python", ...script]
    : script, {
    cwd: home,
    windowsHide: true,
    env: {
      ...process.env,
      PATH: [python && dirname(python), !dev && runtime, process.env.PATH].filter(Boolean).join(delimiter),
      UV: uv,
      SHIRITAI_DESKTOP_PARENT: "1",
      SHIRITAI_DESKTOP_INDEX: index,
      ...(sourceBootstrap && { UV_PROJECT_ENVIRONMENT: join(app.getPath("userData"), "bootstrap") }),
      ...(!dev && { UV_CACHE_DIR: join(home, "runtime", "cache"), UV_PYTHON_DOWNLOADS: "never" }),
      PYTHONDONTWRITEBYTECODE: "1",
      PYTHONIOENCODING: "utf-8",
    },
  });
  child = processHandle;
  let diagnostics = "";
  const output = createInterface({ input: processHandle.stdout });
  output.on("line", (line) => {
    const prefix = "SHIRITAI_DESKTOP ";
    if (line.startsWith(prefix)) onReport(JSON.parse(line.slice(prefix.length)));
    else if (dev) console.log(line);
  });
  processHandle.stderr.setEncoding("utf8").on("data", (chunk) => {
    diagnostics = (diagnostics + chunk).slice(-6000);
    if (dev) process.stderr.write(chunk);
  });
  processHandle.stdin.on("error", () => {});
  return new Promise((resolve, reject) => {
    processHandle.once("error", reject);
    processHandle.once("close", (code) => {
      if (server === processHandle) {
        server = undefined;
        pet.resetActivity();
      }
      if (child === processHandle) child = undefined;
      if (quitting || code === 0 || code === 75) resolve(code);
      else reject(new Error(diagnostics.trim() || `Python exited with code ${code}.`));
    });
  });
}

async function bundledPython() {
  const distributions = await readdir(join(runtime, "python"), { withFileTypes: true });
  const distribution = distributions.find((item) => item.isDirectory() && item.name.startsWith("cpython-"));
  if (!distribution) throw new Error("The bundled Python runtime is missing.");
  return join(runtime, "python", distribution.name, windows ? "python.exe" : "bin/python3.13");
}

async function installUpdate(path, version) {
  if (mac) {
    await promisify(execFile)(await bundledPython(), ["-I", join(runtime, "update_macos.py"), path, macBundle, version]);
    app.relaunch();
  } else {
    await launchWindowsInstaller(path, dirname(process.execPath));
  }
}

async function runBackend() {
  const home = activeDirectory;
  const bootstrapPython = dev ? undefined : await bundledPython();
  let openingWindow;
  async function openApp(port) {
    if (dev) {
      const { startDevWeb } = await import(pathToFileURL(join(root, "web", "desktop-dev.mjs")).href);
      devWeb = await startDevWeb(port, () => restartBackend());
    }
    if (quitting) {
      await devWeb?.close();
      return;
    }
    origin = devWeb?.origin ?? `http://127.0.0.1:${port}`;
    if (dev) console.log(`ShiritaiBot dev UI: ${origin}`);
    const token = await readFile(join(home, "web.token"), "utf8");
    showStartupStage("ready");
    await delay(280);
    if (!quitting) await window.loadURL(`${origin}/token#${new URLSearchParams({ token: token.trim() })}`);
  }
  while (!quitting) {
    try {
      let python;
      let index;
      await runPython(bootstrapPython, ["prepare", home], home, (message) => {
        if (message.startupStage) {
          if (!openingWindow) showStartupStage(message.startupStage, message.indexHost);
        } else {
          python = message.python;
          index = message.index;
        }
      }, { sourceBootstrap: dev });
      if (quitting) return;
      if (!python) throw new Error("Python did not report a runtime environment.");
      if (!openingWindow) showStartupStage("starting");
      pet.voiceStatus({ ready: false });
      const code = await runPython(python, ["serve", home, String(port)], home, (message) => {
        if (message.voiceHold) {
          shortcuts.voiceHold(message.voiceHold);
          return;
        }
        if (message.doubleAlt) {
          shortcuts.doubleAlt();
          return;
        }
        if (typeof message.doubleAltAvailable === "boolean") {
          shortcuts.setAvailable(message.doubleAltAvailable);
          if (!quitting) window.webContents.send("desktop:shortcut-status");
          return;
        }
        if (message.ttsStatus) {
          pet.speechStatus(message.ttsStatus);
          return;
        }
        if (message.petSpeech) {
          if (preferences.petEnabled) pet.speak(message.petSpeech);
          return;
        }
        if (message.sttStatus) {
          pet.voiceStatus(message.sttStatus);
          return;
        }
        if (message.petClip) {
          if (preferences.petEnabled) pet.animate(message.petClip);
          return;
        }
        if (message.petOutput) {
          if (preferences.petEnabled) pet.output(message.petOutput);
          return;
        }
        if (message.taskFinished) {
          if (preferences.petEnabled) pet.finish(message, viewedChat());
          notifyTask(message.taskFinished);
          return;
        }
        port = message.port;
        server = child;
        if (!quitting && preferences.petEnabled) configurePet();
        if (dev) {
          const running = child;
          restartBackend = () => {
            if (!quitting && child === running) running.stdin.write("r");
          };
        }
        openingWindow ??= openApp(port).catch(showError);
      }, { index });
      pet.voiceStatus({ ready: false });
      pet.speechStatus({ ready: false });
      if (code !== 75 && !quitting) throw new Error("The local server stopped unexpectedly.");
    } catch (error) {
      if (!devWeb || quitting) throw error;
      console.error(error.message + "\nSave a backend file to retry.");
      await new Promise((resolve) => { restartBackend = resolve; });
      restartBackend = () => {};
    }
  }
}

function showError(error) {
  if (quitting) return;
  if (dev) {
    console.error(error);
    exitCode = 1;
    app.quit();
    return;
  }
  dialog.showErrorBox(chinese() ? "ShiritaiBot 启动失败" : "ShiritaiBot could not start", error.message);
  app.quit();
}

if (!app.requestSingleInstanceLock()) {
  app.quit();
} else {
  app.on("second-instance", () => {
    if (window) {
      showWindow();
    }
  });
  app.whenReady().then(async () => {
    if (windows) app.setAppUserModelId("dev.shiritaibot.desktop");
    const userData = app.getPath("userData");
    await mkdir(userData, { recursive: true });
    preferences = await loadPreferences(userData, { useInstallerFolder: !dev });
    activeDirectory = await dataFolder(preferences.dataDirectory, process.execPath);
    function validSender(event) {
      return event.sender === window?.webContents && event.senderFrame === event.sender.mainFrame
        && trusted(event.senderFrame.url);
    }
    const installed = app.isPackaged && (windows
      ? existsSync(join(dirname(process.execPath), "Uninstall ShiritaiBot.exe"))
      : mac && await access(dirname(macBundle), constants.W_OK).then(() => true, () => false));
    const updater = createUpdater({
      current: app.getVersion(), platform: process.platform, arch: process.arch,
      packaged: installed,
      cache: join(userData, "desktop-updates"), fetch: (url, options) => net.fetch(url, options),
      notify: state => {
        if (window && !window.isDestroyed()) window.webContents.send("desktop:update-state", state);
      },
      install: (path, version) => {
        if (quitting) return;
        finishUpdate = () => installUpdate(path, version);
        app.quit();
      },
    });
    ipcMain.handle("desktop:update-state", event => validSender(event) && updater.snapshot());
    ipcMain.handle("desktop:check-update", event => validSender(event) && updater.check());
    ipcMain.handle("desktop:install-update", event => validSender(event) && !quitting && updater.apply());
    const supportsLoginItem = app.isPackaged && (windows || process.platform === "darwin");
    const settings = () => ({ ...preferences, activeDirectory, globalDefaults,
      unavailableShortcuts: recording ? [] : shortcuts.unavailable(preferences),
      ...(supportsLoginItem ? { launchAtLogin: app.getLoginItemSettings().openAtLogin } : {}),
    });
    ipcMain.handle("desktop:preferences", (event) => {
      if (validSender(event)) return settings();
    });
    ipcMain.on("desktop:record-shortcut", (event, active) => {
      if (validSender(event) && typeof active === "boolean" && (!active || window.isFocused())) setRecording(active);
    });
    ipcMain.handle("desktop:save-preferences", async (event, key, value) => {
      if (!validSender(event)) return;
      if (key === "launchAtLogin" && supportsLoginItem && typeof value === "boolean") {
        app.setLoginItemSettings({ openAtLogin: value });
      }
      if ((key === "petEnabled" && typeof value === "boolean") ||
        (key === "shortcuts" && validShortcuts(value))) {
        await savePreferences({ [key]: value });
        // The renderer may still be finishing the recording effect. Report the
        // actual registration result for the newly saved shortcuts.
        if (key === "shortcuts") recording = false;
        if (!quitting) configurePet();
      }
      if ((key === "closeBehavior" && closeBehaviors.has(value)) ||
        (key === "notifications" && typeof value === "boolean") ||
        (key === "appearance" && isValidAppearance(value)) ||
        (key === "theme" && ["system", "light", "dark"].includes(value))) {
        await savePreferences({ [key]: value });
      }
      return settings();
    });
    ipcMain.handle("desktop:folder", async (event, purpose, current) => {
      if (!validSender(event) || !["data", "workspace"].includes(purpose)) return;
      const result = await dialog.showOpenDialog(window, {
        title: purpose === "data" ? tr("选择数据目录", "Choose the data directory") : tr("选择工作目录", "Choose a workspace"),
        defaultPath: typeof current === "string" ? current : undefined,
        properties: ["openDirectory", "createDirectory"],
      });
      if (result.canceled) return null;
      if (purpose === "workspace") return result.filePaths[0];
      const directory = await dataFolder(result.filePaths[0], process.execPath);
      await savePreferences({ dataDirectory: directory });
      return settings();
    });
    ipcMain.handle("desktop:copy-text", createCopyTextHandler({ clipboard, validSender }));
    if (!mac) Menu.setApplicationMenu(null);
    ipcMain.on("desktop:action", (event, action) => {
      if (!validSender(event)) return;
      switch (action) {
        case "minimize": window.minimize(); break;
        case "maximize": window.isMaximized() ? window.unmaximize() : window.maximize(); break;
        case "close": window.close(); break;
        case "releases": external(downloads); break;
        case "notification-settings":
          if (windows) void shell.openExternal("ms-settings:notifications").catch(console.error);
          break;
        case "relaunch":
          if (dev) exitCode = 75;
          else app.relaunch();
          app.quit();
          break;
      }
    });
    ipcMain.on("desktop:pet-session", (event, session) => {
      if (!validSender(event) || typeof session !== "string") return;
      currentChat = session;
      pet.read(viewedChat());
    });
    ipcMain.on("desktop:pet-forget", (event, session) => {
      if (validSender(event)) pet.read(session);
    });
    pet = createPet({
      assets: startupAssets,
      tr,
      connection: () => ({ home: activeDirectory, port: server && !quitting ? port : 0 }),
      submit: (...args) => server && !quitting && submitPetChat({ activeDirectory, port }, ...args),
      open: (action, session) => {
        if (quitting) return;
        if (session && session !== currentChat) currentChat = "";
        showWindow();
        if (action && origin && trusted(window.webContents.getURL())) {
          window.webContents.send("desktop:pet-action", action, session);
        }
      },
      savePosition: petPosition => void savePreferences({ petPosition }).catch(console.error),
      updateTray,
    });
    createWindow();
    if (updater.snapshot().phase !== "manual") {
      const check = () => { if (!quitting) void updater.check().catch(console.warn); };
      // The Windows installer may still be open just after relaunch.
      await updater.clearDownload().catch(console.warn);
      check();
      setInterval(check, 6 * 60 * 60_000).unref();
    }
    return runBackend();
  }).catch(showError);
  app.on("activate", () => { if (window) showWindow(); });
  app.on("window-all-closed", () => app.quit());
  app.on("before-quit", (event) => {
    if (!quitting) {
      shortcuts.configure({});
      capture.cancel();
      pet?.configure({ petEnabled: false });
    }
    if (stopped || (!dev && !child && !finishUpdate)) {
      quitting = true;
      return;
    }
    event.preventDefault();
    if (quitting) return;
    quitting = true;
    restartBackend();
    const active = child;
    const shutdown = active ? new Promise((resolve) => {
      const timeout = setTimeout(() => active.kill(), 13000);
      active.once("close", () => {
        clearTimeout(timeout);
        resolve();
      });
      active.stdin.end();
    }) : Promise.resolve();
    void Promise.allSettled([shutdown, devWeb?.close(), saving]).then(async () => {
      if (finishUpdate) {
        try {
          await finishUpdate();
        } catch (error) {
          dialog.showErrorBox(tr("更新安装失败", "Update installation failed"),
            tr("请重试，或从官网下载后安装。", "Try again or install from the download page.") + "\n" + downloads + "\n" + error.message);
          app.relaunch();
        }
      }
      stopped = true;
      if (dev) app.exit(exitCode);
      else app.quit();
    });
  });
}
