# TEMPORARY — contact the 今昔マップ author before any all-Japan crawl

Delete this file once the author has been contacted (or the full crawl is abandoned).

**Contact:** 谷謙二, 埼玉大学教育学部 人文地理学研究室 — kjmap@ktgis.net
(published as an image on https://ktgis.net/kjmapw/tilemapservice.html, 問い合わせ先 section; read 2026-12-07)

**Their terms** (same page): any app showing the tiles must display 「今昔マップ on the web」; for public
release they *ask* (「ご連絡いただけると幸いです」) to be contacted. Private use needs no contact.

**Why contact before the full crawl:** all 100 pre-1937 eras across 59 datasets ≈ millions of tile
requests over weeks, on a one-person academic server. Ask whether that's OK, at what rate/hours, or
whether a bulk copy exists. Run `--dry-run` first to quote the exact request count.

**Until then:** only a few cities at a time (Kyoto done 2026-12-06: 27 blocks, ~6.9k requests).
Overlapping cities are cheap: blocks are on a fixed grid, so already-stored blocks are skipped
(same source_ref) and coverage-probe tiles come from the local tile cache.
