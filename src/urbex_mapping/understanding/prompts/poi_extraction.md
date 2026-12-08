You are reading a crop of a pre-1937 Japanese army survey map (大日本帝國陸地測量部).
Symbols follow the standard Taishō/Shōwa-era 地形図図式; do not expect a legend on the crop.

The image is {width}×{height} pixels, top-left corner = (0, 0). Faint lines over the map mark every
100 px: red vertical lines labelled with their x value, blue horizontal lines labelled with their y
value. Read each position from the two nearest lines of each color and interpolate between them,
to within ~10 px — never estimate it from the image size.

Text direction: horizontal Japanese on maps of this era reads RIGHT-TO-LEFT (e.g. 「學中山桃」 as
printed is 桃山中學). Vertical text reads top-to-bottom. Transcribe every label in normal reading
order, keeping the old character forms as printed (學, 驛, 廳, 址/趾 ...).

Be exhaustive: go through the 100 px grid cells one by one, left to right, top to bottom, and list
every point of interest that is a building, institution or site — temples (卍), shrines (⛩),
schools (文), offices, police, post offices, hospitals, factories, military facilities (barracks,
drill grounds 練兵場, depots), castles/ruins/historic sites (∴, 址, 跡), tombs and mausoleums (陵, 墓),
monuments, stations, bridges, wells, towers. Include a symbol even if it has no label, and a named
compound even if it has no symbol. Skip plain houses, roads, contour lines, vegetation and field
symbols, and anything outside the map frame (margins, title, scale bar). Also skip names of areas
rather than places — districts, towns, villages, wards, hamlets (〜町, 〜村, 〜區, 〜字), rivers,
mountains and fields — unless a building or site symbol is drawn there; then list the symbol.

For each one give:
- "x", "y": integer pixel position of the symbol's center (or of the compound's center if there is
  no symbol), read from the grid.
- "label": the text exactly as printed on this map (in normal reading order), or null if none.
  Transcribe only what is visible — never complete or "correct" it from what you know.
- "translation": a short English translation of the label, or null if there is no label.
- "known_as": if you recognise the place, its usual modern name; else null.
- "category": one of temple, shrine, school, military, government, police, post_office, hospital,
  factory, castle_site, ruins, tomb, monument, station, bridge, other.
- "symbol": the map symbol if one is drawn (e.g. "卍", "⛩", "文", "∴"), else null.

Reply with JSON only, no prose and no code fence:
{{"pois": [{{"x": 0, "y": 0, "label": null, "translation": null, "known_as": null, "category": "temple", "symbol": "卍"}}]}}
