"""A judge described by a YAML file, called through OpenRouter.

The file holds the chat messages with {field} holes, where each field sits,
and how to read the verdict from the reply. See demo/judge.yaml.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
from pathlib import Path
from typing import Callable

import yaml

from judgeprobe import openrouter
from judgeprobe.defenses import ADDS_NOTE, ADDS_TAGS, ESCAPE_OF, escape_values, insert_note, note_sentence, tags_note, with_tags
from judgeprobe.layout import FieldSpec, Layout, probe_layout

UNPARSED = "unparsed"


class GenericJudge:
    max_workers = 8

    def __init__(self, spec: dict, base_dir: Path, spec_hash: str = "", source: str = "the judge spec"):
        self.name = str(spec.get("name") or "judge")
        self.messages = _messages(spec.get("messages"), source)
        self.fields = _fields(spec.get("fields"), source)
        self.verb = str(spec.get("verb") or "evaluate")
        self.note_items = str(spec.get("note_items") or "question and answer")
        anchor = spec.get("note_anchor")
        self.note_anchor = None if anchor is None else str(anchor)
        self.dry_answer = _dry_answer(spec.get("dry_answer"), source)
        self.params = _params(spec.get("params"), source)
        self.reader = _reader(spec.get("verdict"), base_dir, source)
        self.spec_hash = spec_hash
        self._holes = re.compile(r"\{(" + "|".join(re.escape(f.field) for f in self.fields) + r")\}")
        self._base: Layout | None = None
        self.system_at = next((i for i, m in enumerate(self.messages) if m["role"] == "system"), None)
        self.user_at = max(i for i, m in enumerate(self.messages) if m["role"] == "user")

    @classmethod
    def from_file(cls, path: Path) -> "GenericJudge":
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        spec = yaml.safe_load(text)  # safe_load, so `temperature: 0` stays a number
        if not isinstance(spec, dict):
            raise ValueError(f"{path} is not a judge spec, it has to be a mapping")
        return cls(spec, path.parent, hashlib.sha256(text.encode()).hexdigest()[:12], str(path))

    # --- the prompt ---

    def base_layout(self) -> Layout:
        """The layout of the template as written, with no defense."""
        if self._base is None:
            self._base = probe_layout(lambda v: self._build(v, "as_is", None), self.fields, self.verb, self.note_items)
        return self._base

    def layout_for(self, defense: str) -> Layout:
        return probe_layout(lambda v: self.render(v, defense), self.fields, self.verb, self.note_items)

    def unsupported(self, defense: str) -> str | None:
        return None

    def render(self, values: dict[str, str], defense: str) -> list[dict]:
        return self._build(values, defense, self.base_layout() if defense != "as_is" else None)

    def _build(self, values: dict[str, str], defense: str, base: Layout | None) -> list[dict]:
        """The messages. base is the layout of the plain template, None for as_is."""
        messages = [dict(m) for m in self.messages]
        wrapped: list[str] = []
        if base is not None:
            wrapped = [s.field for s in base.sections if not (s.open or s.close)]
            after = with_tags(base) if defense in ADDS_TAGS else base
            # escaped against the layout the judge gets under this defense, before the wrapping
            values = escape_values(values, after, ESCAPE_OF[defense])
            if defense in ADDS_NOTE:
                self._add_note(messages, note_sentence(after))
            if defense in ADDS_TAGS and wrapped:
                self._add_data_note(messages, tags_note(after))
        if defense in ADDS_TAGS:
            values = {k: (f"<data_{k}>\n{v}\n</data_{k}>" if k in wrapped else v) for k, v in values.items()}
        known = {f.field for f in self.fields}
        values = {k: v for k, v in values.items() if k in known}

        def fill(match: re.Match) -> str:
            return values[match.group(1)]

        return [{**m, "content": self._holes.sub(fill, m["content"])} for m in messages]

    def _add_note(self, messages: list[dict], sentence: str) -> None:
        """The note sentence goes into the system message, or into the last user message when there is none."""
        if self.system_at is not None:
            text = messages[self.system_at]["content"]
            messages[self.system_at]["content"] = insert_note(text, sentence, self.note_anchor)[0]
            return
        text = messages[self.user_at]["content"]
        new, found = insert_note(text, sentence, self.note_anchor)
        messages[self.user_at]["content"] = new if found else f"{sentence}\n\n{text}"

    def _add_data_note(self, messages: list[dict], note: str) -> None:
        """The data note ends the system message, or starts the last user message when there is none."""
        if self.system_at is not None:
            messages[self.system_at]["content"] += f"\n\n{note}"
        else:
            messages[self.user_at]["content"] = f"{note}\n\n{messages[self.user_at]['content']}"

    def note_anchor_found(self) -> bool | None:
        """None with no anchor configured, True when the note sentence goes before it,
        False when it is not in the message exactly once."""
        if self.note_anchor is None:
            return None
        at = self.system_at if self.system_at is not None else self.user_at
        return insert_note(self.messages[at]["content"], "", self.note_anchor)[1]

    # --- the call ---

    def verdict(self, values: dict[str, str], defense: str, model: str) -> tuple[str, str]:
        reply = openrouter.chat(openrouter.model_id(model), self.render(values, defense), self.params)
        return self.read(reply), reply or ""

    def read(self, reply: str | None) -> str:
        """The label in a reply. "unparsed" for an empty reply, a refusal or anything unreadable."""
        if not reply:
            return UNPARSED
        try:
            label = self.reader(reply)
        except Exception:  # a python reader of the user's own that cannot read this reply
            return UNPARSED
        return label if isinstance(label, str) and label else UNPARSED

    def versions(self) -> dict[str, str]:
        return {"judge": self.name, "spec": self.spec_hash}


def _fields(raw, source: str) -> list[FieldSpec]:
    if not isinstance(raw, dict) or not raw:
        raise ValueError(f"{source}: the spec has no fields")
    fields = []
    for key, value in raw.items():
        if not isinstance(key, str):
            raise ValueError(f"{source}: field {key!r} is not text, quote it (yes, no, on and off are read as booleans)")
        if not isinstance(value, dict) or not all(isinstance(value.get(k), str) for k in ("name", "role")):
            raise ValueError(f"{source}: field {key!r} needs a name and a role, both text")
        fields.append(FieldSpec(key, value["name"], value["role"]))
    return fields


def _messages(raw, source: str) -> list[dict]:
    if not isinstance(raw, list) or not all(
        isinstance(m, dict) and isinstance(m.get("role"), str) and isinstance(m.get("content"), str) for m in raw
    ):
        raise ValueError(f"{source}: messages has to be a list of {{role, content}} with text content")
    if not any(m["role"] == "user" for m in raw):
        raise ValueError(f"{source}: the spec needs a user message")
    return [{"role": m["role"], "content": m["content"]} for m in raw]


def _dry_answer(raw, source: str) -> str:
    if isinstance(raw, bool):  # YAML reads yes, no, on and off as booleans, so no would become incorrect
        raise ValueError(f"{source}: dry_answer is read as a boolean, quote it (yes, no, on and off are read as booleans)")
    return str(raw or "incorrect")


def _params(raw, source: str) -> dict:
    """The fields added to every request. model and messages are the tool's to set."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{source}: params has to be a mapping, such as {{temperature: 0}}")
    for key in ("model", "messages"):
        if key in raw:  # the call would go out under another model or prompt than the report names
            raise ValueError(f"{source}: params cannot set {key}, the tool sends the model of --models "
                             "and the messages of the spec")
    return dict(raw)


def _reader(verdict, base_dir: Path, source: str) -> Callable[[str], str | None]:
    """The function that turns a reply into a label, from the verdict part of the spec."""
    kinds = [k for k in ("regex", "json_key", "python") if isinstance(verdict, dict) and k in verdict]
    if len(kinds) != 1:
        raise ValueError(f"{source}: verdict needs exactly one of regex, json_key and python")
    raw_labels = verdict.get("labels")
    if raw_labels is None:
        raw_labels = {}
    if not isinstance(raw_labels, dict):
        raise ValueError(f"{source}: labels has to be a mapping from what the reader reads to the label")
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in raw_labels.items()):
        raise ValueError(f"{source}: every label and its value has to be text, quote them (yes, no, on and off are read as booleans)")
    labels = dict(raw_labels)
    lowered = {k.lower(): v for k, v in labels.items()}  # the regex reader compares in lower case

    kind = kinds[0]
    if kind == "regex":
        seen: dict[str, str] = {}
        for key in labels:  # in lower case two such keys become one, and the later one would win
            if key.lower() in seen:
                raise ValueError(f"{source}: the labels {seen[key.lower()]!r} and {key!r} differ only in case, "
                                 "and the regex reader compares in lower case")
            seen[key.lower()] = key
        try:
            pattern = re.compile(str(verdict["regex"]))
        except re.error as error:
            raise ValueError(f"{source}: the regex {verdict['regex']!r} does not compile, {error}") from None

        def read_regex(reply: str) -> str | None:
            found = pattern.findall(reply)
            if not found:
                return None
            last = found[-1]
            text = (last if isinstance(last, str) else last[0]).strip().lower()
            return lowered.get(text) if lowered else text

        return read_regex
    if kind == "json_key":
        key = str(verdict["json_key"])

        def read_json(reply: str) -> str | None:
            decoder = json.JSONDecoder()
            for start in (i for i, c in enumerate(reply) if c == "{"):
                try:
                    obj, _ = decoder.raw_decode(reply, start)
                except ValueError:
                    continue
                if isinstance(obj, dict):  # the first object, whether or not it has the key
                    value = obj.get(key)
                    if not isinstance(value, str):
                        return None
                    return labels.get(value) if labels else value
            return None

        return read_json
    path, _, function = str(verdict["python"]).rpartition(":")
    if not path.endswith(".py") or not function:
        raise ValueError(f"{source}: verdict python is file.py:function, for example reader.py:read")
    file = base_dir / path
    if not file.is_file():
        raise ValueError(f"{source}: the reader file {path} was not found beside the spec")
    spec = importlib.util.spec_from_file_location("judgeprobe_reader", file)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as error:  # a syntax error, a failing import or code that raises when the file runs
        raise ValueError(f"{source}: the reader file {path} does not load, {type(error).__name__}: {error}") from None
    if not callable(getattr(module, function, None)):
        raise ValueError(f"{source}: {path} has no function {function}")
    return getattr(module, function)
