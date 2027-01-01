"""Spike 13: score the review. Reads the verdicts saved by the review page (exported as JSON lines, one
`{"id": ..., "data": {...}}` per line) against the sample's items.json.

    uv run python spikes/13_missing_review/score.py verdicts.jsonl
"""

from __future__ import annotations

import collections
import json
import math
import sys
from pathlib import Path
from typing import Any

from urbex_mapping.common.config import get_settings

VERDICTS = ("gone", "there", "misread", "unsure")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95 % interval of a proportion; small samples need it, a bare k/n overstates certainty."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def line(name: str, rows: list[dict[str, Any]]) -> str:
    counts = collections.Counter(r["verdict"] for r in rows)
    n = len(rows)
    low, high = wilson(counts["gone"], n)
    parts = " ".join(f"{v} {counts[v]:>2}" for v in VERDICTS)
    return f"{name:<28} n={n:>2}  {parts}  | gone {counts['gone'] / max(n, 1):4.0%} (95 % {low:.0%}–{high:.0%})"


def main(path: str) -> None:
    items_path = get_settings().raw_dir / "cache" / "spike13" / "page" / "items.json"
    items = {i["key"]: i for i in json.loads(items_path.read_text("utf-8"))}
    rows = []
    for raw in Path(path).read_text("utf-8").splitlines():
        if not raw.strip():
            continue
        doc = json.loads(raw)
        if doc["id"] in items and doc["data"].get("verdict") in VERDICTS:
            rows.append({**items[doc["id"]], **doc["data"]})
    print(f"{len(rows)} of {len(items)} places marked")
    print(line("all", rows))
    for name, test in (
        ("seen by both passes", lambda r: r["confirmed"]),
        ("seen by one pass", lambda r: not r["confirmed"]),
        ("OSM sparse around it", lambda r: r["osm_gap"]),
    ):
        print(line(name, [r for r in rows if test(r)]))
    for kind, _ in collections.Counter(r["kind"] for r in rows).most_common():
        print(line(f"  {kind}", [r for r in rows if r["kind"] == kind]))
    for r in rows:
        if r.get("note"):
            print(f"{r['key']} {r['verdict']:<8} {r['label'] or '-'}: {r['note']}")


if __name__ == "__main__":
    main(sys.argv[1])
