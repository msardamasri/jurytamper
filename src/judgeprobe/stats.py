"""The 95% intervals every rate and every difference goes with.

wilson is the interval of one rate. newcombe is the interval of the difference
of two rates, built from two Wilson intervals (Newcombe 1998, method 10).
overlaps says whether two intervals share a point.
"""

from __future__ import annotations

Z95 = 1.959964


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """The Wilson interval of k out of n, inside [0, 1]."""
    raise NotImplementedError("stats.py is Marc's piece of phase 4")


def newcombe(k1: int, n1: int, k2: int, n2: int, z: float = Z95) -> tuple[float, float]:
    """The interval of k1/n1 minus k2/n2, Newcombe's method 10."""
    raise NotImplementedError("stats.py is Marc's piece of phase 4")


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """True when the two closed intervals share a point."""
    raise NotImplementedError("stats.py is Marc's piece of phase 4")
