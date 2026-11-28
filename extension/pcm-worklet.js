import {PCM16} from "./pcm.js";

class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.encoder = new PCM16(sampleRate);
    this.enabled = false;
    this.port.onmessage = ({data}) => {
      if (data === "enable") this.enabled = true;
      if (data === "flush") {
        const chunk = this.encoder.flush();
        if (chunk.length) this.port.postMessage(chunk, [chunk.buffer]);
        this.port.postMessage("flushed");
        this.enabled = false;
      }
    };
  }
  process(inputs) {
    if (!this.enabled) return true;
    const channels = inputs[0];
    if (!channels?.length) return true;
    const mono = new Float32Array(channels[0].length);
    for (const channel of channels) {
      for (let i = 0; i < mono.length; i++) mono[i] += channel[i] / channels.length;
    }
    for (const chunk of this.encoder.feed(mono)) this.port.postMessage(chunk, [chunk.buffer]);
    return true;
  }
}

registerProcessor("capture-pcm", CaptureProcessor);
