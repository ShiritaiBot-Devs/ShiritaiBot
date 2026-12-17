const { BrowserWindow, desktopCapturer, screen, systemPreferences } = require("electron");
const { join } = require("node:path");

function needsPermission() {
  return process.platform === "darwin" && systemPreferences.getMediaAccessStatus("screen") !== "granted";
}

async function captureDisplay({ id, bounds, scaleFactor }) {
  const sources = await desktopCapturer.getSources({
    types: ["screen"],
    thumbnailSize: {
      width: Math.round(bounds.width * scaleFactor),
      height: Math.round(bounds.height * scaleFactor),
    },
  });
  // A missing display_id is unambiguous only on a single-monitor system.
  const match = sources.find(item => item.display_id === String(id));
  if (match) return match.thumbnail;
  if (sources.length === 1 && !sources[0].display_id && screen.getAllDisplays().length === 1) {
    return sources[0].thumbnail;
  }
}

// Display bounds are in DIP. The thumbnail can have a different size and scale
// factor, so map the selected fractions against the image we actually received.
function crop(image, edges) {
  if (!Array.isArray(edges) || edges.length !== 4 ||
      !edges.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) return;
  const { width, height } = image.getSize();
  const [x, y, right, bottom] = edges.map((n, i) => Math.round(n * (i % 2 ? height : width)));
  if (right > x && bottom > y) return image.crop({ x, y, width: right - x, height: bottom - y });
}

async function selectRegion(job, bounds, image, tr) {
  const view = new BrowserWindow({
    ...bounds, show: false, frame: false, thickFrame: false, skipTaskbar: true, resizable: false,
    hasShadow: false, roundedCorners: false, enableLargerThanScreen: true,
    webPreferences: {
      preload: join(__dirname, "capture-preload.cjs"),
      sandbox: true, contextIsolation: true, nodeIntegration: false,
    },
  });
  job.view = view;
  view.setAlwaysOnTop(true, "screen-saver");
  if (process.platform === "darwin") view.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true });
  // Windows clamps new windows to the work area, excluding the taskbar.
  view.setBounds(bounds);
  view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  view.webContents.on("will-navigate", event => event.preventDefault());
  await view.loadFile(join(__dirname, "capture.html"));
  if (view.isDestroyed()) return;
  const edges = await new Promise((resolve, reject) => {
    const ipc = view.webContents.mainFrame.ipc;
    view.once("closed", () => resolve());
    view.once("blur", () => resolve());
    view.webContents.once("did-start-navigation", () => resolve());
    view.webContents.once("render-process-gone", () => reject());
    ipc.once("capture:ready", () => view.show());
    ipc.once("capture:failed", () => reject());
    ipc.once("capture:select", (_event, selection) => resolve(selection));
    view.webContents.send("capture:preview", image.toPNG(), tr("拖动选择截图区域", "Drag to select an area"),
      tr("取消", "Cancel"));
  });
  return crop(image, edges);
}

module.exports = function createCapture({ tr, onImage, onError }) {
  let current;
  function cancel() {
    const view = current?.view;
    current = undefined;
    if (view && !view.isDestroyed()) view.destroy();
  }

  async function start(mode) {
    if (current || (mode !== "region" && mode !== "screen")) return;
    const job = {};
    current = job;
    let png;
    try {
      const display = screen.getDisplayNearestPoint(screen.getCursorScreenPoint());
      const image = await captureDisplay(display);
      if (current !== job) return;
      if (!image || image.isEmpty() || needsPermission()) throw new Error("Screen unavailable");
      const result = mode === "region" ? await selectRegion(job, display.bounds, image, tr) : image;
      if (current !== job || !result) return;
      png = result.toPNG();
    } catch {
      if (current !== job) return;
      cancel();
      return onError(needsPermission()
        ? tr("请在系统设置的「隐私与安全性」中允许 ShiritaiBot 录制屏幕，然后重启应用。",
          "Allow screen recording for ShiritaiBot in System Settings → Privacy & Security, then restart the app.")
        : tr("无法截取当前屏幕，请重试。", "Could not capture this display. Please try again."));
    } finally {
      if (current === job) cancel();
    }
    onImage(png);
  }
  return { start, cancel };
};
