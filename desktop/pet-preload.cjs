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
  completed: ["hop", "我在呢", "Ready"],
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
  const message = bubble.querySelector(".message");
  const composer = document.querySelector("#compose");
  const avatar = sprite.querySelector(".pixel-avatar");
  const motion = matchMedia("(prefers-reduced-motion: reduce)");
  const gestures = ["idle", "wave", "flower", "spin", "meme", "hop", "sleep"];

  let timer, lastGesture;
  function play(clip) {
    clearTimeout(timer);
    if (document.hidden || motion.matches) {
      delete avatar.dataset.clip;
      return;
    }
    avatar.dataset.clip = clip;
    if (sprite.dataset.state === "idle") lastGesture = clip;
  }
  function gesture() {
    if (sprite.dataset.state !== "idle") return;
    const choices = gestures.filter(g => g !== lastGesture);
    play(choices[Math.floor(Math.random() * choices.length)]);
  }
  function playState() {
    play(states[sprite.dataset.state][0]);
  }
  avatar.addEventListener("animationend", () => {
    // Removing the clip restores the neutral frame between one-shot animations.
    delete avatar.dataset.clip;
    if (sprite.dataset.state === "idle") timer = setTimeout(gesture, 8000);
    else if (sprite.dataset.state !== "completed") timer = setTimeout(playState, 4000);
  });
  function finishBubble() {
    const current = composer.hidden ? bubble : composer;
    for (const animation of current.getAnimations({ subtree: true })) animation.finish();
  }
  function motionChanged() {
    if (document.hidden || motion.matches) finishBubble();
    playState();
  }
  document.addEventListener("visibilitychange", motionChanged);
  motion.addEventListener("change", motionChanged);

  function setBubble({ composing = !composer.hidden, preview = bubble.classList.contains("preview"), text }) {
    const current = composer.hidden ? bubble : composer;
    const next = composing ? composer : bubble;
    const wasWide = !composer.hidden || bubble.classList.contains("preview");
    const wide = composing || preview;
    // Streaming updates already have a fixed width. Only measure a mode or compact label change.
    const labelChanged = !wide && text !== undefined && message.textContent !== "" && text !== message.textContent;
    const resize = wide !== wasWide || labelChanged;
    const before = resize && current.querySelector(".frame").getBoundingClientRect();
    if (resize || current !== next) {
      for (const animation of current.getAnimations({ subtree: true })) animation.cancel();
    }
    if (current !== next) {
      current.hidden = true;
      next.hidden = false;
    }
    if (text !== undefined) {
      bubble.classList.toggle("preview", preview);
      message.textContent = text;
    }
    if (resize) animateBubble(next, before, wide);
  }

  // Keep the tail anchored and lay out text at its final width throughout the transition.
  function animateBubble(next, before, wide) {
    const frame = next.querySelector(".frame");
    const after = frame.getBoundingClientRect();
    const collapsed = () => ipcRenderer.send("pet:collapsed");
    if (document.hidden || motion.matches || (before.width === after.width && before.height === after.height)) {
      if (!wide) collapsed();
      return;
    }

    const duration = wide ? 180 : 140;
    const animation = frame.animate({
      left: [`${before.left - after.left}px`, "0px"],
      right: [`${after.right - before.right}px`, "0px"],
      top: [`${before.top - after.top}px`, "0px"],
    }, {
      duration, easing: "cubic-bezier(.2, .8, .25, 1)",
    });
    if (!wide) animation.onfinish = collapsed;
    for (const child of next.children) {
      if (child === frame || child.hidden) continue;
      child.animate([{ opacity: 0 }, { opacity: 1 }], {
        delay: duration * .35, duration: duration * .65, fill: "backwards",
      });
    }
  }

  function display(state, text, unread) {
    if (!Object.hasOwn(states, state)) return;
    if (state !== sprite.dataset.state) {
      sprite.dataset.state = state;
      playState();
    }
    const [, zh, en] = states[state];
    sprite.toggleAttribute("data-unread", Boolean(unread));
    sprite.title = unread
      ? (chinese ? "打开未读会话" : "Open unread chat")
      : (chinese ? "单击提问 · 拖动移动 · 右键菜单" : "Click to ask · Drag to move · Right-click for menu");
    setBubble({ preview: Boolean(text), text: text || (chinese ? zh : en) });
    bubble.title = state === "approval" ? (chinese ? "查看待审批" : "Review approvals") : sprite.title;
    sprite.setAttribute("aria-label", message.textContent + " · " + sprite.title);
  }
  display("idle");
  ipcRenderer.on("pet:clip", (_event, state, text, unread) => display(state, text, unread));
  ipcRenderer.on("pet:play", gesture);
  let offsetX = 0, offsetY = 0;
  ipcRenderer.on("pet:layout", (_event, centerX, top) => {
    finishBubble();
    offsetX = centerX - 74;
    offsetY = top;
    document.body.style.setProperty("--center", centerX + "px");
  });

  const input = composer.querySelector("input");
  const send = composer.querySelector("#send");
  const remove = composer.querySelector("#remove-image");
  const thumbnail = remove.querySelector("img");
  let imageId;
  const error = composer.querySelector("#error");
  const placeholder = chinese ? "问问ShiritaiBot..." : "Ask ShiritaiBot...";
  input.placeholder = placeholder;
  input.setAttribute("aria-label", input.placeholder);
  send.title = chinese ? "发送" : "Send";
  send.setAttribute("aria-label", send.title);
  remove.title = chinese ? "移除截图" : "Remove screenshot";
  remove.setAttribute("aria-label", remove.title);
  error.textContent = chinese ? "发送失败，请重试" : "Failed. Try again.";

  function updateControls() {
    remove.disabled = input.readOnly;
    send.disabled = input.readOnly || (!input.value.trim() && !imageId);
    error.hidden = true;
  }
  function setImage(id, png) {
    if (imageId) URL.revokeObjectURL(thumbnail.src);
    imageId = id;
    remove.hidden = !id;
    if (id) thumbnail.src = URL.createObjectURL(new Blob([png], { type: "image/png" }));
    else thumbnail.removeAttribute("src");
    updateControls();
  }
  remove.onclick = () => {
    ipcRenderer.send("pet:remove-image", imageId);
    setImage();
    input.focus();
  };
  function hideComposer() {
    setBubble({ composing: false });
    setImage();
  }
  function closeComposer() {
    if (composer.hidden) return;
    ipcRenderer.send("pet:cancel", imageId);
    hideComposer();
  }
  async function submit() {
    const text = input.value.trim();
    if (input.readOnly || (!text && !imageId)) return;
    const sentImage = imageId;
    input.readOnly = true;
    updateControls();
    const accepted = await ipcRenderer.invoke("pet:submit", text, sentImage).catch(() => false);
    input.readOnly = false;
    if (accepted) input.value = "";
    updateControls();
    if (sentImage !== imageId || composer.hidden) return;
    if (accepted) {
      closeComposer();
    } else {
      error.hidden = false;
      input.focus();
    }
  }
  input.addEventListener("focus", () => { input.placeholder = placeholder; });
  ipcRenderer.on("pet:compose", (_event, id, png, ready) => {
    setImage(id, png);
    setBubble({ composing: true });
    if (ready) input.focus();
    else {
      input.blur();
      input.placeholder = chinese ? "点击此处输入问题" : "Click here to type";
    }
  });
  window.addEventListener("focus", () => {
    if (!composer.hidden) input.focus();
  });
  ipcRenderer.on("pet:cancel", hideComposer);
  window.addEventListener("blur", closeComposer);
  input.oninput = updateControls;
  send.onclick = submit;
  window.addEventListener("keydown", event => {
    if (composer.hidden || event.isComposing || event.keyCode === 229) return;
    if (event.key === "Escape") closeComposer();
    if (event.key === "Enter" && event.target === input) {
      event.preventDefault();
      if (!event.repeat) void submit();
    }
  });
  sprite.oncontextmenu = event => {
    event.preventDefault();
    ipcRenderer.send("pet:menu");
  };

  let start, grabX, grabY;
  let dragged = false;
  sprite.onpointerdown = (event) => {
    if (event.button !== 0 || !event.isPrimary) return;
    sprite.setPointerCapture(event.pointerId);
    start = event;
    // Anchor the drag in the compact window even if a reply expands mid-drag.
    grabX = event.clientX - offsetX;
    grabY = event.clientY - offsetY;
    dragged = false;
  };
  sprite.onpointermove = (event) => {
    if (event.pointerId !== start?.pointerId) return;
    const dx = event.screenX - start.screenX;
    const dy = event.screenY - start.screenY;
    if (!dragged && Math.hypot(dx, dy) < 4) return;
    dragged = true;
    ipcRenderer.send("pet:move", Math.round(event.screenX - grabX), Math.round(event.screenY - grabY));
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
