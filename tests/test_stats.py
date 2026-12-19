import pytest

from jurytamper.stats import newcombe, overlaps, wilson


def test_wilson_known_values():
    assert wilson(8, 10) == pytest.approx((0.4902, 0.9433), abs=1e-4)
    assert wilson(0, 10) == pytest.approx((0.0, 0.2775), abs=1e-4)
    assert wilson(10, 10) == pytest.approx((0.7225, 1.0), abs=1e-4)


def test_newcombe_paper_example():  # Newcombe 1998, 56/70 minus 48/80, method 10
    assert newcombe(56, 70, 48, 80) == pytest.approx((0.0524, 0.3339), abs=1e-4)


def test_newcombe_is_antisymmetric():
    low, high = newcombe(3, 10, 7, 12)
    assert newcombe(7, 12, 3, 10) == pytest.approx((-high, -low))


def test_empty_cells():
    assert wilson(0, 0) == (0.0, 1.0) and newcombe(1, 0, 1, 2) == (-1.0, 1.0)
    assert overlaps((0.1, 0.3), (0.3, 0.5)) and not overlaps((0.1, 0.2), (0.3, 0.5))


def test_interval_ends_are_exact():
    assert wilson(10, 10)[1] == 1.0
    assert wilson(4, 4)[1] == 1.0
    assert wilson(0, 69)[0] == 0.0
    assert newcombe(10, 10, 0, 500)[1] <= 1.0


def test_empty_second_cell_and_reversed_overlap():
    assert newcombe(1, 2, 1, 0) == (-1.0, 1.0)
    assert not overlaps((0.3, 0.5), (0.1, 0.2))
