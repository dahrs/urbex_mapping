"""Stage 2 end to end on one real NDL crop, replaying recorded Opus replies (spec §2, §6)."""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from pathlib import Path

from PIL import Image

from tests.fakes import FIXTURES, FakeLlm, store_raw_asset
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.understanding.annotate import Annotator, annotate_assets, annotation_path
from urbex_mapping.understanding.extract import ResponseCache

_FIXTURE_DIR = FIXTURES / "understanding"
# Hand-checked against the crop: where each printed label's feature actually is.
_EXPECTED = {
    "桃山城趾": (680, 325),
    "明治大帝御陵": (800, 440),
    "乃木神社": (690, 770),
    "大光明寺陵": (150, 965),
    "桃山中學": (30, 395),
}
_TOLERANCE_PX = 50


def _replay(replies: Iterator[str]) -> FakeLlm:
    def respond(text: str, images: Sequence[bytes]) -> str:
        return next(replies)

    return FakeLlm(respond, model="opus")


def test_annotate_assets_finds_known_momoyama_pois(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_raw_asset(
        raw_dir, Image.open(_FIXTURE_DIR / "ndl_1118645_6_momoyama_1024.jpg"), source_ref="fixture:momoyama"
    )
    replies = [(_FIXTURE_DIR / f"reply_momoyama_opus_pass{i}.txt").read_text(encoding="utf-8") for i in (0, 1)]
    llm = _replay(iter(replies))
    annotator = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2)

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert report.annotated == 1
    assert len(llm.calls) == 2
    annotation = MapAnnotation.model_validate_json(annotation_path(out_dir, asset).read_text(encoding="utf-8"))
    assert annotation.page_kind == "map"
    assert all(0 <= p.pixel_xy[0] < 1024 and 0 <= p.pixel_xy[1] < 1024 for p in annotation.pois)
    by_label = {p.label_text: p for p in annotation.pois if p.label_text}
    for label, (x, y) in _EXPECTED.items():
        assert label in by_label, label
        px, py = by_label[label].pixel_xy
        assert math.dist((px, py), (x, y)) <= _TOLERANCE_PX, (label, (px, py))
    assert by_label["乃木神社"].icon_class == "shrine"
    assert by_label["乃木神社"].review_status == "auto_accepted"
    assert by_label["桃山城趾"].icon_class == "castle_site"
    assert by_label["大光明寺陵"].icon_class == "tomb"


_CROSS_PX = (613, 377)  # where spikes/02_synthetic_cross/run.py drew the ×
_CROSS_TOLERANCE_PX = 15  # ≈ 30 m at the map's zoom 16


def _annotate_synthetic_cross(tmp_path: Path, variant: str) -> MapAnnotation:
    raw_dir = tmp_path / "raw"
    asset = store_raw_asset(
        raw_dir, Image.open(_FIXTURE_DIR / f"synthetic_cross_{variant}.jpg"), source_ref=f"synthetic:{variant}"
    )
    replies = [
        (_FIXTURE_DIR / f"reply_synthetic_cross_{variant}_opus_pass{i}.txt").read_text(encoding="utf-8") for i in (0, 1)
    ]
    annotator = Annotator(_replay(iter(replies)), ResponseCache(tmp_path / "cache"), passes=2)
    return annotator.annotate(asset, raw_dir / asset.local_path)


def test_annotator_finds_cross_on_fake_terrain(tmp_path: Path) -> None:
    annotation = _annotate_synthetic_cross(tmp_path, "terrain_only")

    assert len(annotation.pois) == 1
    poi = annotation.pois[0]
    assert math.dist(poi.pixel_xy, _CROSS_PX) <= _CROSS_TOLERANCE_PX
    assert poi.label_text == "黑石砦址"
    assert poi.known_as is None  # fictional name: nothing to recognise
    assert poi.review_status == "auto_accepted"


def test_annotator_finds_cross_among_real_map_symbols(tmp_path: Path) -> None:
    annotation = _annotate_synthetic_cross(tmp_path, "on_map")

    near = [p for p in annotation.pois if math.dist(p.pixel_xy, _CROSS_PX) <= _CROSS_TOLERANCE_PX]
    assert len(near) == 1
    assert near[0].label_text is not None and near[0].label_text.endswith("石砦址")
    assert near[0].review_status == "auto_accepted"


def test_annotate_assets_rerun_skips_without_llm_calls(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_raw_asset(
        raw_dir, Image.open(_FIXTURE_DIR / "ndl_1118645_6_momoyama_1024.jpg"), source_ref="fixture:momoyama"
    )
    replies = [(_FIXTURE_DIR / f"reply_momoyama_opus_pass{i}.txt").read_text(encoding="utf-8") for i in (0, 1)]
    llm = _replay(iter(replies))
    annotator = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2)
    annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert report.skipped == 1
    assert len(llm.calls) == 2
