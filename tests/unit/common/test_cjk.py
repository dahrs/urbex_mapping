from __future__ import annotations

from urbex_mapping.common.cjk import has_kana, modern_forms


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
