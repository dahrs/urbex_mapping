from __future__ import annotations

import pytest

from urbex_mapping.common.japanese_dates import kanji_number, years_in


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("六", 6),
        ("十", 10),
        ("十一", 11),
        ("二十", 20),
        ("二十三", 23),
        ("廿三", 23),
        ("元", 1),
        ("14", 14),
        ("１４", 14),
    ],
)
def test_kanji_number(text: str, value: int) -> None:
    assert kanji_number(text) == value


@pytest.mark.parametrize("text", ["", "十十", "百", "年", "一二十", "十二三"])
def test_kanji_number_rejects_what_is_not_a_number(text: str) -> None:
    with pytest.raises(ValueError, match="not a number"):
        kanji_number(text)


def test_years_in_reads_a_sheet_margin_note_with_same_era_references() -> None:
    # Stanford xk687yp0207 (京都東南部), left margin
    assert years_in("大正十一年測圖昭和二年修正測圖同六年部分修正測圖") == [1922, 1927, 1931]


@pytest.mark.parametrize(
    ("text", "years"),
    [
        ("明治四十二年測圖", [1909]),
        ("昭和元年修正", [1926]),
        ("大正 14 年 鐵道補入", [1925]),
        ("昭和十二年三月三十日發行", [1937]),  # the month and day are not years
        ("printed 1931, revised 昭和八年", [1931, 1933]),
        ("昭和七年十月二十五日印刷同十月三十日發行", [1932]),  # 同十月 is a month (Stanford sk812bn3642)
        ("同五年修正", []),  # 同 with no era before it
        ("昭和十十年修正 同三年", [1928]),  # an unreadable numeral drops that date only
        ("縮尺二万五千分一", []),
    ],
)
def test_years_in(text: str, years: list[int]) -> None:
    assert years_in(text) == years
