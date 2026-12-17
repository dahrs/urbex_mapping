"""Re-record the real model replies the stage 2 acceptance tests replay (uses quota; not a test).

Runs the production Annotator (detection passes + judge, ClaudeCli) on each fixture image and writes
every reply in call order to `data/fixtures/understanding/replies_<fixture>_<setup>.json`:
{"main": [...], "tie_breaker": [...]}. Re-run after changing a stage 2 prompt, then check the
acceptance bars in test_understanding.py against the new replies.

    uv run python -m tests.acceptance.record_understanding_replies
"""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from tests.fakes import FIXTURES, store_understanding_fixture
from urbex_mapping.common.claude_cli import ClaudeCli, ClaudeReply
from urbex_mapping.common.config import get_settings
from urbex_mapping.understanding.annotate import Annotator
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Judge

SETUP = "opus-medium"
IMAGES = {
    "momoyama": "ndl_1118645_6_momoyama_1024.jpg",
    "synthetic_cross_terrain_only": "synthetic_cross_terrain_only.jpg",
    "synthetic_cross_on_map": "synthetic_cross_on_map.jpg",
}


class Recording:
    """Wraps a client; keeps each reply's text in call order."""

    def __init__(self, inner: ClaudeCli) -> None:
        self._inner = inner
        self.replies: list[str] = []

    @property
    def model(self) -> str:
        return self._inner.model

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply:
        reply = self._inner.ask(text, images, system=system)
        self.replies.append(reply.text)
        return reply


def main() -> None:
    settings = get_settings()
    for name, image in IMAGES.items():
        main_llm = Recording(ClaudeCli("opus", effort="medium", timeout_s=settings.llm_timeout_s))
        tie = Recording(ClaudeCli(settings.llm_tie_breaker_model, effort="medium", timeout_s=settings.llm_timeout_s))
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "raw"
            asset = store_understanding_fixture(raw, image, source_ref=f"fixture:{name}")
            cache = ResponseCache(Path(tmp) / "cache")  # fresh: every reply is a real call
            annotator = Annotator(main_llm, cache, passes=2, judge=Judge(main_llm, tie, cache))
            annotation = annotator.annotate(asset, raw / asset.local_path)
        out = FIXTURES / "understanding" / f"replies_{name}_{SETUP}.json"
        payload = {"main": main_llm.replies, "tie_breaker": tie.replies}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        labels = [p.label_text for p in annotation.pois if p.review_status == "auto_accepted"]
        print(name, f"{len(main_llm.replies)} main + {len(tie.replies)} tie-breaker replies", labels, file=sys.stderr)


if __name__ == "__main__":
    main()
