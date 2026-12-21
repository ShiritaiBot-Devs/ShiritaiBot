const { readFile } = require("node:fs/promises");
const { join } = require("node:path");

const MAX_TEXT = 12_000;
const SENTENCE = /[。！？!?；;\n]+|\.(?=\s)/u;

function textBoundary(text, end) {
  // If the last code unit before the cut starts a pair, leave both units for the next chunk.
  return end > 0 && text.codePointAt(end - 1) > 0xffff ? end - 1 : end;
}

module.exports = function createPetSpeech(connection, send) {
  let status = { ready: false, auto_play: "off" };
  let run;
  let revision = 0;

  function stop() {
    if (!run) return;
    const previous = run;
    run = undefined;
    previous.abort.abort();
    send("pet:tts-stop", previous.id);
  }

  async function pump(current) {
    if (current.busy || !current.pending.length) return;
    current.busy = true;
    try {
      const { home, port } = connection();
      if (!port || !home) return stop();
      const token = (await readFile(join(home, "web.token"), "utf8")).trim();
      while (run === current && current.pending.length) {
        const text = current.pending.shift();
        const signal = AbortSignal.any([current.abort.signal, AbortSignal.timeout(90_000)]);
        const response = await fetch(`http://127.0.0.1:${port}/api/tts/speak`, {
          method: "POST",
          headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
          body: JSON.stringify({ text }), signal, redirect: "error",
        });
        if (!response.ok) return stop();
        const mime = response.headers.get("content-type");
        const audio = await response.arrayBuffer();
        if (run !== current) return;
        if (!["audio/wav", "audio/mpeg"].includes(mime) || !audio.byteLength || audio.byteLength > 8 * 1024 ** 2)
          return stop();
        await new Promise(resolve => {
          const finish = () => {
            clearTimeout(timer);
            current.abort.signal.removeEventListener("abort", finish);
            current.played = undefined;
            resolve();
          };
          const timer = setTimeout(finish, 90_000);
          current.played = finish;
          current.abort.signal.addEventListener("abort", finish, { once: true });
          send("pet:tts-play", current.id, mime, audio);
        });
      }
    } catch {
      if (run === current) stop();
    } finally {
      current.busy = false;
      if (run === current && current.finished && !current.pending.length) run = undefined;
    }
  }

  function enqueue(current, text, done) {
    text = text.slice(0, textBoundary(text, MAX_TEXT));
    // A retry can replace a tentative preview. Only continue if its spoken prefix agrees.
    if (!text.startsWith(current.prefix)) return;
    while (current.prefix.length < text.length) {
      const remaining = text.slice(current.prefix.length);
      const boundary = remaining.match(SENTENCE);
      let length = boundary ? boundary.index + boundary[0].length : done ? remaining.length : 0;
      if ((!length && remaining.length >= 420) || length > 420) {
        length = remaining.lastIndexOf(" ", 420);
        if (length < 100) length = 420;
      }
      if (!length) break;
      const sentence = remaining.slice(0, textBoundary(remaining, length));
      current.prefix += sentence;
      if (sentence.trim()) current.pending.push(sentence.trim());
    }
    if (done) current.finished = true;
    void pump(current);
  }

  return {
    status(next) {
      status = next;
      if (!status.ready || status.auto_play === "off") stop();
    },
    begin(session, voice) {
      stop();
      if (!status.ready || status.auto_play === "off" || (status.auto_play === "voice" && !voice)) return;
      run = { id: ++revision, session, abort: new AbortController(), prefix: "", pending: [], busy: false, finished: false };
    },
    update({ session, id, text, done, discard }) {
      if (!run || run.session !== session) return;
      if (discard) {
        if (run.preview === id) {
          // Remove queued speech from an abandoned answer and listen for its replacement.
          const { session } = run;
          stop();
          run = { id: ++revision, session, abort: new AbortController(), prefix: "", pending: [], busy: false, finished: false };
        }
        return;
      }
      if (!run.preview) run.preview = id;
      if (run.preview === id) enqueue(run, text, done);
    },
    played(id) {
      if (run?.id === id) run.played?.();
    },
    cancel(session) {
      if (run?.session === session) stop();
    },
    stop,
  };
};
