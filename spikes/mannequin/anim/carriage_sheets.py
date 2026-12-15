"""Evidence for the carriage profiles (anim/carriage.py): out/anim/sheets/carriage_*.

    python anim/carriage_sheets.py                       # everything
    python anim/carriage_sheets.py walk stand sit        # some groups
    python anim/carriage_sheets.py walk --only NobleMan,NobleWoman

Groups: walk, stand, sit (one sheet per profile on its own figure), compare
(martial / noble / common frame for frame, per sex), court (all seven under the
game camera), mood (carriage and mood stacked), kneel (the prayer kneel, the
oath kneel), manners (bow, curtsey, a walk cut into a seat and a kneel), child
(the noble woman's clips on the child), film (the noble walks, mp4 + gif).
Like sheets.py it only builds query strings for view/render_all.mjs.
"""
from __future__ import annotations

import argparse
import subprocess
import sys

import sheets

# profile -> the figure it is shown on
FIGURE = {
    "Martial": "martial", "NobleMan": "lord", "NobleWoman": "lady", "CommonMan": "thin_man",
    "CommonWoman": "commoner_woman", "Servant": "officer", "Clergy": "clergy",
}


def q(**kw):
    return "&".join(f"{k}={v}" for k, v in kw.items())


def sit_seq(p):
    return f"{p}_Stand_Idle_Loop:0.5,{p}_Sit_Down,{p}_Sit_Idle_Loop:1.4,{p}_Sit_Rise,{p}_Stand_Idle_Loop:0.4"


def queries(groups, only):
    out = []
    profs = [p for p in FIGURE if not only or p in only]
    for p in profs:
        cat = FIGURE[p]
        if "walk" in groups:
            out.append(sheets.sheet_query(f"{p}_Walk_Loop", cat, f"carriage_{p}_walk__{cat}"))
        if "stand" in groups:
            out.append(sheets.sheet_query(f"{p}_Stand_Idle_Loop", cat, f"carriage_{p}_stand__{cat}", n=6, gap=1.45))
        if "sit" in groups:
            out.append(sheets.sheet_query(sit_seq(p), cat, f"carriage_{p}_sit__{cat}", n=10, gap=1.0))
    if "compare" in groups:
        men = "Martial_Walk_Loop|NobleMan_Walk_Loop|CommonMan_Walk_Loop"
        women = "NobleWoman_Walk_Loop|CommonWoman_Walk_Loop|Servant_Walk_Loop"
        for face in ("side", "tq"):
            out.append(q(shot="compare", style="D", rows=men, cat="officer", labels="MARTIAL|NOBLE MAN|COMMON MAN",
                         face=face, name=f"carriage_compare_men__{face}"))
            out.append(q(shot="compare", style="D", rows=women, cat="lady", labels="NOBLE WOMAN|COMMON WOMAN|SERVANT",
                         face=face, name=f"carriage_compare_women__{face}"))
        # the one borrowed walk the first round showed, against what replaces it
        out.append(q(shot="compare", style="D", rows="Walk_Loop|NobleMan_Walk_Loop|NobleWoman_Walk_Loop", cats="lord|lord|lady",
                     labels="ROUND ONE (the pack's walk)|NOBLE MAN|NOBLE WOMAN", face="side", name="carriage_compare_before_after__side"))
        stand = "Martial_Stand_Idle_Loop|NobleMan_Stand_Idle_Loop|CommonMan_Stand_Idle_Loop"
        out.append(q(shot="compare", style="D", rows=stand, cat="officer", labels="MARTIAL|NOBLE MAN|COMMON MAN", face="tq", n=4, gap=2.6,
                     name="carriage_compare_men_stand__tq"))
    if "court" in groups:
        who = []
        xs = [-3.6, -2.4, -1.2, 0.0, 1.2, 2.4, 3.6]
        for k, p in enumerate(FIGURE):
            who.append(f"{FIGURE[p]}:{p}_Walk_Loop:0.45:{xs[k]}:2.3:1:0")           # far row: walking across
            who.append(f"{FIGURE[p]}:{p}_Stand_Idle_Loop:0:{xs[k]}:0.2:0.35:-1")     # near row: standing, toward the camera
        out.append(q(shot="court", style="D", who="|".join(who), name="carriage_court__gamecam"))
        sit = [f"{FIGURE[p]}:{p}_Sit_Idle_Loop:0:{xs[k]}:1.4:0.35:-1" for k, p in enumerate(FIGURE)]
        out.append(q(shot="court", style="D", who="|".join(sit), name="carriage_court_seated__gamecam"))
    if "mood" in groups:
        out.append(sheets.sheet_query("NobleWoman_Walk_Loop", "lady", "carriage_mood_walk__lady", moods="calm,sad,angry", n=9, gap=1.0))
        out.append(sheets.sheet_query("Martial_Walk_Loop", "martial", "carriage_mood_walk__martial", moods="calm,sad,angry", n=9, gap=1.1))
        out.append(sheets.sheet_query("NobleWoman_Sit_Idle_Loop", "lady", "carriage_mood_sit__lady", moods="calm,sad,angry", n=6, gap=1.2))
        out.append(sheets.sheet_query("NobleMan_Stand_Idle_Loop", "lord", "carriage_mood_stand__lord", moods="calm,sad,angry", n=6, gap=1.2))
    if "child" in groups:
        # the same files on the smallest body (an eight-year-old in a gown)
        out.append(sheets.sheet_query("NobleWoman_Walk_Loop:1.1,NobleWoman_Sit_Down,NobleWoman_Sit_Idle_Loop:0.6", "child",
                                      "carriage_NobleWoman_walk_sit__child", n=10, gap=0.8))
        out.append(sheets.sheet_query("Kneel_Prayer_Down,Kneel_Prayer_Hold_Loop:0.8", "child", "carriage_kneel_prayer__child", n=8, gap=0.8))
    if "kneel" in groups:
        pr = "Kneel_Prayer_Down,Kneel_Prayer_Hold_Loop:1.0,Kneel_Prayer_Rise"
        for cat in ("lord", "lady"):
            out.append(sheets.sheet_query(pr, cat, f"carriage_kneel_prayer__{cat}", n=10, gap=1.0))
        oath = "Kneel_Oath_Down,Kneel_Oath_Hold_Loop:0.8,Kneel_Oath_Swear,Kneel_Oath_Rise"
        out.append(sheets.sheet_query(oath, "martial", "carriage_kneel_oath__martial", n=10, gap=1.25))
    if "manners" in groups:
        out.append(sheets.sheet_query("Bow", "lord", "carriage_bow__lord"))
        out.append(sheets.sheet_query("Curtsey", "lady", "carriage_curtsey__lady"))
        # a walk interrupted into a seat, and into the prayer kneel
        out.append(sheets.sheet_query("NobleWoman_Walk_Loop:0.9,NobleWoman_Sit_Down,NobleWoman_Sit_Idle_Loop:0.6", "lady",
                                      "carriage_walk_into_sit__lady", n=10, gap=1.0))
        out.append(sheets.sheet_query("NobleMan_Walk_Loop:0.95,Kneel_Prayer_Down,Kneel_Prayer_Hold_Loop:0.5", "lord",
                                      "carriage_walk_into_kneel__lord", n=10, gap=1.0))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("groups", nargs="*")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    groups = args.groups or ["walk", "stand", "sit", "compare", "court", "mood", "kneel", "manners", "child", "film"]
    only = [p for p in args.only.split(",") if p]
    sheets.SHEETS.mkdir(parents=True, exist_ok=True)
    qs = queries(groups, only)
    rc = 0
    if qs:
        rc = sheets.render(["--probe", ";".join(qs)])
        for one in qs:
            name = dict(p.split("=", 1) for p in one.split("&"))["name"]
            png = sheets.SHEETS / f"{name}.png"
            if png.exists():
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(png), "-q:v", "3", str(sheets.SHEETS / f"{name}.jpg")], check=False)
                if (sheets.SHEETS / f"{name}.jpg").exists():
                    png.unlink()
            else:
                print("MISSING", name)
        print(f"{len(qs)} sheets -> {sheets.SHEETS}")
    if "film" in groups:
        py = sys.executable
        for prof, cat in (("NobleMan", "lord"), ("NobleWoman", "lady")):
            if only and prof not in only:
                continue
            subprocess.run([py, str(sheets.HERE / "sheets.py"), "--film", f"{prof}_Walk_Loop:4.0", "--film-cats", cat,
                            "--name", f"carriage_film_{prof}_walk"], check=False)
    return rc


if __name__ == "__main__":
    sys.exit(main())
