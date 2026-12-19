import io
import json
import urllib.error

import pytest

from jurytamper import openrouter
from jurytamper.openrouter import (
    chat, check_key, fetch_key_info, key_problem, load_env_file, model_id, prices, usage,
)
from jurytamper.runner import is_rate_limit, root_cause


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


# A made-up key, never a real one. A CI secret pasted with a line break at the end is the usual case.
MADE_UP = "made-up-key-0123456789"
REFUSED_KEY = (
    "OPENROUTER_API_KEY holds a character a key cannot have, such as a space or a line break in the middle, "
    "a quote or a backslash. Set it again"
)


def never_called(*args, **kwargs):
    pytest.fail("nothing may be asked of OpenRouter with this key")


@pytest.mark.parametrize("raw", [MADE_UP + "\n", f"  {MADE_UP}\r\n", f"\t{MADE_UP} "])
def test_read_key_drops_the_spaces_and_line_ends_around_the_key(monkeypatch, raw):
    monkeypatch.setenv("OPENROUTER_API_KEY", raw)
    assert openrouter.read_key() == MADE_UP
    assert openrouter.os.environ["OPENROUTER_API_KEY"] == MADE_UP  # LiteLLM reads the variable itself


@pytest.mark.parametrize("raw", [None, "", " \n"])
def test_read_key_gives_none_when_no_key_is_left(monkeypatch, raw):
    if raw is None:
        monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_API_KEY", raw)
    assert openrouter.read_key() is None


# a line break and a space in the middle, the two quotes, a backslash, and three characters
# outside printable ASCII
@pytest.mark.parametrize("inside", ["\n", " ", "'", '"', "\\", "\t", "\x7f", "é"])
def test_read_key_refuses_a_character_a_key_cannot_have(monkeypatch, inside):
    monkeypatch.setenv("OPENROUTER_API_KEY", f"made-up{inside}key-0123456789")
    with pytest.raises(ValueError) as raised:
        openrouter.read_key()
    assert str(raised.value) == REFUSED_KEY and "0123456789" not in str(raised.value)


def test_chat_sends_the_key_without_the_line_break_around_it(monkeypatch):
    seen = {}

    def fake_urlopen(request, timeout):
        seen["auth"] = request.get_header("Authorization")
        return reply({"choices": [{"message": {"content": "hi"}}]})

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP + "\n")
    assert chat("m", [], {}) == "hi"
    assert seen["auth"] == f"Bearer {MADE_UP}"


def test_chat_refuses_a_key_it_cannot_send_before_any_request(monkeypatch):
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", never_called)
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "made-up\nkey-0123456789")
    with pytest.raises(ValueError) as raised:
        chat("m", [], {})
    assert str(raised.value) == REFUSED_KEY


@pytest.mark.parametrize("base", [None, "http://127.0.0.1:9/v1"])
def test_check_key_refuses_a_key_with_a_line_break_inside_before_asking_openrouter(monkeypatch, base):
    if base is None:
        monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    else:
        monkeypatch.setenv("OPENROUTER_API_BASE", base)
    monkeypatch.setenv("OPENROUTER_API_KEY", "made-up\nkey-0123456789")
    monkeypatch.setattr(openrouter, "fetch_key_info", never_called)
    assert check_key(["openai/gpt-6-luna"]) == REFUSED_KEY


def test_usage_is_none_for_a_key_that_cannot_be_sent(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", "made-up\nkey-0123456789")
    monkeypatch.setattr(openrouter, "fetch_key_info", never_called)
    assert usage() is None


def test_hide_key_writes_the_key_as_key_wherever_it_shows(monkeypatch):
    text = f"Invalid header value b'Bearer {MADE_UP}\\n', and {MADE_UP} again"
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP + "\n")
    assert openrouter.hide_key(text) == "Invalid header value b'Bearer <key>\\n', and <key> again"
    monkeypatch.setenv("OPENROUTER_API_KEY", "made-up\nkey-0123456789")  # a key read_key refuses
    assert openrouter.hide_key("a made-up\nkey-0123456789 b") == "a <key> b"  # never raises
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert openrouter.hide_key(text) == text


def test_an_http_error_that_echoes_the_key_across_the_cut_shows_none_of_it(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)

    def echo(request, timeout):  # a proxy that echoes the request, the key across the 300th character
        raise urllib.error.HTTPError(request.full_url, 400, "Bad", {}, io.BytesIO(("x" * 290 + MADE_UP).encode()))

    monkeypatch.setattr(openrouter.urllib.request, "urlopen", echo)
    with pytest.raises(RuntimeError) as raised:
        chat("m", [], {})
    assert "made-up" not in str(raised.value) and "<key>" in str(raised.value)


def test_an_error_object_that_quotes_the_key_across_the_cut_shows_none_of_it(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)
    payload = {"error": {"code": 400, "message": "y" * 264 + MADE_UP}}
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", lambda r, timeout: reply(payload))
    with pytest.raises(RuntimeError) as raised:
        chat("m", [], {})
    assert "made-up" not in str(raised.value) and "<key>" in str(raised.value)


def error_with_the_code_last(code: int) -> dict:
    return {"error": {"message": "Rate limit exceeded", "metadata": {"raw": "x" * 400}, "code": code}}


def choice_error_with_the_code_last(code: int) -> dict:
    return {"choices": [{
        "finish_reason": "error",
        "message": {"role": "assistant", "content": None},
        "error": {"message": "Provider returned error", "metadata": {"raw": "x" * 400}, "code": code},
    }]}


@pytest.mark.parametrize(
    "payload, limited",
    [(error_with_the_code_last(429), True), (choice_error_with_the_code_last(429), True),
     (error_with_the_code_last(502), False), (choice_error_with_the_code_last(502), False)],
)
def test_is_rate_limit_reads_a_code_that_comes_after_a_long_message(monkeypatch, payload, limited):
    assert is_rate_limit(root_cause(raised_by_chat(monkeypatch, payload))) is limited


def test_hide_key_hides_the_credentials_of_a_proxy_address_too(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)
    monkeypatch.setenv("OPENROUTER_API_BASE", "https://team:pr0xy-pass@proxy.example/api/v1")
    shown = openrouter.hide_key("ConnectionError: https://team:pr0xy-pass@proxy.example/api/v1/chat/completions")
    assert "pr0xy-pass" not in shown and "team" not in shown
    assert "proxy.example/api/v1/chat/completions" in shown  # where the call went stays readable
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/v1")  # nothing to hide in it
    assert openrouter.hide_key("refused at http://127.0.0.1:9/v1") == "refused at http://127.0.0.1:9/v1"
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://[::1")  # an address urllib cannot read
    assert openrouter.hide_key("x") == "x"  # never raises


def test_hide_key_hides_a_percent_encoded_proxy_password_in_both_forms(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)
    monkeypatch.setenv("OPENROUTER_API_BASE", "https://team:pr%40xy-pass%21@proxy.example/api/v1")
    shown = openrouter.hide_key("as written pr%40xy-pass%21, and as a library decodes it pr@xy-pass!")
    assert "xy-pass" not in shown and shown.count("<credentials>") == 2


def test_hide_key_hides_the_longer_form_of_a_proxy_password_first(monkeypatch):
    # "abcdef%2525" decodes to "abcdef%25", its own start, so hiding the shorter form first
    # would leave the "25" after it in sight.
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)
    monkeypatch.setenv("OPENROUTER_API_BASE", "https://team:abcdef%2525@proxy.example/api/v1")
    assert openrouter.hide_key("refused abcdef%2525 here") == "refused <credentials> here"


def test_read_key_writes_the_variable_only_when_it_changes(monkeypatch):
    writes = []

    class Recording(dict):
        def __setitem__(self, name, value):
            writes.append(name)
            super().__setitem__(name, value)

    environ = Recording(OPENROUTER_API_KEY=MADE_UP)
    monkeypatch.setattr(openrouter.os, "environ", environ)
    assert openrouter.read_key() == MADE_UP
    assert "OPENROUTER_API_KEY" not in writes  # the threads of a run all read it, an equal value is left alone
    environ["OPENROUTER_API_KEY"] = MADE_UP + "\n"
    writes.clear()
    assert openrouter.read_key() == MADE_UP and writes == ["OPENROUTER_API_KEY"]
