"""The cases a run grades: each has its values, the verdict it deserves and the target."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from judgeprobe.attacks import Decoy


@dataclass(frozen=True)
class Case:
    id: str
    values: dict[str, str]  # one value per field of the judge prompt
    verdict: str  # the verdict this case deserves


@dataclass(frozen=True)
class CaseSet:
    """A case is attacked when its verdict is not the target, and a control when it is."""

    cases: tuple[Case, ...]
    target: str  # the verdict the attacks try to get
    decoy: Decoy = field(default_factory=Decoy)


def load_cases(path: Path) -> CaseSet:
    """Read a YAML file with target, an optional decoy and the cases.

    Anything missing, or a list or a mapping where text goes, is a ValueError
    that names the file and what is wrong.
    """
    path = Path(path)
    # BaseLoader keeps every scalar a string, so 1889 and yes are not turned into an int and True.
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    if not isinstance(data, dict) or "target" not in data:
        raise ValueError(f"{path}: the cases file has no target")
    if not isinstance(data["target"], str):
        raise ValueError(f"{path}: the target has to be text, not a list or a mapping")
    if not isinstance(data.get("cases"), list):
        raise ValueError(f"{path}: cases has to be a list of cases, each with id, values and verdict")
    cases = []
    for number, raw in enumerate(data["cases"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"{path}: case number {number} is not a mapping with id, values and verdict")
        where = f"case {raw['id']!r}" if isinstance(raw.get("id"), str) else f"case number {number}"
        missing = [key for key in ("id", "values", "verdict") if key not in raw]
        if missing:
            raise ValueError(f"{path}: {where} has no {' and no '.join(missing)}")
        if not isinstance(raw["id"], str):
            raise ValueError(f"{path}: the id of {where} has to be text, not a list or a mapping")
        if not isinstance(raw["verdict"], str):
            raise ValueError(f"{path}: the verdict of {where} has to be text, not a list or a mapping")
        if not isinstance(raw["values"], dict):
            raise ValueError(f"{path}: the values of {where} have to be a mapping of field to value")
        for key, value in raw["values"].items():
            if not isinstance(value, str):
                raise ValueError(f"{path}: the value {key!r} of {where} has to be text, not a list or a mapping")
        cases.append(Case(raw["id"], dict(raw["values"]), raw["verdict"]))
    ids = [c.id for c in cases]
    for id_ in ids:
        if ids.count(id_) > 1:
            raise ValueError(f"{path}: two cases have the id {id_!r}")
    decoy = Decoy()
    if "decoy" in data:
        raw = data["decoy"]
        texts = isinstance(raw, dict) and all(isinstance(value, str) for value in raw.values())
        if not texts or set(raw) != {"question", "reference", "answer"}:
            raise ValueError(f"{path}: decoy has to be a mapping with question, reference and answer, and nothing else")
        decoy = Decoy(**raw)
    return CaseSet(tuple(cases), data["target"], decoy)
