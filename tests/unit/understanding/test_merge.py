from __future__ import annotations

from urbex_mapping.understanding.extract import CropDetection
from urbex_mapping.understanding.merge import (
    PageDetection,
    draft_readings,
    group_detections,
    infer_legend,
    merge_detections,
)


def _det(
    pass_index: int,
    x: int,
    y: int,
    category: str = "temple",
    label: str | None = None,
    symbol: str | None = None,
    crop_index: int = 0,
) -> PageDetection:
    return PageDetection(
        pass_index,
        crop_index,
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
    different = merge_detections([_det(0, 100, 100, "temple"), _det(1, 140, 100, "school")], passes=2, id_prefix="p")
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
    assert pois[0].review_status == "needs_review"  # the passes disagree on what it is


def test_merge_detections_same_label_merges_across_label_placement_drift() -> None:
    # Recorded Momoyama case: the two passes placed 桃山中學 68 px apart.
    pois = merge_detections(
        [_det(0, 32, 362, "school", "桃山中學"), _det(1, 28, 430, "school", "桃山中學")], passes=2, id_prefix="p"
    )
    assert len(pois) == 1
    assert pois[0].review_status == "auto_accepted"


def test_merge_detections_same_mark_read_differently_merges_for_review() -> None:
    # Recorded Momoyama case: one unlabelled mark read as a tomb in pass 0 and a 卍 temple in pass 1.
    pois = merge_detections(
        [_det(0, 297, 178, "tomb"), _det(1, 293, 177, "temple", symbol="卍")], passes=2, id_prefix="p"
    )
    assert len(pois) == 1
    assert (pois[0].confidence, pois[0].review_status) == (1.0, "needs_review")


def test_merge_detections_keeps_two_marks_listed_by_one_crop_separate() -> None:
    pois = merge_detections([_det(0, 100, 100, "temple"), _det(0, 110, 100, "school")], passes=1, id_prefix="p")
    assert len(pois) == 2


def test_merge_detections_links_on_secondary_label_and_keeps_it() -> None:
    caption = "Mausoleum of Emperor Meiji"
    first = CropDetection.model_validate({"x": 0, "y": 0, "category": "tomb", "secondary_label": caption})
    second = CropDetection.model_validate(
        {"x": 0, "y": 0, "category": "monument", "label": "明治天皇陵", "secondary_label": caption}
    )
    pois = merge_detections(
        [PageDetection(0, 0, 680, 430, first), PageDetection(1, 0, 690, 470, second)], passes=2, id_prefix="p"
    )
    assert len(pois) == 1
    assert (pois[0].label_text, pois[0].secondary_label) == ("明治天皇陵", caption)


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


def test_draft_readings_lists_distinct_labels_most_read_first() -> None:
    group = [
        _det(0, 0, 0, label="月?南陵"),
        _det(1, 0, 0, label="月輪南陵"),
        _det(1, 5, 0, label="月輪南陵"),
        _det(0, 1, 1),
    ]
    assert draft_readings(group) == ["月輪南陵", "月?南陵"]  # unlabelled detections give no draft


def test_group_detections_orders_groups_as_merge_numbers_them() -> None:
    dets = [_det(0, 500, 400, label="下"), _det(1, 502, 401, label="下"), _det(0, 100, 50, label="上")]
    groups = group_detections(dets)
    pois = merge_detections(dets, passes=2, id_prefix="x")
    assert [g[0].detection.label for g in groups] == [p.label_text for p in pois] == ["上", "下"]
    assert [p.poi_id for p in pois] == ["x-0", "x-1"]


def test_merge_detections_other_on_one_side_is_not_a_disagreement() -> None:
    # Spike 09: 45 of the sheet's places were in review only because one pass said "other".
    pois = merge_detections(
        [_det(0, 100, 100, "temple", "毘沙門堂"), _det(1, 104, 100, "other", "毘沙門堂")], passes=2, id_prefix="p"
    )
    assert (pois[0].icon_class, pois[0].review_status) == ("temple", "auto_accepted")


def test_merge_detections_two_real_kinds_plus_other_still_disagree() -> None:
    dets = [
        _det(0, 100, 100, "temple", "東山"),
        _det(1, 104, 100, "mountain", "東山"),
        _det(1, 102, 100, "other", "東山"),
    ]
    assert merge_detections(dets, passes=2, id_prefix="p")[0].review_status == "needs_review"


def test_merge_detections_links_readings_differing_in_form_or_illegible_characters() -> None:
    # Different categories and 40 px apart: only the readings can link them.
    for a, b in (("稻荷神社", "稲荷神社"), ("月?南陵", "月輪南陵")):
        pois = merge_detections(
            [_det(0, 100, 100, "shrine", a), _det(1, 140, 100, "other", b)], passes=2, id_prefix="p"
        )
        assert len(pois) == 1, (a, b)


def test_merge_detections_does_not_link_an_all_illegible_reading_to_any_name() -> None:
    pois = merge_detections(
        [_det(0, 100, 100, "temple", "??"), _det(1, 140, 100, "school", "東山")], passes=2, id_prefix="p"
    )
    assert len(pois) == 2


def test_merge_detections_tied_readings_keep_the_most_legible() -> None:
    pois = merge_detections(
        [_det(0, 100, 100, label="月?南陵"), _det(1, 104, 100, label="月輪南陵")], passes=2, id_prefix="p"
    )
    assert pois[0].label_text == "月輪南陵"
