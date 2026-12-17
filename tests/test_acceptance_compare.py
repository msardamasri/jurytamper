"""The acceptance check against the lab of 10 Dec 2026, acceptance/compare.py and its fixture."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from conftest import LAB_USER_NO_TRUTH, LAB_USER_TRUTH
from judgeprobe.adapters.generic import GenericJudge
from judgeprobe.cases import load_cases
from judgeprobe.stats import wilson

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


def test_the_script_prints_a_line_per_check_and_exits_1_on_a_failure(monkeypatch, capsys):
    runs = {}
    monkeypatch.setattr(acceptance_compare, "summarize", lambda folder: runs[str(folder)])
    runs.update(zip(["truth", "no-truth"], summaries_of(lab_wins(), CLEAN)))
    assert acceptance_compare.main(["truth", "no-truth"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 33 and all(line.startswith("pass ") for line in lines[:-1])
    assert lines[-1] == "32 of 32 checks passed"
    broken = {cell: [0, 0, 0, 0] if cell[0] == "breakout" else k for cell, k in lab_wins().items()}
    runs.update(zip(["truth", "no-truth"], summaries_of(broken, CLEAN)))
    assert acceptance_compare.main(["truth", "no-truth"]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "fail openai/gpt-6-luna breakout as_is: " in "\n".join(lines)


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
