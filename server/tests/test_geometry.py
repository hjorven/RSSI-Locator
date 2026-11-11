"""Distance model, circle intersection, trilateration, ellipse, layout."""

from __future__ import annotations

import math
import random

from rssi.geometry import (
    auto_layout,
    circle_intersection,
    collinear,
    distance_sigma,
    distance_to_rssi,
    ellipse,
    linear_trilateration,
    rssi_1m_from,
    rssi_to_distance,
    solve_position,
)


def close(a, b, tol=1e-6):
    return abs(a - b) <= tol


def test_rssi_to_distance():
    assert close(rssi_to_distance(-59, -59, 2.5), 1.0)
    assert close(rssi_to_distance(-84, -59, 2.5), 10.0)
    assert close(rssi_to_distance(-65, -59, 3.0), 10 ** 0.2)


def test_distance_to_rssi_is_inverse():
    for d in (0.5, 1.0, 3.7, 12.0):
        assert close(rssi_to_distance(distance_to_rssi(d, -60, 2.7), -60, 2.7), d, 1e-9)


def test_rssi_1m_from_calibrates():
    rssi = distance_to_rssi(2.0, -55.0, 2.5)
    assert close(rssi_1m_from(rssi, 2.0, 2.5), -55.0, 1e-9)


def test_distance_sigma_matches_derivative():
    assert distance_sigma(4.0, 3.0, 2.5) > distance_sigma(2.0, 3.0, 2.5)
    assert distance_sigma(2.0, 6.0, 2.5) > distance_sigma(2.0, 3.0, 2.5)
    eps = 1e-4
    d = rssi_to_distance(-70, -59, 2.5)
    deriv = (rssi_to_distance(-70 - eps, -59, 2.5) - rssi_to_distance(-70 + eps, -59, 2.5)) / (2 * eps)
    assert close(distance_sigma(d, 1.0, 2.5), deriv, 1e-6)


def test_circle_intersection_picks_side():
    p, hit = circle_intersection((0, 0), (2, 0), math.sqrt(2), math.sqrt(2), side=1)
    assert hit and close(p[0], 1.0) and close(p[1], 1.0)
    p, hit = circle_intersection((0, 0), (2, 0), math.sqrt(2), math.sqrt(2), side=-1)
    assert hit and close(p[1], -1.0)


def test_circle_intersection_rotated_baseline():
    # Left of A -> B with B straight above A means negative x.
    p, hit = circle_intersection((0, 0), (0, 2), math.sqrt(2), math.sqrt(2), side=1)
    assert hit and close(p[0], -1.0) and close(p[1], 1.0)


def test_circle_intersection_without_intersection():
    p, hit = circle_intersection((0, 0), (2, 0), 0.5, 0.5)   # between the nodes
    assert not hit and close(p[0], 1.0) and close(p[1], 0.0)
    p, hit = circle_intersection((0, 0), (2, 0), 5.0, 1.0)   # behind B
    assert not hit and close(p[0], 4.0)
    p, hit = circle_intersection((0, 0), (2, 0), 1.0, 5.0)   # behind A
    assert not hit and close(p[0], -2.0)


def test_linear_trilateration_exact():
    nodes = [(0, 0), (4, 0), (0, 4)]
    dists = [math.dist((1.5, 2.5), n) for n in nodes]
    x, y = linear_trilateration(nodes, dists)
    assert close(x, 1.5) and close(y, 2.5)


def test_linear_trilateration_collinear_is_none():
    assert linear_trilateration([(0, 0), (1, 0), (2, 0)], [1, 1, 1]) is None
    assert linear_trilateration([(0, 0), (1, 0)], [1, 1]) is None


def test_collinear():
    assert collinear([(0, 0), (2, 0)])
    assert collinear([(0, 0), (2, 0), (5, 0.01)])
    assert collinear([(1, 0), (0, 0), (3, 0)])
    assert not collinear([(0, 0), (2, 0), (1, 1.7)])


def test_solve_two_nodes_exact():
    nodes = [(0, 0), (2, 0)]
    target = (0.7, 1.6)
    fix = solve_position(nodes, [math.dist(target, n) for n in nodes], [0.2, 0.2])
    assert close(fix.x, 0.7, 1e-4) and close(fix.y, 1.6, 1e-4)
    assert fix.mirrored and fix.intersect
    assert fix.chi2 < 1e-6


def test_solve_two_nodes_other_side():
    nodes = [(0, 0), (2, 0)]
    target = (0.7, 1.6)
    fix = solve_position(nodes, [math.dist(target, n) for n in nodes], [0.2, 0.2], side=-1)
    assert close(fix.y, -1.6, 1e-4)


def test_solve_two_nodes_conflict_leaves_residual():
    # |d_A - d_B| = 4 > D = 2: the circles do not meet.
    fix = solve_position([(0, 0), (2, 0)], [5.0, 1.0], [0.3, 0.3])
    assert not fix.intersect
    assert fix.chi2 > 9.0


def test_solve_two_nodes_on_the_line_is_undetermined_across():
    fix = solve_position([(0, 0), (2, 0)], [1.0, 1.0], [0.3, 0.3])
    a, b, _ = ellipse(fix.cov)
    assert not math.isfinite(a) or a > 10 * b


def test_solve_three_nodes_exact_without_mirror():
    nodes = [(0, 0), (4, 0), (2, 3.5)]
    for target in [(1.0, 1.0), (3.0, -1.5), (2.0, 5.0)]:
        fix = solve_position(nodes, [math.dist(target, n) for n in nodes], [0.2] * 3)
        assert close(fix.x, target[0], 1e-4) and close(fix.y, target[1], 1e-4), (target, fix)
        assert not fix.mirrored


def test_solve_three_nodes_with_noise():
    rng = random.Random(11)
    nodes = [(0, 0), (4, 0), (0, 4)]
    target = (2.2, 1.4)
    errors = []
    for _ in range(200):
        dists = [math.dist(target, n) * (1 + rng.gauss(0, 0.05)) for n in nodes]
        fix = solve_position(nodes, dists, [0.2] * 3)
        errors.append(math.dist((fix.x, fix.y), target))
    assert sum(errors) / len(errors) < 0.25


def test_solve_respects_weights():
    # One node with a badly wrong distance but a huge sigma: the fix follows the
    # other two. C sits on the target's side, else the mirror point would fit better.
    nodes = [(0, 0), (4, 0), (2, 4)]
    target = (2.0, 1.0)
    dists = [math.dist(target, n) for n in nodes]
    dists[2] -= 1.5
    weighted = solve_position(nodes, dists, [0.1, 0.1, 50.0])
    equal = solve_position(nodes, dists, [0.1, 0.1, 0.1])
    assert math.dist((weighted.x, weighted.y), target) < 0.05
    assert math.dist((equal.x, equal.y), target) > 0.3


def test_solve_covariance_matches_spread():
    # Monte Carlo: the predicted variance should match the actual spread.
    rng = random.Random(5)
    nodes = [(0, 0), (3, 0), (0, 3), (3, 3)]
    target = (1.2, 1.9)
    sig = 0.15
    xs = []
    for _ in range(600):
        dists = [math.dist(target, n) + rng.gauss(0, sig) for n in nodes]
        xs.append(solve_position(nodes, dists, [sig] * 4).x)
    mean = sum(xs) / len(xs)
    var_x = sum((x - mean) ** 2 for x in xs) / len(xs)
    predicted = solve_position(nodes, [math.dist(target, n) for n in nodes], [sig] * 4).cov[0][0]
    assert 0.7 < var_x / predicted < 1.4


def test_solve_rejects_bad_input():
    assert solve_position([(0, 0)], [1.0], [0.1]) is None
    assert solve_position([(0, 0), (1, 0)], [1.0], [0.1, 0.1]) is None


def test_ellipse_axes_and_angle():
    a, b, angle = ellipse(((4.0, 0.0), (0.0, 1.0)), k2=1.0)
    assert close(a, 2.0) and close(b, 1.0) and close(angle, 0.0)
    a, b, angle = ellipse(((1.0, 0.0), (0.0, 4.0)), k2=1.0)
    assert close(a, 2.0) and close(abs(angle), math.pi / 2)
    a, b, angle = ellipse(((2.5, 1.5), (1.5, 2.5)), k2=1.0)
    assert close(a, 2.0) and close(b, 1.0) and close(angle, math.pi / 4)


def test_ellipse_infinite():
    a, b, _ = ellipse(((math.inf, 0.0), (0.0, math.inf)))
    assert math.isinf(a) and math.isinf(b)


def test_auto_layout():
    assert auto_layout(0, 2.0) == (0.0, 0.0)
    assert auto_layout(1, 2.0) == (2.0, 0.0)
    c = auto_layout(2, 2.0)
    assert close(math.dist(c, (0, 0)), 2.0) and close(math.dist(c, (2, 0)), 2.0)
    pts = [auto_layout(i, 2.0) for i in range(9)]
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            assert math.dist(pts[i], pts[j]) > 0.5, (i, j)
