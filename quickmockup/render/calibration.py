"""Build a template's lookup table, once, when the template is uploaded.

Every layer above the smart objects is fixed, so each output pixel in the
viewport depends only on the artwork colour that lands on it. Rendering the
template exactly with the smart objects filled flat grey at LEVELS evenly
spaced values records, for every pixel and channel, how input maps to
output. The fast renderer interpolates between those recordings instead of
re-compositing.

Written to the template directory:
  base.png          full render of the template (the area outside the viewport)
  response.npy      uint8 (LEVELS, h, w, 3): viewport output per grey level
  empty.npy         uint8 (h, w, 3): viewport output with the smart objects empty
  calibration.json  what the above was made from, to detect staleness
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .exact import ExactRenderer

CALIBRATION_VERSION = 1
LEVELS = 9


def is_calibrated(template_dir: str | Path) -> bool:
    template_dir = Path(template_dir)
    meta_path = template_dir / "calibration.json"
    if not meta_path.exists():
        return False
    meta = json.loads(meta_path.read_text())
    spec = json.loads((template_dir / "template.json").read_text())
    return (meta.get("version") == CALIBRATION_VERSION
            and meta.get("sha256") == spec["sha256"]
            and all((template_dir / name).exists()
                    for name in ("base.png", "response.npy", "empty.npy")))


def calibrate(psd_path: str | Path, template_dir: str | Path) -> None:
    template_dir = Path(template_dir)
    started = time.perf_counter()
    (template_dir / "base.png").unlink(missing_ok=True)
    renderer = ExactRenderer(psd_path, template_dir)  # renders base.png

    levels = np.linspace(0.0, 1.0, LEVELS)
    response = []
    for value in levels:
        renderer.fill_targets(float(value))
        response.append(renderer.composite_viewport())
    renderer.fill_targets(None)
    empty = renderer.composite_viewport()

    np.save(template_dir / "response.npy", np.stack(response))
    np.save(template_dir / "empty.npy", empty)
    (template_dir / "calibration.json").write_text(json.dumps({
        "version": CALIBRATION_VERSION,
        "sha256": renderer.spec.sha256,
        "levels": LEVELS,
        "viewport": renderer.viewport,
        "seconds": round(time.perf_counter() - started, 1),
    }, indent=2))
