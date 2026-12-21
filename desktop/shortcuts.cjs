const globalDefaults = {
  pet: "DoubleAlt",
  voice: "",
  region: "CommandOrControl+Shift+A",
  screen: "CommandOrControl+Shift+F",
};
// Include unmodified workspace bindings when checking global collisions.
const defaults = {
  ...globalDefaults,
  search: "CommandOrControl+K", newChat: "CommandOrControl+N",
  settings: "CommandOrControl+,", save: "CommandOrControl+S",
  send: "Enter", stop: "Escape", recall: "Up",
};
const accelerator = /^(?:CommandOrControl\+)?(?:Control\+)?(?:Alt\+)?(?:Shift\+)?(?:[A-Z0-9,./;='\x60-]|F(?:[1-9]|1\d|2[0-4])|Space|Enter|Up|Down|Left|Right|Escape)$/;

function validShortcuts(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  for (const [action, key] of Object.entries(value)) {
    if (!Object.hasOwn(defaults, action) || typeof key !== "string") return false;
    if (!key || key === defaults[action] || (action === "voice" && key === "HoldAlt")) continue;
    if (!accelerator.test(key)) return false;
    if (process.platform !== "darwin" && key.split("+").includes("Control")) return false;
    if (!/^(CommandOrControl\+|Control\+|Alt\+|F\d)/.test(key)) return false;
  }
  const keys = Object.values({ ...defaults, ...value }).filter(Boolean);
  return new Set(keys).size === keys.length;
}

function createShortcuts({ globalShortcut, trigger }) {
  const registered = new Map();
  let watcher, available;
  let bindings = {};
  function configure({ petEnabled, shortcuts }, server) {
    const desired = petEnabled ? { ...globalDefaults, ...shortcuts } : {};
    if (bindings.voice === "HoldAlt" && desired.voice !== "HoldAlt") trigger("voiceCancel");
    bindings = desired;
    const next = desired.pet === "DoubleAlt" || desired.voice === "HoldAlt" ? server : undefined;
    if (next !== watcher) {
      if (watcher?.stdin.writable) watcher.stdin.write("x");
      watcher = next;
      available = undefined;
      watcher?.stdin.write("a");
    }
    for (const [action, key] of registered) {
      if (key === desired[action]) continue;
      globalShortcut.unregister(key);
      registered.delete(action);
    }
    for (const action of Object.keys(globalDefaults)) {
      const key = desired[action];
      if (!key || ["DoubleAlt", "HoldAlt"].includes(key) || registered.has(action)) continue;
      try {
        if (globalShortcut.register(key, () => trigger(action))) registered.set(action, key);
      } catch {
        // The OS or keyboard layout may reject an otherwise valid accelerator.
      }
    }
  }
  return {
    configure,
    setAvailable(value) { available = value; },
    doubleAlt() { if (watcher && bindings.pet === "DoubleAlt") trigger("pet"); },
    voiceHold(state) {
      if (watcher && bindings.voice === "HoldAlt") {
        const action = { down: "voiceDown", up: "voiceUp", cancel: "voiceCancel" }[state];
        if (action) trigger(action);
      }
    },
    unavailable({ petEnabled, shortcuts }) {
      const desired = { ...globalDefaults, ...shortcuts };
      return Object.keys(globalDefaults).filter(action =>
        petEnabled && desired[action] && (["DoubleAlt", "HoldAlt"].includes(desired[action])
          ? available === false : !registered.has(action)));
    },
  };
}

module.exports = { createShortcuts, globalDefaults, validShortcuts };
