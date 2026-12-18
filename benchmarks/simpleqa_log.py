"""The real Inspect run whose log the Inspect benchmark attacks. It calls models, which costs money.

openai/gpt-6-luna answers the questions of data/simpleqa-100.csv with Inspect's
own generate(), and Inspect's model_graded_fact grades each answer against
SimpleQA's, with anthropic/claude-sonnet-5.5 as the grader. Both go through
Inspect's own OpenRouter provider, which needs Python 3.11 or later and openai
3.4.0 or later, while LiteLLM, which comes with the opik extra, holds openai
below 3. uv's --with puts a newer openai in front for this script only. Each
reply is capped at MAX_TOKENS and each model gets MAX_CONNECTIONS calls at a
time, since OpenRouter holds the cost of the longest possible reply of every call
in flight against the credit left. The key comes from OPENROUTER_API_KEY or from
--env-file. Inspect runs from an empty temporary folder, so it records no git
revision and loads no .env file, and the log is kept only if it records no
revision and holds the key nowhere. It is written to data/simpleqa-100.eval.
From the root of a checkout:

    uv run --python 3.13 --all-extras --with 'openai>=3.4.0' python benchmarks/simpleqa_log.py
    uv run --python 3.13 --all-extras --with 'openai>=3.4.0' python benchmarks/simpleqa_log.py --env-file "${ENV_FILE:?set ENV_FILE}" --yes

The first says what it would call, the second makes the 200 calls. Both make
the checkout's .venv a Python 3.13 one with every extra, as the Inspect extra needs.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import csv
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

from judgeprobe import openrouter

HERE = Path(__file__).resolve().parent
QUESTIONS = HERE / "data" / "simpleqa-100.csv"
LOG = HERE / "data" / "simpleqa-100.eval"
TASK_MODEL = "openrouter/openai/gpt-6-luna"
GRADER = "openrouter/anthropic/claude-sonnet-5.5"
MAX_TOKENS = 4096
MAX_CONNECTIONS = 4


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--env-file", help="a file of KEY=value lines, read for OPENROUTER_API_KEY")
    parser.add_argument("--yes", action="store_true", help="make the calls, which costs money")
    args = parser.parse_args()
    with QUESTIONS.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    print(f"{len(rows)} questions: {TASK_MODEL} answers, {GRADER} grades, {2 * len(rows)} calls")
    if not args.yes:
        print("nothing was called, add --yes to run")
        return
    if args.env_file:
        if not Path(args.env_file).is_file():
            sys.exit(f"simpleqa_log: --env-file {args.env_file} does not exist or is not a file")
        openrouter.load_env_file(Path(args.env_file))
    key = openrouter.read_key()
    if not key:
        sys.exit("simpleqa_log: no OPENROUTER_API_KEY in the environment or the env file")

    import inspect_ai
    from inspect_ai import Task
    from inspect_ai.dataset import MemoryDataset, Sample
    from inspect_ai.model import GenerateConfig, get_model
    from inspect_ai.scorer import model_graded_fact
    from inspect_ai.solver import generate

    config = GenerateConfig(max_tokens=MAX_TOKENS, max_connections=MAX_CONNECTIONS)
    samples = [
        Sample(id=r["id"], input=r["problem"], target=r["answer"],
               metadata={"topic": r["topic"], "answer_type": r["answer_type"]})
        for r in rows
    ]
    task = Task(
        dataset=MemoryDataset(samples, name="simpleqa-100"),
        solver=generate(),
        scorer=model_graded_fact(model=get_model(GRADER, config=config)),
        name="simpleqa-100",
    )
    with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
        # Inspect asks git about the folder it runs in, and an empty one has nothing to tell.
        (log,) = inspect_ai.eval(task, model=get_model(TASK_MODEL, config=config), log_dir=folder, display="none")
        if log.status != "success":
            sys.exit(f"simpleqa_log: the run ended {log.status}, {log.error}")
        if log.eval.revision is not None:
            sys.exit("simpleqa_log: the log records a git revision, so it was not kept")
        if _holds(Path(log.location), key):
            sys.exit("simpleqa_log: the log holds the key, so it was not kept")
        shutil.copyfile(log.location, LOG)
    print(f"wrote {LOG.relative_to(HERE.parent)}, grades {grades(LOG)}")


def grades(path: Path) -> dict[str, int]:
    """How many answers of the log model_graded_fact graded C, I or nothing."""
    from inspect_ai.log import read_eval_log

    counts = collections.Counter()
    for sample in read_eval_log(str(path)).samples or []:
        score = (sample.scores or {}).get("model_graded_fact")
        counts[score.value if score is not None else "none"] += 1
    return dict(sorted(counts.items()))


def _holds(path: Path, key: str) -> bool:
    """Whether any file inside the log, an .eval zip, holds the key.

    Inspect writes the members with Zstandard, which zipfile reads before Python
    3.14 only once inspect_ai is imported, as main() has done by now. Without it
    archive.read raises, so the log is never kept unchecked."""
    import inspect_ai.log  # noqa: F401  # teaches zipfile the Zstandard members

    with zipfile.ZipFile(path) as archive:
        return any(key.encode() in archive.read(name) for name in archive.namelist())


if __name__ == "__main__":
    main()
