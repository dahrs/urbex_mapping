"""Spike 13: the review page's symbol legend, for both maps.

The old sheets carry no printed legend (stage 2 marks its symbol meanings `standard_inferred`). So the old
column shows real examples cut from these sheets, each picked by eye. The modern column comes from GSI's own
symbol sprite for its standard map, with GSI's names. Writes `legend/` and `legend.json` into the page folder
that `build.py` makes.

    uv run python spikes/13_missing_review/legend.py
"""

from __future__ import annotations

import io
import json

from PIL import Image

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.http import PoliteFetcher
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import read_raw_assets

SPRITE = "https://gsi-cyberjapan.github.io/gsivectortile-mapbox-gl-js/sprite/std"
OLD_WINDOW_PX = 70
OLD_ZOOM = 3

# (source_ref, poi_id): a clear example of the symbol on these sheets; English, Japanese, note.
OLD = [
    ("stanford:bk486bx9923", "eeaf259adcb2-17", "Shrine", "神社", "torii gate"),
    ("stanford:wp949np2638", "03b0b2e5cdea-226", "Temple", "寺院", "卍"),
    ("stanford:sk812bn3642", "7a85e0b43752-38", "School", "学校", "文; the △ beside it is a survey point"),
    ("stanford:bk486bx9923", "eeaf259adcb2-159", "Town or village office", "町村役場", "large circle"),
    ("stanford:sk812bn3642", "7a85e0b43752-131", "Post office", "郵便局", "〒 in a circle"),
    ("stanford:wp949np2638", "03b0b2e5cdea-42", "Hospital", "病院", "shield with a cross, as today"),
    ("stanford:sk812bn3642", "7a85e0b43752-11", "Factory", "工場", "gear"),
    ("stanford:nt808vj9895", "f5f8326d3bb0-312", "Triangulation point", "三角点", "△ and height in m"),
    ("stanford:nt808vj9895", "f5f8326d3bb0-44", "Spot height", "標高点", "dot and height in m"),
]

# GSI sprite name, English. The ones a 1:25,000 sheet around Kyoto shows.
MODERN = [
    ("神社", "Shrine"),
    ("寺院", "Temple"),
    ("小学校", "Elementary school"),
    ("中学校", "Junior high school"),
    ("高等学校・中等教育学校", "High school"),
    ("市役所・東京都の区役所", "City office"),
    ("町村役場・政令指定都市の区役所", "Town or village office"),
    ("官公署", "Government office"),
    ("裁判所", "Court"),
    ("税務署", "Tax office"),
    ("警察署", "Police station"),
    ("交番", "Police box"),
    ("消防署", "Fire station"),
    ("郵便局", "Post office"),
    ("病院", "Hospital"),
    ("保健所", "Health centre"),
    ("老人ホーム", "Care home"),
    ("図書館", "Library"),
    ("博物館法の登録博物館・博物館相当施設", "Museum"),
    ("工場-20", "Factory"),
    ("発電所等", "Power station"),
    ("煙突", "Chimney"),
    ("電波塔", "Radio tower"),
    ("墓地", "Cemetery"),
    ("記念碑", "Monument"),
    ("自然災害伝承碑", "Disaster memorial"),
    ("城跡", "Castle ruins"),
    ("史跡・名勝・天然記念物", "Historic site"),
    ("温泉", "Hot spring"),
    ("採鉱地", "Mine"),
    ("自衛隊-20", "Self-Defense Forces"),
    ("三角点", "Triangulation point"),
    ("水準点", "Benchmark"),
    ("標高点（測点）", "Spot height"),
    ("電子基準点", "GNSS station"),
    ("田", "Rice paddy"),
    ("畑", "Field"),
    ("茶畑", "Tea field"),
    ("果樹園", "Orchard"),
    ("広葉樹林", "Broadleaf forest"),
    ("針葉樹林", "Conifer forest"),
    ("竹林", "Bamboo"),
    ("笹地", "Bamboo grass"),
    ("荒地", "Wasteland"),
    ("滝", "Waterfall"),
]
SHORT_NAMES = {"博物館法の登録博物館・博物館相当施設": "博物館", "標高点（測点）": "標高点"}


def jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=85)
    return buffer.getvalue()


def png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, "PNG", optimize=True)
    return buffer.getvalue()


def main() -> None:
    st = get_settings()
    page_dir = st.raw_dir / "cache" / "spike13" / "page"
    out = page_dir / "legend"
    out.mkdir(parents=True, exist_ok=True)
    assets = {a.source_ref: a for a in read_raw_assets(st.raw_dir)}

    old = []
    for n, (ref, poi_id, english, japanese, note) in enumerate(OLD):
        asset = assets[ref]
        ann_path = st.processed_dir / "understanding" / f"{asset.content_hash}.json"
        poi = next(p for p in MapAnnotation.model_validate_json(ann_path.read_text("utf-8")).pois if p.poi_id == poi_id)
        x, y = poi.pixel_xy
        half = OLD_WINDOW_PX // 2
        with Image.open(st.raw_dir / asset.local_path) as page:
            crop = page.crop((x - half, y - half, x + half, y + half)).convert("RGB")
        side = OLD_WINDOW_PX * OLD_ZOOM
        file = f"legend/old{n:02d}.jpg"
        (page_dir / file).write_bytes(jpeg(crop.resize((side, side), Image.Resampling.LANCZOS)))
        old.append({"img": file, "en": english, "ja": japanese, "note": note, "ref": ref, "poi_id": poi_id})

    fetcher = PoliteFetcher(st.user_agent, st.http_min_interval_s, st.http_timeout_s, obey_robots=False)
    index = json.loads(fetcher.get(SPRITE + "@2x.json").expect_ok().body)
    sprite = Image.open(io.BytesIO(fetcher.get(SPRITE + "@2x.png").expect_ok().body)).convert("RGBA")
    modern = []
    for n, (name, english) in enumerate(MODERN):
        v = index[name]
        icon = sprite.crop((v["x"], v["y"], v["x"] + v["width"], v["y"] + v["height"]))
        white = Image.new("RGBA", icon.size, "white")
        white.alpha_composite(icon)
        file = f"legend/gsi{n:02d}.png"
        (page_dir / file).write_bytes(png(white.convert("RGB")))
        short = SHORT_NAMES.get(name, name.removesuffix("-20").split("・")[0])
        modern.append({"img": file, "en": english, "ja": short})

    legend = {"old": old, "modern": modern}
    (page_dir / "legend.json").write_text(json.dumps(legend, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(f"legend: {len(old)} old examples, {len(modern)} GSI symbols")


if __name__ == "__main__":
    main()
