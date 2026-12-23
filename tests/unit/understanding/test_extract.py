from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FakeLlm, load_ground_truth, store_raw_asset
from urbex_mapping.contracts.raw_map_asset import RawMapAsset, SourceGeoreference
from urbex_mapping.understanding.extract import (
    CropDetection,
    ResponseCache,
    classify_page,
    detect_pois,
    load_prompt,
    prompt_version,
)


def _sheet(tmp_path: Path, *, edition_year: int = 1928) -> RawMapAsset:
    return store_raw_asset(
        tmp_path, Image.new("L", (8, 8)), source_ref="test:1", title="京都近郊 東南部", edition_year=edition_year
    )


def _answer(payload: object) -> FakeLlm:
    return FakeLlm(lambda text, images: json.dumps(payload, ensure_ascii=False))


def test_detect_pois_parses_reply_and_drops_points_outside_crop(tmp_path: Path) -> None:
    llm = _answer({"pois": [{"x": 10, "y": 20, "label": "桃山中學", "category": "school"}, {"x": 5000, "y": 1}]})
    found = detect_pois(
        Image.new("L", (300, 200), 255), _sheet(tmp_path / "raw"), llm, ResponseCache(tmp_path), salt="pass0"
    )
    assert found == [CropDetection(x=10, y=20, label="桃山中學", category="school")]


def test_detect_pois_prompt_states_the_crop_size(tmp_path: Path) -> None:
    llm = _answer({"pois": []})
    detect_pois(Image.new("L", (300, 200), 255), _sheet(tmp_path / "raw"), llm, ResponseCache(tmp_path), salt="pass0")
    assert "300×200 pixels" in llm.calls[0]


def test_detect_pois_tolerates_code_fence_around_json(tmp_path: Path) -> None:
    llm = FakeLlm(lambda text, images: '```json\n{"pois": [{"x": 1, "y": 2}]}\n```')
    found = detect_pois(Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), llm, ResponseCache(tmp_path), salt="")
    assert [(d.x, d.y, d.category) for d in found] == [(1, 2, "other")]


def test_detect_pois_rejects_reply_without_json(tmp_path: Path) -> None:
    llm = FakeLlm(lambda text, images: "I cannot read this map.")
    with pytest.raises(ValueError, match="unparseable after 3 attempts.*no JSON object"):
        detect_pois(Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), llm, ResponseCache(tmp_path), salt="")
    assert len(llm.calls) == 3


def test_detect_pois_reasks_after_malformed_json_and_caches_only_the_good_reply(tmp_path: Path) -> None:
    replies = iter(['{"pois": [{"x": 1 "y": 2}]}', '{"pois": [{"x": 1, "y": 2}]}'])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)

    first = detect_pois(Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), llm, cache, salt="")
    again = detect_pois(Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), llm, cache, salt="")

    assert [(d.x, d.y) for d in first] == [(1, 2)] == [(d.x, d.y) for d in again]
    assert len(llm.calls) == 2


def _labels(tmp_path: Path, labels: list[str], *, edition_year: int = 1928) -> list[str | None]:
    pois = [{"x": i, "y": i, "label": label} for i, label in enumerate(labels)]
    sheet = _sheet(tmp_path / "raw", edition_year=edition_year)
    found = detect_pois(Image.new("L", (50, 50)), sheet, _answer({"pois": pois}), ResponseCache(tmp_path), salt="")
    return [d.label for d in found]


def test_detect_pois_reverses_labels_that_start_with_a_name_final_character(tmp_path: Path) -> None:
    assert _labels(tmp_path, ["陵皇天治明", "址城山桃", "驛都京", "場工所作製津島"]) == [
        "明治天皇陵",
        "桃山城址",
        "京都驛",
        "島津製作所工場",
    ]


def test_detect_pois_keeps_labels_already_in_reading_order(tmp_path: Path) -> None:
    labels = ["明治天皇陵", "桃山城址", "乃木神社", "池田", "蓮池", "陵墓", "Kirche", "陵"]
    assert _labels(tmp_path, labels) == labels  # 陵墓: ends name-final too, so ambiguous: left alone


def test_detect_pois_closes_gaps_between_cjk_characters_only(tmp_path: Path) -> None:
    labels = ["宇 治 川", "陵 皇 天 治 明", "Site of Momoyama Castle", "伏見 Inari"]
    assert _labels(tmp_path, labels) == ["宇治川", "明治天皇陵", "Site of Momoyama Castle", "伏見 Inari"]


def test_detect_pois_never_reverses_on_left_to_right_sheets(tmp_path: Path) -> None:
    assert _labels(tmp_path, ["駅前公園"], edition_year=1950) == ["駅前公園"]


def test_detect_pois_drops_destination_markers_and_area_and_line_names(tmp_path: Path) -> None:
    pois = [
        {"x": 1, "y": 1, "label": "至淀"},
        {"x": 6, "y": 6, "label": "淀至"},  # same marker, copied in image order
        {"x": 2, "y": 2, "label": "伏見町"},
        {"x": 3, "y": 3, "label": "宇治電氣鐵道"},
        {"x": 4, "y": 4, "label": "墨染町", "symbol": "〒"},
        {"x": 5, "y": 5, "label": "觀月橋"},
    ]
    found = detect_pois(
        Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), _answer({"pois": pois}), ResponseCache(tmp_path), salt=""
    )
    assert [d.label for d in found] == ["墨染町", "觀月橋"]  # a drawn symbol keeps an area-named entry


def test_detect_pois_drops_spot_heights_even_with_a_symbol(tmp_path: Path) -> None:
    pois = [
        {"x": 1, "y": 1, "label": "140.5", "category": "mountain"},
        {"x": 2, "y": 2, "label": "32.27", "symbol": "□"},
        {"x": 3, "y": 3, "label": "5,4", "symbol": "・"},
        {"x": 4, "y": 4, "label": "２４４．６"},
        {"x": 5, "y": 5, "label": "第三橋"},
        {"x": 6, "y": 6, "label": None, "symbol": "△"},
    ]
    found = detect_pois(
        Image.new("L", (50, 50)), _sheet(tmp_path / "raw"), _answer({"pois": pois}), ResponseCache(tmp_path), salt=""
    )
    assert [d.label for d in found] == ["第三橋", None]  # an unlabelled symbol is still a candidate


def test_detect_pois_system_prompt_names_the_sheet_and_its_area(tmp_path: Path) -> None:
    sheet = _sheet(tmp_path / "raw").model_copy(
        update={"georeference": SourceGeoreference(crs="EPSG:3857", bounds_lonlat=(135.6, 35.0, 135.7, 35.1))}
    )
    llm = _answer({"pois": []})
    detect_pois(Image.new("L", (50, 50)), sheet, llm, ResponseCache(tmp_path), salt="")
    assert '"京都近郊 東南部", edition 1928, covering longitude 135.600–135.700 E' in (llm.systems[0] or "")
    assert "京都近郊" not in llm.calls[0]


def test_response_cache_keys_on_system_prompt(tmp_path: Path) -> None:
    replies = iter(["a", "b"])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet A") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet B") == "b"
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet A") == "a"
    assert llm.systems == ["sheet A", "sheet B"]


def test_crop_detection_maps_unknown_category_to_other() -> None:
    assert CropDetection.model_validate({"x": 0, "y": 0, "category": "brewery"}).category == "other"


def test_crop_detection_unwraps_a_label_given_as_a_one_item_list() -> None:
    assert CropDetection.model_validate({"x": 1, "y": 2, "label": ["京都驛"]}).label == "京都驛"
    assert CropDetection.model_validate({"x": 1, "y": 2, "label": [], "secondary_label": []}).label is None


def test_crop_detection_rejects_a_label_list_of_several_strings() -> None:
    with pytest.raises(ValueError, match="valid string"):
        CropDetection.model_validate({"x": 1, "y": 2, "label": ["京都", "驛"]})


def test_response_cache_reuses_reply_and_separates_salts(tmp_path: Path) -> None:
    replies = iter(["a", "b", "c"])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)
    assert cache.get_or_ask(llm, "q", b"img", str, "pass0") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, "pass0") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, "pass1") == "b"
    assert len(llm.calls) == 2


def test_classify_page_sends_a_downscaled_thumbnail(tmp_path: Path) -> None:
    sizes: list[tuple[int, int]] = []

    def respond(text: str, images: Sequence[bytes]) -> str:
        import io

        sizes.append(Image.open(io.BytesIO(images[0])).size)
        return '{"page_kind": "cover"}'

    kind = classify_page(Image.new("L", (4094, 2807)), FakeLlm(respond), ResponseCache(tmp_path))
    assert kind == "cover"
    assert max(sizes[0]) == 1024


def test_prompt_version_changes_with_prompt_text() -> None:
    assert prompt_version("page_kind") != prompt_version("poi_extraction")
    assert "{width}" in load_prompt("poi_extraction")


def test_detect_pois_turns_full_width_question_marks_into_the_illegible_marker(tmp_path: Path) -> None:
    assert _labels(tmp_path, ["？？天皇陵", "東?寺"]) == ["??天皇陵", "東?寺"]


def test_detect_pois_reverses_a_partly_illegible_right_to_left_label(tmp_path: Path) -> None:
    assert _labels(tmp_path, ["陵皇天？？"]) == ["??天皇陵"]


def test_poi_extraction_prompt_asks_for_characters_before_the_label() -> None:
    prompt = load_prompt("poi_extraction")
    assert prompt.index('"chars"') < prompt.index('- "label"')
    assert '"chars": [], "label": null' in prompt  # the JSON example keeps that order


def test_prompt_examples_never_name_a_place_on_the_test_fixtures() -> None:
    # An example name the model is scored on would leak the answer (spike 06 caught 朱雀天皇陵 this way).
    truth = load_ground_truth("momoyama")
    names = {p.label for p in truth} | {a for p in truth for a in p.accept} | {"黑石砦址", "黒石砦址"}
    prompts = "".join(load_prompt(n) for n in ("poi_system", "poi_extraction", "judge"))
    assert not [n for n in names if n in prompts]


@pytest.mark.parametrize("label", ["△99.3", "+7.5", "17.", "26 2", "・２６１・", "9?5", "－3"])
def test_detect_pois_drops_spot_heights_in_the_shapes_replies_actually_used(tmp_path: Path, label: str) -> None:
    assert _labels(tmp_path, [label, "第三橋"]) == ["第三橋"]


@pytest.mark.parametrize("label", ["四六", "???", "二条", "1号館"])
def test_detect_pois_keeps_labels_that_are_not_bare_numbers(tmp_path: Path, label: str) -> None:
    assert _labels(tmp_path, [label]) == [label]


def test_detect_pois_drops_spaces_around_illegible_markers_in_cjk_labels_only(tmp_path: Path) -> None:
    assert _labels(tmp_path, ["宇 ？ 川", "? Mühle"]) == ["宇?川", "? Mühle"]
