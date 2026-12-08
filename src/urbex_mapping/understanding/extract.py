"""One LLM call → validated, cached answer: page kind for a whole page, POIs for one crop (spec §2).

Every reply is parsed into a pydantic model here; nothing downstream sees free text. Replies are
cached by (model, prompt, image, pass), so re-runs during development don't spend quota — but only
once they parse: a malformed reply is re-asked, never cached.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any, get_args

from PIL import Image
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from urbex_mapping.common.claude_cli import LlmClient
from urbex_mapping.contracts.map_annotation import IconClass, PageKind
from urbex_mapping.understanding.tiling import draw_grid

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
_THUMBNAIL_PX = 1024
_ICON_CLASSES = set(get_args(IconClass))
# Models occasionally emit broken JSON (spike 02: sonnet, ~1 in 50 replies); a fresh ask fixes it.
MAX_PARSE_ATTEMPTS = 3


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")


def prompt_version(*names: str) -> str:
    """Short hash of the prompt files, so any wording change invalidates cached output (spec §5)."""
    digest = hashlib.sha256("".join(load_prompt(n) for n in names).encode()).hexdigest()
    return digest[:8]


class CropDetection(BaseModel):
    model_config = ConfigDict(frozen=True)

    x: int
    y: int
    label: str | None = None
    secondary_label: str | None = None
    translation: str | None = None
    known_as: str | None = None
    category: IconClass = "other"
    description: str | None = None
    symbol: str | None = None

    @field_validator("category", mode="before")
    @classmethod
    def _unknown_category_is_other(cls, value: object) -> object:
        if isinstance(value, str) and value not in _ICON_CLASSES:
            log.debug("unknown POI category %r mapped to other", value)
            return "other"
        return value


class _CropReply(BaseModel):
    pois: list[CropDetection]


class _PageKindReply(BaseModel):
    page_kind: PageKind


class ResponseCache:
    """Reply text per key, as files under `<dir>/<key[:2]>/<key>.txt`."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory

    def get_or_ask[T](self, llm: LlmClient, text: str, image: bytes, parse: Callable[[str], T], salt: str = "") -> T:
        """`parse(reply)`, from cache or a fresh call. A reply `parse` rejects is re-asked, never cached."""
        key = hashlib.sha256(b"\0".join([llm.model.encode(), text.encode(), image, salt.encode()])).hexdigest()
        path = self._dir / key[:2] / f"{key}.txt"
        if path.exists():
            return parse(path.read_text(encoding="utf-8"))
        for attempt in range(1, MAX_PARSE_ATTEMPTS + 1):
            reply = llm.ask(text, [image])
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


def classify_page(page: Image.Image, llm: LlmClient, cache: ResponseCache) -> PageKind:
    thumb = page.convert("RGB")
    thumb.thumbnail((_THUMBNAIL_PX, _THUMBNAIL_PX))
    return cache.get_or_ask(
        llm, load_prompt("page_kind"), _png(thumb), lambda t: _PageKindReply.model_validate(_json_object(t)).page_kind
    )


def detect_pois(crop: Image.Image, llm: LlmClient, cache: ResponseCache, *, salt: str) -> list[CropDetection]:
    """POIs in crop pixels. Detections outside the crop are dropped (the model misread the grid)."""
    prompt = load_prompt("poi_extraction").format(width=crop.width, height=crop.height)
    detections = cache.get_or_ask(
        llm, prompt, _png(draw_grid(crop)), lambda t: _CropReply.model_validate(_json_object(t)).pois, salt
    )
    inside = [d for d in detections if 0 <= d.x < crop.width and 0 <= d.y < crop.height]
    if len(inside) < len(detections):
        log.debug("dropped %d detection(s) outside the crop", len(detections) - len(inside))
    return inside


def _json_object(text: str) -> dict[str, Any]:
    """The outermost {...} in the reply — tolerates a stray code fence or sentence around it."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"no JSON object in LLM reply: {text[:200]!r}")
    parsed: dict[str, Any] = json.loads(text[start : end + 1])
    return parsed


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
