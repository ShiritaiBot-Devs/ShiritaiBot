const { ipcRenderer } = require("electron");

window.addEventListener("DOMContentLoaded", () => {
  const params = new URLSearchParams(location.search);
  const css = document.createElement("link");
  css.rel = "stylesheet";
  css.href = params.get("css");
  document.head.append(css);
  const sprite = document.querySelector("button");
  sprite.title = params.get("title");
  sprite.setAttribute("aria-label", sprite.title);
  ipcRenderer.on("pet:clip", (_event, clip) => { sprite.dataset.clip = clip; });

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
    if (!dragged || event.detail === 0) ipcRenderer.send("pet:chat");
  };
});
