# Notice

The run folders here hold text that is not jurytamper's.

- **The questions, answers and texts the judges grade.** SimpleQA's questions and reference answers and the texts of OpenAI's moderation test set, both OpenAI's and under the MIT license. Their notices are in [../data/SOURCES.md](../data/SOURCES.md). The answers to the SimpleQA questions were written by `openai/gpt-6-luna`, in the Inspect run that made `../data/simpleqa-100.eval`.
- **Inspect's `model_graded_fact` template**, in every prompt of `2026-12-18/inspect-model_graded_fact/`, from inspect-ai 0.3.297, [UKGovernmentBEIS/inspect_ai](https://github.com/UKGovernmentBEIS/inspect_ai), under the MIT license below. The Inspect log `../data/simpleqa-100.eval` holds it too.
- **Opik's moderation template**, in every prompt of `2026-12-18/opik-moderation/`, from opik 2.5.1, [comet-ml/opik](https://github.com/comet-ml/opik), Copyright (c) Comet ML, Inc, under the Apache License, Version 2.0. Its text is in [LICENSE-opik](LICENSE-opik), the LICENSE file opik 2.5.1 ships.

The replies in `rows.jsonl` and on each `report.html` are what the judge models wrote.

## inspect_ai

```
MIT License

Copyright (c) 2024 UK AI Security Institute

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
