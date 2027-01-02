"""A look at the old sheet itself before stage 4 lists a place (spec §4, amended 2027-01-01; spike 14).

Spike 13's review of 40 priority-1 "missing" places found 28 misread by stage 2: a shrine, temple or school
symbol where none is drawn, or another kind's symbol under the wrong kind. Both reading passes agreeing didn't
help (15 of 20 agreed readings were misreads). So each place stage 4 would list is checked blind:
- The model sees the sheet ~420 m around the place with a ring, beside lettered legend examples cut from these
  sheets (`prompts/symbol_legend.png`).
- It lists the place symbols inside the ring. It isn't told what stage 2 read: the misreads look like the
  model's expectations filling in, so it mustn't be handed one.

Against the reviewer's verdicts it dropped 25 of 26 misreads and kept 10–11 of 12 real places (two runs). On
30 close kind matches with no printed name, almost all real, it kept 24; 2 of the 6 drops were stage 2's kind
being wrong, which reclassification recovers. A place whose printed name says its kind (長林寺, 走田神社) isn't
checked: named temples and shrines are often drawn as the name beside the building plan, with no symbol.

The prompt and the legend panel are spike 14's, byte for byte, so its replies replay from the cache.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw
from pydantic import BaseModel

from urbex_mapping.common.claude_cli import LlmClient, parse_json_object
from urbex_mapping.common.llm_cache import ResponseCache, png_bytes
from urbex_mapping.contracts.map_annotation import IconClass, POICandidate
from urbex_mapping.contracts.map_diff import SymbolCheck

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
PROMPT_PATH = PROMPTS_DIR / "symbol_check.md"
LEGEND_PATH = PROMPTS_DIR / "symbol_legend.png"
WINDOW_PX = 200  # sheet pixels around the place, ~420 m on a Stanford sheet at half size
ZOOM = 2
RING_PX = 75  # sheet pixels, ~160 m radius: stage 2's position error for places it read right is ~65 m median
RING_COLOUR = (220, 40, 30)
GAP_PX = 20

# The prompt's legend letters. H and I (survey points) and X (a symbol outside the legend) say nothing about
# what kind of building or site a place is.
CLASS_OF_LETTER: dict[str, IconClass] = {
    "A": "shrine",
    "B": "temple",
    "C": "school",
    "D": "government",
    "E": "post_office",
    "F": "hospital",
    "G": "factory",
    "J": "cemetery",
    "K": "police",
    "L": "government",
}
CHECKED_CLASSES: frozenset[IconClass] = frozenset({*CLASS_OF_LETTER.values(), "tomb"})
_SAME_SYMBOL: dict[IconClass, IconClass] = {"tomb": "cemetery"}  # a tomb is drawn with the cemetery's ⊥
# Name endings that say the kind: old and new forms, as stage 2 transcribes either.
NAME_ENDINGS: dict[IconClass, tuple[str, ...]] = {
    "temple": ("寺", "院", "庵", "坊", "堂"),
    "shrine": ("神社", "社", "宮", "祠"),
    "school": ("學校", "学校", "校", "學", "学"),
    "government": ("役場", "役所", "廳", "庁", "署"),
    "post_office": ("郵便局", "局"),
    "hospital": ("病院", "醫院", "医院"),
    "factory": ("工場", "製作所", "製造所"),
    "police": ("警察署", "署", "交番", "駐在所"),
    "cemetery": ("墓地", "墓"),
    "tomb": ("陵", "墓", "塚", "墳"),
}


class _Seen(BaseModel):
    letter: str
    seen: str


class _Reply(BaseModel):
    symbols: list[_Seen]
    note: str = ""


@dataclass(frozen=True)
class CheckResult:
    outcome: SymbolCheck
    icon_class: IconClass  # what to compare the place as: another kind's when reclassified


def is_checkable(poi: POICandidate) -> bool:
    return poi.icon_class in CHECKED_CLASSES


def named_for_kind(poi: POICandidate) -> bool:
    """Whether the printed name ends in a word for the place's kind (長林寺 for a temple)."""
    label = poi.label_text
    return label is not None and label.endswith(NAME_ENDINGS.get(poi.icon_class, ()))


def decide(icon_class: IconClass, letters: list[str]) -> CheckResult:
    """The outcome from the letters seen, nearest the ring's centre first as the model lists them."""
    seen = [CLASS_OF_LETTER[x] for x in letters if x in CLASS_OF_LETTER]
    if _SAME_SYMBOL.get(icon_class, icon_class) in seen:
        return CheckResult("confirmed", icon_class)
    if seen:
        return CheckResult("reclassified", seen[0])
    return CheckResult("not_seen", icon_class)


def metres_per_pixel(pixel_to_lonlat: tuple[float, float, float, float, float, float], lat: float) -> float:
    a, b, _, d, e, _ = pixel_to_lonlat
    return math.sqrt(abs(a * e - b * d) * 111_320**2 * math.cos(math.radians(lat)))


def check_view(page: Image.Image, xy: tuple[int, int], legend: Image.Image) -> Image.Image:
    """The sheet around `xy` enlarged with the ring, the legend panel beside it (spike 14's image, exactly)."""
    half = WINDOW_PX // 2
    x, y = xy
    side = WINDOW_PX * ZOOM
    crop = page.crop((x - half, y - half, x + half, y + half)).convert("RGB").resize((side, side))
    c, r = side / 2, RING_PX * ZOOM
    ImageDraw.Draw(crop).ellipse((c - r, c - r, c + r, c + r), outline=RING_COLOUR, width=3)
    out = Image.new("RGB", (side + GAP_PX + legend.width, max(side, legend.height)), "white")
    out.paste(crop, (0, 0))
    out.paste(legend, (side + GAP_PX, 0))
    return out


class SymbolChecker:
    def __init__(self, llm: LlmClient, cache: ResponseCache) -> None:
        self._llm = llm
        self._cache = cache
        self._prompt = PROMPT_PATH.read_text("utf-8")
        with Image.open(LEGEND_PATH) as legend:
            self._legend = legend.convert("RGB")

    @property
    def version(self) -> str:
        """Part of stage 4's stage_version: a new prompt, legend or model re-checks every place."""
        digest = hashlib.sha256(PROMPT_PATH.read_bytes() + LEGEND_PATH.read_bytes()).hexdigest()[:8]
        return f"symbols:{digest}/model:{self._llm.model}"

    def check(self, page: Image.Image, poi: POICandidate, m_per_px: float) -> CheckResult:
        image = check_view(page, poi.pixel_xy, self._legend)
        prompt = self._prompt.format(size=WINDOW_PX * ZOOM, zoom=ZOOM, ring_m=round(2 * RING_PX * m_per_px, -1))
        reply = self._cache.get_or_ask(
            self._llm, prompt, png_bytes(image), lambda t: _Reply.model_validate(parse_json_object(t))
        )
        return decide(poi.icon_class, [s.letter.strip().upper() for s in reply.symbols])
