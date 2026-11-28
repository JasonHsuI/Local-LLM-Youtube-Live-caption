import test from "node:test";
import assert from "node:assert/strict";
import {PCM16} from "../extension/pcm.js";

test("48 kHz converts to exactly 16 kHz across worklet blocks", () => {
  const encoder = new PCM16(48000);
  const chunks = [];
  for (let offset = 0; offset < 48000; offset += 128) {
    chunks.push(...encoder.feed(new Float32Array(Math.min(128, 48000 - offset)).fill(0.5)));
  }
  const tail = encoder.flush();
  assert.equal(chunks.reduce((sum, chunk) => sum + chunk.length, tail.length), 16000);
  assert.equal(chunks[0][0], 16384);
});

test("44.1 kHz resampling does not drift or lose samples", () => {
  const encoder = new PCM16(44100);
  const chunks = [];
  for (let offset = 0; offset < 441000; offset += 128) {
    chunks.push(...encoder.feed(new Float32Array(Math.min(128, 441000 - offset)).fill(-1)));
  }
  assert.equal(chunks.reduce((sum, chunk) => sum + chunk.length, encoder.flush().length), 160000);
  assert.equal(chunks[0][0], -32768);
});

test("PCM clips peaks and preserves the final short chunk", () => {
  const encoder = new PCM16(16000);
  encoder.feed(new Float32Array([2, -2, 0]));
  assert.deepEqual([...encoder.flush()], [32767, -32768, 0]);
  assert.equal(encoder.flush().length, 0);
});
