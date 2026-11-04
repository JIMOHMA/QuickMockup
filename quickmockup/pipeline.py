"""Template preparation shared by the CLI and the web backend."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import ImageDraw

from .render import calibrate, is_calibrated
from .template import TemplateSpec, parse_template, render_preview


class TemplateRejected(ValueError):
    """The PSD can't be used as a template."""


def inspect_template(psd_path: Path, template_dir: Path) -> TemplateSpec:
    """Write template.json, preview.png and placements.png."""
    spec = parse_template(psd_path)
    template_dir.mkdir(parents=True, exist_ok=True)
    (template_dir / "template.json").write_text(json.dumps(spec.to_dict(), indent=2))

    preview = render_preview(psd_path).convert("RGB")
    preview.save(template_dir / "preview.png")

    draw = ImageDraw.Draw(preview)
    line = max(2, preview.width // 400)
    for so in spec.smart_objects:
        draw.polygon(so.quad, outline=(255, 0, 80), width=line)
        for x, y in so.quad:
            draw.ellipse((x - 3 * line, y - 3 * line, x + 3 * line, y + 3 * line),
                         fill=(255, 0, 80))
    preview.save(template_dir / "placements.png")
    return spec


def check_usable(spec: TemplateSpec) -> None:
    problems = []
    if spec.color_mode != "RGB":
        problems.append(f"colour mode is {spec.color_mode}; only RGB is supported")
    if spec.bit_depth != 8:
        problems.append(f"bit depth is {spec.bit_depth}; only 8-bit is supported")
    if not any(so.effectively_visible for so in spec.smart_objects):
        problems.append("there is no visible smart object to place artwork into")
    if any(so.linked for so in spec.smart_objects if so.effectively_visible):
        problems.append("a smart object is linked to an external file; embed it instead")
    if problems:
        raise TemplateRejected("; ".join(problems))


def prepare_template(psd_path: Path, template_dir: Path) -> TemplateSpec:
    """Everything done once per template so rendering it is fast."""
    if (template_dir / "template.json").exists():
        spec = TemplateSpec.from_dict(json.loads((template_dir / "template.json").read_text()))
    else:
        spec = inspect_template(psd_path, template_dir)
    check_usable(spec)
    if not is_calibrated(template_dir):
        calibrate(psd_path, template_dir)
    return spec
