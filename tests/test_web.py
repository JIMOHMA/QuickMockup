"""API tests.

The quick ones exercise validation without preparing a template. The slow
one uploads Scene-5, waits for it to be prepared (~2 minutes) and runs a
batch end to end. Run it with: pytest -m slow
"""

import io
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from quickmockup.web import create_app
from quickmockup.web.engine import _unique_names

ROOT = Path(__file__).resolve().parent.parent
PSD = ROOT / "PSDs" / "Scene-5.psd"
ARTWORKS = sorted((ROOT / "artWork").glob("*.png"))


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "data", render_workers=2)) as client:
        yield client


def png_bytes(size=(64, 48), color=(200, 40, 40, 255)):
    buffer = io.BytesIO()
    Image.new("RGBA", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def wait_for(client, url, done, timeout=600):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = client.get(url).json()
        if done(record):
            return record
        time.sleep(1)
    raise TimeoutError(url)


def test_rejects_non_psd_template(client):
    response = client.post("/templates", files={"file": ("x.png", png_bytes(), "image/png")})
    assert response.status_code == 400
    response = client.post("/templates", files={"file": ("fake.psd", b"not a psd", "")})
    assert response.status_code == 400


def test_artwork_upload_keeps_good_files_and_reports_bad(client):
    response = client.post("/artworks", files=[
        ("files", ("good.png", png_bytes(), "image/png")),
        ("files", ("bad.png", b"garbage", "image/png")),
    ])
    assert response.status_code == 201
    body = response.json()
    assert [a["filename"] for a in body["artworks"]] == ["good.png"]
    assert body["artworks"][0]["width"] == 64 and body["artworks"][0]["has_alpha"]
    assert [r["filename"] for r in body["rejected"]] == ["bad.png"]
    assert len(client.get("/artworks").json()) == 1


def test_batch_needs_existing_ready_templates(client):
    artwork_id = client.post("/artworks", files=[("files", ("a.png", png_bytes(), ""))]) \
        .json()["artworks"][0]["id"]
    response = client.post("/batches", json={"template_ids": ["nope"], "artwork_ids": [artwork_id]})
    assert response.status_code == 404
    response = client.post("/batches", json={"template_ids": [], "artwork_ids": [artwork_id]})
    assert response.status_code == 422


def test_unknown_ids_and_path_escapes_are_404(client):
    assert client.get("/templates/doesnotexist").status_code == 404
    assert client.get("/batches/../../etc").status_code == 404
    assert client.get("/batches/abc/files/../../record.json").status_code == 404


def test_frontend_is_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "QuickMockup" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200


def test_artwork_thumbnail_is_small_and_cached(client):
    artwork = client.post("/artworks", files=[("files", ("big.png", png_bytes((2000, 1000)), ""))]) \
        .json()["artworks"][0]
    response = client.get(f"/artworks/{artwork['id']}/thumbnail")
    assert response.status_code == 200 and response.headers["content-type"] == "image/webp"
    assert Image.open(io.BytesIO(response.content)).size == (640, 320)
    assert client.get(f"/artworks/{artwork['id']}/thumbnail").content == response.content
    assert client.get("/artworks/nope/thumbnail").status_code == 404


def test_batch_files_hide_partial_outputs(tmp_path):
    app = create_app(tmp_path / "data", render_workers=1)
    with TestClient(app) as client:
        store_root = tmp_path / "data" / "batches" / "abc123"
        (store_root / "outputs" / "T").mkdir(parents=True)
        (store_root / "record.json").write_text(
            '{"id": "abc123", "status": "running", "created": "2026-01-01T00:00:00+00:00"}')
        Image.new("RGB", (800, 800), "red").save(store_root / "outputs" / "T" / "a.jpg")
        (store_root / "outputs" / "T" / "b.jpg.part").write_bytes(b"half")
        assert client.get("/batches/abc123/files").json() == ["T/a.jpg"]
        thumb = client.get("/batches/abc123/thumbnails/T/a.jpg")
        assert Image.open(io.BytesIO(thumb.content)).size == (640, 640)
        assert client.get("/batches/abc123/files").json() == ["T/a.jpg"]
        assert client.get("/batches/abc123/thumbnails/../record.json").status_code == 404


def test_unique_names():
    assert _unique_names(["a", "a", "a-2", "x/y", ""]) == ["a", "a-2", "a-2-2", "x_y", "file"]


@pytest.mark.slow
@pytest.mark.skipif(not (PSD.exists() and ARTWORKS), reason="sample files missing")
def test_end_to_end_scene_5(client):
    with PSD.open("rb") as f:
        response = client.post("/templates", files={"file": (PSD.name, f, "")})
    assert response.status_code == 202
    template_id = response.json()["id"]

    # Uploading the same PSD again reuses the template.
    with PSD.open("rb") as f:
        again = client.post("/templates", files={"file": (PSD.name, f, "")})
    assert again.status_code == 200 and again.json()["id"] == template_id

    template = wait_for(client, f"/templates/{template_id}",
                        lambda r: r["status"] != "preparing")
    assert template["status"] == "ready", template
    assert client.get(f"/templates/{template_id}/preview").status_code == 200

    files = [("files", (p.name, p.read_bytes(), "image/png")) for p in ARTWORKS]
    artwork_ids = [a["id"] for a in client.post("/artworks", files=files).json()["artworks"]]

    response = client.post("/batches", json={
        "template_ids": [template_id], "artwork_ids": artwork_ids, "format": "jpg"})
    assert response.status_code == 202
    batch_id = response.json()["id"]
    batch = wait_for(client, f"/batches/{batch_id}",
                     lambda r: r["status"] in ("done", "failed"))
    assert batch["status"] == "done", batch
    assert batch["completed"] == len(ARTWORKS) and batch["failed"] == 0

    listed = client.get(f"/batches/{batch_id}/files").json()
    assert listed == sorted(f"Scene-5/{p.stem}.jpg" for p in ARTWORKS)
    output = client.get(f"/batches/{batch_id}/files/{listed[0]}")
    assert Image.open(io.BytesIO(output.content)).size == (2260, 2260)

    archive = zipfile.ZipFile(io.BytesIO(client.get(f"/batches/{batch_id}/download").content))
    assert sorted(archive.namelist()) == listed

    # A template in use can't be deleted mid-batch, but can once it's done.
    assert client.delete(f"/templates/{template_id}").status_code == 204
