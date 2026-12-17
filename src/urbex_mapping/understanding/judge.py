"""Stage 2 judge: choose among the passes' draft readings of each place's name (spike 06).

The detection passes share one model's knowledge, so they can agree on a confident misreading
(朱雀天皇陵 read as the famous 明治天皇陵 by every pass, spike 04). The judge sees each tile again,
enlarged, with every judged place numbered, and the drafts as lettered options. It never writes a
reading: it picks a draft, or says "none" (every draft has a wrong character) or "unreadable",
with the positions it doubts.

Votes: `votes` calls with the main model; places they split on go to the tie-breaker model; places
whose votes split between a draft and "unreadable" get one more main-model call that lists the
readable names printed nearby (its answer is final). All calls for a tile are batched: one image,
every place of that tile numbered.

Outcome per place:
- a draft letter → that draft; a kanji draft wins over a kana one (sheets print kanji; a kana
  "reading" is a pronunciation);
- none / unreadable → the first draft, same length, with "?" at every doubted position (all of them
  if none was given) and wherever the drafts disagree (old and new forms of a character agree).
Only accepted places with a label of 2+ characters, at least one of them legible, are judged.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Literal

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from urbex_mapping.common.cjk import has_kana, modern_forms
from urbex_mapping.common.claude_cli import LlmClient
from urbex_mapping.contracts.map_annotation import ILLEGIBLE_CHAR, POICandidate
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding.extract import (
    ResponseCache,
    load_prompt,
    parse_json_object,
    png_bytes,
    poi_system_prompt,
)
from urbex_mapping.understanding.tiling import Box, crop_boxes

log = logging.getLogger(__name__)

LETTERS = "ABCDEF"
NONE, UNREADABLE = "none", "unreadable"
# Enlarge each tile up to this (≤2×): the per-place and batched judges read alike at 1.5–2× (spike 06).
JUDGE_MAX_PX = 1536
# Names printed within this many page pixels are offered as context on a draft-vs-unreadable split.
CONTEXT_RADIUS_PX = 400
_CIRCLE_PX = 22
_CONTEXT_LINE = (
    "Readable names printed near {n} on the same sheet: {names}. They may help you recognise that "
    "name, but judge only from what is printed."
)
Step = Literal["votes", "tie_breaker", "context"]


class Decision(BaseModel):
    model_config = ConfigDict(frozen=True)

    n: int = 0
    choice: str
    doubtful: list[int] = []

    @field_validator("choice", mode="before")
    @classmethod
    def _known_choice(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        value = value.strip().strip("\"'「」")
        value = value.upper() if len(value) == 1 else value.lower()  # "a" → "A", "None" → "none"
        if value not in {*LETTERS, NONE, UNREADABLE}:
            raise ValueError(f"unknown choice {value!r}")
        return value


class _Reply(BaseModel):
    decisions: list[Decision]

    @model_validator(mode="after")
    def _one_per_number(self) -> _Reply:
        numbers = [d.n for d in self.decisions]
        if len(numbers) != len(set(numbers)):
            raise ValueError(f"duplicate decision numbers: {numbers}")
        return self


class Judge:
    def __init__(self, llm: LlmClient, tie_breaker: LlmClient, cache: ResponseCache, *, votes: int = 2) -> None:
        if votes < 2:
            raise ValueError("the judge needs at least 2 votes to detect a split")
        self._llm = llm
        self._tie_breaker = tie_breaker
        self._cache = cache
        self._votes = votes

    @property
    def version(self) -> str:
        return f"judge:{self._llm.model}+{self._tie_breaker.model}/votes:{self._votes}"

    def review(
        self, page: Image.Image, sheet: RawMapAsset, pois: list[POICandidate], drafts: dict[str, list[str]]
    ) -> list[POICandidate]:
        """`pois` with judged labels; `drafts[poi_id]` = that place's draft readings, most read first."""
        judged = [p for p in pois if is_judged(p) and drafts.get(p.poi_id)]
        readable = [p for p in judged if ILLEGIBLE_CHAR not in (p.label_text or "")]
        labels: dict[str, str] = {}
        for box, places in _by_tile(page, judged).items():
            for poi_id, decision in self._decide(page, box, places, drafts, readable, sheet).items():
                labels[poi_id] = outcome(drafts[poi_id], decision)
        changed = {pid: label for pid, label in labels.items() if label != _label(pois, pid)}
        if changed:
            log.debug("judge changed %d label(s): %s", len(changed), changed)
        return [p.model_copy(update={"label_text": changed[p.poi_id]}) if p.poi_id in changed else p for p in pois]

    def _decide(
        self,
        page: Image.Image,
        box: Box,
        places: list[POICandidate],
        drafts: dict[str, list[str]],
        readable: list[POICandidate],
        sheet: RawMapAsset,
    ) -> dict[str, Decision]:
        votes: dict[str, list[Decision]] = {p.poi_id: [] for p in places}
        for i in range(self._votes):
            for pid, d in self._ask(self._llm, f"judge{i}", sheet, page, box, places, drafts).items():
                votes[pid].append(d)
        split = [p for p in places if len({d.choice for d in votes[p.poi_id]}) > 1]
        if split:
            for pid, d in self._ask(self._tie_breaker, "tie", sheet, page, box, split, drafts).items():
                votes[pid].append(d)
        finals = {pid: _majority(v) for pid, v in votes.items()}
        unsure: dict[str, list[str]] = {}
        for p in places:
            names = _nearby(p, readable)
            if _draft_vs_unreadable(votes[p.poi_id]) and names:
                unsure[p.poi_id] = names
        if unsure:
            subset = [p for p in places if p.poi_id in unsure]
            finals.update(self._ask(self._llm, "context", sheet, page, box, subset, drafts, context=unsure))
        return {pid: final or Decision(choice=UNREADABLE) for pid, final in finals.items()}

    def _ask(
        self,
        llm: LlmClient,
        salt: str,
        sheet: RawMapAsset,
        page: Image.Image,
        box: Box,
        places: list[POICandidate],
        drafts: dict[str, list[str]],
        *,
        context: dict[str, list[str]] | None = None,
    ) -> dict[str, Decision]:
        lines = [f"{n}:\n{_option_lines(drafts[p.poi_id])}" for n, p in enumerate(places, start=1)]
        context_lines = [
            _CONTEXT_LINE.format(n=n, names="、".join(context[p.poi_id]))
            for n, p in enumerate(places, start=1)
            if context and p.poi_id in context
        ]
        text = load_prompt("judge").format(options="\n".join(lines), context="\n".join(context_lines))
        counts = [len(drafts[p.poi_id][: len(LETTERS)]) for p in places]

        def parse(reply: str) -> dict[str, Decision]:
            got = {d.n: d for d in _Reply.model_validate(parse_json_object(reply)).decisions}
            if set(got) != set(range(1, len(places) + 1)):
                raise ValueError(f"decisions for {sorted(got)}, expected 1..{len(places)}")
            for n, d in got.items():
                if d.choice in LETTERS and LETTERS.index(d.choice) >= counts[n - 1]:
                    raise ValueError(f"place {n} has {counts[n - 1]} draft(s), got choice {d.choice}")
            return {places[n - 1].poi_id: d for n, d in got.items()}

        image = png_bytes(_tile_image(page, box, places))
        return self._cache.get_or_ask(llm, text, image, parse, salt, system=poi_system_prompt(sheet))


def is_judged(poi: POICandidate) -> bool:
    label = poi.label_text
    return (
        poi.review_status == "auto_accepted"
        and label is not None
        and len(label) >= 2
        and any(c != ILLEGIBLE_CHAR for c in label)
    )


def outcome(drafts: Sequence[str], decision: Decision) -> str:
    """The label a decision gives a place with these drafts (rules in the module docstring)."""
    if decision.choice in LETTERS:
        chosen = drafts[LETTERS.index(decision.choice)]
        kanji = [d for d in drafts if not has_kana(d)]
        return kanji[0] if has_kana(chosen) and kanji else chosen
    base = drafts[0]
    same_length = [d for d in drafts if len(d) == len(base)]
    doubted = set(decision.doubtful) or set(range(1, len(base) + 1))
    return "".join(
        ILLEGIBLE_CHAR if i in doubted or len({modern_forms(d[i - 1]) for d in same_length}) > 1 else char
        for i, char in enumerate(base, start=1)
    )


def _label(pois: list[POICandidate], poi_id: str) -> str | None:
    return next(p.label_text for p in pois if p.poi_id == poi_id)


def _majority(votes: list[Decision]) -> Decision | None:
    choices = [v.choice for v in votes]
    top = max(set(choices), key=choices.count)
    if choices.count(top) * 2 <= len(choices):
        return None
    return Decision(choice=top, doubtful=sorted({i for v in votes if v.choice == top for i in v.doubtful}))


def _draft_vs_unreadable(votes: list[Decision]) -> bool:
    choices = {v.choice for v in votes}
    return UNREADABLE in choices and bool(choices & set(LETTERS))


def _nearby(poi: POICandidate, readable: list[POICandidate]) -> list[str]:
    return sorted(
        {
            q.label_text
            for q in readable
            if q.poi_id != poi.poi_id and q.label_text and math.dist(q.pixel_xy, poi.pixel_xy) <= CONTEXT_RADIUS_PX
        }
    )


def _option_lines(drafts: Sequence[str]) -> str:
    return "\n".join(f"  {LETTERS[i]}. 「{d}」" for i, d in enumerate(drafts[: len(LETTERS)]))


def _by_tile(page: Image.Image, places: list[POICandidate]) -> dict[Box, list[POICandidate]]:
    """Each place in the tile (of the first pass's grid) where it sits farthest from the edges."""
    boxes = crop_boxes(*page.size)
    tiles: dict[Box, list[POICandidate]] = {}
    for poi in places:
        x, y = poi.pixel_xy

        def margin(box: Box, x: int = x, y: int = y) -> int:
            return min(x - box[0], box[2] - 1 - x, y - box[1], box[3] - 1 - y)

        tiles.setdefault(max(boxes, key=margin), []).append(poi)
    return tiles


def _tile_image(page: Image.Image, box: Box, places: list[POICandidate]) -> Image.Image:
    tile = page.crop(box).convert("RGB")
    scale = min(JUDGE_MAX_PX / max(tile.size), 2.0)
    big = tile.resize((round(tile.width * scale), round(tile.height * scale)), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(big)
    font = ImageFont.load_default(size=26)
    r = _CIRCLE_PX
    for n, poi in enumerate(places, start=1):
        cx, cy = (poi.pixel_xy[0] - box[0]) * scale, (poi.pixel_xy[1] - box[1]) * scale
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(230, 0, 0), width=3)
        draw.text((cx + r + 2, cy - r - 24), str(n), fill=(230, 0, 0), font=font, stroke_width=3, stroke_fill="white")
    return big
