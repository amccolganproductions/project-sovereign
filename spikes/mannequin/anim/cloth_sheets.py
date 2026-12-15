"""Evidence for how skinned cloth moves: BEFORE / AFTER pairs, out/anim/sheets/cloth_*.

    python anim/cloth_sheets.py                    # every pair, then the two films
    python anim/cloth_sheets.py walk_lady kneel    # pairs whose name starts with one of these
    python anim/cloth_sheets.py --after walk_lady  # only the AFTER half (while working on the rule)
    python anim/cloth_sheets.py film               # the two after-films only

BEFORE is rendered from out/ship_wardrobe_before (a real bake from before the
cloth helper joints: 21 joints, cloth weighted to the legs), AFTER from
out/ship_wardrobe; the same clips, instants and cameras. Each pair is ONE
picture, cloth_<name>.jpg: BEFORE above, AFTER below. Needs PIL (the Anny
venv has it). Like sheets.py it only builds query strings for
view/render_all.mjs.
"""
from __future__ import annotations

import argparse
import subprocess
import sys

import carriage_sheets as cs
import sheets

BEFORE = sheets.MANNEQUIN / "out" / "ship_wardrobe_before"
PRAYER = "Kneel_Prayer_Down,Kneel_Prayer_Hold_Loop:1.0,Kneel_Prayer_Rise"
OATH = "Kneel_Oath_Down,Kneel_Oath_Hold_Loop:0.8,Kneel_Oath_Swear,Kneel_Oath_Rise"


def court():
    who = []
    xs = [-3.6, -2.4, -1.2, 0.0, 1.2, 2.4, 3.6]
    for k, p in enumerate(cs.FIGURE):
        who.append(f"{cs.FIGURE[p]}:{p}_Walk_Loop:0.45:{xs[k]}:2.3:1:0")
        who.append(f"{cs.FIGURE[p]}:{p}_Walk_Loop:0.95:{xs[k]}:0.2:0.35:-1")
    return "|".join(who)


def pairs():
    """name -> the query without its name (shot=clip unless given)."""
    sq = lambda spec, cat, **kw: sheets.sheet_query(spec, cat, "X", **kw)  # noqa: E731
    return {
        # the floor-length gown
        "walk_lady": sq("NobleWoman_Walk_Loop", "lady"),
        "walk_commoner_woman": sq("CommonWoman_Walk_Loop", "commoner_woman"),
        "walk_child": sq("NobleWoman_Walk_Loop", "child"),
        "walk_long_stride_lady": sq("Walk_Loop", "lady"),
        "walk_clergy": sq("Clergy_Walk_Loop", "clergy"),
        "kneel_prayer_lady": sq(PRAYER, "lady", n=10, gap=1.0),
        "curtsey_lady": sq("Curtsey", "lady"),
        "sit_lady": sq(cs.sit_seq("NobleWoman"), "lady", n=10, gap=1.0),
        "walk_into_sit_lady": sq("NobleWoman_Walk_Loop:0.9,NobleWoman_Sit_Down,NobleWoman_Sit_Idle_Loop:0.6", "lady", n=10, gap=1.0),
        "sit_commoner_woman": sq(cs.sit_seq("CommonWoman"), "commoner_woman", n=10, gap=1.0),
        # the cloak
        "walk_king": sq("NobleMan_Walk_Loop", "lord"),
        "walk_long_stride_king": sq("Walk_Loop", "lord"),
        "sit_king": sq(cs.sit_seq("NobleMan"), "lord", n=10, gap=1.0),
        "kneel_prayer_king": sq(PRAYER, "lord", n=10, gap=1.0),
        "bow_king": sq("Bow", "lord"),
        # knee-length skirts and the hauberk
        "walk_knight": sq("Martial_Walk_Loop", "martial"),
        "kneel_oath_knight": sq(OATH, "martial", n=10, gap=1.25),
        "walk_thin_man": sq("CommonMan_Walk_Loop", "thin_man"),
        "sit_knight": sq(cs.sit_seq("Martial"), "martial", n=10, gap=1.0),
        # several at once, under the game camera
        "court__gamecam": cs.q(shot="court", style="D", who=court(), name="X"),
    }


def named(q, name):
    return "&".join(f"name={name}" if p.startswith("name=") else p for p in q.split("&"))


def to_jpg(name):
    png = sheets.SHEETS / f"{name}.png"
    if not png.exists():
        print("MISSING", name)
        return None
    jpg = sheets.SHEETS / f"{name}.jpg"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(png), "-q:v", "3", str(jpg)], check=False)
    if jpg.exists():
        png.unlink()
    return jpg


def compose(name):
    from PIL import Image, ImageDraw, ImageFont
    a, b = sheets.SHEETS / f"cloth_{name}__before.jpg", sheets.SHEETS / f"cloth_{name}__after.jpg"
    if not (a.exists() and b.exists()):
        return
    A, B = Image.open(a).convert("RGB"), Image.open(b).convert("RGB")
    band = 70
    C = Image.new("RGB", (max(A.width, B.width), A.height + B.height + 2 * band), (18, 18, 18))
    try:
        font = ImageFont.truetype("arialbd.ttf", 44)
    except OSError:
        font = ImageFont.load_default()
    d = ImageDraw.Draw(C)
    d.text((24, 10), "BEFORE  -  cloth skinned to the legs", fill=(235, 200, 120), font=font)
    C.paste(A, (0, band))
    d.text((24, A.height + band + 10), "AFTER  -  cloth on the helper joints", fill=(150, 220, 150), font=font)
    C.paste(B, (0, A.height + 2 * band))
    C.save(sheets.SHEETS / f"cloth_{name}.jpg", quality=88)
    a.unlink()
    b.unlink()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--after", action="store_true", help="only the AFTER half, kept as cloth_<name>__after.jpg")
    ap.add_argument("--extra", default="", help="extra query on every sheet, e.g. cloth=0")
    args = ap.parse_args()
    sheets.SHEETS.mkdir(parents=True, exist_ok=True)
    want = [n for n in args.names if n != "film"]
    P = {k: v for k, v in pairs().items() if not want or any(k.startswith(w) for w in want)}
    if args.names == ["film"]:
        P = {}
    rc = 0
    if P:
        halves = [("after", None)] if args.after else [("before", BEFORE), ("after", None)]
        for tag, bake in halves:
            qs = [named(q, f"cloth_{k}__{tag}") + (f"&{args.extra}" if args.extra else "") for k, q in P.items()]
            rc |= sheets.render(["--probe", ";".join(qs)], bake=bake)
            for k in P:
                to_jpg(f"cloth_{k}__{tag}")
        if not args.after:
            for k in P:
                compose(k)
        print(f"{len(P)} pairs -> {sheets.SHEETS}")
    if not args.names or "film" in args.names:
        for prof, cat in (("NobleWoman", "lady"), ("NobleMan", "lord")):
            subprocess.run([sys.executable, str(sheets.HERE / "sheets.py"), "--film", f"{prof}_Walk_Loop:4.0", "--film-cats", cat,
                            "--name", f"cloth_film_{prof}_walk"], check=False)
    return rc


if __name__ == "__main__":
    sys.exit(main())
