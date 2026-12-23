"""Stage-1 store: content-addressed image files plus an append-only JSONL manifest (spec §1).

Layout under the raw-data dir: `images/<hash[:2]>/<hash>.<ext>`, `manifest.jsonl` (one RawMapAsset
per line — the stage-1 contract, see `contracts/raw_map_asset.py`), `duplicates.jsonl` (refs whose
content was already stored under another ref — recorded so resume logic doesn't download them
again), and `cache/<source>/` for a source's own working files (e.g. Konjaku's tile cache).
"""

from __future__ import annotations

import io
import json
import logging
import os
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from PIL import Image

from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, RawMapAsset, read_raw_assets
from urbex_mapping.retrieval.models import AssetRef, FetchedImage

log = logging.getLogger(__name__)

DUPLICATES_NAME = "duplicates.jsonl"
_EXTENSIONS = {"image/jpeg": ".jpg", "image/png": ".png"}


class AssetStore:
    def __init__(self, raw_dir: Path) -> None:
        self.raw_dir = raw_dir
        self._by_ref: dict[str, RawMapAsset] = {}
        self._by_hash: dict[str, RawMapAsset] = {}
        self._duplicate_refs: set[str] = set()
        self._load()

    def knows(self, source_ref: str) -> bool:
        return source_ref in self._by_ref or source_ref in self._duplicate_refs

    def assets(self) -> list[RawMapAsset]:
        return list(self._by_ref.values())

    def add(self, ref: AssetRef, image: FetchedImage, *, source: str, stage_version: str) -> RawMapAsset | None:
        """Store one image. Returns None if identical content is already stored under another ref."""
        if self.knows(ref.source_ref):
            raise ValueError(f"{ref.source_ref} is already stored")
        extension = _EXTENSIONS.get(image.mime_type)
        if extension is None:
            raise ValueError(f"unsupported image type {image.mime_type!r} for {ref.source_ref}")

        content_hash = sha256(image.body).hexdigest()
        if content_hash in self._by_hash:
            self._append(DUPLICATES_NAME, json.dumps({"source_ref": ref.source_ref, "content_hash": content_hash}))
            self._duplicate_refs.add(ref.source_ref)
            log.debug("%s duplicates %s", ref.source_ref, self._by_hash[content_hash].source_ref)
            return None

        # Opening reads the header only; it also rejects bodies that aren't images (e.g. an HTML error page).
        with Image.open(io.BytesIO(image.body)) as decoded:
            width, height = decoded.size

        local_path = Path("images") / content_hash[:2] / f"{content_hash}{extension}"
        _write_atomic(self.raw_dir / local_path, image.body)
        asset = RawMapAsset(
            source=source,
            source_ref=ref.source_ref,
            source_item_id=ref.source_item_id,
            page_index=ref.page_index,
            title=ref.title,
            edition_year=ref.edition_year,
            source_url=ref.source_url,
            license_note=ref.license_note,
            georeference=ref.georeference,
            catalogue_extent=ref.catalogue_extent,
            local_path=local_path,
            content_hash=content_hash,
            mime_type=image.mime_type,
            width=width,
            height=height,
            retrieved_at=datetime.now(UTC),
            stage_version=stage_version,
        )
        self._append(MANIFEST_NAME, asset.model_dump_json())
        self._by_ref[asset.source_ref] = asset
        self._by_hash[content_hash] = asset
        return asset

    def _load(self) -> None:
        for asset in read_raw_assets(self.raw_dir):
            self._by_ref[asset.source_ref] = asset
            self._by_hash[asset.content_hash] = asset
        duplicates = self.raw_dir / DUPLICATES_NAME
        if duplicates.exists():
            for line in duplicates.read_text(encoding="utf-8").splitlines():
                entry: dict[str, str] = json.loads(line)
                self._duplicate_refs.add(entry["source_ref"])

    def _append(self, name: str, line: str) -> None:
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        with (self.raw_dir / name).open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _write_atomic(path: Path, body: bytes) -> None:
    # Write-then-rename so an interrupted run never leaves a truncated image behind.
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(body)
    os.replace(partial, path)
