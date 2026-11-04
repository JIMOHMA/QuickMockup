import importlib

from .spec import TemplateSpec

__all__ = ["TemplateSpec", "parse_template", "render_preview"]


def __getattr__(name):
    # The parser pulls in psd-tools; renderers only need the spec.
    if name in ("parse_template", "render_preview"):
        return getattr(importlib.import_module(".parser", __name__), name)
    raise AttributeError(name)
