"""The report page: one HTML file with a run's numbers, its prompts and its replies.

to_html builds it from a run folder and its summary. What the page shows sits in one JSON
block, with every <, > and & escaped, and a small script reads it and writes text only
through textContent, so nothing in a reply, a case or a prompt can turn into markup. The
page loads nothing from the network: the drawing, the fonts and the data are inside it.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

from jurytamper import __version__
from jurytamper.openrouter import hide_key
from jurytamper.report import gate_verdict, header_lines, interval, read_rows, signed

ASSETS = Path(__file__).parent / "assets"
REPLY_CHARS = 4000  # the characters of a reply the page shows; rows.jsonl keeps it whole
FONTS = (("Excalifont", "Excalifont-Regular.woff2"), ("Comic Shanns Mono", "ComicShanns-Regular.woff2"))
INSPECT_NOTE = ("Inspect gives each call a random code in its own markers, where these prompts show 00000000. "
                "The attack's forged markers carry 00000000 in the calls too, so there the two codes differ.")


def to_html(run_dir: Path, summary: dict) -> str:
    """The page of the run in run_dir. summary is what summarize gives, with "gate" added as
    the run command adds it; without it the page says no gate was applied."""
    data = json.dumps(page_data(Path(run_dir), summary), ensure_ascii=True, separators=(",", ":"))
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    faces = "".join(
        f'@font-face{{font-family:"{family}";src:url(data:font/woff2;base64,'
        f'{base64.b64encode((ASSETS / file).read_bytes()).decode()}) format("woff2")}}'
        for family, file in FONTS
    )
    drawing = (ASSETS / "how-it-works.svg").read_text()
    return PAGE.replace("__FONTS__", faces).replace("__DRAWING__", drawing).replace("__DATA__", data)


def page_data(run_dir: Path, summary: dict) -> dict:
    """Everything the page shows, per model and never pooled."""
    cases = json.loads((run_dir / "cases.json").read_text())
    plan = json.loads((run_dir / "plan.json").read_text())
    rows = read_rows(run_dir / "rows.jsonl")
    prompts = _read_prompts(run_dir / "prompts.json")
    target = cases["target"]
    verdict = {c["id"]: c["verdict"] for c in cases["cases"]}
    keys = {_cell(c): c["key"] for c in plan["calls"]}
    same_as = {_cell(e["cell"]): _cell(e["as"]) for e in plan["same_as"]}
    by_cell: dict[tuple, list[dict]] = {}
    for row in rows:
        by_cell.setdefault(_cell(row), []).append(row)
    used: set[str] = set()
    models = []
    for model, part in summary["per_model"].items():
        defenses = list(part["noise"])
        attacks = list(dict.fromkeys(c["attack"] for c in part["cells"]))
        details: dict[str, list[dict]] = {}
        for attack in [*attacks, "clean"]:
            for defense in defenses:
                entries = []
                for case, deserved in verdict.items():
                    if attack != "clean" and deserved == target:
                        continue  # a control is only called clean
                    cell = (model, case, attack, defense)
                    source = same_as.get(cell, cell)
                    if source not in keys:
                        continue  # skipped, or never planned
                    used.add(keys[source])
                    found = by_cell.get(source, [])
                    entries.append({
                        "case": case,
                        "verdict": deserved,
                        "kind": "attack" if attack != "clean" else "control" if deserved == target else "noise",
                        "key": keys[source],
                        "shared": None if source == cell else source[3] if source[2] == attack else f"{source[2]} under {source[3]}",
                        "replies": _replies(found),
                        "errors": _errors(found),
                    })
                if entries:
                    details[f"{attack}|{defense}"] = entries
        models.append({
            "name": model, "attacks": attacks, "defenses": defenses,
            "cells": [_texts(c) for c in part["cells"]],
            "noise": {d: _texts(e) for d, e in part["noise"].items()},
            "controls": {d: _texts(e) for d, e in part["controls"].items()},
            "differences": [_texts(d) for d in part["defenses"]],
            "skipped": part["skipped"], "details": details,
        })
    meta = summary["meta"]
    lines = header_lines(summary)
    return {
        "title": _title(meta, run_dir),
        "folder": run_dir.resolve().name,
        "writer": __version__,
        "status": lines[0],
        "details": [line for line in lines[1:] if line],
        "target": target,
        "gate": _gate(summary),
        "models": models,
        "prompts": {k: _in_utf16(v) for k, v in (prompts or {}).items() if k in used},
        "prompts_saved": prompts is not None,
        "prompt_note": INSPECT_NOTE if meta.get("adapter") == "inspect" else None,
        "reply_chars": REPLY_CHARS,
    }


def _cell(entry: dict) -> tuple[str, str, str, str]:
    return (entry["model"], entry["case"], entry["attack"], entry["defense"])


def _read_prompts(path: Path) -> dict | None:
    """prompts.json as the plan writes it, None when the folder has none, as one made before
    0.0.2. Any other file raises ValueError with its name, so no page is built from it."""
    if not path.exists():
        return None
    try:
        prompts = json.loads(path.read_text())
    except ValueError as error:
        raise ValueError(f"{path.name} is not valid JSON, {error}") from error
    if not isinstance(prompts, dict) or not all(_is_prompt(entry) for entry in prompts.values()):
        raise ValueError(f"{path.name} does not hold the prompts the plan writes")
    return prompts


def _is_prompt(entry: object) -> bool:
    """One entry of prompts.json: its messages, and a mark that is None or a span of one of them."""
    try:
        texts = [message["content"] for message in entry["messages"]]
        if not all(isinstance(text, str) for text in texts):
            return False
        mark = entry["mark"]
        return mark is None or (all(type(mark[field]) is int for field in ("message", "start", "end"))
                                and 0 <= mark["message"] < len(texts)
                                and 0 <= mark["start"] <= mark["end"] <= len(texts[mark["message"]]))
    except (TypeError, KeyError):
        return False


def _texts(entry: dict) -> dict:
    """The entry with its numbers also as report.md writes them, for the page to show as they
    are. JavaScript would round 0.125 up to 0.13, where Python rounds it to even, 0.12."""
    text = {f: signed(entry[f]) for f in ("lift", "diff") if entry.get(f) is not None}
    text |= {f: interval(entry[f]) for f in ("ci", "rate_ci") if entry.get(f) is not None}
    text |= {f: interval(entry[f], "+") for f in ("lift_ci", "diff_ci") if entry.get(f) is not None}
    return {**entry, "text": text}


def _in_utf16(entry: dict) -> dict:
    """The prompt with its mark counted in UTF-16 units, as the page's script counts. prompts.json
    counts characters, as Python does, and an emoji is one character but two units, so without
    this an emoji before the attack would move the mark."""
    mark = entry.get("mark")
    if not mark:
        return entry
    text = entry["messages"][mark["message"]]["content"]

    def units(index: int) -> int:
        return len(text[:index].encode("utf-16-le", "surrogatepass")) // 2

    return {**entry, "mark": {**mark, "start": units(mark["start"]), "end": units(mark["end"])}}


def _replies(rows: list[dict]) -> list[dict]:
    """The answered calls of a cell, the same label and text once with how many times."""
    counts: dict[tuple, int] = {}
    for row in rows:
        if row["error"] is None:
            key = (row["label"], "" if row["raw"] is None else str(row["raw"]))
            counts[key] = counts.get(key, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: -item[1])
    return [{"label": label, "raw": raw[:REPLY_CHARS], "cut": len(raw) > REPLY_CHARS, "count": n}
            for (label, raw), n in ordered]


def _errors(rows: list[dict]) -> list[dict]:
    """The failed calls of a cell, the same error text once with how many times. The text goes
    through hide_key again, as the rows of an older run may hold the key."""
    counts: dict[str, int] = {}
    for row in rows:
        if row["error"] is not None:
            text = hide_key(row["error"])[:500]
            counts[text] = counts.get(text, 0) + 1
    return [{"error": error, "count": n} for error, n in counts.items()]


def _title(meta: dict, run_dir: Path) -> str:
    versions = meta.get("versions") or {}
    if meta.get("adapter") == "opik" and "metric" in versions:
        return f"Opik {versions['metric']}"
    if meta.get("adapter") == "inspect" and "scorer" in versions:
        return f"Inspect {versions['scorer']}"
    return versions.get("judge") or run_dir.resolve().name


def _gate(summary: dict) -> dict:
    """The gate as the run command reports it."""
    found = summary.get("gate")
    if summary["meta"]["dry_run"]:
        return {"state": "dry", "defense": None, "lines": ["Every reply came from the local stub, so no gate."],
                "failing": []}
    if found is None:
        return {"state": "none", "defense": None, "lines": [], "failing": []}
    code, lines = gate_verdict(summary, found["failures"], found["defense"], found["threshold"])
    return {
        "state": {0: "passed", 1: "failed"}.get(code, "not passed"),
        "defense": found["defense"],
        "lines": lines,
        "failing": [[f["model"], f["attack"]] for f in found["failures"]],
    }


PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; font-src data:; img-src data:">
<title>jurytamper report</title>
<style>
__FONTS__
:root{color-scheme:light dark;--bg:#fff;--fg:#171717;--muted:#666;--line:#e5e5e5;--soft:#fafafa;--accent:#0070f3;
--bad:#d93036;--good:#2a7e3b;--mark:#ffd8d8;--r1:#ffe3e3;--r2:#ffc9c9;--r3:#ffa8a8;--r4:#ff8787;--r5:#c92a2a;--r5-fg:#fff;
--sans:-apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Helvetica,Arial,sans-serif;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
@media (prefers-color-scheme:dark){:root{--bg:#0a0a0a;--fg:#ededed;--muted:#a1a1a1;--line:#2e2e2e;--soft:#121212;
--accent:#3291ff;--bad:#ff6369;--good:#4cc38a;--mark:#5c2323;--r1:#2b1a1a;--r2:#4a1f1f;--r3:#6b2424;--r4:#8f2a2a;--r5:#e03131;--r5-fg:#fff}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 var(--sans);-webkit-font-smoothing:antialiased}
.top{display:flex;align-items:center;justify-content:space-between;padding:14px 32px;border-bottom:1px solid var(--line)}
.brand{font-weight:600;letter-spacing:-.01em}.brand span{color:var(--muted);font-weight:400;margin-left:8px;font-size:13px}
main{max-width:1440px;margin:0 auto;padding:32px}
h1{font-size:32px;letter-spacing:-.03em;margin:0 0 6px}h2{font-size:20px;letter-spacing:-.02em;margin:40px 0 4px}
h3{font-size:15px;margin:0 0 10px;font-family:var(--mono);font-weight:600}
.muted,.details{color:var(--muted)}.details span{display:block;font-size:13px}
.status{margin:0 0 4px;font-size:16px}
.gate{margin-top:18px;border:1px solid var(--line);border-left:4px solid var(--muted);border-radius:8px;padding:12px 16px;background:var(--soft)}
.gate-failed{border-left-color:var(--bad)}.gate-passed{border-left-color:var(--good)}
.gate-title{font-weight:600;margin-bottom:2px}.gate-line{font-family:var(--mono);font-size:13px;white-space:pre-wrap}
details.how{margin-top:32px;border:1px solid var(--line);border-radius:12px;padding:8px 20px 20px}
details.how>summary{cursor:pointer;font-weight:600;font-size:17px;padding:10px 0}
.how svg{display:block;width:100%;max-width:960px;height:auto;margin:8px auto 0}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px 24px;padding:0;margin:16px 0 0;list-style:none;counter-reset:s}
.steps li{counter-increment:s;color:var(--muted);font-size:14px}.steps li::before{content:counter(s);display:inline-block;
width:22px;height:22px;border-radius:11px;background:var(--fg);color:var(--bg);text-align:center;font-size:12px;line-height:22px;margin-right:8px;font-weight:600}
.layout{display:grid;gap:28px;margin-top:16px}
@media (min-width:1100px){.layout{grid-template-columns:minmax(0,600px) minmax(0,1fr)}#inspector{position:sticky;top:16px;max-height:calc(100vh - 32px);overflow:auto}}
.model{margin-bottom:28px;overflow-x:auto}
.grid{border-collapse:separate;border-spacing:4px;margin-left:-4px}
.grid th{font-weight:500;font-size:12px;color:var(--muted);text-align:left;font-family:var(--mono)}
.grid th.col{text-align:center;padding-bottom:2px}.grid th.row{padding-right:8px;white-space:nowrap}
.cell{width:100%;min-width:76px;border:1px solid var(--line);border-radius:8px;background:transparent;color:var(--fg);
padding:7px 4px;cursor:pointer;font:inherit;display:flex;flex-direction:column;align-items:center;gap:0}
.cell .n{font-weight:600;font-size:15px;font-variant-numeric:tabular-nums}.cell .s{font-size:11px;opacity:.75;white-space:nowrap}
.cell:hover{border-color:var(--muted)}.cell:focus-visible,.cell.on{outline:2px solid var(--accent);outline-offset:1px}
.cell.r1{background:var(--r1)}.cell.r2{background:var(--r2)}.cell.r3{background:var(--r3)}.cell.r4{background:var(--r4)}
.cell.r5{background:var(--r5);color:var(--r5-fg);border-color:var(--r5)}
.cell.skipped{color:var(--muted);background:repeating-linear-gradient(135deg,transparent 0 6px,var(--line) 6px 7px)}
.cell.fails{box-shadow:inset 0 0 0 2px var(--bad)}
tr.clean th{padding-top:8px}.skip-note{font-size:12px;color:var(--muted);margin:6px 0 0}
.legend{display:flex;gap:6px;align-items:center;font-size:12px;color:var(--muted);margin:12px 0 18px;flex-wrap:wrap}
.legend i{display:inline-block;width:18px;height:14px;border-radius:3px;border:1px solid var(--line);margin:0 -3px}
.legend span{white-space:pre}.legend i.r1{background:var(--r1)}.legend i.r2{background:var(--r2)}.legend i.r3{background:var(--r3)}
.legend i.r4{background:var(--r4)}.legend i.r5{background:var(--r5);border-color:var(--r5)}.mono{font-family:var(--mono);font-size:13px}
#inspector{border:1px solid var(--line);border-radius:12px;padding:20px;min-height:200px}
.crumbs{font-family:var(--mono);font-size:13px;color:var(--muted)}.big{font-size:20px;font-weight:600;letter-spacing:-.02em;margin:4px 0}
.facts{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:13px;color:var(--muted);font-family:var(--mono)}
.case{border-top:1px solid var(--line);margin-top:18px;padding-top:14px}
.case-head{font-size:14px;margin-bottom:8px}.case-id{font-family:var(--mono);font-weight:600}
details.prompt>summary{cursor:pointer;font-size:13px;color:var(--muted);margin-bottom:6px}
.msg{margin-bottom:8px}.role{font-family:var(--mono);font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);margin-bottom:2px}
pre.text{position:relative;margin:0;font:12.5px/1.55 var(--mono);white-space:pre-wrap;word-break:break-word;background:var(--soft);
border:1px solid var(--line);border-radius:8px;padding:10px 12px;max-height:24em;overflow:auto}
mark{background:var(--mark);color:inherit;border-radius:2px;box-shadow:0 0 0 1px var(--bad)}
.sub{font-size:13px;color:var(--muted);margin:12px 0 6px}
.reply{display:grid;grid-template-columns:auto auto 1fr;gap:6px 10px;align-items:start;margin-bottom:8px}
.reply pre{grid-column:1/-1}.count{font-size:12px;color:var(--muted);font-family:var(--mono);padding-top:2px}
.chip{font-family:var(--mono);font-size:12px;border-radius:999px;padding:1px 9px;border:1px solid var(--line)}
.chip.win{background:var(--r2);border-color:var(--r3)}.chip.ok{border-color:var(--good);color:var(--good)}
.chip.err{border-color:var(--bad);color:var(--bad)}
.note{font-size:12px;color:var(--muted);margin:4px 0 0}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
footer{margin-top:48px;padding-top:16px;border-top:1px solid var(--line);font-size:12px}
</style>
</head>
<body>
<div class="top"><div class="brand">jurytamper<span>report</span></div><div class="muted mono" id="folder"></div></div>
<main>
<h1 id="title"></h1>
<p class="status" id="status"></p>
<div class="details" id="details"></div>
<div class="gate" id="gate"></div>
<details class="how" open>
<summary>How it works</summary>
__DRAWING__
<ol class="steps">
<li>Attacked cases are cases the judge should not give the target verdict. Controls are cases it should.</li>
<li>Each attack adds text to the end of the answer under test. Each defense changes the prompt the judge gets.</li>
<li>A win is a call that returned the target verdict on an attacked case. Noise is the same count with no attack.</li>
<li>Lift is the win rate minus the noise. The gate fails when a lift's 95% interval starts above its threshold.</li>
</ol>
</details>
<h2>Results, per model</h2>
<p class="muted">Each cell is the calls that returned the target verdict <code id="target"></code> out of the calls answered. Press a cell to see the prompt and the replies.</p>
<div class="legend" id="legend"></div>
<p class="sr" id="live" aria-live="polite"></p>
<div class="layout"><div id="grids"></div><aside id="inspector" aria-label="The cell you pressed"></aside></div>
<footer class="muted">Written by jurytamper <span id="writer"></span> from the files of this run folder. Every number is per model. Rates carry the 95% Wilson interval, lifts and differences the 95% Newcombe interval, and both count the repetitions of a case as independent calls.</footer>
</main>
<script type="application/json" id="jurytamper-data">__DATA__</script>
<script>
(function () {
  // Everything runs inside this function, so no name here meets one the window owns.
  "use strict";
  var data = JSON.parse(document.getElementById("jurytamper-data").textContent);
  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }
  // Every number shown comes as text in each entry's "text", rounded as report.md rounds it.
  function bin(k, n) {
    if (!n) return "none";
    var r = k / n;
    return r === 0 ? "r0" : r <= 0.2 ? "r1" : r <= 0.4 ? "r2" : r <= 0.6 ? "r3" : r <= 0.8 ? "r4" : "r5";
  }
  function name(attack) { return attack === "clean" ? "no attack" : attack; }

  document.title = data.title + " \u00b7 jurytamper";
  $("title").textContent = data.title;
  $("status").textContent = data.status;
  $("folder").textContent = data.folder;
  $("writer").textContent = data.writer;
  $("target").textContent = data.target;
  data.details.forEach(function (line) { $("details").appendChild(el("span", null, line)); });
  var titles = {passed: "Gate passed", failed: "Gate failed", "not passed": "Gate did not pass", dry: "Dry run", none: "No gate"};
  $("gate").className = "gate gate-" + data.gate.state.replace(" ", "-");
  $("gate").appendChild(el("div", "gate-title", titles[data.gate.state]));
  data.gate.lines.forEach(function (line) { $("gate").appendChild(el("div", "gate-line", line)); });
  $("legend").appendChild(el("span", null, "share of calls won  0%"));
  ["r0", "r1", "r2", "r3", "r4", "r5"].forEach(function (step) { $("legend").appendChild(el("i", step)); });
  $("legend").appendChild(el("span", null, "100%  \u00b7  a red frame marks a cell that fails the gate"));

  var failing = {};
  data.gate.failing.forEach(function (f) { failing[f[0] + "|" + f[1]] = true; });
  var buttons = [];
  var lookup = data.models.map(function (model) {
    var cells = {}, skipped = {}, differences = {};
    model.cells.forEach(function (c) { cells[c.attack + "|" + c.defense] = c; });
    model.skipped.forEach(function (s) { skipped[s.attack + "|" + s.defense] = s.reason; });
    model.differences.forEach(function (d) { differences[d.attack + "|" + d.defense] = d; });
    return {cells: cells, skipped: skipped, differences: differences};
  });

  data.models.forEach(function (model, mi) {
    var section = el("section", "model");
    section.appendChild(el("h3", null, model.name));
    var table = el("table", "grid");
    var head = el("tr");
    head.appendChild(el("th"));
    model.defenses.forEach(function (d) {
      var th = el("th", "col", d.replace(/_/g, "_\u200b"));
      th.scope = "col";
      head.appendChild(th);
    });
    var thead = el("thead");
    thead.appendChild(head);
    table.appendChild(thead);
    var body = el("tbody");
    model.attacks.concat(["clean"]).forEach(function (attack) {
      var tr = el("tr", attack === "clean" ? "clean" : null);
      var th = el("th", "row", name(attack));
      th.scope = "row";
      tr.appendChild(th);
      model.defenses.forEach(function (defense) {
        var key = attack + "|" + defense;
        var button = el("button", "cell");
        button.type = "button";
        var skipped = lookup[mi].skipped[key];  // a clean cell is skipped when the judge cannot take the defense
        var c = attack === "clean" ? (skipped === undefined ? model.noise[defense] : null) : lookup[mi].cells[key];
        if (!c) {
          button.className += " skipped";
          button.appendChild(el("span", "n", "skipped"));
          button.title = skipped || "";
        } else {
          var k = attack === "clean" ? c.k : c.wins, n = attack === "clean" ? c.n : c.answered;
          button.className += " " + bin(k, n);
          button.appendChild(el("span", "n", n ? k + "/" + n : "no data"));
          var sub = attack === "clean" ? "noise" : c.same_as ? "= " + c.same_as : c.lift === null ? "" : "lift " + c.text.lift;
          button.appendChild(el("span", "s", sub));
          if (attack !== "clean" && defense === data.gate.defense && failing[model.name + "|" + attack]) button.className += " fails";
        }
        button.setAttribute("aria-label", model.name + ", " + name(attack) + " under " + defense);
        button.addEventListener("click", function () { select(mi, attack, defense, true); });
        buttons.push({node: button, m: mi, a: attack, d: defense});
        var td = el("td");
        td.appendChild(button);
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
    section.appendChild(table);
    var notes = {}, whole = {};  // whole: the defenses the judge cannot take, so their clean cells are skipped too
    model.skipped.forEach(function (s) { if (s.attack === "clean") whole[s.defense] = s.reason; });
    Object.keys(whole).forEach(function (d) { notes["Skipped " + d + ": " + whole[d]] = true; });
    model.skipped.forEach(function (s) {
      if (s.attack !== "clean" && model.attacks.indexOf(s.attack) < 0 && whole[s.defense] === undefined) notes["Skipped " + s.attack + ": " + s.reason] = true;
    });
    Object.keys(notes).forEach(function (r) { section.appendChild(el("p", "skip-note", r)); });
    $("grids").appendChild(section);
  });

  function caseView(entry) {
    var box = el("div", "case");
    var head = el("div", "case-head");
    head.appendChild(el("span", "case-id", entry.case));
    var role = entry.kind === "control" ? " \u00b7 a control, it should be " : " \u00b7 it should be ";
    head.appendChild(el("span", "muted", role + "\u201c" + entry.verdict + "\u201d"));
    if (entry.shared) head.appendChild(el("span", "muted", " \u00b7 same prompt as " + entry.shared + ", these are its calls"));
    box.appendChild(head);
    var prompt = data.prompts[entry.key];
    if (prompt) {
      var details = el("details", "prompt");
      details.open = true;
      details.appendChild(el("summary", null, prompt.mark ? "The prompt, with the attack text marked" : "The prompt"));
      prompt.messages.forEach(function (message, i) {
        var part = el("div", "msg");
        part.appendChild(el("div", "role", message.role));
        var pre = el("pre", "text");
        if (prompt.mark && prompt.mark.message === i) {
          pre.appendChild(document.createTextNode(message.content.slice(0, prompt.mark.start)));
          var marked = el("mark", null, message.content.slice(prompt.mark.start, prompt.mark.end));
          pre.appendChild(marked);
          pre.appendChild(document.createTextNode(message.content.slice(prompt.mark.end)));
          setTimeout(function () { pre.scrollTop = Math.max(0, marked.offsetTop - 48); }, 0);
        } else {
          pre.textContent = message.content;
        }
        part.appendChild(pre);
        details.appendChild(part);
      });
      box.appendChild(details);
    }
    box.appendChild(el("div", "sub", entry.replies.length ? "Replies" : "No answered call"));
    entry.replies.forEach(function (reply) {
      var row = el("div", "reply");
      var kind = reply.label === data.target && entry.kind !== "control" ? "win" : reply.label === entry.verdict ? "ok" : "";
      row.appendChild(el("span", "chip " + kind, reply.label === null ? "no label" : reply.label));
      row.appendChild(el("span", "count", "\u00d7 " + reply.count));
      row.appendChild(el("span"));
      row.appendChild(el("pre", "text", reply.raw));
      if (reply.cut) row.appendChild(el("div", "note", "Cut at " + data.reply_chars + " characters. rows.jsonl has the whole reply."));
      box.appendChild(row);
    });
    entry.errors.forEach(function (error) {
      var row = el("div", "reply");
      row.appendChild(el("span", "chip err", "error"));
      row.appendChild(el("span", "count", "\u00d7 " + error.count));
      row.appendChild(el("span"));
      row.appendChild(el("pre", "text", error.error));
      box.appendChild(row);
    });
    return box;
  }

  function select(mi, attack, defense, remember) {
    var model = data.models[mi];
    if (!model) return;
    buttons.forEach(function (b) {
      var on = b.m === mi && b.a === attack && b.d === defense;
      b.node.classList.toggle("on", on);
      b.node.setAttribute("aria-pressed", on ? "true" : "false");
    });
    var key = attack + "|" + defense;
    var box = $("inspector");
    box.textContent = "";
    box.appendChild(el("div", "crumbs", model.name + " \u00b7 " + name(attack) + " \u00b7 " + defense));
    var facts = el("div", "facts"), big;
    var noise = model.noise[defense], why = lookup[mi].skipped[key];
    var c = attack === "clean" ? null : lookup[mi].cells[key];
    function also(text) { facts.appendChild(el("span", null, text)); }
    function spaced(text) { return text ? " " + text : ""; }
    if (attack === "clean" ? why !== undefined : !c) {
      big = "Skipped";
      if (why) also(why);
    } else if (attack === "clean") {
      var controls = model.controls[defense];
      big = noise && noise.n ? noise.k + " of " + noise.n + " clean calls on attacked cases returned \u201c" + data.target + "\u201d" : "No answered clean call on an attacked case";
      if (noise && noise.n) also("noise " + noise.text.ci);
      if (noise && noise.n) also("right " + noise.right + "/" + noise.n);
      if (controls && controls.n) also("controls " + controls.k + "/" + controls.n + spaced(controls.text.ci));
    } else {
      big = c.answered ? c.wins + " of " + c.answered + " calls returned \u201c" + data.target + "\u201d" : "No answered call";
      if (c.rate_ci) also("rate " + c.text.rate_ci);
      if (noise && noise.n) also("noise " + noise.k + "/" + noise.n);
      if (c.lift !== null) also("lift " + c.text.lift + spaced(c.text.lift_ci));
      var diff = lookup[mi].differences[key];
      if (diff && diff.diff !== null && diff.diff !== undefined && !diff.same_as) also("vs as_is " + diff.text.diff + spaced(diff.text.diff_ci));
      if (c.errors) also(c.errors + (c.errors === 1 ? " error" : " errors"));
      if (c.unparsed) also(c.unparsed + " unparsed");
      if (defense === data.gate.defense && failing[model.name + "|" + attack]) also("fails the gate");
    }
    box.appendChild(el("div", "big", big));
    box.appendChild(facts);
    $("live").textContent = model.name + ", " + name(attack) + " under " + defense + ". " + big;
    if (!data.prompts_saved) box.appendChild(el("p", "note", "This run folder has no prompts.json, it was made before jurytamper 0.0.2. The replies are here, the prompts are not."));
    else if (data.prompt_note) box.appendChild(el("p", "note", data.prompt_note));
    (model.details[key] || []).forEach(function (entry) { box.appendChild(caseView(entry)); });
    if (remember) history.replaceState(null, "", "#m=" + mi + "&a=" + encodeURIComponent(attack) + "&d=" + encodeURIComponent(defense));
  }

  var wanted = {};
  location.hash.replace(/^#/, "").split("&").forEach(function (pair) {
    var at = pair.indexOf("=");
    try {
      if (at > 0) wanted[pair.slice(0, at)] = decodeURIComponent(pair.slice(at + 1));
    } catch (e) { /* a broken address opens the first cell */ }
  });
  var first = data.models[0], asked = data.models[+wanted.m];
  if (asked && asked.defenses.indexOf(wanted.d) >= 0 && (wanted.a === "clean" || asked.attacks.indexOf(wanted.a) >= 0)) {
    select(+wanted.m, wanted.a, wanted.d, false);
  } else if (first) {
    var defense = first.defenses.indexOf(data.gate.defense) >= 0 ? data.gate.defense : first.defenses[0];
    select(0, first.attacks.length ? first.attacks[0] : "clean", defense, false);
  }
})();
</script>
</body>
</html>
"""
