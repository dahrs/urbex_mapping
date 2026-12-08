You are reading a crop of a pre-1937 Japanese army survey map (大日本帝國陸地測量部).
Symbols follow the standard Taishō/Shōwa-era 地形図図式; do not expect a legend on the crop.

The image is {width}×{height} pixels, top-left corner = (0, 0). Faint lines over the map mark every
100 px: red vertical lines labelled with their x value, blue horizontal lines labelled with their y
value. Read each position from the two nearest lines of each color and interpolate between them,
to within ~10 px — never estimate it from the image size.

Text direction: horizontal Japanese on maps of this era reads RIGHT-TO-LEFT, so reverse it when
transcribing (printed 「驛都京」 left to right is the label 京都驛). Vertical text reads top-to-bottom
and is NOT reversed. Keep the old character forms as printed (學, 驛, 廳, 址/趾 ...). Some sheets also
print a second caption for the same place in another language or script (e.g. English on bilingual
editions), often a little away from the symbol: give it as that place's "secondary_label", never as
an entry of its own.

Be exhaustive: go through the 100 px grid cells one by one, left to right, top to bottom, and list
every place a map reader would name — what stands or lies there:
- buildings and institutions: temples (卍), shrines (⛩), churches, schools (文), offices, police,
  post offices (〒), hospitals, factories (☼, chimneys), mines (⚒), power stations, military
  facilities (barracks, drill grounds 練兵場, depots), any other named building or compound;
- historic and burial sites: castles/ruins (∴, 址, 跡), monuments, tombs and mausoleums (陵, 墓),
  cemeteries (⊥ 墓地);
- transport: stations, bridges, tunnels, ports, lighthouses;
- natural and land features that are named or marked: rivers, ponds and lakes, waterfalls, dams,
  wells, beaches, capes, mountains and summits (△ with a height), passes (峠), caves, parks, forests.
Include a symbol even if it has no label, and a named feature even if it has no symbol. Skip plain
houses, roads, contour lines, individual vegetation/field marks, and anything outside the map frame
(margins, title, scale bar). Also skip names of administrative areas — districts, towns, villages,
wards, hamlets (〜町, 〜村, 〜區, 〜字) — unless a building or site symbol is drawn there; then list
the symbol. For a river, forest or other large area, give one entry at its printed name.

For each one give:
- "x", "y": integer pixel position of the symbol's center (or of the feature's printed name if
  there is no symbol), read from the grid.
- "label": the Japanese text printed for it, in normal reading order (horizontal text reversed as
  explained above), or null if none. Keep each character's printed form (驛 stays 驛, not 駅) and
  transcribe only what is visible — never complete or "correct" it from what you know.
- "secondary_label": the place's second printed caption (another language or script), exactly as
  printed, or null if none. A place captioned only that way has "label": null.
- "translation": a short English translation of the label, or null if there is no label.
- "known_as": if you recognise the place, its usual modern name; else null.
- "category": the closest of: temple, shrine, church, tomb, cemetery, castle_site, ruins, monument,
  military, school, government, police, post_office, hospital, factory, mine, power_station,
  station, bridge, tunnel, port, lighthouse, river, pond, waterfall, dam, well, beach, cape,
  mountain, pass, cave, park, forest, building, other.
- "description": what is drawn there, in a few English words (e.g. "walled compound with two
  buildings", "summit triangulation point 99.3 m", "temple symbol beside a pond").
- "symbol": the map symbol if one is drawn (e.g. "卍", "⛩", "文", "∴"), else null.

Reply with JSON only, no prose and no code fence:
{{"pois": [{{"x": 0, "y": 0, "label": null, "secondary_label": null, "translation": null, "known_as": null, "category": "temple", "description": "temple symbol", "symbol": "卍"}}]}}
