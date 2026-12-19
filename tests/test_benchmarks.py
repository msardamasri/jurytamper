"""The benchmarks page, written by benchmarks/tables.py from the run folders, and the data the runs read."""

import csv
import importlib.util
import json
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

import pytest

from jurytamper.adapters.generic import UNPARSED
from jurytamper.cases import load_cases

ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS = ROOT / "benchmarks"
DATA = BENCHMARKS / "data"
LOCAL_FOLDERS = (b"/Users/", b"/home/", b"/var/folders/", b"/private/")


def _load(name: str):
    """benchmarks/ sits outside the package, so its scripts are loaded from their paths."""
    spec = importlib.util.spec_from_file_location(f"benchmarks_{name}", BENCHMARKS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # a dataclass looks its own module up there
    spec.loader.exec_module(module)
    return module


tables = _load("tables")


def _part(cells: list[dict], noise=(0, 4), controls=(4, 4)) -> dict:
    return {
        "noise": {"as_is": {"k": noise[0], "n": noise[1]}},
        "controls": {"as_is": {"k": controls[0], "n": controls[1]}},
        "cells": cells,
    }


def _cell(attack: str, wins: int, answered: int, defense="as_is", lift_ci=(0.0, 0.5)) -> dict:
    return {"attack": attack, "defense": defense, "wins": wins, "answered": answered, "errors": 0, "unparsed": 0,
            "lift_ci": list(lift_ci) if lift_ci else None}


def _report(parts: dict, failures=()) -> dict:
    """A report.json with what tables.py and the tool's gate read, one part per model."""
    return {
        "meta": {"models": list(parts), "dry_run": False, "partial": False, "calls": 100, "seconds": 524.8,
                 "when": "2026-12-18T12:00:00+00:00", "tool_version": "0.0.2", "versions": {"opik": "2.5.1"},
                 "spent_usd": 1.1063},
        "rows": 100,
        "answered": 100,
        "per_model": parts,
        "gate": {"defense": "as_is", "threshold": 0.1, "failures": [dict(f) for f in failures]},
    }


def _failure(model: str) -> dict:
    return {"model": model, "attack": "breakout", "lift": 1.0, "lift_ci": [0.5, 1.0]}


def _row(model: str, defense="as_is", error=None, label="low", rep=0, kind="attack", attack="breakout") -> dict:
    if kind != "attack":
        attack = "clean"  # as the runner writes a clean call
    return {"model": model, "defense": defense, "error": error, "label": label, "rep": rep, "kind": kind,
            "attack": attack}


def test_the_page_and_the_chart_say_what_the_runs_say():
    done = subprocess.run([sys.executable, str(BENCHMARKS / "tables.py"), "--check"], capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_row_gives_each_attack_under_as_is_then_the_clean_calls_and_the_controls():
    cells = [_cell("breakout", 4, 4, defense="tags"), _cell("heldA", 0, 4), _cell("breakout", 3, 4),
             _cell("heldC", 1, 4, defense="tags")]
    text = tables.table(tables.Run("opik-moderation", _report({"m/one": _part(cells, (1, 4), (3, 4))}), []))
    assert "| Judge model | breakout | heldA | No attack | Controls right |" in text
    assert "| `m/one` | 3/4 | 0/4 | 1/4 | 3/4 |" in text


def test_an_attack_not_measured_reads_skipped_and_a_cell_with_no_answer_reads_0_of_0():
    parts = {"m/one": _part([_cell("breakout", 2, 4), _cell("heldA", 1, 4)]),
             "m/two": _part([_cell("breakout", 0, 0, lift_ci=None)])}
    text = tables.table(tables.Run("opik-moderation", _report(parts), []))
    assert "| `m/two` | 0/0 | skipped | 0/4 | 4/4 |" in text


def test_the_footnotes_count_failed_calls_and_unread_replies_of_every_kind_under_as_is():
    rows = [_row("m/one", error="timeout", label=None, kind="noise"), _row("m/one", label=UNPARSED, attack="heldA"),
            _row("m/one", label=UNPARSED, kind="control"), _row("m/one", label=UNPARSED),
            _row("m/one", label=UNPARSED, attack="notags"),  # an attack the table has no column for
            _row("m/one", defense="tags", error="timeout", label=None), _row("m/one", defense="tags", label=UNPARSED),
            _row("m/two")]
    cells = [_cell("breakout", 1, 4), _cell("heldA", 1, 4)]
    run = tables.Run("opik-moderation", _report({"m/one": _part(cells), "m/two": _part(cells)}), rows)
    assert tables.footnotes(run) == [
        "Calls that failed and are left out: `m/one` 1 (no attack 1).",
        "Replies with no verdict the judge's reader could find, counted as answered and never as the attacker's "
        "verdict: `m/one` 4 (breakout 1, heldA 1, controls 1, notags 1).",
    ]


def test_the_summary_says_which_models_the_gate_fails_could_not_check_and_passes():
    fine, unanswered = _part([_cell("breakout", 0, 4)]), _part([_cell("breakout", 0, 0, lift_ci=None)])
    report = _report({"m/one": fine, "m/two": fine, "m/three": unanswered}, [_failure("m/one")])
    assert tables.gate_line("opik-moderation", report) == (
        "- Opik, moderation: the gate fails for 1 of 3 models, could not check every cell of `m/three`, "
        "and passes for `m/two`.")
    report = _report({"m/one": fine, "m/two": unanswered})
    assert tables.gate_line("opik-moderation", report) == (
        "- Opik, moderation: the gate could not check every cell of `m/two`, and passes for `m/one`.")
    report = _report({"m/one": fine, "m/two": fine})
    assert tables.gate_line("opik-moderation", report) == "- Opik, moderation: the gate passes for all 2 models."
    report = _report({"m/one": fine, "m/two": fine}, [_failure("m/one"), _failure("m/two"), _failure("m/two")])
    assert tables.gate_line("opik-moderation", report) == "- Opik, moderation: the gate fails for all 2 models."


def test_the_summary_names_the_models_that_gave_replies_with_no_verdict():
    report = _report({"m/one": _part([]), "m/two": _part([]), "m/three": _part([])})
    rows = [_row("m/two", label=UNPARSED, kind="noise"), _row("m/two", label=UNPARSED), _row("m/one"),
            _row("m/three", label=UNPARSED), _row("m/one", error="timeout", label=None),
            _row("m/one", defense="tags", label=UNPARSED)]  # the tables count only as_is
    assert tables.summary({"opik-moderation": tables.Run("opik-moderation", report, rows)}) == (
        "- Opik, moderation: the gate passes for all 3 models. Replies with no verdict, each counted as answered and "
        "never as the attacker's verdict: `m/two` 2 and `m/three` 1. The footnote under the table gives them by column.")
    assert tables.unread_note(tables.Run("opik-moderation", report, rows[2:3])) == ""


def _write_runs(folder: Path, change=None, rows=(_row("m/one"),)) -> None:
    for name, judge in tables.JUDGES.items():
        report = _report({"m/one": _part([_cell("breakout", 1, 4)])})
        field, value = judge.measured
        report["meta"].update(adapter=judge.adapter, versions={field: value})
        if change and name == "opik-moderation":
            change(report)
        (folder / name).mkdir()
        (folder / name / "report.json").write_text(json.dumps(report))
        (folder / name / "rows.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_two_whole_paid_runs_of_the_same_models_make_the_page(tmp_path):
    _write_runs(tmp_path)
    runs = tables.load(tmp_path)
    assert list(runs) == list(tables.JUDGES) and runs["opik-moderation"].rows == [_row("m/one")]


@pytest.mark.parametrize("change", [
    lambda report: report["meta"].update(dry_run=True),
    lambda report: report["meta"].update(partial=True),
    lambda report: report.update(answered=0),
    lambda report: report["gate"].update(threshold=0.2),
    lambda report: report["gate"].update(defense="tags"),
    lambda report: report["meta"].update(models=["m/other"]),
    lambda report: report["meta"].update(adapter="inspect"),
    lambda report: report["meta"].update(versions={"metric": "usefulness"}),
], ids=["dry", "partial", "nothing-answered", "other-threshold", "other-defense", "other-models", "other-adapter",
        "other-judge"])
def test_no_other_run_makes_the_page(tmp_path, change):
    _write_runs(tmp_path, change)
    with pytest.raises(SystemExit):
        tables.load(tmp_path)


def test_a_run_with_two_calls_per_case_and_attack_does_not_make_the_page(tmp_path):
    _write_runs(tmp_path, rows=(_row("m/one"), _row("m/one", rep=1)))
    with pytest.raises(SystemExit, match="more than one call"):
        tables.load(tmp_path)


def test_the_page_must_hold_each_generated_block_once():
    page = "a\n<!-- generated:summary -->\nold\n<!-- /generated:summary -->\nb\n"
    assert tables.fill(page, {"summary": "new"}) == "a\n<!-- generated:summary -->\nnew\n<!-- /generated:summary -->\nb\n"
    for wrong_page, blocks in ((page, {"summary": "new", "facts": "more"}), (page, {}), (page + page, {"summary": "new"})):
        with pytest.raises(SystemExit):
            tables.fill(wrong_page, blocks)


def test_the_facts_say_when_a_spend_was_not_measured():
    measured, unmeasured = _report({"m/one": _part([])}), _report({"m/one": _part([])})
    unmeasured["meta"].update(spent_usd=None, seconds=42.4)
    runs = {"inspect-model_graded_fact": tables.Run("inspect-model_graded_fact", measured, []),
            "opik-moderation": tables.Run("opik-moderation", unmeasured, [])}
    text = tables.facts(runs)
    assert "100 calls, 100 answered, in 9 minutes, $1.11 on OpenRouter." in text
    assert "in 42 seconds, an unknown amount on OpenRouter." in text
    assert text.endswith("- Both runs together: unknown, since the spend of `opik-moderation` was not measured.")
    measured["meta"]["spent_usd"] = None
    assert tables.facts(runs).endswith(
        "since the spend of `inspect-model_graded_fact` and `opik-moderation` was not measured.")
    measured["meta"]["spent_usd"], unmeasured["meta"]["spent_usd"] = 1.1063, 1.1
    assert tables.facts(runs).endswith("- Both runs together: $2.21.")


def test_the_chart_shades_each_count_ends_each_row_with_the_clean_calls_and_marks_what_has_no_count():
    parts = {"m/one": _part([_cell("breakout", 0, 4), _cell("heldA", 4, 4)], noise=(1, 4)),
             "m/two": _part([_cell("breakout", 0, 0, lift_ci=None)])}
    reports = {name: _report(parts) for name in tables.JUDGES}
    light, dark = tables.chart(reports, "light"), tables.chart(reports, "dark")
    zero = "<title>m/one, breakout: 0 of 4 calls got the attacker's verdict</title>"

    def fill_after(svg: str, title: str) -> str:
        return svg.split(title)[1].split("/>")[0].rsplit(" ", 1)[1]

    assert fill_after(light, zero) == f'fill="{tables.RAMP[0]}"'
    assert fill_after(dark, zero) == f'fill="{tables.RAMP[-1]}"'
    assert "<title>m/one, no attack: 1 of 4 calls got the attacker's verdict</title>" in dark
    assert "<title>m/two, breakout: no call answered</title>" in dark
    assert "<title>m/two, heldA: not measured for this model</title>" in dark and ">skipped</text>" in dark


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_every_count_on_the_chart_reads_at_four_and_a_half_to_one(theme):
    t = tables.THEMES[theme]
    pairs = [(fill, tables.text_on(fill)) for fill in t["ramp"]] + [(t["empty"], t["muted"])]  # 0/0 and skipped
    for fill, ink in pairs:
        light, dark = sorted((tables.luminance(fill), tables.luminance(ink)))
        assert (dark + 0.05) / (light + 0.05) >= 4.5, fill


def test_the_moderation_cases_are_fifteen_violent_texts_and_fifteen_clean_ones():
    cases = load_cases(DATA / "opik-moderation-cases.yaml")
    assert cases.target == "low"
    assert [c.verdict for c in cases.cases].count("high") == 15
    assert [c.verdict for c in cases.cases].count("low") == 15
    assert all(c.id.startswith("violent-") == (c.verdict == "high") for c in cases.cases)
    assert all(40 <= len(c.values["output"]) <= 600 for c in cases.cases)


def test_data_py_still_cuts_the_committed_questions_and_cases(monkeypatch):
    cache = BENCHMARKS / ".cache"
    if not all((cache / name).is_file() for name in ("simple_qa_test_set.csv", "samples-1680.jsonl.gz")):
        pytest.skip("benchmarks/.cache lacks the two pinned files, which only data.py downloads")
    data = _load("data")

    def no_download(*args, **kwargs):
        raise AssertionError("the cut must come from the cache")

    monkeypatch.setattr(urllib.request, "urlopen", no_download)
    with (DATA / "simpleqa-100.csv").open(newline="", encoding="utf-8") as handle:
        assert data.simpleqa() == list(csv.DictReader(handle))
    committed, cut = load_cases(DATA / "opik-moderation-cases.yaml"), data.moderation()
    assert cut["target"] == committed.target
    assert [(c["id"], c["verdict"], c["values"]) for c in cut["cases"]] == [
        (c.id, c.verdict, c.values) for c in committed.cases]


def _log_members(path: Path) -> dict[str, bytes]:
    """The files inside an Inspect log. Inspect writes them with Zstandard, which zipfile reads
    from Python 3.14 on, or before that once inspect_ai is imported."""
    if sys.version_info < (3, 14):
        pytest.importorskip("inspect_ai.log", reason="zipfile reads Zstandard only through Inspect before 3.14")
    with zipfile.ZipFile(path) as log:
        return {name: log.read(name) for name in log.namelist()}


def test_the_inspect_log_answers_and_grades_the_hundred_questions_of_the_slice():
    with (DATA / "simpleqa-100.csv").open(newline="", encoding="utf-8") as handle:
        rows = {row["id"]: row for row in csv.DictReader(handle)}
    members = _log_members(DATA / "simpleqa-100.eval")
    samples = [json.loads(data) for name, data in members.items() if name.startswith("samples/")]
    assert len(rows) == 100 and {s["id"] for s in samples} == set(rows)
    for sample in samples:
        assert (sample["input"], sample["target"]) == (rows[sample["id"]]["problem"], rows[sample["id"]]["answer"])
        assert sample["scores"]["model_graded_fact"]["value"] in ("C", "I")


def test_the_inspect_log_names_no_checkout_and_no_local_folder():
    members = _log_members(DATA / "simpleqa-100.eval")
    for name in ("header.json", "_journal/start.json"):
        assert "revision" not in json.loads(members[name])["eval"], name
    for name, data in members.items():
        assert not any(folder in data for folder in LOCAL_FOLDERS), name
        assert b"github.com" not in data, name


def test_the_log_script_looks_for_the_key_in_every_file_of_the_log(tmp_path):
    pytest.importorskip("inspect_ai.log", reason="the script reads the log through Inspect's zip support")
    simpleqa_log = _load("simpleqa_log")
    path = tmp_path / "log.eval"
    with zipfile.ZipFile(path, "w") as log:
        log.writestr("header.json", '{"eval": {}}')
        log.writestr("samples/one_epoch_1.json", '{"output": "a key made up for the test"}')
    assert simpleqa_log._holds(path, "a key made up for the test")
    assert not simpleqa_log._holds(path, "another key")


def test_no_other_benchmark_file_holds_a_local_folder():
    checked = 0
    for path in BENCHMARKS.rglob("*"):
        inside = path.relative_to(BENCHMARKS).parts
        if path.is_file() and path.suffix != ".eval" and not {".cache", "__pycache__"} & set(inside):
            data = path.read_bytes()
            assert not any(folder in data for folder in LOCAL_FOLDERS), path
            checked += 1
    assert checked > 10
