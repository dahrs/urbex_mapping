"""Stage 2 end to end, replaying real Opus (effort medium) replies against hand-labelled truth (spec §2, §6).

Fixtures: a real NDL crop (Momoyama, bilingual sheet) with `ground_truth_momoyama.json`, and the
synthetic × maps from `spikes/02_synthetic_cross/` with an exactly known answer. The bars below are
the worst result opus/medium gave over 3 independent runs (spike 02), so a re-recording with the
same setup must still pass. Re-record with `python -m tests.acceptance.record_understanding_replies`.
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

from tests.fakes import FIXTURES, FakeLlm, load_ground_truth, match_ground_truth, store_understanding_fixture
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.understanding.annotate import Annotator, annotate_assets, annotation_path
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Judge

_FIXTURE_DIR = FIXTURES / "understanding"
_SETUP = "opus-medium"
# Worst of 3 runs with the v6 prompts (spike 02, runs g0–g2, 2026-12-08), kept as the floor. The
# replies replayed now are one run of the chars-first prompt + judge (2026-12-17): located 5, read 4.
# Run to run it varies: an earlier recording that day also read 5/4 but with different places
# (桃山中? instead of 桃山中學, 明治天皇陵 found).
_MOMOYAMA_MIN_LOCATED = 4  # of 7
_MOMOYAMA_MIN_READ = 3  # of 7
_CROSS_PX = (613, 377)  # where spikes/02_synthetic_cross/run.py drew the ×
_CROSS_TOLERANCE_PX = 15  # ≈ 30 m at the map's zoom 16
# Among real map symbols the passes sometimes point at the × label beside it instead (runs g1, g2:
# 37–39 px; the 2026-12-17 recording: 40.2 px).
_CROSS_ON_MAP_TOLERANCE_PX = 45
# Run g2 gave the modern form 黒 for the printed 黑 once on the real-map image.
_CROSS_ON_MAP_READINGS = {"黑石砦址", "黒石砦址"}


def _replies(image_name: str) -> dict[str, list[str]]:
    """Recorded by tests/acceptance/record_understanding_replies.py, in call order."""
    path = _FIXTURE_DIR / f"replies_{image_name}_{_SETUP}.json"
    replies: dict[str, list[str]] = json.loads(path.read_text(encoding="utf-8"))
    return replies


def _replay(image_name: str) -> tuple[FakeLlm, FakeLlm]:
    """The main model (detection passes, judge votes, context) and the tie-breaker, replayed."""
    recorded = _replies(image_name)
    main, tie = iter(recorded["main"]), iter(recorded["tie_breaker"])

    def respond(replies: Iterator[str]) -> Callable[[str, Sequence[bytes]], str]:
        return lambda text, images: next(replies)

    return FakeLlm(respond(main), model="opus/effort:medium"), FakeLlm(respond(tie), model="sonnet/effort:medium")


def _annotator(image_name: str, cache_dir: Path) -> tuple[Annotator, FakeLlm]:
    llm, tie = _replay(image_name)
    cache = ResponseCache(cache_dir)
    return Annotator(llm, cache, passes=2, judge=Judge(llm, tie, cache)), llm


def _annotate(tmp_path: Path, image_name: str, image_file: str) -> MapAnnotation:
    raw_dir = tmp_path / "raw"
    asset = store_understanding_fixture(raw_dir, image_file, source_ref=f"fixture:{image_name}")
    annotator, _ = _annotator(image_name, tmp_path / "cache")
    return annotator.annotate(asset, raw_dir / asset.local_path)


def test_annotate_assets_locates_and_reads_hand_labelled_momoyama_places(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_understanding_fixture(raw_dir, "ndl_1118645_6_momoyama_1024.jpg", source_ref="fixture:momoyama")
    annotator, llm = _annotator("momoyama", tmp_path / "cache")

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert (report.annotated, len(llm.calls)) == (1, len(_replies("momoyama")["main"]))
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

    near = [p for p in annotation.pois if math.dist(p.pixel_xy, _CROSS_PX) <= _CROSS_ON_MAP_TOLERANCE_PX]
    assert len(near) == 1
    assert near[0].label_text in _CROSS_ON_MAP_READINGS
    assert near[0].review_status == "auto_accepted"


def test_annotate_assets_rerun_skips_without_llm_calls(tmp_path: Path) -> None:
    raw_dir, out_dir = tmp_path / "raw", tmp_path / "out"
    asset = store_understanding_fixture(raw_dir, "ndl_1118645_6_momoyama_1024.jpg", source_ref="fixture:momoyama")
    annotator, llm = _annotator("momoyama", tmp_path / "cache")
    annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)
    calls = len(llm.calls)

    report = annotate_assets([asset], raw_dir, out_dir, annotator, limit=None)

    assert report.skipped == 1
    assert len(llm.calls) == calls
