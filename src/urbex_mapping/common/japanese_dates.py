"""Western years from Japanese era dates as printed on old sheets (明治/大正/昭和, kanji numerals, 元年, 同).

A sheet's margin note reads like 大正十一年測圖昭和二年修正測圖同六年部分修正測圖: surveyed Taishō 11
(1922), revised Shōwa 2 (1927), partly revised "the same era" 6 (Shōwa 6, 1931). 同 refers to the era
named last. Western years (1931) are also picked up.
"""

from __future__ import annotations

import logging
import re
import unicodedata

log = logging.getLogger(__name__)

ERA_START = {"明治": 1868, "大正": 1912, "昭和": 1926}
_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_ERA_YEAR = re.compile(r"(明治|大正|昭和|同)\s*([元〇零一二三四五六七八九十廿卅\d]+)\s*年")
_WESTERN_YEAR = re.compile(r"(?<!\d)(18[6-9]\d|19[0-4]\d)(?!\d)")


def kanji_number(text: str) -> int:
    """十一 → 11, 二十三 → 23, 廿三 → 23, 六 → 6, 元 → 1, also Arabic digits. Raises ValueError otherwise."""
    text = unicodedata.normalize("NFKC", text)
    if text == "元":
        return 1
    if text.isdigit():
        return int(text)
    text = text.replace("廿", "二十").replace("卅", "三十")
    if not text or any(c not in _DIGITS and c != "十" for c in text):
        raise ValueError(f"not a number: {text!r}")
    if "十" not in text:
        return int("".join(str(_DIGITS[c]) for c in text))
    tens, _, ones = text.partition("十")
    if "十" in ones or len(tens) > 1 or len(ones) > 1:
        raise ValueError(f"not a number: {text!r}")
    return (_DIGITS[tens] if tens else 1) * 10 + (_DIGITS[ones] if ones else 0)


def years_in(text: str) -> list[int]:
    """Every year a date note names, in order. A 同 with no era before it is ignored."""
    text = unicodedata.normalize("NFKC", text)
    era: str | None = None
    found: list[tuple[int, int]] = []
    era_spans = []
    for match in _ERA_YEAR.finditer(text):
        era_spans.append(match.span())
        name, number = match.groups()
        if name != "同":
            era = name
        if era is None:
            continue
        try:
            found.append((match.start(), ERA_START[era] + kanji_number(number) - 1))
        except ValueError as err:  # e.g. a misread numeral: that date is unusable, the others are not
            log.debug("skipping era date %r: %s", match.group(), err)
    for match in _WESTERN_YEAR.finditer(text):
        if not any(start <= match.start() < end for start, end in era_spans):
            found.append((match.start(), int(match.group())))
    return [year for _, year in sorted(found)]
