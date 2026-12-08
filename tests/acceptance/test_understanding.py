"""Stage 2 end to end, replaying real Opus (effort medium) replies against hand-labelled truth (spec §2, §6).

Fixtures: a real NDL crop (Momoyama, bilingual sheet) with `ground_truth_momoyama.json`, and the
synthetic × maps from `spikes/02_synthetic_cross/` with an exactly known answer. The bars below are
the worst result opus/medium gave over 3 independent runs (spike 02), so a re-recording with the
same setup must still pass.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from pathlib import Path

from PIL import Image

from tests.fakes import FIXTURES, FakeLlm, load_ground_truth, match_ground_truth, store_raw_asset
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.understanding.annotate import Annotator, annotate_assets, annotation_path
from urbex_mapping.understanding.extract import ResponseCache

_FIXTURE_DIR = FIXTURES / "understanding"
_SETUP = "opus-medium"
_MOMOYAMA_MIN_LOCATED = 5  # of 7
_MOMOYAMA_MIN_READ = 4  # of 7
_CROSS_PX = (613, 377)  # where spikes/02_synthetic_cross/run.py drew the ×
_CROSS_TOLERANCE_PX = 15  # ≈ 30 m at the map's zoom 16


def _replay(image_name: str) -> FakeLlm:
    replies: Iterator[str] = iter(
        (_FIXTURE_DIR / f"reply_{image_name}_{_SETUP}_pass{i}.txt").read_text(encoding="utf-8") for i in (0, 1)
    )

    def respond(text: str, images: Sequence[bytes]) -> str:
        return next(replies)

    return FakeLlm(respond, model="opus/effort:medium")


def _annotate(tmp_path: Path, image_name: str, image_file: str) -> MapAnnotation:
    raw_dir = tmp_path / "raw"
    asset = store_raw_asset(raw_dir, Image.open(_FIXTURE_DIR / image_file), source_ref=f"fixture:{image_name}")
    annotator = Annotator(_replay(image_name), ResponseCache(tmp_path / "cache"), passes=2)
    return annotator.annotate(asset, raw_dir / asset.local_path)


def test_annotate_assets_locates_and_reads_hand_labelled_momoyama_places(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_raw_asset(
        raw_dir, Image.open(_FIXTURE_DIR / "ndl_1118645_6_momoyama_1024.jpg"), source_ref="fixture:momoyama"
    )
    llm = _replay("momoyama")
    annotator = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2)

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert (report.annotated, len(llm.calls)) == (1, 2)
    annotation = MapAnnotation.model_validate_json(annotation_path(out_dir, asset).read_text(encoding="utf-8"))
    assert annotation.page_kind == "map"
    truth = load_ground_truth("momoyama")
    found = match_ground_truth(annotation, truth)
    located = [place.label for place in truth if found[place.label] is not None]
    read = [place.label for place in truth if place.reads(found[place.label])]
    assert len(located) >= _MOMOYAMA_MIN_LOCATED, located
    assert len(read) >= _MOMOYAMA_MIN_READ, read


def test_annotator_keeps_english_captions_as_secondary_labels(tmp_path: Path) -> None:
    annotation = _annotate(tmp_path, "momoyama", "ndl_1118645_6_momoyama_1024.jpg")

    assert not [p for p in annotation.pois if p.label_text and p.label_text.isascii()]
    castle = match_ground_truth(annotation, load_ground_truth("momoyama"))["桃山城址"]
    assert castle is not None and castle.secondary_label == "Site of Momoyama Castle"


def test_annotator_finds_cross_on_fake_terrain(tmp_path: Path) -> None:
    annotation = _annotate(tmp_path, "synthetic_cross_terrain_only", "synthetic_cross_terrain_only.jpg")

    near = [p for p in annotation.pois if math.dist(p.pixel_xy, _CROSS_PX) <= _CROSS_TOLERANCE_PX]
    assert len(near) == 1
    assert near[0].label_text == "黑石砦址"
    assert near[0].known_as is None  # fictional name: nothing to recognise
    assert near[0].review_status == "auto_accepted"
    assert len(annotation.pois) <= 3  # fake terrain must not produce a crowd of false POIs


def test_annotator_finds_cross_among_real_map_symbols(tmp_path: Path) -> None:
    annotation = _annotate(tmp_path, "synthetic_cross_on_map", "synthetic_cross_on_map.jpg")

    near = [p for p in annotation.pois if math.dist(p.pixel_xy, _CROSS_PX) <= _CROSS_TOLERANCE_PX]
    assert len(near) == 1
    assert near[0].label_text == "黑石砦址"
    assert near[0].review_status == "auto_accepted"


def test_annotate_assets_rerun_skips_without_llm_calls(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_raw_asset(
        raw_dir, Image.open(_FIXTURE_DIR / "ndl_1118645_6_momoyama_1024.jpg"), source_ref="fixture:momoyama"
    )
    llm = _replay("momoyama")
    annotator = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2)
    annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert report.skipped == 1
    assert len(llm.calls) == 2
