"""Fast rendering from a template's lookup table (see calibration.py).

Needs only the template directory, not the PSD, so batch workers stay light.
The lookup arrays are memory-mapped, so workers rendering the same template
share one copy through the OS page cache.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image

from ..template.spec import TemplateSpec
from . import placement


class FastRenderer:
    def __init__(self, template_dir: str | Path):
        template_dir = Path(template_dir)
        self.spec = TemplateSpec.from_dict(
            json.loads((template_dir / "template.json").read_text()))
        self.viewport = placement.viewport(self.spec)
        self.base = Image.open(template_dir / "base.png").convert("RGB")
        self.response = np.load(template_dir / "response.npy", mmap_mode="r")
        self.empty = np.load(template_dir / "empty.npy").astype(np.float32)

    def render(self, artwork: Image.Image, margin: float = 0.0) -> Image.Image:
        color, alpha = placement.place_on_viewport(self.spec, artwork, margin)
        region = self.lookup(color, alpha)
        out = self.base.copy()
        out.paste(Image.fromarray(region), self.viewport[:2])
        return out

    def lookup(self, color: np.ndarray, alpha: np.ndarray) -> np.ndarray:
        """Viewport output for float color (h, w, 3) at coverage (h, w, 1).

        Each channel is interpolated between the two calibrated grey levels
        around it. Partly covered pixels mix the result with the empty
        template, which is exact for normal-blended layers above and close
        for the rest; only anti-aliased edges are partly covered.
        """
        steps = self.response.shape[0] - 1
        x = np.clip(color, 0.0, 1.0) * steps
        index = np.minimum(x.astype(np.intp), steps - 1)
        frac = x - index
        low = np.take_along_axis(self.response, index[None], 0)[0].astype(np.float32)
        high = np.take_along_axis(self.response, index[None] + 1, 0)[0].astype(np.float32)
        filled = low + (high - low) * frac
        out = alpha * filled + (1.0 - alpha) * self.empty
        return np.clip(out + 0.5, 0, 255).astype(np.uint8)
