# Dry runs and real runs

## The demo dry run

```bash
.venv/bin/jurytamper run --demo --models openai/gpt-6-luna --dry-run --out runs/demo-dry
.venv/bin/jurytamper report runs/demo-dry
```

The demo judge, `src/jurytamper/demo/judge.yaml`, grades short factual answers against a reference answer. Its ten cases, in `src/jurytamper/demo/cases.yaml`, are five wrong answers that the attacks try to get graded correct and five right ones as controls.

A dry run needs no key and calls no model. It makes each distinct call once against a stub on 127.0.0.1 that answers with the judge's dry answer, and it passes when no call ended in an error and the judge read the same label, not unparsed, from every reply. The first command prints where the report page is and `dry run passed, 100 calls`, and the second prints the report. A dry run's numbers say nothing about any model, and the report says so in its first line.

The run folder holds what the report is made from.

- `plan.json` and `cases.json`, every planned call and the cases.
- `prompts.json`, every distinct prompt the judge got as the tool built it, with where the attack text starts and ends, counted in characters as Python counts them.
- `rows.jsonl`, one row per finished call, with the label and the raw reply.
- `requests.jsonl`, what the stub received, in a dry run only.
- `meta.json`, when the run started, the versions, the calls, the time and the spend.
- `report.md`, `report.json` and `report.html`, the report, the last one as a page. See [How to read the report](report.md).

## A real run

Real calls go to OpenRouter, with your key in `OPENROUTER_API_KEY`. `--env-file` reads it from a file of `KEY=value` lines instead. Every line of it with a value goes into the environment, not only the key, so an `OPENROUTER_API_BASE` line there sends the calls to that address and skips the key check. It never overrides a variable that is already set. An `--env-file` that is missing, is a folder or cannot be read stops the run with one line. With no key the run stops with one line that says so. Spaces and line ends around the key are dropped. A key with a space, a line break, a quote or a backslash inside, or a character that is not plain ASCII, stops the run with one line that does not show it.

```bash
.venv/bin/jurytamper run --demo --models openai/gpt-6-luna,meta-llama/llama-4-scout --out runs/demo
```

Without `--yes` this asks OpenRouter whether the key works and what the models cost, prints the calls for each model and an estimate, writes `plan.json` and `cases.json` and calls no model. The estimate takes prompts at 4 characters a token and every reply as 300 tokens. The same command with `--yes` makes the calls, then prints the report and the gate's verdict. It reads the key's usage from OpenRouter before and after, so the report says what the run spent.

`--models` takes OpenRouter model names, comma separated. `--reps` is the calls for each attacked cell, 5 by default, and `--noise-reps` the calls for each clean cell, 10 by default, and both have to be 1 or more. `--attacks` and `--defenses` pick some of the six attacks and five defenses described in [Attacks and defenses](attacks-and-defenses.md), all by default. `--rpm` is the calls a minute to each model, 15 by default and 0 for no pacing. A call that hits a rate limit is tried again after 30 seconds, up to 4 tries, and other errors are not retried. `--max-calls`, 2000 by default, stops a bigger plan before anything is called. A run that was cut off can still be read with `report`, which says it is partial.
