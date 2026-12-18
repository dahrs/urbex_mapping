from __future__ import annotations

import pytest

from urbex_mapping.common.cjk import has_kana, modern_forms, readings_agree


def test_modern_forms_maps_old_character_forms_to_post_war_ones() -> None:
    assert modern_forms("勸修寺") == modern_forms("勧修寺") == "勧修寺"
    assert modern_forms("稻荷驛") == "稲荷駅"
    assert modern_forms("三寶院") == "三宝院"


def test_modern_forms_folds_full_width_characters_and_drops_spaces() -> None:
    assert modern_forms("宇 治　川？") == "宇治川?"
    assert modern_forms("ＡＢ１") == "AB1"


def test_modern_forms_leaves_modern_text_unchanged() -> None:
    assert modern_forms("東福寺") == "東福寺"


def test_has_kana_finds_hiragana_and_katakana_only() -> None:
    assert has_kana("いなり") and has_kana("ハイツ")
    assert not has_kana("稻荷") and not has_kana("?天皇陵")


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("稻荷神社", "稲荷神社"),
        ("月?南陵", "月輪南陵"),
        ("?寺", "東寺"),
        ("東 福寺", "東福寺"),
        ("??天皇陵", "朱雀天皇陵"),
    ],
)
def test_readings_agree_on_forms_spacing_and_illegible_characters(a: str, b: str) -> None:
    assert readings_agree(a, b) and readings_agree(b, a)


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("??", "東山"),
        ("???天皇陵", "朱雀天皇陵"),
        ("東福寺", "東寺"),
        ("仁明天皇陵", "朱雀天皇陵"),
        ("", ""),
        ("?", "?"),
    ],
)
def test_readings_disagree_on_length_a_different_character_or_too_little_read(a: str, b: str) -> None:
    assert not readings_agree(a, b)
