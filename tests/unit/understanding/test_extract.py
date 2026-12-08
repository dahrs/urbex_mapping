from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FakeLlm
from urbex_mapping.understanding.extract import (
    CropDetection,
    ResponseCache,
    classify_page,
    detect_pois,
    load_prompt,
    prompt_version,
)


def _answer(payload: object) -> FakeLlm:
    return FakeLlm(lambda text, images: json.dumps(payload, ensure_ascii=False))


def test_detect_pois_parses_reply_and_drops_points_outside_crop(tmp_path: Path) -> None:
    llm = _answer({"pois": [{"x": 10, "y": 20, "label": "桃山中學", "category": "school"}, {"x": 5000, "y": 1}]})
    found = detect_pois(Image.new("L", (300, 200), 255), llm, ResponseCache(tmp_path), salt="pass0")
    assert found == [CropDetection(x=10, y=20, label="桃山中學", category="school")]


def test_detect_pois_prompt_states_the_crop_size(tmp_path: Path) -> None:
    llm = _answer({"pois": []})
    detect_pois(Image.new("L", (300, 200), 255), llm, ResponseCache(tmp_path), salt="pass0")
    assert "300×200 pixels" in llm.calls[0]


def test_detect_pois_tolerates_code_fence_around_json(tmp_path: Path) -> None:
    llm = FakeLlm(lambda text, images: '```json\n{"pois": [{"x": 1, "y": 2}]}\n```')
    found = detect_pois(Image.new("L", (50, 50)), llm, ResponseCache(tmp_path), salt="")
    assert [(d.x, d.y, d.category) for d in found] == [(1, 2, "other")]


def test_detect_pois_rejects_reply_without_json(tmp_path: Path) -> None:
    llm = FakeLlm(lambda text, images: "I cannot read this map.")
    with pytest.raises(ValueError, match="unparseable after 3 attempts.*no JSON object"):
        detect_pois(Image.new("L", (50, 50)), llm, ResponseCache(tmp_path), salt="")
    assert len(llm.calls) == 3


def test_detect_pois_reasks_after_malformed_json_and_caches_only_the_good_reply(tmp_path: Path) -> None:
    replies = iter(['{"pois": [{"x": 1 "y": 2}]}', '{"pois": [{"x": 1, "y": 2}]}'])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)

    first = detect_pois(Image.new("L", (50, 50)), llm, cache, salt="")
    again = detect_pois(Image.new("L", (50, 50)), llm, cache, salt="")

    assert [(d.x, d.y) for d in first] == [(1, 2)] == [(d.x, d.y) for d in again]
    assert len(llm.calls) == 2


def test_crop_detection_maps_unknown_category_to_other() -> None:
    assert CropDetection.model_validate({"x": 0, "y": 0, "category": "brewery"}).category == "other"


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
