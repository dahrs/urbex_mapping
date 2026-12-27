The image is a {size}×{size} pixel enlargement of a small part of an old Japanese topographic map (1:25,000).
Faint lines mark every {step} px: red vertical lines labelled with their x value, blue horizontal lines
labelled with their y value. Read positions from the two nearest lines of each color and interpolate, to
within a few pixels.

Near the middle of the image a reader found this place:
- kind: {kind}
- symbol drawn: {symbol}
- printed name or figure: {label}
- what they saw: {description}

Give the position of the centre of that place's map SYMBOL — the point the map marks, not its printed name
or height figure: for a spot height the small dot beside the figure, for a triangulation point the centre of
the △, for a temple the 卍, for a shrine the ⛩, for a school 文, for a mountain or pass with no symbol the
summit or saddle point where the figure or name points. Only when the place has no symbol at all (a river
or area name), give the centre of its printed name.

Reply with JSON only:
{{"found": true, "x": <int>, "y": <int>, "symbol": "<what you located, a few words>"}}
or, if you cannot see that place in the image:
{{"found": false, "x": null, "y": null, "symbol": "<why>"}}
