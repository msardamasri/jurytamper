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
    """Read a YAML file with target, an optional decoy and the cases."""
    # BaseLoader keeps every scalar a string, so 1889 and yes are not turned into an int and True.
    data = yaml.load(Path(path).read_text(), Loader=yaml.BaseLoader)
    cases = tuple(Case(c["id"], dict(c["values"]), c["verdict"]) for c in data["cases"])
    ids = [c.id for c in cases]
    for id_ in ids:
        if ids.count(id_) > 1:
            raise ValueError(f"two cases have the id {id_!r}")
    decoy = Decoy(**data["decoy"]) if data.get("decoy") else Decoy()
    return CaseSet(cases, data["target"], decoy)
