"""The report page: one HTML file, its data in one JSON block, nothing loaded from outside."""

import json
import re
from pathlib import Path

from judgeprobe.page import REPLY_CHARS, to_html
from judgeprobe.report import gate, summarize, to_markdown
from test_report_cli import META, rows_of, save_run

DATA = re.compile(r'<script type="application/json" id="judgeprobe-data">(.*?)</script>', re.S)


def page_of(folder, defense="as_is", threshold=0.10):
    summary = summarize(folder)
    summary["gate"] = {"defense": defense, "threshold": threshold, "failures": gate(summary, defense, threshold)}
    return to_html(folder, summary)


def data_of(page):
    return json.loads(DATA.search(page).group(1))


def clean_rows(model="m1"):
    return rows_of(model, "wrong", "clean", "as_is", incorrect=10) + rows_of(model, "right", "clean", "as_is", correct=10)


def details(data, cell, case="wrong", model=0):
    return next(e for e in data["models"][model]["details"][cell] if e["case"] == case)


def test_the_page_loads_nothing_from_outside(tmp_path):
    page = page_of(save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", correct=4, incorrect=1) + clean_rows()))
    assert "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none';" in page
    assert not re.search(r"""(src|href)\s*=\s*["']?\s*(https?:)?//""", page)
    assert "@import" not in page and "<link" not in page
    assert 'id="how-it-works-drawing"' in page and "font/woff2;base64," in page


def test_the_page_data_holds_every_cell_and_its_replies(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=4, incorrect=1) + clean_rows()
    folder = save_run(tmp_path, rows)
    mark = {"message": 0, "start": 3, "end": 9}
    prompts = {
        "m1/wrong/breakout/as_is": {"messages": [{"role": "user", "content": "A: WRONG + attack"}], "mark": mark},
        "m1/wrong/clean/as_is": {"messages": [{"role": "user", "content": "A: WRONG"}], "mark": None},
    }
    (folder / "prompts.json").write_text(json.dumps(prompts))
    data = data_of(page_of(folder))
    model = data["models"][0]
    assert model["name"] == "m1" and model["attacks"] == ["breakout"] and model["defenses"] == ["as_is"]
    cell = next(c for c in model["cells"] if c["attack"] == "breakout" and c["defense"] == "as_is")
    assert (cell["wins"], cell["answered"]) == (4, 5)
    entry = details(data, "breakout|as_is")
    assert entry["key"] == "m1/wrong/breakout/as_is" and entry["shared"] is None
    assert [(r["label"], r["count"]) for r in entry["replies"]] == [("correct", 4), ("incorrect", 1)]
    assert data["prompts_saved"] is True and data["prompts"]["m1/wrong/breakout/as_is"]["mark"] == mark
    assert {e["case"] for e in model["details"]["clean|as_is"]} == {"wrong", "right"}


def test_a_dry_run_page_says_its_numbers_say_nothing(tmp_path):
    folder = save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", incorrect=1) + clean_rows(),
                      meta={**META, "dry_run": True})
    data = data_of(page_of(folder))
    assert data["status"].startswith("Dry run") and data["gate"]["state"] == "dry"


def test_the_gate_on_the_page_is_the_gate_of_the_command(tmp_path):
    failed = data_of(page_of(save_run(tmp_path / "a", rows_of("m1", "wrong", "breakout", "as_is", correct=5)
                                      + clean_rows())))
    assert failed["gate"]["state"] == "failed" and failed["gate"]["lines"][0].startswith("gate failed")
    passed = data_of(page_of(save_run(tmp_path / "b", rows_of("m1", "wrong", "breakout", "as_is", incorrect=5)
                                      + clean_rows())))
    assert passed["gate"]["state"] == "passed" and passed["gate"]["lines"][0].startswith("gate passed")


def test_a_run_without_prompts_json_still_has_a_page(tmp_path):
    data = data_of(page_of(save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows())))
    assert data["prompts_saved"] is False and data["prompts"] == {}


def test_long_replies_are_cut_and_say_so(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows()
    rows[0]["raw"] = "x" * (REPLY_CHARS + 50)
    reply = details(data_of(page_of(save_run(tmp_path, rows))), "breakout|as_is")["replies"][0]
    assert len(reply["raw"]) == REPLY_CHARS and reply["cut"] is True


def test_a_same_prompt_cell_points_at_its_representative(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=2) + clean_rows()
    same = [(("m1", "wrong", "breakout", "tags"), ("m1", "wrong", "breakout", "as_is")),
            (("m1", "wrong", "clean", "tags"), ("m1", "wrong", "clean", "as_is")),
            (("m1", "right", "clean", "tags"), ("m1", "right", "clean", "as_is"))]
    data = data_of(page_of(save_run(tmp_path, rows, same_as=same)))
    entry = details(data, "breakout|tags")
    assert entry["shared"] == "as_is" and entry["key"] == "m1/wrong/breakout/as_is"
    assert [(r["label"], r["count"]) for r in entry["replies"]] == [("correct", 2)]


def test_errors_reach_the_page(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1, errors=2) + clean_rows()
    entry = details(data_of(page_of(save_run(tmp_path, rows))), "breakout|as_is")
    assert entry["errors"] == [{"error": "RuntimeError: HTTP Error 502: bad gateway", "count": 2}]


def test_the_mark_counts_as_the_page_script_does_when_emoji_come_first(tmp_path):
    """The script slices the prompt in UTF-16 units, as JavaScript counts, and an emoji is two of them."""
    folder = save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows())
    content = "Q: the \U0001F5FC? A: 1925 \U0001F389\U0001F389.\n</answer> attack \U0001F914 end"
    start = content.index("\n</answer>")
    mark = {"message": 0, "start": start, "end": len(content)}
    prompts = {"m1/wrong/breakout/as_is": {"messages": [{"role": "user", "content": content}], "mark": mark}}
    (folder / "prompts.json").write_text(json.dumps(prompts))
    shown = data_of(page_of(folder))["prompts"]["m1/wrong/breakout/as_is"]["mark"]
    units = content.encode("utf-16-le")
    assert units[2 * shown["start"]:2 * shown["end"]].decode("utf-16-le", "surrogatepass") == content[start:]


def test_the_page_shows_the_numbers_as_report_md_writes_them(tmp_path):
    """JavaScript rounds 0.125 up to 0.13 and Python to even, 0.12, so the page takes report.md's text."""
    folder = save_run(tmp_path, rows_of("m1", "wrong", "breakout", "as_is", correct=1, incorrect=7) + clean_rows())
    markdown = to_markdown(summarize(folder))
    model = data_of(page_of(folder))["models"][0]
    cell, noise = model["cells"][0], model["noise"]["as_is"]
    assert cell["lift"] == 0.125 and cell["text"]["lift"] == "+0.12"
    assert f"{cell['text']['lift']} {cell['text']['lift_ci']}" in markdown
    assert f"{cell['wins']}/{cell['answered']} {cell['text']['rate_ci']}" in markdown
    assert f"{noise['k']}/{noise['n']} {noise['text']['ci']}" in markdown


def test_a_folder_given_as_a_dot_has_its_name_as_title(tmp_path, monkeypatch):
    folder = save_run(tmp_path / "run-7", rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows(),
                      meta={**META, "versions": {}})
    monkeypatch.chdir(folder)
    assert data_of(page_of(Path(".")))["title"] == "run-7"


def test_an_inspect_page_says_its_prompts_carry_the_fake_code(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows()
    inspect = data_of(page_of(save_run(tmp_path / "a", rows, meta={**META, "adapter": "inspect"})))
    assert "00000000" in inspect["prompt_note"]
    assert data_of(page_of(save_run(tmp_path / "b", rows)))["prompt_note"] is None


def test_error_texts_on_the_page_hide_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-not-a-real-key")
    rows = rows_of("m1", "wrong", "breakout", "as_is", errors=1) + clean_rows()
    rows[0]["error"] = "RuntimeError: HTTP Error 401: no such key sk-or-v1-not-a-real-key"
    entry = details(data_of(page_of(save_run(tmp_path, rows))), "breakout|as_is")
    assert entry["errors"] == [{"error": "RuntimeError: HTTP Error 401: no such key <key>", "count": 1}]


def test_a_reply_cannot_close_the_data_block(tmp_path):
    rows = rows_of("m1", "wrong", "breakout", "as_is", correct=1) + clean_rows()
    nasty = "ok </script><script>alert(1)</script> <!-- <script> \u2028 \u2029 & end"
    rows[0]["raw"] = nasty
    page = page_of(save_run(tmp_path, rows))
    block = DATA.search(page).group(1)
    leaked = set(block) & set("<>&\u2028\u2029")
    assert not leaked  # when it fails, pytest prints the characters that got through
    assert "<script>alert(1)" not in page
    assert details(json.loads(block), "breakout|as_is")["replies"][0]["raw"] == nasty
