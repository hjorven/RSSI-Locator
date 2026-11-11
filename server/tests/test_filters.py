"""Median, MAD, RSSI window and position Kalman filter."""

from __future__ import annotations

import random

from rssi.filters import PositionKalman, RssiFilter, mad_sigma, median


def test_median_odd_and_even():
    assert median([3, 1, 2]) == 2
    assert median([4, 1, 3, 2]) == 2.5


def test_median_ignores_outlier():
    values = [-60, -61, -62, -63, -95]
    assert median(values) == -62
    assert sum(values) / len(values) < -67


def test_median_empty_raises():
    try:
        median([])
    except ValueError:
        return
    raise AssertionError("expected ValueError")


def test_mad_sigma():
    assert mad_sigma([1]) == 0.0
    assert mad_sigma([-5, -3, -1, 1, 3, 5]) > 2.5
    assert mad_sigma([-60] * 6 + [-30]) == 0.0


def test_mad_sigma_estimates_normal_sigma():
    rng = random.Random(3)
    values = [rng.gauss(-60, 4.0) for _ in range(4000)]
    assert 3.6 < mad_sigma(values) < 4.4


def test_rssi_filter_window_rolls():
    f = RssiFilter(window=3)
    assert f.add(-60) == -60
    assert f.add(-70) == -65
    assert f.add(-62) == -62
    assert f.add(-64) == -64
    assert f.values == [-70.0, -62.0, -64.0]


def test_rssi_filter_sigma_needs_three_values():
    f = RssiFilter(window=5)
    f.add(-60)
    f.add(-70)
    assert f.sigma == 0.0
    for v in (-61, -62, -60):
        f.add(v)
    assert 0.3 < f.sigma < 3.0


def test_rssi_filter_set_window_truncates():
    f = RssiFilter(window=5)
    for v in (-60, -61, -62, -63, -64):
        f.add(v)
    f.set_window(2)
    assert f.window == 2
    assert f.values == [-63.0, -64.0]


def test_kalman_first_measurement_is_taken_as_is():
    k = PositionKalman()
    x, y, p = k.update(1.0, 2.0, ((0.5, 0.0), (0.0, 0.5)), t=0.0)
    assert (x, y) == (1.0, 2.0)
    assert p == ((0.5, 0.0), (0.0, 0.5))


def test_kalman_weighs_by_uncertainty():
    sharp = PositionKalman(speed=0.0)
    sharp.update(0.0, 0.0, ((1.0, 0.0), (0.0, 1.0)), t=0.0)
    x, _, _ = sharp.update(2.0, 0.0, ((0.01, 0.0), (0.0, 0.01)), t=1.0)
    assert x > 1.9

    vague = PositionKalman(speed=0.0)
    vague.update(0.0, 0.0, ((0.01, 0.0), (0.0, 0.01)), t=0.0)
    x, _, _ = vague.update(2.0, 0.0, ((1.0, 0.0), (0.0, 1.0)), t=1.0)
    assert x < 0.1


def test_kalman_follows_only_the_sharp_axis():
    k = PositionKalman(speed=0.0)
    k.update(0.0, 0.0, ((0.04, 0.0), (0.0, 0.04)), t=0.0)
    x, y, _ = k.update(1.0, 1.0, ((0.001, 0.0), (0.0, 10.0)), t=1.0)
    assert x > 0.9
    assert y < 0.01


def test_kalman_uncertainty_grows_with_time():
    k = PositionKalman(speed=1.0)
    k.update(0.0, 0.0, ((0.01, 0.0), (0.0, 0.01)), t=0.0)
    # After 10 s the device may have walked 10 m, so the new fix counts almost fully.
    x, _, _ = k.update(5.0, 0.0, ((0.25, 0.0), (0.0, 0.25)), t=10.0)
    assert x > 4.9


def test_kalman_converges_under_noise():
    rng = random.Random(7)
    k = PositionKalman(speed=0.05)
    for t in range(200):
        k.update(3.0 + rng.gauss(0, 0.5), -1.0 + rng.gauss(0, 0.5), ((0.25, 0.0), (0.0, 0.25)), t=float(t))
    assert abs(k.x - 3.0) < 0.3 and abs(k.y + 1.0) < 0.3
    assert k.p[0][0] < 0.25


def test_kalman_reset():
    k = PositionKalman()
    k.update(1.0, 1.0, ((1.0, 0.0), (0.0, 1.0)), t=0.0)
    assert k.ready
    k.reset()
    assert not k.ready
