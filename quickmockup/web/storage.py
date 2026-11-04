"""Where uploads, prepared templates and batch outputs live on disk.

Each template, artwork and batch is a directory holding its files and a
record.json describing it. Records are the source of truth, so state
survives restarts. Swap this for a database and object storage once there
is more than one server.

    <root>/templates/<id>/source.psd, record.json, template.json, base.png, ...
    <root>/artworks/<id>/original.<ext>, record.json
    <root>/batches/<id>/record.json, outputs/<template>/<artwork>.<fmt>, batch.zip
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

KINDS = ("templates", "artworks", "batches")


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        for kind in KINDS:
            (self.root / kind).mkdir(parents=True, exist_ok=True)
        (self.root / "tmp").mkdir(exist_ok=True)
        # Request threads and the batch thread both update records.
        self.lock = threading.RLock()

    def dir(self, kind: str, item_id: str) -> Path:
        if kind not in KINDS or not item_id.isalnum():
            raise KeyError(item_id)
        return self.root / kind / item_id

    def tmp_path(self) -> Path:
        return self.root / "tmp" / new_id()

    def get(self, kind: str, item_id: str) -> dict[str, Any] | None:
        try:
            path = self.dir(kind, item_id) / "record.json"
        except KeyError:
            return None
        if not path.exists():
            return None
        return json.loads(path.read_text())

    def put(self, kind: str, record: dict[str, Any]) -> dict[str, Any]:
        directory = self.dir(kind, record["id"])
        directory.mkdir(parents=True, exist_ok=True)
        tmp = directory / "record.json.tmp"
        tmp.write_text(json.dumps(record, indent=2))
        os.replace(tmp, directory / "record.json")
        return record

    def update(self, kind: str, item_id: str, **changes: Any) -> dict[str, Any]:
        with self.lock:
            record = self.get(kind, item_id)
            if record is None:
                raise KeyError(item_id)
            record.update(changes)
            return self.put(kind, record)

    def list(self, kind: str) -> list[dict[str, Any]]:
        records = []
        for directory in (self.root / kind).iterdir():
            record = self.get(kind, directory.name)
            if record is not None:
                records.append(record)
        return sorted(records, key=lambda r: r["created"], reverse=True)

    def delete(self, kind: str, item_id: str) -> None:
        shutil.rmtree(self.dir(kind, item_id), ignore_errors=True)
