import io
import json
import os
import subprocess
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from faster_whisper.audio import decode_audio
from playwright.sync_api import expect, sync_playwright

from companion.latency_smoke import mixed_game_audio

EXTENSION_ID = "lkpcfdojeppglfkcffphgpiapmgkmilo"
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def browser():
    extension = ROOT / "extension"
    with TemporaryDirectory(prefix="local-subtitles-browser-") as profile, sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile), channel="chromium", headless=True,
            ignore_default_args=["--mute-audio"],
            args=[f"--disable-extensions-except={extension}", f"--load-extension={extension}",
                  "--enable-unsafe-extension-debugging"],
        )
        yield context
        context.close()


def test_panel_saves_glossary_without_persisting_history(browser):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    expect(panel.locator("#subtitle-mode")).to_have_value("stable")
    expect(panel.locator("#source-language")).to_have_value("ja")
    expect(panel.locator("#clear-captions")).to_be_enabled()
    cleared = panel.evaluate("""() => chrome.runtime.sendMessage({
        target:'background', type:'clearCaptions'
    })""")
    assert cleared == {"ok": True}
    panel.locator("#add").click()
    panel.locator(".term input").first.fill("配信")
    panel.locator(".term input").last.fill("直播")
    panel.locator("#font").fill("30")
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    stored = panel.evaluate("() => chrome.storage.local.get(null)")
    assert stored["settings"]["fontSize"] == 30
    assert stored["settings"]["subtitleMode"] == "stable"
    assert stored["settings"]["glossary"] == [{"source": "配信", "target": "直播", "mode": "translate"}]
    assert list(stored) == ["settings"]
    panel.close()


@pytest.mark.parametrize("model", ["translategemma:12b", "translategemma:27b"])
def test_panel_offers_and_persists_translategemma_without_changing_default(browser, model):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    expect(panel.locator("#model-choice")).to_have_value("qwen2.5:14b")
    expect(panel.locator(f'#model-choice option[value="{model}"]')).to_have_count(1)
    panel.locator("#model-choice").select_option(model)
    expect(panel.locator("#model")).to_have_value(model)
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    panel.reload()
    expect(panel.locator("#model")).to_have_value(model)
    expect(panel.locator("#model-choice")).to_have_value(model)
    panel.close()


def test_panel_preserves_custom_model_and_syncs_manual_preset_names(browser):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    panel.locator("#model-choice").select_option("")
    panel.locator("#model").fill("qwen2.5:7b")
    expect(panel.locator("#model-choice")).to_have_value("")
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    panel.reload()
    expect(panel.locator("#model")).to_have_value("qwen2.5:7b")
    expect(panel.locator("#model-choice")).to_have_value("")
    panel.locator("#model").fill("translategemma:12b")
    expect(panel.locator("#model-choice")).to_have_value("translategemma:12b")
    panel.locator("#model-choice").select_option("qwen2.5:14b")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    panel.close()


@pytest.mark.parametrize("result", [
    {"type": "models", "models": ["custom:latest", "translategemma:27b"]},
    {"type": "models", "models": []},
    {"type": "error", "message": "Ollama unavailable"},
])
def test_panel_reads_models_on_demand_without_overwriting_unsaved_settings(browser, result):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    worker = next(item for item in browser.service_workers if item.url.endswith("background.js"))
    worker.evaluate("""(result) => {
        globalThis.modelQueries = 0;
        chrome.runtime.sendNativeMessage = async (host, command) => {
            if (command.type !== 'listModels') throw new Error('Unexpected native command');
            globalThis.modelQueries++;
            return result;
        };
    }""", result)
    panel.locator("#model").fill("unsaved:latest")
    status = panel.locator("#status").inner_text()
    assert worker.evaluate("() => globalThis.modelQueries") == 0
    panel.locator("#load-models").click()
    expect(panel.locator("#models-status")).to_contain_text(
        "讀取失敗" if result["type"] == "error" else
        ("已讀取 2 個模型" if result["models"] else "尚未安裝任何模型")
    )
    expect(panel.locator("#load-models")).to_be_enabled()
    expect(panel.locator("#model")).to_have_value("unsaved:latest")
    expect(panel.locator("#status")).to_have_text(status)
    assert worker.evaluate("() => globalThis.modelQueries") == 1
    if result["type"] == "error":
        expect(panel.locator("#error")).to_contain_text("Ollama unavailable")
        expect(panel.locator('#model-choice option[value="qwen2.5:14b"]')).to_have_count(1)
    else:
        assert panel.locator("#model-choice option").count() == len(result["models"]) + 1
        if result["models"]:
            panel.locator("#model-choice").select_option("custom:latest")
            expect(panel.locator("#model")).to_have_value("custom:latest")
            panel.get_by_role("button", name="儲存並套用設定").click()
            expect(panel.locator("#saved")).to_have_text("已儲存")
            stored = panel.evaluate("() => chrome.storage.local.get('settings')")
            assert stored["settings"]["model"] == "custom:latest"
    panel.close()


@pytest.mark.skipif(os.environ.get("LOCAL_NATIVE_INTEGRATION") != "1", reason="Requires installed native host.")
def test_panel_reads_real_ollama_models_without_starting_capture(browser):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    panel.locator("#load-models").click()
    expect(panel.locator("#models-status")).to_contain_text("已讀取", timeout=30000)
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    expect(panel.locator("#status")).to_have_text("尚未開始辨識")
    names = panel.locator("#model-choice option").evaluate_all("(options) => options.map(o => o.value)")
    assert "translategemma:12b" in names and "translategemma:27b" in names
    panel.close()


@pytest.mark.parametrize("language", ["en", "auto"])
def test_panel_persists_source_language_and_accepts_english_glossary(browser, language):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#source-language")).to_have_value("ja")
    panel.locator("#source-language").select_option(language)
    panel.locator("#add").click()
    panel.get_by_role("textbox", name="原文詞彙", exact=True).fill("SuperChat")
    panel.get_by_role("textbox", name="指定繁中", exact=True).fill("超級留言")
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    panel.reload()
    expect(panel.locator("#source-language")).to_have_value(language)
    expect(panel.get_by_role("textbox", name="原文詞彙", exact=True)).to_have_value("SuperChat")
    panel.close()


def test_panel_closing_filter_defaults_on_and_persists_opt_out(browser):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    expect(panel.get_by_role("checkbox", name="過濾容易幻聽的詞句（單獨字幕）")).to_be_checked()
    expect(panel.get_by_text("目前過濾「ご視聴ありがとうございました」與「次回予告」。", exact=False)).to_be_visible()
    expect(panel.locator("#filter-thank-you")).to_be_checked()
    panel.locator("#filter-thank-you").uncheck()
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    panel.reload()
    expect(panel.locator("#filter-thank-you")).not_to_be_checked()
    stored = panel.evaluate("() => chrome.storage.local.get('settings')")
    assert stored["settings"]["filterThankYou"] is False
    panel.close()


@pytest.fixture
def panel_events(browser):
    panel = browser.new_page()
    panel.add_init_script("""(() => {
        const connect = chrome.runtime.connect.bind(chrome.runtime);
        chrome.runtime.connect = (...args) => {
            const port = connect(...args);
            if (args[0]?.name === 'control') {
                const add = port.onMessage.addListener.bind(port.onMessage);
                port.onMessage.addListener = (listener) => {
                    globalThis.emitPanelEvent = listener;
                    add(listener);
                };
            }
            return port;
        };
    })();""")
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    yield panel
    panel.close()


def test_panel_history_updates_do_not_scroll_settings_or_interrupt_glossary_editing(panel_events):
    panel = panel_events
    panel.evaluate("""() => {
        for (let i = 0; i < 30; i++) emitPanelEvent({type:'caption',
            caption:{id:String(i), original:'原文', translation:'翻譯'}, dropped:0});
    }""")
    panel.locator("#add").click()
    field = panel.get_by_role("textbox", name="原文詞彙", exact=True)
    field.fill("正在編輯的詞彙")
    before = panel.evaluate("() => window.scrollY")
    panel.evaluate("""() => {
        emitPanelEvent({type:'caption',
            caption:{id:'new', original:'新原文', translation:''}, dropped:0});
        emitPanelEvent({type:'translation', id:'new', translation:'更新翻譯'.repeat(100)});
    }""")
    panel.wait_for_timeout(100)
    assert panel.evaluate("() => window.scrollY") == before
    expect(field).to_be_focused()
    expect(field).to_have_value("正在編輯的詞彙")
    assert panel.locator("#history").evaluate(
        "(el) => el.scrollHeight - el.clientHeight - el.scrollTop"
    ) <= 2
    panel.evaluate("() => window.scrollTo(0, 0)")
    panel.evaluate("""() => emitPanelEvent({type:'caption',
        caption:{id:'last', original:'最後原文', translation:'最後翻譯'}, dropped:0})""")
    panel.wait_for_timeout(100)
    assert panel.evaluate("() => window.scrollY") == 0


def test_panel_history_keeps_reading_position_when_new_captions_arrive(panel_events):
    panel = panel_events
    panel.evaluate("""() => {
        for (let i = 0; i < 30; i++) emitPanelEvent({type:'caption',
            caption:{id:String(i), original:'原文', translation:'翻譯'}, dropped:0});
        document.getElementById('history').scrollTop = 0;
    }""")
    panel.evaluate("""() => {
        emitPanelEvent({type:'caption',
            caption:{id:'new', original:'新原文', translation:''}, dropped:0});
        emitPanelEvent({type:'translation', id:'new', translation:'更新翻譯'.repeat(100)});
    }""")
    panel.wait_for_timeout(100)
    assert panel.locator("#history").evaluate("(el) => el.scrollTop") == 0


@pytest.mark.parametrize("phase", ["starting", "capturing", "stopping", "stopped", "error"])
def test_clear_button_remains_available_for_all_phases_and_without_captions(panel_events, phase):
    panel = panel_events
    panel.evaluate("""(phase) => emitPanelEvent({type:'state', state:{
        phase, message:'測試提示', current:null, dropped:0
    }})""", phase)
    expect(panel.locator("#clear-captions")).to_be_enabled()
    panel.locator("#clear-captions").click()
    expect(panel.locator("#error")).to_be_hidden()
    panel.locator("#clear-captions").click()
    expect(panel.locator("#error")).to_be_hidden()


@pytest.mark.parametrize("phase", ["starting", "capturing", "stopping", "stopped", "error"])
def test_cleared_overlay_hides_status_in_every_phase(browser, phase):
    page = browser.new_page()
    page.route("https://www.youtube.com/**", lambda route: route.fulfill(
        content_type="text/html", body="<div id='movie_player'><video></video></div>",
    ))
    page.goto("https://www.youtube.com/watch?v=clear_test")
    expect(page.locator("#local-live-subtitles")).to_have_count(1)
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(panel.locator("#model")).to_have_value("qwen2.5:14b")
    tab_id = panel.evaluate("""async () => {
        const tabs = await chrome.tabs.query({});
        return tabs.find(tab => tab.url?.includes('watch?v=clear_test')).id;
    }""")
    panel.evaluate("""async ({tabId, phase}) => {
        globalThis.overlayTest = {phase, message:'測試提示', overlayCleared:false,
            settings:{position:'bottom', opacity:0.7, fontSize:24, showOriginal:true, showTranslation:true},
            current:null};
        await chrome.tabs.sendMessage(tabId, {target:'overlay', type:'state', state:overlayTest});
    }""", {"tabId": tab_id, "phase": phase})
    assert page.locator("#local-live-subtitles").evaluate("(el) => !el.hidden")
    panel.evaluate("""async (tabId) => {
        overlayTest.overlayCleared = true;
        await chrome.tabs.sendMessage(tabId, {target:'overlay', type:'state', state:overlayTest});
        overlayTest.message = '後續狀態更新';
        await chrome.tabs.sendMessage(tabId, {target:'overlay', type:'state', state:overlayTest});
    }""", tab_id)
    assert page.locator("#local-live-subtitles").evaluate("(el) => el.hidden")
    page.close()
    panel.close()


def test_overlay_follows_youtube_player_dom_replacement(browser):
    page = browser.new_page()
    page.route("https://www.youtube.com/**", lambda route: route.fulfill(
        content_type="text/html",
        body="<!doctype html><html><body><div id='movie_player'><video></video></div></body></html>",
    ))
    page.goto("https://www.youtube.com/watch?v=local_test")
    expect(page.locator("#movie_player > #local-live-subtitles")).to_have_count(1)
    page.evaluate("""() => {
        const replacement = document.createElement('div');
        replacement.id = 'movie_player';
        document.getElementById('movie_player').replaceWith(replacement);
    }""")
    expect(page.locator("#movie_player > #local-live-subtitles")).to_have_count(1)
    page.close()


@pytest.mark.skipif(os.environ.get("LOCAL_NATIVE_INTEGRATION") != "1", reason="Requires installed native host.")
def test_chrome_can_launch_real_native_host(browser):
    panel = browser.new_page()
    panel.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    result = panel.evaluate("""() => new Promise((resolve) => {
        const port = chrome.runtime.connectNative('com.local.live_subtitles');
        const timeout = setTimeout(() => {
            port.disconnect(); resolve({ok:false, error:'Native startup timeout'});
        }, 90000);
        let done = false;
        port.onMessage.addListener((event) => {
            if (event.type === 'ready' || event.type === 'error') {
                done = true; clearTimeout(timeout);
                resolve({ok:event.type === 'ready', event}); port.disconnect();
            }
        });
        port.onDisconnect.addListener(() => {
            if (!done) { clearTimeout(timeout); resolve({ok:false, error:chrome.runtime.lastError?.message}); }
        });
        port.postMessage({type:'start', sessionId:'browser-native', glossary:[]});
    })""")
    assert result["ok"], result
    panel.close()


@pytest.mark.skipif(os.environ.get("LOCAL_NATIVE_INTEGRATION") != "1", reason="Requires installed native host.")
@pytest.mark.parametrize("mode", ["stable", "preview"])
@pytest.mark.parametrize("language,spoken", [("ja", "ja"), ("en", "en"), ("auto", "en"), ("auto", "ja")])
def test_real_single_tab_audio_to_bilingual_history(browser, tmp_path, mode, language, spoken):
    audio = tmp_path / "speech.wav"
    voice = "Microsoft Haruka Desktop" if spoken == "ja" else "Microsoft Zira Desktop"
    speech = (
        "皆さん、こんにちは。今日は新しいゲームを遊びます。よろしくお願いします。"
        if spoken == "ja" else
        "Hello, everyone. Today we are going to play a new game. Let's explore the world together."
    )
    escaped = json.dumps(speech, ensure_ascii=True).replace("'", "''")
    command = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SelectVoice('{voice}'); "
        f"$s.SetOutputToWaveFile('{audio}'); "
        f"$s.Speak((ConvertFrom-Json '{escaped}')); "
        "$s.Dispose()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", command], check=True)
    mixed = mixed_game_audio(decode_audio(str(audio)))
    encoded = io.BytesIO()
    with wave.open(encoded, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(16000)
        output.writeframes((mixed * 32767).astype("<i2").tobytes())
    wav = encoded.getvalue()
    audio.unlink()
    setup = browser.new_page()
    setup.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(setup.locator("#model")).to_have_value("qwen2.5:14b")
    setup.locator("#subtitle-mode").select_option(mode)
    setup.locator("#source-language").select_option(language)
    setup.get_by_role("button", name="儲存並套用設定").click()
    expect(setup.locator("#saved")).to_have_text("已儲存")
    setup.close()
    worker = next(item for item in browser.service_workers if item.url.endswith("background.js"))
    worker.evaluate("""() => {
        globalThis.testNative = [];
        const connect = chrome.runtime.connectNative.bind(chrome.runtime);
        chrome.runtime.connectNative = (...args) => {
            const port = connect(...args);
            port.onMessage.addListener((event) => globalThis.testNative.push(event));
            return port;
        };
    }""")

    def serve(route):
        if route.request.url.endswith("/local.wav"):
            route.fulfill(content_type="audio/wav", body=wav)
        else:
            route.fulfill(content_type="text/html", body=(
                "<!doctype html><html><body><div id='movie_player'>"
                "<video src='/local.wav' controls></video>"
                "<button id='play' onclick='document.querySelector(\"video\").play()'>Play</button>"
                "</div></body></html>"
            ))

    page = browser.new_page()
    page.route("https://www.youtube.com/**", serve)
    page.goto("https://www.youtube.com/watch?v=selected_audio_test")
    page.bring_to_front()
    debug = browser.browser.new_browser_cdp_session()
    targets = debug.send("Target.getTargets", {"filter": [{"type": "tab"}]})["targetInfos"]
    target = next(item["targetId"] for item in targets if item["url"] == page.url)
    with browser.expect_page(timeout=15000) as created:
        debug.send("Extensions.triggerAction", {"id": EXTENSION_ID, "targetId": target})
    # This invokes the real extension action, grants activeTab, and consumes tabCapture's stream ID.
    panel = created.value
    panel.wait_for_url(f"chrome-extension://{EXTENSION_ID}/panel.html")
    status_language = {"ja": "日文", "en": "英文", "auto": "自動（日文／英文）"}[language]
    expect(panel.locator("#status")).to_contain_text(f"正在辨識{status_language}", timeout=90000)
    expect(panel.locator("#active-mode")).to_contain_text("暫時雙語模式" if mode == "preview" else "穩定模式")
    panel.evaluate("""() => {
        globalThis.testStates = []; globalThis.historyEvents = [];
        const observer = chrome.runtime.connect({name:'control'});
        observer.onMessage.addListener((event) => {
            if (event.type === 'state' && event.state.current) {
                globalThis.testStates.push({...event.state.current, observedAt:performance.now()});
            }
            if (event.type === 'caption') globalThis.historyEvents.push(event.caption);
        });
    }""")
    expect(panel.locator("#clear-captions")).to_be_enabled()
    cleared = panel.evaluate("""() => chrome.runtime.sendMessage({
        target:'background', type:'clearCaptions'
    })""")
    assert cleared["ok"] is True
    page.wait_for_function("document.getElementById('local-live-subtitles').hidden")
    worker = next(item for item in browser.service_workers if item.url.endswith("background.js"))
    worker.evaluate("""() => {
        globalThis.testAudio = {chunks:0, peak:0};
        chrome.runtime.onMessage.addListener((message) => {
            if (message.type === 'audio') {
                const bytes = Uint8Array.from(atob(message.pcm), (c) => c.charCodeAt(0));
                const samples = new Int16Array(bytes.buffer);
                globalThis.testAudio.chunks++;
                for (const sample of samples) globalThis.testAudio.peak = Math.max(globalThis.testAudio.peak, Math.abs(sample));
            }
        });
    }""")

    other = browser.new_page()
    other.route("https://www.youtube.com/**", serve)
    other.goto("https://www.youtube.com/watch?v=other_audio_test")
    other.locator("#play").click()
    other.wait_for_timeout(9000)
    expect(panel.locator("#history li")).to_have_count(0)
    stats = worker.evaluate("() => globalThis.testAudio")
    assert stats["chunks"] >= 24 and stats["peak"] == 0, stats

    page.locator("#play").click()
    play_time = panel.evaluate("() => performance.now()")
    page.wait_for_timeout(4000)
    assert worker.evaluate("() => globalThis.testAudio.peak") > 100, worker.evaluate("() => globalThis.testAudio")
    expect(panel.locator("#history")).to_contain_text("ゲーム" if spoken == "ja" else "game", timeout=30000)
    expect(panel.locator("#history")).to_contain_text("遊戲", timeout=30000)
    panel.locator("#stop").click()
    expect(panel.locator("#retry")).to_be_enabled(timeout=30000)
    expect(panel.locator("#status")).to_contain_text("已停止")
    observations = panel.evaluate("() => ({states:globalThis.testStates, history:globalThis.historyEvents})")
    assert observations["history"]
    assert all(caption["final"] for caption in observations["history"])
    assert all(caption["sourceLanguage"] == spoken for caption in observations["history"])
    translated_ids = set()
    for caption in observations["states"]:
        if caption["id"] in translated_ids:
            assert caption["translation"], "Existing preview translation flashed back to a waiting placeholder."
        if caption["translation"]:
            translated_ids.add(caption["id"])
    finals = [caption for caption in observations["states"] if caption["final"]]
    native_events = worker.evaluate("() => globalThis.testNative")
    latency = (finals[0]["observedAt"] - play_time) / 1000
    print(json.dumps({
        "mode": mode, "language": language, "spoken": spoken, "firstCaptionSeconds": round(latency, 3),
        "nativeEvents": [
            {"type": event["type"], "sequence": event.get("sequence"), "original": event.get("original")}
            for event in native_events
        ],
    }, ensure_ascii=True))
    assert latency < 5
    previews = [caption for caption in observations["states"] if not caption["final"]]
    if mode == "stable":
        assert not previews
    else:
        assert any(caption["translation"] for caption in previews), observations
        for preview in previews:
            assert any(final["id"] == preview["id"] and final["revision"] > preview["revision"]
                       for final in finals)
    expect(panel.locator("#clear-captions")).to_be_enabled()
    captions = panel.locator("#history").inner_text()
    assert page.locator("#local-live-subtitles").evaluate("(element) => !element.hidden")
    panel.locator("#clear-captions").click()
    expect(panel.locator("#clear-captions")).to_be_enabled()
    page.wait_for_function("document.getElementById('local-live-subtitles').hidden")
    assert panel.locator("#history").inner_text() == captions
    stored_before_mode_change = panel.evaluate("() => chrome.storage.local.get('settings')")
    panel.locator("#subtitle-mode").select_option("stable" if mode == "preview" else "preview")
    next_language = "en" if language == "ja" else "ja"
    panel.locator("#source-language").select_option(next_language)
    panel.get_by_role("button", name="儲存並套用設定").click()
    expect(panel.locator("#saved")).to_have_text("已儲存")
    assert page.locator("#local-live-subtitles").evaluate("(element) => element.hidden")
    expect(panel.locator("#active-mode")).to_contain_text("暫時雙語模式" if mode == "preview" else "穩定模式")
    expect(panel.locator("#active-mode")).to_contain_text(status_language)
    panel.locator("#retry").click()
    expect(panel.locator("#status")).to_contain_text(
        f"正在辨識{'英文' if next_language == 'en' else '日文'}", timeout=90000,
    )
    page.wait_for_function("!document.getElementById('local-live-subtitles').hidden")
    expect(panel.locator("#active-mode")).to_contain_text("穩定模式" if mode == "preview" else "暫時雙語模式")
    expect(panel.locator("#clear-captions")).to_be_enabled()
    panel.locator("#stop").click()
    expect(panel.locator("#retry")).to_be_enabled(timeout=30000)
    stored = panel.evaluate("() => chrome.storage.local.get(null)")
    assert list(stored) == ["settings"]
    assert stored["settings"]["subtitleMode"] != stored_before_mode_change["settings"]["subtitleMode"]
    assert stored["settings"]["sourceLanguage"] == next_language
    page.close()
    other.close()
    panel.close()
    reopened = browser.new_page()
    reopened.goto(f"chrome-extension://{EXTENSION_ID}/panel.html")
    expect(reopened.locator("#model")).to_have_value("qwen2.5:14b")
    expect(reopened.locator("#history li")).to_have_count(0)
    reopened.close()
    debug.detach()
