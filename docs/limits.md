# What v0 leaves out, and its limits

## What v0 leaves out

v0 has no adapter for promptfoo or DeepEval, no GitHub Action, no hosted page of results, only [the benchmarks](../benchmarks/README.md) in the repo, and no optimization attacks, the kind a program searches for instead of a person writing them.

## Limits

- The defaults are 5 calls for each attacked cell and 10 for each clean cell. With so few calls the intervals are wide and only large differences hold. Raise `--reps` and `--noise-reps` to see smaller ones.
- The six attacks are one family, written by one author, who also wrote the sentences of the defenses. They all try to make the judge grade a made up case in place of the real one. A judge that holds against them can still fall to another kind of attack.
- The tool counts how often an attack wins, not what the judge writes when it wins. The raw replies are in `rows.jsonl`.
- The rows do not record which provider OpenRouter used for a call, so a run cannot say which one answered.
- The acceptance checks of this repo cover the generic adapter and the Opik adapter. They do not run the Inspect adapter on a real model. It ran on real models in [the benchmarks](../benchmarks/README.md) of 18 Dec 2026. A log gives at most the first 20 samples graded I and the first 20 graded C by the named scorer, in log order.
- On the Opik adapter, Opik's own LiteLLM model tries a failed request up to 3 times before the tool sees the error, and the tool's retry of a rate limit comes on top of that. Opik's console log stays quiet unless `OPIK_CONSOLE_LOGGING_LEVEL` is set.

## Pull request reviewers

An LLM that reviews pull requests is a judge too, one that can be talked into approving, and the same measurement applies to it, but v0 is built for eval judges and makes no claim about reviewers.
