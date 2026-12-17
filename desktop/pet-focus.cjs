// Only used by the Windows main process, on the BrowserWindow's UI thread.
const koffi = require("koffi");
const user = koffi.load("user32.dll");
const foreground = user.func("uintptr_t __stdcall GetForegroundWindow()");
const activate = user.func("int __stdcall SetForegroundWindow(uintptr_t)");
const focused = user.func("uintptr_t __stdcall GetFocus()");
const focus = user.func("uintptr_t __stdcall SetFocus(uintptr_t)");
const isChild = user.func("int __stdcall IsChild(uintptr_t, uintptr_t)");
const hung = user.func("int __stdcall IsHungAppWindow(uintptr_t)");
const thread = user.func("uint32_t __stdcall GetWindowThreadProcessId(uintptr_t, void *)");
const attach = user.func("int __stdcall AttachThreadInput(uint32_t, uint32_t, int)");

function hasKeyboard(hwnd) {
  const target = focused();
  return foreground() === hwnd && (target === hwnd || Boolean(target && isChild(hwnd, target)));
}

function activatePet(view, previous) {
  const hwnd = view.getNativeWindowHandle().readUInt32LE();
  // A window may be active in Electron's input queue while a different
  // application's queue is still receiving the user's keystrokes.
  if (foreground() !== hwnd) {
    if (foreground() !== previous) return false;
    activate(hwnd);
    if (previous && foreground() === previous && !hung(previous)) {
      const ours = thread(hwnd, null);
      const theirs = thread(previous, null);
      if (ours && theirs && ours !== theirs && attach(ours, theirs, 1)) {
        try {
          if (foreground() === previous) activate(hwnd);
        } finally {
          attach(ours, theirs, 0);
        }
      }
    }
  }
  if (foreground() === hwnd && !hasKeyboard(hwnd)) focus(hwnd);
  return hasKeyboard(hwnd);
}

module.exports = { foreground, activatePet };
