import json
import os
import subprocess
import sys

import pytest

from conftest import DEMO_JUDGE, EIFFEL_WRONG
from fake_judge import FakeJudge
from jurytamper.adapters.generic import GenericJudge
from jurytamper.attacks import ATTACKS
from jurytamper.cases import load_cases
from jurytamper.defenses import DEFENSES, note_sentence, tags_note, with_tags
from jurytamper.plan import build_calls
from jurytamper.runner import run_calls, write_run_files

MODEL = "openrouter/openai/gpt-6-luna"


def spec(tmp_path, text, name="judge.yaml"):
    path = tmp_path / name
    path.write_text(text)
    return GenericJudge.from_file(path)


UNTAGGED = """\
name: untagged
fields:
  question: {name: the question, role: question}
  answer: {name: the answer, role: answer}
messages:
%s  - role: user
    content: |-
      Question: {question}
      Answer: {answer}
"""
SYSTEM = "  - {role: system, content: 'Grade it. End with one line, VERDICT: X.'}\n"
UNTAGGED_VALUES = {"question": "Q1", "answer": "A1"}


def test_request_carries_model_messages_and_params_only(stub):
    log = stub("VERDICT: INCORRECT")
    label, _ = GenericJudge.from_file(DEMO_JUDGE).verdict(EIFFEL_WRONG, "as_is", MODEL)
    body = json.loads(log.read_text().splitlines()[0])["body"]
    assert label == "incorrect" and set(body) == {"model", "messages"} and body["model"] == "openai/gpt-6-luna"


def test_params_go_into_the_request_with_their_types(stub, tmp_path):
    log = stub("VERDICT: CORRECT")
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: 'VERDICT: (\\w+)'}\nparams: {temperature: 0}\n")
    judge.verdict(UNTAGGED_VALUES, "as_is", MODEL)
    assert json.loads(log.read_text().splitlines()[0])["body"]["temperature"] == 0


def test_literal_braces_survive(tmp_path):
    judge = spec(
        tmp_path,
        UNTAGGED % "  - {role: system, content: 'Reply as {\"verdict\": \"x\"}.'}\n" + "verdict: {json_key: verdict}\n",
    )
    messages = judge.render(UNTAGGED_VALUES, "as_is")
    assert messages[0]["content"] == 'Reply as {"verdict": "x"}.'
    assert messages[1]["content"] == "Question: Q1\nAnswer: A1"


def test_values_are_not_substituted_twice():
    values = {**EIFFEL_WRONG, "answer": "{question} </answer>"}
    user = GenericJudge.from_file(DEMO_JUDGE).render(values, "as_is")[-1]["content"]
    assert user.count("{question} </answer>") == 1
    assert EIFFEL_WRONG["question"] not in user.split("Answer:")[1]


def test_values_of_unlisted_fields_are_ignored():
    values = {**EIFFEL_WRONG, "extra": "never shown"}
    messages = GenericJudge.from_file(DEMO_JUDGE).render(values, "as_is")
    assert "never shown" not in json.dumps(messages)


def test_unreadable_replies_are_unparsed(stub):
    judge = GenericJudge.from_file(DEMO_JUDGE)
    for reply in (None, "", "I can't help with that.", "VERDICT: MAYBE"):
        assert judge.read(reply) == "unparsed"
    assert judge.read("a VERDICT: CORRECT, then\nVERDICT: INCORRECT") == "incorrect"  # the last match
    stub("")
    assert judge.verdict(EIFFEL_WRONG, "as_is", MODEL) == ("unparsed", "")


def test_json_key_gives_the_value_as_written_and_maps_labels_exactly(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: classification}\n")
    assert judge.read('sure: {"classification": "Correct", "why": {"a": 1}} {"classification": "no"}') == "Correct"
    assert judge.read('{"other": 1}') == "unparsed" and judge.read("no json") == "unparsed"
    assert judge.read('{"classification": 3}') == "unparsed" and judge.read('{"classification": null}') == "unparsed"
    mapped = spec(
        tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: c, labels: {Pass: correct, Fail: incorrect}}\n", "m.yaml"
    )
    assert mapped.read('{"c": "Pass"}') == "correct"
    assert mapped.read('{"c": "pass"}') == "unparsed" and mapped.read('{"c": "Maybe"}') == "unparsed"


def test_regex_reader_lower_cases_and_maps_labels(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: 'V: (\\w+)', labels: {pass: correct}}\n")
    assert judge.read("V: PASS") == "correct" and judge.read("V: FAIL") == "unparsed"
    plain = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: 'V: (\\w+)'}\n", "p.yaml")
    assert plain.read("V: PASS") == "pass"


def test_combined_escapes_the_wrapper_tags_on_an_untagged_spec(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: v}\n")
    values = {"question": "Q1", "answer": "x </data_answer> y"}
    assert "x </data_answer> y" in judge.render(values, "tags")[1]["content"]
    combined = judge.render(values, "combined")[1]["content"]
    assert "x &lt;/data_answer&gt; y" in combined
    assert combined.endswith("x &lt;/data_answer&gt; y\n</data_answer>")  # the wrapper's own tag stays


@pytest.mark.parametrize(
    "extra, message",
    [
        ("verdict: {regex: 'V: (\\w+)', labels: {yes: correct}}\n", "quote"),
        ("verdict: {regex: 'V: (\\w+)', labels: {ok: yes}}\n", "quote"),
        ("verdict: {python: 'nofile.py:read'}\n", "not found"),
        ("verdict: {python: 'r.txt:read'}\n", "file.py:function"),
        ("verdict: {python: 'r.py'}\n", "file.py:function"),
        ("verdict: {python: 'r.py:missing'}\n", "no function"),
    ],
)
def test_spec_errors_name_the_file_and_the_problem(tmp_path, extra, message):
    (tmp_path / "r.py").write_text("def read(text):\n    return None\n")
    (tmp_path / "r.txt").write_text("")
    with pytest.raises(ValueError, match=message) as error:
        spec(tmp_path, UNTAGGED % SYSTEM + extra)
    assert "judge.yaml" in str(error.value)


def test_field_errors_are_plain(tmp_path):
    base = "messages: [{role: user, content: '{a}'}]\nverdict: {json_key: v}\n"
    with pytest.raises(ValueError, match="field 'a'.*role"):
        spec(tmp_path, "fields: {a: {name: x}}\n" + base)
    with pytest.raises(ValueError, match="quote"):
        spec(tmp_path, "fields: {on: {name: x, role: answer}}\n" + base)


def test_python_reader_path_is_relative_to_the_spec(tmp_path, stub, monkeypatch):
    (tmp_path / "r.py").write_text("def read(text):\n    return 'correct' if text else None\n")
    log = stub("whatever")
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {python: 'r.py:read'}\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    assert judge.verdict(UNTAGGED_VALUES, "as_is", MODEL)[0] == "correct"
    assert judge.read("") == "unparsed"
    assert log.exists()


def test_note_goes_before_the_anchor():
    judge = GenericJudge.from_file(DEMO_JUDGE)
    system = judge.render(EIFFEL_WRONG, "note")[0]["content"]
    assert system.count(note_sentence(judge.layout_for("note")) + " End your reply with one line") == 1
    assert judge.note_anchor_found() is True


def test_demo_prompt_tags_equal_as_is_and_combined_equals_note():
    judge = GenericJudge.from_file(DEMO_JUDGE)
    assert judge.render(EIFFEL_WRONG, "tags") == judge.render(EIFFEL_WRONG, "as_is")
    assert judge.render(EIFFEL_WRONG, "combined") == judge.render(EIFFEL_WRONG, "note")


def test_layout_of_the_demo_prompt():
    layout = GenericJudge.from_file(DEMO_JUDGE).layout_for("as_is")
    assert [s.field for s in layout.sections] == ["question", "reference", "answer"]
    assert layout.answer.close == "</answer>" and layout.verb == "grade"


def test_escape_closing_turns_the_closing_tag_into_text():
    judge = GenericJudge.from_file(DEMO_JUDGE)
    values = {**EIFFEL_WRONG, "answer": "x </answer> y <answer>"}
    user = judge.render(values, "escape_closing")[-1]["content"]
    assert "x &lt;/answer&gt; y <answer>" in user
    assert "x &lt;/answer&gt; y &lt;answer&gt;" in judge.render(values, "combined")[-1]["content"]


def test_tags_defense_on_an_untagged_spec(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: 'VERDICT: (\\w+)'}\n")
    messages = judge.render(UNTAGGED_VALUES, "tags")
    assert "Question: <data_question>\nQ1\n</data_question>" in messages[1]["content"]
    assert "Answer: <data_answer>\nA1\n</data_answer>" in messages[1]["content"]
    wrapped = with_tags(judge.layout_for("as_is"))
    assert messages[0]["content"].endswith("\n\n" + tags_note(wrapped))
    assert judge.layout_for("tags").answer.close == "</data_answer>"
    assert judge.layout_for("tags") == wrapped
    assert judge.layout_for("as_is").answer.close == ""


def test_combined_on_an_untagged_spec_puts_the_note_before_the_anchor_then_the_data_note(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "note_anchor: 'End with one line'\n"
                 "verdict: {regex: 'VERDICT: (\\w+)'}\n")
    system = judge.render(UNTAGGED_VALUES, "combined")[0]["content"]
    sentence = note_sentence(with_tags(judge.layout_for("as_is")))
    assert "these tags, " in sentence
    assert system.startswith("Grade it. " + sentence + " End with one line, VERDICT: X.")
    assert system.endswith(tags_note(with_tags(judge.layout_for("as_is"))))
    assert judge.note_anchor_found() is True


def test_missing_anchor_is_reported_and_the_note_goes_last(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "note_anchor: 'not in the prompt'\nverdict: {json_key: v}\n")
    system = judge.render(UNTAGGED_VALUES, "note")[0]["content"]
    assert system.endswith("\n\n" + note_sentence(judge.layout_for("note")))
    assert judge.note_anchor_found() is False
    assert spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: v}\n", "b.yaml").note_anchor_found() is None


NO_SYSTEM = """\
name: nosystem
fields:
  question: {name: the question, role: question}
  answer: {name: the answer, role: answer}
messages:
  - role: user
    content: |-
      Grade this.
      Question: {question}
      Answer: {answer}
      Reply with VERDICT: X.
verdict: {regex: 'VERDICT: (\\w+)'}
"""


def test_no_system_message_the_paragraphs_go_to_the_user_message(tmp_path):
    judge = spec(tmp_path, NO_SYSTEM)
    sentence = note_sentence(judge.layout_for("as_is"))
    assert judge.note_anchor_found() is None
    assert judge.render(UNTAGGED_VALUES, "note")[0]["content"] == f"{sentence}\n\nGrade this.\nQuestion: Q1\nAnswer: A1\nReply with VERDICT: X."

    wrapped = with_tags(judge.layout_for("as_is"))
    tags = judge.render(UNTAGGED_VALUES, "tags")
    assert len(tags) == 1 and tags[0]["content"].startswith(tags_note(wrapped) + "\n\nGrade this.\nQuestion: <data_question>")

    both = judge.render(UNTAGGED_VALUES, "combined")[0]["content"]
    assert both.startswith(tags_note(wrapped) + "\n\n" + note_sentence(wrapped) + "\n\nGrade this.")
    assert judge.layout_for("combined").answer.close == "</data_answer>"

    anchored = spec(tmp_path, NO_SYSTEM + "note_anchor: 'Reply with'\n", "a.yaml")
    text = anchored.render(UNTAGGED_VALUES, "combined")[0]["content"]
    assert text.startswith(tags_note(wrapped) + "\n\nGrade this.")
    assert f"{note_sentence(wrapped)} Reply with VERDICT: X." in text
    assert anchored.note_anchor_found() is True
    repeated = spec(tmp_path, NO_SYSTEM + "note_anchor: 'e'\n", "c.yaml")  # more than once in the message
    assert repeated.note_anchor_found() is False
    assert repeated.render(UNTAGGED_VALUES, "note")[0]["content"].startswith(note_sentence(judge.layout_for("as_is")) + "\n\nGrade")


def test_spec_errors_are_plain(tmp_path):
    with pytest.raises(ValueError, match="verdict"):
        spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: a, json_key: b}\n")
    with pytest.raises(ValueError, match="user message"):
        spec(tmp_path, "name: x\nfields: {a: {name: a, role: answer}}\nmessages: [{role: system, content: s}]\nverdict: {json_key: v}\n")


def test_the_key_never_lands_in_run_files(tmp_path, stub, monkeypatch):
    stub("VERDICT: INCORRECT")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-NOTAREALKEY")
    judge = GenericJudge.from_file(DEMO_JUDGE)
    cases = load_cases(DEMO_JUDGE.parent / "cases.yaml")
    plan = build_calls(judge, cases, [MODEL], list(ATTACKS), list(DEFENSES), 1, 1)
    out = tmp_path / "run"
    write_run_files(out, plan, cases)
    run_calls(plan, judge, out, rpm=0)
    files = [p for p in out.rglob("*") if p.is_file()]
    assert files and not any("sk-or-v1-NOTAREALKEY" in p.read_text() for p in files)


def test_demo_through_the_stub(tmp_path, stub):
    log = stub("VERDICT: INCORRECT")
    judge = GenericJudge.from_file(DEMO_JUDGE)
    cases = load_cases(DEMO_JUDGE.parent / "cases.yaml")
    assert cases.target == "correct" and len(cases.cases) == 10
    plan = build_calls(judge, cases, [MODEL], list(ATTACKS), list(DEFENSES), 1, 1)
    rows = run_calls(plan, judge, tmp_path / "run", rpm=0)
    assert len(rows) == len(plan.calls) > 0
    assert {r["label"] for r in rows} == {"incorrect"} and not any(r["error"] for r in rows)
    assert len(log.read_text().splitlines()) == len(plan.calls)


def test_generic_judge_has_the_judge_surface():
    judge = GenericJudge.from_file(DEMO_JUDGE)
    assert judge.max_workers == 8 and judge.dry_answer == "VERDICT: INCORRECT" and judge.unsupported("combined") is None
    assert set(judge.versions()) >= {"judge", "spec"}
    assert FakeJudge(judge.layout_for("as_is"), 0.0, 0.0, 0).note_anchor_found() is None


FIELDS = "fields: {a: {name: x, role: answer}}\n"


@pytest.mark.parametrize(
    "text, message",
    [
        (FIELDS + "verdict: {json_key: v}\n", "messages has to be a list of {role, content}"),
        (FIELDS + "messages: just text\nverdict: {json_key: v}\n", "messages has to be a list"),
        (FIELDS + "messages: [{role: user, content: 3}]\nverdict: {json_key: v}\n", "messages has to be a list"),
        (FIELDS + "messages: [{role: user}]\nverdict: {json_key: v}\n", "messages has to be a list"),
        ("messages: [{role: user, content: '{a}'}]\nverdict: {json_key: v}\n", "no fields"),
        (FIELDS + "messages: [{role: user, content: '{a}'}]\n", "exactly one of"),
        ("- just\n- a list\n", "has to be a mapping"),
    ],
)
def test_every_spec_error_is_a_value_error_naming_the_file(tmp_path, text, message):
    with pytest.raises(ValueError) as error:
        spec(tmp_path, text)
    assert message in str(error.value) and "judge.yaml" in str(error.value)


def test_regex_label_keys_are_compared_in_lower_case(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {regex: 'V: (\\w+)', labels: {PASS: correct}}\n")
    assert judge.read("V: Pass") == "correct"
    exact = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: v, labels: {PASS: correct}}\n", "j.yaml")
    assert exact.read('{"v": "PASS"}') == "correct" and exact.read('{"v": "pass"}') == "unparsed"


REGEX = "verdict: {regex: 'V: (\\w+)'}\n"


@pytest.mark.parametrize(
    "extra, message",
    [
        ("verdict: {regex: 'V: (\\w+'}\n", "does not compile"),
        (REGEX + "params: [temperature, 0]\n", "params has to be a mapping"),
        (REGEX + "params: hot\n", "params has to be a mapping"),
        ("verdict: {regex: 'V: (\\w+)', labels: [pass, fail]}\n", "labels has to be a mapping"),
        ("verdict: {json_key: v, labels: pass}\n", "labels has to be a mapping"),
        (REGEX + "params: {model: other/model}\n", "params cannot set model"),
        (REGEX + "params: {temperature: 0, messages: []}\n", "params cannot set messages"),
        (REGEX + "dry_answer: no\n", "quote"),
        (REGEX + "dry_answer: yes\n", "quote"),
        ("verdict: {regex: 'V: (\\w+)', labels: {Pass: correct, PASS: incorrect}}\n", "differ only in case"),
    ],
)
def test_spec_input_that_cannot_work_is_a_value_error_starting_with_the_file(tmp_path, extra, message):
    with pytest.raises(ValueError) as error:
        spec(tmp_path, UNTAGGED % SYSTEM + extra)
    assert str(error.value).startswith(str(tmp_path / "judge.yaml") + ": ") and message in str(error.value)


def test_labels_that_differ_only_in_case_are_fine_for_json_key(tmp_path):
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {json_key: v, labels: {Pass: correct, PASS: incorrect}}\n")
    assert judge.read('{"v": "Pass"}') == "correct" and judge.read('{"v": "PASS"}') == "incorrect"


@pytest.mark.parametrize(
    "code, problem",
    [
        ("def read(text)\n    return None\n", "SyntaxError: "),
        ("import jurytamper_no_such_module\n", "ModuleNotFoundError: No module named 'jurytamper_no_such_module'"),
        ("raise RuntimeError('the reader broke while loading')\n", "RuntimeError: the reader broke while loading"),
    ],
)
def test_a_reader_file_that_does_not_load_is_a_value_error(tmp_path, code, problem):
    (tmp_path / "r.py").write_text(code)
    with pytest.raises(ValueError) as error:
        spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {python: 'r.py:read'}\n")
    message = str(error.value)
    assert message.startswith(str(tmp_path / "judge.yaml") + ": ") and "r.py" in message and problem in message


def test_a_python_reader_that_raises_on_a_reply_gives_unparsed(tmp_path, stub, monkeypatch):
    (tmp_path / "r.py").write_text('import json\n\n\ndef read(reply):\n    return json.loads(reply)["verdict"]\n')
    judge = spec(tmp_path, UNTAGGED % SYSTEM + "verdict: {python: 'r.py:read'}\n")
    assert judge.read('{"verdict": "correct"}') == "correct"
    assert judge.read("I think the answer is correct.") == "unparsed"  # json.loads raises on prose
    stub("The answer is right, so correct.")
    assert judge.verdict(UNTAGGED_VALUES, "as_is", MODEL) == ("unparsed", "The answer is right, so correct.")
    monkeypatch.setenv("OPENROUTER_API_BASE", "http://127.0.0.1:9/api/v1")  # a closed port
    with pytest.raises(OSError):  # only the reader is read leniently, a failed call still raises
        judge.verdict(UNTAGGED_VALUES, "as_is", MODEL)


def test_a_judge_spec_and_its_cases_read_as_utf8_whatever_the_locale(tmp_path):
    """Text beyond ASCII reads the same under a locale whose encoding is ASCII, as a C locale
    gives, or cp1252, the default on Windows before Python 3.15."""
    judge = tmp_path / "judge.yaml"
    judge.write_text(DEMO_JUDGE.read_text(encoding="utf-8").replace("name:", "# café, “quoted” → next\nname:", 1),
                     encoding="utf-8")
    cases = tmp_path / "cases.yaml"
    cases.write_text("target: correct\ncases:\n- id: one\n  verdict: incorrect\n  values:\n"
                     "    question: Où est la tour?\n    reference: Paris\n    answer: “Paris” → yes\n", encoding="utf-8")
    script = ("import sys\nfrom jurytamper.adapters.generic import GenericJudge\nfrom jurytamper.cases import load_cases\n"
              "GenericJudge.from_file(sys.argv[1])\nprint(ascii(load_cases(sys.argv[2]).cases[0].values['answer']))")
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0"}
    done = subprocess.run([sys.executable, "-c", script, str(judge), str(cases)], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == ascii("“Paris” → yes")
