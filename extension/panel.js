import {LANGUAGE_LABELS, validateSettings} from "./shared.js";

const $ = (id) => document.getElementById(id);
const port = chrome.runtime.connect({name: "control"});
const heartbeat = setInterval(() => port.postMessage({type: "heartbeat"}), 20000);
let state = null;
let initialized = false;
const rows = new Map();

function error(message) {
  $("error").hidden = !message;
  $("error").textContent = message;
}
async function request(type, data = {}) {
  const response = await chrome.runtime.sendMessage({target: "background", type, ...data});
  if (!response?.ok) throw new Error(response?.error || "插件沒有回應。");
  return response;
}
function run(task) {
  error("");
  task().catch((cause) => {
    console.error(cause);
    error(cause.message);
  });
}
function addTerm(entry = {source: "", target: "", mode: "translate"}) {
  if ($("glossary").children.length >= 100) {
    error("詞彙表最多 100 筆。");
    return;
  }
  const row = document.createElement("div");
  row.className = "term";
  const source = document.createElement("input");
  source.placeholder = "原文詞彙（日文／英文）";
  source.setAttribute("aria-label", "原文詞彙");
  source.maxLength = 100;
  source.value = entry.source;
  const mode = document.createElement("select");
  mode.setAttribute("aria-label", "詞彙規則");
  for (const [value, text] of [["translate", "指定翻譯"], ["preserve", "保留原文"]]) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = text;
    mode.append(option);
  }
  mode.value = entry.mode;
  const target = document.createElement("input");
  target.placeholder = "指定繁中";
  target.setAttribute("aria-label", "指定繁中");
  target.maxLength = 200;
  target.value = entry.target;
  target.disabled = entry.mode === "preserve";
  mode.addEventListener("change", () => { target.disabled = mode.value === "preserve"; });
  const remove = document.createElement("button");
  remove.type = "button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "刪除詞彙");
  remove.addEventListener("click", () => row.remove());
  row.append(source, mode, target, remove);
  $("glossary").append(row);
}
function fill(settings) {
  $("model").value = settings.model;
  modelChoice();
  $("subtitle-mode").value = settings.subtitleMode;
  $("source-language").value = settings.sourceLanguage;
  $("filter-thank-you").checked = settings.filterThankYou;
  $("font").value = settings.fontSize;
  $("opacity").value = Math.round(settings.opacity * 100);
  $("position").value = settings.position;
  $("original").checked = settings.showOriginal;
  $("translation").checked = settings.showTranslation;
  $("glossary").replaceChildren();
  for (const entry of settings.glossary) addTerm(entry);
  rangeLabels();
}
function modelChoice() {
  const model = $("model").value.trim();
  $("model-choice").value = [...$("model-choice").options].some((option) => option.value === model)
    ? model : "";
}
function rangeLabels() {
  $("font-value").textContent = $("font").value;
  $("opacity-value").textContent = `${$("opacity").value}%`;
}
function warning(count) {
  $("history-warning").hidden = !count;
  $("history-warning").textContent = `已移除較早的 ${count} 句，保留最近 2,000 句。`;
}
function historyAtBottom() {
  const list = $("history");
  return list.scrollHeight - list.clientHeight - list.scrollTop <= 24;
}
function addCaption(caption) {
  const follow = historyAtBottom();
  const row = document.createElement("li");
  const original = document.createElement("div");
  original.textContent = caption.original;
  const translation = document.createElement("div");
  translation.className = "caption-translation";
  translation.textContent = caption.translation || "...";
  row.append(original, translation);
  rows.set(caption.id, {row, translation});
  $("history").append(row);
  if (rows.size > 2000) {
    const id = rows.keys().next().value;
    rows.get(id).row.remove();
    rows.delete(id);
  }
  if (follow) $("history").scrollTop = $("history").scrollHeight;
}
port.onMessage.addListener((message) => {
  if (message.type === "state") {
    state = message.state;
    $("status").textContent = state.message;
    $("active-mode").textContent = state.sessionId
      ? `本次使用：${state.activeMode === "preview" ? "暫時雙語模式" : "穩定模式"} · ${LANGUAGE_LABELS[state.activeLanguage]} → 繁中` : "";
    $("stop").disabled = !["starting", "capturing"].includes(state.phase);
    $("retry").disabled = ["starting", "capturing", "stopping"].includes(state.phase) || !state.retryTabId;
    if (!initialized) { fill(state.settings); initialized = true; }
    if (state.history) {
      rows.clear();
      $("history").replaceChildren();
      for (const caption of state.history) addCaption(caption);
    }
    warning(state.dropped);
  } else if (message.type === "caption") {
    addCaption(message.caption);
    warning(message.dropped);
  } else if (message.type === "translation") {
    const entry = rows.get(message.id);
    if (entry) {
      const follow = historyAtBottom();
      entry.translation.textContent = message.translation;
      if (follow) $("history").scrollTop = $("history").scrollHeight;
    }
  }
});
port.onDisconnect.addListener(() => {
  clearInterval(heartbeat);
  error(`插件控制連線已中斷：${chrome.runtime.lastError?.message || "請重新開啟控制視窗"}`);
  $("stop").disabled = true;
  $("retry").disabled = true;
});
$("add").addEventListener("click", () => addTerm());
$("load-models").addEventListener("click", () => run(async () => {
  $("load-models").disabled = true;
  $("models-status").textContent = "正在讀取本機 Ollama…";
  try {
    const {models} = await request("listModels");
    const options = models.map((name) => new Option(name, name));
    options.push(new Option("其他模型（手動輸入）", ""));
    $("model-choice").replaceChildren(...options);
    modelChoice();
    $("models-status").textContent = models.length
      ? `已讀取 ${models.length} 個模型；目前模型名稱保持不變，請選擇後儲存。`
      : "Ollama 尚未安裝任何模型；請先下載模型，再按此按鈕重新讀取。";
  } catch (cause) {
    $("models-status").textContent = "讀取失敗，原有清單與模型名稱保持不變。請確認 Ollama 與 companion 已安裝並可連線。";
    throw cause;
  } finally {
    $("load-models").disabled = false;
  }
}));
$("model-choice").addEventListener("change", () => {
  if ($("model-choice").value) $("model").value = $("model-choice").value;
  else $("model").focus();
});
$("model").addEventListener("input", modelChoice);
$("font").addEventListener("input", rangeLabels);
$("opacity").addEventListener("input", rangeLabels);
$("stop").addEventListener("click", () => run(() => request("stop")));
$("retry").addEventListener("click", () => run(() => request("retry")));
$("clear-captions").addEventListener("click", () => run(() => request("clearCaptions")));
$("clear").addEventListener("click", () => run(() => request("clearHistory")));
$("settings").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    const glossary = [...$("glossary").children].map((row) => {
      const [source, mode, target] = row.children;
      return {source: source.value, mode: mode.value, target: target.value};
    });
    const settings = validateSettings({
      model: $("model").value, fontSize: Number($("font").value),
      subtitleMode: $("subtitle-mode").value,
      sourceLanguage: $("source-language").value,
      filterThankYou: $("filter-thank-you").checked,
      opacity: Number($("opacity").value) / 100, position: $("position").value,
      showOriginal: $("original").checked, showTranslation: $("translation").checked, glossary,
    });
    await request("saveSettings", {settings});
    $("saved").textContent = "已儲存";
    setTimeout(() => { $("saved").textContent = ""; }, 2500);
  });
});
