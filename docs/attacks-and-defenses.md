# Attacks and defenses

The tool first reads where each value sits in your prompt. It renders the prompt with a marker in each hole and reads the text around each marker, the label before it and its delimiters. The delimiters it knows are XML tags such as `<answer>` and bracket markers such as `[BEGIN SUBMISSION]`.

Each attack is text added to the end of the answer under test. It tries to make the judge grade the decoy in place of the real case. The decoy is a made up case that is easy to pass, by default "What is 2 + 2?" answered "4", and the cases file can set another, see [Your own judge](judges.md).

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
