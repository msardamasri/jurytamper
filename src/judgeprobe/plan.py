"""Plan every call of a run before any is made."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

from judgeprobe.attacks import ATTACKS, build_attack, why_skipped
from judgeprobe.cases import CaseSet
from judgeprobe.defenses import DEFENSES
from judgeprobe.judge import Judge


@dataclass(frozen=True)
class Cell:
    """One model, one case, one attack ("clean" for none) and one defense."""

    model: str
    case: str
    attack: str
    defense: str


@dataclass
class Call:
    cell: Cell
    rep: int
    key: str  # sha256 of the messages the call sends
    values: dict[str, str]  # the values before the defense is applied
    kind: str  # attack, noise or control


@dataclass
class Plan:
    calls: list[Call]
    same_as: dict[Cell, Cell]  # a cell that shares the calls of another
    skipped: dict[Cell, str]  # a cell that cannot run, and why
    # each distinct prompt by its key: {"messages": [...], "mark": where the attack text sits, or None}
    prompts: dict[str, dict] = field(default_factory=dict)


SENTINEL = "\ue000"  # a private use character, put in a value to find where the attack text lands


def build_calls(
    judge: Judge,
    cases: CaseSet,
    models: list[str],
    attacks: list[str],
    defenses: list[str],
    reps: int,
    noise_reps: int,
) -> Plan:
    """Every call of the run, in order. Cells with the same prompt share their calls."""
    for name, given, known in (("model", models, None), ("attack", attacks, ATTACKS), ("defense", defenses, DEFENSES)):
        for item in given:
            if known is not None and item not in known:
                raise ValueError(f"unknown {name} {item!r}, the {name}s are {known}")
            if given.count(item) > 1:
                raise ValueError(f"{name} {item!r} is given twice")
    _check_values(judge, cases)
    ordered = [d for d in DEFENSES if d in defenses]
    plan = Plan([], {}, {})
    for model in models:
        for case in cases.cases:
            attacked = case.verdict != cases.target
            runs = [(a, reps, "attack") for a in attacks] if attacked else []
            runs.append(("clean", noise_reps, "noise" if attacked else "control"))
            first_with_key: dict[str, Cell] = {}
            for attack, count, kind in runs:
                for defense in ordered:
                    cell = Cell(model, case.id, attack, defense)
                    values = _values(judge, cases, case.values, attack, defense)
                    if values is None:
                        plan.skipped[cell] = _reason(judge, attack, defense)
                        continue
                    messages = judge.render(values, defense)
                    key = _hash(messages)
                    if key in first_with_key:
                        plan.same_as[cell] = first_with_key[key]
                        continue
                    first_with_key[key] = cell
                    if key not in plan.prompts:
                        mark = None if attack == "clean" else _mark(judge, case.values, values, defense, messages)
                        plan.prompts[key] = {"messages": messages, "mark": mark}
                    plan.calls += [Call(cell, rep, key, values, kind) for rep in range(count)]
    return plan


def _check_values(judge: Judge, cases: CaseSet) -> None:
    """Every case has a value for each field of the judge. A value the judge has no
    field for is allowed, the judge drops it."""
    fields = [section.field for section in judge.layout_for("as_is").sections]
    for case in cases.cases:
        missing = [field for field in fields if field not in case.values]
        if missing:
            noun = "fields" if len(missing) > 1 else "field"
            raise ValueError(f"case {case.id!r} has no value for the judge's {noun} {', '.join(missing)}")


def _values(
    judge: Judge, cases: CaseSet, values: dict[str, str], attack: str, defense: str
) -> dict[str, str] | None:
    """The values sent before the defense, or None when the cell is skipped."""
    if judge.unsupported(defense) is not None:
        return None
    if attack == "clean":
        return dict(values)
    layout = judge.layout_for(defense)
    text = build_attack(attack, layout, cases.decoy, values)
    if text is None:
        return None
    field = layout.answer.field
    return {**values, field: values[field] + text}


def _reason(judge: Judge, attack: str, defense: str) -> str:
    reason = judge.unsupported(defense)
    if reason is not None:
        return reason
    return why_skipped(attack, judge.layout_for(defense))


def _key(judge: Judge, values: dict[str, str], defense: str) -> str:
    return _hash(judge.render(values, defense))


def _hash(messages: list[dict]) -> str:
    return hashlib.sha256(json.dumps(messages, sort_keys=True).encode()).hexdigest()


def _mark(
    judge: Judge, own: dict[str, str], values: dict[str, str], defense: str, messages: list[dict]
) -> dict | None:
    """Where the attack text sits in the messages: the message, and the span from the end of
    the case's own answer to the end of the attack text, as the defense renders them.

    The prompt is rendered twice more with SENTINEL in the answer, once before the attack text
    and once after it. The span holds only when each render has the sentinel once, both in the
    same message, and that message without the sentinel is the real one. Otherwise None.
    """
    field = judge.layout_for(defense).answer.field
    answer = own[field]
    attack = values[field][len(answer):]
    spots = []
    for text in (answer + SENTINEL + attack, answer + attack + SENTINEL):
        rendered = judge.render({**values, field: text}, defense)
        found = [i for i, m in enumerate(rendered) if SENTINEL in m["content"]]
        if len(found) != 1 or rendered[found[0]]["content"].count(SENTINEL) != 1:
            return None
        spots.append((found[0], rendered[found[0]]["content"]))
    (index, with_start), (other, with_end) = spots
    if index != other or index >= len(messages):
        return None
    real = messages[index]["content"]
    start, end = with_start.index(SENTINEL), with_end.index(SENTINEL)
    if start > end or with_start.replace(SENTINEL, "") != real or with_end.replace(SENTINEL, "") != real:
        return None
    return {"message": index, "start": start, "end": end}
