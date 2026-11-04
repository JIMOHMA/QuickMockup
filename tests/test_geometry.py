import numpy as np
import pytest

from quickmockup.render import geometry


def test_homography_maps_corners():
    src = geometry.rect_corners((0, 0, 100, 50))
    dst = [(10, 20), (210, 30), (200, 140), (5, 120)]
    matrix = geometry.homography(src, dst)
    for s, d in zip(src, dst):
        assert geometry.apply(matrix, s) == pytest.approx(d)


def test_homography_of_rect_to_rect_is_scale_and_shift():
    matrix = geometry.homography(geometry.rect_corners((0, 0, 1108, 1390)),
                                 geometry.rect_corners((744, 539, 1551, 1552)))
    assert geometry.apply(matrix, (554, 695)) == pytest.approx((1147.5, 1045.5))


@pytest.mark.parametrize("art", [(4200, 4200), (6000, 2000), (900, 3000), (10, 10)])
@pytest.mark.parametrize("margin", [0.0, 0.05])
def test_fit_contain_stays_inside_and_keeps_aspect(art, margin):
    area = (3.2, 4.7, 805.5, 1010.0)
    x, y, w, h = geometry.fit_contain(art, area, margin)
    assert x >= area[0] and y >= area[1]
    assert x + w <= area[2] and y + h <= area[3]
    assert w / h == pytest.approx(art[0] / art[1], rel=0.01)


def test_fit_contain_fills_the_limiting_side():
    x, y, w, h = geometry.fit_contain((4200, 4200), (0, 0, 800, 1000))
    assert (x, y, w, h) == (0, 100, 800, 800)


def test_fit_contain_margin_insets_every_side():
    x, y, w, h = geometry.fit_contain((1000, 1000), (0, 0, 1000, 1000), margin=0.1)
    assert (x, y, w, h) == (100, 100, 800, 800)


def test_intersect_and_bounds():
    assert geometry.intersect((0, 0, 10, 10), (5, -5, 20, 8)) == (5, 0, 10, 8)
    assert geometry.bounds([(3, 4), (-1, 9), (7, 2)]) == (-1, 2, 7, 9)
    assert np.isfinite(geometry.homography(
        geometry.rect_corners((0, 0, 1, 1)), geometry.rect_corners((0, 0, 1, 1)))).all()
