let capture = null;
let operation = Promise.resolve();

function encode(pcm) {
  const bytes = new Uint8Array(pcm.length * 2);
  const view = new DataView(bytes.buffer);
  for (let i = 0; i < pcm.length; i++) view.setInt16(i * 2, pcm[i], true);
  return btoa(String.fromCharCode(...bytes));
}

async function notify(message) {
  const result = await chrome.runtime.sendMessage({target: "background", ...message});
  if (!result?.ok) throw new Error(result?.error || "Extension audio communication failed.");
}

async function cleanup() {
  if (!capture) return;
  const old = capture;
  capture = null;
  old.enabled = false;
  if (old.worklet) {
    old.worklet.port.onmessage = null;
    old.worklet.disconnect();
  }
  if (old.source) old.source.disconnect();
  if (old.stream) {
    for (const track of old.stream.getTracks()) {
      track.onended = null;
      track.stop();
    }
  }
  if (old.context && old.context.state !== "closed") await old.context.close();
}

async function stop() {
  const current = capture;
  try {
    if (current?.enabled) {
      await new Promise((resolve, reject) => {
        const timeout = setTimeout(() => reject(new Error("音訊緩衝清空逾時。")), 2000);
        current.onFlushed = () => { clearTimeout(timeout); resolve(); };
        current.worklet.port.postMessage("flush");
      });
      await Promise.all(current.deliveries);
    }
  } finally {
    await cleanup();
  }
}

async function start(message) {
  await cleanup();
  const current = {sessionId: message.sessionId, stream: null, context: null,
    source: null, worklet: null, enabled: false, pending: 0, failed: false,
    onFlushed: null, deliveries: new Set()};
  capture = current;
  try {
    current.stream = await navigator.mediaDevices.getUserMedia({
      audio: {mandatory: {chromeMediaSource: "tab", chromeMediaSourceId: message.streamId}},
      video: false,
    });
    current.context = new AudioContext();
    current.source = current.context.createMediaStreamSource(current.stream);
    // Only this branch is audible; the analysis worklet outputs silence.
    current.source.connect(current.context.destination);
    await current.context.audioWorklet.addModule(chrome.runtime.getURL("pcm-worklet.js"));
    current.worklet = new AudioWorkletNode(current.context, "capture-pcm");
    current.source.connect(current.worklet);
    current.worklet.connect(current.context.destination);
    current.worklet.port.onmessage = ({data}) => {
      if (data === "flushed") { current.onFlushed?.(); return; }
      if (!current.enabled || typeof data === "string") return;
      if (++current.pending > 12) {
        current.enabled = false;
        notify({type: "captureError", sessionId: current.sessionId,
          error: "音訊傳送速度落後，已停止。請重試。"}).catch(console.error);
        return;
      }
      const delivery = notify({type: "audio", sessionId: current.sessionId, pcm: encode(data)})
        .catch((error) => {
          if (current.failed) return;
          current.failed = true;
          current.enabled = false;
          notify({type: "captureError", sessionId: current.sessionId,
            error: `音訊管道中斷：${error.message}`}).catch(console.error);
        }).finally(() => { current.pending--; current.deliveries.delete(delivery); });
      current.deliveries.add(delivery);
    };
    for (const track of current.stream.getTracks()) {
      track.onended = () => notify({type: "ended", sessionId: current.sessionId}).catch(console.error);
    }
    await current.context.resume();
    if (current.context.state !== "running") throw new Error("音訊播放未啟動，請重試。");
  } catch (error) {
    await cleanup();
    throw error;
  }
}

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || message.target !== "offscreen") return false;
  const task = async () => {
    if (message.type === "start") {
      await start(message);
    } else if (message.type === "enable") {
      if (!capture || capture.sessionId !== message.sessionId) throw new Error("音訊工作已失效。");
      capture.enabled = true;
      capture.worklet.port.postMessage("enable");
    } else if (message.type === "stop") {
      await stop();
    } else {
      throw new Error("Unknown offscreen command.");
    }
  };
  operation = operation.then(task, task);
  operation.then(() => respond({ok: true}), (error) => {
    console.error("Offscreen audio failed", error);
    respond({ok: false, error: error.message});
  });
  return true;
});
