export interface AudioRecorder {
  stop(): Promise<void>;
  close(): void;
}

export async function recordAudio(
  signal: AbortSignal,
  frame: (pcm: ArrayBuffer, level: number) => void,
  ended: () => void,
): Promise<AudioRecorder> {
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioContext)
    throw new DOMException("Microphone unavailable", "NotSupportedError");
  const context = new AudioContext();
  let stream: MediaStream | undefined;
  let worklet: AudioWorkletNode | undefined;
  let flushed: (() => void) | undefined;
  const stopTracks = () => stream?.getTracks().forEach((track) => track.stop());
  function close() {
    signal.removeEventListener("abort", close);
    stopTracks();
    worklet?.disconnect();
    worklet?.port.close();
    flushed?.();
    if (context.state !== "closed") void context.close().catch(() => {});
  }

  signal.addEventListener("abort", close, { once: true });
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
        channelCount: 1,
      },
    });
    signal.throwIfAborted();
    await context.audioWorklet.addModule("/voice-capture.js");
    await context.resume();
    signal.throwIfAborted();
    for (const track of stream.getTracks())
      track.addEventListener("ended", ended, { once: true });
    worklet = new AudioWorkletNode(context, "shiritai-pcm");
    worklet.onprocessorerror = ended;
    worklet.port.onmessage = ({ data }) => {
      if (data) frame(data.pcm, data.level);
      else flushed?.();
    };
    context
      .createMediaStreamSource(stream)
      .connect(worklet)
      .connect(context.destination);
    const node = worklet;
    return {
      close,
      async stop() {
        stopTracks();
        await new Promise<void>((resolve) => {
          const timer = setTimeout(resolve, 250);
          flushed = () => {
            clearTimeout(timer);
            resolve();
          };
          node.port.postMessage("flush");
        });
        close();
      },
    };
  } catch (error) {
    close();
    throw error;
  }
}
