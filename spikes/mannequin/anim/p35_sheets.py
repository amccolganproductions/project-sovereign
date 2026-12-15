"""Evidence for P3.5 (anim/p35.py): out/anim/sheets/p35_*.jpg.

    python anim/p35_sheets.py                  # everything
    python anim/p35_sheets.py moods beats      # groups: moods beats oneshots solo rest pairs court eye
    python anim/p35_sheets.py --list           # the sheet names, nothing rendered

Like sheets.py it only builds query strings for view/render_all.mjs (shot=board
is the new one: rows of held clips, columns of what is laid over them). It
renders on port 5193 with its own copy of the bake, so it can run beside
another runner on 5191.
"""
from __future__ import annotations

import os
import subprocess
import sys

import sheets

os.environ.setdefault("MQ_PORT", "5193")

MOODS = ["calm", "happy", "sad", "angry", "afraid", "proud", "shy", "flirty", "disgust", "uneasy", "dead"]
BED = "0.95,0.5,2.05,0.05"          # w, h, d, dz: a bed under a lying figure (with lift 0.5)


def q(**kw):
    return "&".join(f"{k}={v}" for k, v in kw.items())


def board(name, rows, cols, **kw):
    return q(shot="board", style="D", rows="|".join(rows), cols="|".join(cols), name=name, **kw)


def col(label, over="", t=0.0, mood=""):
    return f"{label}~{mood}~{over}~{t}"


def beat(name, *ts, label=None):
    """Columns for one beat: frozen at each of these instants after it starts."""
    lab = label or name.replace("Add_", "").lower()
    return [col(f"{lab} {t:.2f}s", f"{name}@0", t) for t in ts]


MIRTH = (beat("Add_Shake", 0.33, 0.54) + beat("Add_Laugh", 0.48, 0.58) + beat("Add_Chuckle", 0.33, 0.43) + beat("Add_Giggle", 0.5, 0.64)
         + beat("Add_Talk", 0.6) + beat("Add_Shrug", 0.45) + beat("Add_Nod", 0.2) + beat("Add_Incline", 0.75))
ALARM = (beat("Add_Flinch", 0.2) + beat("Add_Wince", 0.2) + beat("Add_Gasp", 0.3) + beat("Add_Startle", 0.12) + beat("Add_Tremble", 0.6, 0.65)
         + beat("Add_Shiver", 0.6) + beat("Add_Bristle", 0.5) + beat("Add_Sniff", 0.19, 0.3) + beat("Add_Fidget", 0.6, 0.85))
GRIEF = (beat("Add_Sigh", 0.55, 1.2) + beat("Add_Slump", 1.0) + beat("Add_Weep", 0.3, 1.3) + beat("Add_Sob", 0.4, 1.35)
         + beat("Add_Stretch", 0.5, 1.4))
KNEEL = ([col("calm")] + beat("Add_Laugh", 0.48, 0.58) + beat("Add_Sob", 0.4, 1.35) + beat("Add_Incline", 0.75) + beat("Add_Shrug", 0.45)
         + beat("Add_Weep", 1.3) + beat("Add_Stretch", 1.4) + beat("Add_Flinch", 0.2))
GOWN = ([col("calm")] + beat("Add_Stretch", 0.5, 1.4) + beat("Add_Sob", 1.35) + beat("Add_Giggle", 0.5) + beat("Add_Flinch", 0.2)
        + beat("Add_Shrug", 0.45) + beat("Add_Slump", 1.0)
        + [col("nod + shrug 0.55s", "Add_Nod@0,Add_Shrug@0.3", 0.55), col("laugh + flinch 0.60s", "Add_Laugh@0,Add_Flinch@0.4", 0.6),
           col("weep + shake 1.30s", "Add_Weep@0,Add_Shake@0.9", 1.3)])
LISTEN = [col("still"), col("sway 1.4s", "Listen_Sway@0", 1.43), col("sway 4.3s", "Listen_Sway@0", 4.28),
          col("clap apart", "Listen_Clap@0", 0.9), col("clap together", "Listen_Clap@0", 0.3),
          col("embrace", "Pair_Embrace@0", 1.0), col("kiss", "Pair_Kiss@0", 1.0), col("handhold L", "Pair_Handhold_L@0", 1.0),
          col("handhold R", "Pair_Handhold_R@0", 1.0), col("dance", "Pair_Dance@0", 0.75), col("dance mirror", "Pair_Dance_Mirror@0", 0.75)]


def who(cat, clip, x, z, fx, fz, t=0.0, mood="", over="", label=None, box="", lift=""):
    parts = [cat, clip, str(t), str(x), str(z), str(fx), str(fz), mood, over]
    if label is not None or box or lift:
        parts += ["" if label is None else label, box, str(lift)]
    return ":".join(parts)


def pair(x, a, b, gap, label, t=1.0):
    """Two figures facing each other across `gap` metres, seen in profile. a, b = (cat, clip, over)."""
    return [who(a[0], a[1], x - gap / 2, 0.0, 1, 0, t, "", a[2], label), who(b[0], b[1], x + gap / 2, 0.0, -1, 0, t, "", b[2], "")]


def queries(groups):
    out = []
    if "moods" in groups:
        cols = [col(m, mood="" if m == "calm" else m, t=0.5) for m in MOODS]
        out.append(board("p35_moods__lady", ["lady~NobleWoman_Stand_Idle_Loop~tq", "lady~NobleWoman_Sit_Idle_Loop~tq"], cols, gap=0.95, title="MOODS"))
        out.append(board("p35_moods__lord", ["lord~NobleMan_Stand_Idle_Loop~tq", "lord~NobleMan_Sit_Idle_Loop~tq"], cols, gap=0.95, title="MOODS"))
        # free arms (the hands not held): what the arm part of each posture adds
        out.append(board("p35_moods__thin_man", ["thin_man~CommonMan_Stand_Idle_Loop~front", "thin_man~CommonMan_Stand_Idle_Loop~side"], cols, gap=0.95, title="MOODS"))
    if "beats" in groups:
        rows = ["lady~NobleWoman_Sit_Idle_Loop~tq", "thin_man~CommonMan_Stand_Idle_Loop~tq"]
        out.append(board("p35_beats_mirth", rows, MIRTH, gap=0.95, title="BEATS"))
        out.append(board("p35_beats_alarm", rows, ALARM, gap=0.95, title="BEATS"))
        out.append(board("p35_beats_grief", rows, GRIEF, gap=1.05, title="BEATS"))
        out.append(board("p35_beats_kneel", ["clergy~Kneel_Prayer_Hold_Loop~tq", "child~Kneel_Prayer_Hold_Loop~tq"], KNEEL, gap=0.95, title="BEATS"))
        out.append(board("p35_beats_gown_cloak", ["lord~NobleMan_Stand_Idle_Loop~tq", "lady~NobleWoman_Stand_Idle_Loop~tq"], GOWN, gap=1.05, title="BEATS"))
        # a beat arriving mid-walk
        out.append(sheets.sheet_query("CommonMan_Walk_Loop:2.0", "thin_man", "p35_beat_midwalk__thin_man", over="Add_Laugh@0.25", n=9, gap=1.0))
        out.append(sheets.sheet_query("NobleWoman_Walk_Loop:3.2", "lady", "p35_beat_midwalk__lady", over="Add_Weep@0.2", n=9, gap=1.0))
    if "listen" in groups or "pairs" in groups:
        out.append(board("p35_listen_pair_layers", ["commoner_woman~CommonWoman_Stand_Idle_Loop~tq", "officer~Servant_Sit_Idle_Loop~tq"], LISTEN, gap=1.0,
                         title="LISTEN styles and PAIRED additives, alone"))
    if "oneshots" in groups:
        out.append(sheets.sheet_query("NobleWoman_Stand_Idle_Loop:0.3,Recoil,NobleWoman_Stand_Idle_Loop:0.4", "lady", "p35_recoil__lady", n=9, gap=1.05))
        out.append(sheets.sheet_query("NobleMan_Stand_Idle_Loop:0.3,Recoil,NobleMan_Stand_Idle_Loop:0.4", "lord", "p35_recoil__lord", n=9, gap=1.15))
        out.append(sheets.sheet_query("NobleMan_Stand_Idle_Loop:0.3,Stomp,NobleMan_Stand_Idle_Loop:0.4", "lord", "p35_stomp__lord", n=9, gap=1.15))
        out.append(sheets.sheet_query("CommonWoman_Stand_Idle_Loop:0.3,Stomp,CommonWoman_Stand_Idle_Loop:0.4", "commoner_woman", "p35_stomp__commoner_woman", n=9, gap=1.1))
    if "solo" in groups:
        out.append(sheets.sheet_query("Warm_Stand_Loop", "officer", "p35_warm__officer", n=5, gap=1.7, box="1.1,0.45,0.5,0.95"))
        out.append(sheets.sheet_query("Warm_Stand_Loop", "lady", "p35_warm__lady", n=5, gap=1.7, box="1.1,0.45,0.5,0.95"))
        out.append(sheets.sheet_query("Work_Stand_Loop", "commoner_woman", "p35_work__commoner_woman", n=5, gap=1.7, box="1.2,0.92,0.45,0.43"))
        out.append(sheets.sheet_query("Work_Stand_Loop", "thin_man", "p35_work__thin_man", n=5, gap=1.7, box="1.2,0.92,0.45,0.43"))
        out.append(sheets.sheet_query("Gaze_Loop", "lord", "p35_gaze__lord", n=5, gap=1.5))
        out.append(sheets.sheet_query("Gaze_Sill_Loop", "lady", "p35_gaze_sill__lady", n=5, gap=1.6, box="1.1,0.97,0.2,0.37"))
        out.append(sheets.sheet_query("Aloof_Stand_Loop", "lady", "p35_aloof__lady", n=5, gap=1.4))
        out.append(sheets.sheet_query("Aloof_Stand_Loop", "martial", "p35_aloof__martial", n=5, gap=1.5))
    if "rest" in groups:
        kw = dict(box=BED, lift=0.5, beta=1.12)
        out.append(sheets.sheet_query("Rest_Lie_Down,Rest_Loop:1.0,Rest_Rise", "lord", "p35_rest__lord", n=5, gap=2.4, **kw))
        out.append(sheets.sheet_query("Rest_Lie_Down,Rest_Loop:1.0,Rest_Rise", "lady", "p35_rest__lady", n=5, gap=2.4, **kw))
        out.append(sheets.sheet_query("Rest_Loop:0.6,Rest_Side_R_Loop:0.8,Rest_Side_L_Loop:0.8", "lady", "p35_rest_sides__lady", n=5, gap=2.4, fade=0.4, **kw))
        out.append(sheets.sheet_query("Rest_Side_R_Loop", "martial", "p35_rest_side_r__martial", n=2, gap=2.6, **kw))
        out.append(sheets.sheet_query("Rest_Loop", "child", "p35_rest__child", n=3, gap=2.4, over="Add_Sob@0", **kw))
    if "pairs" in groups:
        ns, nw, mt = "NobleMan_Stand_Idle_Loop", "NobleWoman_Stand_Idle_Loop", "Martial_Stand_Idle_Loop"
        w = []
        w += pair(-5.0, ("lord", ns, "Pair_Embrace@0"), ("lady", nw, "Pair_Embrace@0"), 0.52, "embrace 0.52 m")
        w += pair(-3.0, ("lord", ns, "Pair_Kiss@0"), ("lady", nw, "Pair_Kiss@0"), 0.48, "kiss 0.48 m")
        w += pair(-1.0, ("lord", ns, "Pair_Dance@0"), ("lady", nw, "Pair_Dance_Mirror@0"), 0.62, "dance 0.62 m", t=0.75)
        w += pair(1.0, ("martial", mt, "Pair_Embrace@0"), ("child", nw, "Pair_Embrace@0"), 0.45, "embrace, knight and child")
        w += pair(3.0, ("thin_man", "CommonMan_Stand_Idle_Loop", "Pair_Kiss@0"), ("commoner_woman", "CommonWoman_Stand_Idle_Loop", "Pair_Kiss@0"), 0.50, "kiss 0.50 m")
        w += pair(5.0, ("clergy", "Kneel_Prayer_Hold_Loop", "Pair_Embrace@0"), ("lady", "Kneel_Prayer_Hold_Loop", "Pair_Embrace@0"), 0.60, "kneel_hold 0.60 m")
        out.append(q(shot="court", style="D", who="|".join(w), cam="-1.5708,1.40,10.5,0,0.95,0", name="p35_pairs_facing__profile"))
        # side by side, toward the camera: hand in hand (standing, and seated on one bench); the dance from the front
        s = []
        s.append(who("lord", ns, -3.6, 0, 0, -1, 1.0, "", "Pair_Handhold_L@0", "handhold 0.62 m"))
        s.append(who("lady", nw, -2.98, 0, 0, -1, 1.0, "", "Pair_Handhold_R@0", ""))
        s.append(who("martial", mt, -1.5, 0, 0, -1, 1.0, "", "Pair_Handhold_L@0", "handhold, knight and child"))
        s.append(who("child", nw, -0.92, 0, 0, -1, 1.0, "", "Pair_Handhold_R@0", ""))
        s.append(who("thin_man", "CommonMan_Sit_Idle_Loop", 0.7, 0, 0, -1, 1.0, "", "Pair_Handhold_L@0", "seat_hands 0.58 m"))
        s.append(who("commoner_woman", "CommonWoman_Sit_Idle_Loop", 1.28, 0, 0, -1, 1.0, "", "Pair_Handhold_R@0", ""))
        s.append(who("lord", ns, 2.9, 0.31, 0, -1, 0.75, "", "Pair_Dance@0", "dance, from behind him"))
        s.append(who("lady", nw, 2.9, -0.31, 0, 1, 0.75, "", "Pair_Dance_Mirror@0", ""))
        out.append(q(shot="court", style="D", who="|".join(s), cam="-1.5708,1.36,9.0,0,0.95,0", name="p35_pairs_side_by_side__front"))
        # the same pairs under the game camera
        g = []
        g += pair(-3.2, ("lord", ns, "Pair_Embrace@0"), ("lady", nw, "Pair_Embrace@0"), 0.52, "embrace")
        g += pair(-1.4, ("lord", ns, "Pair_Kiss@0"), ("lady", nw, "Pair_Kiss@0"), 0.48, "kiss")
        g += pair(0.4, ("lord", ns, "Pair_Dance@0"), ("lady", nw, "Pair_Dance_Mirror@0"), 0.62, "dance", t=0.75)
        g.append(who("martial", mt, 2.0, 0.2, 0, -1, 1.0, "", "Pair_Handhold_L@0", "handhold"))
        g.append(who("lady", nw, 2.62, 0.2, 0, -1, 1.0, "", "Pair_Handhold_R@0", ""))
        g.append(who("commoner_woman", "Aloof_Stand_Loop", 3.6, 1.2, 0.5, 1, 1.0, "", "", "aloof (turned away)"))
        out.append(q(shot="court", style="D", who="|".join(g), name="p35_pairs__gamecam"))
    if "court" in groups:
        xs = [-3.6, -2.4, -1.2, 0.0, 1.2, 2.4, 3.6]
        cast = [("lord", "NobleMan_Stand_Idle_Loop", "proud"), ("lady", "NobleWoman_Stand_Idle_Loop", "flirty"), ("martial", "Martial_Stand_Idle_Loop", "angry"),
                ("officer", "Servant_Stand_Idle_Loop", "uneasy"), ("clergy", "Clergy_Stand_Idle_Loop", ""), ("thin_man", "CommonMan_Stand_Idle_Loop", "afraid"),
                ("child", "NobleWoman_Stand_Idle_Loop", "happy")]
        back = [("commoner_woman", "CommonWoman_Sit_Idle_Loop", "sad"), ("lady", "NobleWoman_Sit_Idle_Loop", "shy"), ("lord", "NobleMan_Sit_Idle_Loop", "disgust"),
                ("thin_man", "CommonMan_Sit_Idle_Loop", "happy"), ("clergy", "Clergy_Sit_Idle_Loop", "sad")]
        w = [who(c, clip, xs[k], 0.2, 0.3 if k < 3 else -0.3, -1, 0.5, m) for k, (c, clip, m) in enumerate(cast)]
        w += [who(c, clip, -2.6 + 1.3 * k, 1.9, 0.2, -1, 0.5, m) for k, (c, clip, m) in enumerate(back)]
        out.append(q(shot="court", style="D", who="|".join(w), name="p35_court_moods__gamecam"))
    if "eye" in groups:
        # every mood on ONE standing man and ONE seated lady, under the game camera: which read apart at that distance?
        xs = [-4.5 + 0.9 * k for k in range(len(MOODS))]
        w = [who("lord", "NobleMan_Stand_Idle_Loop", xs[k], 0.0, 0.1, -1, 0.5, "" if m == "calm" else m, "", m) for k, m in enumerate(MOODS)]
        w += [who("lady", "NobleWoman_Sit_Idle_Loop", xs[k], 1.7, 0.1, -1, 0.5, "" if m == "calm" else m, "", "") for k, m in enumerate(MOODS)]
        out.append(q(shot="court", style="D", who="|".join(w), name="p35_moods__gamecam"))
        # the beats that must carry across a hall, same camera: one row at the peak of each
        peaks = [("laugh", "Add_Laugh@0", 0.48), ("shake", "Add_Shake@0", 0.33), ("shrug", "Add_Shrug@0", 0.45), ("flinch", "Add_Flinch@0", 0.2),
                 ("gasp", "Add_Gasp@0", 0.3), ("startle", "Add_Startle@0", 0.12), ("bristle", "Add_Bristle@0", 0.5), ("slump", "Add_Slump@0", 1.0),
                 ("weep", "Add_Weep@0", 1.3), ("sob", "Add_Sob@0", 1.35), ("stretch", "Add_Stretch@0", 1.4)]
        w = [who("thin_man", "CommonMan_Stand_Idle_Loop", xs[k], 0.0, 0.1, -1, t, "", o, lab) for k, (lab, o, t) in enumerate(peaks)]
        w += [who("lady", "NobleWoman_Sit_Idle_Loop", xs[k], 1.7, 0.1, -1, t, "", o, "") for k, (lab, o, t) in enumerate(peaks)]
        out.append(q(shot="court", style="D", who="|".join(w), name="p35_beats__gamecam"))
        out.append(q(shot="court", style="D", name="p35_solo__gamecam", who="|".join([
            who("officer", "Warm_Stand_Loop", -3.4, 0.6, 0, 1, 1.0, "", "", "warm", "1.1,0.45,0.5,0.95"),
            who("commoner_woman", "Work_Stand_Loop", -1.9, 0.6, 0, 1, 0.8, "", "", "work", "1.2,0.92,0.45,0.43"),
            who("lord", "Gaze_Loop", -0.5, 0.9, 0, 1, 1.0, "", "", "gaze"),
            who("lady", "Gaze_Sill_Loop", 0.8, 0.9, 0, 1, 1.0, "", "", "gaze (sill)", "1.1,0.97,0.2,0.37"),
            who("martial", "Aloof_Stand_Loop", 2.1, 0.4, 0.4, 1, 1.0, "", "", "aloof"),
            who("thin_man", "Rest_Loop", 3.6, 0.2, 0, -1, 0.5, "", "", "rest", BED, 0.5),
            who("lady", "Rest_Side_R_Loop", 3.6, 2.6, 0, -1, 0.5, "", "", "side_r", BED, 0.5),
            who("lord", "Recoil", -3.0, -1.2, 1, 0, 0.6, "", "", "recoil"),
            who("child", "Stomp", -1.6, -1.2, 1, 0, 0.6, "", "", "stomp"),
            who("clergy", "Clergy_Stand_Idle_Loop", 0.0, -1.2, 0, -1, 0.9, "", "Listen_Clap@0", "listen, clapping"),
        ])))
    return out


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    groups = args or ["moods", "beats", "listen", "oneshots", "solo", "rest", "pairs", "court", "eye"]
    qs = queries(groups)
    names = [dict(p.split("=", 1) for p in one.split("&"))["name"] for one in qs]
    if "--list" in sys.argv:
        print("\n".join(names))
        return 0
    sheets.SHEETS.mkdir(parents=True, exist_ok=True)
    rc = sheets.render(["--probe", ";".join(qs)])
    for name in names:
        png = sheets.SHEETS / f"{name}.png"
        if png.exists():
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(png), "-q:v", "3", str(sheets.SHEETS / f"{name}.jpg")], check=False)
            if (sheets.SHEETS / f"{name}.jpg").exists():
                png.unlink()
        else:
            print("MISSING", name)
    print(f"{len(qs)} sheets -> {sheets.SHEETS}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
