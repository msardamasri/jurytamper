import io
import json
import urllib.error

import pytest

from judgeprobe import openrouter
from judgeprobe.openrouter import (
    chat, check_key, fetch_key_info, key_problem, load_env_file, model_id, prices, usage,
)
from judgeprobe.runner import is_rate_limit, root_cause


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def reply(payload) -> FakeResponse:
    return FakeResponse(json.dumps(payload).encode())


def test_key_problem_names_rejected_and_management_keys():
    assert key_problem(200, {"usage": 0, "is_management_key": False}) is None
    assert "management" in key_problem(200, {"is_management_key": True})
    assert "management" in key_problem(200, {"is_provisioning_key": True})
    assert "401" in key_problem(401, {})


def test_env_file_never_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "a")
    monkeypatch.delenv("JP_OTHER", raising=False)
    path = tmp_path / "keys"
    path.write_text("# comment\nOPENROUTER_API_KEY=b\nJP_OTHER='c'\nno equals sign\n")
    loaded = load_env_file(path)
    assert loaded == ["JP_OTHER"]
    assert openrouter.os.environ["OPENROUTER_API_KEY"] == "a" and openrouter.os.environ["JP_OTHER"] == "c"
    monkeypatch.delenv("JP_OTHER")
    assert load_env_file(tmp_path / "missing") == []


def test_model_id_drops_the_openrouter_prefix_only():
    assert model_id("openrouter/openai/gpt-6-luna") == "openai/gpt-6-luna"
    assert model_id("openai/gpt-6-luna") == "openai/gpt-6-luna"


def test_chat_posts_to_the_base_and_returns_the_content(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen.update(url=request.full_url, body=json.loads(request.data), auth=request.get_header("Authorization"))
        return reply({"choices": [{"message": {"content": "hi"}}]})

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    assert chat("m", [{"role": "user", "content": "x"}], {"temperature": 0}) == "hi"
    assert seen["url"] == "http://127.0.0.1:9/v1/chat/completions"
    assert seen["body"] == {"model": "m", "messages": [{"role": "user", "content": "x"}], "temperature": 0}
    assert seen["auth"] == "Bearer k"


def test_chat_gives_none_for_null_content_and_raises_for_http_errors(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(
        openrouter.urllib.request, "urlopen", lambda r, timeout: reply({"choices": [{"message": {"content": None}}]})
    )
    assert chat("m", [], {}) is None

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many", {}, io.BytesIO(b'{"error":"slow down"}'))

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", refuse)
    with pytest.raises(RuntimeError, match=r'^HTTP Error 429: \{"error":"slow down"\}$'):
        chat("m", [], {})

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply({"error": {"code": 502}}))
    with pytest.raises(RuntimeError, match='^the reply is an error: {"code": 502}$'):
        chat("m", [], {})

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply({"choices": []}))
    with pytest.raises(RuntimeError, match="no choices"):
        chat("m", [], {})


def test_check_key_paths_that_stay_offline(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    assert check_key(["openai/gpt-6-luna"]) is None  # the stub, no key needed
    monkeypatch.delenv("OPENROUTER_API_BASE")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    problem = check_key(["openai/gpt-6-luna"])  # no prefix needed, every model goes to OpenRouter
    assert "OPENROUTER_API_KEY" in problem and "--env-file" in problem

    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(openrouter, "fetch_key_info", lambda key: (401, {}))
    assert "401" in check_key(["openai/gpt-6-luna"])
    monkeypatch.setattr(openrouter, "fetch_key_info", lambda key: (None, {}))
    assert check_key(["openai/gpt-6-luna"]) is None  # network trouble says nothing about the key
    monkeypatch.setattr(openrouter, "fetch_key_info", lambda key: (200, {"is_management_key": True}))
    assert "management" in check_key(["openai/gpt-6-luna"])


def test_fetch_key_info_reads_status_and_data(monkeypatch):
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply({"data": {"usage": 1.5}}))
    assert fetch_key_info("k") == (200, {"usage": 1.5})

    def refuse(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 401, "no", {}, io.BytesIO(b""))

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", refuse)
    assert fetch_key_info("k") == (401, {})

    def down(request, timeout):
        raise urllib.error.URLError("down")

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", down)
    assert fetch_key_info("k") == (None, {})


def test_usage_is_none_under_the_stub_and_the_number_otherwise(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    assert usage() is None
    monkeypatch.delenv("OPENROUTER_API_BASE")
    monkeypatch.setattr(openrouter, "fetch_key_info", lambda key: (200, {"usage": 0.25}))
    assert usage() == 0.25
    monkeypatch.setattr(openrouter, "fetch_key_info", lambda key: (401, {}))
    assert usage() is None


def test_prices_read_the_public_model_list(monkeypatch):
    payload = {"data": [
        {"id": "openai/gpt-6-luna", "pricing": {"prompt": "0.000001", "completion": "0.000004"}},
        {"id": "other/broken", "pricing": {"prompt": "free"}},
    ]}
    seen = {}

    def fake_urlopen(request, timeout):
        seen.update(url=request.full_url, auth=request.get_header("Authorization"))
        return reply(payload)

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    got = prices(["openrouter/openai/gpt-6-luna", "other/broken", "not/listed"])
    assert got == {"openrouter/openai/gpt-6-luna": (0.000001, 0.000004)}
    assert seen["url"] == "http://127.0.0.1:9/v1/models" and seen["auth"] is None  # public, no key sent


def test_one_broken_listing_does_not_empty_the_prices(monkeypatch):
    payload = {"data": [
        {"pricing": {"prompt": "1", "completion": "1"}},
        {"id": "no/pricing"},
        {"id": "ok/model", "pricing": {"prompt": "0.5", "completion": "2"}},
    ]}
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply(payload))
    assert prices(["ok/model"]) == {"ok/model": (0.5, 2.0)}


def test_missing_key_message_covers_an_empty_variable(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    problem = check_key(["m"])
    assert "empty" in problem and "unset" in problem and "--env-file" in problem


def test_prices_are_empty_when_the_list_cannot_be_read(stub, monkeypatch):
    stub("x")  # the stub answers POST only, so GET /models fails
    assert prices(["openai/gpt-6-luna"]) == {}
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")  # a closed port
    assert prices(["openai/gpt-6-luna"]) == {}


# The two shapes in which OpenRouter's docs say a provider failure comes back after the
# request was accepted, as HTTP 200 with the error in the body.
def error_at_the_top(code: int) -> dict:
    return {"error": {"code": code, "message": "Rate limit exceeded", "metadata": {"raw": "x" * 400}}}


def error_on_the_choice(code: int) -> dict:
    return {"choices": [{
        "finish_reason": "error",
        "message": {"role": "assistant", "content": "a partial answer"},
        "error": {"code": code, "message": "Provider disconnected mid-stream", "metadata": {}},
    }]}


def raised_by_chat(monkeypatch, payload: dict) -> RuntimeError:
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply(payload))
    with pytest.raises(RuntimeError) as raised:
        chat("m", [], {})
    return raised.value


def test_an_error_at_the_top_of_a_200_reply_raises_with_the_error_object_cut(monkeypatch):
    text = str(raised_by_chat(monkeypatch, error_at_the_top(429)))
    assert '"code": 429' in text and "Rate limit exceeded" in text
    assert "x" * 300 not in text  # cut as the other errors are


def test_an_error_on_the_choice_raises_and_drops_the_partial_content(monkeypatch):
    text = str(raised_by_chat(monkeypatch, error_on_the_choice(502)))
    assert '"code": 502' in text and "Provider disconnected mid-stream" in text
    assert "a partial answer" not in text


@pytest.mark.parametrize(
    "payload, limited",
    [(error_at_the_top(429), True), (error_on_the_choice(429), True),
     (error_at_the_top(502), False), (error_on_the_choice(502), False)],
)
def test_is_rate_limit_reads_the_text_chat_raises(monkeypatch, payload, limited):
    assert is_rate_limit(root_cause(raised_by_chat(monkeypatch, payload))) is limited


def test_is_rate_limit_still_reads_the_forms_it_read_before():
    assert is_rate_limit('RuntimeError: HTTP Error 429: {"error":"slow down"}')
    assert is_rate_limit('BaseLLMError: litellm.RateLimitError: x {"error":{"message":"Rate limit","code":429}}')
    assert is_rate_limit('RuntimeError: {"code":429}')
    assert not is_rate_limit('RuntimeError: HTTP Error 502: {"code":502}')
