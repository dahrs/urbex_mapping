from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FakeLlm, store_raw_asset
from urbex_mapping.contracts.map_annotation import IconClass, IconGroup, POICandidate
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.merge import Sightings
from urbex_mapping.understanding.recheck import Check, Rechecker

Respond = Callable[[str, Sequence[bytes]], str]


def _poi(n: int, xy: tuple[int, int] = (100, 100), icon_class: IconClass = "temple") -> POICandidate:
    return POICandidate(
        poi_id=f"p-{n}",
        pixel_xy=xy,
        label_text=None,
        label_translation=None,
        known_as=None,
        icon_class=icon_class,
        description=None,
        symbol="卍",
        confidence=0.5,
        review_status="needs_review",
    )


def _seen(passes: set[int], *groups: IconGroup) -> Sightings:
    return Sightings(frozenset(passes), frozenset(groups or ("religious",)))


def _answer(*checks: tuple[bool, str | None]) -> str:
    return json.dumps({"checks": [{"n": n, "present": p, "category": c} for n, (p, c) in enumerate(checks, start=1)]})


def _review(
    tmp_path: Path, respond: Respond, pois: list[POICandidate], seen: dict[str, Sightings]
) -> tuple[list[POICandidate], FakeLlm]:
    page = Image.new("RGB", (600, 400), "white")
    sheet = store_raw_asset(tmp_path / "raw", page, source_ref="test:recheck")
    llm = FakeLlm(respond)
    return Rechecker(llm, ResponseCache(tmp_path / "cache")).review(page, sheet, pois, seen, 2), llm


def test_review_a_place_seen_on_the_second_look_is_found_by_both_passes(tmp_path: Path) -> None:
    (poi,), llm = _review(tmp_path, lambda t, i: _answer((True, "temple")), [_poi(1)], {"p-1": _seen({0})})

    assert (poi.confidence, poi.review_status) == (1.0, "auto_accepted")
    assert len(llm.calls) == 1 and "1 numbered red" in llm.calls[0]


def test_review_a_place_not_seen_again_stays_in_review(tmp_path: Path) -> None:
    (poi,), _ = _review(tmp_path, lambda t, i: _answer((False, None)), [_poi(1)], {"p-1": _seen({0})})

    assert (poi.confidence, poi.review_status) == (0.5, "needs_review")


def test_review_another_kind_on_the_second_look_is_a_disagreement_but_other_is_not(tmp_path: Path) -> None:
    pois = [_poi(1, (100, 100)), _poi(2, (300, 100))]
    seen = {"p-1": _seen({0}), "p-2": _seen({0})}
    done, _ = _review(tmp_path, lambda t, i: _answer((True, "school"), (True, "other")), pois, seen)

    assert [(p.confidence, p.review_status) for p in done] == [(1.0, "needs_review"), (1.0, "auto_accepted")]


def test_review_asks_once_per_tile_about_places_either_pass_missed_and_not_others(tmp_path: Path) -> None:
    pois = [_poi(1, (100, 100)), _poi(2, (120, 120)), _poi(3, (140, 140))]
    pois[2] = pois[2].model_copy(update={"confidence": 1.0, "review_status": "auto_accepted"})
    seen = {"p-1": _seen({0}), "p-2": _seen({1}), "p-3": _seen({0, 1})}
    done, llm = _review(tmp_path, lambda t, i: _answer((True, None), (False, None)), pois, seen)

    assert len(llm.calls) == 1 and "2 numbered red" in llm.calls[0]  # p-1 and p-2; p-3 not asked
    assert [p.review_status for p in done] == ["auto_accepted", "needs_review", "auto_accepted"]
    assert done[2] is pois[2]


def test_review_one_more_sighting_is_not_enough_when_two_of_three_passes_missed(tmp_path: Path) -> None:
    page = Image.new("RGB", (600, 400), "white")
    sheet = store_raw_asset(tmp_path / "raw", page, source_ref="test:recheck")
    rechecker = Rechecker(FakeLlm(lambda t, i: _answer((True, "temple"))), ResponseCache(tmp_path / "cache"))
    (poi,) = rechecker.review(page, sheet, [_poi(1)], {"p-1": _seen({0})}, 3)

    assert poi.confidence == pytest.approx(2 / 3) and poi.review_status == "needs_review"


def test_review_makes_no_call_when_every_place_was_found_by_every_pass(tmp_path: Path) -> None:
    poi = _poi(1).model_copy(update={"confidence": 1.0, "review_status": "auto_accepted"})
    done, llm = _review(tmp_path, lambda t, i: pytest.fail("no call expected"), [poi], {"p-1": _seen({0, 1})})

    assert done == [poi] and llm.calls == []


def test_review_reasks_a_reply_missing_a_number(tmp_path: Path) -> None:
    replies = iter([_answer((True, "temple")), _answer((True, "temple"), (False, None))])
    pois = [_poi(1, (100, 100)), _poi(2, (300, 100))]
    done, llm = _review(tmp_path, lambda t, i: next(replies), pois, {"p-1": _seen({0}), "p-2": _seen({0})})

    assert len(llm.calls) == 2
    assert [p.review_status for p in done] == ["auto_accepted", "needs_review"]


def test_check_unknown_or_missing_category_is_other() -> None:
    assert Check.model_validate({"n": 1, "present": True, "category": "castle"}).category == "other"
    assert Check.model_validate({"n": 1, "present": False, "category": None}).category == "other"
