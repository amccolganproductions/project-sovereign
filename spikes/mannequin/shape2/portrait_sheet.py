"""Contact sheets of the studio people's painted portraits, for clothing reference."""
import json
import pathlib
import sys

from PIL import Image, ImageDraw

src = pathlib.Path(sys.argv[1])
out = pathlib.Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
people = json.loads((pathlib.Path(__file__).resolve().parent / "people_raw.json").read_text(encoding="utf-8"))
tiles = []
for p in people:
    f = src / pathlib.Path(p.get("portrait") or "x").name
    if not f.exists():
        continue
    im = Image.open(f).convert("RGB")
    im.thumbnail((480, 640))
    tile = Image.new("RGB", (480, 670), (20, 20, 24))
    tile.paste(im, ((480 - im.width) // 2, 0))
    ImageDraw.Draw(tile).text((6, 648), f"{p['name']} ({p['sex'][0]}, {p['age_years']:.0f}) {'noble' if p['is_noble'] else ''}", fill=(230, 230, 230))
    tiles.append(tile)
for k in range(0, len(tiles), 8):
    chunk = tiles[k:k + 8]
    sheet = Image.new("RGB", (480 * 4, 670 * 2), (20, 20, 24))
    for i, t in enumerate(chunk):
        sheet.paste(t, (480 * (i % 4), 670 * (i // 4)))
    sheet.save(out / f"portraits_{k // 8}.jpg", quality=85)
    print(out / f"portraits_{k // 8}.jpg")
