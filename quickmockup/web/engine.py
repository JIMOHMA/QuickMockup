"""Background work: preparing uploaded templates and rendering batches.

Both are CPU-heavy, so they run in worker processes and the API stays
responsive. Templates are prepared one at a time in their own process
(psd-tools is memory-hungry). Batches run one after another on a long-lived
render pool, so each worker keeps the templates it has loaded.
"""

from __future__ import annotations

import logging
import os
import queue
import shutil
import threading
import time
import zipfile
from concurrent.futures import Future, ProcessPoolExecutor
from pathlib import Path

from ..pipeline import prepare_template
from ..render import Job, render_batch
from ..render.batch import PARTIAL_SUFFIX
from .storage import Store, now

log = logging.getLogger(__name__)

MAX_REPORTED_ERRORS = 50


class Engine:
    def __init__(self, store: Store, render_workers: int | None = None):
        self.store = store
        self.render_workers = render_workers or os.cpu_count() or 1
        self.prepare_pool = ProcessPoolExecutor(max_workers=1)
        self.render_pool = ProcessPoolExecutor(max_workers=self.render_workers)
        self.batches: queue.Queue[str | None] = queue.Queue()
        self.thread = threading.Thread(target=self._batch_loop, name="batches", daemon=True)
        self.thread.start()

    def resume(self) -> None:
        """Pick up work that was in flight when the server last stopped."""
        for record in self.store.list("templates"):
            if record["status"] == "preparing":
                self.prepare(record["id"])
        for record in sorted(self.store.list("batches"), key=lambda r: r["created"]):
            if record["status"] in ("queued", "running"):
                self.store.update("batches", record["id"], status="queued")
                self.batches.put(record["id"])

    def shutdown(self) -> None:
        self.batches.put(None)
        self.thread.join(timeout=5)
        self.prepare_pool.shutdown(cancel_futures=True)
        self.render_pool.shutdown(cancel_futures=True)

    # Templates

    def prepare(self, template_id: str) -> None:
        template_dir = self.store.dir("templates", template_id)
        future = self.prepare_pool.submit(
            prepare_template, template_dir / "source.psd", template_dir)
        future.add_done_callback(lambda f: self._prepared(template_id, f))

    def _prepared(self, template_id: str, future: Future) -> None:
        try:
            spec = future.result()
        except Exception as exc:
            log.warning("template %s failed: %s", template_id, exc)
            self.store.update("templates", template_id, status="failed",
                              error=str(exc) or type(exc).__name__)
            return
        self.store.update("templates", template_id, status="ready", error=None,
                          width=spec.width, height=spec.height, warnings=spec.warnings,
                          smart_objects=[so.name for so in spec.smart_objects
                                         if so.effectively_visible])

    # Batches

    def submit(self, batch_id: str) -> None:
        self.batches.put(batch_id)

    def _batch_loop(self) -> None:
        while (batch_id := self.batches.get()) is not None:
            try:
                self._run_batch(batch_id)
            except Exception as exc:
                log.exception("batch %s crashed", batch_id)
                self.store.update("batches", batch_id, status="failed",
                                  error=f"{type(exc).__name__}: {exc}", finished=now())

    def _run_batch(self, batch_id: str) -> None:
        record = self.store.get("batches", batch_id)
        if record is None:  # deleted while queued
            return
        batch_dir = self.store.dir("batches", batch_id)
        outputs = batch_dir / "outputs"
        shutil.rmtree(outputs, ignore_errors=True)
        shutil.rmtree(batch_dir / "thumbnails", ignore_errors=True)
        (batch_dir / "batch.zip").unlink(missing_ok=True)

        jobs, names = self._jobs(record, outputs)
        self.store.update("batches", batch_id, status="running", started=now(),
                          completed=0, failed=0, errors=[])
        started = time.perf_counter()
        completed, failed, errors = 0, 0, []
        for result in render_batch(jobs, self.render_workers, self.render_pool):
            if result.error:
                failed += 1
                if len(errors) < MAX_REPORTED_ERRORS:
                    template_id, artwork_id = names[result.job.output]
                    errors.append({"template_id": template_id, "artwork_id": artwork_id,
                                   "error": result.error})
            else:
                completed += 1
            self.store.update("batches", batch_id, completed=completed, failed=failed,
                              errors=errors)

        if completed:
            _zip(outputs, batch_dir / "batch.zip")
        self.store.update("batches", batch_id, finished=now(),
                          seconds=round(time.perf_counter() - started, 2),
                          status="done" if completed else "failed")

    def _jobs(self, record: dict, outputs: Path) -> tuple[list[Job], dict[Path, tuple]]:
        templates = [self.store.get("templates", t) for t in record["template_ids"]]
        artworks = [self.store.get("artworks", a) for a in record["artwork_ids"]]
        template_names = _unique_names([Path(t["filename"]).stem for t in templates])
        artwork_names = _unique_names([Path(a["filename"]).stem for a in artworks])

        jobs, names = [], {}
        for template, template_name in zip(templates, template_names):
            for artwork, artwork_name in zip(artworks, artwork_names):
                output = outputs / template_name / f"{artwork_name}.{record['format']}"
                jobs.append(Job(
                    template_dir=self.store.dir("templates", template["id"]),
                    artwork=self.store.dir("artworks", artwork["id"]) / artwork["stored_as"],
                    output=output,
                    margin=record["margin"],
                ))
                names[output] = (template["id"], artwork["id"])
        return jobs, names


def _unique_names(names: list[str]) -> list[str]:
    """Same names get -2, -3, ... so outputs never overwrite each other."""
    used: set[str] = set()
    unique = []
    for name in names:
        name = "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip(" .")
        candidate, n = name or "file", 1
        while candidate in used:
            n += 1
            candidate = f"{name or 'file'}-{n}"
        used.add(candidate)
        unique.append(candidate)
    return unique


def _zip(outputs: Path, destination: Path) -> None:
    tmp = destination.with_suffix(".zip.tmp")
    # PNG and JPEG are already compressed; storing is as small and much faster.
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as archive:
        for path in sorted(outputs.rglob("*")):
            if path.is_file() and path.suffix != PARTIAL_SUFFIX:
                archive.write(path, path.relative_to(outputs))
    os.replace(tmp, destination)
