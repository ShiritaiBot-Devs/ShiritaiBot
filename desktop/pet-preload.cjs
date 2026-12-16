const { ipcRenderer } = require("electron");

const states = {
  idle: ["idle", "我在呢", "Ready"],
  think: ["think", "思考中", "Thinking"],
  chat: ["chat", "回复中", "Replying"],
  search: ["search", "查找资料", "Searching"],
  watch: ["search", "检查监听", "Checking"],
  plan: ["plan", "整理计划", "Planning"],
  build: ["build", "调用工具", "Using tools"],
  laptop: ["laptop", "子代理工作中", "Agent at work"],
  meme: ["meme", "处理表情包", "Stickers"],
  approval: ["plan", "等你审批", "Review needed"],
  waiting_input: ["wave", "等你回复", "Your turn"],
  completed: ["hop", "完成啦！", "All done!"],
  failed: ["think", "任务失败", "Task failed"],
};

window.addEventListener("DOMContentLoaded", () => {
  const params = new URLSearchParams(location.search);
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = params.get("css");
  document.head.append(css);
  const chinese = params.get("lang") !== "en";
  document.documentElement.lang = chinese ? "zh-CN" : "en";
  const sprite = document.querySelector("#pet");
  const bubble = sprite.querySelector(".speech");
  const avatar = sprite.querySelector(".pixel-avatar");
  sprite.title = chinese ? "单击新对话 · 拖动移动 · 右键菜单" : "Click for new chat · Drag to move · Right-click for menu";

  let idleTimer;
  function play() {
    if (sprite.dataset.state !== "idle" || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    clearTimeout(idleTimer);
    const gestures = ["wave", "flower", "spin", "meme", "hop", "sleep"].filter(g => g !== avatar.dataset.clip);
    avatar.dataset.clip = gestures[Math.floor(Math.random() * gestures.length)];
  }
  function idle() {
    clearTimeout(idleTimer);
    avatar.dataset.clip = "idle";
    if (!document.hidden) idleTimer = setTimeout(play, 30000);
  }
  avatar.addEventListener("animationiteration", () => {
    if (sprite.dataset.state === "idle" && avatar.dataset.clip !== "idle") idle();
  });
  document.addEventListener("visibilitychange", () => {
    if (sprite.dataset.state === "idle") idle();
  });
  function display(state) {
    if (!Object.hasOwn(states, state) || state === sprite.dataset.state) return;
    clearTimeout(idleTimer);
    sprite.dataset.state = state;
    const [clip, zh, en] = states[state];
    bubble.textContent = chinese ? zh : en;
    bubble.title = state === "approval" ? (chinese ? "查看待审批" : "Review approvals") : sprite.title;
    sprite.setAttribute("aria-label", bubble.textContent + " · " + sprite.title);
    if (state === "idle") idle();
    else avatar.dataset.clip = clip;
  }
  display("idle");
  ipcRenderer.on("pet:clip", (_event, state) => display(state));
  ipcRenderer.on("pet:play", play);
  sprite.oncontextmenu = event => {
    event.preventDefault();
    ipcRenderer.send("pet:menu");
  };

  let start;
  let dragged = false;
  sprite.onpointerdown = (event) => {
    if (event.button !== 0 || !event.isPrimary) return;
    sprite.setPointerCapture(event.pointerId);
    start = event;
    dragged = false;
  };
  sprite.onpointermove = (event) => {
    if (event.pointerId !== start?.pointerId) return;
    const dx = event.screenX - start.screenX;
    const dy = event.screenY - start.screenY;
    if (!dragged && Math.hypot(dx, dy) < 4) return;
    dragged = true;
    ipcRenderer.send("pet:move", Math.round(event.screenX - start.clientX),
      Math.round(event.screenY - start.clientY));
  };
  sprite.onlostpointercapture = () => {
    start = undefined;
    if (dragged) ipcRenderer.send("pet:drop");
  };
  sprite.onclick = (event) => {
    if (dragged && event.detail !== 0) return;
    const review = sprite.dataset.state === "approval" && event.detail !== 0 &&
      bubble.contains(document.elementFromPoint(event.clientX, event.clientY));
    ipcRenderer.send(review ? "pet:review" : "pet:chat");
  };
});
