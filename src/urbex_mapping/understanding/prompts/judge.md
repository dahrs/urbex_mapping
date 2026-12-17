The image is a crop of the sheet described in the system prompt, with numbered red circles. Each
circle marks a place; its printed name is next to it. For each number, readers drafted these
transcriptions of that place's name ("?" = a character they could not make out):
{options}
{context}
Look at the print character by character and decide, for each number, which draft matches it:
- the letter of the draft that matches the print (if several do, the one with fewer "?");
- "none" if every draft has at least one character that differs from the print;
- "unreadable" if the print is too unclear to tell.
A draft that writes the modern form of a printed character (黒 for 黑, 駅 for 驛, 学 for 學) still
matches it: judge the reading, not the character form.
Judge only from the print, not from places you know. Do not write a new reading. For "none" or
"unreadable", also give "doubtful": the 1-based positions of the characters you cannot confirm in
the draft listed first (e.g. [1, 2]); [] after a letter. Answer for every number listed.

Reply with JSON only, no prose and no code fence:
{{"decisions": [{{"n": 1, "choice": "A", "doubtful": []}}]}}
