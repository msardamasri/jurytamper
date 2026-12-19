# Install

jurytamper is not on PyPI. Install it from a checkout of this repo into a virtual environment. The commands in these docs use uv and run from the root of the checkout.

```bash
git clone https://github.com/msardamasri/jurytamper
cd jurytamper
uv venv --python 3.10
uv pip install .
```

That is the core, with the generic judge, and it needs Python 3.10 or later. The adapters for Inspect and Opik come as the extras `inspect` and `opik`, and the two install together. The Opik adapter runs on Python 3.10. The Inspect adapter needs inspect-ai 0.3.297 or later, which installs only on Python 3.11 or later, so for it make the environment with a newer Python. Here `--clear` replaces the environment of the block above.

```bash
uv venv --clear --python 3.13
uv pip install '.[inspect,opik]'
```

On Python 3.10 the `inspect` extra installs nothing, and the tool says in one line that the Inspect adapter needs Python 3.11 or later. The tests ran on the versions in `uv.lock`, inspect-ai 0.3.297 and opik 2.5.1.
