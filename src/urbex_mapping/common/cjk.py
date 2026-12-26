"""Chinese/Japanese text helpers shared by the stages that compare names (understanding, georeference, diff).

Pre-1946 Japanese sheets print traditional character forms (驛, 學, 寶 …) where modern sources
(OpenStreetMap, gazetteers) use the post-war forms (駅, 学, 宝). To compare two names, map both
through `modern_forms` first; never rewrite a stored label with it — labels keep the printed form.
"""

from __future__ import annotations

import re
import unicodedata

from urbex_mapping.contracts.map_annotation import ILLEGIBLE_CHAR

# Traditional → post-war (shinjitai) forms seen on Kyoto sheets so far, plus common map vocabulary.
# Extend when a sheet shows a pair that is missing; a missing pair makes a correct reading look wrong.
_OLD = (
    "寶隨驛學黑舊廣國圖臺會藏傳嶋嶽龍澤濱邊齋櫻萬號樂禮靈鐵當稻佛德眞圓龜總條瀧壽榮豐"
    "將應攝濟縣廳燈勸覺滿惠嚴戰歸氣醫參單兒莊增獻淺稱禪"
)
_NEW = (
    "宝随駅学黒旧広国図台会蔵伝島岳竜沢浜辺斎桜万号楽礼霊鉄当稲仏徳真円亀総条滝寿栄豊"
    "将応摂済県庁灯勧覚満恵厳戦帰気医参単児荘増献浅称禅"
)
_OLD_TO_NEW = str.maketrans(_OLD, _NEW)
_KANA = re.compile("[\\u3040-\\u30ff]")  # hiragana and katakana
_SPACES = re.compile(r"\s+")


def modern_forms(text: str) -> str:
    """`text` with full-width/compatibility forms folded (NFKC), old character forms modernised and
    spaces removed: a comparison key, not a display form."""
    return _SPACES.sub("", unicodedata.normalize("NFKC", text).translate(_OLD_TO_NEW))


def has_kana(text: str) -> bool:
    return _KANA.search(text) is not None


def readings_agree(a: str, b: str) -> bool:
    """Two readings of one printed name agree: equal after `modern_forms`, or the same length with every
    position equal or illegible ("?") in one of them, and at least half of the characters read alike in
    both (so "??" never agrees with an arbitrary two-character name)."""
    x, y = modern_forms(a), modern_forms(b)
    if x == y:
        return any(c != ILLEGIBLE_CHAR for c in x)
    if len(x) != len(y) or not x:
        return False
    if any(p != q and ILLEGIBLE_CHAR not in (p, q) for p, q in zip(x, y, strict=True)):
        return False
    alike = sum(p == q != ILLEGIBLE_CHAR for p, q in zip(x, y, strict=True))
    return alike >= max(1, len(x) // 2)


MIN_CONTAINED = 3  # 東福寺 inside 東福寺本堂, but not 東山 inside 東山区


def name_key(text: str) -> str:
    """Comparison key of a place name: `modern_forms`, with a trailing 駅 dropped (稻荷驛 = 稲荷)."""
    key = modern_forms(text)
    return key[:-1] if len(key) > 2 and key.endswith("駅") else key


def legible_count(label: str) -> int:
    return sum(c != ILLEGIBLE_CHAR for c in label)


def name_matches(label: str, name: str, *, same_kind: bool = True) -> bool:
    """A printed label names a modern feature: equal keys, "?" as one character of the same length, or one
    containing the other (3+ characters) — the last only for a feature of the label's kind (`same_kind`:
    清閑寺 is not the underpass 清閑寺横断地下道)."""
    a, b = name_key(label), name_key(name)
    if ILLEGIBLE_CHAR in a:
        return len(a) == len(b) and all(x in (ILLEGIBLE_CHAR, y) for x, y in zip(a, b, strict=True))
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return same_kind and len(short) >= MIN_CONTAINED and short in long_
