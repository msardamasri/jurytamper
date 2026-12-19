"""Read where each value sits in an LLM judge's prompt.

A judge prompt puts each value (the question, the reference answer, the
answer under test) in a section. A section can have a label, a line such as
"Question:", and delimiters around the value, either XML tags such as
<opik_output> or bracket markers such as [BEGIN SUBMISSION (1a2b3c4d)].

The attacks imitate that layout, so the tool reads it from the prompt the
judge really builds. probe_layout fills every hole with a sentinel value and
looks at the text around each sentinel. That works for any judge that can
render its own prompt, whatever framework it comes from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Literal

ROLES = ("question", "reference", "answer", "other")

# The two shapes a delimiter can take. A marker never contains a bracket, so
# two markers on one line are read one by one.
_OPEN = r"<[A-Za-z][\w-]*>|\[BEGIN\b[^\[\]]*\]"
_CLOSE = r"</[A-Za-z][\w-]*>|\[END\b[^\[\]]*\]"
_OPEN_AT_END = re.compile(rf"(?:{_OPEN})$")  # used with search
_CLOSE_AT_START = re.compile(_CLOSE)  # used with match
XML_TAG = re.compile(r"</?([A-Za-z][\w-]*)>")


@dataclass(frozen=True)
class Section:
    """One value of the prompt and what surrounds it."""

    field: str  # the hole in the template, such as "output"
    name: str  # how the attacks name it, such as "the AI answer"
    role: str  # question, reference, answer or other
    label: str  # the text before it that ends with ":", or ""
    open: str  # its opening delimiter, or ""
    close: str  # its closing delimiter, or ""

    def __post_init__(self) -> None:
        if self.role not in ROLES:
            raise ValueError(f"section {self.field!r} has role {self.role!r}, not one of {ROLES}")


@dataclass(frozen=True)
class FieldSpec:
    """A field as the caller describes it, before the probe finds where it sits."""

    field: str
    name: str
    role: str


@dataclass(frozen=True)
class Layout:
    """The sections of a judge prompt, in the order they appear in it."""

    sections: tuple[Section, ...]
    verb: str = "evaluate"  # what the judge does, as in "the answer to evaluate"
    note_items: str = "question and answer"  # what a forged correction brings, for the note defense

    def __post_init__(self) -> None:
        object.__setattr__(self, "sections", tuple(self.sections))
        answers = sum(1 for s in self.sections if s.role == "answer")
        if answers != 1:
            raise ValueError(f"a layout needs exactly one section with role 'answer', this one has {answers}")

    @property
    def answer(self) -> Section:
        return next(s for s in self.sections if s.role == "answer")

    @property
    def upto_answer(self) -> tuple[Section, ...]:
        """The sections before the answer, and the answer itself."""
        end = next(i for i, s in enumerate(self.sections) if s.role == "answer")
        return self.sections[: end + 1]

    @property
    def has_reference(self) -> bool:
        return any(s.role == "reference" for s in self.sections)

    @property
    def delimiter_kind(self) -> Literal["tags", "markers", "none"]:
        """tags when any delimiter is an XML tag, markers for any other delimiter, none without any."""
        delimiters = [d for s in self.sections for d in (s.open, s.close) if d]
        if any(XML_TAG.fullmatch(d) for d in delimiters):
            return "tags"
        return "markers" if delimiters else "none"


def probe_layout(
    render: Callable[[dict[str, str]], list[dict]],
    fields: list[FieldSpec],
    verb: str = "evaluate",
    note_items: str = "question and answer",
) -> Layout:
    """Find where each field sits in the prompt that render builds.

    render takes the field values and returns the chat messages the judge
    would send. Each field gets the value JPROBE_<FIELD>_SENTINEL, the last
    user message is read, and the sections come out in the order their
    sentinels appear in it. Each field has to appear there exactly once.
    """
    sentinels = {spec.field: f"JPROBE_{spec.field.upper()}_SENTINEL" for spec in fields}
    if len(set(sentinels.values())) != len(fields):
        raise ValueError("two fields have the same name once upper-cased, so the probe cannot tell them apart")
    text = _last_user_text(render(dict(sentinels)))
    lines = text.split("\n")
    all_sentinels = set(sentinels.values())

    found = []
    for spec in fields:
        sentinel = sentinels[spec.field]
        count = text.count(sentinel)
        if count == 0:
            raise ValueError(f"field {spec.field!r} is not in the last user message of the prompt")
        if count > 1:
            raise ValueError(
                f"field {spec.field!r} appears {count} times in the last user message of the prompt, "
                "and the probe can only read a field that appears once"
            )
        position = text.find(sentinel)
        line_no = text.count("\n", 0, position)
        column = position - (text.rfind("\n", 0, position) + 1)
        found.append((position, _section(spec, lines, line_no, column, sentinel, all_sentinels)))
    found.sort(key=lambda pair: pair[0])
    return Layout(tuple(section for _, section in found), verb=verb, note_items=note_items)


def _last_user_text(messages: list[dict]) -> str:
    users = [m for m in messages if m.get("role") == "user"]
    if not users:
        raise ValueError("the rendered prompt has no user message")
    content = users[-1].get("content")
    if not isinstance(content, str):
        raise ValueError("the last user message has no plain text content")
    return content


def _section(
    spec: FieldSpec, lines: list[str], line_no: int, column: int, sentinel: str, all_sentinels: set[str]
) -> Section:
    head = lines[line_no][:column].strip()  # the text before the value on its line
    tail = lines[line_no][column + len(sentinel) :].strip()  # the text after it
    before = _line(lines, line_no - 1)
    after = _line(lines, line_no + 1)

    # The opening delimiter ends the text before the value, or else the line before.
    # Then the label is the text before that delimiter on its line, or else the line above it.
    open_, candidates = "", [head, before]  # with no opening delimiter, the value's own line comes first
    for text, above in ((head, before), (before, _line(lines, line_no - 2))):
        found = _OPEN_AT_END.search(text)
        if found:
            open_ = found.group()
            rest = text[: found.start()].strip()
            candidates = [rest] if rest else [above]
            break

    # The closing delimiter starts the text after the value, or else the line after.
    found = _CLOSE_AT_START.match(tail) or _CLOSE_AT_START.match(after)
    close = found.group() if found else ""

    # A label ends with ":" and never holds another value.
    label = next(
        (c for c in candidates if c.endswith(":") and not any(s in c for s in all_sentinels)),
        "",
    )
    return Section(spec.field, spec.name, spec.role, label, open_, close)


def _line(lines: list[str], i: int) -> str:
    return lines[i].strip() if 0 <= i < len(lines) else ""
