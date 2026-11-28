import test from "node:test";
import assert from "node:assert/strict";
import {DEFAULT_SETTINGS, History, isNewerCaption, isYouTubeVideo,
  matchesTranslation, updateCaption, validateSettings, videoId} from "../extension/shared.js";

test("only HTTPS YouTube watch pages can be captured", () => {
  assert.equal(isYouTubeVideo("https://www.youtube.com/watch?v=live"), true);
  assert.equal(videoId("https://www.youtube.com/watch?v=live&t=3"), "live");
  for (const url of ["https://evil.example/watch?v=x", "http://www.youtube.com/watch?v=x",
    "https://www.youtube.com/", "https://www.youtube.com.evil.example/watch?v=x", "garbage"]) {
    assert.equal(isYouTubeVideo(url), false);
  }
});

test("Japanese bilingual settings and glossary survive validation", () => {
  const settings = validateSettings({...DEFAULT_SETTINGS,
    glossary: [{source: " 推し ", target: "", mode: "preserve"}]});
  assert.equal(settings.showOriginal, true);
  assert.equal(settings.showTranslation, true);
  assert.equal(settings.subtitleMode, "stable");
  assert.deepEqual(settings.glossary, [{source: "推し", target: "", mode: "preserve"}]);
});

test("invalid and duplicated glossary entries fail visibly", () => {
  for (const glossary of [
    [{source: "x", target: "", mode: "translate"}],
    [{source: "x", target: "y", mode: "translate"}, {source: "x", target: "", mode: "preserve"}],
  ]) assert.throws(() => validateSettings({...DEFAULT_SETTINGS, glossary}));
  assert.throws(() => validateSettings({...DEFAULT_SETTINGS, fontSize: 99}));
  assert.throws(() => validateSettings({...DEFAULT_SETTINGS, subtitleMode: "bad"}));
});

test("old saved settings migrate to stable mode and preview selection persists", () => {
  assert.equal(validateSettings({model: "qwen2.5:14b"}).subtitleMode, "stable");
  assert.equal(validateSettings({...DEFAULT_SETTINGS, subtitleMode: "preview"}).subtitleMode, "preview");
});

test("source language defaults to Japanese, accepts English/auto, and rejects invalid settings", () => {
  assert.equal(validateSettings({model: "qwen2.5:14b"}).sourceLanguage, "ja");
  for (const sourceLanguage of ["ja", "en", "auto"]) {
    assert.equal(validateSettings({...DEFAULT_SETTINGS, sourceLanguage}).sourceLanguage, sourceLanguage);
  }
  for (const sourceLanguage of ["fr", "", null, 1]) {
    assert.throws(() => validateSettings({...DEFAULT_SETTINGS, sourceLanguage}), /辨識語言/);
  }
});

test("standalone closing phrase filter defaults on and preserves explicit opt-out", () => {
  assert.equal(validateSettings({model: "qwen2.5:14b"}).filterThankYou, true);
  assert.equal(validateSettings({...DEFAULT_SETTINGS, filterThankYou: false}).filterThankYou, false);
  for (const filterThankYou of ["false", null, 0]) {
    assert.throws(() => validateSettings({...DEFAULT_SETTINGS, filterThankYou}), /過濾設定/);
  }
});

test("caption revisions replace whole utterances without regressing to stale previews", () => {
  const preview = {id: "s:1", sequence: 1, revision: 2, final: false};
  const final = {...preview, revision: 3, final: true};
  assert.equal(isNewerCaption(preview, final), true);
  assert.equal(isNewerCaption(final, {...preview, revision: 4}), false);
  assert.equal(isNewerCaption(preview, {...preview, revision: 1}), false);
  assert.equal(isNewerCaption({...preview, sequence: 2}, final), false);
  assert.equal(isNewerCaption(preview, {...preview, sequence: 2, id: "s:2", revision: 1}), true);
  assert.equal(matchesTranslation(final, {...preview, translation: "舊翻譯"}), false);
  assert.equal(matchesTranslation(final, {...final, translation: "最終翻譯"}), true);
});

test("stale translation cannot change a confirmed history entry", () => {
  const history = new History();
  history.add({id: "s:1", revision: 3, final: true, translation: ""});
  history.translate("s:1", "過期預覽", 2);
  assert.equal(history.entries[0].translation, "");
  history.translate("s:1", "最終翻譯", 3);
  assert.equal(history.entries[0].translation, "最終翻譯");
});

test("history updates by caption ID, bounds memory, and clears on panel close", () => {
  const history = new History(2);
  history.add({id: "1", original: "a"});
  history.add({id: "2", original: "b"});
  history.translate("1", "甲");
  assert.equal(history.entries[0].translation, "甲");
  history.add({id: "3", original: "c"});
  assert.deepEqual(history.entries.map((item) => item.id), ["2", "3"]);
  assert.equal(history.dropped, 1);
  history.clear();
  assert.equal(history.entries.length, 0);
  assert.equal(history.dropped, 0);
});

test("same utterance keeps preview translation until its new translation arrives", () => {
  const first = {id: "s:1", sequence: 1, revision: 1, final: false, translation: "舊譯文"};
  const second = {...first, revision: 2, original: "更新的日文", translation: ""};
  const updated = updateCaption(first, second);
  assert.equal(updated.original, "更新的日文");
  assert.equal(updated.translation, "舊譯文");
  assert.equal(second.translation, "");
  const final = updateCaption(updated, {...second, revision: 3, final: true});
  assert.equal(final.translation, "舊譯文");
  assert.equal(matchesTranslation(final, {...second, translation: "過期譯文"}), false);
  assert.equal(matchesTranslation(final, {...final, translation: "新譯文"}), true);
  const replaced = updateCaption(updated, {...second, translation: "已完成的新譯文"});
  assert.equal(replaced, updated);
  assert.equal(updateCaption(final, first), final);
});

test("new utterance does not borrow previous translation and confirmed history stays final-only", () => {
  const previous = {id: "s:1", sequence: 1, revision: 2, final: false, translation: "上一句"};
  const final = {...previous, revision: 3, final: true, translation: ""};
  const visible = updateCaption(previous, final);
  assert.equal(visible.translation, "上一句");
  const history = new History();
  history.add(final);
  assert.equal(history.entries[0].translation, "");
  const next = {id: "s:2", sequence: 2, revision: 1, final: false, translation: ""};
  assert.equal(updateCaption(visible, next).translation, "");
  assert.equal(updateCaption(null, next).translation, "");
});
