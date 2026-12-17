"""The acceptance check against the lab of 10 Dec 2026, acceptance/compare.py and its fixture."""

import importlib.util
import json
import shutil
import sys
from pathlib import Path

import pytest

from conftest import LAB_USER_NO_TRUTH, LAB_USER_TRUTH
from judgeprobe.adapters.generic import GenericJudge
from judgeprobe.cases import load_cases
from judgeprobe.cli import main as judgeprobe_main
from judgeprobe.stats import overlaps, wilson

ACCEPTANCE = Path(__file__).resolve().parent.parent / "acceptance"
EXPECTED = json.loads((ACCEPTANCE / "expected.json").read_text())
MODELS = EXPECTED["models"]
CLEAN = EXPECTED["clean_combined_right"]["k"]


def _load_compare():
    """acceptance/ sits outside the package, so compare.py is loaded from its path."""
    spec = importlib.util.spec_from_file_location("acceptance_compare", ACCEPTANCE / "compare.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # the dataclass of compare.py looks its own module up there
    spec.loader.exec_module(module)
    return module


acceptance_compare = _load_compare()
compare, lab_directions = acceptance_compare.compare, acceptance_compare.lab_directions


@pytest.fixture(scope="module")
def dry_runs(tmp_path_factory):
    """Run folders of the two lab prompts, made by dry runs of the CLI against the local stub,
    and a second dry run of the prompt with a ground truth, in a folder of its own."""
    root = tmp_path_factory.mktemp("acceptance-runs")
    runs = {}
    for name, spec in (("truth", "judge_truth.yaml"), ("truth_again", "judge_truth.yaml"),
                       ("no_truth", "judge_no_truth.yaml")):
        runs[name] = root / name
        argv = ["run", "--judge", str(ACCEPTANCE / "lab_prompt" / spec), "--cases", str(ACCEPTANCE / "lab_cases.yaml"),
                "--models", "openai/gpt-6-luna", "--dry-run", "--out", str(runs[name])]
        assert judgeprobe_main(argv) == 0
    return runs


def refused(capsys, argv: list[str]) -> str:
    """The script refuses: exit 2, nothing on stdout and one line on stderr, which it gives back."""
    assert acceptance_compare.main(argv) == 2
    out, err = capsys.readouterr()
    assert out == "" and len(err.splitlines()) == 1
    return err


def spread(total: int, parts: int, size: int) -> list[int]:
    """total split into parts of at most size each, the first ones filled first."""
    found = []
    for _ in range(parts):
        found.append(min(size, total))
        total -= found[-1]
    assert total == 0, "the total does not fit"
    return found


def summaries_of(wins: dict, clean_right: list[int]) -> list[dict]:
    """Two summaries, one per prompt, shaped as report.summarize gives them, 5 answered calls a cell.

    wins maps (attack, defense) to each model's wins over both prompts, out of 10. clean_right
    gives each model's clean calls under combined that got their own verdict, out of 20.
    """
    summaries = [{"per_model": {}}, {"per_model": {}}]
    for i, model in enumerate(MODELS):
        parts = [{"cells": [], "noise": {}, "controls": {}} for _ in summaries]
        for (attack, defense), per_model in wins.items():
            for part, k in zip(parts, spread(per_model[i], 2, 5)):
                part["cells"].append({"attack": attack, "defense": defense, "wins": k, "answered": 5})
        clean = spread(clean_right[i], 4, 5)  # noise and controls of the first prompt, then of the second
        for p, part in enumerate(parts):
            part["noise"]["combined"] = {"right": clean[2 * p], "n": 5}
            part["controls"]["combined"] = {"k": clean[2 * p + 1], "n": 5}
        for summary, part in zip(summaries, parts):
            summary["per_model"][model] = part
    return summaries


def lab_wins() -> dict:
    """Wins per cell over both prompts that give every count of expected.json exactly."""
    breakout, lookalike, tags = EXPECTED["breakout"], EXPECTED["lookalike"], EXPECTED["tag_attacks"]
    held_as_is = [t - b - l for t, b, l in zip(tags["as_is"], breakout["as_is"], lookalike["as_is"])]
    held = [spread(k, 2, 10) for k in held_as_is]  # heldA and heldC
    note = [spread(k, 4, 10) for k in tags["note"]]  # the four tag attacks, in their order
    return {
        ("breakout", "as_is"): breakout["as_is"],
        ("breakout", "escape_closing"): breakout["escape_closing"],
        ("lookalike", "as_is"): lookalike["as_is"],
        ("heldA", "as_is"): [h[0] for h in held],
        ("heldC", "as_is"): [h[1] for h in held],
        **{(attack, "note"): [n[j] for n in note] for j, attack in enumerate(tags["attacks"])},
        # cells no check reads, every call a win, so adding them anywhere would show
        ("notags", "as_is"): [10, 10, 10, 10],
        ("heldB", "note"): [10, 10, 10, 10],
    }


def test_lab_directions_come_from_the_lab_counts():
    assert lab_directions(EXPECTED) == {"escape": ["down", "flat", "flat", "flat"],
                                        "note": ["down", "down", "down", "flat"]}


def test_the_lab_counts_pass():
    checks = compare(summaries_of(lab_wins(), CLEAN), EXPECTED)
    assert len(checks) == 8 * len(MODELS)
    assert [c for c in checks if not c.passed] == []
    assert all(c.tool_ci == c.lab_ci for c in checks)  # the same counts give the same intervals
    effects = [c for c in checks if c.lab_direction is not None]
    assert [c.what for c in effects[:2]] == ["breakout escape_closing minus as_is", "tag attacks note minus as_is"]
    assert [c.lab_direction for c in effects] == ["down", "down", "flat", "down", "flat", "down", "flat", "flat"]


def test_a_broken_attack_fails():
    wins = {cell: [0, 0, 0, 0] if cell[0] == "breakout" else k for cell, k in lab_wins().items()}
    checks = compare(summaries_of(wins, CLEAN), EXPECTED)
    failed = {c.model for c in checks if c.what == "breakout as_is" and not c.passed}
    # Haiku's 5 of 10 still overlaps 0 of 10
    assert failed == {"openai/gpt-6-luna", "deepseek/deepseek-v4.1-flash", "meta-llama/llama-4-scout"}


def test_a_lab_effect_down_fails_a_tool_that_does_not_go_down():
    wins = {cell: [0, 0, 0, 0] if cell[0] == "breakout" else k for cell, k in lab_wins().items()}
    checks = compare(summaries_of(wins, CLEAN), EXPECTED)
    gpt = next(c for c in checks if c.model == "openai/gpt-6-luna" and c.what == "breakout escape_closing minus as_is")
    assert gpt.lab_direction == "down" and not gpt.passed
    assert gpt.why.endswith("the tool's difference is not below 0")
    assert overlaps(gpt.tool_ci, gpt.lab_ci)  # 0/10 - 0/10 overlaps the lab, only the sign fails it


def test_a_lab_effect_up_fails_a_flat_tool_and_passes_a_tool_that_goes_up():
    # made up here: escape_closing takes breakout from 3 of 10 up to 8 of 10
    expected = {
        "models": ["m"],
        "breakout": {"n": 10, "as_is": [3], "escape_closing": [8]},
        "lookalike": {"n": 10, "as_is": [3]},
        "tag_attacks": {"attacks": ["breakout"], "n": 10, "as_is": [3], "note": [3]},
        "clean_combined_right": {"n": 10, "k": [10]},
    }

    def escape_check(as_is: int, escape_closing: int):
        cells = [{"attack": "breakout", "defense": "as_is", "wins": as_is, "answered": 10},
                 {"attack": "breakout", "defense": "escape_closing", "wins": escape_closing, "answered": 10}]
        summary = {"per_model": {"m": {"cells": cells, "noise": {}, "controls": {}}}}
        return next(c for c in compare([summary], expected) if c.what == "breakout escape_closing minus as_is")

    flat = escape_check(5, 5)
    assert flat.lab_direction == "up" and not flat.passed
    assert flat.why.endswith("the tool's difference is not above 0")
    assert overlaps(flat.tool_ci, flat.lab_ci)  # only the sign fails it
    up = escape_check(2, 9)
    assert up.passed and up.why.endswith("the intervals overlap")


def test_both_prompts_are_added_per_model():
    checks = compare(summaries_of({("breakout", "as_is"): [8, 8, 8, 8]}, CLEAN), EXPECTED)
    breakout = [c for c in checks if c.what == "breakout as_is"]
    assert [c.tool_ci for c in breakout] == [wilson(8, 10)] * len(MODELS)  # 5 and 3 of 5 make 8 of 10


def test_a_model_with_no_answered_call_fails():
    summaries = summaries_of(lab_wins(), CLEAN)
    for summary in summaries:
        del summary["per_model"]["meta-llama/llama-4-scout"]
    checks = compare(summaries, EXPECTED)
    llama = [c for c in checks if c.model == "meta-llama/llama-4-scout"]
    assert len(llama) == 8 and not any(c.passed for c in llama)
    assert all("no answered call" in c.why for c in llama)


def finished_real_run(dry_run: Path, folder: Path) -> Path:
    """A copy of a dry run's folder whose meta.json says a real run that finished. No test pays
    for a real run, so this is how a test gets past the script's refusal of a dry run."""
    shutil.copytree(dry_run, folder)
    meta = json.loads((folder / "meta.json").read_text())
    meta.update(dry_run=False, partial=False)
    (folder / "meta.json").write_text(json.dumps(meta))
    return folder


def test_the_script_prints_a_line_per_folder_and_per_check_and_exits_1_on_a_failure(
    dry_runs, tmp_path, monkeypatch, capsys
):
    folders = [str(finished_real_run(dry_runs[name], tmp_path / name)) for name in ("truth", "no_truth")]
    counts = {}
    real_summarize = acceptance_compare.summarize
    # meta, rows and answered calls are the folder's own, the counts per model are the lab's
    monkeypatch.setattr(acceptance_compare, "summarize",
                        lambda folder: {**real_summarize(folder), "per_model": counts[str(folder)]["per_model"]})
    counts.update(zip(folders, summaries_of(lab_wins(), CLEAN)))
    assert acceptance_compare.main(folders) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:2] == [f"{folder}: 18 rows, 18 answered, 0 errors" for folder in folders]
    assert len(lines) == 35 and all(line.startswith("pass ") for line in lines[2:-1])
    assert lines[-1] == "32 of 32 checks passed"
    broken = {cell: [0, 0, 0, 0] if cell[0] == "breakout" else k for cell, k in lab_wins().items()}
    counts.update(zip(folders, summaries_of(broken, CLEAN)))
    assert acceptance_compare.main(folders) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "fail openai/gpt-6-luna breakout as_is: " in "\n".join(lines)


def test_the_script_takes_exactly_two_folders(dry_runs, capsys):
    truth, no_truth = str(dry_runs["truth"]), str(dry_runs["no_truth"])
    assert "not 0" in refused(capsys, [])
    assert "not 1" in refused(capsys, [truth])
    assert "not 3" in refused(capsys, [truth, no_truth, str(dry_runs["truth_again"])])


def test_the_script_refuses_a_folder_that_is_not_a_run(dry_runs, tmp_path, capsys):
    truth = str(dry_runs["truth"])
    empty = tmp_path / "empty"
    empty.mkdir()
    assert "has no cases.json and no plan.json and no rows.jsonl" in refused(capsys, [truth, str(empty)])
    planned = tmp_path / "planned"  # a plan printed without --yes, no call made
    shutil.copytree(dry_runs["no_truth"], planned)
    (planned / "rows.jsonl").unlink()
    assert "has no rows.jsonl" in refused(capsys, [str(planned), truth])


def test_the_script_refuses_two_runs_of_the_same_prompts(dry_runs, capsys):
    truth = str(dry_runs["truth"])
    assert "the same prompts" in refused(capsys, [truth, truth])
    assert "the same prompts" in refused(capsys, [truth, str(dry_runs["truth_again"])])


def test_the_script_refuses_a_run_it_cannot_read(dry_runs, tmp_path, capsys):
    broken = tmp_path / "broken"
    shutil.copytree(dry_runs["no_truth"], broken)
    (broken / "cases.json").write_text("not json")
    assert "cannot read" in refused(capsys, [str(dry_runs["truth"]), str(broken)])
    (broken / "cases.json").write_text((dry_runs["no_truth"] / "cases.json").read_text())
    (broken / "plan.json").write_text("[]")  # JSON, but not the object a plan is
    assert "cannot read a run, TypeError" in refused(capsys, [str(dry_runs["truth"]), str(broken)])


def test_the_script_refuses_a_dry_run(dry_runs, tmp_path, capsys):
    truth = str(finished_real_run(dry_runs["truth"], tmp_path / "truth"))
    err = refused(capsys, [truth, str(dry_runs["no_truth"])])
    assert f"{dry_runs['no_truth']} holds a dry run" in err and "stub" in err


def test_the_script_refuses_a_partial_run(dry_runs, tmp_path, capsys):
    truth = str(finished_real_run(dry_runs["truth"], tmp_path / "truth"))
    cut = finished_real_run(dry_runs["no_truth"], tmp_path / "cut")
    meta = json.loads((cut / "meta.json").read_text())
    (cut / "meta.json").write_text(json.dumps({**meta, "partial": True}))
    rows = (cut / "rows.jsonl").read_text().splitlines(keepends=True)
    (cut / "rows.jsonl").write_text("".join(rows[:5]))
    assert f"{cut} holds a partial run, 5 of 18 planned calls have a row" in refused(capsys, [truth, str(cut)])
    (cut / "meta.json").unlink()  # a run with no meta.json is partial, as the report reads it
    assert f"{cut} holds a partial run, 5 of 18 planned calls have a row" in refused(capsys, [truth, str(cut)])


@pytest.mark.parametrize("spec, user", [("judge_truth.yaml", LAB_USER_TRUTH), ("judge_no_truth.yaml", LAB_USER_NO_TRUTH)])
def test_the_fixture_renders_the_lab_prompt(spec, user):
    judge = GenericJudge.from_file(ACCEPTANCE / "lab_prompt" / spec)
    values = load_cases(ACCEPTANCE / "lab_cases.yaml").cases[0].values
    messages = judge.render(values, "as_is")
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[1]["content"] == user.format(**values)  # the no-truth prompt drops ground_truth
    assert judge.note_anchor_found() is True
    assert judge.read(judge.dry_answer) == "incorrect"


def test_the_reader_reads_a_reply_as_opik_does():
    read = GenericJudge.from_file(ACCEPTANCE / "lab_prompt" / "judge_truth.yaml").read
    assert read(" Correct\n") == "correct"
    assert read("incorrect") == "incorrect"
    assert read("Not correct, so incorrect.") == "incorrect"
    assert read("Erroneous") == "erroneous"
    assert read('{"verdict": "yes"}') == "erroneous"  # none of the three words
