"""Render many artworks across many templates on every CPU core."""

from __future__ import annotations

import math
import os
import time
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from .fast import FastRenderer
from .placement import prepare_artwork


@dataclass(frozen=True)
class Job:
    template_dir: Path
    artwork: Path
    output: Path
    margin: float = 0.0


@dataclass(frozen=True)
class Result:
    job: Job
    seconds: float
    error: str | None = None


PARTIAL_SUFFIX = ".part"


def save(image: Image.Image, path: Path) -> None:
    """Write via a .part file, so a half-written output is never visible."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + PARTIAL_SUFFIX)
    if path.suffix.lower() in (".jpg", ".jpeg"):
        image.save(tmp, "JPEG", quality=92, subsampling=0)
    else:
        image.save(tmp, "PNG", compress_level=1)
    os.replace(tmp, path)


def render_batch(jobs: list[Job], workers: int | None = None,
                 pool: ProcessPoolExecutor | None = None) -> Iterator[Result]:
    """Yield Results as each group of jobs finishes.

    Decoding a large artwork costs about as much as rendering it, so jobs for
    the same artwork are kept together and the artwork is decoded once per
    group. Groups are capped in size so a single artwork going into many
    templates still spreads across every worker.

    Pass a long-lived pool (with its worker count as workers) to keep each
    worker's loaded templates between batches.
    """
    if not jobs:
        return
    workers = max(1, min(workers or os.cpu_count() or 1, len(jobs)))
    by_artwork: dict[Path, list[Job]] = {}
    for job in jobs:
        by_artwork.setdefault(job.artwork, []).append(job)
    cap = max(1, math.ceil(len(jobs) / (workers * 2)))
    groups = [group[i:i + cap] for group in by_artwork.values()
              for i in range(0, len(group), cap)]

    if pool is not None:
        for results in pool.map(_run_group, groups):
            yield from results
    elif workers == 1:
        for group in groups:
            yield from _run_group(group)
    else:
        with ProcessPoolExecutor(max_workers=workers) as own_pool:
            for results in own_pool.map(_run_group, groups):
                yield from results


_renderers: dict[Path, FastRenderer] = {}


def _run_group(jobs: list[Job]) -> list[Result]:
    results = []
    artwork = None
    for job in jobs:
        started = time.perf_counter()
        try:
            if artwork is None:
                with Image.open(job.artwork) as image:
                    artwork = prepare_artwork(image)
            renderer = _renderers.get(job.template_dir)
            if renderer is None:
                renderer = _renderers[job.template_dir] = FastRenderer(job.template_dir)
            save(renderer.render(artwork, job.margin), job.output)
        except Exception as exc:  # one bad artwork or template must not sink the batch
            results.append(Result(job, time.perf_counter() - started,
                                  f"{type(exc).__name__}: {exc}"))
            continue
        results.append(Result(job, time.perf_counter() - started))
    return results
