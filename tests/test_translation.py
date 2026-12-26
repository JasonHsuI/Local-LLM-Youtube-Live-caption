import json

import httpx
import pytest

from companion.translation import Translator, build_messages, build_translategemma_messages, validate_glossary


@pytest.mark.parametrize("data,expected", [
    ({"models": [{"name": "custom:latest"}, {"name": "qwen2.5:14b"}, {"name": "custom:latest"}]},
     ["custom:latest", "qwen2.5:14b"]),
    ({"models": []}, []),
    ({}, None), ({"models": [{"name": ""}]}, None), ({"models": ["invalid"]}, None),
])
def test_installed_model_list_is_validated_and_deduplicated(data, expected):
    def handler(request):
        assert request.url.path == "/api/tags"
        assert request.url.host == "127.0.0.1"
        return httpx.Response(200, json=data)

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler))
    try:
        if expected is None:
            with pytest.raises(ValueError, match="model list"):
                translator.list_models()
        else:
            assert translator.list_models() == expected
    finally:
        translator.close()


def test_glossary_is_validated_and_preservation_is_explicit():
    glossary = validate_glossary([
        {"source": "配信", "target": "直播", "mode": "translate"},
        {"source": "推し", "target": "", "mode": "preserve"},
        {"source": "無関係", "target": "無關", "mode": "translate"},
    ])
    data = json.loads(build_messages("推しの配信です。", ["昨日も見た。"], glossary)[1]["content"])
    assert data["current"] == "推しの配信です。"
    assert data["previous"] == ["昨日も見た。"]
    assert data["glossary"] == [
        {"source": "配信", "target": "直播"}, {"source": "推し", "target": "推し"},
    ]


@pytest.mark.parametrize("value", [
    None, [{"source": "", "target": "x"}],
    [{"source": "a", "target": "", "mode": "translate"}],
    [{"source": "a", "target": "b"}, {"source": "a", "target": "c"}],
    [{"source": "a", "target": "b", "mode": "bad"}],
])
def test_invalid_glossary_has_explicit_error(value):
    with pytest.raises(ValueError):
        validate_glossary(value)


def test_translation_uses_local_endpoint_and_bounded_context():
    requests = []

    def handler(request):
        assert request.url.host == "127.0.0.1"
        assert request.url.port == 11434
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"message": {"content": '{"translation":"今天要玩遊戲。"}'}})

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler), trust_env=False,
    )
    try:
        for i in range(6):
            assert translator.translate(f"今日はゲームをします。{i}", []) == "今天要玩遊戲。"
        assert len(translator.context) == 4
        latest = json.loads(requests[-1]["messages"][1]["content"])
        assert len(latest["previous"]) == 4
        assert requests[-1]["stream"] is False
    finally:
        translator.close()


def test_empty_model_output_is_error_not_fallback():
    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        return httpx.Response(200, json={"message": {"content": '{"translation":""}'}})

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434",
        transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ValueError, match="empty"):
            translator.translate("こんにちは。", [])
        assert not translator.context
    finally:
        translator.close()


@pytest.mark.parametrize("metadata", [
    {"remote_model": "cloud-model", "remote_host": "https://ollama.com"},
    {"details": {"format": "gguf"}, "model_info": {}},
])
def test_remote_or_unverified_models_never_receive_subtitle_text(metadata):
    requests = []

    def handler(request):
        requests.append(request.url.path)
        return httpx.Response(200, json=metadata)

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ValueError):
            translator.translate("不應送到雲端的直播內容。", [])
        assert requests == ["/api/show"]
    finally:
        translator.close()


def test_preview_text_is_not_added_to_future_translation_context():
    prompts = []

    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        prompts.append(json.loads(json.loads(request.content)["messages"][1]["content"]))
        return httpx.Response(200, json={"message": {"content": '{"translation":"測試。"}'}})

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler),
    )
    try:
        translator.translate("先前已確認的句子", [])
        translator.translate("未完成的預覽", [], commit=False, timeout=8)
        translator.translate("完整後重新辨識的句子", [])
        assert prompts[-1]["previous"] == ["先前已確認的句子"]
        assert list(translator.context) == ["先前已確認的句子", "完整後重新辨識的句子"]
    finally:
        translator.close()


def test_normalization_converts_mixed_script_without_taiwan_vocabulary_replacement():
    translator = Translator()
    try:
        assert translator.normalize("这个遊戲已经开始，欢迎使用软件。", "", []) == (
            "這個遊戲已經開始，歡迎使用軟件。"
        )
        assert translator.normalize("大家好，今天要玩遊戲。", "", []) == "大家好，今天要玩遊戲。"
        assert translator.normalize("ゲーム / RTX 5090", "", []) == "ゲーム / RTX 5090"
    finally:
        translator.close()


def test_normalization_preserves_active_glossary_terms_literally_longest_first():
    translator = Translator()
    glossary = validate_glossary([
        {"source": "国", "target": "", "mode": "preserve"},
        {"source": "国広", "target": "", "mode": "preserve"},
        {"source": "キャラ", "target": "角色[A+B]", "mode": "translate"},
        {"source": "別名", "target": "游戏", "mode": "translate"},
    ])
    try:
        assert translator.normalize(
            "国広的游戏由角色[A+B]開始，国很大。", "国広とキャラ", glossary,
        ) == "国広的遊戲由角色[A+B]開始，国很大。"
        assert translator.normalize("游戏", "別名", glossary) == "游戏"
        assert translator.normalize("游戏", "無關內容", glossary) == "遊戲"
    finally:
        translator.close()


@pytest.mark.parametrize("commit", [False, True])
def test_both_preview_and_final_outputs_are_normalized_before_leaving_translator(commit):
    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        return httpx.Response(200, json={"message": {"content": '{"translation":"游戏已经开始。"}'}})

    translator = Translator()
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler),
    )
    try:
        assert translator.translate("ゲームが始まりました。", [], commit=commit) == "遊戲已經開始。"
        assert list(translator.context) == (["ゲームが始まりました。"] if commit else [])
    finally:
        translator.close()


def test_translategemma_prompt_keeps_only_current_text_in_translation_section():
    rules = validate_glossary([
        {"source": "架空の名前", "target": "", "mode": "preserve"},
        {"source": "配信", "target": "直播", "mode": "translate"},
        {"source": "無関係", "target": "不應出現", "mode": "translate"},
    ])
    messages = build_translategemma_messages("架空の名前の配信", ["昨日の話"], rules)
    assert len(messages) == 1 and messages[0]["role"] == "user"
    prompt = messages[0]["content"]
    assert prompt.endswith(":\n\n\n架空の名前の配信")
    assert "zh-Hant" in prompt and "not Cantonese" in prompt
    assert "昨日の話" in prompt and "Do not translate or repeat" in prompt
    assert '"target": "架空の名前"' in prompt and '"target": "直播"' in prompt
    assert "不應出現" not in prompt


def test_taiwan_character_normalization_keeps_eating_glyph_without_vocabulary_substitution():
    translator = Translator("translategemma:12b")
    try:
        assert translator.normalize("吃饭，软件。", "ご飯", []) == "吃飯，軟件。"
        assert translator.normalize("喫飯", "ご飯", []) == "吃飯"
    finally:
        translator.close()


@pytest.mark.parametrize("model", ["translategemma:12b", "translategemma:27b"])
@pytest.mark.parametrize("commit", [False, True])
def test_translategemma_plain_text_output_and_final_only_context(model, commit):
    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        body = json.loads(request.content)
        assert "format" not in body and "think" not in body
        assert len(body["messages"]) == 1
        assert body["model"] == model
        return httpx.Response(200, json={"message": {"content": "游戏已经开始。"}, "done_reason": "stop"})

    translator = Translator(model)
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler),
    )
    try:
        assert translator.translate("ゲームが始まりました。", [], commit=commit) == "遊戲已經開始。"
        assert list(translator.context) == (["ゲームが始まりました。"] if commit else [])
    finally:
        translator.close()


@pytest.mark.parametrize("content,reason", [("", "stop"), ("尚未完成", "length")])
def test_translategemma_invalid_outputs_do_not_commit_context(content, reason):
    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        return httpx.Response(200, json={"message": {"content": content}, "done_reason": reason})

    translator = Translator("translategemma:12b")
    translator.client.close()
    translator.client = httpx.Client(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler),
    )
    try:
        with pytest.raises(ValueError):
            translator.translate("こんにちは。", [])
        assert not translator.context
    finally:
        translator.close()


@pytest.mark.parametrize("model", ["qwen2.5:14b", "translategemma:12b", "translategemma:27b"])
def test_english_translation_prompt_keeps_glossary_and_final_only_mixed_language_context(model):
    prompts = []

    def handler(request):
        if request.url.path == "/api/show":
            return httpx.Response(200, json={"details": {"format": "gguf"}, "model_info": {"local": True}})
        prompts.append(json.loads(request.content)["messages"])
        content = "遊戲已經開始。" if model.startswith("translategemma") else '{"translation":"遊戲已經開始。"}'
        return httpx.Response(200, json={"message": {"content": content}})

    translator = Translator(model)
    translator.client.close()
    translator.client = httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(handler))
    rules = validate_glossary([{"source": "game", "target": "遊戲", "mode": "translate"}])
    try:
        translator.translate("先に行こう。", [], source_language="ja")
        translator.translate("The game", rules, source_language="en", commit=False)
        assert translator.translate("The game has started.", rules, source_language="en") == "遊戲已經開始。"
        assert list(translator.context) == ["先に行こう。", "The game has started."]
        if model.startswith("translategemma"):
            prompt = prompts[-1][0]["content"]
            assert "English (en) to Traditional Chinese" in prompt
            assert prompt.endswith("English text into Traditional Chinese:\n\n\nThe game has started.")
            assert '"target": "遊戲"' in prompt and "先に行こう。" in prompt
            assert '["先に行こう。", "The game"]' not in prompt
        else:
            assert "英文直播字幕翻譯員" in prompts[-1][0]["content"]
            data = json.loads(prompts[-1][1]["content"])
            assert data["previous"] == ["先に行こう。"]
            assert data["glossary"] == [{"source": "game", "target": "遊戲"}]
    finally:
        translator.close()


def test_unknown_translation_language_is_rejected_without_http_request():
    translator = Translator()
    try:
        with pytest.raises(ValueError, match="source language"):
            translator.translate("Hello.", [], source_language="auto")
    finally:
        translator.close()
