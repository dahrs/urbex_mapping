# Spike 08 — first lost-place candidates on one sheet (2026-12-17)

Question: with spike 07's fit, which places on the Stanford 京都東南部 sheet (1922, revised 1927–31) have
no counterpart in today's OpenStreetMap, and do the candidates look real? A preview of stage 4.

Setup (`candidates.py`, no model calls): spike 07's annotation (474 places) warped by its fit; OSM
features in the sheet + 1 km, by kind (temple, shrine, tomb, school, factory, station, bridge,
water, peak …), six separate Overpass queries. Each place is:

- **anchor**: used to fit the sheet (never reported, spec §4);
- **by name**: an OSM feature with the same name within 2 × radius (a contained name only if the
  same kind);
- **by kind**: no name match, but the same kind within the radius;
- **missing**: a comparable kind and nothing of it within the radius (the candidates);
- **unclear**: no comparable kind (settlement and street names, spot heights), or no label and no symbol.

Radius: the fit's leave-one-out p90, 217 m. `build_page.py` makes the review page (sheet + candidate
crops + Google Maps / OSM links).

## Results

| | all 474 | accepted 141 |
|---|---|---|
| anchor | 32 | 32 |
| by name | 31 | 9 |
| by kind | 119 | 44 |
| **missing** | **92** | **22** |
| unclear | 200 | 34 |

Accepted candidates, by priority (1 buildings and sites, 2 transport, 3 terrain):

- P1 **鴨?午砲台**: a noon-gun battery (午砲台), nothing military within 5 km today. The best find.
- P1 a post office symbol, 259 m from today's nearest.
- P2 **御陵** tram stop on the old Keishin line, 640 m from today's 御陵 station: the line along the road
  was replaced by the subway, the stop is gone.
- P3: 19 terrain places, mostly spot heights and peaks OSM doesn't map, plus 醍醐山國有林 and a golf course.

The 70 candidates in review (one pass only) are 16 at priority 1 (8 factory symbols, 3 shrine symbols, a
temple, a school, a church ??敎?, a cemetery 公?墓, a mine mark), 2 transport and 52 terrain: plausible,
but their detection is unconfirmed.

## Findings

- **The pipeline already produces real candidates**: the noon-gun battery and the tram stop are exactly
  the kind of lost places the project is after, found with no human input.
- **Most "missing" are OSM gaps, not losses**: OSM maps 31 peaks in the area against ~90 spot heights and
  peaks on the sheet. Terrain stays priority 3, as the spec says.
- **Same kind nearby is too lenient in a dense city**: 2,069 temples in the area, so almost any temple has
  one within 217 m. Unlabelled temple and shrine symbols can't be told apart from today's neighbours; only
  named ones can.
- **Name matching needs the kind for partial names**: 清閑寺 matched the underpass 清閑寺横断地下道, and
  安祥寺 the river 旧安祥寺川. Now required in stage 3's `anchors.find_candidates` too.
- **The first OSM query was silently broken twice**: one big union came back truncated (no ponds at all),
  then `out center bb` gave ways bounds but no centre (Overpass treats the two as exclusive). Both fixed
  in `common/osm.py`: six small queries, centres from bounds, partial answers (`remark`) rejected.
- Missing from the OSM kinds at first: prisons (`amenity=prison`, the 刑務所 showed as missing).

## Caveats

- One sheet; the candidates were not checked on the ground or against historical records.
- **These Overpass answers came from overpass-api.de, whose robots.txt disallows `/api/`** (checked
  after this spike ran). The scripts now point at instances that allow it; production does too.
