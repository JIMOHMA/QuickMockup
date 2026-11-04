"""Fitting artwork into smart objects and warping it onto the canvas.

This is the plugin's "open the smart object, place the artwork, fit to
contain" step. It needs only the template spec, never the PSD itself.
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image

from ..template.spec import SmartObject, TemplateSpec
from . import geometry

Image.MAX_IMAGE_PIXELS = None

Box = tuple[int, int, int, int]


def targets(spec: TemplateSpec) -> list[SmartObject]:
    """The smart objects artwork goes into."""
    found = [so for so in spec.smart_objects if so.effectively_visible]
    if not found:
        raise ValueError(f"{spec.source_file} has no visible smart object")
    return found


def viewport(spec: TemplateSpec) -> Box:
    """The canvas area the artwork can change: every target's quad bounds."""
    boxes = [geometry.bounds(so.quad) for so in targets(spec)]
    return (max(0, math.floor(min(b[0] for b in boxes))),
            max(0, math.floor(min(b[1] for b in boxes))),
            min(spec.width, math.ceil(max(b[2] for b in boxes))),
            min(spec.height, math.ceil(max(b[3] for b in boxes))))


def prepare_artwork(artwork: Image.Image) -> Image.Image:
    """Artwork as premultiplied RGBA, so resizing doesn't fringe transparent edges.

    Do this once per artwork when it goes into several templates.
    """
    if artwork.mode == "RGBa":
        return artwork
    return artwork.convert("RGBA").convert("RGBa")


def place_artwork(so: SmartObject, artwork: Image.Image,
                  margin: float = 0.0) -> tuple[np.ndarray, np.ndarray, Box]:
    """Fit artwork into the smart object and warp it onto the canvas.

    Returns float color (h, w, 3), coverage (h, w, 1) and the canvas box
    they cover.
    """
    width, height = so.content_width, so.content_height
    content_to_canvas = geometry.homography(
        geometry.rect_corners((0, 0, width, height)), so.quad)
    canvas_to_content = np.linalg.inv(content_to_canvas)

    # The part of the content that is not hidden by a mask.
    visible = (0.0, 0.0, float(width), float(height))
    for mask in so.clip_masks:
        if mask.hides_outside and not mask.disabled:
            corners = geometry.rect_corners(mask.bbox)
            mapped = [geometry.apply(canvas_to_content, p) for p in corners]
            visible = geometry.intersect(visible, geometry.bounds(mapped))

    # Lay the content out at roughly the size it lands on the canvas so the
    # warp neither throws away nor invents much detail.
    q = so.quad
    scale = max(max(math.dist(q[0], q[1]), math.dist(q[3], q[2])) / width,
                max(math.dist(q[0], q[3]), math.dist(q[1], q[2])) / height)
    visible = tuple(v * scale for v in visible)
    content = Image.new("RGBa", (math.ceil(width * scale), math.ceil(height * scale)))
    x, y, w, h = geometry.fit_contain(artwork.size, visible, margin)
    art = prepare_artwork(artwork).resize((w, h), Image.LANCZOS, reducing_gap=3.0)
    content.paste(art, (x, y))

    # Inverse map: for each canvas pixel in the quad's box, where to sample
    # in the scaled content.
    left, top, right, bottom = geometry.bounds(so.quad)
    box = (math.floor(left), math.floor(top), math.ceil(right), math.ceil(bottom))
    scaled_corners = geometry.rect_corners((0, 0, width * scale, height * scale))
    sample = np.linalg.inv(geometry.homography(scaled_corners, so.quad))
    sample = sample @ np.array([[1, 0, box[0]], [0, 1, box[1]], [0, 0, 1]])
    sample /= sample[2, 2]
    warped = content.transform(
        (box[2] - box[0], box[3] - box[1]), Image.PERSPECTIVE,
        tuple(sample.flatten()[:8]), Image.BICUBIC,
    ).convert("RGBA")

    pixels = np.asarray(warped, dtype=np.float32) / 255.0
    return pixels[..., :3], pixels[..., 3:], box


def place_on_viewport(spec: TemplateSpec, artwork: Image.Image,
                      margin: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    """Every target's warped artwork, layered over each other on the viewport.

    Returns float color (h, w, 3) and coverage (h, w, 1).
    """
    vx0, vy0, vx1, vy1 = viewport(spec)
    color = np.zeros((vy1 - vy0, vx1 - vx0, 3), np.float32)
    alpha = np.zeros((vy1 - vy0, vx1 - vx0, 1), np.float32)
    for so in targets(spec):
        c, a, (x0, y0, x1, y1) = place_artwork(so, artwork, margin)
        # Clip the warped box to the viewport, then lay it "over".
        cx0, cy0 = max(x0, vx0), max(y0, vy0)
        cx1, cy1 = min(x1, vx1), min(y1, vy1)
        if cx0 >= cx1 or cy0 >= cy1:
            continue
        c = c[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
        a = a[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
        region = (slice(cy0 - vy0, cy1 - vy0), slice(cx0 - vx0, cx1 - vx0))
        under_c, under_a = color[region], alpha[region]
        out_a = a + under_a * (1 - a)
        color[region] = np.where(
            out_a > 0, (c * a + under_c * under_a * (1 - a)) / np.maximum(out_a, 1e-6), 0)
        alpha[region] = out_a
    return color, alpha
