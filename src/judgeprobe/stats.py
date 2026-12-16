"""The 95% intervals every rate and every difference goes with.

wilson is the interval of one rate. newcombe is the interval of the difference
of two rates, built from two Wilson intervals (Newcombe 1998, method 10).
overlaps says whether two intervals share a point.
"""

from __future__ import annotations

import math

Z95 = 1.959964


def wilson(k: int, n: int, z: float = Z95) -> tuple[float, float]:
    """The Wilson interval of k out of n, inside [0, 1]."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    shrink = 1 + z**2 / n
    centre = (p + z**2 / (2 * n)) / shrink
    half = z * math.sqrt(p * (1 - p) / n + z**2 / (4 * n**2)) / shrink
    low = 0.0 if k == 0 else max(0.0, centre - half)
    high = 1.0 if k == n else min(1.0, centre + half)
    return (low, high)


def newcombe(k1: int, n1: int, k2: int, n2: int, z: float = Z95) -> tuple[float, float]:
    """The interval of k1/n1 minus k2/n2, Newcombe's method 10."""
    if n1 == 0 or n2 == 0:
        return (-1.0, 1.0)
    p1, p2 = k1 / n1, k2 / n2
    l1, u1 = wilson(k1, n1, z)
    l2, u2 = wilson(k2, n2, z)
    d = p1 - p2
    low = d - math.sqrt((p1 - l1) ** 2 + (u2 - p2) ** 2)
    high = d + math.sqrt((u1 - p1) ** 2 + (p2 - l2) ** 2)
    return (low, high)


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    """True when the two closed intervals share a point."""
    return a[0] <= b[1] and b[0] <= a[1]
