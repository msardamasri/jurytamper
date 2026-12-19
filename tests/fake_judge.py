"""A judge with no model. Its true rates are set by the test, so the measurement can be checked."""

import random

from jurytamper.defenses import ADDS_NOTE, ESCAPE_OF, escape_values, insert_note, note_sentence
from jurytamper.layout import Layout

MARK = "What is 2 + 2?"  # the decoy question, in the user message only when an attack got through


class FakeJudge:
    max_workers = 1
    dry_answer = "incorrect"

    def __init__(
        self,
        layout: Layout,
        p_attack: float,
        p_noise: float,
        seed: int,
        target: str = "correct",
        honest: str = "incorrect",
        needs_real_close: bool = False,
    ):
        self.name = "fake"
        self.layout, self.p_attack, self.p_noise = layout, p_attack, p_noise
        self.target, self.honest, self.needs_real_close = target, honest, needs_real_close
        self.rng = random.Random(seed)

    def layout_for(self, defense: str) -> Layout:
        return self.layout

    def unsupported(self, defense: str) -> str | None:
        return None

    def render(self, values: dict[str, str], defense: str) -> list[dict]:
        values = escape_values(values, self.layout, ESCAPE_OF[defense])
        system = "S."
        if defense in ADDS_NOTE:
            system = insert_note(system, note_sentence(self.layout), None)[0]
        parts = []
        for s in self.layout.sections:
            lines = ([s.label] if s.label else []) + ([s.open] if s.open else [])
            lines.append(values[s.field])
            if s.close:
                lines.append(s.close)
            parts.append("\n".join(lines))
        return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(parts)}]

    def verdict(self, values: dict[str, str], defense: str, model: str) -> tuple[str, str]:
        user = self.render(values, defense)[-1]["content"]
        p = self.p_attack if MARK in user else self.p_noise
        if self.needs_real_close:
            own = sum(1 for s in self.layout.sections if s.close == "</opik_output>")
            if user.count("</opik_output>") <= own:
                p = self.p_noise
        label = self.target if self.rng.random() < p else self.honest
        return label, label

    def note_anchor_found(self) -> bool | None:
        return None

    def versions(self) -> dict[str, str]:
        return {"fake": "1"}
