"""RSSI to distance to position.

A position is the weighted least-squares solution of

    min  sum_i ((|p - n_i| - d_i) / sigma_i)^2

over every node that sees the device, solved with Gauss-Newton plus
Levenberg damping. The covariance (J^T W J)^-1 of the solution gives a rotated
confidence ellipse. With two nodes (or nodes on one line) there are two
mirror-image solutions; `side` picks the one on the room side of the line.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

Point = Tuple[float, float]
Matrix2 = Tuple[Tuple[float, float], Tuple[float, float]]

#: 95 % quantile of chi-square with two degrees of freedom. An ellipse with
#: semi-axes sqrt(5.991 * lambda) holds 95 % of the probability mass.
CHI2_95_2D = 5.991


def rssi_to_distance(rssi: float, rssi_1m: float, path_loss: float) -> float:
    """Log-distance model: d = 10 ** ((RSSI_1m - RSSI) / (10 n))."""
    n = max(0.5, float(path_loss))
    return 10.0 ** ((float(rssi_1m) - float(rssi)) / (10.0 * n))


def distance_to_rssi(dist: float, rssi_1m: float, path_loss: float) -> float:
    return float(rssi_1m) - 10.0 * float(path_loss) * math.log10(max(dist, 1e-3))


def distance_sigma(dist: float, sigma_rssi: float, path_loss: float) -> float:
    """Error propagation: |dd/dRSSI| = ln(10) / (10 n) * d."""
    n = max(0.5, float(path_loss))
    return math.log(10.0) / (10.0 * n) * float(dist) * float(sigma_rssi)


def rssi_1m_from(rssi: float, dist: float, path_loss: float) -> float:
    """Calibration: the RSSI_1m that maps `rssi` to a known distance."""
    return float(rssi) + 10.0 * float(path_loss) * math.log10(max(dist, 1e-3))


# ---------------------------------------------------------------------------
# Starting points
# ---------------------------------------------------------------------------


def circle_intersection(a: Point, b: Point, r_a: float, r_b: float, side: int = 1) -> Tuple[Point, bool]:
    """Intersection of two circles around a and b; `side` picks the mirror point.

    side = +1 returns the point left of the direction a -> b, -1 the right one.
    If the circles do not intersect, returns the point on the line through a
    and b that fits both radii best, together with False.
    """
    dx, dy = b[0] - a[0], b[1] - a[1]
    base = math.hypot(dx, dy)
    if base < 1e-9:
        return a, False
    ux, uy = dx / base, dy / base
    if abs(r_a - r_b) > base or r_a + r_b < base:
        if r_a + r_b < base:
            t = (r_a + base - r_b) / 2.0
        elif r_a > r_b:
            t = (r_a + r_b + base) / 2.0
        else:
            t = (base - r_a - r_b) / 2.0
        return (a[0] + ux * t, a[1] + uy * t), False
    t = (r_a * r_a - r_b * r_b + base * base) / (2.0 * base)
    h = math.sqrt(max(0.0, r_a * r_a - t * t))
    s = 1.0 if side >= 0 else -1.0
    return (a[0] + ux * t - s * uy * h, a[1] + uy * t + s * ux * h), True


def linear_trilateration(nodes: Sequence[Point], dists: Sequence[float]) -> Optional[Point]:
    """Closed-form solution for three or more nodes, used as a starting point.

    Subtracting the first circle equation from the others leaves a linear
    system, solved via the normal equations. None if all nodes are collinear.
    """
    if len(nodes) < 3 or len(nodes) != len(dists):
        return None
    x0, y0 = nodes[0]
    d0 = dists[0]
    a11 = a12 = a22 = b1 = b2 = 0.0
    for (xi, yi), di in zip(nodes[1:], dists[1:]):
        ax, ay = 2.0 * (xi - x0), 2.0 * (yi - y0)
        rhs = d0 * d0 - di * di + xi * xi + yi * yi - x0 * x0 - y0 * y0
        a11 += ax * ax
        a12 += ax * ay
        a22 += ay * ay
        b1 += ax * rhs
        b2 += ay * rhs
    det = a11 * a22 - a12 * a12
    scale = max(a11, a22, 1e-12)
    if abs(det) < 1e-9 * scale * scale:
        return None
    return ((a22 * b1 - a12 * b2) / det, (a11 * b2 - a12 * b1) / det)


def collinear(nodes: Sequence[Point], tol: float = 0.05) -> bool:
    """Are all nodes (nearly) on one line? Then a mirror ambiguity remains."""
    if len(nodes) < 3:
        return True
    i, j = _widest_pair(nodes)
    (ax, ay), (bx, by) = nodes[i], nodes[j]
    base = math.hypot(bx - ax, by - ay)
    if base < 1e-9:
        return True
    for px, py in nodes:
        off = abs((bx - ax) * (py - ay) - (by - ay) * (px - ax)) / base
        if off > tol * base:
            return False
    return True


# ---------------------------------------------------------------------------
# Weighted trilateration
# ---------------------------------------------------------------------------


@dataclass
class Fix:
    x: float
    y: float
    cov: Matrix2      # covariance in m^2; inf on the diagonal means undetermined
    chi2: float       # weighted sum of squared residuals
    mirrored: bool    # is there an equally good mirror-image solution?
    intersect: bool   # do the circles of the widest node pair intersect?


def _cost(p: Point, nodes: Sequence[Point], dists: Sequence[float], w: Sequence[float]) -> float:
    total = 0.0
    for (nx, ny), d, wi in zip(nodes, dists, w):
        r = math.hypot(p[0] - nx, p[1] - ny) - d
        total += wi * r * r
    return total


def _normal(p: Point, nodes: Sequence[Point], dists: Sequence[float], w: Sequence[float]):
    """J^T W J and J^T W r at point p."""
    h11 = h12 = h22 = g1 = g2 = 0.0
    for (nx, ny), d, wi in zip(nodes, dists, w):
        dx, dy = p[0] - nx, p[1] - ny
        rng = math.hypot(dx, dy)
        if rng < 1e-6:
            continue
        jx, jy = dx / rng, dy / rng
        r = rng - d
        h11 += wi * jx * jx
        h12 += wi * jx * jy
        h22 += wi * jy * jy
        g1 += wi * jx * r
        g2 += wi * jy * r
    return h11, h12, h22, g1, g2


def _refine(p: Point, nodes, dists, w, iterations: int) -> Tuple[Point, float]:
    lam = 1e-3
    cost = _cost(p, nodes, dists, w)
    for _ in range(iterations):
        h11, h12, h22, g1, g2 = _normal(p, nodes, dists, w)
        a11, a22 = h11 + lam * (h11 + 1e-9), h22 + lam * (h22 + 1e-9)
        det = a11 * a22 - h12 * h12
        if abs(det) < 1e-18:
            break
        sx = -(a22 * g1 - h12 * g2) / det
        sy = -(a11 * g2 - h12 * g1) / det
        cand = (p[0] + sx, p[1] + sy)
        new_cost = _cost(cand, nodes, dists, w)
        if new_cost <= cost:
            p, cost = cand, new_cost
            lam = max(lam / 3.0, 1e-7)
            if math.hypot(sx, sy) < 1e-5:
                break
        else:
            lam *= 4.0
            if lam > 1e6:
                break
    return p, cost


def solve_position(
    nodes: Sequence[Point],
    dists: Sequence[float],
    sigmas: Sequence[float],
    side: int = 1,
    iterations: int = 40,
) -> Optional[Fix]:
    """Position and covariance from two or more distances.

    `side` decides, for two (or collinear) nodes, which side of the node line
    is searched; +1 is left of the widest pair's first -> second node.
    """
    if len(nodes) < 2 or len(nodes) != len(dists) or len(dists) != len(sigmas):
        return None
    w = [1.0 / max(s, 1e-3) ** 2 for s in sigmas]
    is_collinear = collinear(nodes)

    i, j = _widest_pair(nodes)
    starts: List[Point] = []
    intersect = True
    sides = (side,) if is_collinear else (1, -1)
    for s in sides:
        point, intersect = circle_intersection(nodes[i], nodes[j], dists[i], dists[j], s)
        if not intersect:
            # On the node line J^T W J is singular; a small offset towards the
            # wanted side lets Gauss-Newton move off it at all.
            (ax, ay), (bx, by) = nodes[i], nodes[j]
            base = math.hypot(bx - ax, by - ay) or 1.0
            off = 0.05 * base * s
            point = (point[0] - (by - ay) / base * off, point[1] + (bx - ax) / base * off)
        starts.append(point)
    if not is_collinear:
        linear = linear_trilateration(nodes, dists)
        if linear is not None:
            starts.append(linear)

    p, cost = min((_refine(s, nodes, dists, w, iterations) for s in starts), key=lambda r: r[1])
    if is_collinear:
        p = _keep_side(p, nodes, side)

    h11, h12, h22, _, _ = _normal(p, nodes, dists, w)
    det = h11 * h22 - h12 * h12
    if det <= 1e-12 * max(h11, h22, 1e-12) ** 2:
        cov: Matrix2 = ((math.inf, 0.0), (0.0, math.inf))
    else:
        cov = ((h22 / det, -h12 / det), (-h12 / det, h11 / det))
    return Fix(p[0], p[1], cov, cost, mirrored=is_collinear, intersect=intersect)


def _widest_pair(nodes: Sequence[Point]) -> Tuple[int, int]:
    best, pair = -1.0, (0, 1)
    for i in range(len(nodes)):
        for j in range(i + 1, len(nodes)):
            d = math.hypot(nodes[j][0] - nodes[i][0], nodes[j][1] - nodes[i][1])
            if d > best:
                best, pair = d, (i, j)
    return pair


def _keep_side(p: Point, nodes: Sequence[Point], side: int) -> Point:
    """Reflect p back onto the wanted side of the node line."""
    i, j = _widest_pair(nodes)
    (ax, ay), (bx, by) = nodes[i], nodes[j]
    base = math.hypot(bx - ax, by - ay)
    if base < 1e-9:
        return p
    nx, ny = -(by - ay) / base, (bx - ax) / base
    off = (p[0] - ax) * nx + (p[1] - ay) * ny
    if off * (1 if side >= 0 else -1) >= 0:
        return p
    return (p[0] - 2 * off * nx, p[1] - 2 * off * ny)


def ellipse(cov: Matrix2, k2: float = CHI2_95_2D) -> Tuple[float, float, float]:
    """Semi-axes (major, minor) and rotation in radians of the confidence ellipse."""
    (a, b), (_, d) = cov
    if not all(math.isfinite(v) for v in (a, b, d)):
        return math.inf, math.inf, 0.0
    tr, det = a + d, a * d - b * b
    disc = math.sqrt(max(0.0, tr * tr / 4.0 - det))
    l1, l2 = tr / 2.0 + disc, max(0.0, tr / 2.0 - disc)
    angle = 0.5 * math.atan2(2.0 * b, a - d)
    return math.sqrt(k2 * l1), math.sqrt(k2 * l2), angle


def auto_layout(index: int, spacing: float) -> Point:
    """Default spot for a node without a configured position.

    A and B form the baseline, C sits on the tip of an equilateral triangle
    (not collinear, so the mirror ambiguity goes away), further nodes go on a
    circle around the centre.
    """
    if index == 0:
        return (0.0, 0.0)
    if index == 1:
        return (spacing, 0.0)
    if index == 2:
        return (spacing / 2.0, spacing * math.sqrt(3.0) / 2.0)
    angle = 2.0 * math.pi * (index - 3) / 6.0 + math.pi / 6.0
    cx, cy = spacing / 2.0, spacing * math.sqrt(3.0) / 6.0
    return (cx + spacing * math.cos(angle), cy + spacing * math.sin(angle))
