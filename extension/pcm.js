export class PCM16 {
  constructor(inputRate, outputRate = 16000, chunkSize = 4000) {
    this.ratio = inputRate / outputRate;
    if (this.ratio < 1) throw new Error("Audio input sample rate must be at least 16 kHz.");
    this.chunkSize = chunkSize;
    this.buffer = new Int16Array(chunkSize);
    this.index = 0;
    this.sum = 0;
    this.weight = 0;
  }
  feed(samples) {
    const result = [];
    for (const sample of samples) {
      let remaining = 1;
      while (remaining > 1e-8) {
        const take = Math.min(remaining, this.ratio - this.weight);
        this.sum += sample * take;
        this.weight += take;
        remaining -= take;
        if (this.weight >= this.ratio - 1e-8) {
          const value = Math.max(-1, Math.min(1, this.sum / this.ratio));
          this.buffer[this.index++] = Math.round(value < 0 ? value * 32768 : value * 32767);
          this.sum = 0;
          this.weight = 0;
          if (this.index === this.chunkSize) {
            result.push(this.buffer);
            this.buffer = new Int16Array(this.chunkSize);
            this.index = 0;
          }
        }
      }
    }
    return result;
  }
  flush() {
    const chunk = this.buffer.slice(0, this.index);
    this.index = 0;
    this.sum = 0;
    this.weight = 0;
    return chunk;
  }
}
