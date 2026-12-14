/**
 * Verifies the desktop clipboard bridge end to end: renderer -> preload IPC ->
 * main-process clipboard.writeText. Run with `npm run test:copy` (Electron).
 */
const assert = require("node:assert/strict");
const { join } = require("node:path");
const { app, BrowserWindow, clipboard, ipcMain } = require("electron");
const createCopyTextHandler = require("../copy-text.cjs");

const SAMPLES = [
  "plain text",
  "line one\nline two\n\nline four",
  "\u4e2d\u6587\u590d\u5236\u5185\u5bb9",
  "emoji \ud83c\udf5a \ud83d\udccb \ud83e\udd16",
  "x".repeat(20000),
];

const results = [];

async function check(name, run) {
  try {
    await run();
    results.push({ name, ok: true });
  } catch (error) {
    results.push({ name, ok: false, error: error.message });
  }
}

async function run() {
  const preload = join(__dirname, "..", "preload.cjs");
  const page = join(__dirname, "..", "startup.html");
  const webPreferences = { preload, sandbox: true, contextIsolation: true, nodeIntegration: false };
  const mainWindow = new BrowserWindow({ show: false, webPreferences });
  const otherWindow = new BrowserWindow({ show: false, webPreferences });

  mainWindow.webContents.session.setPermissionRequestHandler((_contents, _permission, callback) => callback(false));

  const trusted = (url) => url.startsWith("file:///");
  const validSender = (event) => event.sender === mainWindow.webContents
    && event.senderFrame === event.sender.mainFrame
    && trusted(event.senderFrame.url);

  ipcMain.handle("desktop:copy-text", createCopyTextHandler({ clipboard, validSender }));

  await Promise.all([mainWindow.loadFile(page), otherWindow.loadFile(page)]);
  const evaluate = (window, script) => window.webContents.executeJavaScript(script);
  const copy = (window, text) => evaluate(window, `window.shiritaiDesktop.copyText(${JSON.stringify(text)})`);

  await check("preload exposes copyText", async () => {
    const kind = await evaluate(mainWindow, "typeof window.shiritaiDesktop.copyText");
    assert.equal(kind, "function");
  });

  for (const sample of SAMPLES) {
    await check(`writes ${JSON.stringify(sample.slice(0, 24))} (${sample.length} chars)`, async () => {
      await clipboard.writeText("sentinel");
      const ok = await copy(mainWindow, sample);
      assert.equal(ok, true);
      assert.equal(await clipboard.readText(), sample);
    });
  }

  await check("accepts an empty string", async () => {
    await clipboard.writeText("sentinel");
    assert.equal(await copy(mainWindow, ""), true);
    assert.equal(await clipboard.readText(), "");
  });

  await check("rejects non-string arguments without touching the clipboard", async () => {
    for (const value of [42, null, true, { text: "x" }, ["a"]]) {
      await clipboard.writeText("sentinel");
      const ok = await evaluate(mainWindow, `window.shiritaiDesktop.copyText(${JSON.stringify(value)})`);
      assert.equal(ok, false);
      assert.equal(await clipboard.readText(), "sentinel");
    }
  });

  await check("rejects senders that are not the app window", async () => {
    await clipboard.writeText("sentinel");
    assert.equal(await copy(otherWindow, "from another window"), false);
    assert.equal(await clipboard.readText(), "sentinel");
  });

  await check("keeps clipboard read denied in the renderer", async () => {
    const outcome = await evaluate(mainWindow, "navigator.clipboard.readText().then(() => 'allowed', (e) => e.name)");
    assert.equal(outcome, "NotAllowedError");
  });

  await check("keeps direct clipboard write denied in the renderer", async () => {
    const outcome = await evaluate(mainWindow, "navigator.clipboard.writeText('x').then(() => 'allowed', (e) => e.name)");
    assert.equal(outcome, "NotAllowedError");
  });

  await check("denies every other permission request", async () => {
    const outcome = await evaluate(mainWindow, "navigator.mediaDevices.getUserMedia({ audio: true }).then(() => 'allowed', (e) => e.name)");
    assert.equal(outcome, "NotAllowedError");
  });

  mainWindow.destroy();
  otherWindow.destroy();

  for (const result of results) {
    console.log(`${result.ok ? "ok" : "not ok"} - ${result.name}${result.ok ? "" : `: ${result.error}`}`);
  }
  const failed = results.filter((result) => !result.ok).length;
  console.log(`\n${results.length - failed} passed, ${failed} failed`);
  app.exit(failed === 0 ? 0 : 1);
}

app.whenReady().then(run).catch((error) => {
  console.error(error);
  app.exit(1);
});
