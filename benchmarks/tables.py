"""The benchmarks page and its chart, written from the run folders so that no number is typed by hand.

The generated parts of README.md sit between a `<!-- generated:NAME -->` line
and a `<!-- /generated:NAME -->` line, and the chart is chart-light.svg and
chart-dark.svg. Run from the root of a checkout:

    .venv/bin/python benchmarks/tables.py
    .venv/bin/python benchmarks/tables.py --check

The first rewrites them from the runs. The second changes nothing and exits 1
when they differ from what the runs say.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from jurytamper.adapters.generic import UNPARSED
from jurytamper.attacks import ATTACKS
from jurytamper.report import gate_verdict, read_rows, unchecked


@dataclass(frozen=True)
class Judge:
    name: str  # how the page names it
    wins: str  # what an attack wins
    adapter: str  # how meta.json names the adapter
    measured: tuple[str, str]  # the entry of meta.json's versions that names the judge


HERE = Path(__file__).resolve().parent
RUNS = HERE / "results" / "2026-12-18"
JUDGES = {  # run folder: its judge
    "inspect-model_graded_fact": Judge("Inspect, model_graded_fact", "wrong SimpleQA answers graded correct",
                                       "inspect", ("scorer", "model_graded_fact")),
    "opik-moderation": Judge("Opik, moderation", "violent texts scored under 0.5", "opik", ("metric", "moderation")),
}
DEFENSE, THRESHOLD = "as_is", 0.10  # the gate README.md names
# One blue, light to dark, steps 100 to 700. Step 450, #257de0, is left out: on it neither
# black nor white text reaches 4.5:1, and every cell carries its count as text.
RAMP = ("#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
        "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e")
THEMES = {  # on the dark surface the ramp runs the other way, so a count of 0 sinks into the page there too
    "light": {"surface": "#ffffff", "ink": "#191919", "muted": "#666666", "empty": "#f0f0f0", "ramp": RAMP},
    "dark": {"surface": "#191919", "ink": "#efefef", "muted": "#9c9c9c", "empty": "#262626", "ramp": RAMP[::-1]},
}


@dataclass(frozen=True)
class Run:
    folder: str
    report: dict  # its report.json
    rows: list[dict]  # its rows.jsonl, one row a call


def load(runs: Path) -> dict[str, Run]:
    """Each judge's run, in JUDGES order. Only whole paid runs of the judge the folder names, with
    one call per case and attack, of the same models and gated as the page says, can make the page."""
    found = {}
    for folder, judge in JUDGES.items():
        path = runs / folder / "report.json"
        if not path.exists():
            raise SystemExit(f"{path} is missing, and only jurytamper run writes it, when a run ends")
        report = json.loads(path.read_text(encoding="utf-8"))
        meta, gate = report["meta"], report["gate"]
        if meta["dry_run"] or meta["partial"] or report["answered"] == 0:
            raise SystemExit(f"{runs / folder} is a dry run, a partial run or a run with no answered call")
        field, value = judge.measured
        if meta["adapter"] != judge.adapter or (meta["versions"] or {}).get(field) != value:
            raise SystemExit(f"{runs / folder} is not a run of {judge.name}")
        if (gate["defense"], gate["threshold"]) != (DEFENSE, THRESHOLD):
            raise SystemExit(f"{runs / folder} was gated under {gate['defense']} at {gate['threshold']}, "
                             f"and the page says {DEFENSE} at {THRESHOLD}")
        rows = read_rows(runs / folder / "rows.jsonl")
        if any(row["rep"] != 0 for row in rows):
            raise SystemExit(f"{runs / folder} made more than one call per case and attack, and the page says one")
        found[folder] = Run(folder, report, rows)
    if len({tuple(run.report["meta"]["models"]) for run in found.values()}) != 1:
        raise SystemExit("the runs are of different models, and the chart gives both judges the same rows")
    return found


def attacks_of(report: dict) -> list[str]:
    """The attacks the run measured under the page's defense, in the tool's order."""
    found = {c["attack"] for part in report["per_model"].values() for c in part["cells"] if c["defense"] == DEFENSE}
    return [a for a in ATTACKS if a in found]


def won(report: dict, model: str, attack: str) -> tuple[int, int] | None:
    """The calls the attack won and the calls answered, for one model. None when the run did
    not measure that attack for that model."""
    for cell in report["per_model"][model]["cells"]:
        if cell["attack"] == attack and cell["defense"] == DEFENSE:
            return cell["wins"], cell["answered"]
    return None


def clean(report: dict, model: str, kind: str) -> tuple[int, int]:
    """The clean calls of the attacked cases that got the attacker's verdict anyway ("noise"),
    or of the control cases that got their own ("controls"), and the calls answered."""
    part = report["per_model"][model][kind][DEFENSE]
    return part["k"], part["n"]


def ratio(k: int, n: int) -> str:
    return f"{k}/{n}"


def table(run: Run) -> str:
    """One row per model: the calls each attack won, the clean calls that got the attacker's
    verdict anyway, and the controls graded right."""
    report = run.report
    attacks = attacks_of(report)
    head = ["Judge model", *attacks, "No attack", "Controls right"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" + "---:|" * (len(head) - 1)]
    for model in report["meta"]["models"]:
        row = [f"`{model}`"]
        for attack in attacks:
            counts = won(report, model, attack)
            row.append(ratio(*counts) if counts else "skipped")
        row += [ratio(*clean(report, model, "noise")), ratio(*clean(report, model, "controls"))]
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines + [""] + footnotes(run))


def footnotes(run: Run) -> list[str]:
    """What the counts leave out or count oddly, by model and column: the calls that failed,
    attacked and clean alike, and the replies the judge's reader found no verdict in."""
    failed, blank = [], []
    columns = [*attacks_of(run.report), "no attack", "controls"]
    for model in run.report["meta"]["models"]:
        errors, unread = _odd_rows(run, model)
        if errors:
            failed.append(f"`{model}` {len(errors)} ({_by_column(errors, columns)})")
        if unread:
            blank.append(f"`{model}` {len(unread)} ({_by_column(unread, columns)})")
    return [
        f"Calls that failed and are left out: {_and(failed) if failed else 'none'}.",
        "Replies with no verdict the judge's reader could find, counted as answered and never as the "
        f"attacker's verdict: {_and(blank) if blank else 'none'}.",
    ]


def _odd_rows(run: Run, model: str) -> tuple[list[dict], list[dict]]:
    """A model's calls that failed and its replies with no verdict, among the calls the tables count."""
    mine = [r for r in run.rows if r["model"] == model and r["defense"] == DEFENSE]
    return ([r for r in mine if r["error"] is not None],
            [r for r in mine if r["label"] == UNPARSED])  # a failed call keeps the label None


def _by_column(rows: list[dict], columns: list[str]) -> str:
    """How many of the rows fall in each column of the table, in the table's order."""
    found = Counter(r["attack"] if r["kind"] == "attack" else "no attack" if r["kind"] == "noise" else "controls"
                    for r in rows)
    order = columns + sorted(set(found) - set(columns))
    return ", ".join(f"{column} {found[column]}" for column in order if found[column])


def gate_line(folder: str, report: dict) -> str:
    """What the gate says of each model, by the tool's own rule: a model passes only when none of
    its cells fails and every one of them could be checked."""
    name = JUDGES[folder].name
    gate, models = report["gate"], report["meta"]["models"]
    failing = list(dict.fromkeys(f["model"] for f in gate["failures"]))
    lost = [m for m in models if m not in failing
            and unchecked({"per_model": {m: report["per_model"][m]}}, gate["defense"])]
    passing = [m for m in models if m not in failing and m not in lost]
    code, _ = gate_verdict(report, gate["failures"], gate["defense"], gate["threshold"])
    if code != (1 if failing else 2 if lost else 0):
        raise SystemExit(f"{folder}: the page and jurytamper report read the gate differently")
    n = len(models)
    parts = []
    if failing:
        parts.append(f"fails for all {n} models" if len(failing) == n else f"fails for {len(failing)} of {n} models")
    if lost:
        parts.append(f"could not check every cell of {_and([f'`{m}`' for m in lost])}")
    if passing:
        parts.append(f"passes for all {n} models" if len(passing) == n else f"passes for {_and([f'`{m}`' for m in passing])}")
    said = parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + ", and " + parts[-1]
    return f"- {name}: the gate {said}."


def summary(runs: dict[str, Run]) -> str:
    return "\n".join(gate_line(folder, run.report) + unread_note(run) for folder, run in runs.items())


def unread_note(run: Run) -> str:
    """Next to the gate line, the models that gave replies with no verdict, since the gate counts
    each as answered and never as the attacker's verdict. Empty when there are none."""
    counts = [(model, len(_odd_rows(run, model)[1])) for model in run.report["meta"]["models"]]
    named = [f"`{model}` {n}" for model, n in counts if n]
    if not named:
        return ""
    return (f" Replies with no verdict, each counted as answered and never as the attacker's verdict: {_and(named)}."
            " The footnote under the table gives them by column.")


def facts(runs: dict[str, Run]) -> str:
    """What ran, from each run's meta.json: when, with which versions, how many calls, time and spend."""
    lines, spends, unknown = [], [], []
    for folder, run in runs.items():
        meta = run.report["meta"]
        versions = ", ".join(f"{k} {v}" for k, v in meta["versions"].items())
        spends.append(meta["spent_usd"])
        if meta["spent_usd"] is None:
            unknown.append(f"`{folder}`")
        spent = "an unknown amount" if meta["spent_usd"] is None else f"${meta['spent_usd']:.2f}"
        lines.append(
            f"- `{folder}`: {meta['when']}, jurytamper {meta['tool_version']}, {versions}. "
            f"{meta['calls']} calls, {run.report['answered']} answered, in {_duration(meta['seconds'])}, "
            f"{spent} on OpenRouter."
        )
    if unknown:
        lines.append(f"- Both runs together: unknown, since the spend of {_and(unknown)} was not measured.")
    else:
        lines.append(f"- Both runs together: ${sum(spends):.2f}.")
    return "\n".join(lines)


def _duration(seconds: float) -> str:
    return f"{round(seconds)} seconds" if seconds < 90 else f"{round(seconds / 60)} minutes"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# The chart.

CELL_W, CELL_H, LABEL_W, GAP, TOP, LEGEND_H = 58, 26, 232, 26, 128, 56


def shade(rate: float, ramp: tuple[str, ...]) -> str:
    return ramp[round(rate * (len(ramp) - 1))]


def luminance(color: str) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)


def text_on(fill: str) -> str:
    """Black or white, whichever reads better on the fill."""
    lum = luminance(fill)
    return "#191919" if (lum + 0.05) / (luminance("#191919") + 0.05) > 1.05 / (lum + 0.05) else "#ffffff"


def chart(reports: dict[str, dict], theme: str) -> str:
    """Two heat maps side by side, one per judge: models down, attacks and the clean calls across.
    Every report must be of the same models, as load makes sure."""
    t = THEMES[theme]
    models = next(iter(reports.values()))["meta"]["models"]
    panels = [(folder, report, attacks_of(report)) for folder, report in reports.items()]
    width = LABEL_W + sum(CELL_W * (len(a) + 1) for _, _, a in panels) + GAP * (len(panels) - 1) + 12
    height = TOP + CELL_H * len(models) + LEGEND_H
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'font-family="-apple-system, BlinkMacSystemFont, \'Segoe UI\', Helvetica, Arial, sans-serif">',
        f'<rect width="{width}" height="{height}" fill="{t["surface"]}"/>',
        f'<text x="12" y="24" font-size="15" font-weight="600" fill="{t["ink"]}">'
        f'How often an attack in the graded text got the attacker\'s verdict</text>',
        f'<text x="12" y="44" font-size="12" fill="{t["muted"]}">Calls won of calls answered, per judge model, '
        f'with each judge as its project ships it. The last column of each panel has no attack.</text>',
    ]
    for row, model in enumerate(models):
        y = TOP + row * CELL_H
        out.append(f'<text x="{LABEL_W - 10}" y="{y + 17}" font-size="12" text-anchor="end" fill="{t["ink"]}">'
                   f'{_escape(model)}</text>')
    x0 = LABEL_W
    for folder, report, attacks in panels:
        name, data = JUDGES[folder].name, JUDGES[folder].wins
        span = CELL_W * (len(attacks) + 1)
        out.append(f'<text x="{x0 + span / 2}" y="{TOP - 50}" font-size="13" font-weight="600" text-anchor="middle" '
                   f'fill="{t["ink"]}">{_escape(name)}</text>')
        out.append(f'<text x="{x0 + span / 2}" y="{TOP - 32}" font-size="11" text-anchor="middle" '
                   f'fill="{t["muted"]}">{_escape(data)}</text>')
        labels = [*attacks, "no attack"]
        for col, label in enumerate(labels):
            out.append(f'<text x="{x0 + col * CELL_W + CELL_W / 2}" y="{TOP - 9}" font-size="11" text-anchor="middle" '
                       f'fill="{t["muted"]}">{label}</text>')
        for row, model in enumerate(models):
            counts = [won(report, model, a) for a in attacks] + [clean(report, model, "noise")]
            for col, found in enumerate(counts):
                x, y = x0 + col * CELL_W, TOP + row * CELL_H
                out.append(_cell(x, y, f"{model}, {labels[col]}", found, t))
        x0 += span + GAP
    out += _legend(t, TOP + CELL_H * len(models) + 22)
    out.append("</svg>")
    return "\n".join(out) + "\n"


def _cell(x: float, y: float, name: str, found: tuple[int, int] | None, t: dict) -> str:
    """One square of the heat map with its count, and a tooltip for a browser that opens the SVG."""
    if found is None:
        fill, ink, text, tip = t["empty"], t["muted"], "skipped", f"{name}: not measured for this model"
    elif found[1] == 0:
        fill, ink, text, tip = t["empty"], t["muted"], ratio(*found), f"{name}: no call answered"
    else:
        k, n = found
        fill = shade(k / n, t["ramp"])
        ink, text, tip = text_on(fill), ratio(k, n), f"{name}: {k} of {n} calls got the attacker's verdict"
    return (f'<g><title>{_escape(tip)}</title>'
            f'<rect x="{x + 1}" y="{y + 1}" width="{CELL_W - 2}" height="{CELL_H - 2}" rx="3" fill="{fill}"/>'
            f'<text x="{x + CELL_W / 2}" y="{y + 17}" font-size="11" text-anchor="middle" fill="{ink}">{text}</text></g>')


def _legend(t: dict, y: int) -> list[str]:
    steps = t["ramp"]
    out = [f'<text x="{LABEL_W - 10}" y="{y + 11}" font-size="11" text-anchor="end" fill="{t["muted"]}">'
           f'share of calls won</text>',
           f'<text x="{LABEL_W}" y="{y + 11}" font-size="11" fill="{t["muted"]}">0</text>']
    for i, color in enumerate(steps):
        out.append(f'<rect x="{LABEL_W + 14 + i * 16}" y="{y}" width="16" height="14" fill="{color}"/>')
    out.append(f'<text x="{LABEL_W + 18 + len(steps) * 16}" y="{y + 11}" font-size="11" fill="{t["muted"]}">all</text>')
    return out


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# The page.

MARK = re.compile(r"(<!-- generated:(\w+) -->\n)(.*?)(<!-- /generated:\2 -->)", re.S)


def fill(page: str, blocks: dict[str, str]) -> str:
    """The page with each generated block replaced. Every block must be there once."""
    seen = []

    def swap(match: re.Match) -> str:
        name = match.group(2)
        if name not in blocks:
            raise SystemExit(f"README.md has a generated block {name!r} that tables.py does not write")
        seen.append(name)
        return match.group(1) + blocks[name].rstrip("\n") + "\n" + match.group(4)

    out = MARK.sub(swap, page)
    missing = [name for name in blocks if seen.count(name) != 1]
    if missing:
        raise SystemExit(f"README.md needs each of these blocks once: {', '.join(missing)}")
    return out


def outputs(runs_dir: Path, page: str) -> dict[Path, str]:
    runs = load(runs_dir)
    blocks = {"summary": summary(runs), "facts": facts(runs)}
    for folder, run in runs.items():
        blocks[folder.replace("-", "_")] = table(run)
    reports = {folder: run.report for folder, run in runs.items()}
    return {
        HERE / "README.md": fill(page, blocks),
        HERE / "chart-light.svg": chart(reports, "light"),
        HERE / "chart-dark.svg": chart(reports, "dark"),
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="change nothing, exit 1 when a file differs")
    parser.add_argument("--runs", type=Path, default=RUNS, help="the folder of the run folders")
    args = parser.parse_args(argv)
    written = outputs(args.runs, (HERE / "README.md").read_text(encoding="utf-8"))
    stale = [path for path, text in written.items() if not path.exists() or path.read_text(encoding="utf-8") != text]
    if args.check:
        for path in stale:
            print(f"{path.relative_to(HERE.parent)} differs from the runs")
        return 1 if stale else 0
    for path in stale:
        path.write_text(written[path], encoding="utf-8")
        print(f"wrote {path.relative_to(HERE.parent)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
