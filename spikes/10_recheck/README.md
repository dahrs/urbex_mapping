# Spike 10 — a second look at places one pass missed (2026-12-22)

Question: spike 09 found ~200 places a sheet seen by one reading pass only, with nothing near them in the
other. If the model is shown each such spot circled (the readers' labels hidden), does it confirm the real
ones without saying yes to anything circled?

Setup (`run.py`): 京都近傍 7, production stage 2 replayed from its cache; on 10 tiles every place one pass
missed is circled with the production recheck prompt (`understanding/prompts/recheck.md`), plus 3 decoy
circles per tile on spots ≥100 px from every detection of either pass. 10 opus calls.

## Results

| | circles | "present" |
|---|---|---|
| one-pass places | 77 | 29 (38 %) |
| decoys | 30 | 4 (13 %) |

Checked by eye on the marked tiles (`tile_<n>.png`):
- of the 4 decoy "yes", 2 sit on real symbols both passes had missed (a temple mark, a small point symbol),
  2 are false (the 寺 of an area name 寺町, a railway line): ~7 % false "yes";
- most "no" on real one-pass places are right too: they are village and area names (竹田, 宇治, 大宅),
  which spec §2 says are not places, and bare spot heights;
- the kind it gives is often off: a bridge's name read as a temple (直違橋, 團栗橋), tomb labels as shrines.
  Production counts another kind as a disagreement, which sends the place to review: the safe direction.

## Findings

- **Worth it**: roughly +40 accepted places a sheet for one call per tile (~60 a sheet), plus judging the
  newly accepted names. Built as `understanding/recheck.py` (stage 2 code version 9).
- One call per tile covers every one-pass place in it (not one per pass that missed it): half the calls,
  same answer for two passes.

One sheet, one run, 10 tiles.
