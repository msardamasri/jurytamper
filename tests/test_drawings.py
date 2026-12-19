"""The drawings are written by docs/drawings/draw.py, and the fonts they use ship with their licenses."""

import hashlib
import subprocess
import sys
from pathlib import Path

import jurytamper

ROOT = Path(__file__).resolve().parents[1]
ASSETS = Path(jurytamper.__file__).parent / "assets"


def test_the_drawings_are_up_to_date():
    done = subprocess.run([sys.executable, str(ROOT / "docs" / "drawings" / "draw.py"), "--check"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_package_drawing_brings_its_colors_and_leaves_the_fonts_to_the_page():
    svg = (ASSETS / "how-it-works.svg").read_text()
    assert svg.startswith("<svg") and "<title" in svg
    assert 'fill="#' not in svg and 'stroke="#' not in svg and "@font-face" not in svg
    assert "prefers-color-scheme: dark" in svg
    assert "http" not in svg.replace('xmlns="http://www.w3.org/2000/svg"', "")


def test_the_fonts_ship_unmodified_with_their_licenses():
    for font, license_file in (("Excalifont-Regular.woff2", "Excalifont-OFL.txt"),
                               ("ComicShanns-Regular.woff2", "ComicShanns-LICENSE.txt")):
        text = (ASSETS / license_file).read_text()
        assert f"sha256 {hashlib.sha256((ASSETS / font).read_bytes()).hexdigest()}" in text
    assert "SIL Open Font License, Version 1.1" in (ASSETS / "Excalifont-OFL.txt").read_text()
    assert "MIT License" in (ASSETS / "ComicShanns-LICENSE.txt").read_text()
