from __future__ import annotations

from urbex_mapping.understanding.extract import CropDetection
from urbex_mapping.understanding.merge import PageDetection, infer_legend, merge_detections


def _det(
    pass_index: int, x: int, y: int, category: str = "temple", label: str | None = None, symbol: str | None = None
) -> PageDetection:
    return PageDetection(
        pass_index,
        x,
        y,
        CropDetection.model_validate({"x": 0, "y": 0, "category": category, "label": label, "symbol": symbol}),
    )


def test_merge_detections_same_place_in_both_passes_is_accepted() -> None:
    pois = merge_detections([_det(0, 100, 100), _det(1, 110, 95)], passes=2, id_prefix="abc")
    assert len(pois) == 1
    assert (pois[0].confidence, pois[0].review_status) == (1.0, "auto_accepted")
    assert pois[0].pixel_xy == (105, 98)
    assert pois[0].poi_id == "abc-0"


def test_merge_detections_one_pass_only_needs_review() -> None:
    pois = merge_detections([_det(0, 100, 100), _det(0, 104, 100)], passes=2, id_prefix="abc")
    assert len(pois) == 1
    assert (pois[0].confidence, pois[0].review_status) == (0.5, "needs_review")


def test_merge_detections_keeps_far_apart_or_different_places_separate() -> None:
    far = merge_detections([_det(0, 100, 100), _det(1, 300, 100)], passes=2, id_prefix="p")
    different = merge_detections([_det(0, 100, 100, "temple"), _det(1, 105, 100, "school")], passes=2, id_prefix="p")
    assert len(far) == 2
    assert len(different) == 2


def test_merge_detections_same_label_merges_despite_category_disagreement() -> None:
    pois = merge_detections(
        [
            _det(0, 100, 100, "military", "桃山中學"),
            _det(1, 105, 100, "school", "桃山中學"),
            _det(1, 102, 98, "school"),
        ],
        passes=2,
        id_prefix="p",
    )
    assert len(pois) == 1
    assert (pois[0].label_text, pois[0].icon_class) == ("桃山中學", "school")


def test_infer_legend_maps_each_symbol_to_its_commonest_meaning() -> None:
    pois = merge_detections(
        [
            _det(0, 0, 0, "temple", symbol="卍"),
            _det(0, 500, 0, "temple", symbol="卍"),
            _det(0, 900, 0, "other", symbol="卍"),
            _det(0, 0, 900, "shrine", symbol="⛩"),
        ],
        passes=1,
        id_prefix="p",
    )
    assert [(e.symbol, e.meaning, e.origin) for e in infer_legend(pois)] == [
        ("⛩", "shrine", "standard_inferred"),
        ("卍", "temple", "standard_inferred"),
    ]
