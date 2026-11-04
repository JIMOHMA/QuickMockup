"""Exact rendering: psd-tools re-composites the template around the artwork.

Like saving the smart object in Photoshop, every layer above it (shadows,
lighting, adjustments) is applied to the new artwork. It is slow (seconds
per image), so it is used to build a template's lookup table (calibration.py)
and to check the fast renderer, not for batches.

The re-composite is restricted to the area the smart objects cover and
pasted over base.png, a full render of the template made once.
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import numpy as np
from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import Layer as PsdLayer

from ..template.spec import TemplateSpec
from . import geometry, placement


class ExactRenderer:
    """Loads one template's PSD and composites any content into it."""

    def __init__(self, psd_path: str | Path, template_dir: str | Path):
        self.template_dir = Path(template_dir)
        self.spec = TemplateSpec.from_dict(
            json.loads((self.template_dir / "template.json").read_text()))

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.psd = PSDImage.open(psd_path)

        layers = {layer.layer_id: layer for layer in self.psd.descendants()}
        self.targets = [(so, layers[so.layer_id]) for so in placement.targets(self.spec)]
        self.viewport = placement.viewport(self.spec)
        # Must happen before the cropping below, which leaves the layers
        # unable to draw anything outside the viewport.
        self._base = self._load_base()

        # Every composite re-reads the same layers; decode the part of each
        # that falls inside the viewport once, here, instead of per call.
        target_ids = {so.layer_id for so in self.spec.smart_objects}
        for layer in layers.values():
            if layer.kind == "pixel" and layer.has_pixels() and layer.layer_id not in target_ids:
                _crop_to(layer, self.viewport)

    def render(self, artwork: Image.Image, margin: float = 0.0) -> Image.Image:
        for so, layer in self.targets:
            _replace_pixels(layer, *placement.place_artwork(so, artwork, margin))
        out = self._base.copy()
        out.paste(Image.fromarray(self.composite_viewport()), self.viewport[:2])
        return out

    def fill_targets(self, value: float | None) -> None:
        """Fill every target with flat grey value (0..1), or empty it (None)."""
        for so, layer in self.targets:
            left, top, right, bottom = geometry.bounds(so.quad)
            box = (int(np.floor(left)), int(np.floor(top)),
                   int(np.ceil(right)), int(np.ceil(bottom)))
            h, w = box[3] - box[1], box[2] - box[0]
            color = np.full((h, w, 3), value or 0.0, np.float32)
            shape = np.full((h, w, 1), 0.0 if value is None else 1.0, np.float32)
            _replace_pixels(layer, color, shape, box)

    def composite_viewport(self) -> np.ndarray:
        """The viewport as 8-bit RGB (h, w, 3) with the current target pixels."""
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            region = self.psd.composite(viewport=self.viewport, force=True)
        return np.asarray(region.convert("RGB"))

    def _load_base(self) -> Image.Image:
        """Full psd-tools render of the template, made once and cached.

        Using the same engine for the base and the re-rendered region keeps
        the seam between them invisible.
        """
        path = self.template_dir / "base.png"
        if not path.exists():
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self.psd.composite(force=True).convert("RGB").save(path)
        return Image.open(path).convert("RGB")


# psd-tools reads a layer's position from read-only properties and its pixels
# from numpy(). These helpers swap the layer's class for a same-named subclass
# that serves position and pixels from arrays we supply instead. Keeping the
# class name keeps layer.kind unchanged.

_SUBCLASSES: dict[type, type] = {}


def _override(layer: PsdLayer) -> None:
    cls = type(layer)
    if cls not in _SUBCLASSES.values():
        if cls not in _SUBCLASSES:
            def numpy(self, channel=None, real_mask=True):
                if channel in self._bf_arrays:
                    return self._bf_arrays[channel]
                return cls.numpy(self, channel, real_mask)

            _SUBCLASSES[cls] = type(cls.__name__, (cls,), {
                "left": property(lambda self: self._bf_box[0]),
                "top": property(lambda self: self._bf_box[1]),
                "right": property(lambda self: self._bf_box[2]),
                "bottom": property(lambda self: self._bf_box[3]),
                "numpy": numpy,
            })
        layer.__class__ = _SUBCLASSES[cls]
    layer._invalidate_bbox()


def _replace_pixels(layer: PsdLayer, color: np.ndarray, shape: np.ndarray,
                    box: tuple[int, int, int, int]) -> None:
    layer._bf_box = box
    layer._bf_arrays = {"color": color, "shape": shape}
    _override(layer)


def _crop_to(layer: PsdLayer, viewport: tuple[int, int, int, int]) -> None:
    box = geometry.intersect(layer.bbox, viewport)
    if box[0] >= box[2] or box[1] >= box[3]:
        return
    x0, y0 = box[0] - layer.left, box[1] - layer.top
    x1, y1 = box[2] - layer.left, box[3] - layer.top
    arrays = {}
    for channel in ("color", "shape"):
        values = layer.numpy(channel)
        if values is not None:
            arrays[channel] = np.ascontiguousarray(values[y0:y1, x0:x1])
    _replace_pixels(layer, arrays.get("color"), arrays.get("shape"), box)
