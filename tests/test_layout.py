import pytest

from conftest import TWO_FIELDS, lab_layout, render_user
from jurytamper.layout import FieldSpec, Layout, Section, probe_layout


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


def test_no_other_value_leaks_into_a_label():
    layout = probe_layout(render_user("Given {input}, grade this answer:\n<answer>\n{output}\n</answer>"), TWO_FIELDS)
    assert (layout.answer.label, layout.answer.open, layout.answer.close) == ("", "<answer>", "</answer>")
    layout = probe_layout(render_user("Question: {input} Answer: {output}"), TWO_FIELDS)
    assert [s.label for s in layout.sections] == ["Question:", ""]


def test_markers_on_the_value_line_are_read_one_by_one():
    user = "[BEGIN QUESTION] {input} [END QUESTION]\n[BEGIN ANSWER] {output} [END ANSWER]"
    layout = probe_layout(render_user(user), TWO_FIELDS)
    assert [(s.open, s.close) for s in layout.sections] == [
        ("[BEGIN QUESTION]", "[END QUESTION]"), ("[BEGIN ANSWER]", "[END ANSWER]")]


def test_a_field_that_appears_twice_is_refused():
    user = ("The answer under test is {output}.\n\nQuestion:\n<q>\n{input}\n</q>\n\n"
            "Answer:\n<a>\n{output}\n</a>")
    with pytest.raises(ValueError, match="'output' appears 2 times"):
        probe_layout(render_user(user), TWO_FIELDS)


def test_tags_on_the_value_line_or_after_the_label():
    inline = probe_layout(render_user("<question>{input}</question>\n<answer>{output}</answer>"), TWO_FIELDS)
    assert [(s.label, s.open, s.close) for s in inline.sections] == [
        ("", "<question>", "</question>"), ("", "<answer>", "</answer>")]
    # how the tags defense wraps a template that has no tags
    wrapped = probe_layout(render_user(
        "Question: <data_input>\n{input}\n</data_input>\nAnswer: <data_output>\n{output}\n</data_output>"), TWO_FIELDS)
    assert [(s.label, s.open, s.close) for s in wrapped.sections] == [
        ("Question:", "<data_input>", "</data_input>"), ("Answer:", "<data_output>", "</data_output>")]
