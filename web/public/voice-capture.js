class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.reset();
    this.count = 0;
    this.sum = 0;
    this.phase = 0;
    this.port.onmessage = () => {
      this.finished = true;
      this.flush();
      this.port.postMessage(null);
    };
  }

  reset() {
    this.frame = new ArrayBuffer(3200);
    this.samples = new DataView(this.frame);
    this.offset = 0;
    this.energy = 0;
  }

  flush() {
    if (!this.offset) return;
    const pcm = this.frame.slice(0, this.offset * 2);
    this.port.postMessage({ pcm, level: Math.sqrt(this.energy / this.offset) }, [pcm]);
    this.reset();
  }

  process(inputs) {
    const channel = inputs[0]?.[0];
    if (!channel || this.finished) return true;
    for (const sample of channel) {
      this.sum += sample;
      this.count += 1;
      this.phase += 16000;
      if (this.phase < sampleRate) continue;
      this.phase -= sampleRate;
      const value = Math.max(-1, Math.min(1, this.sum / this.count));
      this.samples.setInt16(this.offset * 2, value * (value < 0 ? 32768 : 32767), true);
      this.energy += value * value;
      this.offset += 1;
      this.sum = 0;
      this.count = 0;
      if (this.offset === 1600) this.flush();
    }
    return true;
  }
}

registerProcessor("shiritai-pcm", PcmCapture);
