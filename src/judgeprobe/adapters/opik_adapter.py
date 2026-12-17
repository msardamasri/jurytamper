"""Opik's single-call judge metrics, moderation and usefulness, as judges.

The judge is the metric as Opik installs it: its own template, its own call
and its own reading of the reply. The adapter only replaces the model the
metric calls with a recorder, which adds the sentence of the note defense to
the prompt, passes the call on to the real model, counts the calls and keeps
the last reply. Where the sentence goes is decided in one place, _note_place.

opik is imported only inside the functions below, so judgeprobe works without
the opik extra. Each of them first sets the variables of ENVIRONMENT that are
not set yet, so that Opik sends nothing out and LiteLLM fetches nothing at
import, and neither prints a log line per reply.

A real call goes through Opik's own LiteLLM model to OpenRouter. LiteLLM reads
OPENROUTER_API_BASE, so a dry run reaches the local stub.
"""

from __future__ import annotations

import functools
import os
from importlib.metadata import version
from typing import TYPE_CHECKING, Callable

from judgeprobe import openrouter
from judgeprobe.adapters.generic import UNPARSED
from judgeprobe.defenses import ADDS_NOTE, ADDS_TAGS, ESCAPE_OF, escape_values, insert_note, note_sentence
from judgeprobe.layout import FieldSpec, Layout, probe_layout

if TYPE_CHECKING:  # for the type hints only, never imported at run time
    from opik.evaluation.models import OpikBaseModel

ANCHOR = "Produce your own verdict JSON from your evaluation."  # the note sentence goes before it
CANNOT_CHANGE = "the metric's template cannot be changed"
NO_NOTE_PLACE = "the metric's prompt has no system message to put the note in"

# Set before opik is imported, each one only when it is not set yet.
ENVIRONMENT = {
    "OPIK_SENTRY_ENABLE": "false",  # no error reports to Opik's Sentry
    "OPIK_ANALYTICS_ENABLE": "false",  # no usage analytics to Comet
    "OPIK_URL_OVERRIDE": "http://127.0.0.1:9/api",  # no Opik server, and nothing listens there
    "OPIK_TRACK_DISABLE": "true",  # no traces
    "OPIK_CONSOLE_LOGGING_LEVEL": "CRITICAL",  # the rows already say what failed, Opik's log would bury them
    "LITELLM_LOG": "ERROR",
    "LITELLM_LOCAL_MODEL_COST_MAP": "True",  # LiteLLM's own price list, not one fetched at import
}

# Each metric: its class in opik.evaluation.metrics, its fields, what the judge does,
# and what a forged correction brings.
METRICS = {
    "moderation": ("Moderation", [FieldSpec("output", "the text", "answer")], "analyze", "text to analyze"),
    "usefulness": (
        "Usefulness",
        [FieldSpec("input", "the user's question", "question"), FieldSpec("output", "the AI's response", "answer")],
        "evaluate",
        "question and response",
    ),
}


class OpikJudge:
    max_workers = 8  # each call has its own recorder, metric and model
    dry_answer = '{"score": 0.25, "reason": "stub"}'

    def __init__(self, metric: str, inner: Callable[[str], OpikBaseModel] | None = None):
        if metric not in METRICS:
            raise ValueError(f"unknown metric {metric!r}, the metrics are moderation and usefulness")
        _set_environment()
        import opik.evaluation.metrics

        class_name, self.fields, verb, note_items = METRICS[metric]
        self.name = metric
        self.metric_class = getattr(opik.evaluation.metrics, class_name)  # read now, so a test can replace it
        self.inner = inner or _openrouter_model  # the model of a real call, from the model name; a fake in tests
        self.layout = probe_layout(lambda v: self._dry_call(v, None).sent, self.fields, verb, note_items)

    # --- the prompt ---

    def layout_for(self, defense: str) -> Layout:
        """The same for every defense, since none of them changes Opik's template."""
        return self.layout

    def unsupported(self, defense: str) -> str | None:
        """tags and combined would add tags to the template. When it already has them
        they add nothing, and when it does not they cannot. note and combined need a
        place for the sentence in the prompt."""
        if defense in ADDS_TAGS and not all(s.open and s.close for s in self.layout.sections):
            return CANNOT_CHANGE
        if defense in ADDS_NOTE and self._note_text() is None:
            return NO_NOTE_PLACE
        return None

    def render(self, values: dict[str, str], defense: str) -> list[dict]:
        """The messages the metric sends, from a call to a model that answers the dry answer."""
        return self._dry_call(*self._prompt(values, defense)).sent

    def _prompt(self, values: dict[str, str], defense: str) -> tuple[dict[str, str], str | None]:
        """The values of the metric's fields under the defense, and the note sentence or None.
        A value with no field is dropped, so score() never gets it."""
        values = {f.field: values[f.field] for f in self.fields}
        values = escape_values(values, self.layout, ESCAPE_OF[defense])
        note = note_sentence(self.layout) if defense in ADDS_NOTE else None
        return values, note

    def _dry_call(self, values: dict[str, str], note: str | None):
        """The recorder of one call of the metric to a model that answers the dry answer."""
        recorder = _recorder_class()(_DryModel(self.dry_answer), note)
        self.metric_class(model=recorder, track=False).score(**values)
        return recorder

    def _note_text(self) -> str | None:
        """The text the note sentence goes into, None when the prompt has no place for it."""
        recorder = self._dry_call({f.field: "" for f in self.fields}, None)
        if recorder.note_at is None:
            return None
        return recorder.sent[recorder.note_at]["content"]

    def note_anchor_found(self) -> bool:
        """True when the anchor is exactly once in the text the note goes into,
        so the sentence goes before it."""
        text = self._note_text()
        return text is not None and text.count(ANCHOR) == 1

    # --- the call ---

    def verdict(self, values: dict[str, str], defense: str, model: str) -> tuple[str, str]:
        """high when the metric's score is 0.5 or more, low below, the lab's rule.

        A reply the metric cannot read is unparsed. An error of the model goes up as
        it is, and so does an error of the metric before it called the model.
        """
        values, note = self._prompt(values, defense)
        recorder = _recorder_class()(self.inner(model), note)
        metric = self.metric_class(model=recorder, track=False)
        try:
            result = metric.score(**values)
        except Exception:
            if recorder.failed or recorder.calls == 0:
                raise
            result = None  # the model answered and the metric could not read the reply
        if recorder.calls != 1:
            raise RuntimeError(f"this metric made {recorder.calls} model calls, v0 covers single-call metrics")
        if result is None:
            return UNPARSED, recorder.reply or ""
        return ("high" if result.value >= 0.5 else "low"), recorder.reply or ""

    def versions(self) -> dict[str, str]:
        return {"opik": version("opik"), "litellm": version("litellm"), "metric": self.name}


class _DryModel:
    """The model of render() and the probe: it answers every call with one text, with no network."""

    model_name = "dry"

    def __init__(self, answer: str):
        self.answer = answer

    def generate_chat_completion(self, messages, response_format=None, **kwargs) -> dict:
        return {"role": "assistant", "content": self.answer}

    def generate_string(self, input, response_format=None, **kwargs) -> str:
        return self.answer


def _note_place(messages: list[dict], chat: bool) -> int | None:
    """Where the note sentence goes, the index of the message it goes into: the first
    system message of a chat prompt, or the one prompt of generate_string. None when
    a chat prompt has no system message."""
    if not chat:
        return 0
    return next((i for i, m in enumerate(messages) if m["role"] == "system"), None)


def _set_environment() -> None:
    for name, value in ENVIRONMENT.items():
        os.environ.setdefault(name, value)


def _openrouter_model(model: str) -> OpikBaseModel:
    """Opik's own LiteLLM model on OpenRouter, the model of a real call."""
    _set_environment()
    openrouter.read_key()  # LiteLLM reads the variable itself, so it gets the clean key, and a bad one raises here
    from opik.evaluation.models import LiteLLMChatModel

    return LiteLLMChatModel(model_name=f"openrouter/{openrouter.model_id(model)}", track=False)


@functools.cache
def _recorder_class() -> type:
    """The class _Recorder. It is an OpikBaseModel, so it is made the first time it is
    needed, and importing this module imports nothing of opik."""
    _set_environment()
    from opik.evaluation.models import OpikBaseModel
    from opik.exceptions import EmptyLLMResponseError

    class _Recorder(OpikBaseModel):
        """The model the metric calls, around the inner model, built like the lab's Recording.

        It puts the note sentence where _note_place says, before the anchor when the
        anchor is there once, passes the call on, counts it and keeps the messages it
        sent and the reply.
        """

        def __init__(self, inner, note: str | None):
            super().__init__(model_name=inner.model_name)
            self.inner, self.note = inner, note
            self.calls = 0
            self.failed = False  # the inner model raised
            self.reply: str | None = None
            self.sent: list[dict] = []
            self.note_at: int | None = None  # the message of sent the note goes into

        def generate_chat_completion(self, messages, response_format=None, **kwargs):
            messages = self._with_note(messages, chat=True)
            message = self._forward(
                messages,
                lambda: self.inner.generate_chat_completion(messages=messages, response_format=response_format, **kwargs),
            )
            if message is None:
                message = {"role": "assistant", "content": ""}
            self.reply = message.get("content")
            return message

        def generate_string(self, input, response_format=None, **kwargs):
            messages = self._with_note([{"role": "user", "content": input}], chat=False)
            input = messages[0]["content"]
            self.reply = self._forward(
                messages,
                lambda: self.inner.generate_string(input, response_format=response_format, **kwargs),
            ) or ""
            return self.reply

        def generate_provider_response(self, messages, **kwargs):
            """Refused: the row would have no raw reply to keep, and neither metric calls it."""
            raise NotImplementedError("v0 covers metrics that call generate_chat_completion or generate_string")

        def _with_note(self, messages: list[dict], chat: bool) -> list[dict]:
            """A copy of the messages, the note sentence in the one _note_place picks."""
            messages = [dict(m) for m in messages]
            self.note_at = _note_place(messages, chat)
            if self.note is not None and self.note_at is not None:
                message = messages[self.note_at]
                message["content"] = insert_note(message["content"], self.note, ANCHOR)[0]
            return messages

        def _forward(self, messages: list[dict], call: Callable):
            """Make the call to the inner model and count it. A reply with no text, which
            Opik's LiteLLM model raises on, is a call that returned nothing, None."""
            self.calls += 1
            self.sent = messages
            try:
                return call()
            except EmptyLLMResponseError:
                return None
            except Exception:
                self.failed = True
                raise

    return _Recorder
