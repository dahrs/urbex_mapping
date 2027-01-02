"""Stage 2 recheck: a place some pass missed gets one more look at that spot (spike 09, spike 10).

Spike 09: about 200 places a sheet are found by one pass only, with nothing near them in the other —
misses, not disagreements (half of them unlabelled symbols, a quarter at a crop edge of the pass that
missed them). One call per tile (the first pass's grid, enlarged, each such place circled and numbered,
as for the judge) asks whether a map symbol or printed place name sits at the centre of circle n, and
what kind of place it is. The readers' labels are not shown: the answer is a look at the print, not
agreement with a reading.

"present" counts as one more pass finding the place, so confidence stays the share of passes that found
it (spec §2). The recheck's kind joins the kind check: another kind of place (not "other") sends the
place to review, as two passes disagreeing do. Spike 10 (京都近傍 7, 10 tiles): 29 of 77 one-pass places
seen again; 4 of 30 decoy circles on empty-looking spots got a "yes", 2 of them on real symbols both
passes had missed; the kinds it gives are often off (a bridge's name read as a temple), which only
sends places to review.
"""

from __future__ import annotations

import logging
from typing import get_args

from PIL import Image
from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from urbex_mapping.common.claude_cli import LlmClient, parse_json_object
from urbex_mapping.common.llm_cache import ResponseCache, png_bytes
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, IconClass, IconGroup, POICandidate
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.understanding.extract import load_prompt, poi_system_prompt
from urbex_mapping.understanding.merge import ACCEPT_CONFIDENCE, Sightings, kinds_agree
from urbex_mapping.understanding.tiling import Box, marked_tile, tile_of_each

log = logging.getLogger(__name__)

_ICON_CLASSES = get_args(IconClass)


class Check(BaseModel):
    model_config = ConfigDict(frozen=True)

    n: int
    present: bool
    category: IconClass = "other"

    @field_validator("category", mode="before")
    @classmethod
    def _unknown_category_is_other(cls, value: object) -> object:
        return "other" if value is None or (isinstance(value, str) and value not in _ICON_CLASSES) else value


class _Reply(BaseModel):
    checks: list[Check]

    @model_validator(mode="after")
    def _one_per_number(self) -> _Reply:
        numbers = [c.n for c in self.checks]
        if len(numbers) != len(set(numbers)):
            raise ValueError(f"duplicate check numbers: {numbers}")
        return self


class Rechecker:
    def __init__(self, llm: LlmClient, cache: ResponseCache) -> None:
        self._llm = llm
        self._cache = cache

    @property
    def version(self) -> str:
        return f"recheck:{self._llm.model}"

    def review(
        self,
        page: Image.Image,
        sheet: RawMapAsset,
        pois: list[POICandidate],
        seen: dict[str, Sightings],
        passes: int,
    ) -> list[POICandidate]:
        """`pois` with confidence and review status updated from one more look at each place some pass
        missed; `seen[poi_id]` = what the detection passes saw there."""
        missed = [p for p in pois if len(seen[p.poi_id].passes) < passes]
        found = {p.poi_id: len(seen[p.poi_id].passes) for p in missed}
        groups: dict[str, set[IconGroup]] = {p.poi_id: set(seen[p.poi_id].groups) for p in missed}
        for box, places in tile_of_each(page.size, missed, [p.pixel_xy for p in missed]).items():
            for poi_id, check in self._ask(sheet, page, box, places).items():
                if check.present:
                    found[poi_id] += 1
                    groups[poi_id].add(ICON_GROUPS[check.category])
        updated = []
        for poi in pois:
            if poi.poi_id not in found:
                updated.append(poi)
                continue
            confidence = found[poi.poi_id] / passes
            accepted = confidence >= ACCEPT_CONFIDENCE and kinds_agree(frozenset(groups[poi.poi_id]))
            status = "auto_accepted" if accepted else "needs_review"
            updated.append(poi.model_copy(update={"confidence": confidence, "review_status": status}))
        confirmed = sum(n == passes for n in found.values())
        log.debug("recheck: %d of %d places missed by a pass were found on a second look", confirmed, len(found))
        return updated

    def _ask(self, sheet: RawMapAsset, page: Image.Image, box: Box, places: list[POICandidate]) -> dict[str, Check]:
        text = load_prompt("recheck").format(count=len(places), categories=", ".join(_ICON_CLASSES))

        def parse(reply: str) -> dict[str, Check]:
            got = {c.n: c for c in _Reply.model_validate(parse_json_object(reply)).checks}
            if set(got) != set(range(1, len(places) + 1)):
                raise ValueError(f"checks for {sorted(got)}, expected 1..{len(places)}")
            return {places[n - 1].poi_id: c for n, c in got.items()}

        image = png_bytes(marked_tile(page, box, [p.pixel_xy for p in places]))
        return self._cache.get_or_ask(self._llm, text, image, parse, "recheck", system=poi_system_prompt(sheet))
