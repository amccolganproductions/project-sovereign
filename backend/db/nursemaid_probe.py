"""nursemaid_probe — a castle with small children keeps a nursemaid.

The user's ask (2026-09-29): nobody tended a castle's small children. Now a
household with a living child under ages.NURSE_AGE converts ONE chambermaid
into its Nursemaid (TWO from four such children) — never a new soul — and
converts her back when the last child grows past it or dies
(household_generator.ensure_nursemaids: at the forge from
ensure_castle_household, in play once per crossed day from
lifecycle_engine.daily_pass). By day she follows her charge
(schedule_model "@nursery": the room the small child keeps, else the
family's day beside her); by night she sleeps in the Children's Chamber.
A babe in arms stays in her mother's chamber; the nurse does not follow.

Synthetic pools first (the pure oracle), then a real world COPY.

Run through the runner (it hands every probe a pristine copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe nursemaid_probe
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import schedule_model as sm  # noqa: E402
from db.ages import INFANT_AGE, NURSE_AGE  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def work_hours(cid, day_key):
    """Hours the nurse's own plan puts her after the children."""
    return [h for h in range(24)
            if sm.castle_activity("nursemaid", cid, day_key, h)[0] == "@nursery"]


def night_hour(day_key):
    return next(h for h in (23, 0, 1, 2, 3) if sm._abed(day_key, h))


try:
    from db import household_generator as hg

    # --- N1: the headcount rule -------------------------------------------
    check("N1 nurses_wanted: 0 children -> 0, 1-3 -> 1, 4+ -> 2",
          [hg.nurses_wanted(n) for n in (0, 1, 2, 3, 4, 6)] == [0, 1, 1, 1, 2, 2])
    check("N1b the catalog role exists, never minted (counts all zero)",
          hg.ROLE_CATALOG["nursemaid"]["counts"] == (0, 0, 0, 0, 0)
          and hg.role_key_of(["Resident", "Household", "Nursemaid"]) == "nursemaid")
    check("N1c a CASTLE_DAY row with a short activity label",
          sm.CASTLE_DAY["nursemaid"][2] == "@nursery"
          and len(sm.CASTLE_DAY["nursemaid"][3].split()) <= 4)
    from db.outfit_store import station_of
    check("N1d a nursemaid dresses as a servant (as the chambermaid does)",
          station_of(False, ["Resident", "Household", "Nursemaid"])
          == station_of(False, ["Resident", "Household", "Chambermaid"])
          == "servant")

    # --- N2: the pure oracle on synthetic pools ------------------------------
    DAY = "1066-04-20"
    D = dt.date(1066, 4, 20)
    TOD = ("tod", dt.date(1063, 1, 1), "kids")      # 3: a small child
    BIG = ("big", dt.date(1060, 6, 1), "kids")      # 5: follows the family
    BABE = ("babe", dt.date(1066, 1, 1), "mum")     # 0: a babe in arms
    POOLS = {"great_hall": ["gh1", "gh2"], "nursery": ["nurA", "nurB"],
             "library": ["lib"], "servant_dorm": ["dorm"], "solar": ["sol"],
             "__fort__": ["fort"]}
    NO_NURSERY = {k: v for k, v in POOLS.items() if k != "nursery"}
    CHAMBERS = ["ch1", "ch2", "ch3"]
    saved_n = dict(sm._NURSES["map"])
    saved_o = dict(sm._ROOM_OWNERS["map"])
    try:
        sm._NURSES["map"].update({
            "nurse0": {"rank": 0, "of": 2, "kids": (TOD, BIG, BABE)},
            "nurse1": {"rank": 1, "of": 2, "kids": (TOD, BIG, BABE)},
            "lonely": {"rank": 0, "of": 1, "kids": (BABE,)},
        })
        sm._ROOM_OWNERS["map"].update({"kids": frozenset({"tod", "big"})})
        hours = work_hours("nurse0", DAY)
        check("N2 the nurse has working hours after the children", bool(hours))

        def kid_room(kid, age, h, pools):
            return sm.castle_room_target(kid[0], None, h, DAY, pools, CHAMBERS,
                                         kid[2], age=age)

        def nurse_room(cid, h, pools, day=DAY, bed="dorm"):
            return sm.castle_room_target(cid, "nursemaid", h, day, pools,
                                         CHAMBERS, bed)
        check("N2b the small child is her first charge; the second nurse takes the next",
              sm._nurse_charge("nurse0", DAY)[0] == "tod"
              and sm._nurse_charge("nurse1", DAY)[0] == "big")
        check("N2c with a nursery she shares the toddler's room every working hour",
              all(nurse_room("nurse0", h, POOLS) == kid_room(TOD, 3, h, POOLS)
                  for h in hours))
        solo = [h for h in hours if sm._evening(h) not in sm.CASTLE_MEAL_HOURS]
        check("N2d ...and that room is the nursery outside meals",
              all(nurse_room("nurse0", h, POOLS) in POOLS["nursery"] for h in solo))
        check("N2e no nursery: the toddler's own (children's) chamber",
              all(nurse_room("nurse0", h, NO_NURSERY) == "kids" for h in solo))
        check("N2f a charge past NO_MEMORY_AGE: the nurse keeps the family's day beside her",
              all(nurse_room("nurse1", h, POOLS) == kid_room(BIG, 5, h, POOLS)
                  for h in hours))
        check("N2g only a babe in arms: she keeps to the chambers' round",
              all(nurse_room("lonely", h, POOLS) in CHAMBERS
                  for h in work_hours("lonely", DAY)))
        check("N2h ...never the mother's chamber where the babe lies",
              all(nurse_room(c, h, POOLS) != "mum"
                  for c in ("nurse0", "nurse1", "lonely") for h in range(24)))
        nh = night_hour(DAY)
        check("N2i by night she is in her own bed",
              nurse_room("nurse0", nh, POOLS, bed="kids") == "kids")
        check("N2j a day_key with no date: no charge, the chambers' round",
              all(nurse_room("nurse0", h, POOLS, day="probe-day") in CHAMBERS
                  for h in work_hours("nurse0", "probe-day")))
    finally:
        sm._NURSES["map"] = saved_n
        sm._ROOM_OWNERS["map"] = saved_o

    # --- N3: a real world copy ---------------------------------------------
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    from db import schema  # noqa: E402
    schema.ensure_migrations(conn)
    from db import drama_engine as de  # noqa: E402
    from db.memory_gen import _age_on  # noqa: E402
    from db.roster import fort_roster  # noqa: E402
    from db.placeholder_generator import insert_placeholder_char  # noqa: E402
    from db.castle_household_assign import assign_castle_rooms  # noqa: E402
    from db.generate_on_demand import (ensure_poi_structures,  # noqa: E402
                                       ensure_structure_interior)

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    today = hg._game_date(conn)
    if isinstance(today, dt.datetime):
        today = today.date()
    day_key = today.isoformat()

    def years_ago(y, days=0):
        return dt.date(today.year - y, today.month, min(today.day, 28)) \
            - dt.timedelta(days=days)

    minted = [0]

    def add_child(fort_id, dob, parents=(), name="Probe Child"):
        minted[0] += 1
        cid = f"ch_probe_nurse_{minted[0]:03d}"
        insert_placeholder_char(conn, cid, name, dob, "Female",
                                roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) "
                     "CREATE (c)-[:LOCATED_IN]->(f)", {"c": cid, "f": fort_id})
        for p in parents:
            conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                         "CREATE (k)-[:IS_CHILD_OF]->(p), (p)-[:IS_PARENT_OF]->(k)",
                         {"k": cid, "p": p})
        return cid

    def residents(fort_id):
        """[(cid, roles, dob)] of the living souls anchored at the fort or at
        anything it contains — two plain queries (no correlated EXISTS)."""
        out = {}
        for q in ("MATCH (c:Character)-[:LOCATED_IN]->(f:LocationNode {id: $f}) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles, c.dob",
                  "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
                  "<-[:CONTAINS]-(f:LocationNode {id: $f}) "
                  "WHERE coalesce(c.is_dead, false) = false "
                  "RETURN c.id, c.roles, c.dob"):
            for cid, roles, dob in rows(q, {"f": fort_id}):
                out[cid] = (cid, roles or [], dob)
        return [out[c] for c in sorted(out)]

    def staff(fort_id):
        return [(c, r) for c, r, _d in residents(fort_id)
                if "Nursemaid" in r or "Chambermaid" in r]

    def nurses_of(fort_id):
        return sorted(c for c, r in staff(fort_id) if "Nursemaid" in r)

    def maids_of(fort_id):
        return sorted(c for c, r in staff(fort_id) if "Chambermaid" in r)

    def build(fort_id):
        structs = ensure_poi_structures(conn, fort_id)
        for s in structs or []:
            sid = s.get("id") if isinstance(s, dict) else s
            ensure_structure_interior(conn, sid)
            assign_castle_rooms(conn, sid)

    def rooms_of(fort_id):
        out = {}
        for rid, name, blob in rows(
                "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                "RETURN r.id, r.name, r.blob ORDER BY r.id", {"f": fort_id}):
            out[rid] = (name, json.loads(blob) if blob else {})
        return out

    def bed_of(cid):
        r = rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                 "RETURN r.id ORDER BY r.id", {"c": cid})
        return r[0][0] if r else None

    def kids_under(fort_id):
        """[(cid, dob)] of the fort's living residents under NURSE_AGE."""
        rec = []
        for cid, _r, dob in residents(fort_id):
            a = _age_on(dob, today)
            if a is not None and 0 <= a < NURSE_AGE:
                rec.append((cid, dob))
        return rec

    census = hg._nurse_census(conn, today)
    with_kids = sorted((fid for fid, r in census.items()
                        if r["kids"] and not r["maids"] and not r["nurses"]),
                       key=lambda f: (-census[f]["kids"], f))
    all_forts = [r[0] for r in rows(
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
        "RETURN f.id ORDER BY f.id")]
    no_kids = [f for f in all_forts
               if not (census.get(f) or {}).get("kids")]
    check("N3 substrate: two unstaffed forts with children, one with none",
          len(with_kids) >= 2 and bool(no_kids),
          f"with_kids={len(with_kids)} no_kids={len(no_kids)}")
    if len(with_kids) < 2 or not no_kids:
        raise SystemExit("wrong world")
    A, B, C = with_kids[0], with_kids[1], no_kids[0]
    print(f"  [world] today={day_key} A={A} ({census[A]['kids']} kids) "
          f"B={B} ({census[B]['kids']} kids) C={C}")

    # --- N4: the forge, two nurses -----------------------------------------
    # A: toddlers of the lord's line until four children are under NURSE_AGE,
    # at least one a small child who will own the Children's Chamber.
    kin = [k for k, dob in kids_under(A) if _age_on(dob, today) >= INFANT_AGE]
    parents = [r[0] for r in rows(
        "MATCH (k:Character {id: $k})-[:IS_CHILD_OF]->(p:Character) "
        "RETURN p.id ORDER BY p.id", {"k": kin[0]})] if kin else []
    add_child(A, years_ago(3), parents, "Probe Toddler")
    while len(kids_under(A)) < 4:
        add_child(A, years_ago(4), parents, "Probe Sister")
    n_kids_a = len(kids_under(A))
    hg.ensure_castle_household(conn, A)
    tier_a = hg.castle_tier(conn, A)
    nurses_a = nurses_of(A)
    check(f"N4 forge: {n_kids_a} children under {NURSE_AGE} -> two nursemaids",
          len(nurses_a) == 2, str(nurses_a))
    check("N4b ...converted, not minted: maids + nurses == the chambermaid quota",
          len(nurses_a) + len(maids_of(A))
          == hg.ROLE_CATALOG["chambermaid"]["counts"][tier_a - 1],
          f"{len(nurses_a)}+{len(maids_of(A))} tier {tier_a}")
    check("N4c a re-staff mints nobody (the nurse fills a maid's place)",
          hg.ensure_castle_household(conn, A) == 0)
    check("N4d idempotent: a second pass converts nobody",
          hg.ensure_nursemaids(conn, A) == 0 and nurses_of(A) == nurses_a)
    want_pick = sorted(nurses_a + maids_of(A),
                       key=lambda c: hg._nurse_rank(A, c))[:2]
    check("N4e the pick is the stable crc32 rank (no rng draw)",
          sorted(want_pick) == nurses_a)

    infants_a = [k for k, dob in kids_under(A) if _age_on(dob, today) < INFANT_AGE]
    build(A)
    rooms_a = rooms_of(A)
    kids_room = [rid for rid, (nm, _b) in rooms_a.items()
                 if nm == hg.CHILDREN_CHAMBER]
    check("N4f the castle has its Children's Chamber", len(kids_room) == 1,
          str([nm for nm, _b in rooms_a.values()]))
    KR = kids_room[0] if kids_room else None
    check("N4g both nurses SLEEP in the Children's Chamber",
          all(bed_of(c) == KR for c in nurses_a),
          str([bed_of(c) for c in nurses_a]))
    check("N4h ...and own it in the plan (owner_cids)",
          KR and set(nurses_a) <= set(rooms_a[KR][1].get("owner_cids") or []))
    infant_beds = {k: bed_of(k) for k in infants_a}
    check("N4i a babe in arms is never bedded in the Children's Chamber by the nurse",
          all(b != KR for b in infant_beds.values()) or not infants_a,
          str(infant_beds))

    # --- N5: by day she is with the children (the live pass's own call) ----
    by_role, chambers = sm.build_castle_pools(conn, A)
    roster = {r["id"]: r for r in fort_roster(conn, A, with_beds=True,
                                              exclude_player=True)}
    dobs = dict(rows("MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.dob",
                     {"ids": sorted(roster)}))

    def live(cid, h, day=day_key, when=today):
        """tick_engine._castle_pass's own call, minus the room cap."""
        return sm.castle_room_target(
            cid, hg.role_key_of(roster[cid]["roles"]), h, day, by_role,
            chambers, roster[cid]["bed"], age=_age_on(dobs.get(cid), when))

    shared, total, in_kr = [], 0, 0
    for n in nurses_a:
        charge = sm._nurse_charge(n, day_key)
        if not charge:
            shared.append((n, "no charge"))
            continue
        for h in work_hours(n, day_key):
            total += 1
            if live(n, h) != live(charge[0], h):
                shared.append((n, h, live(n, h), live(charge[0], h)))
    for h in work_hours(nurses_a[0], day_key):
        if sm._evening(h) not in sm.CASTLE_MEAL_HOURS:
            r = live(nurses_a[0], h)
            in_kr += r == KR or r in (by_role.get("nursery") or [])
    check("N5 each nurse shares her charge's room every working hour",
          total > 0 and not shared, str(shared[:4]))
    check("N5b the first nurse minds the small child where she keeps (nursery / Children's Chamber)",
          in_kr > 0, f"in_kr={in_kr}")
    for k in infants_a:
        mum_bed = infant_beds.get(k)
        check(f"N5c the nurses never follow the babe {k} to her mother's chamber",
              not mum_bed or mum_bed == KR
              or all(live(n, h) != mum_bed for n in nurses_a
                     for h in work_hours(n, day_key)))
    nh = night_hour(day_key)
    check("N5d by night the nurses are in the Children's Chamber",
          all(live(n, nh) == KR for n in nurses_a),
          str([live(n, nh) for n in nurses_a]))

    # --- N6: the drama engine's past-hour reconstruction agrees ------------
    d_roster = de._load_roster(conn, A)
    beat_day = today - dt.timedelta(days=1)
    beat_key = beat_day.isoformat()
    sm._NURSES["map"].clear()  # another process: the map comes from the pools
    d_by_role, d_chambers = sm.build_castle_pools(conn, A)
    disagree, compared = [], 0
    kid_ids = {k for k, _d in kids_under(A)}
    for m in d_roster:
        if m["cid"] not in set(nurses_a) | kid_ids:
            continue
        for h in range(24):
            compared += 1
            d_room = sm.castle_room_target(
                m["cid"], m["role_key"], h, beat_key, d_by_role, d_chambers,
                m["bed"], overrides={}, age=_age_on(m.get("dob"), beat_day))
            if d_room != live(m["cid"], h, beat_key, beat_day):
                disagree.append((m["name"], h))
    check("N6 the drama reconstruction places the nurses (and a charge) where the live pass did",
          compared > 24 and not disagree, str(disagree[:6]))

    # --- N7: in play — the children grow past it, then are young again -----
    under = kids_under(A)
    for k, _dob in under:
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                     {"c": k, "d": years_ago(NURSE_AGE + 1)})
    made = hg.ensure_nursemaids(conn)  # the lifecycle day's call
    rooms_a = rooms_of(A)
    dorm = [rid for rid, (nm, b) in rooms_a.items()
            if b.get("room_role") == "servant_dorm"]
    check("N7 in play: the last child ages out -> both nurses are chambermaids again",
          made >= 2 and not nurses_of(A)
          and set(nurses_a) <= set(maids_of(A)), f"made={made}")
    check("N7b ...back in a maids' dormitory, out of the Children's Chamber",
          all(bed_of(c) in dorm for c in nurses_a)
          and not set(nurses_a) & set(rooms_a[KR][1].get("owner_cids") or []),
          str([bed_of(c) for c in nurses_a]))
    for k, dob in under:
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                     {"c": k, "d": dob})
    hg.ensure_nursemaids(conn)
    check("N7c young again: the SAME two are nurses again, back in the Children's Chamber",
          nurses_of(A) == nurses_a and all(bed_of(c) == KR for c in nurses_a))
    for (sid,) in rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                       "(s:LocationNode) WHERE s.type = 'Structure' "
                       "RETURN s.id ORDER BY s.id", {"f": A}):
        assign_castle_rooms(conn, sid)  # the heal every building serve runs
    check("N7d an assign pass on the next serve keeps her bed (owner_cids agree)",
          all(bed_of(c) == KR for c in nurses_a))

    # --- N8: the forge, one nurse; then no chambermaid to spare ------------
    hg.ensure_castle_household(conn, B)
    check(f"N8 forge: {census[B]['kids']} children -> "
          f"{hg.nurses_wanted(census[B]['kids'])} nursemaid(s)",
          len(nurses_of(B)) == hg.nurses_wanted(census[B]['kids']))
    for cid, roles in staff(B):
        if "Chambermaid" in roles:
            conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                         {"c": cid, "r": ["Resident", "Household", "Laundress"]})
    while len(kids_under(B)) < 4:
        add_child(B, years_ago(2, days=30), (), "Probe Foundling")
    n_chars = rows("MATCH (c:Character) RETURN count(c)")[0][0]
    hg.ensure_nursemaids(conn, B)
    blob_b = json.loads(rows("MATCH (f:LocationNode {id: $f}) RETURN f.blob",
                             {"f": B})[0][0] or "{}")
    check("N8b no chambermaid to convert: no second nurse, nobody minted",
          len(nurses_of(B)) == 1
          and rows("MATCH (c:Character) RETURN count(c)")[0][0] == n_chars)
    check("N8c ...and the want is recorded on the fort",
          blob_b.get("nursemaid_short") == 1, str(blob_b.get("nursemaid_short")))

    # --- N9: a house with no child; then a birth, then a death -------------
    hg.ensure_castle_household(conn, C)
    # 2026-12-07 (commit c53de4bf): _maybe_servant_family hashes random uuid4 host_cids and
    # ~30% of runs mints a servant's child (< NURSE_AGE) on C during forge. Assert the pass
    # matches the forged child count, then clear any servant-minted < NURSE_AGE children so
    # N9..N9f test the guaranteed 0-child -> birth -> death lifecycle deterministically.
    _forged_kids_c = kids_under(C)
    if _forged_kids_c:
        check("N9 forge: servant children under NURSE_AGE get matching nursemaids",
              len(nurses_of(C)) == min(len(nurses_of(C)) + len(maids_of(C)),
                                       hg.nurses_wanted(len(_forged_kids_c))),
              f"kids={len(_forged_kids_c)} nurses={len(nurses_of(C))}")
        for _kcid, _kdob in _forged_kids_c:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": _kcid})
        hg.ensure_nursemaids(conn, C)
    check("N9 forge: no child under NURSE_AGE -> no nursemaid",
          nurses_of(C) == [] and len(maids_of(C)) > 0)
    build(C)
    babe = add_child(C, today - dt.timedelta(days=20), (), "Probe Babe")
    rooms_c = rooms_of(C)
    kr_c = next((rid for rid, (nm, _b) in rooms_c.items()
                 if nm == hg.CHILDREN_CHAMBER), None)
    babe_bed = bed_of(babe)
    hg.ensure_nursemaids(conn)
    got = nurses_of(C)
    check("N9b in play: a birth brings the house its nursemaid", len(got) == 1)
    check("N9c her bed: the Children's Chamber if the house has one, else her cot",
          got and ((bed_of(got[0]) == kr_c) if kr_c
                   else bed_of(got[0]) is not None), f"kr={kr_c}")
    check("N9d the babe's own bed is untouched by the pass",
          bed_of(babe) == babe_bed)
    by_c, ch_c = sm.build_castle_pools(conn, C)
    day_rooms = {sm.castle_room_target(got[0], "nursemaid", h, day_key, by_c,
                                       ch_c, bed_of(got[0]))
                 for h in work_hours(got[0], day_key)
                 if sm._evening(h) not in sm.CASTLE_MEAL_HOURS} if got else set()
    check("N9e only a babe in arms to mind: by day she keeps the chambers' round",
          got and day_rooms and day_rooms <= set(ch_c), str(day_rooms))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": babe})
    hg.ensure_nursemaids(conn)
    check("N9f the child dies: she is a chambermaid again",
          nurses_of(C) == [] and got and got[0] in maids_of(C))

    # --- N10: the joins -----------------------------------------------------
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "lifecycle_engine.py"), encoding="utf-8") as fh:
        check("N10 the lifecycle day runs the nursemaid pass",
              "ensure_nursemaids(conn, today=" in fh.read())
    check("N10b a nurse's vacancy is refilled as a chambermaid, never a nurse",
          "role_key = \"chambermaid\"" in open(
              os.path.join(here, "household_generator.py"), encoding="utf-8").read())
    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
except Exception as exc:  # sign the failing path (run_probes reads the line)
    import traceback
    traceback.print_exc()
    check("nursemaid_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
