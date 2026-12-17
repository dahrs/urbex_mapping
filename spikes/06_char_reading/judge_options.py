"""Spike 06, round 2: the judge chooses among the draft readings; it does not read the name again.

The judge sees the place circled and the passes' draft readings as lettered options. It answers
with an option letter, "none" (every draft has a character that differs from the print) or
"unreadable" (too unclear to tell), and for none/unreadable the 1-based positions of the
characters it doubts. Votes: 2 opus; sonnet breaks a split; a split between an option and
"unreadable" goes to one more opus call with the readable names nearby (final).

Outcome: an option keeps that reading — a kanji option over a kana one when both exist. None or
unreadable keeps the draft's length: the doubted positions (all, if none were given), and any
position where the drafts differ, become "?".

Two forms of the same judge:
- per place: an enlarged crop around each place (as round 1);
- batched: one image per page (enlarged to ≤1536 px) with every judged place numbered; one call
  answers for all of them. Sonnet and the context call are batched the same way.
"""

from __future__ import annotations

import math
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from urbex_mapping.common.claude_cli import LlmClient
from urbex_mapping.contracts.map_annotation import POICandidate
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding import extract
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.merge import DEFAULT_RADIUS_PX, PageDetection, _center, _groups

LETTERS = "ABCDEF"
BATCH_MAX_PX = 1536
JUDGE_WINDOW_PX = 320
JUDGE_PX = 960
CONTEXT_RADIUS_PX = 400
_KANA = re.compile("[\u3040-\u30ff]")


def normalize(char: str) -> str:
    """Old and new forms of a character count as the same (set by run.py to spike 04's table)."""
    return char


_RULES = """Look at the print character by character and decide which draft matches it:
- the letter of the draft that matches the print (if several do, the one with fewer "?");
- "none" if every draft has at least one character that differs from the print;
- "unreadable" if the print is too unclear to tell.
Judge only from the print, not from places you know. Do not write a new reading. For "none" or
"unreadable", also give "doubtful": the 1-based positions of the characters you cannot confirm in
the draft listed first (e.g. [1, 2]); [] after a letter."""

PER_PLACE = """The image is an enlarged crop of the sheet described in the system prompt. A red circle marks a
place; its printed name is next to it. Readers drafted these transcriptions of that name ("?" =
a character they could not make out):
{options}
{context}
{rules}

Reply with JSON only, no prose and no code fence:
{{"choice": "A", "doubtful": []}}"""

BATCHED = """The image shows the sheet described in the system prompt (or a crop of it), with numbered red
circles. Each circle marks a place; its printed name is next to it. For each number, readers
drafted these transcriptions of that place's name ("?" = a character they could not make out):
{options}
{context}
{rules}
Answer for every number listed.

Reply with JSON only, no prose and no code fence:
{{"decisions": [{{"n": 1, "choice": "A", "doubtful": []}}]}}"""

CONTEXT_LINE = (
    "Readable names printed nearby on the same sheet{where}: {names}. They may help you recognise "
    "the name, but judge only from what is printed."
)


class Decision(BaseModel):
    n: int = 0
    choice: str  # "A".."F", "none" or "unreadable"
    doubtful: list[int] = []

    def model_post_init(self, _: Any) -> None:
        if self.choice not in {*LETTERS, "none", "unreadable"}:
            raise ValueError(f"unknown choice {self.choice!r}")


class _Batch(BaseModel):
    decisions: list[Decision]


# Loaded by file path (not as a package module), so the postponed annotation needs the name given.
_Batch.model_rebuild(_types_namespace={"Decision": Decision})


def options_by_poi(pois: list[POICandidate], dets: list[PageDetection]) -> dict[str, list[str]]:
    """Each place's distinct draft readings, most frequent first, kanji before kana."""
    groups = sorted(_groups(dets, DEFAULT_RADIUS_PX), key=lambda g: (_center(g)[1], _center(g)[0]))
    out: dict[str, list[str]] = {}
    for poi, group in zip(pois, groups, strict=True):
        labels = [m.detection.label for m in group if m.detection.label]
        counts = {lab: labels.count(lab) for lab in labels}
        out[poi.poi_id] = sorted(counts, key=lambda lab: (bool(_KANA.search(lab)), -counts[lab]))
    return out


def _option_lines(options: list[str]) -> str:
    return "\n".join(f"  {LETTERS[i]}. 「{o}」" for i, o in enumerate(options[: len(LETTERS)]))


def _judged_places(pois: list[POICandidate]) -> list[POICandidate]:
    return [
        p
        for p in pois
        if p.review_status == "auto_accepted" and p.label_text and len(p.label_text) >= 2 and _legible(p.label_text)
    ]


def _legible(label: str) -> bool:
    return any(c != "?" for c in label)


def _per_place_image(page: Image.Image, poi: POICandidate) -> bytes:
    x, y = poi.pixel_xy
    half = JUDGE_WINDOW_PX // 2
    left = min(max(x - half, 0), max(page.width - JUDGE_WINDOW_PX, 0))
    top = min(max(y - half, 0), max(page.height - JUDGE_WINDOW_PX, 0))
    window = page.crop((left, top, min(left + JUDGE_WINDOW_PX, page.width), min(top + JUDGE_WINDOW_PX, page.height)))
    scale = JUDGE_PX / max(window.size)
    big = window.resize((round(window.width * scale), round(window.height * scale)), Image.Resampling.LANCZOS)
    cx, cy, r = (x - left) * scale, (y - top) * scale, 28
    ImageDraw.Draw(big).ellipse((cx - r, cy - r, cx + r, cy + r), outline=(230, 0, 0), width=4)
    return extract.png_bytes(big)


def _batched_image(page: Image.Image, places: list[POICandidate]) -> bytes:
    scale = min(BATCH_MAX_PX / max(page.size), 2.0)
    big = page.resize((round(page.width * scale), round(page.height * scale)), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(big)
    font = ImageFont.load_default(size=26)
    for n, poi in enumerate(places, start=1):
        cx, cy, r = poi.pixel_xy[0] * scale, poi.pixel_xy[1] * scale, 22
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(230, 0, 0), width=3)
        draw.text((cx + r + 2, cy - r - 24), str(n), fill=(230, 0, 0), font=font, stroke_width=3, stroke_fill="white")
    return extract.png_bytes(big)


def _context(poi: POICandidate, readable: list[POICandidate]) -> list[str]:
    return sorted(
        {
            q.label_text
            for q in readable
            if q.poi_id != poi.poi_id and q.label_text and math.dist(q.pixel_xy, poi.pixel_xy) <= CONTEXT_RADIUS_PX
        }
    )


def _final(votes: list[Decision]) -> Decision | None:
    kinds = [v.choice for v in votes]
    top = max(set(kinds), key=kinds.count)
    if kinds.count(top) * 2 <= len(kinds):  # no majority
        return None
    doubtful = sorted({i for v in votes if v.choice == top for i in v.doubtful})
    return Decision(choice=top, doubtful=doubtful)


def _needs_context(votes: list[Decision]) -> bool:
    kinds = {v.choice for v in votes}
    return "unreadable" in kinds and bool(kinds & set(LETTERS)) and len(kinds) > 1


def outcome(options: list[str], decision: Decision) -> str:
    if decision.choice in LETTERS and LETTERS.index(decision.choice) < len(options):
        chosen = options[LETTERS.index(decision.choice)]
        kanji = [o for o in options if not _KANA.search(o)]
        return kanji[0] if _KANA.search(chosen) and kanji else chosen
    base = options[0]
    same_length = [o for o in options if len(o) == len(base)]
    doubted = set(decision.doubtful) or set(range(1, len(base) + 1))
    return "".join(
        "?" if i in doubted or len({normalize(o[i - 1]) for o in same_length}) > 1 else c
        for i, c in enumerate(base, start=1)
    )


def judge_per_place(
    page: Image.Image,
    pois: list[POICandidate],
    options: dict[str, list[str]],
    sheet: RawMapAsset,
    opus: LlmClient,
    sonnet: LlmClient,
    cache: ResponseCache,
) -> tuple[list[POICandidate], list[dict[str, Any]]]:
    system = extract.poi_system_prompt(sheet)
    places = _judged_places(pois)
    readable = [p for p in places if "?" not in (p.label_text or "")]
    decided: dict[str, tuple[str, list[str], str]] = {}
    for poi in places:
        opts = options[poi.poi_id]
        image = _per_place_image(page, poi)

        def ask(llm: LlmClient, salt: str, context: str = "", image: bytes = image, opts: list[str] = opts) -> Decision:
            text = PER_PLACE.format(options=_option_lines(opts), context=context, rules=_RULES)
            return cache.get_or_ask(
                llm, text, image, lambda t: Decision.model_validate(extract.parse_json_object(t)), salt, system=system
            )

        votes = [ask(opus, f"o{i}") for i in range(2)]
        step = "opus"
        if votes[0].choice != votes[1].choice:
            votes.append(ask(sonnet, "tie"))
            step = "sonnet"
        final = _final(votes)
        near = _context(poi, readable)
        if _needs_context(votes) and near:
            final = ask(opus, "context", CONTEXT_LINE.format(where="", names="、".join(near)))
            step = "context"
        final = final or Decision(choice="unreadable")
        decided[poi.poi_id] = (outcome(opts, final), [v.choice for v in votes], step)
    return _apply(pois, decided, options)


def judge_batched(
    page: Image.Image,
    pois: list[POICandidate],
    options: dict[str, list[str]],
    sheet: RawMapAsset,
    opus: LlmClient,
    sonnet: LlmClient,
    cache: ResponseCache,
) -> tuple[list[POICandidate], list[dict[str, Any]]]:
    system = extract.poi_system_prompt(sheet)
    places = _judged_places(pois)
    readable = [p for p in places if "?" not in (p.label_text or "")]

    def ask(llm: LlmClient, salt: str, subset: list[POICandidate], with_context: bool = False) -> dict[str, Decision]:
        lines, context_lines = [], []
        for n, poi in enumerate(subset, start=1):
            lines.append(f"{n}:\n{_option_lines(options[poi.poi_id])}")
            near = _context(poi, readable)
            if with_context and near:
                context_lines.append(CONTEXT_LINE.format(where=f" near {n}", names="、".join(near)))
        text = BATCHED.format(options="\n".join(lines), context="\n".join(context_lines), rules=_RULES)

        def parse(t: str) -> dict[str, Decision]:
            got = {d.n: d for d in _Batch.model_validate(extract.parse_json_object(t)).decisions}
            if set(got) != set(range(1, len(subset) + 1)):
                raise ValueError(f"decisions for {sorted(got)}, expected 1..{len(subset)}")
            return {subset[n - 1].poi_id: d for n, d in got.items()}

        return cache.get_or_ask(llm, text, _batched_image(page, subset), parse, salt, system=system)

    if not places:
        return pois, []
    rounds = [ask(opus, f"b{i}", places) for i in range(2)]
    votes = {p.poi_id: [r[p.poi_id] for r in rounds] for p in places}
    steps = dict.fromkeys(votes, "opus")
    tied = [p for p in places if votes[p.poi_id][0].choice != votes[p.poi_id][1].choice]
    if tied:
        for pid, d in ask(sonnet, "tie", tied).items():
            votes[pid].append(d)
            steps[pid] = "sonnet"
    finals = {pid: _final(v) for pid, v in votes.items()}
    unsure = [p for p in places if _needs_context(votes[p.poi_id]) and _context(p, readable)]
    if unsure:
        for pid, d in ask(opus, "context", unsure, with_context=True).items():
            finals[pid] = d
            steps[pid] = "context"
    decided = {
        pid: (outcome(options[pid], final or Decision(choice="unreadable")), [v.choice for v in votes[pid]], steps[pid])
        for pid, final in finals.items()
    }
    return _apply(pois, decided, options)


def _apply(
    pois: list[POICandidate], decided: dict[str, tuple[str, list[str], str]], options: dict[str, list[str]]
) -> tuple[list[POICandidate], list[dict[str, Any]]]:
    out, log = [], []
    for poi in pois:
        if poi.poi_id not in decided:
            out.append(poi)
            continue
        label, votes, step = decided[poi.poi_id]
        log.append(
            {"label": poi.label_text, "options": options[poi.poi_id], "votes": votes, "step": step, "new": label}
        )
        out.append(poi if label == poi.label_text else poi.model_copy(update={"label_text": label}))
    return out, log
