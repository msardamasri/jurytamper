"""Run the planned calls, pace them and write one row per finished call."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from judgeprobe.cases import CaseSet
from judgeprobe.judge import Judge
from judgeprobe.openrouter import hide_key
from judgeprobe.plan import Call, Plan


class Pacer:
    """Keeps the calls to one model at least `interval` seconds apart. OpenRouter limits
    new accounts per model and per minute, 20 a minute on openai/gpt-6-luna."""

    def __init__(self, interval, clock=time.monotonic, sleep=time.sleep):
        self.interval, self.clock, self.sleep = interval, clock, sleep
        self.next_start = {}
        self.lock = threading.Lock()

    def wait(self, key):
        if self.interval <= 0:
            return
        with self.lock:
            now = self.clock()
            start = max(now, self.next_start.get(key, now))
            self.next_start[key] = start + self.interval
        if start > now:
            self.sleep(start - now)


def is_rate_limit(text: str) -> bool:
    """A 429 as HTTP gives it, as LiteLLM gives it, or in an error object, written with or
    without a space after the colon (openrouter.chat writes it with one)."""
    return (
        "RateLimitError" in text or '"code":429' in text or '"code": 429' in text or "HTTP Error 429" in text
    )


def root_cause(error: BaseException) -> str:
    """The error and the one that caused it, with the key shown as <key>, cut to 400 characters."""
    seen = error
    while seen.__cause__ is not None or seen.__context__ is not None:
        seen = seen.__cause__ or seen.__context__
    if seen is error:
        text = f"{type(error).__name__}: {error}"
    else:
        text = f"{type(error).__name__}: {error} <- {type(seen).__name__}: {seen}"
    return hide_key(text)[:400]


def write_run_files(out: Path, plan: Plan, cases: CaseSet) -> None:
    """Write plan.json, cases.json and prompts.json, which the report reads."""
    out.mkdir(parents=True, exist_ok=True)
    calls = [
        {**asdict(c.cell), "rep": c.rep, "kind": c.kind, "key": c.key}
        for c in plan.calls
    ]
    plan_json = {
        "calls": calls,
        "same_as": [{"cell": asdict(a), "as": asdict(b)} for a, b in plan.same_as.items()],
        "skipped": [{"cell": asdict(c), "reason": r} for c, r in plan.skipped.items()],
    }
    cases_json = {
        "target": cases.target,
        "decoy": asdict(cases.decoy),
        "cases": [{"id": c.id, "verdict": c.verdict, "values": c.values} for c in cases.cases],
    }
    (out / "plan.json").write_text(json.dumps(plan_json, indent=2))
    (out / "cases.json").write_text(json.dumps(cases_json, indent=2))
    (out / "prompts.json").write_text(json.dumps(plan.prompts, indent=2))


def run_calls(
    plan: Plan,
    judge: Judge,
    out: Path,
    rpm: float = 15,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict]:
    """Make every call and return the rows, also written to out/rows.jsonl as each one finishes."""
    out.mkdir(parents=True, exist_ok=True)
    pacer = Pacer(60 / rpm if rpm > 0 else 0, sleep=sleep)
    lock = threading.Lock()
    stop = threading.Event()  # set when anything escapes a call, so no later call starts

    def one(call: Call, file) -> dict | None:
        if stop.is_set():
            return None
        try:
            row = _attempt(call, judge, pacer, sleep, stop)
            with lock:
                file.write(json.dumps(row) + "\n")
                file.flush()
        except BaseException:
            stop.set()
            raise
        return row

    rows = []
    with open(out / "rows.jsonl", "x") as file:  # "x" refuses a folder that already holds rows
        pool = ThreadPoolExecutor(max_workers=judge.max_workers)
        try:
            futures = [pool.submit(one, call, file) for call in _round_robin(plan.calls)]
            for future in futures:
                row = future.result()
                if row is not None:
                    rows.append(row)
        finally:
            stop.set()
            pool.shutdown(wait=True, cancel_futures=True)
    return rows


def _round_robin(calls: list[Call]) -> list[Call]:
    """The calls taking one model after the other, each model keeping its own order."""
    by_model: dict[str, list[Call]] = {}
    for call in calls:
        by_model.setdefault(call.cell.model, []).append(call)
    queues = list(by_model.values())
    ordered = []
    for i in range(max((len(q) for q in queues), default=0)):
        ordered += [q[i] for q in queues if i < len(q)]
    return ordered


def _attempt(
    call: Call, judge: Judge, pacer: Pacer, sleep: Callable[[float], None], stop: threading.Event
) -> dict:
    """One call, tried up to 4 times, and again only after a rate limit."""
    cell = call.cell
    row = {
        "model": cell.model, "case": cell.case, "attack": cell.attack, "defense": cell.defense,
        "rep": call.rep, "kind": call.kind, "label": None, "raw": None, "error": None,
        "attempts": 0, "key": call.key,
    }
    for attempt in range(1, 5):
        row["attempts"] = attempt
        pacer.wait(cell.model)
        row["error"] = None
        try:
            row["label"], row["raw"] = judge.verdict(call.values, cell.defense, cell.model)
            break
        except Exception as error:
            row["error"] = root_cause(error)
            if attempt == 4 or stop.is_set() or not is_rate_limit(row["error"]):
                break
            sleep(30)
            if stop.is_set():  # stopped while waiting, so no further paid call
                break
    return row
