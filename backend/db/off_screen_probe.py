"""
off_screen_probe.py - THE OVERNIGHT ROLL (Crimes & Punishment C3, plan 2b).

Pins:
  A. THE RATE      - a staged month on the world copy: the player's county
                     (the court he sits) yields about 1-3 PRESSED cases a week
                     at HIS moot (assert: a window around that); every county
                     is rolled; a settlement never does more than
                     OFFSCREEN_MAX_PER_SETTLEMENT deeds a night and the world
                     never more than OFFSCREEN_MAX_DEEDS_PER_DAY.
  B. THE SHAPE     - overnight ids (deed_<kind>_<cid>_<d_ord>), the deed falls
                     in the night BEFORE the day (so it reaches that day's
                     moot), a theft names a victim, an affair is married_other,
                     only pressed cases are 'accused', only 'accused' is on the
                     docket.
  C. THE PLAYER'S BUBBLE is untouched - not one deed in the place he stands.
  D. REPLAY        - N daily passes == one N-day jump: the same deeds, the
                     same people in them, the same knowers, the same cases in
                     the same states (two copies of one world, compared).
  E. THE CURSOR    - a jump past CATCHUP_MAX_DAYS says "skipped N days", rolls
                     only the last CATCHUP_MAX_DAYS; a replayed day is a no-op.
  F. THE KILLING   - goes through death_engine.kill with its killer, so the
                     kill gate records the deed; a lord (a title holder) is
                     never the victim.
  G. DETERMINISM   - the engine reads no needs and no drink (source scan) and
                     every die is keyed.
  H. KUZU 10       - no NULL string on the rows it adds.

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe off_screen_probe
"""
import contextlib
import io
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import world_paths  # noqa: E402
from db import deeds  # noqa: E402
from db import deed_witness as dw  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import off_screen_engine as oe  # noqa: E402
from db import virtues  # noqa: E402

PASSED, FAILED = [], []

STAGED_DAYS = 28            # a staged month (four moot weeks)
REPLAY_DAYS = 10            # inside CATCHUP_MAX_DAYS
# The plan's target for the court he sits: 1-3 pressed cases a week. The
# window is a little wider than the target so one lean or fat month of keyed
# dice does not flake the probe (the engine is deterministic: this world gives
# one answer, a different world another).
WEEKLY_LOW, WEEKLY_HIGH = 0.75, 3.75


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def today_ord(conn):
    return one(conn, "MATCH (g:GameState) RETURN g.current_date")[0].toordinal()


def fingerprint(conn):
    """Everything the roll writes, in a comparable order."""
    return {
        "deeds": rows(conn,
                      "MATCH (d:Deed) RETURN d.id, d.kind, d.crime_key, "
                      "d.forum, d.place_id, d.county_id, d.minute, "
                      "d.victim_id, d.facts, d.origin ORDER BY d.id"),
        "involved": rows(conn,
                         "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
                         "RETURN d.id, c.id, r.role ORDER BY d.id, c.id, "
                         "r.role"),
        "knows": rows(conn,
                      "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) "
                      "RETURN d.id, c.id, r.via, r.pressed ORDER BY d.id, "
                      "c.id, r.via"),
        "cases": rows(conn,
                      "MATCH (k:CaseNode) RETURN k.id, k.state, k.court, "
                      "k.crime, k.accused_id, k.accuser_id, k.victim_id, "
                      "k.county_id, k.minted_minute, k.deed_id ORDER BY k.id"),
        "dead": rows(conn, "MATCH (c:Character) WHERE "
                           "coalesce(c.is_dead, false) RETURN c.id "
                           "ORDER BY c.id"),
        "opinion": rows(conn,
                        "MATCH (a:Character)-[r:OPINION_OF]->(b:Character) "
                        "RETURN a.id, b.id, r.score ORDER BY a.id, b.id"),
    }


def main():
    src = world_paths.db_file()
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.dirname(src)
    twin_dir = os.path.join(work, "off_screen_twin")
    shutil.rmtree(twin_dir, ignore_errors=True)
    os.makedirs(twin_dir, exist_ok=True)
    twin_db_file = os.path.join(twin_dir, "world.kuzu")
    # the twin is copied BEFORE this probe opens (and so mutates) the world
    shutil.copy2(src, twin_db_file)
    for ext in (".wal", ".shadow"):
        if os.path.exists(src + ext):
            shutil.copy2(src + ext, twin_db_file + ext)
    db = kuzu.Database(src)
    conn = kuzu.Connection(db)
    try:
        run(conn, db, twin_db_file, work)
    finally:
        del conn
        db.close()
        shutil.rmtree(twin_dir, ignore_errors=True)
    finish()


def run(conn, db, twin_db_file, work):
    je.configure(conn)
    deeds.configure(conn)
    oe.configure(conn)
    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                    "RETURN p.id ORDER BY p.id")[0]
    from db import word
    pplace = word.lord_place(conn, pid)
    pcounty = dw.player_county(conn)
    check("the player stands in a place of a county",
          bool(pplace and pcounty), f"{pplace} {pcounty}")
    d0 = today_ord(conn)
    before = fingerprint(conn)
    n_before_deeds = len(before["deeds"])

    # --- the twin runs ONE jump first (its own process-state is irrelevant)
    tdb = kuzu.Database(twin_db_file)
    tconn = kuzu.Connection(tdb)
    for stmt in oe._ALTERS:         # the twin predates this run's ALTER
        try:
            tconn.execute(stmt)
        except Exception:
            pass

    # --- D. replay: N daily passes == one N-day jump -------------------------
    print("\nD. replay - N daily passes == one N-day jump")
    oe._save_state(conn, {"day": d0})
    oe._save_state(tconn, {"day": d0})
    virtues.reset_tallies()
    tot_daily = oe.new_stats()
    t0 = time.time()
    per_day = []
    for d in range(d0 + 1, d0 + REPLAY_DAYS + 1):
        t1 = time.time()
        s = oe.daily_pass(conn, d)
        per_day.append(s["deeds"])
        for k, v in s.items():
            tot_daily[k] = tot_daily.get(k, 0) + v
    el_daily = time.time() - t0
    # The esteem judge keeps a once-a-day-per-pole memo IN THIS PROCESS (virtues._FLIPPED,
    # keyed on the game clock, which this probe never moves), so the daily passes would
    # claim it and starve the twin's jump of the same +10 opinion move. Forget it first.
    virtues.reset_tallies()
    jump = oe.daily_pass(tconn, d0 + REPLAY_DAYS)
    fa, fb = fingerprint(conn), fingerprint(tconn)
    for key in ("deeds", "involved", "knows", "cases", "dead", "opinion"):
        check(f"  the {key} are identical ({len(fa[key])} rows)",
              fa[key] == fb[key],
              f"{len(fa[key])} vs {len(fb[key])}")
    check("  the cursors agree",
          oe._load_state(conn) == oe._load_state(tconn)
          == {"day": d0 + REPLAY_DAYS})
    made = len(fa["deeds"]) - n_before_deeds
    check("  the staged days were not empty (deeds were rolled)", made > 0,
          str(made))
    check("  the jump's stats equal the sum of the daily passes",
          jump["deeds"] == tot_daily["deeds"]
          and jump["seen"] == tot_daily["seen"]
          and jump["pressed"] == tot_daily["pressed"],
          f"{jump} vs {tot_daily}")
    print(f"   [replay] {made} deeds in {REPLAY_DAYS} days "
          f"({el_daily / REPLAY_DAYS:.2f}s/day)")
    del tconn
    tdb.close()

    # --- E. the cursor ------------------------------------------------------
    print("\nE. the cursor")
    again = oe.daily_pass(conn, d0 + REPLAY_DAYS)
    check("a replayed day is a no-op", again["days"] == 0
          and fingerprint(conn) == fa)
    far = d0 + REPLAY_DAYS + oe.CATCHUP_MAX_DAYS + 6
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        sk = oe.daily_pass(conn, far)
    check("a jump past CATCHUP_MAX_DAYS says how many days it skipped",
          re.search(r"catch-up clamped; 6 days skipped", buf.getvalue())
          is not None, buf.getvalue()[-200:])
    check("...and rolls only the last CATCHUP_MAX_DAYS",
          sk["days"] == oe.CATCHUP_MAX_DAYS, str(sk["days"]))
    check("...leaving the cursor on the day it landed",
          oe._load_state(conn)["day"] == far)

    # --- B. the shape of what was rolled -----------------------------------
    print("\nB. the shape")
    fb2 = fingerprint(conn)
    new = [r for r in fb2["deeds"] if r[9] == "overnight"]
    check("overnight deeds were rolled", len(new) > 0, str(len(new)))
    pat = re.compile(r"^deed_(theft|intimacy)_.+_(\d+)$")
    ok_ids = True
    bad_ids = []
    ok_night = True
    per_place_day = {}
    for (did, kind, crime, forum, place, county, minute, victim, facts,
         origin) in new:
        if kind in ("theft", "intimacy"):
            m = pat.match(did)
            if not m:
                ok_ids = False
                bad_ids.append((did, kind))
                continue
            d_ord = int(m.group(2))
            if not ((d_ord - 1) * 1440 + oe.NIGHT_START <= minute
                    < (d_ord - 1) * 1440 + oe.NIGHT_START + oe.NIGHT_SPAN):
                ok_night = False
            per_place_day[(place, d_ord)] = per_place_day.get(
                (place, d_ord), 0) + 1
        elif kind != "murder":
            # another lane's deed that carries origin 'overnight' too (the
            # monthly finance pass's embezzlement): not this engine's roll
            continue
        else:
            # a killing: the kill gate's own id
            ok_ids = ok_ids and did.startswith("deed_death_")
            if not did.startswith("deed_death_"):
                bad_ids.append((did, kind))
    check("theft / affair ids are deed_<kind>_<cid>_<d_ord>; a killing's is "
          "the kill gate's death id", ok_ids, str(bad_ids[:5]))
    check("every deed falls in the NIGHT BEFORE its day (19:00-05:00, so a "
          "case pressed in it reaches that day's moot)", ok_night)
    check(f"a settlement does at most {oe.OFFSCREEN_MAX_PER_SETTLEMENT} "
          "deeds a night",
          all(n <= oe.OFFSCREEN_MAX_PER_SETTLEMENT
              for n in per_place_day.values()),
          str(max(per_place_day.values() or [0])))
    by_day = {}
    for (place, d_ord), n in per_place_day.items():
        by_day[d_ord] = by_day.get(d_ord, 0) + n
    check(f"the world does at most {oe.OFFSCREEN_MAX_DEEDS_PER_DAY} deeds a "
          "night (the work cap, in counts)",
          all(n <= oe.OFFSCREEN_MAX_DEEDS_PER_DAY
              for n in by_day.values()), str(max(by_day.values() or [0])))
    thefts = [r for r in new if r[1] == "theft"]
    check("a theft names a victim and is a theft under the secular law",
          thefts and all(r[7] and r[2] == "theft" and r[3] == "secular"
                         for r in thefts), str(thefts[:2]))
    affairs = [r for r in new if r[1] == "intimacy"]
    check("an affair is a married_other intimacy",
          (not affairs) or all("married_other" in (r[8] or "")
                               for r in affairs), str(affairs[:2]))
    states = {r[1] for r in fb2["cases"] if r[0].startswith("case_press_deed")}
    check("a pressed case is 'accused' (the moot's) or 'bound_over' (a "
          "noble's, the shire's) or settled/lapsed later - never a "
          "'grievance'", states <= {"accused", "bound_over", "settled",
                                    "moot", "tried"}, str(states))
    # who pressed: the accuser is a witness who SAW it
    knows = {}
    for did, cid, via, pressed in fb2["knows"]:
        knows.setdefault(did, []).append((cid, via, pressed))
    bad = 0
    for k in fb2["cases"]:
        if not k[0].startswith("case_press_deed"):
            continue
        accuser, deed_id = k[5], k[9]
        if not any(c == accuser and p for c, _v, p in knows.get(deed_id, [])):
            bad += 1
    check("every pressed case's accuser knows the deed and is marked as the "
          "one who pressed it", bad == 0, str(bad))

    # --- C. the player's bubble --------------------------------------------
    print("\nC. the player's bubble is untouched")
    in_bubble = [r for r in new if r[4] == pplace]
    check("not one overnight deed in the place the player stands",
          not in_bubble, str(in_bubble[:2]))
    inv_in = rows(conn, "MATCH (c:Character)-[:INVOLVED_IN]->(d:Deed) "
                        "WHERE d.origin = 'overnight' AND d.place_id = $p "
                        "RETURN d.id", {"p": pplace})
    check("...and nobody is involved in one there", not inv_in)

    # --- A. the rate --------------------------------------------------------
    print("\nA. the rate - a staged month, the court he sits")
    base = oe._load_state(conn)["day"]
    # a clean month on a fresh run of the same world: the twin file was
    # consumed above; re-use THIS world, counting only what the month adds
    pre = {r[0] for r in rows(conn, "MATCH (k:CaseNode) RETURN k.id")}
    oe._save_state(conn, {"day": base})
    st = oe.new_stats()
    t0 = time.time()
    for d in range(base + 1, base + STAGED_DAYS + 1):
        s = oe.daily_pass(conn, d)
        for k, v in s.items():
            st[k] = st.get(k, 0) + v
    el = time.time() - t0
    month = [r for r in rows(
        conn, "MATCH (k:CaseNode) WHERE k.event_id STARTS WITH 'press_' "
              "RETURN k.id, k.county_id, k.court, k.state, k.minted_minute "
              "ORDER BY k.id") if r[0] not in pre]
    weeks = STAGED_DAYS / 7.0
    mine = [r for r in month if r[1] == pcounty]
    hall = [r for r in mine if r[2] == "hall"]
    county_rate = len(mine) / weeks
    rate = len(hall) / weeks
    # WEEKLY_LOW..WEEKLY_HIGH (0.75..3.75) was tuned for a ~2-settlement county
    # (2 * LAMBDA_MAX = 0.70 expected deeds/night) before C4/C6 routed church-
    # forum affairs to court='church'. Measure `hall` (the moot court he sits)
    # and scale the expected band by pcounty's off-screen settlement lambda sum
    # so worlds whose capital county holds more (or fewer) settlements pass too.
    places_a = oe._places(conn)
    by_place_a, _souls_a, _p_a = oe._residents(conn, places_a, base + 1)
    county_lam = sum(
        oe.lambda_of(len(by_place_a.get(pl) or ()))
        for pl, cid in places_a.items()
        if cid == pcounty and pl != pplace
        and len(by_place_a.get(pl) or ()) >= 2
    )
    ref_lam = 2.0 * oe.LAMBDA_MAX
    if county_lam > 0 and ref_lam > 0:
        lam_scale = county_lam / ref_lam
        w_low = round(max(0.25, WEEKLY_LOW * min(lam_scale, 1.5)), 2)
        w_high = round(max(WEEKLY_HIGH, WEEKLY_HIGH * lam_scale), 2)
    else:
        w_low, w_high = 0.0, WEEKLY_HIGH
    print(f"   [rate] {st['deeds']} deeds ({st['theft']} thefts, "
          f"{st['affair']} affairs, {st['kill']} killings) over "
          f"{STAGED_DAYS} days in {el:.1f}s ({el / STAGED_DAYS:.2f}s/day); "
          f"{st['seen']} seen; press {st['press']} tell {st['tell']} "
          f"confront {st['confront']} leverage {st['leverage']} silent "
          f"{st['silent']}")
    counties = {r[1] for r in month}
    print(f"   [rate] pressed: {len(month)} in {len(counties)} counties "
          f"(~{len(month) / max(1, len(counties)) / weeks:.2f}/week where any "
          f"fell); the player's county: {len(mine)} = {county_rate:.2f}/week "
          f"({len(hall)} = {rate:.2f}/week for his moot; "
          f"county_lam={county_lam:.2f})")
    check(f"the court he sits gets about 1-3 pressed cases a week "
          f"({w_low}-{w_high}: measured {rate:.2f})",
          w_low <= rate <= w_high,
          f"{len(hall)} hall ({len(mine)} total) in {weeks} weeks, "
          f"county_lam={county_lam:.2f}")
    check("the rest of the realm is rolled too (pressed cases in other "
          "counties)", len(counties - {pcounty}) >= 3,
          str(len(counties - {pcounty})))
    docket = je.moot_docket(conn, pcounty)
    check("what he sits to hear is on his docket - only the 'accused' "
          "(commoners'; a noble's goes to the shire)",
          all(c["state"] == "accused" for c in docket)
          and {c["id"] for c in docket}
          >= {r[0] for r in hall if r[3] == "accused"}, str(len(docket)))

    # --- F. the killing -----------------------------------------------------
    print("\nF. the killing - through the kill gate")
    titled = oe._titled(conn)
    places = oe._places(conn)
    by_place, souls, _p = oe._residents(conn, places, far + 1)
    fort = next((pl for pl, lst in sorted(by_place.items())
                 if pl != pplace and len([s for s in lst
                                          if s["id"] not in titled]) >= 3),
                None)
    check("a settlement with three commoners to stage a killing in",
          bool(fort))
    if fort:
        lst = [s for s in by_place[fort] if s["id"] not in titled]
        doer, victim = lst[0], lst[1]
        doer["traits"] = set(doer["traits"]) | {"Murderer"}
        stats = oe.new_stats()
        ok = oe._do_kill(conn, fort, places[fort], by_place[fort], doer,
                         far + 1, 0, f"offs|{fort}|{far + 1}|0", stats, {},
                         titled)
        dead = one(conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
                         "coalesce(c.is_dead, false) RETURN c.id "
                         "ORDER BY c.id",
                   {"ids": [s["id"] for s in lst]})
        check("a Murderer kills someone of the settlement", ok and bool(dead),
              f"{ok} {dead}")
        if dead:
            dd = deeds.get(conn, deeds.death_id(dead[0]))
            check("the kill gate recorded a murder deed with the killer as "
                  "actor and the dead as victim",
                  bool(dd) and dd["kind"] == "murder"
                  and dd["victim_id"] == dead[0]
                  and (doer["id"], "actor") in deeds.involved(
                      conn, dd["id"]), str(dd))
            check("  and its place / county were filled in",
                  bool(dd) and dd["county_id"] == places[fort],
                  str(dd and dd["county_id"]))
        # a lord is never the victim
        if titled:
            lord_place = next((pl for pl, lst2 in sorted(by_place.items())
                               if any(s["id"] in titled for s in lst2)
                               and pl != pplace), None)
            if lord_place:
                lord = next(s for s in by_place[lord_place]
                            if s["id"] in titled)
                others = [s for s in by_place[lord_place]
                          if s["id"] not in titled][:1]
                if others:
                    d2 = others[0]
                    d2["traits"] = set(d2["traits"]) | {"Murderer"}
                    # make the lord the ONLY candidate victim
                    only = [lord, d2]
                    st2 = oe.new_stats()
                    oe._do_kill(conn, lord_place, places[lord_place], only,
                                d2, far + 2, 0, "offs|probe|lord", st2, {},
                                titled)
                    alive = one(conn, "MATCH (c:Character {id: $c}) RETURN "
                                      "coalesce(c.is_dead, false)",
                                {"c": lord["id"]})
                    check("a lord (a title holder) is never the victim",
                          alive is not None and not alive[0])

    # --- the work cap -------------------------------------------------------
    print("\nThe work cap")
    saved = (oe.LAMBDA_MAX, oe.BASE_RATE)
    try:
        oe.LAMBDA_MAX, oe.BASE_RATE = 5.0, 5.0       # a lawless realm
        day = far + 40
        oe._save_state(conn, {"day": day - 1})
        s = oe.daily_pass(conn, day)
        check(f"even in a lawless realm one night commits at most "
              f"{oe.OFFSCREEN_MAX_DEEDS_PER_DAY} deeds (counts, not clocks)",
              0 < s["deeds"] <= oe.OFFSCREEN_MAX_DEEDS_PER_DAY, str(s))
        mine_today = rows(conn, "MATCH (d:Deed) WHERE d.origin = 'overnight' "
                                "AND d.minute >= $a AND d.minute < $b "
                                "AND d.county_id = $c RETURN d.id",
                          {"a": (day - 1) * 1440 + oe.NIGHT_START,
                           "b": (day - 1) * 1440 + oe.NIGHT_START
                           + oe.NIGHT_SPAN, "c": pcounty})
        check("  and the player's county is served FIRST under a binding cap",
              len(mine_today) > 0, str(len(mine_today)))
    finally:
        oe.LAMBDA_MAX, oe.BASE_RATE = saved

    # --- G. determinism -----------------------------------------------------
    print("\nG. determinism - nothing but stable columns, every die keyed")
    code = open(oe.__file__, encoding="utf-8").read()
    body = code.split('"""', 2)[2]          # past the module docstring
    check("the engine reads no needs and no drink",
          not re.search(r"need_|last_drink|drink_cups|needs_live|"
                        r"last_meal", body))
    check("every roll goes through h01 on a key (no random module)",
          "import random" not in body and "random." not in body
          and "time.time" not in body and "datetime.now" not in body)

    # --- H. Kuzu 10 ---------------------------------------------------------
    print("\nH. no NULL string on the rows it adds")
    bad = 0
    for tbl, cols in (("Deed", ("kind", "place_id", "fort_id", "county_id",
                                "crime_key", "forum", "victim_id", "facts",
                                "ref_id", "punishment", "absolved_by",
                                "origin", "text", "since_text")),
                      ("CaseNode", ("state", "crime", "accused_id",
                                    "accuser_id", "victim_id", "fort_id",
                                    "county_id", "court", "event_id",
                                    "detail", "deed_id"))):
        for c in cols:
            n = one(conn, f"MATCH (x:{tbl}) WHERE x.{c} IS NULL "
                          f"RETURN count(x)")
            if n and int(n[0]):
                bad += 1
                print(f"   NULL {tbl}.{c}: {n[0]}")
    check("no Deed / CaseNode string column is NULL", bad == 0)
    st_row = one(conn, "MATCH (g:GameState) RETURN g.off_screen_state")
    check("the cursor is stored (a string, not NULL)",
          bool(st_row and st_row[0]))


if __name__ == "__main__":
    main()
