"""The fast renderer must match the exact psd-tools render.

Slow (an exact composite per case) and needs the sample files, so it is
skipped when they are absent. Run with: pytest -m slow
"""

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from quickmockup.render import ExactRenderer, FastRenderer, calibrate, is_calibrated
from quickmockup.render import placement
from quickmockup.render.exact import _replace_pixels
from quickmockup.template import parse_template

ROOT = Path(__file__).resolve().parent.parent
PSD = ROOT / "PSDs" / "Scene-5.psd"
ARTWORK = ROOT / "artWork" / "design 1.png"

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(not (PSD.exists() and ARTWORK.exists()), reason="sample files missing"),
]


@pytest.fixture(scope="module")
def template_dir():
    template_dir = ROOT / "output" / "templates" / PSD.stem
    if not (template_dir / "template.json").exists():
        template_dir.mkdir(parents=True, exist_ok=True)
        (template_dir / "template.json").write_text(
            json.dumps(parse_template(PSD).to_dict()))
    if not is_calibrated(template_dir):
        calibrate(PSD, template_dir)
    return template_dir


@pytest.fixture(scope="module")
def renderers(template_dir):
    return ExactRenderer(PSD, template_dir), FastRenderer(template_dir)


def _viewport_error(renderers, artwork, margin=0.0):
    exact, fast = renderers
    for so, layer in exact.targets:
        _replace_pixels(layer, *placement.place_artwork(so, artwork, margin))
    want = exact.composite_viewport().astype(np.float32)
    got = fast.lookup(*placement.place_on_viewport(fast.spec, artwork, margin))
    return np.abs(got.astype(np.float32) - want)


def test_real_artwork_matches(renderers):
    error = _viewport_error(renderers, Image.open(ARTWORK))
    assert error.mean() < 0.5
    assert np.percentile(error, 99) <= 3


def test_artwork_with_margin_and_transparency_matches(renderers):
    art = Image.new("RGBA", (1200, 600), (0, 0, 0, 0))
    art.paste((200, 40, 40, 255), (100, 100, 1100, 500))
    error = _viewport_error(renderers, art, margin=0.05)
    assert error.mean() < 0.5
    assert np.percentile(error, 99) <= 3


@pytest.mark.parametrize("psd", sorted((ROOT / "PSDs").glob("*.psd")), ids=lambda p: p.stem)
def test_base_matches_photoshop_preview(psd):
    """base.png must be the whole template, not just the area around the frame."""
    from psd_tools import PSDImage

    template_dir = ROOT / "output" / "templates" / psd.stem
    if not (template_dir / "template.json").exists():
        template_dir.mkdir(parents=True, exist_ok=True)
        (template_dir / "template.json").write_text(
            json.dumps(parse_template(psd).to_dict()))
    if not is_calibrated(template_dir):
        calibrate(psd, template_dir)
    base = np.asarray(Image.open(template_dir / "base.png").convert("RGB"), np.float32)
    preview = np.asarray(PSDImage.open(psd).topil().convert("RGB"), np.float32)
    assert np.abs(base - preview).mean() < 3


def test_outside_viewport_is_base(renderers, template_dir):
    _, fast = renderers
    out = np.asarray(fast.render(Image.open(ARTWORK)))
    base = np.asarray(Image.open(template_dir / "base.png").convert("RGB"))
    x0, y0, x1, y1 = fast.viewport
    out, base = out.copy(), base.copy()
    out[y0:y1, x0:x1] = base[y0:y1, x0:x1] = 0
    assert np.array_equal(out, base)
