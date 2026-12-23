from __future__ import annotations

import pytest

from urbex_mapping.common.cjk import has_kana, legible_count, modern_forms, name_key, name_matches, readings_agree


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


def test_name_key_modernises_forms_and_drops_a_trailing_station_suffix() -> None:
    assert name_key("稻荷驛") == "稲荷"
    assert name_key("駅") == "駅"  # too short to drop
    assert name_key("京都駅") == "京都"


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("勸修寺", "勧修寺"),  # old vs new form
        ("稻荷驛", "稲荷"),
        ("??天皇陵", "朱雀天皇陵"),  # wildcards, same length
        ("東福寺", "東福寺本堂"),  # containment, 3+ characters
        ("妙法院", "妙法院門跡"),
    ],
)
def test_name_matches(label: str, name: str) -> None:
    assert name_matches(label, name)


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("??天皇陵", "天皇陵"),  # wildcards need the same length
        ("東山", "東山区"),  # containment needs 3+ characters
        ("仁明天皇陵", "朱雀天皇陵"),
        ("?寺", "東福寺"),
    ],
)
def test_name_does_not_match(label: str, name: str) -> None:
    assert not name_matches(label, name)


def test_name_matches_a_contained_name_only_for_a_feature_of_the_same_kind() -> None:
    assert not name_matches("清閑寺", "清閑寺横断地下道", same_kind=False)
    assert name_matches("清閑寺", "清閑寺", same_kind=False)


def test_legible_count_skips_illegible_characters() -> None:
    assert legible_count("??天皇陵") == 3
