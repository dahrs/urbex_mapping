"""Spike 06: can stage 2 stop making confident misreadings? (uses quota; replies cached, resumable)

Spike 04 showed the model filling hard characters from names it knows (朱雀天皇陵 read as 明治天皇陵,
桓武天皇陵 …) with every view agreeing. Steps, each scored on the same pages:

0. baseline: production prompt, 2 passes (cached from spikes 04–05).
1. chars-first: the same call first reads the label character by character, "?" for any character
   not legible in the print, then gives the whole name keeping a "?" for each character it cannot
   reliably deduce. 2 passes.
2. judge: per accepted, labelled POI of step 1, an enlarged crop with the place circled: the model
   reads the name itself (characters first, "?" allowed), then says whether the transcription is
   correct, wrong or unreadable. 2 opus passes.
3. tie-break: if the two opus verdicts differ, sonnet votes.
4. context: only when the votes split between correct and unreadable, opus judges once more with
   the readable names printed nearby; its verdict is final.
   Outcome: correct keeps the label; wrong/unreadable takes the deciding judge's reading ("?" kept).
   v2 (step 3 in the results, free, same replies): "unreadable" keeps the label but leaves it in
   review instead of erasing it; "wrong" takes the judges' readings merged character by character
   ("?" where they differ), ignoring kana readings of a label printed without kana.

Pages: spike 04's crops at 1200 px (sent whole, as spike 05's W), 800 px and 600 px, where names
are still readable at all. Reference and matching as spike 04 (OpenStreetMap), plus:
- partial: a label with "?" whose legible characters all match a nearby place (??天皇陵 ~ 朱雀天皇陵);
- misread: a label without "?" that matches nothing, but ends with the same kind of place as a
  nearby OSM place (天皇陵, 寺, 神社 …) with a different name before it.

    uv run python -u spikes/06_char_reading/run.py
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli, LlmClient  # noqa: E402
from urbex_mapping.contracts.map_annotation import POICandidate  # noqa: E402
from urbex_mapping.contracts.raw_map_asset import RawMapAsset  # noqa: E402
from urbex_mapping.understanding import extract  # noqa: E402
from urbex_mapping.understanding.extract import CropDetection, ResponseCache  # noqa: E402
from urbex_mapping.understanding.merge import PageDetection, merge_detections  # noqa: E402
from urbex_mapping.understanding.tiling import draw_grid  # noqa: E402


def _load(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spike04 = _load("spike04", "spikes/04_quality_ladder/run.py")
judge_options = _load("judge_options", "spikes/06_char_reading/judge_options.py")
judge_options.normalize = spike04.norm
OUT = spike04.OUT.parent / "spike06"
LEVELS = (1.0, 1.5, 2.0)
JUDGE_WINDOW_PX = 320  # page px around the POI
JUDGE_PX = 960
CONTEXT_RADIUS_PX = 400  # page px
GENERIC_ENDINGS = ("天皇陵", "陵", "神社", "社", "宮", "寺", "院", "庵", "堂", "橋", "駅", "池", "川", "山")

_OLD_LABEL_BULLET = """- "label": the text printed for it, in its own language and script, in reading order, or null if
  none. Keep each character's printed form (驛 stays 驛, not 駅; Schloß stays Schloß) and
  transcribe only what is visible — never complete or "correct" it from what you know."""
_NEW_LABEL_BULLETS = """- "chars": FIRST, before the label: the printed characters (letters for alphabetic scripts)
  one by one, in reading order, as a list (["桃", "山", "驛"]). Look at each character on its own,
  from its strokes in the print: write "?" for any character you cannot make out with confidence,
  even if the rest of the name or a place you know suggests one. [] if there is no label.
- "label": THEN the whole name, built from "chars" in the same order. You may replace a "?" only
  when the visible strokes together with the rest of the label make that character certain (a
  partly hidden 驛 after 桃山); keep a "?" for every character you cannot reliably deduce (??驛, or
  ??? if none is legible). Never fill a "?" from a famous or nearby place you know. Keep each
  character's printed form (驛 stays 驛, not 駅; Schloß stays Schloß). null if there is no label."""
_OLD_EXAMPLE = '{{"x": 0, "y": 0, "label": null,'
_NEW_EXAMPLE = '{{"x": 0, "y": 0, "chars": [], "label": null,'

JUDGE_PROMPT = """The image is an enlarged crop of the sheet described in the system prompt. A red circle marks a
place; its printed name is next to it. A first reader transcribed that name as 「{label}」 ("?" marks a
character the first reader could not make out).
{context}
First read the printed name yourself, character by character in reading order, from the strokes in
the print: write "?" for any character you cannot make out, even if you could guess it from places
you know. Then judge the first reader's transcription:
- "correct": every character it gives matches the print, and each "?" is really illegible;
- "wrong": at least one character it gives differs from the print;
- "unreadable": the print is too unclear to tell whether it is right.

Reply with JSON only, no prose and no code fence:
{{"chars": ["?", "?"], "reading": "??", "verdict": "correct"}}"""
CONTEXT_LINE = """Readable names printed nearby on the same sheet: {names}. They may help you recognise this one,
but judge only from what is printed.
"""


class Verdict(BaseModel):
    chars: list[str] = []
    reading: str = ""
    verdict: str

    def model_post_init(self, _: Any) -> None:
        if self.verdict not in {"correct", "wrong", "unreadable"}:
            raise ValueError(f"unknown verdict {self.verdict!r}")


# The production prompt when this spike ran (stage 2 code v6); production has since adopted
# chars-first, so both arms load this copy to replay their cached replies.
BASE_PROMPT = (Path(__file__).parent / "poi_extraction_v6.md").read_text(encoding="utf-8")


def chars_prompt() -> str:
    base = BASE_PROMPT
    assert _OLD_LABEL_BULLET in base and _OLD_EXAMPLE in base, "production prompt changed; update spike 06"
    return base.replace(_OLD_LABEL_BULLET, _NEW_LABEL_BULLETS).replace(_OLD_EXAMPLE, _NEW_EXAMPLE)


def detect_chars_first(
    page: Image.Image, sheet: RawMapAsset, llm: LlmClient, cache: ResponseCache, *, salt: str
) -> list[CropDetection]:
    return _detect(chars_prompt(), page, sheet, llm, cache, salt=salt)


def detect_baseline(
    page: Image.Image, sheet: RawMapAsset, llm: LlmClient, cache: ResponseCache, *, salt: str
) -> list[CropDetection]:
    return _detect(BASE_PROMPT, page, sheet, llm, cache, salt=salt)


def _detect(
    template: str, page: Image.Image, sheet: RawMapAsset, llm: LlmClient, cache: ResponseCache, *, salt: str
) -> list[CropDetection]:
    """extract.detect_pois with a given prompt (same post-processing)."""
    prompt = template.format(width=page.width, height=page.height)
    detections = cache.get_or_ask(
        llm,
        prompt,
        extract.png_bytes(draw_grid(page)),
        lambda t: extract._CropReply.model_validate(extract.parse_json_object(t)).pois,
        salt,
        system=extract.poi_system_prompt(sheet),
    )
    kept = [
        extract._in_reading_order(extract._without_cjk_spacing(d), edition_year=sheet.edition_year)
        for d in detections
        if 0 <= d.x < page.width and 0 <= d.y < page.height
    ]
    places = [d for d in kept if extract._is_place(d)]
    return [d.model_copy(update={"label": d.label.replace("？", "?")}) if d.label else d for d in places]


def whole(
    page: Image.Image, asset: RawMapAsset, llm: LlmClient, cache: ResponseCache, *, chars: bool
) -> list[POICandidate]:
    detect = detect_chars_first if chars else detect_baseline
    dets = [
        PageDetection(p, 0, d.x, d.y, d) for p in range(2) for d in detect(page, asset, llm, cache, salt=f"pass{p}")
    ]
    return merge_detections(dets, passes=2, id_prefix=asset.content_hash[:12])


def drafts(
    page: Image.Image, asset: RawMapAsset, llm: LlmClient, cache: ResponseCache
) -> tuple[list[POICandidate], dict[str, list[str]]]:
    """Chars-first places with each place's per-pass draft readings (cached replies)."""
    dets = [
        PageDetection(p, 0, d.x, d.y, d)
        for p in range(2)
        for d in detect_chars_first(page, asset, llm, cache, salt=f"pass{p}")
    ]
    pois = merge_detections(dets, passes=2, id_prefix=asset.content_hash[:12])
    return pois, judge_options.options_by_poi(pois, dets)


def _legible(label: str | None) -> bool:
    return bool(label) and any(c != "?" for c in label or "")


def judge_view(page: Image.Image, poi: POICandidate) -> bytes:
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


def ask_judge(
    llm: LlmClient, cache: ResponseCache, image: bytes, sheet: RawMapAsset, label: str, salt: str, context: str = ""
) -> Verdict:
    return cache.get_or_ask(
        llm,
        JUDGE_PROMPT.format(label=label, context=context),
        image,
        lambda t: Verdict.model_validate(extract.parse_json_object(t)),
        salt,
        system=extract.poi_system_prompt(sheet),
    )


def judged(
    page: Image.Image,
    pois: list[POICandidate],
    sheet: RawMapAsset,
    opus: LlmClient,
    sonnet: LlmClient,
    cache: ResponseCache,
    *,
    v2: bool = False,
) -> tuple[list[POICandidate], list[dict[str, Any]]]:
    out: list[POICandidate] = []
    log: list[dict[str, Any]] = []
    readable = [p for p in pois if p.review_status == "auto_accepted" and p.label_text and "?" not in p.label_text]
    for poi in pois:
        label = poi.label_text
        if poi.review_status != "auto_accepted" or not label or len(label) < 2 or not _legible(label):
            out.append(poi)
            continue
        image = judge_view(page, poi)
        votes = [ask_judge(opus, cache, image, sheet, label, f"j{i}") for i in range(2)]
        step = "opus"
        if votes[0].verdict != votes[1].verdict:
            votes.append(ask_judge(sonnet, cache, image, sheet, label, "tie"))
            step = "sonnet"
        kinds = [v.verdict for v in votes]
        final = max(set(kinds), key=kinds.count) if len(set(kinds)) < len(kinds) else None
        deciding = next((v for v in votes if v.verdict == final), votes[0])
        if "correct" in kinds and "unreadable" in kinds:
            near = sorted(
                {
                    q.label_text
                    for q in readable
                    if q is not poi and q.label_text and math.dist(q.pixel_xy, poi.pixel_xy) <= CONTEXT_RADIUS_PX
                }
            )
            if near:
                context = CONTEXT_LINE.format(names="、".join(near))
                deciding = ask_judge(opus, cache, image, sheet, label, "context", context)
                final, step = deciding.verdict, "context"
        if final is None:  # three different verdicts: treat as unreadable
            final = "unreadable"
            deciding = next((v for v in votes if v.verdict == "unreadable"), votes[0])
        if v2:
            same = [v for v in votes if v.verdict == final] if step != "context" else [deciding]
            if final == "unreadable":  # can't tell: keep the label, but not as an accepted reading
                log.append({"label": label, "votes": kinds, "step": step, "final": final, "new": label})
                out.append(poi.model_copy(update={"review_status": "needs_review"}))
                continue
            reading = _combined([v.reading for v in same], label)
        else:
            reading = deciding.reading.replace("？", "?")
        new_label = label if final == "correct" else (reading or "?" * len(label))
        log.append({"label": label, "votes": kinds, "step": step, "final": final, "new": new_label})
        out.append(poi if new_label == label else poi.model_copy(update={"label_text": new_label}))
    return out, log


_KANA = re.compile("[぀-ヿ]")


def _combined(readings: list[str], label: str) -> str:
    """Judges' readings merged character by character ("?" where they differ). A kana reading of a
    label printed without kana is a pronunciation, not a transcription: dropped."""
    usable = [r.replace("？", "?") for r in readings if r and (_KANA.search(label) or not _KANA.search(r))]
    if not usable:
        return ""
    lengths = [len(r) for r in usable]
    common = max(set(lengths), key=lengths.count)
    same_length = [r for r in usable if len(r) == common]
    return "".join(  # old and new forms of a character (稻/稲) agree; keep the first one's form
        chars[0] if len({spike04.norm(c) for c in chars}) == 1 else "?" for chars in zip(*same_length, strict=True)
    )


def _wildcard(label: str, name: str) -> bool:
    a, b = spike04.norm(label), spike04.norm(name)
    if "?" not in a or len(a) != len(b) or not _legible(a):
        return False
    return all(x == "?" or x == y for x, y in zip(a, b, strict=True))


def _ending(text: str) -> str | None:
    return next((e for e in GENERIC_ENDINGS if text.endswith(e)), None)


def score(
    pois: list[POICandidate], origin: tuple[int, int], factor: float, places: list[Any], keys: list[Any]
) -> dict[str, Any]:
    base = spike04.score(pois, origin, factor, places, keys)

    def sheet(p: POICandidate) -> tuple[float, float]:
        return origin[0] + p.pixel_xy[0] * factor, origin[1] + p.pixel_xy[1] * factor

    accepted = [p for p in pois if p.review_status == "auto_accepted" and p.label_text]
    partial: list[str] = []
    misread: list[str] = []
    for p in accepted:
        label = spike04.norm(p.label_text or "")
        nearby = [q for q in places if math.dist(sheet(p), (q["px"], q["py"])) <= spike04.MATCH_PX]
        if "?" in label:
            if any(_wildcard(label, q["name"]) for q in nearby):
                partial.append(p.label_text or "")
            continue
        if any(spike04.names_match(label, q["name"]) for q in nearby):
            continue
        ending = _ending(label)
        if (
            ending
            and len(label) > len(ending)
            and any(
                _ending(spike04.norm(q["name"])) == ending for q in nearby if len(spike04.norm(q["name"])) > len(ending)
            )
        ):
            misread.append(p.label_text or "")

    def partly_reads(p: POICandidate, k: Any) -> bool:
        near = math.dist(sheet(p), (k["px"], k["py"])) <= spike04.MATCH_PX
        return near and _wildcard(p.label_text or "", k["name"])

    key_partial = sum(any(partly_reads(p, k) for p in accepted) for k in keys)
    return {
        **{k: base[k] for k in ("accepted", "verified", "key_read", "keys", "unverified")},
        "key_partial": key_partial,
        "partial": partial,
        "misread": misread,
        "with_question_marks": sum("?" in (p.label_text or "") for p in accepted),
    }


def main() -> None:
    opus = ClaudeCli("opus", effort="medium")
    sonnet = ClaudeCli("sonnet", effort="medium")
    base_cache = ResponseCache(spike04.OUT / "llm_cache")  # baseline replies from spikes 04–05
    cache = ResponseCache(OUT / "llm_cache")
    places = spike04.osm_places()
    results: dict[str, Any] = {}
    totals: dict[str, dict[str, int]] = {}
    for cid, origin in spike04.CROPS.items():
        inside = [
            q for q in places
            if origin[0] <= q["px"] < origin[0] + spike04.CROP_PX and origin[1] <= q["py"] < origin[1] + spike04.CROP_PX
        ]  # fmt: skip
        keys = spike04.key_places(inside)
        crop = spike04.fetch_crop(origin)
        for factor in LEVELS:
            page = spike04.degraded(crop, factor)
            raw = spike04.OUT / "raw" / f"{cid}_x{factor}"
            asset = store_raw_asset(
                raw, page, source_ref=f"spike04:{cid}:x{factor}", title=spike04.TITLE, edition_year=spike04.YEAR
            )
            arms: dict[str, list[POICandidate]] = {"0 baseline": whole(page, asset, opus, base_cache, chars=False)}
            arms["1 chars-first"] = whole(page, asset, opus, cache, chars=True)
            arms["2 +judge"], judge_log = judged(page, arms["1 chars-first"], asset, opus, sonnet, cache)
            arms["3 +judge v2"], judge_log_v2 = judged(page, arms["1 chars-first"], asset, opus, sonnet, cache, v2=True)
            first, options = drafts(page, asset, opus, cache)
            assert first == arms["1 chars-first"]
            per_place, log_pp = judge_options.judge_per_place(page, first, options, asset, opus, sonnet, cache)
            batched, log_b = judge_options.judge_batched(page, first, options, asset, opus, sonnet, cache)
            arms["4 options judge, per place"], arms["5 options judge, batched"] = per_place, batched
            row: dict[str, Any] = {
                "judge log": judge_log,
                "judge log v2": judge_log_v2,
                "options judge per place": log_pp,
                "options judge batched": log_b,
            }
            for arm, pois in arms.items():
                s = score(pois, origin, factor, places, keys)
                row[arm] = s
                t = totals.setdefault(arm, {})
                for k in ("accepted", "verified", "key_read", "key_partial", "keys", "with_question_marks"):
                    t[k] = t.get(k, 0) + s[k]
                t["misread"] = t.get("misread", 0) + len(s["misread"])
                t["partial"] = t.get("partial", 0) + len(s["partial"])
                print(
                    cid, f"x{factor}", arm,
                    {k: s[k] for k in ("accepted", "verified", "key_read", "key_partial", "with_question_marks")},
                    "misread", s["misread"], "partial", s["partial"], flush=True,
                )  # fmt: skip
            results[f"{cid} x{factor}"] = row
            OUT.mkdir(parents=True, exist_ok=True)
            (OUT / "results.json").write_text(
                json.dumps({"runs": results, "totals": totals}, ensure_ascii=False, indent=1), "utf-8"
            )
    print(json.dumps(totals, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
