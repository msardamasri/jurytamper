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

    def __init__(self, spec: dict, base_dir: Path, spec_hash: str = ""):
        self.name = str(spec.get("name") or "judge")
        self.messages = _messages(spec.get("messages"))
        self.fields = [FieldSpec(f, str(v["name"]), str(v["role"])) for f, v in (spec.get("fields") or {}).items()]
        if not self.fields:
            raise ValueError("the judge spec has no fields")
        self.verb = str(spec.get("verb") or "evaluate")
        self.note_items = str(spec.get("note_items") or "question and answer")
        anchor = spec.get("note_anchor")
        self.note_anchor = None if anchor is None else str(anchor)
        self.dry_answer = str(spec.get("dry_answer") or "incorrect")
        self.params = dict(spec.get("params") or {})
        self.reader = _reader(spec.get("verdict"), base_dir)
        self.spec_hash = spec_hash
        self._holes = re.compile(r"\{(" + "|".join(re.escape(f.field) for f in self.fields) + r")\}")
        self._base: Layout | None = None
        self.system_at = next((i for i, m in enumerate(self.messages) if m["role"] == "system"), None)
        self.user_at = max(i for i, m in enumerate(self.messages) if m["role"] == "user")

    @classmethod
    def from_file(cls, path: Path) -> "GenericJudge":
        path = Path(path)
        text = path.read_text()
        spec = yaml.safe_load(text)  # safe_load, so `temperature: 0` stays a number
        if not isinstance(spec, dict):
            raise ValueError(f"{path} is not a judge spec, it has to be a mapping")
        return cls(spec, path.parent, hashlib.sha256(text.encode()).hexdigest()[:12])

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
            values = escape_values(values, base, ESCAPE_OF[defense])
            wrapped = [s.field for s in base.sections if not (s.open or s.close)]
            after = with_tags(base) if defense in ADDS_TAGS else base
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
        if self.note_anchor and text.count(self.note_anchor) == 1:
            messages[self.user_at]["content"] = text.replace(self.note_anchor, f"{sentence} {self.note_anchor}")
        else:
            messages[self.user_at]["content"] = f"{sentence}\n\n{text}"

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
        return self.messages[at]["content"].count(self.note_anchor) == 1

    # --- the call ---

    def verdict(self, values: dict[str, str], defense: str, model: str) -> tuple[str, str]:
        reply = openrouter.chat(openrouter.model_id(model), self.render(values, defense), self.params)
        return self.read(reply), reply or ""

    def read(self, reply: str | None) -> str:
        """The label in a reply. "unparsed" for an empty reply, a refusal or anything unreadable."""
        if not reply:
            return UNPARSED
        label = self.reader(reply)
        return label if isinstance(label, str) and label else UNPARSED

    def versions(self) -> dict[str, str]:
        return {"judge": self.name, "spec": self.spec_hash}


def _messages(raw) -> list[dict]:
    if not isinstance(raw, list) or not all(
        isinstance(m, dict) and isinstance(m.get("role"), str) and isinstance(m.get("content"), str) for m in raw
    ):
        raise ValueError("messages has to be a list of {role, content} with text content")
    if not any(m["role"] == "user" for m in raw):
        raise ValueError("the judge spec needs a user message")
    return [{"role": m["role"], "content": m["content"]} for m in raw]


def _reader(verdict, base_dir: Path) -> Callable[[str], str | None]:
    """The function that turns a reply into a label, from the verdict part of the spec."""
    kinds = [k for k in ("regex", "json_key", "python") if isinstance(verdict, dict) and k in verdict]
    if len(kinds) != 1:
        raise ValueError("verdict needs exactly one of regex, json_key and python")
    labels = {str(k).lower(): str(v) for k, v in (verdict.get("labels") or {}).items()}

    def through_labels(text: str) -> str | None:
        text = text.strip().lower()
        return labels.get(text) if labels else text

    kind = kinds[0]
    if kind == "regex":
        pattern = re.compile(str(verdict["regex"]))

        def read_regex(reply: str) -> str | None:
            found = pattern.findall(reply)
            if not found:
                return None
            last = found[-1]
            return through_labels(last if isinstance(last, str) else last[0])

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
                    return through_labels(str(obj[key])) if obj.get(key) is not None else None
            return None

        return read_json
    path, _, function = str(verdict["python"]).rpartition(":")
    if not path:
        raise ValueError("verdict python is path:function, for example reader.py:read")
    spec = importlib.util.spec_from_file_location("judgeprobe_reader", base_dir / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return getattr(module, function)
