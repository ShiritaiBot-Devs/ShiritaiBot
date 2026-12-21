const { readFile } = require("node:fs/promises");
const { join } = require("node:path");

module.exports = function createPetVoice(connection, emit) {
  let active;

  function close() {
    const run = active;
    active = undefined;
    if (!run) return;
    clearTimeout(run.timer);
    run.socket?.close();
  }

  function fail(run) {
    if (run !== active) return;
    emit(run.id, { type: "error" });
    close();
  }

  async function start(id, locale, limit) {
    close();
    const { home, port } = connection();
    if (!port || !home) return emit(id, { type: "error" });
    const run = { id, frames: [], bytes: 0, limit, stopped: false };
    active = run;
    run.timer = setTimeout(() => fail(run), 15_000);
    try {
      const token = (await readFile(join(home, "web.token"), "utf8")).trim();
      if (active !== run) return;
      const socket = new WebSocket(`ws://127.0.0.1:${port}/api/stt/stream`);
      run.socket = socket;
      socket.onopen = () => {
        if (active !== run) return;
        socket.send(token);
        socket.send(JSON.stringify({ type: "start", locale, source: "pet" }));
        for (const frame of run.frames) socket.send(frame);
        run.frames.length = 0;
        if (run.stopped) socket.send(JSON.stringify({ type: "stop" }));
      };
      socket.onmessage = ({ data }) => {
        if (active !== run) return;
        try {
          const event = JSON.parse(data);
          if (event.type === "ready" && !run.stopped) clearTimeout(run.timer);
          emit(id, event);
          if (event.type === "done" || event.type === "error") close();
        } catch {
          fail(run);
        }
      };
      socket.onerror = socket.onclose = () => fail(run);
    } catch {
      fail(run);
    }
  }

  return {
    start, close,
    active: () => active?.id,
    chunk(id, frame) {
      const run = active;
      if (!run || run.id !== id || run.stopped || !(frame instanceof Uint8Array)) return;
      if (!frame.byteLength || frame.byteLength % 2 || frame.byteLength > 3200 ||
          run.bytes + frame.byteLength > run.limit || run.socket?.bufferedAmount > 1024 ** 2) {
        fail(run);
        return;
      }
      run.bytes += frame.byteLength;
      if (run.socket?.readyState === WebSocket.OPEN) run.socket.send(frame);
      else run.frames.push(frame);
    },
    stop(id) {
      const run = active;
      if (!run || run.id !== id || run.stopped) return;
      run.stopped = true;
      if (run.socket?.readyState === WebSocket.OPEN)
        run.socket.send(JSON.stringify({ type: "stop" }));
      clearTimeout(run.timer);
      run.timer = setTimeout(() => fail(run), 320_000);
    },
  };
};
