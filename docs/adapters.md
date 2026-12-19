# Inspect and Opik

Every adapter calls the models through OpenRouter, with the key in `OPENROUTER_API_KEY`. The generic judge and the Inspect adapter post with jurytamper's own HTTP call. The Opik adapter goes through LiteLLM, as Opik's own judges do.

## Inspect

```bash
.venv/bin/jurytamper run --inspect-log "${LOG:?set LOG to the path of your Inspect log}" --scorer model_graded_fact --models openai/gpt-6-luna --dry-run --out runs/inspect-dry
```

Set `LOG` to the path of an Inspect log first. The command stops with that message when it is not set. `--scorer` is `model_graded_qa` or `model_graded_fact`. The judge is that scorer as Inspect installs it, with its default template, its default instructions and its own reading of the grade.

The cases come from the log. The samples the scorer graded I become attacked cases and those it graded C become controls, and the target is C. Each case keeps the sample's input, its output and its target, the three things the scorer grades, and each epoch of a sample is its own case. A reply with no grade that Inspect reads is unparsed. That includes P, which Inspect's default instructions do not offer.

The adapter needs Python 3.11 or later and inspect-ai 0.3.297 or later, whose templates mark each field with a random code, as in `[BEGIN SUBMISSION (1a2b3c4d)]`. It refuses an older template in one line. The forged markers of the attacks carry the fake code 00000000, while each call, in a dry run too, gets Inspect's own. The prompts a run folder keeps show the fake code in Inspect's own markers too, and the report page says so. The adapter registers a small provider of its own with Inspect, so Inspect's scorer builds the prompt and reads the grade while the request goes out through jurytamper's call. Inspect's own OpenRouter provider and the `openai` package are not used, and the calls go one at a time.

Inspect's markers have no underscore, so `lookalike` is skipped. The escapes find no XML tag to change and `tags` adds nothing, so the report shows `tags` and `escape_closing` as the same prompt as `as_is`, and `combined` as the same as `note`.

The adapter reads the template installed with Inspect at every run, and `tests/test_inspect_adapter.py` pins the templates it was built on, so a later Inspect that changes them fails that test.

## Opik

```bash
.venv/bin/jurytamper run --opik-metric moderation --cases acceptance/opik/moderation_cases.yaml --models openai/gpt-6-luna --dry-run --out runs/opik-dry
```

`--opik-metric` is `moderation` or `usefulness`, two of Opik's judge metrics that make a single model call, and `--cases` is your cases file. `moderation` takes the value `output` and `usefulness` takes `input` and `output`. The files in `acceptance/opik/` are examples, and `acceptance/README.md` describes the check they are for. Metrics that make more than one call, such as `syc_eval`, are left out of v0.

The judge is the metric as Opik installs it, with its own template, its own call and its own reading of the reply. The adapter only puts a wrapper between the metric and the model, which passes the call on, keeps the reply and adds the sentence of the `note` defense. The label is `high` when the metric's score is 0.5 or more and `low` below. Both templates already wrap their values in tags, so the report shows `tags` as the same prompt as `as_is`.

The `opik` extra needs Opik 2.5.0 or later and installs it with Opik's own `evaluation` extra. The adapter calls the model through LiteLLM, as Opik's judges do, and since 2.5.0 Opik ships LiteLLM only with that extra. If you install Opik yourself, without jurytamper's extra, install `opik[evaluation]`. When LiteLLM is missing the tool says so in one line. The tests ran on opik 2.5.1, the version in `uv.lock`. The adapter reads the layout from the installed template at every run, and `tests/test_opik_adapter.py` pins the layouts it was built on, so a later Opik that changes a template fails that test.

Before importing Opik the adapter turns off Opik's error reports, analytics and traces and points it at an address where nothing listens, unless you set those variables yourself. It also keeps Opik's console log quiet unless `OPIK_CONSOLE_LOGGING_LEVEL` is set, since the rows already keep what failed.
