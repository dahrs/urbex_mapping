from __future__ import annotations

import io
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar

from PIL import Image

from urbex_mapping.common.geo import BBox
from urbex_mapping.retrieval.base import MapSource, retrieve
from urbex_mapping.retrieval.models import AssetRef, FetchedImage
from urbex_mapping.retrieval.storage import AssetStore


def _png(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (2, 2), color).save(out, format="PNG")
    return out.getvalue()


class _ToySource(MapSource[AssetRef]):
    """Serves one image per entry in `images`; a None entry means the source had nothing there."""

    name: ClassVar[str] = "toy"
    version: ClassVar[str] = "1"

    def __init__(self, images: dict[str, bytes | None]) -> None:
        self.images = images
        self.fetched: list[str] = []

    def discover(self, region: BBox | None) -> Iterator[AssetRef]:
        for ref in self.images:
            yield AssetRef(ref, "toy:item", None, "toy", 1928, f"https://example.org/{ref}", "test license", None)

    def fetch(self, ref: AssetRef) -> FetchedImage | None:
        self.fetched.append(ref.source_ref)
        body = self.images[ref.source_ref]
        return None if body is None else FetchedImage(body, "image/png")


def test_retrieve_stores_new_images_and_skips_known_ones_without_fetching(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    retrieve(_ToySource({"a": _png("red")}), store)

    source = _ToySource({"a": _png("red"), "b": _png("blue")})
    report = retrieve(source, store)

    assert (report.stored, report.already_known) == (1, 1)
    assert source.fetched == ["b"]


def test_retrieve_stops_after_limit_downloads(tmp_path: Path) -> None:
    source = _ToySource({"a": _png("red"), "b": _png("blue"), "c": _png("green")})
    report = retrieve(source, AssetStore(tmp_path), limit=2)
    assert report.stored == 2
    assert source.fetched == ["a", "b"]


def test_retrieve_counts_empty_and_duplicate_fetches(tmp_path: Path) -> None:
    source = _ToySource({"a": _png("red"), "b": _png("red"), "c": None})
    report = retrieve(source, AssetStore(tmp_path))
    assert (report.stored, report.duplicates, report.empty, report.discovered) == (1, 1, 1, 3)


def test_retrieve_records_stage_version_on_assets(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    retrieve(_ToySource({"a": _png("red")}), store)
    assert store.assets()[0].stage_version == "retrieval/toy@1"
