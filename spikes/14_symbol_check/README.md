# Spike 14 — a blind symbol check on the missing list (2027-01-01)

Question: spike 13 found 70 % of the priority-1 "missing" places misread by stage 2. Can a second look at
the old sheet alone drop the misreads and keep the real losses?

Setup (`run.py`, `prompt.md`):
- The model sees one image: the old sheet, 420 m around stage 2's point, enlarged 2× with a red ring of
  about 320 m across. Beside it are 9 lettered legend tiles cut from these sheets (spike 13's `legend.py`),
  and 3 more symbols (cemetery ⊥, police ✕, city office ◎) are described in words.
- It lists every place symbol it sees inside the ring. It isn't told what stage 2 read: the misreads look
  like the model's expectations filling in, so the check must not be handed one.
- A place is kept when one of the symbols it lists is stage 2's kind.
- One call per place. The model is the stage 2 model (opus, effort medium).

Cases:
- `review`: spike 13's 40 places, scored against the reviewer's verdicts. `repeat` asks them again with a
  fresh cache, for run-to-run noise.
- `control`: 25 places stage 4 matched by name to a modern place of their kind.
- `symbol-control`: 30 places with no printed name, matched by kind in the inner quarter of their radius,
  where chance matches are ~4 %. These are almost all real, and they are the readings the check decides.

## Results

| cases | real kept | real dropped | misread kept | misread dropped | not checkable |
|---|---|---|---|---|---|
| review | 10 of 12 | 2 | 1 of 26 | 25 | 2 (no symbol, name only) |
| review, repeat | 11 of 12 | 1 | 1 of 26 | 25 | 2 |
| symbol-only control | 24 of 30 | 6 | | | |

- The name-matched control tells us nothing about the check itself, because the places are circular:
  - The check found a symbol in only 4 of 25, because a well-known temple or shrine is printed as its name
    beside the building plan, with no 卍 or torii (長林寺, 走田神社, 大歳神社, 善峰寺).
  - Each of the 25 has a name that carries its kind (寺, 神社, …), so a rule "keep when the name says the
    kind" passes all 25.
  - None of spike 13's 40 places has such a name, so the rule changes nothing there.
- The repeat differs by one place, so the noise is about ±1 in 40.
- One leak: the legend's school example is review place p30 (kept in both runs). Without it, real places
  were kept 9 or 10 of 11.
- The 6 symbol-control drops:
  - s02 and s06: the check is right and stage 2's kind is wrong (a torii read as a temple, a 卍 as a shrine).
  - s01 and s22: faded scan areas.
  - s11 and s30: unclear (a temple whose name sits just outside the ring; a grove with no clear symbol).
  - So about 4 of 30 correct readings (13 %) are wrongly dropped.
- In the review, the check names the symbol that is really there. For example, it reported the hospital
  shield (F) for all three hospitals stage 2 had read as a temple or a shrine (p26, p36, p37). The reviewer
  noted all three are gone today.

## Findings

- **It works.** The misreads on the list fall from 26 of 38 checkable places to 1. Real places are kept
  ~85 % of the time: 10 of 12 here, 24 of 30 in the control, or ~26 of 30 allowing for the two wrong-kind
  cases below.
- **On the 189 listed places this predicts a list of ~50, about 90 % real, against ~30 % now**, for ~190
  calls (~45 min) on the 10 sheets.
- **A different symbol means a different kind, not nothing.** When the check sees another kind's symbol,
  reclassify the place and match it again as that kind, rather than drop it. That recovers real places
  stage 2 filed under the wrong kind: in the review, the hospitals read as temples or shrines (all gone
  today) and a factory read as a shrine. In the control it recovers s02 and s06.
- **Named places skip the check.** A name carrying the kind is its own evidence, and their symbols are
  often simply not drawn.
- **Not caught:** faded scan areas and places printed as a name alone. Both need a person or another source.

Proposal: build it into stage 4, with the prompt in `diff/prompts/`.
- It checks the places stage 4 would list as missing or as a weak match that have no kind-carrying name.
- If the check sees the place's symbol, the place stays on the list. If it sees another kind's symbol, the
  place is reclassified and matched again as that kind. If it sees nothing, the place moves to a new status
  below the list: "not confirmed on the old sheet", kept but not listed.
- The reply is cached like stage 2's.
