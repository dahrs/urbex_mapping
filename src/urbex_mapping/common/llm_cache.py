"""LLM replies cached on disk, keyed on model, prompt and image, so a re-run replays instead of re-asking
(spec §5). Used by every stage that asks a model: stage 2's readings, stage 4's symbol check."""

from __future__ import annotations

import hashlib
import io
import logging
from collections.abc import Callable
from pathlib import Path

from PIL import Image
from pydantic import ValidationError

from urbex_mapping.common.claude_cli import LlmClient

log = logging.getLogger(__name__)

# Models occasionally emit broken JSON (spike 02: sonnet, ~1 in 50 replies); a fresh ask fixes it.
MAX_PARSE_ATTEMPTS = 3


class ResponseCache:
    """Reply text per key, as files under `<dir>/<key[:2]>/<key>.txt`."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def get_or_ask[T](
        self,
        llm: LlmClient,
        text: str,
        image: bytes,
        parse: Callable[[str], T],
        salt: str = "",
        *,
        system: str | None = None,
    ) -> T:
        """`parse(reply)`, from cache or a fresh call. A reply `parse` rejects is re-asked, never cached."""
        parts = [llm.model.encode(), text.encode(), image, salt.encode()]
        if system is not None:  # appended only when set, so system-less keys stay as they were
            parts.append(system.encode())
        key = hashlib.sha256(b"\0".join(parts)).hexdigest()
        path = self._dir / key[:2] / f"{key}.txt"
        if path.exists():
            return parse(path.read_text(encoding="utf-8"))
        for attempt in range(1, MAX_PARSE_ATTEMPTS + 1):
            reply = llm.ask(text, [image], system=system)
            log.debug(
                "llm call %s: %d in / %d out tokens, %d ms",
                key[:8],
                reply.input_tokens,
                reply.output_tokens,
                reply.duration_ms,
            )
            try:
                parsed = parse(reply.text)
            except (ValueError, ValidationError) as err:
                if attempt == MAX_PARSE_ATTEMPTS:
                    raise ValueError(f"LLM reply {key[:8]} unparseable after {attempt} attempts: {err}") from err
                log.warning(
                    "LLM reply %s unparseable, re-asking (%d/%d): %s", key[:8], attempt, MAX_PARSE_ATTEMPTS, err
                )
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(reply.text, encoding="utf-8")
            return parsed
        raise AssertionError("unreachable: the last attempt always returns or raises")


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
