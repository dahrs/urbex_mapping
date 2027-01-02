from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

from tests.fakes import FakeLlm, georef_poi
from urbex_mapping.common.llm_cache import ResponseCache
from urbex_mapping.diff.symbol_check import (
    RING_PX,
    WINDOW_PX,
    ZOOM,
    SymbolChecker,
    check_view,
    decide,
    is_checkable,
    named_for_kind,
)


def _reply(*letters: str) -> str:
    return json.dumps({"symbols": [{"letter": x, "seen": "near the centre"} for x in letters], "note": ""})


def test_decide_confirms_when_the_place_s_own_symbol_is_among_those_seen() -> None:
    assert decide("temple", ["A", "B"]).outcome == "confirmed"
    assert decide("tomb", ["J"]).outcome == "confirmed"  # a tomb is drawn with the cemetery's ⊥
    assert decide("government", ["L"]).outcome == "confirmed"  # city office ◎ as much as village office ○


def test_decide_reclassifies_as_the_first_other_kind_seen() -> None:
    result = decide("shrine", ["H", "F", "B"])
    assert (result.outcome, result.icon_class) == ("reclassified", "hospital")


def test_decide_is_not_seen_when_only_survey_points_or_unknown_symbols_are_there() -> None:
    result = decide("school", ["H", "I", "X"])
    assert (result.outcome, result.icon_class) == ("not_seen", "school")
    assert decide("school", []).outcome == "not_seen"


def test_named_for_kind_reads_the_kind_from_the_name_s_ending() -> None:
    assert named_for_kind(georef_poi(1, "長林寺", (0, 0)))
    assert named_for_kind(georef_poi(2, "走田神社", (0, 0), icon_class="shrine"))
    assert not named_for_kind(georef_poi(3, "鳥飼村", (0, 0), icon_class="shrine"))  # a village's name
    assert not named_for_kind(georef_poi(4, None, (0, 0)))


def test_is_checkable_only_for_kinds_with_a_legend_symbol() -> None:
    assert is_checkable(georef_poi(1, None, (0, 0), icon_class="hospital"))
    assert not is_checkable(georef_poi(2, None, (0, 0), icon_class="castle_site"))


def test_check_view_puts_the_enlarged_crop_beside_the_legend() -> None:
    legend = Image.new("RGB", (390, 390), "white")
    view = check_view(Image.new("RGB", (1000, 1000), "white"), (500, 500), legend)
    side = WINDOW_PX * ZOOM
    assert view.size == (side + 20 + 390, side)
    assert view.getpixel((side // 2 + RING_PX * ZOOM, side // 2)) != (255, 255, 255)  # the ring


def test_symbol_checker_asks_blind_with_the_ring_size_and_caches_the_reply(tmp_path: Path) -> None:
    images: list[bytes] = []

    def respond(text: str, sent: Sequence[bytes]) -> str:
        images.extend(sent)
        return _reply("f")

    llm = FakeLlm(respond)
    checker = SymbolChecker(llm, ResponseCache(tmp_path))
    poi = georef_poi(1, None, (500, 500), icon_class="temple").model_copy(update={"symbol": "卍"})
    page = Image.new("RGB", (1000, 1000), "white")

    first = checker.check(page, poi, 2.1)
    again = checker.check(page, poi, 2.1)

    assert (first.outcome, first.icon_class) == ("reclassified", "hospital")  # lower-case letters accepted
    assert again == first and len(llm.calls) == 1
    assert "320.0 m across" in llm.calls[0]
    assert "temple" not in llm.calls[0].split("RIGHT:")[0]  # never told what stage 2 read
    assert images[0].startswith(b"\x89PNG")


def test_symbol_checker_version_names_the_model() -> None:
    assert SymbolChecker(FakeLlm(lambda t, i: "", model="m1"), ResponseCache(Path("unused"))).version.endswith(
        "/model:m1"
    )
