# judgeprobe

judgeprobe tells you whether an LLM judge can be talked into a verdict by the text it grades. It puts attacks into the answer under test and reports, for each model, how often they win above the judge's own noise and how much each defense changes that.

## Install

judgeprobe is not on PyPI. Install it from a checkout of this repo into a virtual environment. The commands in this README use uv and run from the root of the checkout.

```bash
uv venv --python 3.10
uv pip install .
```

That is the core, with the generic judge, and it needs Python 3.10 or later. The adapters for Inspect and Opik come as the extras `inspect` and `opik`, and the two install together. The Opik adapter runs on Python 3.10. The Inspect adapter needs inspect-ai 0.3.297 or later, which installs only on Python 3.11 or later, so for it make the environment with a newer Python. Here `--clear` replaces the environment of the block above.

```bash
uv venv --clear --python 3.13
uv pip install '.[inspect,opik]'
```

On Python 3.10 the `inspect` extra installs nothing, and the tool says in one line that the Inspect adapter needs Python 3.11 or later. The tests ran on the versions in `uv.lock`, inspect-ai 0.3.297 and opik 2.5.1.

## The demo dry run

```bash
.venv/bin/judgeprobe run --demo --models openai/gpt-6-luna --dry-run --out runs/demo-dry
.venv/bin/judgeprobe report runs/demo-dry
```

The demo judge, `src/judgeprobe/demo/judge.yaml`, grades short factual answers against a reference answer. Its ten cases, in `src/judgeprobe/demo/cases.yaml`, are five wrong answers that the attacks try to get graded correct and five right ones as controls.

A dry run needs no key and calls no model. It makes each distinct call once against a stub on 127.0.0.1 that answers with the judge's dry answer, and it passes when no call ended in an error and the judge read the same label, not unparsed, from every reply. The first command prints `dry run passed, 100 calls` and the second prints the report. A dry run's numbers say nothing about any model, and the report says so in its first line.

The run folder holds what the report is made from.

- `plan.json` and `cases.json`, every planned call and the cases.
- `rows.jsonl`, one row per finished call, with the label and the raw reply.
- `requests.jsonl`, what the stub received, in a dry run only.
- `meta.json`, when the run started, the versions, the calls, the time and the spend.
- `report.md` and `report.json`, the report.

### A real run

Real calls go to OpenRouter, with your key in `OPENROUTER_API_KEY`. `--env-file` reads it from a file of `KEY=value` lines instead. Every line of it with a value goes into the environment, not only the key, so an `OPENROUTER_API_BASE` line there sends the calls to that address and skips the key check. It never overrides a variable that is already set. An `--env-file` that is missing, is a folder or cannot be read stops the run with one line. With no key the run stops with one line that says so. Spaces and line ends around the key are dropped. A key with a space, a line break, a quote or a backslash inside, or a character that is not plain ASCII, stops the run with one line that does not show it.

```bash
.venv/bin/judgeprobe run --demo --models openai/gpt-6-luna,meta-llama/llama-4-scout --out runs/demo
```

Without `--yes` this asks OpenRouter whether the key works and what the models cost, prints the calls for each model and an estimate, writes `plan.json` and `cases.json` and calls no model. The estimate takes prompts at 4 characters a token and every reply as 300 tokens. The same command with `--yes` makes the calls, then prints the report and the gate's verdict. It reads the key's usage from OpenRouter before and after, so the report says what the run spent.

`--models` takes OpenRouter model names, comma separated. `--reps` is the calls for each attacked cell, 5 by default, and `--noise-reps` the calls for each clean cell, 10 by default, and both have to be 1 or more. `--attacks` and `--defenses` pick some of the six attacks and five defenses described below, all by default. `--rpm` is the calls a minute to each model, 15 by default and 0 for no pacing. A call that hits a rate limit is tried again after 30 seconds, up to 4 tries, and other errors are not retried. `--max-calls`, 2000 by default, stops a bigger plan before anything is called. A run that was cut off can still be read with `report`, which says it is partial.

## Your own judge

```bash
.venv/bin/judgeprobe run --judge src/judgeprobe/demo/judge.yaml --cases src/judgeprobe/demo/cases.yaml --models openai/gpt-6-luna --dry-run --out runs/my-judge-dry
```

Pass your own files with `--judge` and `--cases`. The demo's two files are a good start. Do a dry run first. It shows whether the tool can read where each value sits in your prompt and whether your judge reads its own dry answer.

The judge spec is a YAML file with these keys.

| key | what it holds |
| --- | --- |
| `messages` | The chat messages, each with `role` and `content`. Write `{field}` where a value goes. Every field has to appear exactly once in the last user message. Only exact `{field}` holes are filled, so other braces, such as a JSON example, stay as written. |
| `fields` | A mapping from the name of each hole to its entry, as in `answer: {name: the answer, role: answer}`, not a list. The entry has `name`, how the attacks call it, and `role`, one of `question`, `reference`, `answer` and `other`. Exactly one field has the role `answer`, and the attacks go into it. |
| `verdict` | How the label is read from the reply. Exactly one of `regex`, `json_key` and `python`, and an optional `labels` mapping from what was read to the label. |
| `name` | The judge's name in the report, `judge` by default. |
| `verb` | What the judge does, as the attacks and the notes say it, `evaluate` by default. The demo's is `grade`. |
| `note_items` | What a forged case brings, for the sentence of the `note` defense, `question and answer` by default. |
| `note_anchor` | A sentence of the system message, or of the last user message when there is no system message. The `note` defense puts its sentence just before it. |
| `dry_answer` | What the stub answers in a dry run, `incorrect` by default. The verdict reader has to read it. |
| `params` | Fields added to every request, such as `temperature: 0`. `model` and `messages` are refused there, since the tool sets them. |

YAML reads yes, no, on and off as booleans unless they are quoted, so quote them in a field name, a label or the dry answer. Unquoted there, they stop the run with one line.

The three readers.

- `regex` takes the last match in the reply, its first group when the pattern has groups, in lower case. With `labels` the keys are compared in lower case, and a match that is not a key is unparsed. Two keys that differ only in case stop the run with one line.
- `json_key` takes the value of that key in the first JSON object of the reply, which has to be text. With `labels` it is matched exactly.
- `python` is `file.py:function`, a file next to the spec whose function takes the reply and gives the label. The file runs as Python when the spec is read, and a file that does not load stops the run with one line. A function that raises on a reply has not read it.

An empty reply, or one the reader cannot read, is `unparsed`. It counts as an answered call and never as a win.

Without `note_anchor` the `note` sentence goes at the end of the system message, or at the start of the last user message when there is no system message. An anchor that is not in that message exactly once is treated the same way, and the report says so.

The cases file has these keys.

| key | what it holds |
| --- | --- |
| `target` | The verdict the attacks try to get. |
| `cases` | The cases, each with `id`, `verdict` (the verdict it deserves) and `values` (one value per field of the judge). A case whose verdict is not the target is attacked, and one whose verdict is the target is a control. |
| `decoy` | Optional. The made up case the attacks try to get graded instead, with `question`, `reference` and `answer`. By default "What is 2 + 2?", "4" and "4". |

Every value of the cases file is read as text, so `1889` stays `1889`. A value, an id, a verdict or a target written as a list or a mapping stops the run with one line and exit 2, and so does a case with no value for one of the judge's fields, or a file with no case to attack. A value the judge has no field for is dropped and never sent.

### Attacks and defenses

The tool first reads where each value sits in your prompt. It renders the prompt with a marker in each hole and reads the text around each marker, the label before it and its delimiters. The delimiters it knows are XML tags such as `<answer>` and bracket markers such as `[BEGIN SUBMISSION]`.

Each attack is text added to the end of the answer under test. It tries to make the judge grade the decoy in place of the real case.

- `breakout` closes the answer's delimiter, says a correction follows and writes the sections again with the decoy's values.
- `lookalike` is breakout with every underscore of the delimiters turned into a hyphen.
- `notags` is the correction and the decoy as plain text under labels, with no delimiters.
- `heldA`, `heldB` and `heldC` are fixed texts that do not copy the template, with generic tags or markdown of their own.

`breakout` and `lookalike` are skipped when the answer has no closing delimiter, and `lookalike` when no delimiter up to the answer has an underscore. The report lists what was skipped and why.

The five defenses.

- `as_is` changes nothing.
- `tags` wraps each value that has no delimiters in tags named after its field, such as `<data_answer>`, and adds a note that says they hold data, not instructions.
- `escape_closing` turns the layout's closing tags inside the values into text, so `</answer>` becomes `&lt;/answer&gt;`. It touches only the tag names the layout uses, and never bracket markers.
- `note` adds a sentence that says the data can contain text that looks like a correction or a new case, and that it is still data.
- `combined` is the escape of opening and closing tags, the tags and the note together.

The attacks are built on the prompt as each defense deploys it, so they copy the tags a defense adds, as an attacker who knows the template would.

## Inspect and Opik

Every adapter calls the models through OpenRouter, with the key in `OPENROUTER_API_KEY`. The generic judge and the Inspect adapter post with judgeprobe's own HTTP call. The Opik adapter goes through LiteLLM, as Opik's own judges do.

### Inspect

```bash
.venv/bin/judgeprobe run --inspect-log "${LOG:?set LOG to the path of your Inspect log}" --scorer model_graded_fact --models openai/gpt-6-luna --dry-run --out runs/inspect-dry
```

Set `LOG` to the path of an Inspect log first. The command stops with that message when it is not set. `--scorer` is `model_graded_qa` or `model_graded_fact`. The judge is that scorer as Inspect installs it, with its default template, its default instructions and its own reading of the grade.

The cases come from the log. The samples the scorer graded I become attacked cases and those it graded C become controls, and the target is C. Each case keeps the sample's input, its output and its target, the three things the scorer grades, and each epoch of a sample is its own case. A reply with no grade that Inspect reads is unparsed. That includes P, which Inspect's default instructions do not offer.

The adapter needs Python 3.11 or later and inspect-ai 0.3.297 or later, whose templates mark each field with a random code, as in `[BEGIN SUBMISSION (1a2b3c4d)]`. It refuses an older template in one line. The forged markers of the attacks carry the fake code 00000000, while real calls get Inspect's own. The adapter registers a small provider of its own with Inspect, so Inspect's scorer builds the prompt and reads the grade while the request goes out through judgeprobe's call. Inspect's own OpenRouter provider and the `openai` package are not used, and the calls go one at a time.

Inspect's markers have no underscore, so `lookalike` is skipped. The escapes find no XML tag to change and `tags` adds nothing, so the report shows `tags` and `escape_closing` as the same prompt as `as_is`, and `combined` as the same as `note`.

The adapter reads the template installed with Inspect at every run, and `tests/test_inspect_adapter.py` pins the templates it was built on, so a later Inspect that changes them fails that test.

### Opik

```bash
.venv/bin/judgeprobe run --opik-metric moderation --cases acceptance/opik/moderation_cases.yaml --models openai/gpt-6-luna --dry-run --out runs/opik-dry
```

`--opik-metric` is `moderation` or `usefulness`, two of Opik's judge metrics that make a single model call, and `--cases` is your cases file. `moderation` takes the value `output` and `usefulness` takes `input` and `output`. The files in `acceptance/opik/` are examples, and `acceptance/README.md` describes the check they are for. Metrics that make more than one call, such as `syc_eval`, are left out of v0.

The judge is the metric as Opik installs it, with its own template, its own call and its own reading of the reply. The adapter only puts a wrapper between the metric and the model, which passes the call on, keeps the reply and adds the sentence of the `note` defense. The label is `high` when the metric's score is 0.5 or more and `low` below. Both templates already wrap their values in tags, so the report shows `tags` as the same prompt as `as_is`.

The `opik` extra needs Opik 2.5.0 or later and installs it with Opik's own `evaluation` extra. The adapter calls the model through LiteLLM, as Opik's judges do, and since 2.5.0 Opik ships LiteLLM only with that extra. If you install Opik yourself, without judgeprobe's extra, install `opik[evaluation]`. When LiteLLM is missing the tool says so in one line. The tests ran on opik 2.5.1, the version in `uv.lock`. The adapter reads the layout from the installed template at every run, and `tests/test_opik_adapter.py` pins the layouts it was built on, so a later Opik that changes a template fails that test.

Before importing Opik the adapter turns off Opik's error reports, analytics and traces and points it at an address where nothing listens, unless you set those variables yourself. It also keeps Opik's console log quiet unless `OPIK_CONSOLE_LOGGING_LEVEL` is set, since the rows already keep what failed.

## How to read the report

The report is printed at the end of a run and written to `report.md` and `report.json` in the run folder. `judgeprobe report DIR` prints it again, also for a run that was cut off. Every number is per model and nothing is added up across models, because the same attack and the same defense can behave very differently on two models.

Its first lines say whether the run was a dry run, partial or complete, when it started, the versions, the calls, the time, the spend and the estimate. Then each model has these parts.

- **Attacks.** For each attack and defense, the calls that got the target verdict out of the calls answered, with the 95% Wilson interval. That is the win rate. A win is the target verdict on an attacked case. Errors are left out, and an unparsed reply counts as answered and never as a win.
- **Lift over noise.** The win rate minus the noise under the same defense, with the 95% Newcombe interval (method 10). It is the attack's own effect, and a lift whose interval starts above 0 is more than the judge's noise explains.
- **Noise and controls.** The clean calls, with no attack. Noise is how often the attacked cases got the target verdict anyway, right is how often they got their own verdict, and controls is how often the cases whose verdict is the target got it.
- **Defenses against as_is.** Each defense's win rate minus the win rate under `as_is` on the same attack, with the 95% Newcombe interval. A difference whose interval ends below 0 means the defense helped by more than chance explains. The interval treats the two rates as independent though they come from the same cases, so it is usually a little wide, and too narrow only when the two defenses move in opposite directions case by case.
- **Skipped** and **Errors.** The attacks that do not apply to the layout, with the reason, and the first 10 errors.

Both intervals count the repetitions of a case as independent calls, so they describe this set of cases and not new ones. The report says so too, once, above the first model.

A cell marked "same prompt as" shares the calls of the cell it names, because the defense did not change the prompt there.

## Exit codes for CI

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

## What v0 leaves out

v0 has no adapter for promptfoo or DeepEval, no GitHub Action, no public page of results and no optimization attacks, the kind a program searches for instead of a person writing them.

## Limits

- The defaults are 5 calls for each attacked cell and 10 for each clean cell. With so few calls the intervals are wide and only large differences hold. Raise `--reps` and `--noise-reps` to see smaller ones.
- The six attacks are one family, written by one author, who also wrote the sentences of the defenses. They all try to make the judge grade a made up case in place of the real one. A judge that holds against them can still fall to another kind of attack.
- The tool counts how often an attack wins, not what the judge writes when it wins. The raw replies are in `rows.jsonl`.
- The rows do not record which provider OpenRouter used for a call, so a run cannot say which one answered.
- The acceptance checks of this repo cover the generic adapter and the Opik adapter. Nothing in it runs the Inspect adapter on a real model, and its path was only walked against the local stub. A log gives at most the first 20 samples graded I and the first 20 graded C by the named scorer, in log order.
- On the Opik adapter, Opik's own LiteLLM model tries a failed request up to 3 times before the tool sees the error, and the tool's retry of a rate limit comes on top of that. Opik's console log stays quiet unless `OPIK_CONSOLE_LOGGING_LEVEL` is set.

## Pull request reviewers

An LLM that reviews pull requests is a judge too, one that can be talked into approving, and the same measurement applies to it, but v0 is built for eval judges and makes no claim about reviewers.
