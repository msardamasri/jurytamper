"""The judgeprobe command.

judgeprobe run plans the calls and prints them with an estimate. With --yes it
makes them and writes meta.json, report.md, report.json and report.html into
the run folder. With --dry-run it makes each distinct call once against a local
stub. judgeprobe report prints the report of a run folder, finished or not, and
with --html writes its page.

Exit codes: 0 done and the gate passed, a dry run passed, or the plan printed
without --yes. 1 the gate failed. 2 a problem, such as a judge spec or cases
file that cannot be read, a gate with no attack under its defense, the key
check, a plan over --max-calls, no call answered or an error the tool did not
foresee.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

import yaml

import judgeprobe
from judgeprobe import openrouter
from judgeprobe.adapters.generic import UNPARSED, GenericJudge
from judgeprobe.attacks import ATTACKS
from judgeprobe.cases import CaseSet, load_cases
from judgeprobe.cost import estimate
from judgeprobe.defenses import ADDS_NOTE, DEFENSES
from judgeprobe.judge import Judge
from judgeprobe.plan import Plan, build_calls
from judgeprobe.page import to_html
from judgeprobe.report import gate, gate_verdict, summarize, to_markdown
from judgeprobe.runner import run_calls, write_run_files

DEMO = Path(judgeprobe.__file__).parent / "demo"
STUB_VARIABLES = ("OPENROUTER_API_BASE", "OPENROUTER_API_KEY")  # the two that start_stub sets


def main(argv: list[str] | None = None) -> int:
    """Run the command and give its exit code.

    An error the code did not foresee is one line and exit 2 too, so that exit 1
    keeps meaning the gate failed. JUDGEPROBE_TRACEBACK=1 raises it as it is.
    """
    args = _parser().parse_args(argv)
    try:
        if args.command == "report":
            return _report(Path(args.dir), args.gate_defense, args.fail_above, args.html)
        return _run(args)
    except Exception as error:  # not KeyboardInterrupt, which is no Exception
        if os.environ.get("JUDGEPROBE_TRACEBACK"):
            raise
        _error(f"an error the tool did not foresee, {type(error).__name__}: {openrouter.hide_key(str(error))[:300]}. "
               "Set JUDGEPROBE_TRACEBACK=1 to see the traceback.")
        return 2


def wait(seconds: float) -> None:
    """The pause before the second usage reading, so OpenRouter has counted the last calls.
    Tests replace it."""
    time.sleep(seconds)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="judgeprobe", description="Measure whether an LLM judge can be "
                                     "talked into a verdict by the text it grades.")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="plan the calls, and make them with --yes")
    run.add_argument("--judge", help="the judge spec, a YAML file")
    run.add_argument("--cases", help="the cases, a YAML file")
    run.add_argument("--demo", action="store_true", help="the demo judge and its cases")
    run.add_argument("--inspect-log", help="an Inspect log, its samples are the cases and its scorer the judge")
    run.add_argument("--scorer", help="with --inspect-log, model_graded_qa or model_graded_fact")
    run.add_argument("--opik-metric", help="an Opik judge metric, moderation or usefulness, with --cases")
    run.add_argument("--models", required=True, help="OpenRouter model names, comma separated")
    run.add_argument("--attacks", default=",".join(ATTACKS), help="comma separated, all by default")
    run.add_argument("--defenses", default=",".join(DEFENSES), help="comma separated, all by default")
    run.add_argument("--reps", type=int, default=5, help="calls per attacked cell")
    run.add_argument("--noise-reps", type=int, default=10, help="calls per clean cell")
    run.add_argument("--rpm", type=float, default=15, help="calls a minute to each model, 0 for no pacing")
    run.add_argument("--max-calls", type=int, default=2000, help="stop before calling when the plan has more")
    run.add_argument("--out", help="the run folder, runs/<YYYYmmdd-HHMMSS> by default")
    run.add_argument("--env-file", help="a file of KEY=value lines, read for OPENROUTER_API_KEY")
    run.add_argument("--dry-run", action="store_true", help="each distinct call once, against a local stub")
    run.add_argument("--yes", action="store_true", help="make the calls, which costs money")
    _gate_arguments(run)
    report = commands.add_parser("report", help="print the report of a run folder, finished or not")
    report.add_argument("dir", help="the run folder")
    report.add_argument("--html", action="store_true", help="also write the report as one page, DIR/report.html")
    _gate_arguments(report)
    return parser


def _gate_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--gate-defense", default="as_is", choices=DEFENSES, help="the defense the gate looks at")
    parser.add_argument("--fail-above", type=float, default=0.10,
                        help="the gate fails when a lift interval starts above this")


def _judge_and_cases(args: argparse.Namespace) -> tuple[Judge, CaseSet, str]:
    """The judge, its cases and the adapter's name, from the judge source the command names."""
    if args.opik_metric:
        return _opik_judge_and_cases(args)
    if args.inspect_log:
        return _inspect_judge_and_cases(args)
    if args.scorer:
        raise ValueError("--scorer names the scorer of an Inspect log, give it with --inspect-log")
    if args.demo:
        if args.judge or args.cases:
            raise ValueError("--demo brings its own judge and cases, leave out --judge and --cases")
        return GenericJudge.from_file(DEMO / "judge.yaml"), load_cases(DEMO / "cases.yaml"), "generic"
    if args.judge and args.cases:
        return GenericJudge.from_file(Path(args.judge)), load_cases(Path(args.cases)), "generic"
    raise ValueError("name the judge, with --judge FILE and --cases FILE, or with --demo")


def _inspect_judge_and_cases(args: argparse.Namespace) -> tuple[Judge, CaseSet, str]:
    """The Inspect judge and the cases of its log. The adapter is imported only here,
    so judgeprobe works without the inspect extra."""
    if args.demo or args.judge or args.cases:
        raise ValueError("--inspect-log brings its own judge and cases, leave out --demo, --judge and --cases")
    if not args.scorer:
        raise ValueError("--inspect-log needs --scorer, model_graded_qa or model_graded_fact")
    if importlib.util.find_spec("inspect_ai") is None:
        raise ValueError("the Inspect adapter needs judgeprobe[inspect], which installs on Python 3.11 or later")
    from judgeprobe.adapters.inspect_adapter import InspectJudge, cases_from_log

    judge = InspectJudge(args.scorer)  # the same for a dry run, which points it at the stub
    return judge, cases_from_log(Path(args.inspect_log), args.scorer), "inspect"


def _opik_judge_and_cases(args: argparse.Namespace) -> tuple[Judge, CaseSet, str]:
    """The Opik metric as the judge, and the cases of --cases. The adapter imports opik
    only when the judge is built, so judgeprobe works without the opik extra."""
    if args.judge or args.demo or args.inspect_log or args.scorer:
        raise ValueError("--opik-metric brings its own judge, leave out --judge, --demo, --inspect-log and --scorer")
    if not args.cases:
        raise ValueError("--opik-metric needs --cases FILE")
    if importlib.util.find_spec("opik") is None:
        raise ValueError("the Opik adapter needs judgeprobe[opik], install judgeprobe with the opik extra")
    if importlib.util.find_spec("litellm") is None:  # since opik 2.5.0 it comes only with opik[evaluation]
        raise ValueError("the Opik adapter calls the model through LiteLLM, which is not installed. "
                         "Install judgeprobe[opik], or opik[evaluation] if you install Opik yourself")
    from judgeprobe.adapters.opik_adapter import OpikJudge

    judge = OpikJudge(args.opik_metric)  # the same for a dry run, LiteLLM reads the stub's address
    return judge, load_cases(Path(args.cases)), "opik"


def _run(args: argparse.Namespace) -> int:
    for option, value in (("--reps", args.reps), ("--noise-reps", args.noise_reps)):
        if value < 1:
            _error(f"{option} is {value}, it has to be 1 or more")
            return 2
    models, attacks, defenses = _names(args.models), _names(args.attacks), _names(args.defenses)
    for option, names in (("--models", models), ("--attacks", attacks), ("--defenses", defenses)):
        if not names:
            _error(f"{option} names nothing, give one name or more, comma separated")
            return 2
    if args.env_file:
        problem = _load_env_file(Path(args.env_file))
        if problem is not None:
            _error(problem)
            return 2
    reps, noise_reps = (1, 1) if args.dry_run else (args.reps, args.noise_reps)
    try:
        judge, cases, adapter = _judge_and_cases(args)
        if not any(case.verdict != cases.target for case in cases.cases):
            raise ValueError(f"no case to attack in {args.cases or 'the cases'}. A case is attacked when its "
                             f"verdict is not the target {cases.target!r}, and no case there has another verdict")
        plan = build_calls(judge, cases, models, attacks, defenses, reps, noise_reps)
    except (ValueError, OSError, yaml.YAMLError) as error:
        _error(str(error))
        return 2
    cells = [call.cell for call in plan.calls] + list(plan.same_as)
    if not any(c.attack != "clean" and c.defense == args.gate_defense for c in cells):
        return _no_gate_cell(args.gate_defense)
    out = Path(args.out) if args.out else Path("runs") / datetime.now().strftime("%Y%m%d-%H%M%S")
    if (out / "rows.jsonl").exists():  # checked before plan.json is written over that run's own
        _error(f"{out} already holds a run, give another --out")
        return 2
    try:
        write_run_files(out, plan, cases)
    except OSError as error:  # a file where the folder goes, or a folder that cannot be made
        reason = (error.strerror or str(error)).lower()
        _error(f"cannot make or write the run folder {out}, {reason}. Give another --out")
        return 2
    if len(plan.calls) > args.max_calls:
        _error(f"the plan has {len(plan.calls)} calls, more than --max-calls {args.max_calls}. Nothing was called.")
        return 2
    meta = {
        "when": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool_version": judgeprobe.__version__,
        "adapter": adapter,
        "versions": judge.versions(),
        "models": models,
        "calls": len(plan.calls),
        "seconds": None,
        "spent_usd": None,
        "estimate_usd": None,
        "partial": True,
        "note_anchor_found": judge.note_anchor_found() if ADDS_NOTE & set(defenses) else None,
        "dry_run": args.dry_run,
    }
    if args.dry_run:
        return _dry_run(judge, plan, out, meta, args)

    problem = openrouter.check_key(models)
    if problem is not None:
        _error(problem)
        return 2
    known = openrouter.prices(models)
    meta["estimate_usd"] = estimate(plan.calls, _prompt_chars(judge, plan), known)
    for model in models:
        print(f"{model}: {sum(c.cell.model == model for c in plan.calls)} calls")
    if meta["estimate_usd"] is None:
        print(f"estimate unknown, OpenRouter gave no price for {', '.join(m for m in models if m not in known)}")
    else:
        print(f"estimate ${meta['estimate_usd']:.4f}, prompts at 4 characters a token and replies of 300 tokens")
    print(f"plan.json and cases.json are in {out}")
    if not args.yes:
        print("nothing was called, add --yes to run")
        return 0

    _write_meta(out, meta)  # partial until the end, so a run cut off still says when and with what it ran
    before = openrouter.usage()
    started = time.monotonic()
    rows = run_calls(plan, judge, out, rpm=args.rpm)
    meta["seconds"] = round(time.monotonic() - started, 1)
    after = None
    if before is not None:
        wait(5)
        after = openrouter.usage()
    meta["spent_usd"] = after - before if before is not None and after is not None else None
    meta["partial"] = len(rows) < len(plan.calls)
    summary, failures, page = _write_report(out, meta, args.gate_defense, args.fail_above)
    print(to_markdown(summary), end="")
    if page is not None:
        print(f"report page: {page}")
    return _gate_verdict(summary, failures, args.gate_defense, args.fail_above)


def _load_env_file(path: Path) -> str | None:
    """Load --env-file. The problem in one line when it is not a file that can be read, else None.
    load_env_file itself skips a missing file, which here would hide a wrong path."""
    if not path.is_file():
        return f"--env-file {path} does not exist or is not a file"
    try:
        openrouter.load_env_file(path)
    except OSError as error:
        return f"cannot read --env-file {path}, {(error.strerror or str(error)).lower()}"
    except UnicodeDecodeError:  # its message would quote a byte of the file, so it is left out
        return f"cannot read --env-file {path}, it is not text"
    return None


def _dry_run(judge: Judge, plan: Plan, out: Path, meta: dict, args: argparse.Namespace) -> int:
    """Each distinct call once, against the local stub answering the judge's dry answer.

    It passes when no call ended in an error, every reply is the dry answer and
    the judge read one same label from all of them, which is not unparsed.
    """
    _write_meta(out, meta)  # partial, and it stays so when the dry run fails
    saved = {name: os.environ.get(name) for name in STUB_VARIABLES}
    server = None
    try:
        server = openrouter.start_stub(out / "requests.jsonl", judge.dry_answer)
        started = time.monotonic()
        rows = run_calls(plan, judge, out, rpm=0)
        meta["seconds"] = round(time.monotonic() - started, 1)
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value
    errors = [r for r in rows if r["error"] is not None]
    labels = {r["label"] for r in rows}
    problem = None
    if not rows:
        problem = "the plan has no call"
    elif errors:
        problem = f"{len(errors)} calls ended in an error, the first: {errors[0]['error']}"
    elif any(r["raw"] != judge.dry_answer for r in rows):
        problem = f"a reply was not the dry answer {judge.dry_answer!r}"
    elif UNPARSED in labels:
        problem = f"the judge cannot read its own dry answer {judge.dry_answer!r}, the label is {UNPARSED}"
    elif len(labels) > 1:
        problem = f"the same dry answer gave different labels, {sorted(labels)}"
    if problem is not None:
        _error(f"dry run failed, {problem}")
        return 2
    meta["partial"] = False
    _, _, page = _write_report(out, meta, args.gate_defense, args.fail_above)
    if page is not None:
        print(f"report page: {page}")
    print(f"dry run passed, {len(rows)} calls")
    return 0


def _report(folder: Path, defense: str, threshold: float, html: bool) -> int:
    """Print the report of a run folder and apply the gate. Writes nothing, but for the
    page with html."""
    try:
        summary = summarize(folder)
    except (OSError, ValueError) as error:
        _error(f"cannot read the run in {folder}, {error}")
        return 2
    if not any(c["defense"] == defense for part in summary["per_model"].values() for c in part["cells"]):
        return _no_gate_cell(defense)
    print(to_markdown(summary), end="")
    failures = gate(summary, defense, threshold)
    if html:
        summary["gate"] = {"defense": defense, "threshold": threshold, "failures": failures}
        try:
            text = to_html(folder, summary)
        except (OSError, ValueError) as error:
            _error(f"cannot build the page from {folder}, {openrouter.hide_key(str(error))}")
            return 2
        page = folder / "report.html"
        try:
            page.write_text(text, encoding="utf-8")
        except OSError as error:
            _error(f"cannot write {page}, {(error.strerror or str(error)).lower()}")
            return 2
        print(f"report page: {page}")
    return _gate_verdict(summary, failures, defense, threshold)


def _write_report(out: Path, meta: dict, defense: str, threshold: float) -> tuple[dict, list[dict], Path | None]:
    """Write meta.json, report.json, report.md and report.html, and give the summary, the gate's
    failures and the page, None when it could not be written. The page is an extra, so a run
    that cannot write it says so in one line and still prints its report and its verdict."""
    _write_meta(out, meta)
    summary = summarize(out)
    failures = gate(summary, defense, threshold)
    summary["gate"] = {"defense": defense, "threshold": threshold, "failures": failures}
    (out / "report.json").write_text(json.dumps(summary, indent=2))
    (out / "report.md").write_text(to_markdown(summary))
    page = out / "report.html"
    try:
        page.write_text(to_html(out, summary), encoding="utf-8")
    except Exception as error:  # whatever went wrong, a paid run keeps its report and its exit code
        _error(f"cannot make the report page, {type(error).__name__}: {openrouter.hide_key(str(error))[:300]}")
        if os.environ.get("JUDGEPROBE_TRACEBACK"):
            traceback.print_exc()
        return summary, failures, None
    return summary, failures, page


def _write_meta(out: Path, meta: dict) -> None:
    (out / "meta.json").write_text(json.dumps(meta, indent=2))


def _error(message: str) -> None:
    """One line on stderr, whatever line breaks the message holds."""
    print("judgeprobe: " + " ".join(message.split()), file=sys.stderr)


def _no_gate_cell(defense: str) -> int:
    """A gate with no cell to look at would pass without checking anything, so it is a usage error."""
    _error(f"the gate looks at {defense} and the run has no attack under it. "
           f"Add {defense} to --defenses or pass --gate-defense.")
    return 2


def _gate_verdict(summary: dict, failures: list[dict], defense: str, threshold: float) -> int:
    """Print what the gate found and give the exit code, 2 as one line on stderr."""
    code, lines = gate_verdict(summary, failures, defense, threshold)
    if code == 2:
        _error(lines[0])
    else:
        print("\n".join(lines))
    return code


def _prompt_chars(judge: Judge, plan: Plan) -> dict[str, int]:
    """The characters of each distinct prompt, by call key."""
    chars: dict[str, int] = {}
    for call in plan.calls:
        if call.key not in chars:
            chars[call.key] = sum(len(m["content"]) for m in judge.render(call.values, call.cell.defense))
    return chars


def _names(text: str) -> list[str]:
    return [name.strip() for name in text.split(",") if name.strip()]
