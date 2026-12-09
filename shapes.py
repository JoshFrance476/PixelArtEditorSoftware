"""Grid geometry for the line and curve tools. Points are (row, col) cells."""

import math

import numpy as np

_TAN_22_5 = math.tan(math.radians(22.5))


def line_points(r0, c0, r1, c1):
    """Every cell on the straight line between two cells, inclusive (Bresenham)."""
    points = []
    dx, dy = abs(c1 - c0), -abs(r1 - r0)
    sx = 1 if c1 >= c0 else -1
    sy = 1 if r1 >= r0 else -1
    err = dx + dy
    r, c = r0, c0
    while True:
        points.append((r, c))
        if r == r1 and c == c1:
            return points
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            c += sx
        if e2 <= dx:
            err += dx
            r += sy


def quad_curve_points(start, through, end):
    """Cells along a smooth curve from start to end that passes through `through`.

    It's a quadratic Bezier whose control point is chosen so the curve's
    midpoint lands on `through` — so the curve follows the mouse when bending.
    """
    (r0, c0), (rm, cm), (r2, c2) = start, through, end
    r1 = 2 * rm - (r0 + r2) / 2
    c1 = 2 * cm - (c0 + c2) / 2

    approx_len = math.hypot(r1 - r0, c1 - c0) + math.hypot(r2 - r1, c2 - c1)
    t = np.linspace(0.0, 1.0, max(2, int(approx_len * 2)))
    rs = (1 - t) ** 2 * r0 + 2 * (1 - t) * t * r1 + t ** 2 * r2
    cs = (1 - t) ** 2 * c0 + 2 * (1 - t) * t * c1 + t ** 2 * c2
    samples = [(int(math.floor(r + 0.5)), int(math.floor(c + 0.5))) for r, c in zip(rs, cs)]
    samples[0], samples[-1] = (r0, c0), (r2, c2)

    # Join consecutive samples with straight segments so the curve has no gaps
    points = [samples[0]]
    for a, b in zip(samples, samples[1:]):
        if a != b:
            points.extend(line_points(*a, *b)[1:])
    return points


def snap_angle(start, end):
    """Snap `end` so the line from `start` is horizontal, vertical or 45°."""
    (r0, c0), (r1, c1) = start, end
    dr, dc = r1 - r0, c1 - c0
    if abs(dr) <= abs(dc) * _TAN_22_5:
        return (r0, c1)
    if abs(dc) <= abs(dr) * _TAN_22_5:
        return (r1, c0)
    d = max(abs(dr), abs(dc))
    return (r0 + (d if dr > 0 else -d), c0 + (d if dc > 0 else -d))
