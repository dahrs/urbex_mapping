# Spike 13 — are the "missing" places really lost? (2026-12-28 to 2027-01-01)

Question: stage 4 lists 189 priority-1 places as missing on the 10 Kyoto-area sheets. What share are real
losses, and what are the rest?

Setup:
- `build.py` draws 40 of the 189 at random (seed 13). For each it cuts three views of the same 800 m square,
  north up, marked with the search radius: the old sheet, GSI's standard map today (地理院地図, the same
  symbol set), and GSI's aerial photo.
- `legend.py` adds a symbol key for both maps. The old sheets print none, so the old column is 9 real
  examples cut from them and checked by eye; the modern column is GSI's official symbol sprite.
- A private review page (`page.html`) saves one verdict per place: gone, still there, misread, can't tell,
  plus a note. `verdicts.jsonl` is the export; `score.py` scores it.
- The first version showed only the aerial photo, which wasn't a fair comparison: a roof says little about
  what a building is. The map and the legend were added after 1 and 7 of the 40 had been marked.

## Results (one reviewer, 40 places)

| verdict | n | share | 95 % range |
|---|---|---|---|
| misread by stage 2 | 28 | 70 % | 55–82 % |
| gone | 10 | 25 % | 14–40 % |
| still there (modern maps lack it) | 2 | 5 % | 1–17 % |
| can't tell | 0 | | |

| | n | misread | gone |
|---|---|---|---|
| seen by both reading passes | 20 | 15 | 4 |
| seen by one pass | 20 | 13 | 6 |
| shrines | 13 | 12 | 1 |
| temples | 8 | 7 | 1 |
| schools | 6 | 5 | 0 |
| cemeteries, factories, hospital, police | 8 | 0 | 7 |
| offices, monument, castle site | 5 | 4 | 1 |

What the 18 notes say the misreads were:

| kind of error | n | cases |
|---|---|---|
| a real symbol, read as the wrong kind | 11 | e.g. 4 hospitals (shield with a cross) read as shrine, temple or school |
| the right symbol, but outside the radius | 3 | |
| a character of a place name read as a symbol | 2 | e.g. 文 in a name read as a school |
| no symbol at all | 2 | |

In 5 of the wrong-kind cases the reviewer noted that the real place (hospital, factory, school) is gone today.

## Findings

- **Stage 2's reading is the bottleneck, not the modern data.** Only 2 of 40 were still there. So more
  modern sources would change little; most of the list is places the old sheet doesn't show as read.
- **This is not stage 2's overall error rate.** A correct reading usually finds its modern match and leaves
  the list, while a misreading doesn't; so the missing list collects the misreads.
- **Both passes agreeing doesn't help**: 15 of 20 agreed readings were misreads, against 13 of 20
  single-pass ones. The two passes are the same model on the same image, so they make the same mistakes.
  Stage 2's confidence (1.0 on most misreads) says nothing either.
- **The common symbols are the ones it invents.** 24 of 27 shrines, temples and schools were misread; of
  the rarer ones with a distinct symbol (cemetery ⊥, factory gear, hospital, police ✕), 7 of 8 are really gone
  and the eighth still stands.
- **Real losses: ~10–15 in 40**, counting the 5 wrong-kind places that are gone too. That is ~25–37 %, so
  roughly 50–70 of the 189.

Next: test a check pass on the missing list only, asking on a tight crop which of the legend's symbols is
at the point, with the legend examples shown. It would cost one model call per listed place (~190 on these
sheets) instead of re-reading whole sheets. Success means dropping most of the 28 misreads while keeping the
10 losses, with these 40 verdicts as the answer key.
