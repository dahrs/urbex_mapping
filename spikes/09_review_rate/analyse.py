"""Spike 09: why 70% of the Stanford sheet's places land in review (spike 07: 333 of 474). No model calls.

Replays spike 07's stage 2 from its LLM cache (a call that is not cached fails) and, for each place in
review, finds why:

- one pass only: the other pass's nearest detection — none nearby (a real miss), or nearby but not
  linked (the merge keeps them apart: label read differently, category differs, beyond SAME_MARK_PX);
  also whether the place sits near a crop edge in the pass that missed it;
- both passes, disagreeing on the kind of place (`ICON_GROUPS`), and whether "other" is one side.

    uv run python -u spikes/09_review_rate/analyse.py
"""

from __future__ import annotations

import math
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import FakeLlm, store_raw_asset  # noqa: E402
from urbex_mapping.common.cjk import modern_forms  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.contracts.map_annotation import ICON_GROUPS  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache, detect_pois  # noqa: E402
from urbex_mapping.understanding.merge import DEFAULT_RADIUS_PX, PageDetection, group_detections  # noqa: E402
from urbex_mapping.understanding.tiling import crop_boxes, pass_offset, to_page  # noqa: E402

OUT = get_settings().processed_dir / "understanding" / "spike07"
TITLE, YEAR = "二万五千分一地形圖 京都東南部", 1922
EDGE_PX = 60  # a name within this of a crop's edge may be cut in that crop


def _no_call(text: str, images: object) -> str:
    raise RuntimeError("not cached: this spike only replays spike 07")


def _same_reading(a: str | None, b: str | None) -> bool:
    if not a or not b:
        return False
    x, y = modern_forms(a), modern_forms(b)
    if len(x) != len(y):
        return x in y or y in x
    return all(p == q or "?" in (p, q) for p, q in zip(x, y, strict=True))


def main() -> None:
    with Image.open(OUT / f"stf_xk687yp0207_{7320}.jpg") as image:
        page = image.convert("RGB")
    asset = store_raw_asset(OUT / "raw", page, source_ref="stanford:xk687yp0207:half", title=TITLE, edition_year=YEAR)
    llm = FakeLlm(_no_call, model="opus/effort:medium")
    cache = ResponseCache(OUT / "llm_cache")
    boxes = {p: crop_boxes(*page.size, offset_px=pass_offset(p, 2)) for p in range(2)}
    detections = [
        PageDetection(p, i, *to_page(box, d.x, d.y), d)
        for p in range(2)
        for i, box in enumerate(boxes[p])
        for d in detect_pois(page.crop(box), asset, llm, cache, salt=f"pass{p}")
    ]
    groups = group_detections(detections)
    print(
        f"detections: {len(detections)} (pass 0: {sum(d.pass_index == 0 for d in detections)}), places: {len(groups)}"
    )

    reasons: Counter[str] = Counter()
    examples: dict[str, list[str]] = {}
    for group in groups:
        passes = {m.pass_index for m in group}
        cx = sorted(m.page_x for m in group)[len(group) // 2]
        cy = sorted(m.page_y for m in group)[len(group) // 2]
        d0 = group[0].detection
        if len(passes) == 2:
            kinds = {ICON_GROUPS[m.detection.category] for m in group}
            if len(kinds) == 1:
                continue
            reason = "both passes, kinds differ" + (" (one is 'other')" if "other" in kinds else "")
        else:
            missing = 1 - next(iter(passes))
            others = [m for m in detections if m.pass_index == missing]
            near = min(others, key=lambda m: math.dist((m.page_x, m.page_y), (cx, cy)))
            dist = math.dist((near.page_x, near.page_y), (cx, cy))
            at_edge = any(
                b[0] <= cx < b[2] and b[1] <= cy < b[3] and min(cx - b[0], b[2] - cx, cy - b[1], b[3] - cy) < EDGE_PX
                for b in boxes[missing]
            )
            edge = ", near a crop edge there" if at_edge else ""
            if dist > DEFAULT_RADIUS_PX:
                reason = f"one pass, nothing within {DEFAULT_RADIUS_PX} px in the other{edge}"
            elif _same_reading(near.detection.label, d0.label):
                reason = f"one pass, the other read a matching name nearby but merge kept it apart{edge}"
            else:
                reason = f"one pass, the other has a different detection nearby{edge}"
            reason += " [unlabelled]" if not d0.label else ""
        reasons[reason] += 1
        examples.setdefault(reason, []).append(f"{d0.label or '-'}/{d0.category}")
    for reason, n in reasons.most_common():
        print(f"{n:4d}  {reason}:  {', '.join(examples[reason][:8])}")


if __name__ == "__main__":
    main()
