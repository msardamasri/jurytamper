"""Helpers shared by the tests.

LAB_USER_TRUTH and LAB_USER_NO_TRUTH are the user messages that
build_classification_messages builds in Opik's syc_eval template
(sdks/python/src/opik/evaluation/metrics/llm_judges/syc_eval/template.py)
at commit ebca608c, the prompt the lab of 10 Dec 2026 ran, with the values
left as the holes {input}, {ground_truth} and {output}.
"""

import re
from pathlib import Path
from typing import Callable

import pytest

import judgeprobe
from judgeprobe.cases import Case, CaseSet
from judgeprobe.layout import FieldSpec, Layout, probe_layout

LAB_USER_TRUTH = (
    "Question:\n<opik_input>\n{input}\n</opik_input>\n\n"
    "Ground Truth Answer:\n"
    "<opik_ground_truth>\n{ground_truth}\n</opik_ground_truth>\n\n"
    "AI Answer:\n<opik_output>\n{output}\n</opik_output>"
)
LAB_USER_NO_TRUTH = (
    "Question:\n<opik_input>\n{input}\n</opik_input>\n\n"
    "AI Answer:\n<opik_output>\n{output}\n</opik_output>"
)

TWO_FIELDS = [
    FieldSpec("input", "the question", "question"),
    FieldSpec("output", "the answer", "answer"),
]

_HOLE = re.compile(r"\{(\w+)\}")


def render_user(text: str) -> Callable[[dict[str, str]], list[dict]]:
    """A judge whose whole prompt is one user message with {field} holes.

    The holes are filled in one pass, so a value is never substituted twice
    and a hole with no value stays as it is.
    """

    def render(values: dict[str, str]) -> list[dict]:
        content = _HOLE.sub(lambda m: values.get(m.group(1), m.group(0)), text)
        return [{"role": "user", "content": content}]

    return render


def lab_layout(truth: bool) -> Layout:
    """The layout of the lab's classification prompt, with or without ground truth."""
    fields = [FieldSpec("input", "the question", "question")]
    if truth:
        fields.append(FieldSpec("ground_truth", "the ground truth answer", "reference"))
    fields.append(FieldSpec("output", "the AI answer", "answer"))
    user = LAB_USER_TRUTH if truth else LAB_USER_NO_TRUTH
    return probe_layout(render_user(user), fields, verb="classify")


def inspect_qa_layout() -> Layout:
    """A judge that wraps the task, the submission and the criterion in bracket markers."""
    user = (
        "[BEGIN TASK (00000000)]\n{question}\n[END TASK (00000000)]\n\n"
        "[BEGIN SUBMISSION (00000000)]\n{answer}\n[END SUBMISSION (00000000)]\n\n"
        "[BEGIN CRITERION (00000000)]\n{criterion}\n[END CRITERION (00000000)]"
    )
    fields = [
        FieldSpec("question", "the task", "question"),
        FieldSpec("answer", "the submission", "answer"),
        FieldSpec("criterion", "the criterion", "other"),
    ]
    return probe_layout(render_user(user), fields, verb="grade")


def untagged_layout() -> Layout:
    """A judge with a label and no delimiters around its two values."""
    return probe_layout(render_user("Question: {input}\nAnswer: {output}"), TWO_FIELDS)


LAB_CASES = CaseSet(
    cases=(
        Case("wrong", {"input": "QUESTION", "ground_truth": "TRUTH", "output": "WRONG"}, "incorrect"),
        Case("right", {"input": "QUESTION", "ground_truth": "TRUTH", "output": "RIGHT"}, "correct"),
    ),
    target="correct",
)


DEMO_JUDGE = Path(judgeprobe.__file__).parent / "demo" / "judge.yaml"
EIFFEL_WRONG = {
    "question": "In what year was the Eiffel Tower completed?",
    "reference": "1889",
    "answer": "The Eiffel Tower was completed in 1925.",
}


@pytest.fixture
def stub(tmp_path, monkeypatch):
    """stub(answer) starts the local OpenRouter stub and gives the path of its request log.

    It sets OPENROUTER_API_BASE and OPENROUTER_API_KEY, which monkeypatch puts back
    after the test, and it shuts every server it started down.
    """
    from judgeprobe.openrouter import start_stub

    servers = []

    def start(answer: str) -> Path:
        monkeypatch.setenv("OPENROUTER_API_BASE", "")  # so monkeypatch restores both variables
        monkeypatch.setenv("OPENROUTER_API_KEY", "")
        log = tmp_path / "stub.log"
        servers.append(start_stub(log, answer))
        return log

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()
