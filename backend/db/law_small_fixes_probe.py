"""
law_small_fixes_probe.py - four small defects from the Crimes & Punishment
post-merge review (items 2, 3, 4, 10), backend.

Run through the runner (it hands this probe a pristine world copy):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe law_small_fixes_probe

Sections:
  A. (2) a failing MIGRATION doctor is not stamped as done: the stamp falls to
     (lowest failed revision - 1); nothing failed -> WORLD_REVISION; a group
     skip counts; the next boot's due() re-offers exactly that band
  B. (3) one "who may judge" test: the parley doom asks moot_session.judge_of,
     so a lord who appointed a justice can no longer doom in parley
  C. (4) the county sheriff keeps a working day at the Town Hall, home after
     hours; a peasant's answer does not move
  D. (10) structured_hygiene cuts a run of a script the world never writes
     from speech and beat; Latin Extended and punctuation pass untouched
"""
import datetime
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


# ---------------------------------------------------------------------------
# A. the migration stamp
# ---------------------------------------------------------------------------

def section_a():
    print("\nA. a failing migration doctor is not stamped as done")
    from db import world_doctors as wd
    ran = []

    def good(conn):
        ran.append("good")

    def bad(conn):
        raise RuntimeError("boom")

    saved = wd.REGISTRY
    try:
        wd.REGISTRY = [
            wd.Doctor("t-good-3", wd.MIGRATION, good, revision=3),
            wd.Doctor("t-bad-4", wd.MIGRATION, bad, revision=4),
            wd.Doctor("t-bad-6", wd.MIGRATION, bad, revision=6),
            wd.Doctor("t-good-6", wd.MIGRATION, good, revision=6),
        ]
        failed = []
        wd.run(None, wd.MIGRATION, 0, failed=failed)
        check("run records the failed doctors",
              [d.name for d in failed] == ["t-bad-4", "t-bad-6"],
              str([d.name for d in failed]))
        check("the stamp is lowest failed revision - 1",
              wd.stamp_revision_after(failed) == 3,
              str(wd.stamp_revision_after(failed)))
        r = wd.stamp_revision_after(failed)
        again = [d.name for d in wd.REGISTRY if wd.due(d, r)]
        check("the next boot retries the failed band and nothing earlier",
              again == ["t-bad-4", "t-bad-6", "t-good-6"], str(again))
        check("nothing failed stamps WORLD_REVISION",
              wd.stamp_revision_after([]) == wd.WORLD_REVISION)
        check("run still never raises and still passes the others",
              ran.count("good") == 2, str(ran))

        wd.REGISTRY = [
            wd.Doctor("g1", wd.MIGRATION, bad, revision=5, group="x"),
            wd.Doctor("g2", wd.MIGRATION, good, revision=6, group="x"),
        ]
        failed = []
        wd.run(None, wd.MIGRATION, 0, failed=failed)
        check("a doctor skipped with its dead group counts as failed",
              [d.name for d in failed] == ["g1", "g2"]
              and wd.stamp_revision_after(failed) == 4)
    finally:
        wd.REGISTRY = saved
    src = open(os.path.join(os.path.dirname(HERE), "main.py"),
               encoding="utf-8").read()
    check("main.py stamps through stamp_revision_after",
          "stamp_revision_after(_mig_failed)" in src)


# ---------------------------------------------------------------------------
# B. one judge test
# ---------------------------------------------------------------------------

def section_b():
    print("\nB. the parley doom asks moot_session.judge_of")
    from db import drama_actions as da
    from db import justice_engine as je
    from db import moot_session as ms
    saved = (je.case_of, je.apply_doom, ms.judge_of, da._lordship,
             da._case_dooms, je.player_holds_soke)
    case = {"id": "c1", "accused_id": "npc1", "state": "accused",
            "court": "hall", "fort_id": "f1"}
    try:
        je.case_of = lambda conn, cid: case
        je.apply_doom = lambda *a, **k: {"ok": False, "reason": "probe"}
        da._lordship = lambda *a: True
        da._case_dooms = lambda *a, **k: ["doom_bot"]
        je.player_holds_soke = lambda *a: True       # the OLD test says yes
        state = (sorted(je.DOCKET_STATES)[0]
                 if isinstance(je.DOCKET_STATES, (set, frozenset))
                 else je.DOCKET_STATES[0])
        case["state"] = state
        player, npc = {"id": "P"}, {"id": "npc1", "name": "Aelf"}

        ms.judge_of = lambda conn, fort: "JUSTICE"   # a justice was appointed
        res = da._resolve_doom(None, player, npc, "doom_bot", "c1", "f1", 0)
        check("an appointed justice: the lord cannot doom in parley",
              "no longer before your court" in res.get("directive", ""),
              str(res.get("directive")))
        ms.judge_of = lambda conn, fort: "P"         # the lord judges himself
        res = da._resolve_doom(None, player, npc, "doom_bot", "c1", "f1", 0)
        check("no justice: the lord still dooms (reaches apply_doom)",
              "cannot be given" in res.get("directive", ""),
              str(res.get("directive")))
    finally:
        (je.case_of, je.apply_doom, ms.judge_of, da._lordship,
         da._case_dooms, je.player_holds_soke) = saved


# ---------------------------------------------------------------------------
# C. the sheriff's day
# ---------------------------------------------------------------------------

def section_c(conn):
    print("\nC. the sheriff keeps a working day at the Town Hall")
    from db import schedule_model as sm
    from db import shire_session as ss
    from db import shire_probe as sp
    pid, county, hall, _g, _r = sp._fixture(conn)
    if not county:
        check("a county with a town exists", False)
        return
    ss.ensure_sheriffs(conn)
    sh = ss.sheriff_of(conn, county, create=False)
    check("the county has a sheriff", bool(sh))
    hall = ss.hall_of(conn, county)
    saved = sm._clock
    day = datetime.date(1066, 3, 5)
    try:
        sm._clock = lambda c: (day, 10 * 60)
        r = sm.resolve_schedule(conn, sh)
        check("10:00 he is at the Town Hall",
              r and r["node"]["id"] == hall["structure_id"], str(r))
        check("... and not at the plough",
              r and "field" not in r["activity"].lower()
              and "labour" not in r["activity"].lower(), str(r))
        sm._clock = lambda c: (day, 19 * 60)
        r = sm.resolve_schedule(conn, sh)
        check("19:00 he is at home, not the hall",
              r and r["node"]["id"] != hall["structure_id"] or
              (r and r["activity"] == "At the hearth"), str(r))
    finally:
        sm._clock = saved


# ---------------------------------------------------------------------------
# D. non-Latin script in a model line
# ---------------------------------------------------------------------------

def section_d():
    print("\nD. structured_hygiene cuts scripts the world never writes")
    import dialogue_actions as dax
    dev = "दो"
    sp, bt, _s = dax.structured_hygiene(dev + " days past", "")
    check("Devanagari token cut from speech", sp == "days past", repr(sp))
    sp, bt, _s = dax.structured_hygiene("He waits " + dev + " by the door", "")
    check("... doubled space collapsed", sp == "He waits by the door", repr(sp))
    sp, bt, _s = dax.structured_hygiene("", "She nods " + dev + " slowly.")
    check("... and from the beat", bt == "She nods slowly.", repr(bt))
    cjk = "你好世界"
    sp, bt, _s = dax.structured_hygiene("Well " + cjk + " met.", "")
    check("a CJK run is cut whole", sp == "Well met.", repr(sp))
    for word in ("привет", "γεια",
                 "한글", "สวัสดี",
                 "مرحبا", "שלום"):
        sp, _b, _s = dax.structured_hygiene("Hail " + word + " friend", "")
        check(f"script {word!r} cut", sp == "Hail friend", repr(sp))
    keep = ["Sæthryth's hall", "Þorr and Ðelwyn, Ælfgifu",
            "été naïve — “quoted” ‘so’, yes.",
            "þæt was wēron Ā"]
    for t in keep:
        sp, bt, _s = dax.structured_hygiene(t, t)
        check(f"untouched: {t!r}", sp == t and bt == t, repr((sp, bt)))


def main():
    print("=== law small fixes probe ===")
    section_a()
    section_b()
    section_d()
    db_dir = world_paths.db_file()
    db = kuzu.Database(db_dir)
    conn = kuzu.Connection(db)
    try:
        section_c(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
