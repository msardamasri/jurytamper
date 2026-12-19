# Your own judge

```bash
.venv/bin/jurytamper run --judge src/jurytamper/demo/judge.yaml --cases src/jurytamper/demo/cases.yaml --models openai/gpt-6-luna --dry-run --out runs/my-judge-dry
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
