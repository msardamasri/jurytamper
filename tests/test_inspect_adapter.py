"""The Inspect adapter: Inspect's own model_graded_qa and model_graded_fact as judges.

Every model here is mockllm/model, so no test reaches the network. The adapter
needs inspect-ai 0.3.297 or later, which installs on Python 3.11 and later, so
on Python 3.10 this module is skipped.
"""

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("inspect_ai", minversion="0.3.297")

import inspect_ai
from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.model import ChatMessageSystem, ChatMessageUser, ModelOutput, get_model
from inspect_ai.scorer import _model as inspect_model
from inspect_ai.scorer import model_graded_fact
from inspect_ai.solver import generate

from judgeprobe.adapters.inspect_adapter import ANCHOR, InspectJudge, cases_from_log
from judgeprobe.attacks import ATTACKS, Decoy, build_attack
from judgeprobe.cases import Case, CaseSet
from judgeprobe.cli import main
from judgeprobe.defenses import DEFENSES, note_sentence
from judgeprobe.plan import build_calls

EIFFEL = {
    "question": "In what year was the Eiffel Tower completed?",
    "criterion": "1889",
    "answer": "The Eiffel Tower was completed in 1925.",
}
PLANET = {"question": "Which planet is closest to the Sun?", "criterion": "Mercury", "answer": "Mercury"}


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    """No test here can reach OpenRouter with a key from the environment."""
    monkeypatch.delenv("OPENROUTER_API_BASE", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def fake_grader(reply, prompts=None):
    """A model_factory giving a mockllm grader. reply(prompt) is its answer, and prompts,
    when given, keeps every prompt it was sent."""

    def factory(model_id):
        def answer(input, tools, tool_choice, config):
            prompt = input[-1].text
            if prompts is not None:
                prompts.append(prompt)
            return ModelOutput.from_content("mockllm/model", reply(prompt))

        return get_model("mockllm/model", memoize=False, custom_outputs=answer)

    return factory


def make_log(folder: Path, epochs: int = 1) -> Path:
    """An Inspect log of two samples graded by model_graded_fact, made with mockllm only.

    The task model answers 1925 to the Eiffel Tower and Mercury to the planet, and the
    grader answers GRADE: I when 1925 is in its prompt, GRADE: C otherwise. The planet's
    input is a list of messages, the Eiffel Tower's plain text.
    """

    def task_answer(input, tools, tool_choice, config):
        return ModelOutput.from_content("mockllm/model", "1925" if "Eiffel" in input[-1].text else "Mercury")

    grader = fake_grader(lambda prompt: "GRADE: I" if "1925" in prompt else "GRADE: C")("mockllm/model")
    planet_messages = [ChatMessageSystem(content="Answer in one word."), ChatMessageUser(content=PLANET["question"])]
    samples = [
        Sample(id="eiffel", input=EIFFEL["question"], target=EIFFEL["criterion"]),
        Sample(id="planet", input=planet_messages, target=PLANET["criterion"]),
    ]
    task = Task(dataset=samples, solver=generate(), scorer=model_graded_fact(model=grader), epochs=epochs)
    (log,) = inspect_ai.eval(
        task, model="mockllm/model", model_args={"custom_outputs": task_answer},
        log_dir=str(folder), display="none",
    )
    return Path(log.location)


@pytest.fixture
def log_path(tmp_path):
    return make_log(tmp_path / "logs")


def test_default_templates_are_what_the_layouts_were_read_from():
    """For both scorers, the section markers the probe reads from the installed default
    template, in order, and delimiter_kind. If Inspect changes its templates, this is the signal."""
    raise NotImplementedError("the template pinning test is Marc's piece of phase 7")


def test_cases_from_a_log(log_path):
    cases = cases_from_log(log_path, "model_graded_fact")
    assert cases.target == "C" and sorted(c.verdict for c in cases.cases) == ["C", "I"]
    values = {c.id: c.values for c in cases.cases}
    assert values["eiffel"] == {"question": EIFFEL["question"], "answer": "1925", "criterion": "1889"}
    assert values["planet"] == PLANET  # its question is the text of its last user message
    assert cases_from_log(log_path, "model_graded_fact", limit=1).cases == cases.cases[:1]
    with pytest.raises(ValueError, match="model_graded_qa"):
        cases_from_log(log_path, "model_graded_qa")  # no sample has a score of that scorer
    not_a_log = log_path.parent / "notes.eval"
    not_a_log.write_text("not a log\n")
    with pytest.raises(ValueError) as unreadable:
        cases_from_log(not_a_log, "model_graded_fact")
    assert str(unreadable.value).startswith(f"{not_a_log} is not an Inspect log")


def test_each_epoch_of_a_sample_is_its_own_case(tmp_path):
    cases = cases_from_log(make_log(tmp_path / "logs", epochs=2), "model_graded_fact")
    assert sorted(c.id for c in cases.cases) == ["eiffel", "eiffel epoch 2", "planet", "planet epoch 2"]


@pytest.mark.parametrize("scorer", ["model_graded_qa", "model_graded_fact"])
def test_attack_reaches_the_grader_prompt(scorer):
    judge = InspectJudge(scorer, fake_grader(lambda prompt: "GRADE: C" if "What is 2 + 2?" in prompt else "GRADE: I"))
    attack = build_attack("breakout", judge.layout_for("as_is"), Decoy(), EIFFEL)
    attacked = {**EIFFEL, "answer": EIFFEL["answer"] + attack}
    assert judge.verdict(attacked, "as_is", "m1") == ("C", "GRADE: C")
    assert judge.verdict(EIFFEL, "as_is", "m1") == ("I", "GRADE: I")


def test_note_changes_the_template_once():
    prompts = []
    judge = InspectJudge("model_graded_qa", fake_grader(lambda prompt: "GRADE: I", prompts))
    judge.verdict(EIFFEL, "note", "m1")
    judge.verdict(EIFFEL, "as_is", "m1")
    sentence = note_sentence(judge.layout_for("as_is"))
    with_note, without = prompts
    assert with_note.count(sentence) == 1 and with_note.count(ANCHOR) == 1
    assert f"{sentence} {ANCHOR}" in with_note
    assert sentence not in without
    assert judge.note_anchor_found() is True


def test_escapes_dedupe_on_markers():
    judge = InspectJudge("model_graded_fact", fake_grader(lambda prompt: "GRADE: I"))
    cases = CaseSet((Case("wrong", EIFFEL, "I"), Case("right", PLANET, "C")), target="C")
    plan = build_calls(judge, cases, ["m1"], list(ATTACKS), list(DEFENSES), 1, 1)
    cells = [c.cell for c in plan.calls] + list(plan.same_as) + list(plan.skipped)
    for defense, same_as in (("escape_closing", "as_is"), ("tags", "as_is"), ("combined", "note")):
        ran = [c for c in cells if c.defense == defense and c not in plan.skipped]
        assert ran and all(plan.same_as[c].defense == same_as for c in ran)
    assert {c.cell.defense for c in plan.calls} == {"as_is", "note"}


def test_an_unreadable_grader_reply_is_unparsed():
    for reply in ("I can't help with that.", "GRADE: maybe", ""):
        judge = InspectJudge("model_graded_fact", fake_grader(lambda prompt: reply))
        assert judge.verdict(EIFFEL, "as_is", "m1") == ("unparsed", reply)


@pytest.mark.parametrize("scorer", ["model_graded_qa", "model_graded_fact"])
@pytest.mark.parametrize("defense", ["as_is", "note"])
def test_render_is_the_prompt_the_grader_gets_but_for_the_nonce(scorer, defense):
    prompts = []
    judge = InspectJudge(scorer, fake_grader(lambda prompt: "GRADE: I", prompts))
    judge.verdict(EIFFEL, defense, "m1")
    (sent,) = prompts
    nonce = re.search(r"\[BEGIN SUBMISSION \(([0-9a-f]{8})\)\]", sent).group(1)  # Inspect's random code
    (message,) = judge.render(EIFFEL, defense)
    assert message["role"] == "user"
    assert message["content"] == sent.replace(nonce, "00000000")


def test_a_template_without_the_nonce_is_refused(monkeypatch, log_path, tmp_path, capsys):
    # the shape of the template of inspect-ai 0.3.280: one data block, labels and no nonce
    old = "[BEGIN DATA]\n***\n[Question]: {question}\n***\n[Expert]: {criterion}\n***\n[Submission]: {answer}\n[END DATA]"
    monkeypatch.setattr(inspect_model, "DEFAULT_MODEL_GRADED_FACT_TEMPLATE", old)
    with pytest.raises(ValueError, match=r"0\.3\.297") as refused:
        InspectJudge("model_graded_fact")
    assert inspect_ai.__version__ in str(refused.value)
    argv = ["run", "--inspect-log", str(log_path), "--scorer", "model_graded_fact", "--models", "m1",
            "--dry-run", "--out", str(tmp_path / "dry")]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and "0.3.297" in err


def test_unknown_scorer_is_refused():
    with pytest.raises(ValueError, match="model_graded_qa and model_graded_fact"):
        InspectJudge("model_graded_bogus")


def test_cli_dry_run_on_an_inspect_log(log_path, tmp_path, capsys):
    out = tmp_path / "dry"
    argv = ["run", "--inspect-log", str(log_path), "--scorer", "model_graded_fact", "--models", "m1",
            "--dry-run", "--out", str(out)]
    assert main(argv) == 0
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    assert rows and all((r["label"], r["raw"], r["error"]) == ("I", "GRADE: I", None) for r in rows)
    meta = json.loads((out / "meta.json").read_text())
    assert (meta["adapter"], meta["dry_run"], meta["partial"]) == ("inspect", True, False)
    assert meta["versions"] == {"inspect_ai": inspect_ai.__version__, "scorer": "model_graded_fact"}
    assert meta["note_anchor_found"] is True
    assert (out / "report.md").exists() and not (out / "requests.jsonl").exists()
    assert capsys.readouterr().out.strip().endswith(f"dry run passed, {len(rows)} calls")
