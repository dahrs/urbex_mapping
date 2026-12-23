from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

from PIL import Image

from tests.fakes import FakeLlm, store_raw_asset
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.understanding.annotate import Annotator, annotate_assets, annotation_path
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Judge
from urbex_mapping.understanding.recheck import Rechecker

ONE_TEMPLE = json.dumps({"pois": [{"x": 40, "y": 30, "label": "某寺", "category": "temple", "symbol": "卍"}]})


def _respond(page_kind: str = "map", pois: str = ONE_TEMPLE) -> Callable[[str, Sequence[bytes]], str]:
    return lambda text, images: json.dumps({"page_kind": page_kind}) if "Classify it" in text else pois


def test_annotate_unpaged_asset_is_a_map_and_gets_pois(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (300, 200), 255), source_ref="test:1")
    llm = FakeLlm(_respond())
    annotation = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2).annotate(
        asset, tmp_path / asset.local_path
    )

    assert annotation.page_kind == "map"
    assert not any("Classify it" in c for c in llm.calls)
    (poi,) = annotation.pois
    assert (poi.pixel_xy, poi.label_text, poi.confidence, poi.review_status) == ((40, 30), "某寺", 1.0, "auto_accepted")
    assert [(e.symbol, e.meaning) for e in annotation.legend] == [("卍", "temple")]
    assert annotation.asset_content_hash == asset.content_hash


def test_annotate_cover_page_gets_no_pois(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (300, 200), 0), source_ref="test:1:0", page_index=0)
    llm = FakeLlm(_respond(page_kind="cover"))
    annotation = Annotator(llm, ResponseCache(tmp_path / "cache"), passes=2).annotate(
        asset, tmp_path / asset.local_path
    )
    assert (annotation.page_kind, annotation.pois) == ("cover", [])
    assert len(llm.calls) == 1


def test_annotate_assets_skips_same_stage_version_and_redoes_on_model_change(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (300, 200), 255), source_ref="test:1")
    out = tmp_path / "out"
    first = annotate_assets(
        [asset], tmp_path, out, Annotator(FakeLlm(_respond()), ResponseCache(tmp_path / "c"), passes=2)
    )
    again = annotate_assets(
        [asset], tmp_path, out, Annotator(FakeLlm(_respond()), ResponseCache(tmp_path / "c"), passes=2)
    )
    other_model = Annotator(FakeLlm(_respond(), model="other"), ResponseCache(tmp_path / "c"), passes=2)
    redone = annotate_assets([asset], tmp_path, out, other_model)

    assert (first.annotated, again.annotated, again.skipped, redone.annotated) == (1, 0, 1, 1)
    saved = MapAnnotation.model_validate_json(annotation_path(out, asset).read_text("utf-8"))
    assert "model:other" in saved.stage_version


def test_annotate_assets_counts_review_items_and_respects_limit(tmp_path: Path) -> None:
    assets = [store_raw_asset(tmp_path, Image.new("L", (300, 200), v), source_ref=f"test:{v}") for v in (1, 2)]
    # Only pass 0 sees the temple: crops of both passes are identical here, so the salt is what differs.
    calls = iter(range(100))
    llm = FakeLlm(lambda text, images: ONE_TEMPLE if next(calls) % 2 == 0 else '{"pois": []}')
    report = annotate_assets(
        assets, tmp_path, tmp_path / "out", Annotator(llm, ResponseCache(tmp_path / "c"), passes=2), limit=1
    )
    assert (report.annotated, report.pois, report.needs_review) == (1, 1, 1)


def test_annotate_with_judge_replaces_a_rejected_reading_and_versions_the_judge(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (300, 200), 255), source_ref="test:1")
    two_drafts = iter(
        [
            json.dumps({"pois": [{"x": 40, "y": 30, "label": "神恭寺", "category": "temple"}]}),
            json.dumps({"pois": [{"x": 42, "y": 31, "label": "仲恭寺", "category": "temple"}]}),
        ]
    )

    def respond(text: str, images: Sequence[bytes]) -> str:
        if "numbered red circles" in text:
            return json.dumps({"decisions": [{"n": 1, "choice": "none", "doubtful": [1]}]})
        return next(two_drafts)

    llm, tie = FakeLlm(respond), FakeLlm(lambda t, i: "", model="tie")
    cache = ResponseCache(tmp_path / "cache")
    annotator = Annotator(llm, cache, passes=2, judge=Judge(llm, tie, cache))
    annotation = annotator.annotate(asset, tmp_path / asset.local_path)

    (poi,) = annotation.pois
    assert poi.label_text == "?恭寺"  # the judge doubts the first character; the drafts disagree there too
    assert sum("numbered red circles" in c for c in llm.calls) == 2 and tie.calls == []
    assert "/judge:fake-model+tie/votes:2" in annotation.stage_version
    assert "judge" not in Annotator(llm, cache, passes=2).stage_version


def test_annotate_with_recheck_accepts_a_place_one_pass_missed_and_judges_it_on_its_own(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (300, 200), 255), source_ref="test:1")
    # Pass 0 sees both temples, pass 1 only the first: the second is rechecked, then judged in a batch of its own.
    detections = iter(
        [
            json.dumps({"pois": [{"x": 40, "y": 30, "label": "東寺", "category": "temple"},
                                 {"x": 200, "y": 150, "label": "西寺", "category": "temple"}]}),
            json.dumps({"pois": [{"x": 41, "y": 31, "label": "東寺", "category": "temple"}]}),
        ]
    )  # fmt: skip
    judged: list[int] = []

    def respond(text: str, images: Sequence[bytes]) -> str:
        if '"present"' in text:
            return json.dumps({"checks": [{"n": 1, "present": True, "category": "temple"}]})
        if "numbered red circles" in text:
            judged.append(text.count("「"))
            return json.dumps({"decisions": [{"n": 1, "choice": "A", "doubtful": []}]})
        return next(detections)

    llm, tie = FakeLlm(respond), FakeLlm(lambda t, i: "", model="tie")
    cache = ResponseCache(tmp_path / "cache")
    annotator = Annotator(llm, cache, passes=2, judge=Judge(llm, tie, cache), rechecker=Rechecker(llm, cache))
    annotation = annotator.annotate(asset, tmp_path / asset.local_path)

    assert [(p.label_text, p.review_status) for p in annotation.pois] == [
        ("東寺", "auto_accepted"),
        ("西寺", "auto_accepted"),
    ]
    assert judged == [1, 1, 1, 1]  # 2 votes for 東寺, then 2 for 西寺 alone
    assert annotation.stage_version.endswith("/recheck:fake-model")
