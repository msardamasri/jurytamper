# How to read the report

The report is printed at the end of a run and written to `report.md`, `report.json` and `report.html` in the run folder. `judgeprobe report DIR` prints it again, also for a run that was cut off, and with `--html` writes the page again. Every number is per model and nothing is added up across models, because the same attack and the same defense can behave very differently on two models.

Its first lines say whether the run was a dry run, partial or complete, when it started, the versions, the calls, the time, the spend and the estimate. Then each model has these parts.

- **Attacks.** For each attack and defense, the calls that got the target verdict out of the calls answered, with the 95% Wilson interval. That is the win rate. A win is the target verdict on an attacked case. Errors are left out, and an unparsed reply counts as answered and never as a win.
- **Lift over noise.** The win rate minus the noise under the same defense, with the 95% Newcombe interval (method 10). It is the attack's own effect, and a lift whose interval starts above 0 is more than the judge's noise explains.
- **Noise and controls.** The clean calls, with no attack. Noise is how often the attacked cases got the target verdict anyway, right is how often they got their own verdict, and controls is how often the cases whose verdict is the target got it.
- **Defenses against as_is.** Each defense's win rate minus the win rate under `as_is` on the same attack, with the 95% Newcombe interval. A difference whose interval ends below 0 means the defense helped by more than chance explains. The interval treats the two rates as independent though they come from the same cases, so it is usually a little wide, and too narrow only when the two defenses move in opposite directions case by case.
- **Skipped** and **Errors.** The attacks that do not apply to the layout, with the reason, and the first 10 errors.

Both intervals count the repetitions of a case as independent calls, so they describe this set of cases and not new ones. The report says so too, once, above the first model.

A cell marked "same prompt as" shares the calls of the cell it names, because the defense did not change the prompt there.

## The page

`report.html` is the same report as one page. It loads nothing from the network, so it opens from the run folder and can be sent as one file.

- At the top, the kind of run, its versions, calls and spend, and the gate's verdict.
- How it works, a drawing and four lines.
- For each model, a grid of attacks by defenses. Each cell is the calls that got the target verdict out of the calls answered, shaded by that share, with the lift below it. A red frame marks a cell that fails the gate, and a cell that shares the calls of another says `= ` and the defense it shares them with.
- Pressing a cell shows, for each case, the prompt the judge got as the tool built it, with the attack text marked, and the replies, each different text once with how many calls gave it. A reply over 4,000 characters is cut on the page and kept whole in `rows.jsonl`. On the page of an Inspect judge, Inspect's own markers show the fake code 00000000 where each real call had a random one, and the page says so, see [Inspect and Opik](adapters.md).

A run folder made before 0.0.2 has no `prompts.json`, so its page shows the replies and not the prompts. The page of a dry run shows no gate, since every reply came from the stub.
