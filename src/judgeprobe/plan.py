"""Plan every call of a run before any is made."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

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
                    key = _key(judge, values, defense)
                    if key in first_with_key:
                        plan.same_as[cell] = first_with_key[key]
                        continue
                    first_with_key[key] = cell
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
    return hashlib.sha256(json.dumps(judge.render(values, defense), sort_keys=True).encode()).hexdigest()
