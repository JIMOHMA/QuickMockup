import importlib

from .batch import Job, Result, render_batch, save
from .fast import FastRenderer

__all__ = ["ExactRenderer", "FastRenderer", "Job", "Result",
           "calibrate", "is_calibrated", "render_batch", "save"]


def __getattr__(name):
    # The exact renderer and calibration pull in psd-tools and scipy; batch
    # workers only render from lookup tables, so import those on demand.
    if name == "ExactRenderer":
        return importlib.import_module(".exact", __name__).ExactRenderer
    if name in ("calibrate", "is_calibrated"):
        return getattr(importlib.import_module(".calibration", __name__), name)
    raise AttributeError(name)
