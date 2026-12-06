"""Stage-1 framework: the MapSource interface each site implements, and the shared retrieval loop (spec §1)."""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from typing import ClassVar

from urbex_mapping.common.geo import BBox
from urbex_mapping.retrieval.models import AssetRef, FetchedImage
from urbex_mapping.retrieval.storage import AssetStore

log = logging.getLogger(__name__)

_PROGRESS_EVERY = 25


class MapSource[RefT: AssetRef](ABC):
    """A site adapter: only discovery and download are site-specific; storage, dedup and resume are shared."""

    name: ClassVar[str]
    version: ClassVar[str]

    @abstractmethod
    def discover(self, region: BBox | None) -> Iterator[RefT]:
        """Yield every image this source can provide within `region` (None = everywhere)."""

    @abstractmethod
    def fetch(self, ref: RefT) -> FetchedImage | None:
        """Download one image; None if the source turns out to have nothing there."""


@dataclass
class RetrievalReport:
    source: str
    discovered: int = 0
    stored: int = 0
    already_known: int = 0
    duplicates: int = 0
    empty: int = 0

    @property
    def fetched(self) -> int:
        return self.stored + self.duplicates + self.empty


def retrieve[RefT: AssetRef](
    source: MapSource[RefT], store: AssetStore, *, region: BBox | None = None, limit: int | None = None
) -> RetrievalReport:
    """Download everything `source` discovers that isn't stored yet; `limit` caps downloads per run."""
    report = RetrievalReport(source=source.name)
    stage_version = f"retrieval/{source.name}@{source.version}"
    for ref in source.discover(region):
        report.discovered += 1
        if store.knows(ref.source_ref):
            report.already_known += 1
            continue
        if limit is not None and report.fetched >= limit:
            break
        image = source.fetch(ref)
        if image is None:
            report.empty += 1
        elif store.add(ref, image, source=source.name, stage_version=stage_version) is None:
            report.duplicates += 1
        else:
            report.stored += 1
            if report.stored % _PROGRESS_EVERY == 0:
                log.info("retrieval progress source=%s stored=%d", source.name, report.stored)
    log.info(
        "retrieval done source=%s discovered=%d stored=%d already_known=%d duplicates=%d empty=%d",
        source.name,
        report.discovered,
        report.stored,
        report.already_known,
        report.duplicates,
        report.empty,
    )
    return report
