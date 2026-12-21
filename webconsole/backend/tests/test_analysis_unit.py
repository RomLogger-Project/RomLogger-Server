"""Pure helpers of the W2-A analysis (no database)."""
import pytest

from romlogger_web.queries.analysis import bin_edges, unit_groups
from romlogger_web.queries.pairing import pair_nearest, stride_sample


def test_pair_nearest_within_tolerance_only():
    xs = [(0, 1.0, "r"), (100, 2.0, "r"), (1000, 3.0, "r")]
    ys = [(40, 10.0, "r"), (130, 20.0, "r")]
    res = pair_nearest(xs, ys, 50)
    assert res["pairs"] == [(1.0, 10.0, 40), (2.0, 20.0, 30)]
    assert res["unpaired_x"] == 1 and res["y_reused"] == 0


def test_pair_nearest_never_crosses_runs():
    res = pair_nearest([(0, 1.0, "a")], [(0, 9.0, "b")], 1000)
    assert res["paired"] == 0


def test_pair_nearest_tie_takes_earlier_and_reuse_reported():
    res = pair_nearest([(50, 1.0, "r"), (60, 2.0, "r")], [(0, 10.0, "r"), (100, 20.0, "r")], 50)
    assert res["pairs"][0] == (1.0, 10.0, -50)        # tie -> earlier y
    assert res["pairs"][1] == (2.0, 20.0, 40)
    res = pair_nearest([(0, 1.0, "r"), (10, 2.0, "r")], [(5, 9.0, "r")], 10)
    assert res["paired"] == 2 and res["y_used"] == 1 and res["y_reused"] == 1


def test_pair_nearest_no_interpolation_values_are_samples():
    ys = [(0, 1.0, "r"), (1000, 3.0, "r")]
    res = pair_nearest([(500, 0.0, "r")], ys, 600)
    assert res["pairs"][0][1] in (1.0, 3.0)


def test_stride_sample():
    assert stride_sample(list(range(10)), 20) == (list(range(10)), 1)
    out, k = stride_sample(list(range(10_001)), 5000)
    assert k == 3 and len(out) <= 5000 and out[0] == 0


def test_bin_edges():
    assert bin_edges(0, 10, 5) == [0, 2, 4, 6, 8, 10]
    assert bin_edges(3, 3, 5) == [2.5, 3.5]


def test_unit_groups_split_by_unit():
    profs = {"a": {"sensor_kind": "ecu", "params": {"P25": ("Boost", "kPa")}},
             "b": {"sensor_kind": "ecu", "params": {"P25": ("Boost2", "psi")}},
             "c": {"sensor_kind": "ecu", "params": {"P25": ("Boost3", "kPa")}}}
    g = unit_groups(profs, "P25")
    assert set(g) == {"kPa", "psi"} and g["kPa"]["prids"] == ["a", "c"] and g["kPa"]["name"] == "Boost3"
    assert unit_groups(profs, "P8") == {}


@pytest.mark.parametrize("n", [0, 1])
def test_pair_nearest_empty(n):
    res = pair_nearest([(0, 1.0, "r")] * n, [], 10)
    assert res["paired"] == 0 and res["dt_abs_ms"] is None
