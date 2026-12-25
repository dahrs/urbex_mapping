"""Spike 11: for each missing / matched temple and shrine on a sheet, does GSI have one of its kind nearby?

Usage: uv run python spikes/11_gsi/evaluate.py <diff json> (after fetch.py on the same sheet)
"""

from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

import numpy as np

from urbex_mapping.common.cjk import name_matches
from urbex_mapping.common.projection import LocalProjection

SYMBOL = {"temple": 3232, "shrine": 3231}
NAME_CATEGORY = {"temple": 662, "shrine": 661}


def main() -> None:
    diff = json.loads(Path(sys.argv[1]).read_text("utf-8"))
    root = Path("data/processed/spike11") / diff["source_ref"].replace(":", "_")
    gsi = json.loads((root / "bvmap.json").read_text("utf-8")) + json.loads((root / "anno.json").read_text("utf-8"))
    projection = LocalProjection(*diff["footprint_lonlat"][0])

    def xy(items: list[dict]) -> np.ndarray:
        return np.array([projection.to_m(*i["lonlat"]) for i in items]).reshape(-1, 2)

    symbols = {k: xy([g for g in gsi if g["layer"] == "symbol" and g["ftCode"] == c]) for k, c in SYMBOL.items()}
    names = [g for g in gsi if g.get("knj")]
    names_xy = xy(names)
    tally: collections.Counter[tuple[str, ...]] = collections.Counter()
    examples = []
    for e in diff["entries"]:
        kind = e["icon_class"]
        if kind not in SYMBOL or e["status"] not in ("missing_in_modern", "matched"):
            continue
        p = np.array(projection.to_m(*e["lonlat"]))
        r = e["uncertainty_radius_m"]
        near_symbol = symbols[kind].size and float(np.hypot(*(symbols[kind] - p).T).min()) <= r
        near_names = [names[i]["knj"] for i in np.nonzero(np.hypot(*(names_xy - p).T) <= 2 * r)[0]] if names else []
        named = bool(e["label"]) and any(name_matches(e["label"], n, same_kind=True) for n in near_names)
        group = e["status"] if e["status"] == "matched" else ("missing:gap" if e["likely_osm_gap"] else "missing:dense")
        verdict = "GSI name" if named else "GSI symbol" if near_symbol else "not in GSI"
        tally[(group, verdict)] += 1
        if group.startswith("missing"):
            examples.append((group, verdict, e["label"], kind, round(r), e["review_status"]))
    for group in ("matched", "missing:dense", "missing:gap"):
        row = {v: tally[(group, v)] for v in ("GSI name", "GSI symbol", "not in GSI")}
        print(f"{group:14} {sum(row.values()):4}  {row}")
    for ex in examples:
        print(*ex)


if __name__ == "__main__":
    main()
