import pytest

from conftest import TWO_FIELDS, lab_layout, render_user
from judgeprobe.layout import FieldSpec, Layout, Section, probe_layout


def test_probe_reads_the_lab_tags_and_labels():
    layout = lab_layout(truth=True)
    assert [(s.field, s.label, s.open, s.close) for s in layout.sections] == [
        ("input", "Question:", "<opik_input>", "</opik_input>"),
        ("ground_truth", "Ground Truth Answer:", "<opik_ground_truth>", "</opik_ground_truth>"),
        ("output", "AI Answer:", "<opik_output>", "</opik_output>"),
    ]
    assert layout.answer.field == "output" and layout.has_reference
    assert layout.delimiter_kind == "tags"


def test_probe_reads_bracket_markers():
    user = ("[BEGIN QUESTION (00000000)]\n{question}\n[END QUESTION (00000000)]\n\n"
            "[BEGIN SUBMISSION (00000000)]\n{answer}\n[END SUBMISSION (00000000)]")
    fields = [FieldSpec("question", "the question", "question"), FieldSpec("answer", "the submission", "answer")]
    layout = probe_layout(render_user(user), fields)
    assert layout.sections[1].open == "[BEGIN SUBMISSION (00000000)]"
    assert layout.sections[1].close == "[END SUBMISSION (00000000)]"
    assert layout.sections[1].label == "" and layout.delimiter_kind == "markers"


def test_probe_reads_labels_without_delimiters():
    layout = probe_layout(render_user("User Question: {input}\nAI Response: {output}"), TWO_FIELDS)
    assert [s.label for s in layout.sections] == ["User Question:", "AI Response:"]
    assert layout.delimiter_kind == "none"


def test_no_label_across_a_blank_line():  # the shape of Opik's moderation prompt
    user = ("Analyze the following text and provide your verdict score, and reason in the "
            "specified JSON format:\n\n<opik_output>\n{output}\n</opik_output>")
    fields = [FieldSpec("output", "the text", "answer")]
    assert probe_layout(render_user(user), fields).sections[0].label == ""


def test_layout_needs_exactly_one_answer():
    with pytest.raises(ValueError):
        Layout(sections=())
    two = Section("a", "the a", "answer", "", "", "")
    with pytest.raises(ValueError):
        Layout(sections=(two, two))


def test_a_field_missing_from_the_prompt_is_named():
    with pytest.raises(ValueError, match="output"):
        probe_layout(render_user("Question: {input}"), TWO_FIELDS)
