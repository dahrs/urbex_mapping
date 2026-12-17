from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FakeLlm, store_raw_asset
from urbex_mapping.contracts.map_annotation import POICandidate, ReviewStatus
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Decision, Judge, is_judged, outcome

Respond = Callable[[str, Sequence[bytes]], str]


def _poi(
    n: int, label: str | None, xy: tuple[int, int] = (100, 100), status: ReviewStatus = "auto_accepted"
) -> POICandidate:
    return POICandidate(
        poi_id=f"p-{n}",
        pixel_xy=xy,
        label_text=label,
        label_translation=None,
        known_as=None,
        icon_class="temple",
        description=None,
        symbol=None,
        confidence=1.0,
        review_status=status,
    )


def _answer(*choices: str | tuple[str, list[int]]) -> str:
    decisions = [
        {"n": n, "choice": c, "doubtful": []} if isinstance(c, str) else {"n": n, "choice": c[0], "doubtful": c[1]}
        for n, c in enumerate(choices, start=1)
    ]
    return json.dumps({"decisions": decisions})


def _numbers(text: str) -> list[int]:
    """The place numbers a judge prompt lists ("1:", "2:" …)."""
    return [int(n) for n in re.findall(r"^(\d+):$", text, flags=re.MULTILINE)]


def _sheet(tmp_path: Path, size: tuple[int, int] = (600, 400)) -> tuple[RawMapAsset, Image.Image]:
    page = Image.new("RGB", size, "white")
    return store_raw_asset(tmp_path / "raw", page, source_ref="test:judge"), page


def _judge(tmp_path: Path, main: Respond, tie: Respond | None = None) -> tuple[Judge, FakeLlm, FakeLlm]:
    llm = FakeLlm(main, model="main")
    tie_breaker = FakeLlm(tie or (lambda t, i: pytest.fail("tie-breaker not expected")), model="tie")
    return Judge(llm, tie_breaker, ResponseCache(tmp_path / "cache")), llm, tie_breaker


# ---- outcome rules


def test_outcome_letter_takes_that_draft() -> None:
    assert outcome(["月?南陵", "月輪南陵"], Decision(choice="B")) == "月輪南陵"


def test_outcome_prefers_a_kanji_draft_over_a_chosen_kana_one() -> None:
    assert outcome(["いなり", "稻荷"], Decision(choice="A")) == "稻荷"
    assert outcome(["いなり"], Decision(choice="A")) == "いなり"  # no kanji alternative: keep it


def test_outcome_rejection_keeps_length_with_doubted_positions_illegible() -> None:
    assert outcome(["朱雀天皇陵"], Decision(choice="none", doubtful=[1, 2])) == "??天皇陵"


def test_outcome_rejection_without_positions_makes_every_character_illegible() -> None:
    assert outcome(["女人堂"], Decision(choice="unreadable")) == "???"


def test_outcome_rejection_marks_where_drafts_disagree_but_not_old_and_new_forms() -> None:
    drafts = ["稻荷神社", "稲荷袖社", "稲荷"]  # 稻/稲 agree; 神/袖 differ; the 2-character draft is ignored
    assert outcome(drafts, Decision(choice="none", doubtful=[4])) == "稻荷??"


def test_outcome_ignores_doubtful_positions_beyond_the_draft() -> None:
    assert outcome(["東福寺"], Decision(choice="none", doubtful=[2, 9])) == "東?寺"


def test_decision_normalises_case_quotes_and_spaces_of_a_choice() -> None:
    assert [Decision(choice=c).choice for c in ("a", " B ", "「C」", "None", "UNREADABLE")] == [
        "A",
        "B",
        "C",
        "none",
        "unreadable",
    ]


def test_decision_rejects_unknown_choice() -> None:
    with pytest.raises(ValueError, match="unknown choice"):
        Decision(choice="maybe")


def test_is_judged_skips_review_single_character_and_fully_illegible_labels() -> None:
    assert is_judged(_poi(0, "東福寺"))
    assert not is_judged(_poi(0, "東福寺", status="needs_review"))
    assert not is_judged(_poi(0, "寺"))
    assert not is_judged(_poi(0, "???"))
    assert not is_judged(_poi(0, None))


# ---- voting


def test_review_unanimous_votes_need_no_tie_breaker(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    judge, llm, _ = _judge(tmp_path, lambda t, i: _answer("B"))
    out = judge.review(page, sheet, [_poi(0, "神恭天皇陵")], {"p-0": ["神恭天皇陵", "仲恭天皇陵"]})
    assert [p.label_text for p in out] == ["仲恭天皇陵"]
    assert len(llm.calls) == 2
    assert "「神恭天皇陵」" in llm.calls[0] and "「仲恭天皇陵」" in llm.calls[0]


def test_review_split_goes_to_tie_breaker_for_the_split_places_only(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    votes = iter([_answer("A", "A"), _answer("A", "none")])
    judge, llm, tie = _judge(tmp_path, lambda t, i: next(votes), tie=lambda t, i: _answer(("none", [1])))
    pois = [_poi(0, "東福寺", (100, 100)), _poi(1, "通天橋", (500, 300))]
    out = judge.review(page, sheet, pois, {"p-0": ["東福寺"], "p-1": ["通天橋"]})

    assert [p.label_text for p in out] == ["東福寺", "?天橋"]
    assert len(llm.calls) == 2 and len(tie.calls) == 1
    assert _numbers(tie.calls[0]) == [1] and "「通天橋」" in tie.calls[0] and "東福寺" not in tie.calls[0]


def test_review_draft_vs_unreadable_split_asks_again_with_nearby_names(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    replies = iter([_answer("A", "A"), _answer("A", "unreadable")])

    def main(text: str, images: Sequence[bytes]) -> str:
        return _answer("A") if "Readable names printed near" in text else next(replies)

    judge, llm, _ = _judge(tmp_path, main, tie=lambda t, i: _answer("unreadable"))
    pois = [_poi(0, "東福寺", (100, 100)), _poi(1, "月輪南陵", (150, 120))]
    out = judge.review(page, sheet, pois, {"p-0": ["東福寺"], "p-1": ["月輪南陵"]})

    assert [p.label_text for p in out] == ["東福寺", "月輪南陵"]  # the context call's answer is final
    context = [c for c in llm.calls if "Readable names printed near" in c]
    assert len(context) == 1 and "東福寺" in context[0] and _numbers(context[0]) == [1]


def test_review_draft_vs_unreadable_without_nearby_names_keeps_the_majority(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    votes = iter([_answer("A"), _answer("unreadable")])
    judge, llm, _ = _judge(tmp_path, lambda t, i: next(votes), tie=lambda t, i: _answer("unreadable"))
    out = judge.review(page, sheet, [_poi(0, "女人堂")], {"p-0": ["女人堂"]})
    assert [p.label_text for p in out] == ["???"]
    assert len(llm.calls) == 2


def test_review_three_way_split_is_unreadable(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    votes = iter([_answer("A"), _answer("B")])
    judge, _, _ = _judge(tmp_path, lambda t, i: next(votes), tie=lambda t, i: _answer("none"))
    out = judge.review(page, sheet, [_poi(0, "三寶院")], {"p-0": ["三寶院", "三宝院"]})
    assert [p.label_text for p in out] == ["???"]


def test_review_leaves_unjudged_places_alone_and_makes_no_call_without_judged_ones(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    judge, llm, _ = _judge(tmp_path, lambda t, i: pytest.fail("no call expected"))
    pois = [_poi(0, "寺"), _poi(1, "東福寺", status="needs_review"), _poi(2, None), _poi(3, "??")]
    assert judge.review(page, sheet, pois, {p.poi_id: [p.label_text or ""] for p in pois}) == pois
    assert judge.review(page, sheet, [_poi(4, "東福寺")], {}) == [_poi(4, "東福寺")]  # no drafts: not judged
    assert llm.calls == []


def test_review_batches_each_tile_separately_numbering_from_one(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path, size=(2000, 500))
    judge, llm, _ = _judge(tmp_path, lambda t, i: _answer(*["A"] * len(_numbers(t))))
    pois = [_poi(0, "東福寺", (100, 100)), _poi(1, "通天橋", (200, 300)), _poi(2, "勸修寺", (1900, 200))]
    judge.review(page, sheet, pois, {p.poi_id: [p.label_text or ""] for p in pois})

    assert sorted(_numbers(c) for c in llm.calls) == [[1], [1], [1, 2], [1, 2]]  # 2 tiles × 2 votes


def test_review_reasks_an_incomplete_or_impossible_reply_and_caches_the_good_one(tmp_path: Path) -> None:
    sheet, page = _sheet(tmp_path)
    replies = iter([_answer("A"), _answer("C", "A"), _answer("A", "B")] * 2)  # 1st: n=2 missing; 2nd: no draft C
    judge, llm, _ = _judge(tmp_path, lambda t, i: next(replies))
    pois = [_poi(0, "東福寺", (100, 100)), _poi(1, "月?南陵", (300, 200))]
    drafts = {"p-0": ["東福寺"], "p-1": ["月?南陵", "月輪南陵"]}

    out = judge.review(page, sheet, pois, drafts)
    assert [p.label_text for p in out] == ["東福寺", "月輪南陵"]
    calls = len(llm.calls)
    judge.review(page, sheet, pois, drafts)
    assert len(llm.calls) == calls  # cached


def test_judge_needs_at_least_two_votes(tmp_path: Path) -> None:
    llm = FakeLlm(lambda t, i: "")
    with pytest.raises(ValueError, match="at least 2 votes"):
        Judge(llm, llm, ResponseCache(tmp_path), votes=1)
