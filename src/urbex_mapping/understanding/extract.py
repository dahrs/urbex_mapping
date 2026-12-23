"""One LLM call → validated, cached answer: page kind for a whole page, POIs for one crop (spec §2).

Every reply is parsed into a pydantic model here; nothing downstream sees free text. Replies are
cached by (model, prompt, image, pass), so re-runs during development don't spend quota — but only
once they parse: a malformed reply is re-asked, never cached.

Two corrections are made in code rather than trusted to the model, because it applied them
inconsistently when asked to (first Kyoto page, 2026-12-08):
- reading order: the model reverses right-to-left text (pre-war Japanese) only some of the time,
  and neither copying in image order nor reporting character positions made it consistent (spike
  02, 2026-12-08: the positions it gave matched the order it wrote, not the print). Japanese names
  put the kind of place last (桃山城址, 明治天皇陵, 京都驛), so a CJK label on a pre-1946 sheet that
  starts with one of a few such characters that practically never begin a name, and doesn't end
  with one, is reversed here. 池蓮 or 川賀鴨 are left alone: 池/川 begin many real names (池田).
- illegible characters: the prompt asks for "?" per character it cannot read (spike 06); the
  full-width ？ the model often writes inside Japanese text is turned into the same "?".
- entries that are plainly not places (至〜 destination markers, area and line names with no
  symbol) are dropped, and so are bare numbers (spot heights, benchmarks) even with a symbol.
"""

from __future__ import annotations

import hashlib
import io
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import get_args

from PIL import Image
from pydantic import BaseModel, ConfigDict, ValidationError, field_validator

from urbex_mapping.common.claude_cli import LlmClient, parse_json_object
from urbex_mapping.contracts.map_annotation import ILLEGIBLE_CHAR, IconClass, PageKind
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding.tiling import draw_grid

log = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
_THUMBNAIL_PX = 1024
_ICON_CLASSES = set(get_args(IconClass))
# Models occasionally emit broken JSON (spike 02: sonnet, ~1 in 50 replies); a fresh ask fixes it.
MAX_PARSE_ATTEMPTS = 3
# Horizontal Chinese/Japanese reads right-to-left on sheets before the post-war reforms.
CJK_LEFT_TO_RIGHT_FROM_YEAR = 1946
_CJK_RANGES = ((0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))
_CJK_CLASS = "".join(f"\\u{low:04x}-\\u{high:04x}" for low, high in _CJK_RANGES)
# Whitespace between two CJK characters (lookarounds, so 宇 治 川 loses both gaps).
_CJK_GAP = re.compile(f"(?<=[{_CJK_CLASS}])\\s+(?=[{_CJK_CLASS}])")
# Whitespace on either side of an illegible marker (used only in labels that contain CJK).
_ILLEGIBLE_GAP = re.compile(r"\s+(?=\?)|(?<=\?)\s+")
# Kind-of-place characters that end Japanese names and practically never begin one.
_CJK_NAME_FINAL = frozenset("址趾跡陵驛駅校墓峠廳庁署場塲")
# Label shapes that are never a place when no symbol is drawn. Japanese only so far (the only sheets
# measured); other languages rely on the prompt's rules until a sheet in them shows the need.
_NOT_PLACE_PREFIXES = ("至",)
_NOT_PLACE_SUFFIXES = ("町", "村", "區", "区", "字", "鐵道", "鉄道", "軌道", "線", "街道")
# Spot heights and benchmarks (140.5, 32.27, 5,4): a number, not a name, even with its dot/△/□ drawn
# (spike 04: opus returned them as "mountain" POIs, often with a symbol, and all views agreed).
# Seen in replies: 140.5, 5,4, ２４４．６, △99.3 (symbol copied into the label), +7.5, 17., 26 2, ・２６１・,
# 9?5 (one digit illegible). At least one digit; kanji numerals (四 六) are left alone, they may be names.
_NUMBER_ONLY = re.compile(r"[△▲・+＋\-－]*[\d０-９?？]+(?:[\s.,．，・][\d０-９?？]+)*[.．・]?")
_DIGIT = re.compile(r"[\d０-９]")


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

    @field_validator("label", "secondary_label", mode="before")
    @classmethod
    def _label_list_is_its_one_string(cls, value: object) -> object:
        """Opus sometimes wraps a label in a list (~6 of 1,059 replies, Stanford night 2): [] is no
        label, ["京都"] is 京都. A list of several strings stays invalid, so the reply is re-asked."""
        if isinstance(value, list) and len(value) <= 1 and all(isinstance(v, str) for v in value):
            log.debug("label given as a list %r, unwrapped", value)
            return value[0] if value else None
        return value


class _CropReply(BaseModel):
    pois: list[CropDetection]


class _PageKindReply(BaseModel):
    page_kind: PageKind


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


def classify_page(page: Image.Image, llm: LlmClient, cache: ResponseCache) -> PageKind:
    thumb = page.convert("RGB")
    thumb.thumbnail((_THUMBNAIL_PX, _THUMBNAIL_PX))
    return cache.get_or_ask(
        llm,
        load_prompt("page_kind"),
        png_bytes(thumb),
        lambda t: _PageKindReply.model_validate(parse_json_object(t)).page_kind,
    )


def detect_pois(
    crop: Image.Image, sheet: RawMapAsset, llm: LlmClient, cache: ResponseCache, *, salt: str
) -> list[CropDetection]:
    """POIs in crop pixels, labels in reading order. Detections outside the crop (the model misread
    the grid) and ones that are not places are dropped."""
    prompt = load_prompt("poi_extraction").format(width=crop.width, height=crop.height)
    detections = cache.get_or_ask(
        llm,
        prompt,
        png_bytes(draw_grid(crop)),
        lambda t: _CropReply.model_validate(parse_json_object(t)).pois,
        salt,
        system=poi_system_prompt(sheet),
    )
    kept = [
        _in_reading_order(_without_cjk_spacing(_ascii_illegible(d)), edition_year=sheet.edition_year)
        for d in detections
        if 0 <= d.x < crop.width and 0 <= d.y < crop.height
    ]
    if len(kept) < len(detections):
        log.debug("dropped %d detection(s) outside the crop", len(detections) - len(kept))
    places = [d for d in kept if _is_place(d)]
    if len(places) < len(kept):
        log.debug("dropped non-place label(s): %s", [d.label for d in kept if not _is_place(d)])
    return places


def poi_system_prompt(sheet: RawMapAsset) -> str:
    """The sheet the crops come from (catalogue title, year, bounds when known) and what text to expect on it."""
    area = ""
    if sheet.georeference is not None:
        west, south, east, north = sheet.georeference.bounds_lonlat
        area = f", covering longitude {west:.3f}–{east:.3f} E and latitude {south:.3f}–{north:.3f} N"
    return load_prompt("poi_system").format(title=sheet.title, edition_year=sheet.edition_year, area=area)


def _ascii_illegible(detection: CropDetection) -> CropDetection:
    """Full-width ？ (the model's usual choice inside Japanese text) → the one illegible marker; in a
    CJK label, spaces next to one go too (宇 ？ 川 → 宇?川), as between two CJK characters."""
    label = detection.label
    if label is None or ("？" not in label and ILLEGIBLE_CHAR not in label):
        return detection
    fixed = label.replace("？", ILLEGIBLE_CHAR)
    if any(low <= ord(char) <= high for char in fixed for low, high in _CJK_RANGES):
        fixed = _ILLEGIBLE_GAP.sub("", fixed)
    return detection if fixed == label else detection.model_copy(update={"label": fixed})


def _without_cjk_spacing(detection: CropDetection) -> CropDetection:
    """宇 治 川 → 宇治川: big names are printed widely spaced, and the model copies the gaps."""
    label = detection.label
    if label is None:
        return detection
    joined = _CJK_GAP.sub("", label)
    return detection if joined == label else detection.model_copy(update={"label": joined})


def _in_reading_order(detection: CropDetection, *, edition_year: int) -> CropDetection:
    label = detection.label
    if label is None or len(label) < 2 or edition_year >= CJK_LEFT_TO_RIGHT_FROM_YEAR:
        return detection
    if not any(low <= ord(char) <= high for char in label for low, high in _CJK_RANGES):
        return detection
    if label[0] in _CJK_NAME_FINAL and label[-1] not in _CJK_NAME_FINAL:
        log.debug("label %r starts with a name-final character: reversed", label)
        return detection.model_copy(update={"label": label[::-1]})
    return detection


def _is_place(detection: CropDetection) -> bool:
    label = detection.label
    if label is not None and _NUMBER_ONLY.fullmatch(label.strip()) and _DIGIT.search(label):
        return False
    if label is None or detection.symbol is not None:
        return True
    # A 至 marker may come back in image order (淀至), so check both ends for it.
    marker = label.startswith(_NOT_PLACE_PREFIXES) or label.endswith(_NOT_PLACE_PREFIXES)
    return not (marker or label.endswith(_NOT_PLACE_SUFFIXES))


def png_bytes(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    return buffer.getvalue()
