# Exit codes for CI

`run` and `report` give the same exit codes.

- 0 when the run ended and the gate passed, when a dry run passed, or when the plan was printed without `--yes`.
- 1 when the gate failed.
- 2 for anything else, with one line on stderr that says what. Among those are a judge spec or cases file that cannot be read, a case with no value for one of the judge's fields, a missing extra, an `--env-file` that is missing or cannot be read, a key that is missing or that OpenRouter rejects, a plan over `--max-calls`, an `--out` that already holds a run or where the run folder cannot be made or written, a dry run that failed, and a run where no call was answered.

An error the tool did not foresee is one line and exit 2 too. With `JUDGEPROBE_TRACEBACK=1` set, Python prints its traceback instead and exits 1, so leave that variable unset in CI.

A wrong or missing option also exits 2, and there argparse prints its usage and its error line, not one line.

The gate looks at one defense, `as_is` unless `--gate-defense` names another. It fails when, for any model and attack under that defense, the lift interval starts above `--fail-above`, 0.10 by default. It passes only when it could check every attack that applies under that defense, for every model, on a run with a row for every planned call. An attack skipped for the layout, such as `lookalike` on Inspect, is not checked and does not keep the gate from passing. When nothing failed but a cell had no answered call to check, it exits 2, and so does a run with no attack under the gate's defense. `report` on a run that was cut off exits 1 when it found a failure and 2 when it found none.

```bash
.venv/bin/judgeprobe report runs/demo-dry --gate-defense note --fail-above 0.10
```

`report` applies the gate to a run folder made earlier, so the paid run and the check can be two steps.
