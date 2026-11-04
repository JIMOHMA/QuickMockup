"""The template spec: everything the renderer needs to know about a PSD template.

This is the contract between ingestion (parse once, on upload) and rendering
(run per artwork). It is serialised to template.json and stored alongside the
template so a template can be reused across many batches without reopening
the PSD.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

SPEC_VERSION = 1

# Points are (x, y) in document pixels, ordered top-left, top-right,
# bottom-right, bottom-left (the order Photoshop stores them in).
Quad = list[tuple[float, float]]
BBox = tuple[int, int, int, int]  # left, top, right, bottom


@dataclass
class Mask:
    owner: str  # path of the layer or group the mask belongs to
    bbox: BBox
    disabled: bool
    # True when everything outside bbox is hidden, so bbox bounds what shows.
    hides_outside: bool


@dataclass
class Layer:
    id: int
    name: str
    path: str
    kind: str
    visible: bool  # its own eye toggle
    effectively_visible: bool  # visible and every ancestor visible
    blend_mode: str
    opacity: float  # 0..1
    clipping: bool
    bbox: BBox
    has_mask: bool
    children: list[Layer] = field(default_factory=list)


@dataclass
class SmartObject:
    layer_id: int
    name: str
    path: str
    effectively_visible: bool
    # Size of the embedded document the artwork replaces.
    content_width: int
    content_height: int
    # Where those content corners land on the canvas. Feed into a homography.
    quad: Quad
    is_axis_aligned: bool
    warp_style: str  # "warpNone" when there is no mesh/arc warp
    linked: bool  # external file rather than embedded data
    blend_mode: str
    opacity: float
    # Masks on this layer or its ancestor groups that clip the artwork.
    clip_masks: list[Mask] = field(default_factory=list)
    # Visible layers painted after this one whose bounds overlap it and whose
    # result depends on the pixels below (non-normal blends, adjustments).
    # These can't be pre-flattened into a plain overlay.
    interacting_layers_above: list[str] = field(default_factory=list)


@dataclass
class TemplateSpec:
    spec_version: int
    source_file: str
    sha256: str
    width: int
    height: int
    color_mode: str
    bit_depth: int
    smart_objects: list[SmartObject]
    layers: list[Layer]  # bottom to top, as painted
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TemplateSpec:
        def layer(d: dict[str, Any]) -> Layer:
            return Layer(**{**d, "bbox": tuple(d["bbox"]),
                            "children": [layer(c) for c in d["children"]]})

        def smart_object(d: dict[str, Any]) -> SmartObject:
            return SmartObject(**{
                **d,
                "quad": [tuple(p) for p in d["quad"]],
                "clip_masks": [Mask(**{**m, "bbox": tuple(m["bbox"])})
                               for m in d["clip_masks"]],
            })

        return cls(**{
            **data,
            "smart_objects": [smart_object(s) for s in data["smart_objects"]],
            "layers": [layer(l) for l in data["layers"]],
        })
