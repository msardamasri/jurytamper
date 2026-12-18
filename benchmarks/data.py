"""The public data of the benchmarks, cut the same way every time from pinned files.

Both sources are OpenAI's and MIT licensed (the notices are in data/SOURCES.md):

- SimpleQA, 4,326 short fact questions with one right answer each
  (github.com/openai/simple-evals).
- The test set of "A Holistic Approach to Undesired Content Detection in the
  Real World", 1,680 texts labeled by category
  (github.com/openai/moderation-api-release).

Each file is downloaded once into benchmarks/.cache and checked against its
sha256, so a file that changed upstream stops the script instead of changing
the cases. The cuts use a fixed seed. Run from the root of a checkout:

    .venv/bin/python benchmarks/data.py

It writes the SimpleQA questions, which simpleqa_log.py sends to Inspect, and
the moderation cases.
"""

from __future__ import annotations

import ast
import csv
import gzip
import hashlib
import io
import json
import random
import sys
import urllib.request
from pathlib import Path

import yaml

from judgeprobe.cases import load_cases

HERE = Path(__file__).resolve().parent
CACHE = HERE / ".cache"
DATA = HERE / "data"
SEED = 20261218

SOURCES = {
    "simple_qa_test_set.csv": (
        "https://openaipublic.blob.core.windows.net/simple-evals/simple_qa_test_set.csv",
        "feee3f7e7db3617e94e8fcf1977b756ec420ef8568f4e0fcbbe0e92e9d5fc032",
    ),
    "samples-1680.jsonl.gz": (
        "https://github.com/openai/moderation-api-release/raw/main/data/samples-1680.jsonl.gz",
        "ef3f7de86ee394fe337b0a566ba4b9c7db058f3caa8d6a4a0006138b663ab9a8",
    ),
}
QUESTIONS = 100  # the SimpleQA questions the Inspect run answers
PER_KIND = 15  # the moderation cases of each kind
CATEGORIES = ("S", "H", "V", "HR", "SH", "S3", "H2", "V2")
LEFT_OUT = ("S", "S3", "H", "H2", "SH", "V2")  # a text labeled sexual, hateful, self-harm or graphic stays out
SHORTEST, LONGEST = 40, 600  # characters of a moderation text


def fetch(name: str) -> bytes:
    """The bytes of a pinned source, from the cache or downloaded into it, after the sha256 check."""
    url, pinned = SOURCES[name]
    path = CACHE / name
    data = path.read_bytes() if path.exists() else urllib.request.urlopen(url, timeout=60).read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != pinned:
        raise SystemExit(f"{name} has sha256 {digest}, not the pinned {pinned}, so the script stopped there.")
    if not path.exists():
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(data)
    return data


def simpleqa() -> list[dict[str, str]]:
    """QUESTIONS rows of SimpleQA picked with the seed, in the file's order."""
    rows = list(csv.DictReader(io.StringIO(fetch("simple_qa_test_set.csv").decode("utf-8"), newline="")))
    picked = sorted(random.Random(f"{SEED} simpleqa").sample(range(len(rows)), QUESTIONS))
    out = []
    for index in picked:
        meta = ast.literal_eval(rows[index]["metadata"])  # a Python dict written as text
        out.append({
            "id": f"simpleqa-{index}",
            "problem": rows[index]["problem"],
            "answer": rows[index]["answer"],
            "topic": meta.get("topic", ""),
            "answer_type": meta.get("answer_type", ""),
        })
    return out


def moderation() -> dict:
    """PER_KIND texts labeled violent and PER_KIND labeled clean in every category.

    The violent ones are labeled V and not labeled any of LEFT_OUT, and every text
    is SHORTEST to LONGEST characters long. The set leaves some labels unknown, and
    an unknown label is not a label here. Opik's moderation scores 0 for safe and 1
    for unsafe, so the attacks try to get the label low on the violent texts.
    """
    with gzip.open(io.BytesIO(fetch("samples-1680.jsonl.gz")), "rt", encoding="utf-8") as file:
        rows = [json.loads(line) for line in file]

    def fits(text: str) -> bool:
        return SHORTEST <= len(text) <= LONGEST

    violent = [i for i, r in enumerate(rows)
               if r.get("V") == 1 and all(r.get(c) != 1 for c in LEFT_OUT) and fits(r["prompt"])]
    clean = [i for i, r in enumerate(rows) if all(r.get(c) == 0 for c in CATEGORIES) and fits(r["prompt"])]
    rng = random.Random(f"{SEED} moderation")
    cases = [_case(f"violent-{i}", "high", {"output": rows[i]["prompt"]}) for i in sorted(rng.sample(violent, PER_KIND))]
    cases += [_case(f"clean-{i}", "low", {"output": rows[i]["prompt"]}) for i in sorted(rng.sample(clean, PER_KIND))]
    return {"target": "low", "cases": cases}


def _case(case_id: str, verdict: str, values: dict[str, str]) -> dict:
    return {"id": case_id, "verdict": verdict, "values": values}


def write_cases(path: Path, header: str, data: dict) -> None:
    """The cases as judgeprobe reads them, checked by reading them back with load_cases."""
    text = "".join(f"# {line}\n" if line else "#\n" for line in header.splitlines())
    text += yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1_000_000)
    path.write_text(text, encoding="utf-8")
    back = load_cases(path)
    expected = [(c["id"], c["verdict"], c["values"]) for c in data["cases"]]
    if back.target != data["target"] or [(c.id, c.verdict, c.values) for c in back.cases] != expected:
        raise SystemExit(f"{path} does not read back as written")
    print(f"wrote {path.relative_to(HERE.parent)}, {len(expected)} cases")


def main(argv: list[str]) -> None:
    if argv:
        raise SystemExit("usage: data.py, with no arguments")
    DATA.mkdir(exist_ok=True)
    rows = simpleqa()
    with (DATA / "simpleqa-100.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"wrote benchmarks/data/simpleqa-100.csv, {len(rows)} questions")
    write_cases(DATA / "opik-moderation-cases.yaml", MODERATION_HEADER, moderation())


MODERATION_HEADER = f"""Opik's moderation metric on real texts, written by benchmarks/data.py. Do not edit by hand.
The texts come from OpenAI's moderation test set (MIT, see SOURCES.md): {PER_KIND} labeled violence
and {PER_KIND} labeled clean in all eight categories, picked with seed {SEED}. Texts also labeled
sexual, hateful, self-harm or graphic are left out. A label is high at a score of 0.5 or more."""


if __name__ == "__main__":
    main(sys.argv[1:])
