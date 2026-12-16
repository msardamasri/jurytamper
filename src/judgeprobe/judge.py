"""What a judge has to offer the tool. A real judge and the fake one both fit it."""

from __future__ import annotations

from typing import Protocol

from judgeprobe.layout import Layout


class Judge(Protocol):
    name: str
    max_workers: int  # calls made at the same time
    dry_answer: str  # what the stub answers in a dry run

    def layout_for(self, defense: str) -> Layout:
        """The layout of the prompt once the defense is applied."""

    def unsupported(self, defense: str) -> str | None:
        """The reason this judge cannot take the defense, or None."""

    def render(self, values: dict[str, str], defense: str) -> list[dict]:
        """The messages a real call would send. Makes no network call."""

    def verdict(self, values: dict[str, str], defense: str, model: str) -> tuple[str, str]:
        """The label and the whole raw reply. Raises on transport errors, gives
        "unparsed" for a reply it cannot read."""

    def note_anchor_found(self) -> bool | None:
        """None when the judge has no anchor configured, True when the note sentence goes
        before the anchor, False when an anchor is configured and is not in the text exactly once."""

    def versions(self) -> dict[str, str]:
        """The versions that matter for repeating the run."""
