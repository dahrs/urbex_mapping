# Spike 01 — POI extraction from one NDL sheet (roadmap §7.1)

**Question:** can Claude, called through the `claude` CLI on the existing subscription, find the POIs on a
1928 Kyoto 1:10,000 army sheet, read their labels, and place them accurately enough for stages 3–4?

```bash
uv run python spikes/01_understanding/run.py ndl:1118645:6 --model opus [--crop 7 ...]
```

Splits the page into 1024 px crops (160 px overlap, native scale — no API downscaling), draws a labelled
100 px grid over each crop, asks for JSON, maps crop → page pixels by the crop offset. Responses are cached
in `data/processed/understanding/spike01/cache/` (key: image + prompt + model + `PROMPT_VERSION`), with the
POI list and an overlay JPEG next to it.

## Findings (2026-12-07, page `ndl:1118645:6` — Fushimi, crop 7 — Momoyama)

**Source material**
- Each NDL sheet is 10 images: 0/9 covers, 1/8 cover insides, **2/4/6 = three sections of the sheet**,
  3/5/7 = faint duplicate exposures (bannered 「露光量違いの為重複撮影」). Only 12 of the 40 NDL images
  are usable map content; stage 2 must classify page types first.
- **No legend on the sheet.** Symbols follow the standard 地形図図式 of the era, so the legend comes from
  the model's knowledge of that standard (or a reference table we write), not from the sheet.

**Prompt iterations (crop 7, ~10 true POIs)**

| v | Change | Result |
|---|---|---|
| 1 | Rulers in a white margin | 7 found; positions 40–60 px off; right-to-left labels reversed (「甲中山槇」) |
| 2 | + faint grid over map, RTL note, "go cell by cell" | Labels fixed (Opus); positions still ≈ +45 px x/y — the margin width: models measured from the image corner |
| 3 | No margin, grid lines labelled *inside* the map | **Positions within ~5–20 px**; Opus 7/≈10 found, Sonnet 6 |
| 4 | `label` must be verbatim, separate `known_as` | Opus had replaced printed 明治天皇陵 with the official 明治天皇伏見桃山陵 |

**Models:** Opus reads labels clearly better (only one to get 桃山中學, 光明天皇陵); Sonnet is ~2× faster
(30 s vs 50–110 s per crop) and misplaces a few. Both miss area features (練兵場 drill ground, large
compounds without a symbol).

**Full page (v4, Opus, 20 crops, ~25 min):** 160 raw detections (before merging). Good: placed on
real features across the whole frame; the 16th Division barracks (north) come out `military`, the
riverside works `factory`, the Momoyama mausoleums `tomb`. Bad: about half are `other`, many of them
just district/village names (〜町, 〜村) rather than buildings, so the stage-2 prompt now excludes area
names. Crop overlaps produce visible duplicate clusters, which is what the merge step is for.

**Takeaways for stage 2 proper**
- Image pixels must be the coordinate frame: grid drawn on the crop, no padding.
- Model self-placed coordinates are only ~10–20 px good → a zoom-in refinement pass (spike §7.3) may
  still be worth it for small symbols.
- Keep printed text and world knowledge in separate fields.
