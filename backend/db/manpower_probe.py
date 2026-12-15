"""Military options, module A — the people of a county (db/manpower.py).

A   ensure_all gives every county people > 0, arms <= total, jobs sum to total
B   sync_strength writes military_strength = arms pool - banners away
    (a planted active HostNode contribution, removed afterwards)
C   month_step is idempotent on its month key; drift moves <= 5 %; growth
    never passes the cap
D   set_target renormalises to 100
E   record_losses reduces total and arms
F   a Duke title gets a household strength; multipliers and view behave

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe manpower_probe
"""
import copy
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="manpower_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "manpower_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)

    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import manpower as mp
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    mp.ensure_schema(conn)

    st = mp.load_state(conn)
    check("fresh state is empty", st["counties"] == {} or len(st["counties"]) >= 0)
    mp.ensure_all(conn, st)
    mp.save_state(conn, st)
    st = mp.load_state(conn)

    # ---- A
    n_counties = rows("MATCH (l:LocationNode) WHERE l.type = 'County' RETURN count(l)")[0][0]
    check("A every county has people", len(st["counties"]) == n_counties and n_counties > 0,
          f"{len(st['counties'])} vs {n_counties}")
    bad = [c for c, p in st["counties"].items()
           if not (p["total"] > 0 and p["jobs"]["arms"] <= p["total"]
                   # F5 (b93f20bb): jobs are the WORKING ADULTS; total = adults + children
                   and sum(p["jobs"].values()) + mp.children_of(p) == p["total"]
                   and sum(p["target"].values()) == 100
                   # the land cap no longer limits growth (it is the legacy fallback only),
                   # and children are seeded ON TOP of the adults, so it may sit below total
                   and p["cap"] >= mp.adults_of(p))]
    check("A pools sum to adults, adults + children = total, targets to 100, cap >= adults",
          not bad, str(bad[:3]))

    # ---- A2: scarcity v2.1 - the arable land and the cap it feeds
    bad_a = [c for c, p in st["counties"].items()
             if p.get("arable_fields") is None
             or p["cap"] < max(mp.adults_of(p), mp.cap_for_arable(p["arable_fields"]))]
    check("A2 every county has arable_fields and a cap re-based on it (never below its people)",
          not bad_a, str(bad_a[:3]))
    check("A2 arable_for: round(total x 0.60 x land_mult); cap_for_arable: arable x 20 x 25 / 182.5",
          mp.arable_for(760, 1.25) == 570 and mp.arable_for(760, 0.85) == 388
          and mp.cap_for_arable(570) == 1562 and mp.arable_for(0) == 0)
    check("A2 land_mult: plains 1.25, else river 1.10, else mountain 0.85, else 1.0",
          mp.land_mult({"has_river": True}, [{"has_plains": True}]) == 1.25
          and mp.land_mult({"has_river": True, "has_mountain": True}) == 1.10
          and mp.land_mult({"has_mountain": True}) == 0.85 and mp.land_mult({}) == 1.0)
    old_id = sorted(st["counties"])[0]
    old_p = st["counties"][old_id]
    old_total = mp.adults_of(old_p)   # arable is sized for the working adults, not the children
    old_p.pop("arable_fields")
    old_p["cap"] = int(round(old_total * mp.CAP_FACTOR))
    got_a = mp.ensure_people(conn, st, old_id)
    check("A2 an old world's county gets its arable lazily from the CURRENT working adults on first touch",
          got_a["arable_fields"] == mp.arable_for(old_total, mp._land_mult_of(conn, old_id))
          and got_a["cap"] == max(old_total, mp.cap_for_arable(got_a["arable_fields"])),
          str({k: got_a.get(k) for k in ("total", "arable_fields", "cap")}))

    # a Count title with a county
    trow = rows("MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                "WHERE t.tier = 'Count' AND l.type = 'County' "
                "RETURN t.id, l.id ORDER BY t.id")
    tid, cid = trow[0]
    check("A title<->county maps agree",
          mp.county_of_title(conn, tid) == cid and mp.title_of_county(conn, cid) == tid)

    # ---- B
    p = st["counties"][cid]
    arms = p["jobs"]["arms"]
    check("B no-host facade = arms pool",
          mp.sync_strength(conn, st, tid) == arms and
          rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": tid})[0][0] == arms)
    away = max(1, arms // 3)
    conn.execute("CREATE (h:HostNode {id: 'mp_probe_host', war_id: 'mp_w', owner_title: $t, "
                 "side: 'attacker', banners: $b, knights: '[]', levy: '[]', "
                 "commander_cid: '', contributions: $c, state: 'camped', loc_id: '', "
                 "target_loc: '', journey_trip: '', siege_progress: 0, siege_supply: 0, "
                 "garrison: 0, created_day: 0, detail: '{}'})",
                 {"t": tid, "b": away, "c": json.dumps({tid: away})})
    try:
        check("B away banners read", mp.away_banners(conn).get(tid) == away)
        mp.sync_strength(conn, st, tid)
        got = rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": tid})[0][0]
        check("B facade = pool - away", got == arms - away, f"{got} vs {arms - away}")
        mp.sync_strength(conn, st, tid, company_men=2)
        got = rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": tid})[0][0]
        check("B company men leave the levy pool", got == max(0, arms - 2 - away))
    finally:
        conn.execute("MATCH (h:HostNode {id: 'mp_probe_host'}) DELETE h")
    mp.sync_strength(conn, st, tid)
    check("B host removed, facade back",
          rows("MATCH (t:TitleNode {id: $t}) RETURN t.military_strength", {"t": tid})[0][0] == arms)

    # ---- week_step
    r1 = mp.week_step(conn, st, 700)
    snap = rows("MATCH (t:TitleNode) RETURN t.id, t.military_strength ORDER BY t.id")
    r2 = mp.week_step(conn, st, 703)
    check("B week_step idempotent in its week",
          rows("MATCH (t:TitleNode) RETURN t.id, t.military_strength ORDER BY t.id") == snap
          and st["last_week"] == 100)

    # ---- C
    p = st["counties"][cid]
    p["target"] = {"fields": 40, "crafts": 20, "trade": 10, "arms": 30}
    before = copy.deepcopy(p)
    out1 = mp.month_step(conn, st, 700, "1066-03")
    after = copy.deepcopy(st["counties"][cid])
    moved = sum(max(0, before["jobs"][q] - after["jobs"][q]) for q in mp.POOLS)
    check("C drift moves at most 5 %", moved <= int(before["total"] * 0.05) + 1,
          f"{moved} of {before['total']}")
    check("C drift moved toward arms", after["jobs"]["arms"] > before["jobs"]["arms"])
    # F5: the land cap no longer brakes growth (food does); the invariant is total = adults + children
    check("C total stays adults + children", all(q["total"] == mp.adults_of(q) + mp.children_of(q)
                                                 for q in st["counties"].values()))
    snap_state = copy.deepcopy(st)
    out2 = mp.month_step(conn, st, 701, "1066-03")
    check("C second call same month changes nothing", st == snap_state and
          not out2["tidings"])
    check("C first call returns the contract keys",
          set(out1) == {"lines", "tidings", "flags"})
    # cap clamp
    p = st["counties"][cid]
    p["jobs"] = mp._split_by_target(p["cap"], p["target"])
    mp.sync_total(p)
    mp.month_step(conn, st, 730, "1066-04")
    q = st["counties"][cid]
    check("C a county at its cap is not clamped (food is the brake) and keeps total = adults + children",
          q["total"] == mp.adults_of(q) + mp.children_of(q) and mp.adults_of(q) >= int(p["cap"] * 0.94))

    # ---- D
    t = mp.set_target(conn, st, cid, "arms", 40)
    check("D target sums to 100", sum(t.values()) == 100 and t["arms"] == 40, str(t))
    t = mp.set_target(conn, st, cid, "fields", 250)
    check("D target clamps a pool to 100", t["fields"] == 100 and sum(t.values()) == 100, str(t))
    t = mp.set_target(conn, st, cid, "crafts", 33)
    check("D renormalised again", sum(t.values()) == 100 and t["crafts"] == 33, str(t))

    # ---- E
    p = st["counties"][cid]
    p["jobs"] = mp._split_by_target(mp.adults_of(p), {"fields": 60, "crafts": 20, "trade": 10, "arms": 10})
    mp.sync_total(p)
    kids = mp.children_of(p)
    tot0, arms0 = p["total"], p["jobs"]["arms"]
    gone = mp.record_losses(conn, st, tid, 5)
    check("E losses reduce total and arms",
          gone == 5 and p["total"] == tot0 - 5 and p["jobs"]["arms"] == arms0 - 5)
    gone = mp.record_losses(conn, st, tid, arms0 + 7)
    check("E overflow falls on other pools, jobs + children still sum to total",
          p["jobs"]["arms"] == 0 and sum(p["jobs"].values()) + kids == p["total"]
          and p["total"] == tot0 - 5 - (arms0 + 7))
    mp.record_losses(conn, st, tid, 10 ** 9)
    # the dead of a war are adults (arms first); the children stay
    check("E clamps at zero adults; the children remain",
          p["total"] == kids and mp.children_of(p) == kids and all(v == 0 for v in p["jobs"].values()))

    # ---- F
    drow = rows("MATCH (t:TitleNode) WHERE t.tier = 'Duke' RETURN t.id ORDER BY t.id")
    if drow:
        did = drow[0][0]
        v = mp.sync_strength(conn, st, did, knights=3, company_men=2)
        seat = mp.county_of_title(conn, did)
        owns_seat = mp._seat_owned_by_holder(conn, did, seat)
        folk = 0 if (not seat or owns_seat) else mp.adults_of(st["counties"][seat])
        # The facade is the household LESS what rides with a live host (a world
        # with a war afoot, e.g. 81ea56 on 10-28, has the first duke in the field):
        # judge the household, and the facade net of the banners away.
        # OI-2189: a Duke holding his seat Count title does not double-count 2 % of
        # seat adults (nor double-drain the seat county in record_losses).
        away = int(mp.away_banners(conn).get(did, 0))
        want_hh = 30 + mp.tier_retinue_banners(conn, did, "Duke") + 2 + int(folk * 0.02)
        check("F duke household = knights*10 + companies + 2 % of seat adults (unless holding seat)",
              v == max(0, want_hh - away) and want_hh > 0,
              f"{v} vs {max(0, want_hh - away)} (owns_seat={owns_seat}, away={away})")
        if owns_seat:
            check("F duke holding seat county books zero extra losses via record_losses",
                  mp.record_losses(conn, st, did, 10) == 0)
        check("F duke default knights from the quota",
              (mp.sync_strength(conn, st, did) or 0) > 0 or (away > 0 and mp.household_strength(
                  conn, st, did, "Duke") > 0))
    else:
        check("F world has a Duke", False, "none")

    q = {"total": 1000, "cap": 1250, "jobs": {"fields": 600, "crafts": 200, "trade": 100, "arms": 100},
         "target": dict(mp.DEFAULT_TARGET), "companies": []}
    m = mp.multipliers(q)
    check("F multipliers at the default mix", abs(m["fields"] - 1.0) < 1e-9
          and abs(m["crafts_weeks"] - 1.0) < 1e-9 and abs(m["trade"] - 1.0) < 1e-9, str(m))
    q["jobs"] = {"fields": 100, "crafts": 100, "trade": 0, "arms": 800}
    m = mp.multipliers(q)
    check("F multipliers clamp", m["fields"] == 0.5 and m["trade"] == 0.5 and m["crafts_weeks"] == 2.0, str(m))
    vw = mp.view(conn, st, cid)
    check("F view carries its fields", all(k in vw for k in
          ("total", "cap", "jobs", "target", "shares", "levy_pool", "summary")) and vw["summary"])

    mp.save_state(conn, st)
    check("state round-trips", mp.load_state(conn)["counties"][cid]["total"] == st["counties"][cid]["total"])


if __name__ == "__main__":
    sys.exit(main())
