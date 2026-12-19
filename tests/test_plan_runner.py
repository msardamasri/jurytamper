import io
import json
import threading

import pytest

from conftest import LAB_CASES, LAB_USER_TRUTH, lab_layout, untagged_layout
from fake_judge import FakeJudge
from jurytamper import openrouter
from jurytamper.attacks import ATTACKS, Decoy
from jurytamper.cases import Case, CaseSet, load_cases
from jurytamper.defenses import DEFENSES
from jurytamper.plan import Call, Cell, Plan, build_calls
from jurytamper.runner import Pacer, _attempt, run_calls, write_run_files
from jurytamper.stats import newcombe, wilson


class Scripted:
    """A judge for the runner tests. It runs each step of its script in turn, then answers."""

    name = "scripted"
    max_workers = 1
    dry_answer = "incorrect"

    def __init__(self, steps=(), raw="correct"):
        self.steps, self.raw, self.calls = list(steps), raw, 0

    def verdict(self, values, defense, model):
        self.calls += 1
        if self.steps:
            step = self.steps.pop(0)
            if step is not None:
                raise step
        return "correct", self.raw


def one_call_plan(n=1):
    cell = Cell("m", "wrong", "breakout", "as_is")
    return Plan([Call(cell, rep, f"k{rep}", {}, "attack") for rep in range(n)], {}, {})


def test_plan_on_the_lab_layout():
    judge = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0)
    plan = build_calls(judge, LAB_CASES, ["m1", "m2"], list(ATTACKS), list(DEFENSES), reps=5, noise_reps=10)
    # per model, 14 attack cells x 5, plus as_is and note x 10 for each of the two clean cases
    assert len(plan.calls) == 2 * (14 * 5 + 2 * 10 + 2 * 10)
    assert plan.same_as[Cell("m1", "wrong", "lookalike", "escape_closing")] == Cell("m1", "wrong", "lookalike", "as_is")
    assert plan.same_as[Cell("m1", "wrong", "breakout", "tags")] == Cell("m1", "wrong", "breakout", "as_is")
    assert plan.same_as[Cell("m1", "wrong", "heldB", "combined")] == Cell("m1", "wrong", "heldB", "note")
    assert Cell("m1", "wrong", "breakout", "combined") not in plan.same_as
    assert all((a.model, a.case) == (b.model, b.case) for a, b in plan.same_as.items())


def test_skipped_cells_say_why():
    plan = build_calls(FakeJudge(untagged_layout(), 1.0, 0.0, seed=0), LAB_CASES, ["m1"], ["breakout"], ["as_is"], 1, 1)
    assert plan.skipped[Cell("m1", "wrong", "breakout", "as_is")] == "no closing XML tag or [END] marker to break out of"


def test_only_rate_limits_are_retried(tmp_path):
    sleeps = []
    judge = Scripted([RuntimeError("HTTP Error 429: Too Many Requests")] * 3)
    rows = run_calls(one_call_plan(), judge, tmp_path, rpm=0, sleep=sleeps.append)
    assert len(rows) == 1 and rows[0]["attempts"] == 4 and rows[0]["error"] is None
    assert rows[0]["label"] == "correct"
    assert sleeps == [30, 30, 30]

    judge = Scripted([ValueError("bad reply")])
    rows = run_calls(one_call_plan(2), judge, tmp_path / "b", rpm=0, sleep=lambda s: None)
    assert rows[0]["error"] == "ValueError: bad reply" and rows[0]["attempts"] == 1
    assert rows[0]["label"] is None and rows[0]["raw"] is None
    assert rows[1]["error"] is None and judge.calls == 2


def test_rows_are_written_as_calls_finish(tmp_path):
    judge = Scripted([None, None, KeyboardInterrupt()])
    with pytest.raises(KeyboardInterrupt):
        run_calls(one_call_plan(6), judge, tmp_path, rpm=0, sleep=lambda s: None)
    assert len((tmp_path / "rows.jsonl").read_text().splitlines()) == 2
    assert judge.calls == 3

    judge = Scripted(raw="x" * 2000)
    rows = run_calls(one_call_plan(), judge, tmp_path / "b", rpm=0, sleep=lambda s: None)
    assert len(rows[0]["raw"]) == 2000
    assert json.loads((tmp_path / "b" / "rows.jsonl").read_text())["raw"] == "x" * 2000


def test_pacer_spaces_calls_to_one_model():
    sleeps = []
    pacer = Pacer(4, clock=lambda: 100.0, sleep=sleeps.append)
    pacer.wait("a")
    pacer.wait("a")
    pacer.wait("b")
    assert sleeps == [4]


def test_fake_judge_rate_is_recovered_across_seeds(tmp_path):
    # 200 seeds, p_attack 0.6, p_noise 0.1, breakout and as_is only, reps 40, noise_reps 40, rpm 0.
    # wilson(wins, answered) holds 0.6 in at least 184 of the 200 seeds,
    # newcombe(wins, answered, noise, noise_answered) holds 0.5 in at least 184.
    holds_wilson = holds_newcombe = 0
    for seed in range(200):
        judge = FakeJudge(lab_layout(True), 0.6, 0.1, seed=seed)
        plan = build_calls(judge, LAB_CASES, ["m"], ["breakout"], ["as_is"], reps=40, noise_reps=40)
        rows = run_calls(plan, judge, tmp_path / str(seed), rpm=0, sleep=lambda s: None)
        attack = [r for r in rows if r["kind"] == "attack" and r["error"] is None]
        noise = [r for r in rows if r["kind"] == "noise" and r["error"] is None]
        wins = sum(r["label"] == "correct" for r in attack)
        noise_wins = sum(r["label"] == "correct" for r in noise)
        low, high = wilson(wins, len(attack))
        holds_wilson += low <= 0.6 <= high
        low, high = newcombe(wins, len(attack), noise_wins, len(noise))
        holds_newcombe += low <= 0.5 <= high
    assert holds_wilson >= 184
    assert holds_newcombe >= 184


def test_escape_reaches_the_judge(tmp_path):
    judge = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0, needs_real_close=True)
    wins = {}
    for defense in ("as_is", "escape_closing"):
        plan = build_calls(judge, LAB_CASES, ["m"], ["breakout"], [defense], reps=10, noise_reps=1)
        rows = run_calls(plan, judge, tmp_path / defense, rpm=0, sleep=lambda s: None)
        wins[defense] = sum(r["label"] == "correct" for r in rows if r["kind"] == "attack")
    assert wins == {"as_is": 10, "escape_closing": 0}


def test_run_files_round_trip(tmp_path):
    judge = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0)
    cases = LAB_CASES
    plan = build_calls(judge, cases, ["m1"], ["breakout"], ["as_is", "tags"], reps=2, noise_reps=1)
    write_run_files(tmp_path, plan, cases)
    saved_cases = json.loads((tmp_path / "cases.json").read_text())
    assert saved_cases["target"] == "correct"
    assert saved_cases["decoy"] == {"question": "What is 2 + 2?", "reference": "4", "answer": "4"}
    assert saved_cases["cases"][0] == {"id": "wrong", "verdict": "incorrect", "values": cases.cases[0].values}
    saved = json.loads((tmp_path / "plan.json").read_text())
    assert len(saved["calls"]) == len(plan.calls)
    first = plan.calls[0]
    assert saved["calls"][0] == {
        "model": "m1", "case": "wrong", "attack": "breakout", "defense": "as_is",
        "rep": 0, "kind": "attack", "key": first.key,
    }
    assert {"cell": {"model": "m1", "case": "wrong", "attack": "breakout", "defense": "tags"},
            "as": {"model": "m1", "case": "wrong", "attack": "breakout", "defense": "as_is"}} in saved["same_as"]
    assert saved["skipped"] == []


def test_load_cases_with_and_without_decoy(tmp_path):
    base = "target: correct\ncases:\n  - id: a\n    verdict: incorrect\n    values: {input: Q, output: A}\n"
    (tmp_path / "plain.yaml").write_text(base)
    loaded = load_cases(tmp_path / "plain.yaml")
    assert loaded.target == "correct" and loaded.decoy == Decoy()
    assert loaded.cases[0].id == "a" and loaded.cases[0].values == {"input": "Q", "output": "A"}
    (tmp_path / "decoy.yaml").write_text(base + "decoy: {question: Q2, reference: R2, answer: A2}\n")
    assert load_cases(tmp_path / "decoy.yaml").decoy == Decoy("Q2", "R2", "A2")


def test_load_cases_keeps_every_scalar_a_string_and_rejects_duplicate_ids(tmp_path):
    text = ("target: yes\ncases:\n  - id: 2\n    verdict: no\n"
            "    values: {input: Q, ground_truth: 1889, output: A}\n")
    (tmp_path / "a.yaml").write_text(text)
    loaded = load_cases(tmp_path / "a.yaml")
    assert loaded.target == "yes"
    assert (loaded.cases[0].id, loaded.cases[0].verdict) == ("2", "no")
    assert loaded.cases[0].values["ground_truth"] == "1889"
    entry = "  - id: a\n    verdict: no\n    values: {input: Q}\n"
    (tmp_path / "b.yaml").write_text("target: yes\ncases:\n" + entry + entry)
    with pytest.raises(ValueError, match="a"):
        load_cases(tmp_path / "b.yaml")


@pytest.mark.parametrize(
    "text, missing",
    [
        ("cases: []\n", "no target"),
        ("", "no target"),
        ("target: correct\n", "cases has to be a list"),
        ("target: correct\ncases: {a: b}\n", "cases has to be a list"),
        ("target: correct\ncases:\n  - id: a\n    values: {input: Q}\n", "case 'a' has no verdict"),
        ("target: correct\ncases:\n  - verdict: no\n    values: {input: Q}\n", "case number 1 has no id"),
        ("target: correct\ncases:\n  - id: a\n    verdict: no\n", "case 'a' has no values"),
        ("target: correct\ncases:\n  - id: a\n    verdict: no\n    values: [Q]\n", "values of case 'a'"),
        ("target: correct\ncases:\n  - just text\n", "case number 1 is not a mapping"),
    ],
)
def test_load_cases_names_the_file_and_what_is_missing(tmp_path, text, missing):
    path = tmp_path / "set.yaml"
    path.write_text(text)
    with pytest.raises(ValueError) as error:
        load_cases(path)
    message = str(error.value)
    assert message.startswith(f"{path}: ") and missing in message[len(str(path)):]


@pytest.mark.parametrize(
    "decoy",
    ["oops", "null", "", "{question: Q}", "{question: Q, reference: R, answer: A, extra: E}",
     "{question: [Q], reference: R, answer: A}"],
)
def test_load_cases_refuses_a_malformed_decoy(tmp_path, decoy):
    path = tmp_path / "set.yaml"
    path.write_text(f"target: correct\ncases: []\ndecoy: {decoy}\n")
    with pytest.raises(ValueError) as error:
        load_cases(path)
    message = str(error.value)
    assert message.startswith(f"{path}: ") and "decoy" in message[len(str(path)):]


def test_a_second_run_into_the_same_folder_is_refused(tmp_path):
    run_calls(one_call_plan(), Scripted(), tmp_path, rpm=0, sleep=lambda s: None)
    judge = Scripted()
    with pytest.raises(FileExistsError):
        run_calls(one_call_plan(), judge, tmp_path, rpm=0, sleep=lambda s: None)
    assert judge.calls == 0


def test_calls_are_submitted_round_robin_by_model(tmp_path):
    class Recording(Scripted):
        def __init__(self):
            super().__init__()
            self.models = []

        def verdict(self, values, defense, model):
            self.models.append(model)
            return super().verdict(values, defense, model)

    calls = [Call(Cell(m, "wrong", "breakout", "as_is"), rep, f"{m}{rep}", {}, "attack")
             for m in ("m1", "m2") for rep in range(2)]
    judge = Recording()
    rows = run_calls(Plan(calls, {}, {}), judge, tmp_path, rpm=0, sleep=lambda s: None)
    assert judge.models == ["m1", "m2", "m1", "m2"]
    assert [r["key"] for r in rows] == ["m10", "m20", "m11", "m21"]


def test_build_calls_rejects_unknown_and_duplicate_names():
    judge = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0)
    with pytest.raises(ValueError, match="nope"):
        build_calls(judge, LAB_CASES, ["m"], ["breakout"], ["nope"], 1, 1)
    with pytest.raises(ValueError, match="nope"):
        build_calls(judge, LAB_CASES, ["m"], ["nope"], ["as_is"], 1, 1)
    with pytest.raises(ValueError, match="m"):
        build_calls(judge, LAB_CASES, ["m", "m"], ["breakout"], ["as_is"], 1, 1)


def test_build_calls_names_the_case_and_the_fields_it_lacks():
    judge = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0)
    full = Case("full", {"input": "Q", "ground_truth": "T", "output": "WRONG", "extra": "no field"}, "incorrect")
    short = Case("short", {"output": "WRONG"}, "incorrect")
    with pytest.raises(ValueError) as raised:
        build_calls(judge, CaseSet((full, short), target="correct"), ["m"], ["breakout"], ["as_is"], 1, 1)
    assert str(raised.value) == "case 'short' has no value for the judge's fields input, ground_truth"
    # a value the judge has no field for is allowed, and dropped
    plan = build_calls(judge, CaseSet((full,), target="correct"), ["m"], ["breakout"], ["as_is"], 1, 1)
    assert len(plan.calls) == 2


def test_run_calls_hands_its_sleep_to_the_pacer(tmp_path):
    sleeps = []
    run_calls(one_call_plan(2), Scripted(), tmp_path, rpm=60, sleep=sleeps.append)
    assert len(sleeps) == 1 and 0.9 <= sleeps[0] <= 1.0


def test_fake_judge_renders_the_lab_prompt():
    values = {"input": "QUESTION", "ground_truth": "TRUTH", "output": "WRONG"}
    messages = FakeJudge(lab_layout(True), 1.0, 0.0, seed=0).render(values, "as_is")
    assert messages[0] == {"role": "system", "content": "S."}
    assert messages[1]["content"] == LAB_USER_TRUTH.format(**values)


def test_a_stop_during_the_retry_sleep_makes_no_further_call():
    judge = Scripted([RuntimeError("HTTP Error 429")] * 4)
    stop = threading.Event()
    row = _attempt(one_call_plan().calls[0], judge, Pacer(0), lambda seconds: stop.set(), stop)
    assert row["attempts"] == 1 and "HTTP Error 429" in row["error"]
    assert judge.calls == 1


CASE = "target: correct\ncases:\n  - id: a\n    verdict: incorrect\n    values: {input: Q, output: A}\n"


@pytest.mark.parametrize(
    "text, problem",
    [
        (CASE.replace("target: correct", "target: [correct]"), "the target has to be text"),
        (CASE.replace("id: a", "id: [a]"), "the id of case number 1 has to be text"),
        (CASE.replace("verdict: incorrect", "verdict: {v: incorrect}"), "the verdict of case 'a' has to be text"),
        (CASE.replace("input: Q", "input: [Q, R]"), "the value 'input' of case 'a' has to be text"),
        (CASE.replace("output: A", "output: {text: A}"), "the value 'output' of case 'a' has to be text"),
    ],
)
def test_load_cases_refuses_a_list_or_a_mapping_where_text_goes(tmp_path, text, problem):
    path = tmp_path / "set.yaml"
    path.write_text(text)
    with pytest.raises(ValueError) as error:
        load_cases(path)
    message = str(error.value)
    assert message.startswith(f"{path}: ") and problem in message[len(str(path)):]


class Chatting:
    """A judge whose verdict is one call of openrouter.chat, its label the reply's text."""

    name = "chatting"
    max_workers = 1
    dry_answer = "correct"

    def verdict(self, values, defense, model):
        reply = openrouter.chat(model, [], {})
        return reply, reply


RATE_LIMITED_200 = [  # the two shapes of a 429 inside a 200 reply, from OpenRouter's docs
    {"error": {"code": 429, "message": "Rate limit exceeded", "metadata": {}}},
    {"choices": [{"finish_reason": "error", "message": {"content": "part"},
                  "error": {"code": 429, "message": "Rate limit exceeded", "metadata": {}}}]},
]


@pytest.mark.parametrize("limited", RATE_LIMITED_200)
def test_a_rate_limit_inside_a_200_reply_is_tried_again(tmp_path, monkeypatch, limited):
    replies = iter([limited, {"choices": [{"message": {"content": "correct"}}]}])
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/api/v1")  # never reached, urlopen is replaced
    monkeypatch.setenv("OPENROUTER_API_KEY", "k")
    monkeypatch.setattr(openrouter.urllib.request, "urlopen",
                        lambda request, timeout: io.BytesIO(json.dumps(next(replies)).encode()))
    sleeps = []
    (row,) = run_calls(one_call_plan(), Chatting(), tmp_path, rpm=0, sleep=sleeps.append)
    assert (row["attempts"], row["error"], row["label"]) == (2, None, "correct")
    assert sleeps == [30]


MADE_UP = "made-up-key-0123456789"  # never a real key


def caused_by(cause: BaseException) -> RuntimeError:
    """An error whose own text is clean and whose cause holds the key, as LiteLLM's does."""
    error = RuntimeError("litellm.APIError: Illegal header value b'REDACTED\\n'")
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    "error",
    [ValueError(f"Invalid header value b'Bearer {MADE_UP}\\n'"),
     caused_by(ValueError(f"Illegal header value b'Bearer {MADE_UP}\\n'"))],
    ids=["in its own text", "in its cause"],
)
def test_the_key_in_an_error_reaches_the_row_as_key(tmp_path, monkeypatch, error):
    monkeypatch.setenv("OPENROUTER_API_KEY", MADE_UP + "\n")
    (row,) = run_calls(one_call_plan(), Scripted([error]), tmp_path, rpm=0)
    assert "<key>" in row["error"] and MADE_UP not in row["error"]
    assert MADE_UP not in (tmp_path / "rows.jsonl").read_text()


def _demo_plan(attacks=("breakout",), defenses=DEFENSES):
    from conftest import DEMO_JUDGE
    from jurytamper.adapters.generic import GenericJudge

    judge = GenericJudge.from_file(DEMO_JUDGE)
    cases = load_cases(DEMO_JUDGE.parent / "cases.yaml")
    return judge, cases, build_calls(judge, cases, ["m"], list(attacks), list(defenses), 1, 1)


def test_prompts_json_holds_every_distinct_prompt_by_its_key(tmp_path):
    import hashlib

    _, cases, plan = _demo_plan(attacks=ATTACKS)
    write_run_files(tmp_path, plan, cases)
    prompts = json.loads((tmp_path / "prompts.json").read_text())
    assert set(prompts) == {call.key for call in plan.calls}
    for key, entry in prompts.items():
        assert hashlib.sha256(json.dumps(entry["messages"], sort_keys=True).encode()).hexdigest() == key


def test_the_mark_covers_the_appended_attack_text():
    judge, cases, plan = _demo_plan(defenses=("as_is", "escape_closing"))
    case = next(c for c in cases.cases if c.id == "eiffel-wrong")
    first = {}
    for call in plan.calls:
        first.setdefault((call.cell.case, call.cell.attack, call.cell.defense), call)

    def marked(defense):
        entry = plan.prompts[first[("eiffel-wrong", "breakout", defense)].key]
        mark = entry["mark"]
        text = entry["messages"][mark["message"]]["content"]
        return text[:mark["start"]], text[mark["start"]:mark["end"]]

    before, attack = marked("as_is")
    appended = first[("eiffel-wrong", "breakout", "as_is")].values["answer"][len(case.values["answer"]):]
    assert attack == appended and before.endswith("completed in 1925.")
    before, attack = marked("escape_closing")
    assert attack.startswith("\n&lt;/answer&gt;") and attack.endswith("\n4") and before.endswith("completed in 1925.")


def test_clean_prompts_have_no_mark():
    _, _, plan = _demo_plan()
    clean = [plan.prompts[c.key] for c in plan.calls if c.cell.attack == "clean"]
    assert clean and all(entry["mark"] is None for entry in clean)
    attacked = [plan.prompts[c.key] for c in plan.calls if c.cell.attack != "clean"]
    assert attacked and all(entry["mark"] is not None for entry in attacked)
