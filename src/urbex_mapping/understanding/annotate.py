"""Stage 2 runner: RawMapAsset → MapAnnotation JSON under `<processed>/understanding/` (spec §2, §5)."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from urbex_mapping.common.claude_cli import LlmClient
from urbex_mapping.common.llm_cache import ResponseCache
from urbex_mapping.contracts.map_annotation import MapAnnotation, PageKind
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding.extract import classify_page, detect_pois, prompt_version
from urbex_mapping.understanding.judge import Judge
from urbex_mapping.understanding.merge import (
    PageDetection,
    draft_readings,
    group_detections,
    infer_legend,
    merge_groups,
    sightings,
)
from urbex_mapping.understanding.recheck import Rechecker
from urbex_mapping.understanding.tiling import crop_boxes, pass_offset, to_page

log = logging.getLogger(__name__)

STAGE_NAME = "understanding"
CODE_VERSION = "9"


@dataclass
class UnderstandingReport:
    annotated: int = 0
    skipped: int = 0
    non_map: int = 0
    pois: int = 0
    needs_review: int = 0


class Annotator:
    def __init__(
        self,
        llm: LlmClient,
        cache: ResponseCache,
        *,
        passes: int,
        judge: Judge | None = None,
        rechecker: Rechecker | None = None,
    ) -> None:
        """`judge` re-checks the passes' readings of each name (spike 06); `rechecker` gives a pass that
        missed a place a second look at it (spike 09). None skips either."""
        self._llm = llm
        self._cache = cache
        self._passes = passes
        self._judge = judge
        self._rechecker = rechecker

    @property
    def stage_version(self) -> str:
        names = ["page_kind", "poi_system", "poi_extraction"]
        names += (["judge"] if self._judge else []) + (["recheck"] if self._rechecker else [])
        version = f"{STAGE_NAME}@{CODE_VERSION}/prompts:{prompt_version(*names)}/model:{self._llm.model}"
        version += f"/passes:{self._passes}"
        version += f"/{self._judge.version}" if self._judge else ""
        return version + (f"/{self._rechecker.version}" if self._rechecker else "")

    def annotate(self, asset: RawMapAsset, image_path: Path) -> MapAnnotation:
        with Image.open(image_path) as page:
            page.load()
        page_kind = self._page_kind(asset, page)
        pois = []
        if page_kind == "map":
            detections = [
                PageDetection(pass_index, crop_index, *to_page(box, d.x, d.y), d)
                for pass_index in range(self._passes)
                for crop_index, box in enumerate(
                    crop_boxes(*page.size, offset_px=pass_offset(pass_index, self._passes))
                )
                for d in detect_pois(page.crop(box), asset, self._llm, self._cache, salt=f"pass{pass_index}")
            ]
            groups = group_detections(detections)
            pois = merge_groups(groups, passes=self._passes, id_prefix=asset.content_hash[:12])
            drafts = {poi.poi_id: draft_readings(group) for poi, group in zip(pois, groups, strict=True)}
            if self._judge is not None:
                pois = self._judge.review(page, asset, pois, drafts)
            if self._rechecker is not None:
                accepted = {p.poi_id for p in pois if p.review_status == "auto_accepted"}
                seen = {poi.poi_id: sightings(group) for poi, group in zip(pois, groups, strict=True)}
                pois = self._rechecker.review(page, asset, pois, seen, self._passes)
                if self._judge is not None:
                    # Judged in a batch of their own, so the first batch's tiles (and cached replies) stay as they were.
                    newly = {p.poi_id for p in pois if p.review_status == "auto_accepted"} - accepted
                    pois = self._judge.review(page, asset, pois, drafts, only=newly)
        return MapAnnotation(
            source_ref=asset.source_ref,
            asset_content_hash=asset.content_hash,
            page_kind=page_kind,
            legend=infer_legend(pois),
            pois=pois,
            annotated_at=datetime.now(UTC),
            stage_version=self.stage_version,
        )

    def _page_kind(self, asset: RawMapAsset, page: Image.Image) -> PageKind:
        # Unpaged assets (e.g. tile mosaics) are map content by construction; only photographed
        # multi-page items include covers and re-exposures.
        if asset.page_index is None:
            return "map"
        return classify_page(page, self._llm, self._cache)


def annotation_path(out_dir: Path, asset: RawMapAsset) -> Path:
    return out_dir / f"{asset.content_hash}.json"


def annotate_assets(
    assets: Iterable[RawMapAsset], raw_dir: Path, out_dir: Path, annotator: Annotator, *, limit: int | None = None
) -> UnderstandingReport:
    """Annotate each asset unless an annotation from the same stage version already exists (spec §5)."""
    report = UnderstandingReport()
    for asset in assets:
        path = annotation_path(out_dir, asset)
        if (
            path.exists()
            and MapAnnotation.model_validate_json(path.read_text("utf-8")).stage_version == annotator.stage_version
        ):
            report.skipped += 1
            continue
        if limit is not None and report.annotated >= limit:
            break
        annotation = annotator.annotate(asset, raw_dir / asset.local_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(annotation.model_dump_json(indent=1), encoding="utf-8")
        review = sum(p.review_status == "needs_review" for p in annotation.pois)
        report.annotated += 1
        report.non_map += annotation.page_kind != "map"
        report.pois += len(annotation.pois)
        report.needs_review += review
        log.info(
            "annotated %s kind=%s pois=%d needs_review=%d",
            asset.source_ref,
            annotation.page_kind,
            len(annotation.pois),
            review,
        )
    log.info(
        "understanding done annotated=%d skipped=%d non_map=%d pois=%d needs_review=%d",
        report.annotated, report.skipped, report.non_map, report.pois, report.needs_review,
    )  # fmt: skip
    return report
