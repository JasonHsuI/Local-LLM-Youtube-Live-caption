export const HOST_NAME = "com.local.live_subtitles";
export const LANGUAGE_LABELS = Object.freeze({ja: "日文", en: "英文", auto: "自動（日文／英文）"});
export const DEFAULT_SETTINGS = Object.freeze({
  model: "qwen2.5:14b",
  subtitleMode: "stable",
  sourceLanguage: "ja",
  filterThankYou: true,
  fontSize: 24,
  opacity: 0.7,
  position: "bottom",
  showOriginal: true,
  showTranslation: true,
  glossary: [],
});

export function isYouTubeVideo(url) {
  try {
    const parsed = new URL(url);
    return parsed.protocol === "https:" && parsed.hostname === "www.youtube.com"
      && parsed.pathname === "/watch" && Boolean(parsed.searchParams.get("v"));
  } catch {
    return false;
  }
}

export function videoId(url) {
  return isYouTubeVideo(url) ? new URL(url).searchParams.get("v") : null;
}

export function validateSettings(input) {
  if (!input || typeof input !== "object") throw new Error("設定格式無效。");
  const settings = {...DEFAULT_SETTINGS, ...input};
  if (typeof settings.model !== "string" || !settings.model.trim() || settings.model.length > 100) {
    throw new Error("Ollama 模型名稱必須是 1～100 個字元。");
  }
  if (!["stable", "preview"].includes(settings.subtitleMode)) throw new Error("字幕模式無效。");
  if (!["ja", "en", "auto"].includes(settings.sourceLanguage)) throw new Error("辨識語言無效。");
  if (typeof settings.filterThankYou !== "boolean") throw new Error("結尾句過濾設定無效。");
  if (!Number.isFinite(settings.fontSize) || settings.fontSize < 14 || settings.fontSize > 48) {
    throw new Error("字幕大小必須介於 14～48。");
  }
  if (!Number.isFinite(settings.opacity) || settings.opacity < 0 || settings.opacity > 1) {
    throw new Error("背景透明度必須介於 0～1。");
  }
  if (!["bottom", "middle", "top"].includes(settings.position)) throw new Error("字幕位置無效。");
  if (typeof settings.showOriginal !== "boolean" || typeof settings.showTranslation !== "boolean") {
    throw new Error("字幕顯示設定無效。");
  }
  if (!Array.isArray(settings.glossary) || settings.glossary.length > 100) {
    throw new Error("詞彙表最多 100 筆。");
  }
  const seen = new Set();
  settings.glossary = settings.glossary.map((entry) => {
    if (!entry || typeof entry.source !== "string" || !entry.source.trim() || entry.source.length > 100
      || typeof entry.target !== "string" || entry.target.length > 200
      || !["translate", "preserve"].includes(entry.mode)) throw new Error("詞彙規則格式無效。");
    const source = entry.source.trim();
    const target = entry.target.trim();
    if (entry.mode === "translate" && !target) throw new Error(`請填寫「${source}」的指定翻譯。`);
    if (seen.has(source)) throw new Error(`重複的原文詞彙：${source}`);
    seen.add(source);
    return {source, target, mode: entry.mode};
  });
  settings.model = settings.model.trim();
  return settings;
}

export class History {
  constructor(limit = 2000) {
    this.limit = limit;
    this.entries = [];
    this.dropped = 0;
  }
  add(caption) {
    this.entries.push({...caption});
    if (this.entries.length > this.limit) {
      this.entries.shift();
      this.dropped++;
    }
  }
  translate(id, translation, revision) {
    const caption = this.entries.find((entry) => entry.id === id);
    if (caption && (revision === undefined || caption.revision === revision)) caption.translation = translation;
  }

  clear() {
    this.entries = [];
    this.dropped = 0;
  }
}

export function isNewerCaption(current, incoming) {
  if (!current) return true;
  if (incoming.sequence !== current.sequence) return incoming.sequence > current.sequence;
  if (current.final && !incoming.final) return false;
  return incoming.revision > current.revision
    || (incoming.revision === current.revision && incoming.final && !current.final);
}

export function matchesTranslation(current, event) {
  return Boolean(current && current.id === event.id && current.revision === event.revision
    && current.final === event.final);
}

export function updateCaption(current, incoming) {
  if (!isNewerCaption(current, incoming)) return current;
  return {
    ...incoming,
    translation: incoming.translation || (current?.id === incoming.id ? current.translation : "") || "",
  };
}
