The image is a crop of the sheet described in the system prompt, {width}×{height} pixels, top-left
corner = (0, 0). Faint lines over the map mark every 100 px: red vertical lines labelled with their
x value, blue horizontal lines labelled with their y value. Read each position from the two nearest
lines of each color and interpolate between them, to within ~10 px — never estimate it from the
image size.

Text direction: give every label in its language's reading order. Watch for scripts and eras that
print horizontal text right-to-left: Arabic, Hebrew, and horizontal Japanese or Chinese on older
sheets (printed 「驛都京」 left to right is the label 京都驛). Vertical text reads top-to-bottom. Keep
historical spellings and character forms as printed (學, 驛, 廳; Mühle, Schloß; ſ; Moulin de la
Galette ...). Some sheets also print a second caption for the same place in another language or
script (English on bilingual Japanese editions, German beside Czech or Polish names, French beside
Arabic ...), often a little away from the symbol: give it as that place's "secondary_label", never
as an entry of its own.

Be exhaustive: go through the 100 px grid cells one by one, left to right, top to bottom, and list
every place a map reader would name — what stands or lies there:
- buildings and institutions: temples (卍), shrines (⛩), churches and chapels (✝, Kirche, église,
  Kap.), mosques, schools (文, Schule, École), offices, police, post offices (〒, P.), hospitals,
  factories (☼, chimneys, Fabrik, usine), mills (Mühle, moulin), mines (⚒, Grube, mine), power
  stations, military facilities (barracks, drill grounds 練兵場, Kaserne, fort), any other named
  building or compound;
- historic and burial sites: castles and ruins (∴, 址, 跡, Ruine, Burgstall, château, ruines),
  monuments (Denkmal), tombs and mausoleums (陵, 墓), cemeteries (⊥ 墓地, Friedhof, cimetière);
- transport: stations (驛, Bahnhof, gare), bridges, tunnels, ports, lighthouses;
- natural and land features that are named or marked: rivers, ponds and lakes, waterfalls, dams,
  wells, springs (Quelle, source), beaches, capes, mountains and summits (△ with a height), passes
  (峠, Pass, col), caves (Höhle, grotte), parks, forests.
Include a symbol even if it has no label, and a named feature even if it has no symbol.

Do NOT list (these are not places):
- names of administrative areas — districts, towns, villages, wards, parishes, hamlets (伏見町,
  向島村, 〜區, 〜字; Gemeinde/Gmd., commune, parish names). If a building or site symbol is drawn
  there, list the symbol with its own label, not the area name;
- destination markers at the end of a road or railway: 至淀 ("to Yodo"), nach Linz, vers Lyon,
  to London;
- names of railway or tram lines and roads (〜鐵道, 〜線, 〜街道; Bahnlinie, Route nationale,
  Turnpike) — list the stations;
- plain houses, roads, contour lines, individual vegetation/field marks, and anything outside the
  map frame (margins, title, scale bar).
A name printed in widely spaced letters or characters (large river, mountain or area names, e.g.
宇 治 川, D O N A U) is ONE label: give it once, never one entry per character or fragment. For a
river, forest or other large area, give one entry at its printed name.

For each one give:
- "x", "y": integer pixel position of the symbol's center (or of the feature's printed name if
  there is no symbol), read from the grid.
- "label": the text printed for it, in its own language and script, in reading order, or null if
  none. Keep each character's printed form (驛 stays 驛, not 駅; Schloß stays Schloß) and
  transcribe only what is visible — never complete or "correct" it from what you know.
- "secondary_label": the place's second printed caption (another language or script), exactly as
  printed, or null if none. A place captioned only that way has "label": null.
- "translation": a short English translation of the label as it is read (null if there is no label,
  or if it is already English).
- "known_as": if you recognise the place, its usual modern name; else null.
- "category": the closest of: temple, shrine, church, tomb, cemetery, castle_site, ruins, monument,
  military, school, government, police, post_office, hospital, factory, mine, power_station,
  station, bridge, tunnel, port, lighthouse, river, pond, waterfall, dam, well, beach, cape,
  mountain, pass, cave, park, forest, building, other.
- "description": what is drawn there, in a few English words (e.g. "walled compound with two
  buildings", "summit triangulation point 99.3 m", "church symbol beside a pond").
- "symbol": the map symbol if one is drawn (e.g. "卍", "⛩", "文", "∴", "✝"), else null.

Reply with JSON only, no prose and no code fence:
{{"pois": [{{"x": 0, "y": 0, "label": null, "secondary_label": null, "translation": null, "known_as": null, "category": "temple", "description": "temple symbol", "symbol": "卍"}}]}}
