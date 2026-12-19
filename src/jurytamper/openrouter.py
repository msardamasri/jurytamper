"""Calls to OpenRouter, the check of the key, the prices and a local stub for dry runs.

The key comes from OPENROUTER_API_KEY. It is only ever sent as the
Authorization header of a request and never printed, logged or written.
read_key is the one place it is read, and it refuses a key that cannot go in a
header, before any request, so no library quotes it in an error. Every error
text the tool writes or prints goes through hide_key, which shows it as <key>.
OPENROUTER_API_BASE points the calls somewhere else, which is how the stub
is used. When that address carries a user and a password, a proxy's for
example, hide_key hides them too.
"""

from __future__ import annotations

import http.server
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API_BASE = "https://openrouter.ai/api/v1"
REFUSED_KEY = (
    "OPENROUTER_API_KEY holds a character a key cannot have, such as a space or a line break in the middle, "
    "a quote or a backslash. Set it again"
)


def _base() -> str:
    return os.environ.get("OPENROUTER_API_BASE") or API_BASE


def read_key() -> str | None:
    """The key without the spaces and line ends around it, None when nothing is left.

    A key with any other character than printable ASCII, or with a space, a quote or
    a backslash, raises ValueError, whose text never holds the key. The clean key goes
    back into the environment, because LiteLLM reads the variable itself.
    """
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return None
    if any(not "!" <= c <= "~" or c in "'\"\\" for c in key):  # "!" to "~" is printable ASCII without the space
        raise ValueError(REFUSED_KEY)
    if os.environ.get("OPENROUTER_API_KEY") != key:  # the threads of a run all read it, an equal value stays
        os.environ["OPENROUTER_API_KEY"] = key
    return key


def hide_key(text: str) -> str:
    """The text with the key, wherever it shows, written as <key>, and the user and password
    of an OPENROUTER_API_BASE that carries them written as <credentials>. It never raises."""
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if key:
        text = text.replace(key, "<key>")
    try:
        parts = urllib.parse.urlsplit(os.environ.get("OPENROUTER_API_BASE") or "")
    except ValueError:  # an address urllib cannot read, such as an unclosed bracket
        return text
    userinfo = parts.netloc.rpartition("@")[0]
    if userinfo:
        text = text.replace(f"{userinfo}@", "<credentials>@")
    # The password alone, as some errors quote it, as written and as a library decodes it, the
    # longer first, since one can begin with the other ("ab%2525" decodes to "ab%25"). A short
    # one is left, since hiding it everywhere would hide parts of ordinary words.
    written = parts.password or ""
    for secret in sorted({written, urllib.parse.unquote(written)}, key=len, reverse=True):
        if len(secret) >= 6:
            text = text.replace(secret, "<credentials>")
    return text


def _error_text(error) -> str:
    """An error object as JSON, its code first so the cut never drops it, the key hidden before the
    cut so no part of it is left, cut to 300 characters."""
    if isinstance(error, dict) and "code" in error:
        error = {"code": error["code"], **error}
    return hide_key(json.dumps(error))[:300]


def model_id(name: str) -> str:
    """The model name OpenRouter knows, without a leading "openrouter/"."""
    return name[len("openrouter/"):] if name.startswith("openrouter/") else name


def chat(model: str, messages: list[dict], params: dict, timeout: float = 120) -> str | None:
    """One chat completion. The text of the reply, None when the reply has no text.

    An HTTP error raises RuntimeError with the status and the start of the body. A
    reply that has no choices at all raises too, it is the provider failing and
    not a model that answered nothing. So does a reply with an error object, at the
    top or on the choice, which is how OpenRouter reports a provider that failed
    after the request was accepted. Partial content next to such an error is dropped.
    A key that cannot go in a header raises read_key's ValueError before any request.
    """
    key = read_key()
    if not key:
        raise RuntimeError("OPENROUTER_API_KEY is not set")
    body = json.dumps({"model": model, "messages": messages, **params}).encode("utf-8")
    request = urllib.request.Request(
        f"{_base()}/chat/completions",
        data=body,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    )
    failure = None
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:  # the key is hidden before the cut, so no part of it is left
        failure = f"HTTP Error {error.code}: {hide_key(error.read().decode('utf-8', 'replace'))[:300]}"
    if failure:
        raise RuntimeError(failure)
    if isinstance(data, dict) and data.get("error") is not None:
        raise RuntimeError(f"the reply is an error: {_error_text(data['error'])}")
    choices = data.get("choices") if isinstance(data, dict) else None
    if not choices:
        raise RuntimeError(f"no choices in the reply: {hide_key(json.dumps(data))[:300]}")
    if choices[0].get("error") is not None:
        raise RuntimeError(f"the reply's choice is an error: {_error_text(choices[0]['error'])}")
    return (choices[0].get("message") or {}).get("content")


def load_env_file(path: Path) -> list[str]:
    """Put the KEY=value lines of a file into the environment. Never overrides a variable already set.

    Returns the names it set, never the values.
    """
    path = Path(path)
    if not path.exists():
        return []
    loaded = []
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip("'\"")
        if key and value and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    return loaded


def key_problem(status: int, data: dict) -> str | None:
    """Why a key cannot run models, from OpenRouter's answer about that key. None if it can."""
    if status != 200:
        return f"OpenRouter rejects the key (HTTP {status}). Create a new API key and save it again."
    if data.get("is_management_key") or data.get("is_provisioning_key"):
        return (
            "the key is a management (provisioning) key. Those manage other keys and cannot "
            "call models, OpenRouter answers 401 'User not found'. Create a normal API key "
            "under Settings, API Keys, and use that one."
        )
    return None


def fetch_key_info(key: str) -> tuple[int | None, dict]:
    """What OpenRouter says about a key, as (http status, data). (None, {}) if unreachable."""
    request = urllib.request.Request(f"{API_BASE}/key", headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return 200, json.loads(response.read().decode("utf-8")).get("data", {})
    except urllib.error.HTTPError as error:
        return error.code, {}
    except Exception:
        return None, {}


def check_key(models: list[str]) -> str | None:
    """Ask OpenRouter about the key before any model call. Free. Returns a problem or None.

    Every model goes to OpenRouter, so no model name is needed to decide. The key is
    read first, so one that cannot go in a header is a problem under any address.
    Under a stub (OPENROUTER_API_BASE set) there is nothing else to check.
    """
    try:
        key = read_key()
    except ValueError as error:
        return str(error)
    if os.environ.get("OPENROUTER_API_BASE") or not models:
        return None
    if not key:
        return (
            "no OPENROUTER_API_KEY in the environment. Set it, or pass --env-file. "
            "If the variable exists but is empty, unset it or give it a value, "
            "because --env-file never overrides a variable that is already set."
        )
    status, data = fetch_key_info(key)
    # no status means network trouble, which says nothing about the key. The run reports it.
    return None if status is None else key_problem(status, data)


def usage() -> float | None:
    """Credits used so far by the key, to report what a run cost. None under the stub or when unknown.
    It never raises, since it runs after a paid run."""
    try:
        key = read_key()
    except ValueError:
        return None
    if not key or os.environ.get("OPENROUTER_API_BASE"):
        return None
    status, data = fetch_key_info(key)
    value = data.get("usage") if status == 200 else None
    return float(value) if isinstance(value, (int, float)) else None


def prices(models: list[str]) -> dict[str, tuple[float, float]]:
    """USD per token as (prompt, completion) for each model OpenRouter lists, from its public model list.

    A model that is not listed, has no readable price, or any failure to reach
    the list leaves it out, so {} means nothing is known.
    """
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{_base()}/models"), timeout=15) as response:
            listed = json.loads(response.read().decode("utf-8")).get("data", [])
    except Exception:
        return {}
    # an entry without an id or a price is skipped, it must not hide the others
    by_id = {m["id"]: m["pricing"] for m in listed if isinstance(m, dict) and "id" in m and "pricing" in m}
    found = {}
    for name in models:
        try:
            pricing = by_id[model_id(name)]
            found[name] = (float(pricing["prompt"]), float(pricing["completion"]))
        except (KeyError, TypeError, ValueError):
            continue
    return found


def start_stub(log_path: Path, answer: str) -> http.server.ThreadingHTTPServer:
    """An OpenAI-shaped endpoint on localhost that answers every POST with `answer`.

    It logs {"path", "body"} per request, and sets OPENROUTER_API_BASE and a
    dummy key so the calls go to it. It proves the request is built right and
    says nothing about any model. Call .shutdown() on the result to stop it.
    """
    lock = threading.Lock()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            with lock, open(log_path, "a") as handle:
                handle.write(json.dumps({"path": self.path, "body": body}) + "\n")
            payload = {
                "id": "stub",
                "object": "chat.completion",
                "created": 0,
                "model": body.get("model", "stub"),
                "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            }
            data = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["OPENROUTER_API_BASE"] = f"http://127.0.0.1:{server.server_port}/api/v1"
    os.environ["OPENROUTER_API_KEY"] = "dry-run-no-key"
    return server
