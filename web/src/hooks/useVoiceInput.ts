import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import type { VoiceEvent, VoiceMode, VoiceStatus } from "../api/voice";
import { currentLocale } from "../i18n";
import { recordAudio, type AudioRecorder } from "../lib/audioRecorder";

type Phase =
  "idle" | "requesting" | "connecting" | "listening" | "transcribing" | "error";

interface Run {
  abort: AbortController;
  socket?: WebSocket;
  timer?: ReturnType<typeof setTimeout>;
  recorder?: AudioRecorder;
  frames: ArrayBuffer[];
  final: Map<string, string>;
  bytes: number;
  limit: number;
  lastSpeech: number;
  finishing: boolean;
  flushed: boolean;
}

function dispose(run?: Run) {
  if (!run) return;
  clearTimeout(run.timer);
  run.abort.abort();
  run.socket?.close();
}

export function useVoiceInput(
  client: ApiClient,
  status: VoiceStatus | undefined,
  onDone: (text: string) => void,
  scope = "",
) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [mode, setMode] = useState<VoiceMode>("batch");
  const [interim, setInterim] = useState("");
  const [committed, setCommitted] = useState("");
  const [level, setLevel] = useState(0);
  const [elapsedMs, setElapsed] = useState(0);
  const [error, setError] = useState("");
  const runRef = useRef<Run | undefined>(undefined);
  const doneRef = useRef(onDone);
  doneRef.current = onDone;

  useEffect(() => {
    return () => {
      const run = runRef.current;
      runRef.current = undefined;
      dispose(run);
    };
  }, [client, scope]);

  function reset(phase: Phase) {
    const run = runRef.current;
    runRef.current = undefined;
    dispose(run);
    setPhase(phase);
    setInterim("");
    setCommitted("");
    setLevel(0);
  }

  function fail(run: Run, message: string) {
    if (run !== runRef.current) return;
    reset("error");
    setError(message);
  }

  function cancel() {
    const socket = runRef.current?.socket;
    if (socket?.readyState === WebSocket.OPEN)
      socket.send(JSON.stringify({ type: "cancel" }));
    reset("idle");
    setError("");
  }

  async function stop() {
    const run = runRef.current;
    if (!run || run.finishing) return;
    if (!run.recorder) {
      cancel();
      return;
    }
    run.finishing = true;
    setPhase("transcribing");
    setLevel(0);
    await run.recorder.stop();
    if (run !== runRef.current) return;
    run.flushed = true;
    if (run.socket?.readyState === WebSocket.OPEN)
      run.socket.send(JSON.stringify({ type: "stop" }));
    clearTimeout(run.timer);
    run.timer = setTimeout(() => fail(run, "network"), 320_000);
  }

  async function start() {
    if (runRef.current || !status?.ready) return;
    const run: Run = {
      abort: new AbortController(),
      frames: [],
      final: new Map(),
      bytes: 0,
      limit: Math.min(
        status.max_duration_seconds * 32000,
        status.max_audio_mb * 1024 ** 2,
      ),
      lastSpeech: 0,
      finishing: false,
      flushed: false,
    };
    runRef.current = run;
    setPhase("requesting");
    setError("");
    setElapsed(0);
    try {
      run.recorder = await recordAudio(
        run.abort.signal,
        (pcm, rms) => {
          if (run !== runRef.current || run.flushed) return;
          const remaining = run.limit - run.bytes;
          if (pcm.byteLength > remaining) pcm = pcm.slice(0, remaining);
          if (pcm.byteLength) {
            if (run.socket?.readyState === WebSocket.OPEN) {
              if (run.socket.bufferedAmount > 1024 ** 2) {
                fail(run, "network");
                return;
              }
              run.socket.send(pcm);
            } else {
              run.frames.push(pcm);
            }
            run.bytes += pcm.byteLength;
          }
          const elapsed = run.bytes / 32;
          if (!run.finishing) {
            setElapsed(elapsed);
            setLevel(Math.min(1, rms * 8));
            if (rms > 0.018) run.lastSpeech = elapsed;
            const silence = status.silence_auto_stop_ms;
            if (
              run.bytes >= run.limit ||
              (silence && run.lastSpeech && elapsed - run.lastSpeech >= silence)
            )
              void stop();
          }
        },
        () => fail(run, "device"),
      );
      if (run !== runRef.current) return;
      setPhase("connecting");
      const socket = client.sttSocket();
      run.socket = socket;
      run.timer = setTimeout(() => fail(run, "network"), 15_000);
      socket.onopen = () => {
        if (run !== runRef.current) return;
        socket.send(
          JSON.stringify({
            type: "start",
            locale: currentLocale(),
            source: "webui",
          }),
        );
        for (const pcm of run.frames) socket.send(pcm);
        run.frames.length = 0;
        if (run.flushed) socket.send(JSON.stringify({ type: "stop" }));
      };
      socket.onmessage = ({ data }) => {
        if (run !== runRef.current) return;
        let event: VoiceEvent;
        try {
          event = JSON.parse(data) as VoiceEvent;
        } catch {
          fail(run, "network");
          return;
        }
        if (event.type === "ready") {
          if (!run.finishing) {
            clearTimeout(run.timer);
            setPhase("listening");
          }
          setMode(event.mode);
        } else if (event.type === "partial") {
          setInterim(event.text);
        } else if (event.type === "final") {
          run.final.set(event.segment_id, event.text);
          setCommitted([...run.final.values()].join(" "));
          setInterim("");
        } else if (event.type === "reset") {
          run.final.clear();
          setMode("batch");
          setCommitted("");
          setInterim("");
        } else if (event.type === "done") {
          if (!event.text.trim()) fail(run, "empty");
          else {
            reset("idle");
            doneRef.current(event.text.trim());
          }
        } else if (event.type === "error") {
          fail(run, event.message || "network");
        }
      };
      socket.onerror = socket.onclose = () => fail(run, "network");
    } catch (error) {
      const name = error instanceof DOMException ? error.name : "";
      fail(run, name === "NotAllowedError" ? "permission" : "device");
    }
  }

  const active = phase !== "idle" && phase !== "error";
  useEffect(() => {
    if (!active) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.isComposing || !runRef.current)
        return;
      event.preventDefault();
      event.stopPropagation();
      cancel();
    };
    window.addEventListener("keydown", escape, true);
    return () => window.removeEventListener("keydown", escape, true);
  }, [active]);

  return {
    phase,
    mode,
    interim,
    committed,
    level,
    elapsedMs,
    error,
    start,
    stop,
    cancel,
    active,
    canStop: phase === "listening" || phase === "connecting",
  };
}
