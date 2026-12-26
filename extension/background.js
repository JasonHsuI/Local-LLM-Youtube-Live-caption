import {DEFAULT_SETTINGS, HOST_NAME, History, LANGUAGE_LABELS, isYouTubeVideo,
  matchesTranslation, updateCaption, validateSettings, videoId} from "./shared.js";

const history = new History();
const controls = new Set();
let settings = {...DEFAULT_SETTINGS};
let nativePort = null;
let panelWindow = null;
let settingsError = null;
let operation = Promise.resolve();
let state = {
  phase: "idle", message: "尚未開始辨識", tabId: null, videoId: null,
  sessionId: null, current: null, retryTabId: null, overlayCleared: false, activeMode: "stable",
  activeLanguage: "ja",
};
const loaded = chrome.storage.local.get("settings").then((stored) => {
  if (stored.settings) settings = validateSettings(stored.settings);
}).catch((error) => {
  console.error("Cannot load saved settings", error);
  settingsError = `設定讀取失敗：${error.message}。請在控制視窗重新儲存有效設定。`;
  state.phase = "error";
  state.message = settingsError;
});

function snapshot(includeHistory = false) {
  return {...state, settings, dropped: history.dropped,
    ...(includeHistory ? {history: history.entries} : {})};
}

function panelEvent(event) {
  for (const port of controls) port.postMessage(event);
}

async function overlay() {
  if (state.tabId === null) return;
  try {
    await chrome.tabs.sendMessage(state.tabId, {target: "overlay", type: "state", state: snapshot()});
  } catch (error) {
    console.warn("YouTube overlay unavailable (tab may be navigating)", error.message);
  }
}

async function publish() {
  panelEvent({type: "state", state: snapshot()});
  const active = ["starting", "capturing", "stopping"].includes(state.phase);
  await chrome.action.setBadgeText({text: active ? "ON" : state.phase === "error" ? "!" : ""});
  await chrome.action.setBadgeBackgroundColor({color: state.phase === "error" ? "#be3948" : "#166d61"});
  await overlay();
}

function serialize(task) {
  const next = operation.then(task);
  operation = next.catch((error) => console.error("Control operation failed", error));
  return next;
}

async function ensureOffscreen() {
  const contexts = await chrome.runtime.getContexts({contextTypes: ["OFFSCREEN_DOCUMENT"]});
  if (!contexts.length) {
    await chrome.offscreen.createDocument({
      url: "offscreen.html", reasons: ["USER_MEDIA"],
      justification: "Capture one selected YouTube tab and preserve its audio playback.",
    });
  }
}

async function stopAudio() {
  const contexts = await chrome.runtime.getContexts({contextTypes: ["OFFSCREEN_DOCUMENT"]});
  if (!contexts.length) return;
  const response = await chrome.runtime.sendMessage({target: "offscreen", type: "stop"});
  if (!response?.ok) throw new Error(response?.error || "無法停止音訊擷取。");
}

function disconnectNative() {
  const port = nativePort;
  nativePort = null;
  if (port) port.disconnect();
}

async function failure(message) {
  state.phase = "error";
  state.message = message;
  try {
    await stopAudio();
  } catch (error) {
    state.message += `；停止音訊失敗：${error.message}`;
    console.error(error);
  }
  disconnectNative();
  await publish();
}

async function stop(reason = "已停止辨識，保留最後字幕。") {
  if (!["starting", "capturing"].includes(state.phase)) return;
  try {
    await stopAudio();
  } catch (error) {
    await failure(`停止音訊擷取失敗：${error.message}`);
    throw error;
  }
  const wasStarting = state.phase === "starting";
  state.phase = "stopping";
  state.message = reason;
  if (nativePort && !wasStarting) {
    nativePort.postMessage({type: "stop", sessionId: state.sessionId});
  } else {
    disconnectNative();
    state.phase = "stopped";
  }
  await publish();
}

async function nativeEvent(event) {
  if (!state.sessionId || event.sessionId !== state.sessionId) return;
  if (event.type === "status") {
    state.message = event.message;
  } else if (event.type === "ready") {
    if (state.phase !== "starting") return;
    state.phase = "capturing";
    const language = LANGUAGE_LABELS[state.activeLanguage];
    state.message = state.activeMode === "preview"
      ? `正在辨識${language}；暫時雙語字幕會更新，人聲停頓後確認。`
      : `正在辨識${language}；人聲停頓約半秒後確認，最長約 8 秒切段。`;
    const result = await chrome.runtime.sendMessage({
      target: "offscreen", type: "enable", sessionId: state.sessionId,
    });
    if (!result?.ok) throw new Error(result?.error || "無法啟用音訊傳送。");
  } else if (event.type === "caption") {
    if (!["capturing", "stopping"].includes(state.phase)) return;
    if (!event.final && state.phase !== "capturing") return;
    const caption = {
      id: event.id, original: event.original, translation: "",
      start: event.start, end: event.end,
      sequence: event.sequence, revision: event.revision, final: event.final,
      sourceLanguage: event.sourceLanguage,
    };
    const updated = updateCaption(state.current, caption);
    if (updated !== state.current) state.overlayCleared = false;
    state.current = updated;
    if (caption.final) {
      if (controls.size) history.add(caption);
      panelEvent({type: "caption", caption, dropped: history.dropped});
    }
  } else if (event.type === "translation") {
    if (!["capturing", "stopping"].includes(state.phase)) return;
    if (!event.final && state.phase !== "capturing") return;
    if (matchesTranslation(state.current, event)) state.current.translation = event.translation;
    if (event.final) {
      history.translate(event.id, event.translation, event.revision);
      panelEvent({type: "translation", id: event.id, translation: event.translation});
    }
  } else if (event.type === "discard") {
    if (state.current?.id === event.id && !state.current.final
      && event.revision >= state.current.revision) state.current = null;
  } else if (event.type === "error") {
    await failure(`${event.phase}：${event.message}`);
    return;
  } else if (event.type === "stopped") {
    state.phase = "stopped";
    disconnectNative();
  } else {
    return;
  }
  await publish();
}

async function start(tabId) {
  await loaded;
  if (settingsError) throw new Error(settingsError);
  if (["starting", "capturing", "stopping"].includes(state.phase)) {
    throw new Error("目前已有辨識工作，請先停止再選擇另一個分頁。");
  }
  const tab = await chrome.tabs.get(tabId);
  if (!isYouTubeVideo(tab.url)) throw new Error("請先開啟 YouTube 直播或影片的觀看頁面。");
  disconnectNative();
  state = {...state, phase: "starting", message: "正在啟動本地服務…", tabId,
    videoId: videoId(tab.url), sessionId: crypto.randomUUID(), current: null, retryTabId: tabId,
    overlayCleared: false, activeMode: settings.subtitleMode, activeLanguage: settings.sourceLanguage};
  try {
    const attached = await chrome.tabs.sendMessage(tabId, {target: "overlay", type: "ping"});
    if (!attached?.ok) throw new Error("YouTube 字幕元件未就緒。請重新整理這個分頁再試一次。");
    await ensureOffscreen();
    // Consume the short-lived stream ID immediately, before waiting for model startup.
    const streamId = await chrome.tabCapture.getMediaStreamId({targetTabId: tabId});
    const capture = await chrome.runtime.sendMessage({
      target: "offscreen", type: "start", streamId, sessionId: state.sessionId,
    });
    if (!capture?.ok) throw new Error(capture?.error || "分頁音訊擷取失敗。");
    const port = chrome.runtime.connectNative(HOST_NAME);
    nativePort = port;
    port.onMessage.addListener((event) => {
      serialize(() => nativeEvent(event)).catch((error) => failure(error.message));
    });
    port.onDisconnect.addListener(() => {
      const message = chrome.runtime.lastError?.message;
      if (nativePort !== port) return;
      nativePort = null;
      serialize(() => failure(
        `本地服務連線中斷：${message || "companion 已結束"}。請確認已執行 Install.ps1。`,
      ));
    });
    port.postMessage({
      type: "start", sessionId: state.sessionId, model: settings.model, glossary: settings.glossary,
      subtitleMode: state.activeMode,
      sourceLanguage: state.activeLanguage,
      filterThankYou: settings.filterThankYou,
    });
    await publish();
  } catch (error) {
    await failure(error.message);
    throw error;
  }
}

async function openPanel() {
  if (panelWindow !== null) {
    try {
      await chrome.windows.update(panelWindow, {focused: true});
      return;
    } catch (error) {
      console.warn("Control window no longer exists", error.message);
      panelWindow = null;
    }
  }
  const window = await chrome.windows.create({
    url: chrome.runtime.getURL("panel.html"), type: "popup", width: 600, height: 850,
  });
  panelWindow = window.id;
}

chrome.action.onClicked.addListener((tab) => {
  serialize(async () => {
    await openPanel();
    if (!["starting", "capturing", "stopping"].includes(state.phase)) {
      if (tab.id === undefined) throw new Error("無法取得目前分頁。");
      await start(tab.id);
    }
  }).catch((error) => failure(error.message));
});

chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "control" || port.sender?.url !== chrome.runtime.getURL("panel.html")) return;
  controls.add(port);
  loaded.then(() => port.postMessage({type: "state", state: snapshot(true)}));
  port.onMessage.addListener((message) => {
    if (message.type === "heartbeat") port.postMessage({type: "heartbeat"});
  });
  port.onDisconnect.addListener(() => {
    controls.delete(port);
    if (!controls.size) history.clear();
  });
});

chrome.windows.onRemoved.addListener((id) => {
  if (id === panelWindow) panelWindow = null;
});

chrome.tabs.onRemoved.addListener((id) => {
  if (id === state.tabId) serialize(() => stop("YouTube 分頁已關閉，已停止辨識。"))
    .catch((error) => failure(error.message));
});

chrome.tabs.onUpdated.addListener((id, change) => {
  if (id === state.tabId && change.url && videoId(change.url) !== state.videoId) {
    serialize(() => stop("已離開原本的影片，請重新點擊插件開始辨識。"))
      .catch((error) => failure(error.message));
  }
});

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id || !message || message.target !== "background") return false;
  const isPanel = sender.url === chrome.runtime.getURL("panel.html");
  const isOffscreen = sender.url === chrome.runtime.getURL("offscreen.html");
  const isCapturedTab = sender.tab?.id === state.tabId;
  if (message.type === "listModels" && isPanel) {
    chrome.runtime.sendNativeMessage(HOST_NAME, {type: "listModels"}).then((result) => {
      if (result?.type !== "models" || !Array.isArray(result.models)
        || result.models.some((name) => typeof name !== "string" || !name.trim())) {
        throw new Error(result?.message || "本地服務回傳的模型清單無效。");
      }
      respond({ok: true, models: result.models});
    }).catch((error) => {
      console.error("Cannot read Ollama models", error);
      respond({ok: false, error: `讀取 Ollama 模型失敗：${error.message}`});
    });
    return true;
  }
  if (message.type === "audio") {
    if (isOffscreen && message.sessionId === state.sessionId
      && state.phase === "capturing" && nativePort) {
      try {
        nativePort.postMessage({type: "audio", sessionId: state.sessionId, pcm: message.pcm});
      } catch (error) {
        serialize(() => failure(error.message));
      }
    }
    respond({ok: true});
    return false;
  }
  const task = async () => {
    await loaded;
    if (message.type === "sync" && sender.tab && isYouTubeVideo(sender.tab.url)) {
      if (isCapturedTab) await overlay();
    } else if (message.type === "ended" && (isCapturedTab || isOffscreen)) {
      if (isOffscreen && message.sessionId !== state.sessionId) return;
      await stop("直播／音訊已結束，保留最後字幕。");
    } else if (message.type === "captureError" && isOffscreen) {
      if (message.sessionId === state.sessionId) await failure(message.error);
    } else if (message.type === "stop" && isPanel) {
      await stop();
    } else if (message.type === "retry" && (isPanel || isCapturedTab)) {
      await start(state.retryTabId);
    } else if (message.type === "clearCaptions" && isPanel) {
      state.overlayCleared = true;
      await publish();
    } else if (message.type === "saveSettings" && isPanel) {
      const next = validateSettings(message.settings);
      await chrome.storage.local.set({settings: next});
      settings = next;
      settingsError = null;
      if (nativePort) nativePort.postMessage({
        type: "glossary", sessionId: state.sessionId, glossary: settings.glossary,
      });
      await publish();
    } else if (message.type === "clearHistory" && isPanel) {
      history.clear();
      panelEvent({type: "state", state: snapshot(true)});
    } else {
      throw new Error("不允許的操作。");
    }
  };
  serialize(task).then(() => respond({ok: true})).catch((error) => {
    console.error("Extension request failed", error);
    respond({ok: false, error: error.message});
  });
  return true;
});
