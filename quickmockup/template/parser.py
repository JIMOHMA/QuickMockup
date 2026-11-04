"""Read a PSD template into a TemplateSpec."""

from __future__ import annotations

import hashlib
import io
import warnings
from pathlib import Path

from psd_tools import PSDImage
from psd_tools.api.layers import Layer as PsdLayer
from psd_tools.constants import Tag

from .spec import SPEC_VERSION, BBox, Layer, Mask, Quad, SmartObject, TemplateSpec

# Layer kinds that paint pixels. Anything else psd-tools reports (curves,
# levels, brightnesscontrast, ...) is an adjustment layer.
PAINT_KINDS = {
    "pixel", "shape", "type", "smartobject", "group",
    "solidcolorfill", "gradientfill", "patternfill",
}
# Blend modes that composite as a plain "over" and so can be pre-flattened.
SIMPLE_BLENDS = {"normal", "pass_through"}


def parse_template(psd_path: str | Path) -> TemplateSpec:
    psd_path = Path(psd_path)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        psd = PSDImage.open(psd_path)

    flat = [layer for layer in psd.descendants()]
    smart_objects = [
        _smart_object(psd, layer, flat)
        for layer in flat
        if layer.kind == "smartobject"
    ]

    spec = TemplateSpec(
        spec_version=SPEC_VERSION,
        source_file=psd_path.name,
        sha256=_sha256(psd_path),
        width=psd.width,
        height=psd.height,
        color_mode=psd.color_mode.name,
        bit_depth=psd.depth,
        smart_objects=smart_objects,
        layers=[_layer(psd, layer) for layer in psd],
    )
    spec.warnings = _warnings(spec)
    return spec


def render_preview(psd_path: str | Path):
    """Photoshop's own flattened image, or a psd-tools composite if absent."""
    psd = PSDImage.open(psd_path)
    image = psd.topil() if psd.has_preview() else None
    return image or psd.composite()


def _layer(psd: PSDImage, layer: PsdLayer) -> Layer:
    return Layer(
        id=layer.layer_id,
        name=layer.name,
        path=_path(psd, layer),
        kind=layer.kind,
        visible=layer.visible,
        effectively_visible=_effectively_visible(psd, layer),
        blend_mode=_blend(layer),
        opacity=round(layer.opacity / 255, 3),
        clipping=layer.clipping,
        bbox=_bbox(psd, layer),
        has_mask=layer.mask is not None,
        children=[_layer(psd, child) for child in layer] if layer.is_group() else [],
    )


def _smart_object(psd: PSDImage, layer: PsdLayer, flat: list[PsdLayer]) -> SmartObject:
    so = layer.smart_object
    placed = _placed_descriptor(layer)

    corners = list(placed.get(b"nonAffineTransform") or so.transform_box)
    quad: Quad = [(float(corners[i]), float(corners[i + 1])) for i in range(0, 8, 2)]

    if placed and b"Sz  " in placed:
        width = int(placed[b"Sz  "][b"Wdth"])
        height = int(placed[b"Sz  "][b"Hght"])
    else:
        width, height = PSDImage.open(io.BytesIO(so.data)).size

    return SmartObject(
        layer_id=layer.layer_id,
        name=layer.name,
        path=_path(psd, layer),
        effectively_visible=_effectively_visible(psd, layer),
        content_width=width,
        content_height=height,
        quad=quad,
        is_axis_aligned=_is_axis_aligned(quad),
        warp_style=_warp_style(so),
        linked=so.kind != "data",
        blend_mode=_blend(layer),
        opacity=round(layer.opacity / 255, 3),
        clip_masks=_clip_masks(psd, layer),
        interacting_layers_above=_interacting_above(psd, layer, flat),
    )


def _placed_descriptor(layer: PsdLayer) -> dict:
    for tag in (Tag.SMART_OBJECT_LAYER_DATA1, Tag.SMART_OBJECT_LAYER_DATA2):
        if tag in layer.tagged_blocks:
            return layer.tagged_blocks.get_data(tag).data
    return {}


def _warp_style(so) -> str:
    try:
        return so.warp[b"warpStyle"].enum.decode()
    except (TypeError, KeyError, AttributeError):
        return "unknown"


def _clip_masks(psd: PSDImage, layer: PsdLayer) -> list[Mask]:
    masks = []
    node = layer
    while node is not None and node is not psd:
        if node.mask is not None:
            masks.append(Mask(
                owner=_path(psd, node),
                bbox=tuple(node.mask.bbox),
                disabled=node.mask.disabled,
                hides_outside=node.mask.background_color == 0,
            ))
        node = node.parent
    return masks


def _interacting_above(psd: PSDImage, so_layer: PsdLayer, flat: list[PsdLayer]) -> list[str]:
    so_box = _bbox(psd, so_layer)
    above = flat[flat.index(so_layer) + 1:]
    return [
        _path(psd, layer)
        for layer in above
        if not layer.is_group()
        and _effectively_visible(psd, layer)
        and _intersects(_bbox(psd, layer), so_box)
        and (layer.kind not in PAINT_KINDS or _blend(layer) not in SIMPLE_BLENDS)
    ]


def _effectively_visible(psd: PSDImage, layer: PsdLayer) -> bool:
    node = layer
    while node is not None and node is not psd:
        if not node.visible:
            return False
        node = node.parent
    return True


def _path(psd: PSDImage, layer: PsdLayer) -> str:
    names = []
    node = layer
    while node is not None and node is not psd:
        names.append(node.name)
        node = node.parent
    return "/".join(reversed(names))


def _bbox(psd: PSDImage, layer: PsdLayer) -> BBox:
    # Adjustment layers report an empty bbox but affect the whole canvas.
    if layer.kind not in PAINT_KINDS and layer.bbox == (0, 0, 0, 0):
        return (0, 0, psd.width, psd.height)
    return tuple(layer.bbox)


def _blend(layer: PsdLayer) -> str:
    return layer.blend_mode.name.lower()


def _intersects(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _is_axis_aligned(quad: Quad, tol: float = 0.5) -> bool:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = quad
    return (abs(y0 - y1) <= tol and abs(y2 - y3) <= tol
            and abs(x0 - x3) <= tol and abs(x1 - x2) <= tol)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _warnings(spec: TemplateSpec) -> list[str]:
    out = []
    if spec.color_mode != "RGB":
        out.append(f"Color mode is {spec.color_mode}; only RGB is supported.")
    if spec.bit_depth != 8:
        out.append(f"Bit depth is {spec.bit_depth}; only 8-bit is supported.")
    if not spec.smart_objects:
        out.append("No smart object found; there is nowhere to place artwork.")
    for so in spec.smart_objects:
        if not so.effectively_visible:
            out.append(f"Smart object '{so.path}' is hidden.")
        if so.linked:
            out.append(f"Smart object '{so.path}' is linked to an external file.")
        if so.warp_style not in ("warpNone", "unknown"):
            out.append(f"Smart object '{so.path}' uses warp '{so.warp_style}'; "
                       "only the 4-corner perspective is applied.")
        if so.interacting_layers_above:
            out.append(f"Smart object '{so.path}' has {len(so.interacting_layers_above)} "
                       "blend/adjustment layers above it that must be composited live.")
    return out
