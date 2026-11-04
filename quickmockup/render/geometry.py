"""Homographies and artwork fitting."""

from __future__ import annotations

import math

import numpy as np

Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # left, top, right, bottom


def homography(src: list[Point], dst: list[Point]) -> np.ndarray:
    """3x3 matrix mapping the 4 src points onto the 4 dst points (DLT)."""
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs += [u, v]
    h = np.linalg.solve(np.array(rows, dtype=float), np.array(rhs, dtype=float))
    return np.append(h, 1.0).reshape(3, 3)


def apply(matrix: np.ndarray, point: Point) -> Point:
    x, y, w = matrix @ (point[0], point[1], 1.0)
    return x / w, y / w


def rect_corners(rect: Rect) -> list[Point]:
    left, top, right, bottom = rect
    return [(left, top), (right, top), (right, bottom), (left, bottom)]


def bounds(points: list[Point]) -> Rect:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def intersect(a: Rect, b: Rect) -> Rect:
    return max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])


def fit_contain(
    art_size: tuple[int, int], area: Rect, margin: float = 0.0
) -> tuple[int, int, int, int]:
    """Largest box with the artwork's aspect ratio that fits inside area.

    margin is a fraction of the area's shorter side left free on every side,
    like a mat in a picture frame. The box is centred and rounded inward so
    no part of the artwork can fall outside the area.
    """
    left, top, right, bottom = area
    inset = margin * min(right - left, bottom - top)
    left, top = math.ceil(left + inset), math.ceil(top + inset)
    right, bottom = math.floor(right - inset), math.floor(bottom - inset)

    art_w, art_h = art_size
    scale = min((right - left) / art_w, (bottom - top) / art_h)
    w = max(1, math.floor(art_w * scale))
    h = max(1, math.floor(art_h * scale))
    x = left + (right - left - w) // 2
    y = top + (bottom - top - h) // 2
    return x, y, w, h
