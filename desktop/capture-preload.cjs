const { ipcRenderer } = require("electron");

ipcRenderer.once("capture:preview", async (_event, png, prompt, cancel) => {
  const image = document.querySelector("img");
  const hint = document.querySelector("#hint");
  const selection = document.querySelector("#selection");
  const size = document.querySelector("#size");
  hint.firstElementChild.textContent = prompt;
  hint.lastElementChild.textContent = cancel;
  image.src = URL.createObjectURL(new Blob([png], { type: "image/png" }));
  try {
    await image.decode();
  } catch {
    ipcRenderer.send("capture:failed");
    return;
  } finally {
    URL.revokeObjectURL(image.src);
  }

  let start;
  function draw(event) {
    const x = Math.max(0, Math.min(innerWidth, event.clientX));
    const y = Math.max(0, Math.min(innerHeight, event.clientY));
    const left = Math.min(start.clientX, x);
    const top = Math.min(start.clientY, y);
    const width = Math.abs(start.clientX - x);
    const height = Math.abs(start.clientY - y);
    Object.assign(selection.style, {
      left: left + "px", top: top + "px", width: width + "px", height: height + "px",
    });
    size.textContent = Math.round(width * image.naturalWidth / innerWidth) + " × " +
      Math.round(height * image.naturalHeight / innerHeight);
    size.style.left = Math.min(x + 14, innerWidth - size.offsetWidth - 8) + "px";
    size.style.top = (y > innerHeight - 52 ? y - 42 : y + 14) + "px";
    if (width >= 2 && height >= 2) {
      return [left / innerWidth, top / innerHeight, (left + width) / innerWidth, (top + height) / innerHeight];
    }
  }
  window.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    document.body.setPointerCapture(event.pointerId);
    start = event;
    hint.hidden = true;
    size.hidden = false;
    draw(event);
  });
  window.addEventListener("pointermove", event => {
    if (start?.pointerId === event.pointerId) draw(event);
  });
  window.addEventListener("pointerup", event => {
    if (start?.pointerId !== event.pointerId) return;
    const edges = draw(event);
    start = undefined;
    if (edges) ipcRenderer.send("capture:select", edges);
    else {
      selection.removeAttribute("style");
      hint.hidden = false;
      size.hidden = true;
    }
  });
  function dismiss() {
    ipcRenderer.send("capture:select");
  }
  window.addEventListener("pointercancel", dismiss);
  window.addEventListener("contextmenu", dismiss);
  window.addEventListener("keydown", event => {
    if (event.key === "Escape") dismiss();
  });
  ipcRenderer.send("capture:ready");
});
