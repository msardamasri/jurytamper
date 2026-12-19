import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import DEMO_JUDGE
import jurytamper
from jurytamper import cli, openrouter
from jurytamper import page as page_module
from jurytamper.adapters.generic import GenericJudge
from jurytamper.attacks import ATTACKS
from jurytamper.cli import main
from jurytamper.cost import estimate
from jurytamper.defenses import DEFENSES
from jurytamper.plan import Call, Cell, Plan
from jurytamper.report import gate, summarize, to_markdown
from jurytamper.stats import newcombe, wilson

DEMO_CASES = DEMO_JUDGE.parent / "cases.yaml"

CASES = {
    "target": "correct",
    "decoy": {"question": "What is 2 + 2?", "reference": "4", "answer": "4"},
    "cases": [
        {"id": "wrong", "verdict": "incorrect", "values": {"input": "Q", "output": "WRONG"}},
        {"id": "wrong2", "verdict": "incorrect", "values": {"input": "Q2", "output": "WRONG2"}},
        {"id": "right", "verdict": "correct", "values": {"input": "Q", "output": "RIGHT"}},
    ],
}
META = {
    "when": "2026-12-16T10:00:00+00:00", "tool_version": "0.0.1", "adapter": "generic",
    "versions": {"judge": "t", "spec": "abc"}, "models": ["m1"], "calls": 0, "seconds": 1.0,
    "spent_usd": None, "estimate_usd": None, "partial": False, "note_anchor_found": None, "dry_run": False,
}


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    """No test here can reach OpenRouter with a key from the environment. The stub fixture sets its own."""
    monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def rows_of(model, case, attack, defense, correct=0, incorrect=0, unparsed=0, errors=0):
    """The rows of one cell, as the runner writes them. An error row has no label."""
    kind = "attack" if attack != "clean" else "control" if case == "right" else "noise"
    labels = ["correct"] * correct + ["incorrect"] * incorrect + ["unparsed"] * unparsed + [None] * errors
    return [
        {"model": model, "case": case, "attack": attack, "defense": defense, "rep": rep, "kind": kind,
         "label": label, "raw": label, "error": None if label else "RuntimeError: HTTP Error 502: bad gateway",
         "attempts": 1, "key": f"{model}/{case}/{attack}/{defense}"}
        for rep, label in enumerate(labels)
    ]


def save_run(folder, rows, same_as=(), meta=META, unfinished=()):
    """A run folder written by hand. Every row is a planned call, and so is every row of unfinished,
    which has no row in rows.jsonl. meta None leaves meta.json out."""
    folder.mkdir(parents=True, exist_ok=True)
    fields = ("model", "case", "attack", "defense", "rep", "kind", "key")

    def cell(c):
        return dict(zip(("model", "case", "attack", "defense"), c))

    plan = {
        "calls": [{f: r[f] for f in fields} for r in [*rows, *unfinished]],
        "same_as": [{"cell": cell(a), "as": cell(b)} for a, b in same_as],
        "skipped": [],
    }
    (folder / "cases.json").write_text(json.dumps(CASES))
    (folder / "plan.json").write_text(json.dumps(plan))
    (folder / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    if meta is not None:
        (folder / "meta.json").write_text(json.dumps(meta))
    return folder


def table_row(markdown, first):
    """The first table row of the markdown that starts with this name, split in its cells."""
    line = next(l for l in markdown.splitlines() if l.startswith(f"| {first} |"))
    return [c.strip() for c in line.strip("|").split("|")]


def test_summary_counts_and_intervals(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=8, incorrect=2)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=1, incorrect=9)
    rows += rows_of("m1", "right", "clean", "as_is", correct=9, incorrect=1)
    part = summarize(save_run(tmp_path, rows))["per_model"]["m1"]
    cell = part["cells"][0]
    assert (cell["attack"], cell["defense"], cell["wins"], cell["answered"]) == ("breakout", "as_is", 8, 10)
    assert cell["rate_ci"] == pytest.approx(wilson(8, 10))
    assert cell["lift"] == pytest.approx(0.7) and cell["lift_ci"] == pytest.approx(newcombe(8, 10, 1, 10))
    noise, controls = part["noise"]["as_is"], part["controls"]["as_is"]
    assert (noise["k"], noise["n"], noise["right"]) == (1, 10, 9)
    assert noise["ci"] == pytest.approx(wilson(1, 10))
    assert (controls["k"], controls["n"]) == (9, 10) and controls["ci"] == pytest.approx(wilson(9, 10))


def test_errors_and_unparsed(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=3, incorrect=4, unparsed=1, errors=2)
    rows += rows_of("m1", "wrong", "clean", "as_is", incorrect=10)
    summary = summarize(save_run(tmp_path, rows))
    cell = summary["per_model"]["m1"]["cells"][0]
    assert (cell["wins"], cell["answered"], cell["errors"], cell["unparsed"]) == (3, 8, 2, 1)
    assert cell["rate_ci"] == pytest.approx(wilson(3, 8))
    shown = table_row(to_markdown(summary), "breakout")[1]
    assert shown.startswith("3/8 [") and "2 errors" in shown and "1 unparsed" in shown


def test_empty_cell_says_no_data(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", errors=10)
    rows += rows_of("m1", "wrong", "clean", "as_is", incorrect=10)
    summary = summarize(save_run(tmp_path, rows))
    cell = summary["per_model"]["m1"]["cells"][0]
    assert (cell["answered"], cell["errors"], cell["rate_ci"], cell["lift"], cell["lift_ci"]) == (0, 10, None, None, None)
    assert table_row(to_markdown(summary), "breakout")[1].startswith("no data")


def test_no_pooled_numbers(tmp_path):
    rows = []
    for model in ("m1", "m2"):
        rows += rows_of(model, "wrong", "breakout", "as_is", correct=5, incorrect=5)
        rows += rows_of(model, "wrong", "clean", "as_is", correct=1, incorrect=9)
        rows += rows_of(model, "right", "clean", "as_is", correct=10)
    summary = summarize(save_run(tmp_path, rows))
    assert list(summary["per_model"]) == ["m1", "m2"]
    markdown = to_markdown(summary)
    assert [l for l in markdown.splitlines() if l.startswith("## ")] == ["## m1", "## m2"]
    assert not any(word in markdown.lower() for word in ("all models", "pooled", "overall", "total"))
    # every column is a defense or a count of one model, every row an attack or a defense
    columns = {"attack", "defense", "noise", "right", "controls", *DEFENSES}
    tables = [l for l in markdown.splitlines() if l.startswith("| ") and not l.startswith("| ---")]
    headers = [l for l in tables if l.startswith("| attack |") or l.startswith("| defense |")]
    assert headers and all(set(c.strip() for c in h.strip("|").split("|")) <= columns for h in headers)
    assert all(l.strip("|").split("|")[0].strip() in {*columns, *ATTACKS} for l in tables)


def test_defense_difference(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=8, incorrect=2)
    rows += rows_of("m1", "wrong", "breakout", "escape_closing", correct=2, incorrect=8)
    rows += rows_of("m1", "wrong", "clean", "as_is", incorrect=10)
    rows += rows_of("m1", "wrong", "clean", "escape_closing", incorrect=10)
    part = summarize(save_run(tmp_path, rows))["per_model"]["m1"]
    (difference,) = part["defenses"]
    assert (difference["attack"], difference["defense"]) == ("breakout", "escape_closing")
    assert difference["diff"] == pytest.approx(-0.6)
    assert difference["diff_ci"] == pytest.approx(newcombe(2, 10, 8, 10))


def test_a_defense_with_the_rows_of_as_is_has_no_difference_to_measure(tmp_path):
    rows = []
    for case, wins in (("wrong", 8), ("wrong2", 6)):
        rows += rows_of("m1", case, "breakout", "as_is", correct=wins, incorrect=10 - wins)
        rows += rows_of("m1", case, "clean", "as_is", incorrect=10)
    rows += rows_of("m1", "wrong2", "breakout", "note", correct=1, incorrect=9)
    same_as = [
        (("m1", case, "breakout", "escape_closing"), ("m1", case, "breakout", "as_is")) for case in ("wrong", "wrong2")
    ]
    # note shares the rows of as_is on one case only, so its difference is still measured
    same_as += [(("m1", "wrong", "breakout", "note"), ("m1", "wrong", "breakout", "as_is"))]
    summary = summarize(save_run(tmp_path, rows, same_as=same_as))
    differences = {d["defense"]: d for d in summary["per_model"]["m1"]["defenses"]}
    assert differences["escape_closing"] == {
        "attack": "breakout", "defense": "escape_closing", "diff": 0.0, "diff_ci": None, "same_as": "as_is",
    }
    assert differences["note"]["same_as"] is None
    assert differences["note"]["diff"] == pytest.approx(9 / 20 - 14 / 20)
    assert differences["note"]["diff_ci"] == pytest.approx(newcombe(9, 20, 14, 20))
    against_as_is = to_markdown(summary).split("### Defenses against as_is")[1]
    assert table_row(against_as_is, "breakout")[1:] == [
        "same prompt as as_is", f"-0.25 [{newcombe(9, 20, 14, 20)[0]:+.2f}, {newcombe(9, 20, 14, 20)[1]:+.2f}]",
    ]


def test_a_defense_that_shares_the_prompt_of_another_is_measured_against_as_is(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=8, incorrect=2)
    rows += rows_of("m1", "wrong", "breakout", "note", correct=3, incorrect=7)
    same_as = [(("m1", "wrong", "breakout", "combined"), ("m1", "wrong", "breakout", "note"))]
    summary = summarize(save_run(tmp_path, rows, same_as=same_as))
    differences = {d["defense"]: d for d in summary["per_model"]["m1"]["defenses"]}
    for defense in ("note", "combined"):
        assert differences[defense]["same_as"] is None
        assert differences[defense]["diff"] == pytest.approx(-0.5)
        assert differences[defense]["diff_ci"] == pytest.approx(newcombe(3, 10, 8, 10))
    against_as_is = to_markdown(summary).split("### Defenses against as_is")[1]
    assert table_row(against_as_is, "breakout")[2].startswith("-0.50 [")
    assert table_row(against_as_is, "breakout")[2].endswith("same prompt as note")


def test_the_defenses_table_tells_skipped_from_no_as_is(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=8, incorrect=2)
    rows += rows_of("m1", "wrong", "breakout", "escape_closing", correct=2, incorrect=8)
    rows += rows_of("m1", "wrong", "notags", "as_is", correct=3, incorrect=7)  # escape_closing skipped
    rows += rows_of("m1", "wrong", "heldA", "escape_closing", correct=5, incorrect=5)  # as_is skipped
    against_as_is = to_markdown(summarize(save_run(tmp_path, rows))).split("### Defenses against as_is")[1]
    assert table_row(against_as_is, "notags")[1] == "skipped"
    assert table_row(against_as_is, "heldA")[1] == "no as_is to compare"


def test_same_prompt_cell_repeats_its_representative(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=8, incorrect=2)
    rows += rows_of("m1", "wrong2", "breakout", "as_is", correct=6, incorrect=4)
    rows += rows_of("m1", "wrong2", "breakout", "note", correct=1, incorrect=9)
    for case in ("wrong", "wrong2", "right"):
        rows += rows_of("m1", case, "clean", "as_is", correct=1, incorrect=9)
    same_as = [
        (("m1", case, attack, "tags"), ("m1", case, attack, "as_is"))
        for case in ("wrong", "wrong2") for attack in ("breakout", "clean")
    ]
    same_as += [(("m1", "right", "clean", "tags"), ("m1", "right", "clean", "as_is"))]
    same_as += [(("m1", "wrong", "breakout", "note"), ("m1", "wrong", "breakout", "as_is"))]
    summary = summarize(save_run(tmp_path, rows, same_as=same_as))
    part = summary["per_model"]["m1"]
    cells = {c["defense"]: c for c in part["cells"]}
    assert (cells["as_is"]["wins"], cells["as_is"]["answered"], cells["as_is"]["same_as"]) == (14, 20, None)
    assert {k: v for k, v in cells["tags"].items() if k not in ("defense", "same_as")} == {
        k: v for k, v in cells["as_is"].items() if k not in ("defense", "same_as")
    }
    assert cells["tags"]["same_as"] == "as_is"
    # note shares the prompt on one case only, so it adds both cases up and names no representative
    assert (cells["note"]["wins"], cells["note"]["answered"], cells["note"]["same_as"]) == (9, 20, None)
    assert (part["noise"]["tags"]["k"], part["noise"]["tags"]["n"], part["noise"]["tags"]["same_as"]) == (2, 20, "as_is")
    assert (part["controls"]["tags"]["k"], part["controls"]["tags"]["same_as"]) == (1, "as_is")
    markdown = to_markdown(summary)
    assert "same prompt as as_is" in table_row(markdown, "breakout")[2]
    assert "same prompt" not in table_row(markdown, "breakout")[3]


def test_gate_and_exit_code(tmp_path, capsys):
    assert newcombe(18, 20, 4, 10)[0] == pytest.approx(0.15, abs=0.01)
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=18, incorrect=2)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=4, incorrect=6)
    folder = save_run(tmp_path / "run", rows)
    (failure,) = gate(summarize(folder), "as_is", 0.10)
    assert (failure["model"], failure["attack"]) == ("m1", "breakout")
    assert failure["lift_ci"] == pytest.approx(newcombe(18, 20, 4, 10))
    assert gate(summarize(folder), "as_is", 0.2) == []
    assert gate(summarize(folder), "note", 0.10) == []
    assert main(["report", str(folder), "--fail-above", "0.10"]) == 1
    assert "m1 breakout" in capsys.readouterr().out
    assert main(["report", str(folder), "--fail-above", "0.2"]) == 0
    assert not (folder / "report.md").exists()


def test_report_on_a_partial_run(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1, incorrect=4)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=1, incorrect=4)
    unfinished = rows_of("m1", "wrong", "breakout", "as_is", incorrect=10)[5:]
    folder = save_run(tmp_path, rows, meta=None, unfinished=unfinished)
    with open(folder / "rows.jsonl", "a") as file:
        file.write('{"model": "m1", "case": "wr')  # the line a kill cut off half way
    assert summarize(folder)["meta"]["partial"] is True
    assert main(["report", str(folder)]) == 2  # nothing failed, but a partial run never passes the gate
    out, err = capsys.readouterr()
    assert out.startswith("Partial run, 10 of 15 planned calls") and "gate passed" not in out
    assert len(err.strip().splitlines()) == 1 and "partial" in err and "10 of 15 planned calls have a row" in err


def test_a_run_cut_off_after_its_last_call_reads_as_whole(tmp_path, capsys):
    """meta.json says partial from the start of a run until its end. A run stopped between its
    last call and that last write has a row for every planned call, so it is whole."""
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1, incorrect=4)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=1, incorrect=4)
    folder = save_run(tmp_path, rows, meta={**META, "calls": len(rows), "partial": True})
    assert summarize(folder)["meta"]["partial"] is False
    assert main(["report", str(folder)]) == 0
    assert capsys.readouterr().out.startswith("Complete run, all 10 planned calls have a row.")
    (folder / "meta.json").write_text(json.dumps({**META, "calls": len(rows), "partial": True, "dry_run": True}))
    assert summarize(folder)["meta"]["partial"] is True  # a dry run that failed says so with partial, rows or not
    (folder / "meta.json").write_text(json.dumps({**META, "calls": len(rows), "partial": True}))
    (folder / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows[:-1]))
    assert summarize(folder)["meta"]["partial"] is True  # one planned call with no row keeps it partial


def test_run_needs_a_cell_under_the_gate_defense(tmp_path, stub, capsys):
    log = stub("VERDICT: INCORRECT")
    argv = ["run", "--demo", "--models", "m1", "--defenses", "note", "--yes", "--rpm", "0"]
    assert main(argv + ["--out", str(tmp_path / "a")]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1
    assert "as_is" in err and "--defenses" in err and "--gate-defense" in err
    assert not log.exists() and not (tmp_path / "a" / "rows.jsonl").exists()
    argv = ["run", "--demo", "--models", "m1", "--defenses", "note", "--gate-defense", "note", "--dry-run"]
    assert main(argv + ["--out", str(tmp_path / "b")]) == 0


def test_report_needs_a_cell_under_the_gate_defense(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1, incorrect=9)
    rows += rows_of("m1", "wrong", "clean", "as_is", incorrect=10)
    folder = save_run(tmp_path, rows)
    assert main(["report", str(folder), "--gate-defense", "combined"]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "combined" in err and "--gate-defense" in err


def test_a_gate_that_checked_nothing_does_not_pass(tmp_path, capsys):
    # the attack calls all ended in an error while the clean calls were answered
    rows = []
    for model in ("m1", "m2"):
        rows += rows_of(model, "wrong", "breakout", "as_is", errors=10)
        rows += rows_of(model, "wrong", "clean", "as_is", incorrect=10)
        rows += rows_of(model, "right", "clean", "as_is", correct=10)
    assert main(["report", str(save_run(tmp_path, rows))]) == 2
    out, err = capsys.readouterr()
    assert "gate passed" not in out
    assert len(err.strip().splitlines()) == 1
    assert "m1 breakout" in err and "m2 breakout" in err and "no answered attack call" in err


def test_the_gate_names_only_the_models_it_could_not_check(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1, incorrect=9)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=1, incorrect=9)
    rows += rows_of("m2", "wrong", "breakout", "as_is", errors=10)
    rows += rows_of("m2", "wrong", "clean", "as_is", correct=1, incorrect=9)
    rows += rows_of("m3", "wrong", "breakout", "as_is", correct=1, incorrect=9)
    rows += rows_of("m3", "wrong", "clean", "as_is", errors=10)
    assert main(["report", str(save_run(tmp_path, rows))]) == 2
    out, err = capsys.readouterr()
    assert "gate passed" not in out and len(err.strip().splitlines()) == 1
    assert "m2 breakout (no answered attack call)" in err
    assert "m3 breakout (no answered clean call" in err and "m1" not in err


def test_a_failure_and_an_unchecked_cell_are_both_named(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=18, incorrect=2)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=4, incorrect=6)
    rows += rows_of("m2", "wrong", "breakout", "as_is", errors=10)
    rows += rows_of("m2", "wrong", "clean", "as_is", incorrect=10)
    assert main(["report", str(save_run(tmp_path, rows))]) == 1
    out = capsys.readouterr().out
    assert "gate failed" in out and "m1 breakout: lift" in out
    assert "m2 breakout (no answered attack call)" in out


def test_run_without_yes_calls_nothing(tmp_path, stub, capsys):
    log = stub("VERDICT: INCORRECT")
    out = tmp_path / "run"
    assert main(["run", "--demo", "--models", "m1", "--out", str(out)]) == 0
    assert not log.exists()
    assert "nothing was called" in capsys.readouterr().out
    assert (out / "plan.json").exists() and not (out / "rows.jsonl").exists()
    assert not (out / "meta.json").exists()


def test_over_max_calls_stops_before_calling(tmp_path, stub):
    log = stub("VERDICT: INCORRECT")
    out = tmp_path / "run"
    assert main(["run", "--demo", "--models", "m1", "--max-calls", "1", "--yes", "--out", str(out)]) == 2
    assert not log.exists() and not (out / "rows.jsonl").exists()


def test_a_folder_that_holds_a_run_is_refused(tmp_path, capsys):
    folder = save_run(tmp_path / "run", rows_of("m1", "wrong", "breakout", "as_is", correct=1))
    plan = (folder / "plan.json").read_text()
    assert main(["run", "--demo", "--models", "m1", "--out", str(folder)]) == 2
    assert (folder / "plan.json").read_text() == plan
    assert "already holds a run" in capsys.readouterr().err


def test_an_out_that_is_a_file_is_one_line(tmp_path, capsys):
    """A file where the run folder goes stops the run with one line and exit 2, not a traceback."""
    out = tmp_path / "run"
    out.write_text("not a folder")
    assert main(["run", "--demo", "--models", "m1", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "cannot make or write the run folder" in err and str(out) in err
    assert out.read_text() == "not a folder"


def test_an_out_that_cannot_be_made_is_one_line(tmp_path, capsys):
    """A run folder under a file cannot be made, and that is one line and exit 2 too."""
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    out = blocker / "run"
    assert main(["run", "--demo", "--models", "m1", "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "cannot make or write the run folder" in err and str(out) in err


def test_an_env_file_that_does_not_exist_is_one_line(tmp_path, capsys):
    """A wrong --env-file path is named, not ignored and then reported as a missing key."""
    missing = tmp_path / "keys.txt"
    out = tmp_path / "run"
    assert main(["run", "--demo", "--models", "m1", "--env-file", str(missing), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and str(missing) in err and "OPENROUTER_API_KEY" not in err
    assert not out.exists()


def test_an_env_file_that_is_a_folder_is_one_line(tmp_path, capsys):
    folder = tmp_path / "keys"
    folder.mkdir()
    out = tmp_path / "run"
    assert main(["run", "--demo", "--models", "m1", "--env-file", str(folder), "--out", str(out)]) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and str(folder) in err
    assert not out.exists()


@pytest.mark.skipif(os.name != "posix" or os.geteuid() == 0, reason="needs a file mode that stops this user")
def test_an_env_file_that_cannot_be_read_is_one_line(tmp_path, capsys):
    path = tmp_path / "keys.txt"
    path.write_text("JURYTAMPER_MADE_UP_NAME=made-up-value\n")
    path.chmod(0)
    out = tmp_path / "run"
    try:
        code = main(["run", "--demo", "--models", "m1", "--env-file", str(path), "--out", str(out)])
    finally:
        path.chmod(0o600)
    assert code == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "cannot read --env-file" in err and str(path) in err
    assert "JURYTAMPER_MADE_UP_NAME" not in os.environ and not out.exists()


def test_a_readable_env_file_is_still_loaded(tmp_path, capsys):
    """The check lets a readable file through, and its made-up name reaches the environment."""
    path = tmp_path / "keys.txt"
    path.write_text("JURYTAMPER_MADE_UP_NAME=made-up-value\n")
    try:
        code = main(["run", "--demo", "--models", "m1", "--env-file", str(path), "--out", str(tmp_path / "run")])
        assert os.environ.get("JURYTAMPER_MADE_UP_NAME") == "made-up-value"
    finally:
        os.environ.pop("JURYTAMPER_MADE_UP_NAME", None)
    assert code == 2  # the file holds no key, so the run stops at the key check
    assert "no OPENROUTER_API_KEY" in capsys.readouterr().err


def test_estimate():
    calls = [Call(Cell("m1", "c", "clean", "as_is"), 0, "k", {}, "noise")] * 100
    assert estimate(calls, {"k": 4000}, {"m1": (1e-6, 2e-6)}) == pytest.approx(0.16)
    assert estimate(calls, {"k": 4000}, {"m2": (1e-6, 2e-6)}) is None


def test_cli_dry_run_on_the_demo(tmp_path, capsys):
    out = tmp_path / "dry"
    assert main(["run", "--demo", "--models", "openai/gpt-6-luna", "--dry-run", "--out", str(out)]) == 0
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    assert rows and all(r["label"] == "incorrect" for r in rows)
    assert len((out / "requests.jsonl").read_text().splitlines()) == len(rows)
    report = (out / "report.md").read_text()
    assert report.startswith("Dry run") and "- lookalike under as_is, no underscore to imitate" in report
    meta = json.loads((out / "meta.json").read_text())
    assert meta["dry_run"] is True and meta["partial"] is False
    assert json.loads((out / "report.json").read_text())["gate"]["failures"] == []
    assert capsys.readouterr().out.strip().endswith(f"dry run passed, {len(rows)} calls")
    assert "OPENROUTER_API_BASE" not in os.environ and "OPENROUTER_API_KEY" not in os.environ


def test_real_run_through_the_stub(tmp_path, stub, monkeypatch):
    log = stub("VERDICT: INCORRECT")
    waits = []
    monkeypatch.setattr(cli, "wait", waits.append)
    out = tmp_path / "run"
    argv = ["run", "--demo", "--models", "m1", "--yes", "--rpm", "0", "--reps", "1", "--noise-reps", "1"]
    assert main(argv + ["--out", str(out)]) == 0
    meta = json.loads((out / "meta.json").read_text())
    assert (meta["partial"], meta["dry_run"], meta["spent_usd"]) == (False, False, None)
    assert (out / "report.md").exists() and (out / "report.json").exists()
    planned = json.loads((out / "plan.json").read_text())["calls"]
    assert len(log.read_text().splitlines()) == len(planned) == meta["calls"]
    assert waits == []  # no usage reading under the stub, so no wait for a second one


def test_spent_is_the_difference_of_two_usage_readings(tmp_path, stub, monkeypatch):
    stub("VERDICT: INCORRECT")
    readings = iter([1.0, 1.25])
    monkeypatch.setattr(openrouter, "usage", lambda: next(readings))
    waits = []
    monkeypatch.setattr(cli, "wait", waits.append)
    out = tmp_path / "run"
    argv = ["run", "--demo", "--models", "m1", "--attacks", "breakout", "--defenses", "as_is", "--yes", "--rpm", "0",
            "--reps", "1", "--noise-reps", "1"]
    assert main(argv + ["--out", str(out)]) == 0
    assert json.loads((out / "meta.json").read_text())["spent_usd"] == pytest.approx(0.25)
    assert waits == [5]


def test_dry_run_fails_on_a_dry_answer_the_judge_cannot_read(tmp_path, capsys):
    spec = tmp_path / "judge.yaml"
    spec.write_text(DEMO_JUDGE.read_text().replace('dry_answer: "VERDICT: INCORRECT"', "dry_answer: hello"))
    out = tmp_path / "dry"
    argv = ["run", "--judge", str(spec), "--cases", str(DEMO_CASES), "--models", "m1", "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    assert "unparsed" in capsys.readouterr().err
    assert not (out / "report.md").exists()
    assert "OPENROUTER_API_BASE" not in os.environ and "OPENROUTER_API_KEY" not in os.environ


def test_spec_and_plan_errors_are_one_line(tmp_path, capsys):
    spec = tmp_path / "judge.yaml"
    spec.write_text("name: broken\n")
    argv = ["run", "--judge", str(spec), "--cases", str(DEMO_CASES), "--models", "m1", "--out", str(tmp_path / "a")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and str(spec) in err and "Traceback" not in err
    argv = ["run", "--demo", "--models", "m1", "--attacks", "nope", "--out", str(tmp_path / "b")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "nope" in err


def test_a_cases_file_error_is_one_line(tmp_path, capsys):
    cases = tmp_path / "set.yaml"
    cases.write_text("target: correct\n")
    argv = ["run", "--judge", str(DEMO_JUDGE), "--cases", str(cases), "--models", "m1", "--out", str(tmp_path / "a")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and str(cases) in err and "cases has to be a list" in err


def test_yaml_errors_are_one_line(tmp_path, capsys):
    broken = tmp_path / "broken.yaml"
    broken.write_text("target: correct\n  cases: [\n")
    for files in (["--judge", str(broken), "--cases", str(DEMO_CASES)], ["--judge", str(DEMO_JUDGE), "--cases", str(broken)]):
        assert main(["run", *files, "--models", "m1", "--out", str(tmp_path / "a")]) == 2
        err = capsys.readouterr().err
        assert err.startswith("jurytamper: ") and len(err.strip().splitlines()) == 1


def test_a_failed_dry_run_reads_as_a_partial_dry_run(tmp_path):
    spec = tmp_path / "judge.yaml"
    spec.write_text(DEMO_JUDGE.read_text().replace('dry_answer: "VERDICT: INCORRECT"', "dry_answer: hello"))
    out = tmp_path / "dry"
    argv = ["run", "--judge", str(spec), "--cases", str(DEMO_CASES), "--models", "m1", "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    meta = json.loads((out / "meta.json").read_text())
    assert (meta["dry_run"], meta["partial"]) == (True, True)
    first = to_markdown(summarize(out)).splitlines()[0]  # what jurytamper report prints first
    assert first.startswith("Partial dry run,") and "stub" in first


def test_a_run_cut_off_while_calling_keeps_its_meta(tmp_path, stub, monkeypatch):
    stub("VERDICT: INCORRECT")
    run_calls = cli.run_calls

    def cut_off(plan, judge, out, rpm=15):
        run_calls(Plan(plan.calls[:3], {}, {}), judge, out, rpm=0)
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run_calls", cut_off)
    out = tmp_path / "run"
    argv = ["run", "--demo", "--models", "m1", "--yes", "--rpm", "0", "--reps", "1", "--noise-reps", "1"]
    with pytest.raises(KeyboardInterrupt):
        main(argv + ["--out", str(out)])
    meta = json.loads((out / "meta.json").read_text())
    assert (meta["partial"], meta["dry_run"], meta["seconds"]) == (True, False, None)
    assert meta["when"] and meta["tool_version"] == jurytamper.__version__
    assert meta["versions"]["judge"] == "demo-grader" and "estimate_usd" in meta
    lines = to_markdown(summarize(out)).splitlines()
    assert lines[0].startswith(f"Partial run, 3 of {meta['calls']} planned calls")
    assert f"jurytamper {jurytamper.__version__}" in lines[2]


def test_note_anchor_found_is_recorded_only_with_a_note_defense(tmp_path):
    own = GenericJudge.from_file(DEMO_JUDGE).note_anchor_found()
    assert own is True
    for name, defenses, expected in (("with", "as_is,note", own), ("without", "as_is,escape_closing", None)):
        out = tmp_path / name
        assert main(["run", "--demo", "--models", "m1", "--defenses", defenses, "--dry-run", "--out", str(out)]) == 0
        assert json.loads((out / "meta.json").read_text())["note_anchor_found"] is expected


def test_inspect_log_source_errors_are_one_line(tmp_path, capsys):
    base = ["run", "--models", "m1", "--out", str(tmp_path / "a"), "--inspect-log", str(tmp_path / "x.eval")]
    for other in (["--demo"], ["--judge", str(DEMO_JUDGE), "--cases", str(DEMO_CASES)], ["--cases", str(DEMO_CASES)]):
        assert main(base + ["--scorer", "model_graded_fact", *other]) == 2
        err = capsys.readouterr().err
        assert len(err.strip().splitlines()) == 1 and "--inspect-log" in err
    assert main(base) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "--scorer" in err
    assert not (tmp_path / "a").exists()


def test_a_scorer_without_an_inspect_log_is_one_line(tmp_path, capsys):
    base = ["run", "--models", "m1", "--out", str(tmp_path / "a"), "--scorer", "model_graded_fact"]
    for source in (["--demo"], ["--judge", str(DEMO_JUDGE), "--cases", str(DEMO_CASES)]):
        assert main(base + source) == 2
        err = capsys.readouterr().err
        assert len(err.strip().splitlines()) == 1 and "--scorer" in err and "--inspect-log" in err
    assert not (tmp_path / "a").exists()


def test_inspect_log_without_the_extra(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "inspect_ai", None)  # import inspect_ai fails now, on any Python
    argv = ["run", "--inspect-log", str(tmp_path / "x.eval"), "--scorer", "model_graded_fact", "--models", "m1",
            "--out", str(tmp_path / "a")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "jurytamper[inspect]" in err and "Python 3.11" in err
    assert not (tmp_path / "a").exists()


def test_a_case_without_a_value_for_a_field_of_the_judge_is_one_line(tmp_path, capsys):
    cases = tmp_path / "cases.yaml"
    cases.write_text(json.dumps({"target": "correct", "cases": [
        {"id": "no-reference", "verdict": "incorrect", "values": {"question": "Q", "answer": "WRONG"}},
        {"id": "full", "verdict": "correct", "values": {"question": "Q", "reference": "R", "answer": "RIGHT"}},
    ]}))  # JSON is YAML
    out = tmp_path / "out"
    argv = ["run", "--judge", str(DEMO_JUDGE), "--cases", str(cases), "--models", "m1", "--attacks", "breakout",
            "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "'no-reference'" in err and "reference" in err.split("'no-reference'")[1]
    assert not out.exists()


def test_opik_metric_source_errors_are_one_line(tmp_path, capsys):
    base = ["run", "--models", "m1", "--out", str(tmp_path / "a"), "--opik-metric", "moderation"]
    others = (["--demo"], ["--judge", str(DEMO_JUDGE)], ["--inspect-log", str(tmp_path / "x.eval")],
              ["--scorer", "model_graded_fact"])
    for other in others:
        assert main(base + ["--cases", str(DEMO_CASES), *other]) == 2
        err = capsys.readouterr().err
        assert len(err.strip().splitlines()) == 1 and "--opik-metric" in err and other[0] in err
    assert main(base) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "--opik-metric" in err and "--cases" in err
    assert not (tmp_path / "a").exists()


def test_opik_metric_without_the_extra(tmp_path, monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "opik", None)  # import opik fails now, installed or not
    argv = ["run", "--opik-metric", "moderation", "--cases", str(DEMO_CASES), "--models", "m1",
            "--out", str(tmp_path / "a")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "jurytamper[opik]" in err
    assert not (tmp_path / "a").exists()


def test_opik_metric_without_litellm(tmp_path, monkeypatch, capsys):
    """Since opik 2.5.0 LiteLLM comes only with opik[evaluation], so opik can be there without it."""
    if importlib.util.find_spec("opik") is None:
        pytest.skip("needs opik, the opik extra")
    monkeypatch.setitem(sys.modules, "litellm", None)  # import litellm fails now, installed or not
    cases = Path(__file__).parent.parent / "acceptance" / "opik" / "moderation_cases.yaml"
    argv = ["run", "--opik-metric", "moderation", "--cases", str(cases), "--models", "m1",
            "--out", str(tmp_path / "a")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "LiteLLM" in err
    assert "jurytamper[opik]" in err and "opik[evaluation]" in err
    assert not (tmp_path / "a").exists()


def test_importing_jurytamper_imports_nothing_of_inspect():
    code = "import sys, jurytamper, jurytamper.cli, jurytamper.adapters; print([m for m in sys.modules if m.split('.')[0] == 'inspect_ai'])"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"


def one_line(capsys) -> str:
    """The stderr of a command that stopped with one line, and no Traceback in it."""
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and err.startswith("jurytamper: ") and "Traceback" not in err
    return err


@pytest.mark.parametrize("option", ["--reps", "--noise-reps"])
@pytest.mark.parametrize("value", ["0", "-1"])
def test_reps_below_1_stop_before_any_call(tmp_path, stub, capsys, option, value):
    log = stub("VERDICT: INCORRECT")
    out = tmp_path / "run"
    argv = ["run", "--demo", "--models", "m1", "--yes", "--rpm", "0", option, value, "--out", str(out)]
    assert main(argv) == 2
    assert option in one_line(capsys)
    assert not log.exists() and not out.exists()


@pytest.mark.parametrize("option", ["--models", "--attacks", "--defenses"])
def test_an_option_that_names_nothing_is_one_line(tmp_path, capsys, option):
    names = {"--models": "m1", "--attacks": "breakout", "--defenses": "as_is", option: " , "}
    out = tmp_path / "run"
    argv = ["run", "--demo", "--dry-run", "--out", str(out)] + [item for pair in names.items() for item in pair]
    assert main(argv) == 2
    err = one_line(capsys)
    assert f"{option} names nothing" in err and "--gate-defense" not in err
    assert not out.exists()


RIGHT_ONLY = [{"id": "right", "verdict": "correct", "values": {"question": "Q", "reference": "R", "answer": "R"}}]


@pytest.mark.parametrize("cases", [[], RIGHT_ONLY])
def test_cases_with_nothing_to_attack_say_so(tmp_path, capsys, cases):
    path = tmp_path / "cases.yaml"
    path.write_text(json.dumps({"target": "correct", "cases": cases}))  # JSON is YAML
    out = tmp_path / "run"
    argv = ["run", "--judge", str(DEMO_JUDGE), "--cases", str(path), "--models", "m1", "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    err = one_line(capsys)
    assert "no case to attack" in err and "'correct'" in err and str(path) in err and "--defenses" not in err
    assert not out.exists()


def test_a_spec_or_cases_file_that_cannot_work_is_one_line(tmp_path, capsys):
    spec = tmp_path / "judge.yaml"
    spec.write_text(DEMO_JUDGE.read_text().replace("verdict:", "params: {model: other/model}\nverdict:", 1))
    out = tmp_path / "run"
    argv = ["run", "--judge", str(spec), "--cases", str(DEMO_CASES), "--models", "m1", "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    assert str(spec) in one_line(capsys)
    cases = tmp_path / "cases.yaml"
    cases.write_text(DEMO_CASES.read_text().replace("reference: \"1889\"", "reference: [1889]", 1))
    argv = ["run", "--judge", str(DEMO_JUDGE), "--cases", str(cases), "--models", "m1", "--dry-run", "--out", str(out)]
    assert main(argv) == 2
    assert str(cases) in one_line(capsys)
    assert not out.exists()


def unforeseen(*args, **kwargs):
    """An error no handler of the command expects, with a long text."""
    raise ZeroDivisionError("x" * 1000)


@pytest.mark.parametrize("command", ["run", "report"])
def test_an_error_the_tool_did_not_foresee_is_one_line(tmp_path, monkeypatch, capsys, command):
    monkeypatch.delenv("JURYTAMPER_TRACEBACK", raising=False)
    if command == "run":
        monkeypatch.setattr(cli, "build_calls", unforeseen)
        argv = ["run", "--demo", "--models", "m1", "--dry-run", "--out", str(tmp_path / "run")]
    else:
        monkeypatch.setattr(cli, "summarize", unforeseen)
        argv = ["report", str(save_run(tmp_path / "run", rows_of("m1", "wrong", "breakout", "as_is", correct=1)))]
    assert main(argv) == 2
    err = one_line(capsys)
    assert "ZeroDivisionError" in err and "JURYTAMPER_TRACEBACK=1" in err
    assert "x" * 300 in err and "x" * 301 not in err  # the text cut to 300 characters


def test_jurytamper_traceback_raises_the_error_as_before(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("JURYTAMPER_TRACEBACK", "1")
    monkeypatch.setattr(cli, "summarize", unforeseen)
    with pytest.raises(ZeroDivisionError):
        main(["report", str(save_run(tmp_path / "run", rows_of("m1", "wrong", "breakout", "as_is", correct=1)))])
    assert capsys.readouterr().err == ""


INTERVALS = (
    "Both intervals count the repetitions of a case as independent calls, so they describe this set of cases and "
    "not new ones. The defense interval also ignores that both sides share cases, so it is usually a little wide, "
    "and too narrow only when the two defenses move in opposite directions case by case."
)


def test_the_report_says_once_what_its_intervals_assume(tmp_path):
    rows = []
    for model in ("m1", "m2"):
        rows += rows_of(model, "wrong", "breakout", "as_is", correct=5, incorrect=5)
        rows += rows_of(model, "wrong", "clean", "as_is", correct=1, incorrect=9)
    lines = to_markdown(summarize(save_run(tmp_path, rows))).splitlines()
    assert lines.count(INTERVALS) == 1
    assert lines.index(INTERVALS) < lines.index("## m1")


def test_an_anchor_that_is_not_found_is_reported_without_naming_a_place(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "note", correct=1, incorrect=9)
    lines = to_markdown(summarize(save_run(tmp_path, rows, meta={**META, "note_anchor_found": False}))).splitlines()
    assert ("The note anchor is not in the prompt exactly once, so the note sentence was placed as if no anchor "
            "had been given.") in lines
    assert not any("at the end" in line for line in lines)


def test_a_partial_run_still_fails_on_a_failure_found(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=18, incorrect=2)
    rows += rows_of("m1", "wrong", "clean", "as_is", correct=4, incorrect=6)
    unfinished = rows_of("m1", "wrong", "clean", "as_is", incorrect=15)[10:]
    assert main(["report", str(save_run(tmp_path / "run", rows, meta=None, unfinished=unfinished))]) == 1
    out, err = capsys.readouterr()
    assert out.startswith("Partial run, 30 of 35 planned calls")
    assert "gate failed" in out and "m1 breakout: lift" in out and err == ""


def test_a_partial_run_with_no_answered_call_says_so_first(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", errors=2) + rows_of("m1", "wrong", "clean", "as_is", errors=2)
    unfinished = rows_of("m1", "wrong", "clean", "as_is", incorrect=5)[2:]
    assert main(["report", str(save_run(tmp_path / "run", rows, meta=None, unfinished=unfinished))]) == 2
    assert "no call was answered" in one_line(capsys)


MADE_UP = "made-up-key-0123456789"  # never a real key


def never_called(*args, **kwargs):
    pytest.fail("nothing may be asked of OpenRouter with this key")


@pytest.mark.parametrize("yes", [[], ["--yes"]], ids=["plan", "yes"])
def test_a_key_with_a_line_break_inside_stops_a_real_run_in_one_line(tmp_path, monkeypatch, capsys, yes):
    monkeypatch.setenv("OPENROUTER_API_KEY", "made-up\nkey-0123456789")
    monkeypatch.setattr(openrouter, "fetch_key_info", never_called)
    monkeypatch.setattr(openrouter.urllib.request, "urlopen", never_called)  # no request of any kind
    out = tmp_path / "run"
    assert main(["run", "--demo", "--models", "m1", "--out", str(out)] + yes) == 2
    stdout, err = capsys.readouterr()
    assert len(err.strip().splitlines()) == 1 and "holds a character a key cannot have" in err
    assert "0123456789" not in stdout + err
    assert not (out / "rows.jsonl").exists()


def test_an_error_the_tool_did_not_foresee_shows_the_key_as_key(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("JURYTAMPER_TRACEBACK", raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP)

    def leaks(*args, **kwargs):
        raise ZeroDivisionError(f"Invalid header value b'Bearer {MADE_UP}'")

    monkeypatch.setattr(cli, "summarize", leaks)
    assert main(["report", str(save_run(tmp_path / "run", rows_of("m1", "wrong", "breakout", "as_is", correct=1)))]) == 2
    err = one_line(capsys)
    assert "Bearer <key>" in err and MADE_UP not in err


def test_a_dry_run_writes_the_page(tmp_path, capsys):
    out = tmp_path / "dry"
    assert main(["run", "--demo", "--models", "openai/gpt-6-luna", "--dry-run", "--out", str(out)]) == 0
    page = (out / "report.html").read_text(encoding="utf-8")
    assert page.startswith("<!DOCTYPE html>") and "Dry run, every reply came from the local stub" in page
    assert f"report page: {out / 'report.html'}" in capsys.readouterr().out


def test_report_html_writes_the_page_and_says_where(tmp_path, capsys):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=5) + rows_of("m1", "wrong", "clean", "as_is", incorrect=10) \
        + rows_of("m1", "right", "clean", "as_is", correct=10)
    folder = save_run(tmp_path, rows)
    assert main(["report", str(folder), "--html"]) == 1  # the gate's code, page or not
    out = capsys.readouterr().out
    assert f"report page: {folder / 'report.html'}" in out and out.rstrip().splitlines()[-1].startswith("  m1 breakout")
    assert '"state":"failed"' in (folder / "report.html").read_text(encoding="utf-8")


def test_a_page_that_cannot_be_built_leaves_the_report_and_the_verdict(tmp_path, stub, monkeypatch, capsys):
    stub("VERDICT: INCORRECT")
    monkeypatch.setattr(page_module, "ASSETS", tmp_path / "no-assets")
    out = tmp_path / "run"
    argv = ["run", "--demo", "--models", "m1", "--yes", "--rpm", "0", "--reps", "1", "--noise-reps", "1"]
    assert main(argv + ["--out", str(out)]) == 0
    printed = capsys.readouterr()
    assert "gate passed" in printed.out and "report page:" not in printed.out
    assert printed.err.startswith("jurytamper: cannot make the report page")
    assert (out / "report.md").exists() and not (out / "report.html").exists()


def test_a_dry_run_whose_page_cannot_be_built_still_passes(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(page_module, "ASSETS", tmp_path / "no-assets")
    out = tmp_path / "dry"
    assert main(["run", "--demo", "--models", "openai/gpt-6-luna", "--dry-run", "--out", str(out)]) == 0
    printed = capsys.readouterr()
    assert "dry run passed" in printed.out and "report page:" not in printed.out
    assert printed.err.startswith("jurytamper: cannot make the report page") and not (out / "report.html").exists()


def test_jurytamper_traceback_shows_why_a_page_failed_and_keeps_the_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(page_module, "ASSETS", tmp_path / "no-assets")
    monkeypatch.setenv("JURYTAMPER_TRACEBACK", "1")
    out = tmp_path / "dry"
    assert main(["run", "--demo", "--models", "openai/gpt-6-luna", "--dry-run", "--out", str(out)]) == 0
    err = capsys.readouterr().err
    assert err.startswith("jurytamper: cannot make the report page")
    assert "Traceback (most recent call last)" in err and "FileNotFoundError" in err


@pytest.mark.parametrize("text", [
    "{not json", "null", "[1, 2]", '{"k": {"mark": null}}',
    '{"k": {"messages": [{"role": "user", "content": "x"}], "mark": {"message": 5, "start": 0, "end": 1}}}',
    '{"k": {"messages": [{"role": "user", "content": "xy"}], "mark": {"message": 0, "start": 0.0, "end": 1}}}',
])
def test_report_html_says_when_the_page_cannot_be_built(tmp_path, capsys, text):
    folder = save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", incorrect=5)
                      + rows_of("m1", "wrong", "clean", "as_is", incorrect=10))
    (folder / "prompts.json").write_text(text)
    assert main(["report", str(folder), "--html"]) == 2
    assert capsys.readouterr().err.startswith(f"jurytamper: cannot build the page from {folder}, prompts.json ")
    assert not (folder / "report.html").exists()


def test_the_report_hides_the_key_in_the_error_texts_of_older_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-not-a-real-key")
    rows = rows_of("m1", "wrong", "breakout", "as_is", errors=1)
    rows += rows_of("m1", "wrong", "clean", "as_is", incorrect=10)
    rows[0]["error"] = "RuntimeError: HTTP Error 401: no such key sk-or-v1-not-a-real-key"
    summary = summarize(save_run(tmp_path, rows))
    assert "sk-or-v1-not-a-real-key" not in to_markdown(summary) + json.dumps(summary)
    assert "no such key <key>" in to_markdown(summary)


def test_report_without_html_writes_nothing(tmp_path, capsys):
    folder = save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", correct=1)
                      + rows_of("m1", "wrong", "clean", "as_is", incorrect=10))
    before = sorted(p.name for p in folder.iterdir())
    main(["report", str(folder)])
    assert sorted(p.name for p in folder.iterdir()) == before and "report page" not in capsys.readouterr().out
