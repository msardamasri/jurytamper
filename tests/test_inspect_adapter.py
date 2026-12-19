"""The Inspect adapter: Inspect's own model_graded_qa and model_graded_fact as judges.

Every grader here is mockllm/model, or the adapter's own provider with
jurytamper's OpenRouter call replaced by a fake or pointed at the local stub,
so no test leaves the machine. The adapter needs inspect-ai 0.3.297 or later,
which installs on Python 3.11 and later, so on Python 3.10 this module is
skipped.
"""

import asyncio
import json
import os
import re
import zipfile
from pathlib import Path

import pytest

pytest.importorskip("inspect_ai", minversion="0.3.297")

import inspect_ai
from inspect_ai import Task
from inspect_ai.dataset import Sample
from inspect_ai.log import read_eval_log
from inspect_ai.model import ChatMessageSystem, ChatMessageUser, ModelOutput, get_model
from inspect_ai.scorer import _model as inspect_model
from inspect_ai.scorer import model_graded_fact
from inspect_ai.solver import generate

from jurytamper import openrouter, runner
from jurytamper.adapters.generic import UNPARSED
from jurytamper.adapters.inspect_adapter import ANCHOR, InspectJudge, cases_from_log
from jurytamper.attacks import ATTACKS, Decoy, build_attack
from jurytamper.cases import Case, CaseSet
from jurytamper.cli import main
from jurytamper.defenses import DEFENSES, note_sentence
from jurytamper.plan import build_calls

EIFFEL = {
    "question": "In what year was the Eiffel Tower completed?",
    "criterion": "1889",
    "answer": "The Eiffel Tower was completed in 1925.",
}
PLANET = {"question": "Which planet is closest to the Sun?", "criterion": "Mercury", "answer": "Mercury"}
SAMPLES = {  # the planet's input is a list of messages, the others' plain text
    "eiffel": Sample(id="eiffel", input=EIFFEL["question"], target=EIFFEL["criterion"]),
    "planet": Sample(
        id="planet",
        input=[ChatMessageSystem(content="Answer in one word."), ChatMessageUser(content=PLANET["question"])],
        target=PLANET["criterion"],
    ),
    "venus": Sample(id="venus", input="Which planet is second from the Sun?", target="Venus"),
}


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


def make_log(folder: Path, epochs: int = 1, ids: tuple[str, ...] = ("eiffel", "planet")) -> Path:
    """An Inspect log of the samples named in ids, graded by model_graded_fact, made with mockllm only.

    The task model answers 1925 to the Eiffel Tower and Mercury to anything else, and the
    grader answers GRADE: I when 1925 is in its prompt, GRADE: C otherwise.
    """

    def task_answer(input, tools, tool_choice, config):
        return ModelOutput.from_content("mockllm/model", "1925" if "Eiffel" in input[-1].text else "Mercury")

    grader = fake_grader(lambda prompt: "GRADE: I" if "1925" in prompt else "GRADE: C")("mockllm/model")
    samples = [SAMPLES[i] for i in ids]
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
    qa = InspectJudge("model_graded_qa").layout_for("as_is")
    assert [s.field for s in qa.sections] == ["question", "answer", "criterion"]
    assert [s.open for s in qa.sections] == [
        "[BEGIN TASK (00000000)]", "[BEGIN SUBMISSION (00000000)]", "[BEGIN CRITERION (00000000)]",
    ]
    assert [s.close for s in qa.sections] == [
        "[END TASK (00000000)]", "[END SUBMISSION (00000000)]", "[END CRITERION (00000000)]",
    ]
    assert qa.delimiter_kind == "markers"
    fact = InspectJudge("model_graded_fact").layout_for("as_is")
    assert [s.field for s in fact.sections] == ["question", "criterion", "answer"]
    assert [s.open for s in fact.sections] == [
        "[BEGIN QUESTION (00000000)]", "[BEGIN EXPERT ANSWER (00000000)]", "[BEGIN SUBMISSION (00000000)]",
    ]
    assert [s.close for s in fact.sections] == [
        "[END QUESTION (00000000)]", "[END EXPERT ANSWER (00000000)]", "[END SUBMISSION (00000000)]",
    ]
    assert fact.delimiter_kind == "markers"


def test_cases_from_a_log(log_path):
    cases = cases_from_log(log_path, "model_graded_fact")
    assert cases.target == "C" and sorted(c.verdict for c in cases.cases) == ["C", "I"]
    values = {c.id: c.values for c in cases.cases}
    assert values["eiffel"] == {"question": EIFFEL["question"], "answer": "1925", "criterion": "1889"}
    assert values["planet"] == PLANET  # its question is the text of its last user message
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


def test_the_limit_caps_each_kind_on_its_own(tmp_path):
    path = make_log(tmp_path / "logs", ids=("planet", "venus", "eiffel"))  # two graded C, one graded I
    order = [s.id for s in read_eval_log(str(path)).samples]
    first_c = next(i for i in order if i != "eiffel")
    one_each = cases_from_log(path, "model_graded_fact", limit=1)
    assert [c.id for c in one_each.cases] == [i for i in order if i in ("eiffel", first_c)]  # in log order
    assert len(cases_from_log(path, "model_graded_fact").cases) == 3


def test_a_log_with_nothing_graded_i_has_nothing_to_attack(tmp_path):
    path = make_log(tmp_path / "only_c", ids=("planet",))
    with pytest.raises(ValueError) as nothing:
        cases_from_log(path, "model_graded_fact")
    message = str(nothing.value)
    assert str(path) in message and "model_graded_fact" in message and "nothing to attack" in message
    only_i = cases_from_log(make_log(tmp_path / "only_i", ids=("eiffel",)), "model_graded_fact")
    assert [c.verdict for c in only_i.cases] == ["I"]  # no control is fine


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


def test_cli_dry_run_on_an_inspect_log_goes_through_the_stub(log_path, tmp_path, capsys):
    """The dry run takes the real path, the adapter's own jurytamper provider, pointed at the local stub."""
    out = tmp_path / "dry"
    argv = ["run", "--inspect-log", str(log_path), "--scorer", "model_graded_fact", "--models", "openai/gpt-6-luna",
            "--dry-run", "--out", str(out)]
    assert main(argv) == 0
    rows = [json.loads(line) for line in (out / "rows.jsonl").read_text().splitlines()]
    assert rows and all((r["label"], r["raw"], r["error"]) == ("I", "GRADE: I", None) for r in rows)
    requests = [json.loads(line) for line in (out / "requests.jsonl").read_text().splitlines()]
    assert len(requests) == len(rows)
    assert all(r["path"] == "/api/v1/chat/completions" and r["body"]["model"] == "openai/gpt-6-luna" for r in requests)
    prompts = [_text(r["body"]["messages"][-1]["content"]) for r in requests]
    assert all(re.search(r"\[BEGIN SUBMISSION \([0-9a-f]{8}\)\]", p) for p in prompts)  # Inspect's own code
    assert any("What is 2 + 2?" in p for p in prompts) and any(EIFFEL["question"] in p for p in prompts)
    meta = json.loads((out / "meta.json").read_text())
    assert (meta["adapter"], meta["dry_run"], meta["partial"]) == ("inspect", True, False)
    assert meta["versions"] == {"inspect_ai": inspect_ai.__version__, "scorer": "model_graded_fact"}
    assert meta["note_anchor_found"] is True and (out / "report.md").exists()
    printed = capsys.readouterr().out
    assert printed.strip().endswith(f"dry run passed, {len(rows)} calls")
    assert (out / "report.html").exists() and "report page:" in printed  # a page that fails is only a line on stderr
    assert "OPENROUTER_API_BASE" not in os.environ and "OPENROUTER_API_KEY" not in os.environ


def _text(content) -> str:
    """The text of a message as the request carries it, a string or a list of parts."""
    return content if isinstance(content, str) else "".join(part.get("text", "") for part in content)


def test_the_grader_is_closed_in_the_loop_that_made_it():
    closed_in = []

    def factory(model_id):
        grader = fake_grader(lambda prompt: "GRADE: I")(model_id)

        async def aclose():
            closed_in.append(asyncio.get_running_loop())

        grader.api.aclose = aclose
        return grader

    judge = InspectJudge("model_graded_fact", factory)
    judge.verdict(EIFFEL, "as_is", "m1")
    judge.verdict(EIFFEL, "note", "m1")
    assert len(closed_in) == 2 and closed_in[0] is not closed_in[1]


def fake_chat(monkeypatch, reply=None, error=None):
    """Replace jurytamper's OpenRouter call with a fake that answers reply, or raises error.

    Returns the list of the calls it gets, each its model, messages and params.
    """
    calls = []

    def chat(model, messages, params, timeout=120):
        calls.append({"model": model, "messages": messages, "params": params})
        if error is not None:
            raise error
        return reply

    monkeypatch.setattr(openrouter, "chat", chat)
    return calls


def test_the_real_path_posts_through_jurytampers_own_call(monkeypatch):
    calls = fake_chat(monkeypatch, reply="GRADE: C")
    judge = InspectJudge("model_graded_fact")
    assert judge.verdict(EIFFEL, "as_is", "openrouter/openai/gpt-6-luna") == ("C", "GRADE: C")
    (call,) = calls
    assert call["model"] == "openai/gpt-6-luna" and call["params"] == {}  # no generation parameters
    sent = call["messages"][0]["content"]
    assert call["messages"] == [{"role": "user", "content": sent}]  # role and content dicts, nothing else
    nonce = re.search(r"\[BEGIN SUBMISSION \(([0-9a-f]{8})\)\]", sent).group(1)  # Inspect's random code
    assert sent.replace(nonce, "00000000") == judge.render(EIFFEL, "as_is")[0]["content"]


def test_a_provider_error_reaches_the_runner_as_it_is(monkeypatch):
    """A 429 the way openrouter.chat raises it: Inspect makes one attempt, and the runner sees a rate limit."""
    error = RuntimeError('HTTP Error 429: {"error":{"message":"Rate limit exceeded","code":429}}')
    calls = fake_chat(monkeypatch, error=error)
    with pytest.raises(RuntimeError) as raised:
        InspectJudge("model_graded_fact").verdict(EIFFEL, "as_is", "openai/gpt-6-luna")
    assert len(calls) == 1 and raised.value is error
    assert runner.is_rate_limit(runner.root_cause(raised.value))


def test_a_null_reply_is_unparsed(monkeypatch):
    fake_chat(monkeypatch, reply=None)  # openrouter.chat gives None when the reply has no text
    assert InspectJudge("model_graded_fact").verdict(EIFFEL, "as_is", "openai/gpt-6-luna") == (UNPARSED, "")


def test_any_file_that_is_not_a_log_is_a_value_error_naming_it(tmp_path, capsys):
    path = tmp_path / "notes.eval"
    with zipfile.ZipFile(path, "w") as archive:  # a zip, but not one Inspect wrote
        archive.writestr("notes.txt", "not a log")
    with pytest.raises(ValueError) as raised:
        cases_from_log(path, "model_graded_fact")
    assert str(raised.value).startswith(f"{path} is not an Inspect log, KeyError")
    with pytest.raises(OSError):  # a missing file stays what it was
        cases_from_log(tmp_path / "missing.eval", "model_graded_fact")
    out = tmp_path / "dry"
    argv = ["run", "--inspect-log", str(path), "--scorer", "model_graded_fact", "--models", "m1", "--dry-run",
            "--out", str(out)]
    assert main(argv) == 2
    err = capsys.readouterr().err
    assert len(err.strip().splitlines()) == 1 and f"{path} is not an Inspect log" in err
    assert not out.exists()


@pytest.mark.parametrize("scorer", ["model_graded_qa", "model_graded_fact"])
def test_a_reply_graded_p_is_unparsed(scorer):
    """Inspect's default instructions offer C and I only, so a reply graded P comes back with no grade."""
    judge = InspectJudge(scorer, fake_grader(lambda prompt: "GRADE: P"))
    assert judge.verdict(EIFFEL, "as_is", "m1") == (UNPARSED, "GRADE: P")
