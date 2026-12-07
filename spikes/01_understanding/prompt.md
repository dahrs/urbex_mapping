You are reading a crop of a 1928 Japanese army survey map (大日本帝國陸地測量部, 1:10,000, Kyoto area).
Symbols follow the standard Taishō/Shōwa-era 地形図図式; the sheet itself has no legend.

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
symbols.

For each one give:
- "x", "y": integer pixel position of the symbol's center (or of the compound's center if there is
  no symbol), read from the grid.
- "label": the text exactly as printed on this map (in normal reading order), or null if none.
  Transcribe only what is visible — never complete or "correct" it from what you know.
- "known_as": if you recognise the place, its usual modern name; else null.
- "category": one of temple, shrine, school, military, government, police, post_office, hospital,
  factory, castle_site, ruins, tomb, monument, station, bridge, other.
- "symbol": the map symbol if one is drawn (e.g. "卍", "⛩", "文", "∴"), else null.

Reply with JSON only, no prose and no code fence:
{{"pois": [{{"x": 0, "y": 0, "label": null, "known_as": null, "category": "temple", "symbol": "卍"}}]}}
