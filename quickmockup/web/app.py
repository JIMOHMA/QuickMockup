"""HTTP API.

    POST   /templates                upload a PSD; prepared in the background
    GET    /templates                all templates
    GET    /templates/{id}           one template (status: preparing | ready | failed)
    GET    /templates/{id}/preview   flattened template, ?placements=true outlines the slots
    GET    /templates/{id}/thumbnail small preview, same ?placements option
    DELETE /templates/{id}

    POST   /artworks                 upload one or more images
    GET    /artworks
    GET    /artworks/{id}
    GET    /artworks/{id}/thumbnail
    DELETE /artworks/{id}

    POST   /batches                  render artworks x templates
    GET    /batches
    GET    /batches/{id}             status: queued | running | done | failed, with progress
    GET    /batches/{id}/files       output paths
    GET    /batches/{id}/files/{path}
    GET    /batches/{id}/thumbnails/{path}
    GET    /batches/{id}/download    every output as a zip
    DELETE /batches/{id}

    GET    /                         the web frontend (static/)
"""

from __future__ import annotations

import hashlib
import os
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import BinaryIO, Literal

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from ..render.batch import PARTIAL_SUFFIX
from .engine import Engine
from .storage import Store, new_id, now

Image.MAX_IMAGE_PIXELS = None  # uploads are size-checked in _check_image

MAX_PSD_BYTES = 2 * 1024**3
MAX_ARTWORK_BYTES = 300 * 1024**2
MAX_ARTWORK_PIXELS = 20_000 * 20_000
MAX_JOBS_PER_BATCH = 10_000
ARTWORK_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp", "TIFF": "tif"}
ACTIVE_BATCH = ("queued", "running")
THUMBNAIL_SIZE = 640
STATIC = Path(__file__).parent / "static"


class BatchRequest(BaseModel):
    template_ids: list[str] = Field(min_length=1, max_length=200)
    artwork_ids: list[str] = Field(min_length=1, max_length=5000)
    margin: float = Field(0.0, ge=0.0, le=0.4,
                          description="free space on every side, as a fraction of the shorter side")
    format: Literal["jpg", "png"] = "jpg"


def create_app(data_dir: str | Path, render_workers: int | None = None) -> FastAPI:
    store = Store(data_dir)
    engine: Engine | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        nonlocal engine
        engine = Engine(store, render_workers)
        engine.resume()
        yield
        engine.shutdown()

    app = FastAPI(title="QuickMockup", lifespan=lifespan)

    def found(kind: str, item_id: str) -> dict:
        record = store.get(kind, item_id)
        if record is None:
            raise HTTPException(404, f"{kind[:-1]} {item_id} not found")
        return record

    def in_active_batch(field: str, item_id: str) -> bool:
        return any(item_id in batch[field] for batch in store.list("batches")
                   if batch["status"] in ACTIVE_BATCH)

    def thumbnail(source: Path, destination: Path) -> FileResponse:
        """A small WebP of source, made on first request and kept at destination."""
        if not destination.exists():
            tmp = store.tmp_path()
            try:
                with Image.open(source) as image:
                    image.draft("RGB", (THUMBNAIL_SIZE, THUMBNAIL_SIZE))  # fast JPEG decode
                    image.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE))
                    if image.mode not in ("RGB", "RGBA"):
                        image = image.convert("RGBA")
                    image.save(tmp, "WEBP", quality=82)
                os.replace(tmp, destination)
            finally:
                tmp.unlink(missing_ok=True)
        return FileResponse(destination, media_type="image/webp")

    # Frontend

    @app.get("/", include_in_schema=False)
    def frontend():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # Templates

    @app.post("/templates", status_code=202)
    def upload_template(file: UploadFile = File(...)):
        if Path(file.filename or "").suffix.lower() not in (".psd", ".psb"):
            raise HTTPException(400, "upload a .psd or .psb file")
        tmp = store.tmp_path()
        try:
            digest, size = _save_upload(file.file, tmp, MAX_PSD_BYTES)
            with tmp.open("rb") as f:
                if f.read(4) != b"8BPS":
                    raise HTTPException(400, f"{file.filename} is not a Photoshop document")

            # The same PSD uploaded twice is the same template: reuse it.
            template_id = digest[:16]
            with store.lock:
                existing = store.get("templates", template_id)
                if existing and existing["status"] in ("preparing", "ready"):
                    return JSONResponse(existing, status_code=200)
                directory = store.dir("templates", template_id)
                directory.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, directory / "source.psd")
                record = store.put("templates", {
                    "id": template_id, "filename": file.filename, "bytes": size,
                    "sha256": digest, "status": "preparing", "error": None,
                    "created": now(),
                })
            engine.prepare(template_id)
            return record
        finally:
            tmp.unlink(missing_ok=True)

    @app.get("/templates")
    def list_templates():
        return store.list("templates")

    @app.get("/templates/{template_id}")
    def get_template(template_id: str):
        return found("templates", template_id)

    @app.get("/templates/{template_id}/preview")
    def template_preview(template_id: str, placements: bool = False):
        found("templates", template_id)
        name = "placements.png" if placements else "preview.png"
        path = store.dir("templates", template_id) / name
        if not path.exists():
            raise HTTPException(409, "preview not ready yet")
        return FileResponse(path, media_type="image/png")

    @app.get("/templates/{template_id}/thumbnail")
    def template_thumbnail(template_id: str, placements: bool = False):
        found("templates", template_id)
        name = "placements" if placements else "preview"
        path = store.dir("templates", template_id) / f"{name}.png"
        if not path.exists():
            raise HTTPException(409, "preview not ready yet")
        return thumbnail(path, path.with_name(f"{name}.thumb.webp"))

    @app.delete("/templates/{template_id}", status_code=204)
    def delete_template(template_id: str):
        record = found("templates", template_id)
        if record["status"] == "preparing":
            raise HTTPException(409, "template is still being prepared")
        if in_active_batch("template_ids", template_id):
            raise HTTPException(409, "template is used by a batch in progress")
        store.delete("templates", template_id)

    # Artworks

    @app.post("/artworks", status_code=201)
    def upload_artworks(files: list[UploadFile] = File(...)):
        accepted, rejected = [], []
        for file in files:
            tmp = store.tmp_path()
            try:
                _, size = _save_upload(file.file, tmp, MAX_ARTWORK_BYTES)
                image_format, width, height, mode = _check_image(tmp)
                artwork_id = new_id()
                stored_as = f"original.{ARTWORK_FORMATS[image_format]}"
                directory = store.dir("artworks", artwork_id)
                directory.mkdir(parents=True)
                os.replace(tmp, directory / stored_as)
                accepted.append(store.put("artworks", {
                    "id": artwork_id, "filename": file.filename, "stored_as": stored_as,
                    "format": image_format, "width": width, "height": height,
                    "has_alpha": "A" in mode or "transparency" in mode, "bytes": size,
                    "created": now(),
                }))
            except HTTPException as exc:
                rejected.append({"filename": file.filename, "error": exc.detail})
            finally:
                tmp.unlink(missing_ok=True)
        if not accepted:
            raise HTTPException(400, {"rejected": rejected})
        return {"artworks": accepted, "rejected": rejected}

    @app.get("/artworks")
    def list_artworks():
        return store.list("artworks")

    @app.get("/artworks/{artwork_id}")
    def get_artwork(artwork_id: str):
        return found("artworks", artwork_id)

    @app.get("/artworks/{artwork_id}/thumbnail")
    def artwork_thumbnail(artwork_id: str):
        record = found("artworks", artwork_id)
        directory = store.dir("artworks", artwork_id)
        return thumbnail(directory / record["stored_as"], directory / "thumb.webp")

    @app.delete("/artworks/{artwork_id}", status_code=204)
    def delete_artwork(artwork_id: str):
        found("artworks", artwork_id)
        if in_active_batch("artwork_ids", artwork_id):
            raise HTTPException(409, "artwork is used by a batch in progress")
        store.delete("artworks", artwork_id)

    # Batches

    @app.post("/batches", status_code=202)
    def create_batch(request: BatchRequest):
        template_ids = list(dict.fromkeys(request.template_ids))
        artwork_ids = list(dict.fromkeys(request.artwork_ids))
        for template_id in template_ids:
            template = found("templates", template_id)
            if template["status"] != "ready":
                raise HTTPException(409, f"template {template_id} is {template['status']}")
        for artwork_id in artwork_ids:
            found("artworks", artwork_id)
        total = len(template_ids) * len(artwork_ids)
        if total > MAX_JOBS_PER_BATCH:
            raise HTTPException(400, f"{total} outputs requested; the limit is "
                                     f"{MAX_JOBS_PER_BATCH} per batch")
        record = store.put("batches", {
            "id": new_id(), "status": "queued", "created": now(),
            "template_ids": template_ids, "artwork_ids": artwork_ids,
            "margin": request.margin, "format": request.format,
            "total": total, "completed": 0, "failed": 0, "errors": [],
            "started": None, "finished": None, "seconds": None, "error": None,
        })
        engine.submit(record["id"])
        return record

    @app.get("/batches")
    def list_batches():
        return store.list("batches")

    @app.get("/batches/{batch_id}")
    def get_batch(batch_id: str):
        return found("batches", batch_id)

    @app.get("/batches/{batch_id}/files")
    def list_batch_files(batch_id: str):
        found("batches", batch_id)
        outputs = store.dir("batches", batch_id) / "outputs"
        if not outputs.exists():
            return []
        return sorted(str(p.relative_to(outputs)) for p in outputs.rglob("*")
                      if p.is_file() and p.suffix != PARTIAL_SUFFIX)

    def batch_file(batch_id: str, path: str) -> Path:
        found("batches", batch_id)
        outputs = (store.dir("batches", batch_id) / "outputs").resolve()
        target = (outputs / path).resolve()
        if not target.is_relative_to(outputs) or not target.is_file():
            raise HTTPException(404, "file not found")
        return target

    @app.get("/batches/{batch_id}/files/{path:path}")
    def get_batch_file(batch_id: str, path: str):
        return FileResponse(batch_file(batch_id, path))

    @app.get("/batches/{batch_id}/thumbnails/{path:path}")
    def get_batch_thumbnail(batch_id: str, path: str):
        target = batch_file(batch_id, path)
        # Kept outside outputs/ so they stay out of the file list and the zip.
        relative = target.relative_to((store.dir("batches", batch_id) / "outputs").resolve())
        thumbs = store.dir("batches", batch_id) / "thumbnails" / relative.parent
        thumbs.mkdir(parents=True, exist_ok=True)
        return thumbnail(target, thumbs / f"{target.name}.webp")

    @app.get("/batches/{batch_id}/download")
    def download_batch(batch_id: str):
        record = found("batches", batch_id)
        archive = store.dir("batches", batch_id) / "batch.zip"
        if record["status"] != "done" or not archive.exists():
            raise HTTPException(409, f"batch is {record['status']}")
        return FileResponse(archive, media_type="application/zip",
                            filename=f"quickmockup-{batch_id}.zip")

    @app.delete("/batches/{batch_id}", status_code=204)
    def delete_batch(batch_id: str):
        record = found("batches", batch_id)
        if record["status"] == "running":
            raise HTTPException(409, "batch is running")
        store.delete("batches", batch_id)

    return app


def _save_upload(source: BinaryIO, destination: Path, limit: int) -> tuple[str, int]:
    """Copy an upload to disk, enforcing a size limit. Returns sha256 and size."""
    digest, size = hashlib.sha256(), 0
    with destination.open("wb") as out:
        while chunk := source.read(1 << 20):
            size += len(chunk)
            if size > limit:
                raise HTTPException(413, f"file is larger than {limit // 1024**2} MB")
            digest.update(chunk)
            out.write(chunk)
    if size == 0:
        raise HTTPException(400, "file is empty")
    return digest.hexdigest(), size


def _check_image(path: Path) -> tuple[str, int, int, str]:
    try:
        with Image.open(path) as image:
            image_format, (width, height), mode = image.format, image.size, image.mode
            if width * height > MAX_ARTWORK_PIXELS:
                raise HTTPException(400, f"image is {width}x{height}; too many pixels")
            image.verify()
            mode += "transparency" if "transparency" in image.info else ""
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "not a readable image") from None
    if image_format not in ARTWORK_FORMATS:
        raise HTTPException(400, f"{image_format} images are not supported; "
                                 f"use {', '.join(ARTWORK_FORMATS)}")
    return image_format, width, height, mode
