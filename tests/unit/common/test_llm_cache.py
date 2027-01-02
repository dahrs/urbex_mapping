from __future__ import annotations

from pathlib import Path

from tests.fakes import FakeLlm
from urbex_mapping.common.llm_cache import ResponseCache


def test_response_cache_keys_on_system_prompt(tmp_path: Path) -> None:
    replies = iter(["a", "b"])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet A") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet B") == "b"
    assert cache.get_or_ask(llm, "q", b"img", str, system="sheet A") == "a"
    assert llm.systems == ["sheet A", "sheet B"]


def test_response_cache_reuses_reply_and_separates_salts(tmp_path: Path) -> None:
    replies = iter(["a", "b", "c"])
    llm = FakeLlm(lambda text, images: next(replies))
    cache = ResponseCache(tmp_path)
    assert cache.get_or_ask(llm, "q", b"img", str, "pass0") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, "pass0") == "a"
    assert cache.get_or_ask(llm, "q", b"img", str, "pass1") == "b"
    assert len(llm.calls) == 2
