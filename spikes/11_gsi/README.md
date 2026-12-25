# Spike 11 — GSI's current map as a second modern source (2026-12-24)

Question: on rural sheets most "missing" temples and shrines look like OSM gaps (stage 4's `likely_osm_gap`).
Does GSI's national map (国土地理院, the army survey's successor, same symbol set) have them?

Setup: 京都近傍 14 (rural Kameoka, the sheet with most missing places). `fetch.py` downloads GSI's vector tiles
(`experimental_bvmap`, z16: 550 tiles, 25 MB, ~6 min at 5 requests/s) and annotations (`experimental_anno`, z15)
over the footprint and decodes them with a ~100-line pure-Python MVT reader (no new dependency). `evaluate.py`
checks each stage 4 temple/shrine for a GSI symbol of its kind within its radius, or a GSI name that
`common.cjk.name_matches` within twice it.

Decoded: symbol codes 3232 = temple (卍, 116 on the sheet), 3231 = shrine (⛩, 75); in the `label` layer and
annotations, `annoCtg` 662 = temple name, 661 = shrine name. Position checked against OSM: no systematic offset
(median 20 m) — the two sources map *different* temples (OSM: 64 temples, 72 shrines here).

## Results (temples and shrines only; radius ≈ 230–390 m)

| stage 4 status | n | GSI name | GSI symbol | not in GSI |
|---|---|---|---|---|
| matched in OSM (control) | 19 | 0 | 12 | 7 |
| missing, OSM dense | 27 | 1 | 13 | 13 |
| missing, `likely_osm_gap` | 29 | 4 | 18 | 7 |

Chance: a random point on the sheet has a GSI temple within 300 m 17 % of the time, a shrine 15 %.

## Findings

- **GSI resolves many rural "losses"**: 22 of 29 flagged gaps have a GSI temple/shrine there (vs ~16 % by
  chance) — they still exist, OSM just lacks them. The density flag was pointing the right way.
- **But GSI is not complete either**: of 19 places OSM does have, GSI shows only 12 (63 %). So "not in GSI"
  alone is not proof of a loss; "in neither OSM nor GSI" is much stronger than either.
- Symbols carry no name; names are sparse (only ~20 temple/shrine names on the sheet), so most GSI hits are
  kind-only — the same weak evidence as an OSM kind match, at ~16 % chance level.
- Practical: free, cacheable, attribution "出典：国土地理院ベクトルタイル提供実験". At ~25 MB and ~6 min a sheet, fetching
  per sheet on demand (and caching) is cheaper than mirroring a whole region.

Proposal: in stage 4, a missing temple/shrine (and other GSI-symbol kinds: schools, post offices, police,
hospitals, offices) with a GSI symbol of its kind within its radius becomes `matched` (match_kind "kind",
source GSI) instead of missing. On this sheet: 36 of 56 missing temples/shrines leave the list; the 20 left
are in neither source.
