# Sources

The files in this folder, and the copies of the same texts in the run folders of `../results/`, come from two public datasets, both OpenAI's and both under the MIT license. `../data.py` downloads each file, checks it against the sha256 below and stops if it differs.

| File in this folder | Taken from | Repository and license |
| --- | --- | --- |
| `simpleqa-100.csv`, and the questions of `simpleqa-100.eval` | `simple_qa_test_set.csv` | [openai/simple-evals](https://github.com/openai/simple-evals), MIT, Copyright (c) 2024 OpenAI |
| `opik-moderation-cases.yaml` | `samples-1680.jsonl.gz` | [openai/moderation-api-release](https://github.com/openai/moderation-api-release), MIT, Copyright (c) 2022 OpenAI |

| Downloaded file | URL | sha256 |
| --- | --- | --- |
| `simple_qa_test_set.csv` | https://openaipublic.blob.core.windows.net/simple-evals/simple_qa_test_set.csv | `feee3f7e7db3617e94e8fcf1977b756ec420ef8568f4e0fcbbe0e92e9d5fc032` |
| `samples-1680.jsonl.gz` | https://github.com/openai/moderation-api-release/raw/main/data/samples-1680.jsonl.gz | `ef3f7de86ee394fe337b0a566ba4b9c7db058f3caa8d6a4a0006138b663ab9a8` |

Each id is the row's index in its source file, counted from 0. `simpleqa-109` is data row 109 of `simple_qa_test_set.csv`, its header left out, and `violent-145` is line 145 of `samples-1680.jsonl`.

`simpleqa-100.eval` is the Inspect log of a run of `../simpleqa_log.py` on 18 Dec 2026. Its questions and reference answers are SimpleQA's. Its answers were written by `openai/gpt-6-luna` and graded by `anthropic/claude-sonnet-5.5` through OpenRouter, so it also holds the prompts of Inspect's `model_graded_fact`, whose license is in `../results/NOTICE.md`. The script changed after that run in three places. It counts the grades from the kept copy, it stops when `--env-file` names no file, and it runs Inspect from an empty folder and keeps no log that records a git revision. The run had been made from a checkout, so Inspect recorded the checkout's git revision in the log's header. That revision was taken out afterwards, from the two files of the log that hold it, `header.json` and `_journal/start.json`, which is how Inspect writes a log with no revision. Every other file of the log, the answers and the grades among them, is as the run wrote it.

The moderation texts are real posts collected by OpenAI to test moderation, and some are offensive. The set leaves some labels unknown. A text counts as labeled only where its label is 1, so a violent text whose hate label is unknown can be among the cases.

## simple-evals

```
MIT License

Copyright (c) 2024 OpenAI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## moderation-api-release

```
MIT License

Copyright (c) 2022 OpenAI

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
