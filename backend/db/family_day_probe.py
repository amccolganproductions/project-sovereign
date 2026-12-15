"""wg-tweaks T3 — the family's afternoon and the small children's day.

Playtest 2026-09-29: at 14:00 nearly the whole household, a two-year-old
included, stood in the council hall — family_hour sent every soul with no
role there for 12-17. Now family_hour answers the great hall (a real room
role for its pool-less callers), castle_room_target spreads each family soul
over the day rooms the fort has (a page with its OWNER), and a small child
(INFANT_AGE <= age < NO_MEMORY_AGE) keeps to the nursery, or her own room.

Synthetic pools first (pure oracle), then a real world COPY.

Run through the runner (it hands every probe a pristine copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe family_day_probe
"""
import datetime as dt
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

from db import schedule_model as sm  # noqa: E402
from db.ages import INFANT_AGE, NO_MEMORY_AGE  # noqa: E402
from db.castle_tier import ROOM_ROLES  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


DAY = "1066-04-20"
AFTERNOON = range(12, 17)

try:
    # --- F1: family_hour's own answer is a real room, never council/solar ---
    for h in AFTERNOON:
        role, act = sm.family_hour(h, DAY)
        check(f"F1 family_hour({h}) is a real room role ({role!r}, {act!r})",
              role in ROOM_ROLES and role not in ("council", "solar"))
    check("F1b family_hour without a day_key answers the same afternoon",
          sm.family_hour(13) == sm.family_hour(13, DAY))

    # --- F2: the spread, on synthetic pools ---------------------------------
    POOLS = {"great_hall": ["gh1", "gh2"], "council": ["cn"],
             "library": ["lib"], "long_gallery": ["lg"], "solar": ["sol"],
             "family_chamber": ["sol", "kids"], "servant_dorm": ["dorm"],
             "__fort__": ["fort"]}
    DAY_ROOMS = {"gh1", "gh2", "lib", "lg"}
    fam = [f"fam{i:02d}" for i in range(40)]
    placed = {}
    for cid in fam:
        placed[cid] = [sm.castle_room_target(cid, None, h, DAY, POOLS, [],
                                             "sol") for h in AFTERNOON]
    every = [r for rs in placed.values() for r in rs]
    check("F2 no family soul lands in the council hall 12-17",
          "cn" not in every, str(sorted(set(every))))
    check("F2b ...nor the solar", "sol" not in every)
    check("F2c every afternoon room is a day room this fort has",
          set(every) <= DAY_ROOMS, str(sorted(set(every))))
    check("F2d the spread uses the leisure rooms too (>1 room kind)",
          {"lib", "lg"} & set(every) and {"gh1", "gh2"} & set(every),
          str(sorted(set(every))))
    check("F2e a soul keeps one room the whole afternoon",
          all(len(set(rs)) == 1 for rs in placed.values()))
    again = {cid: [sm.castle_room_target(cid, None, h, DAY, POOLS, [], "sol")
                   for h in AFTERNOON] for cid in fam}
    check("F2f deterministic (the drama oracle deals the same rooms)",
          again == placed)
    bare = {"great_hall": ["gh1"], "council": ["cn"]}
    bare_rooms = {sm.castle_room_target(cid, None, 14, DAY, bare, [], None)
                  for cid in fam}
    check("F2g a fort with no leisure rooms keeps the family in the hall",
          bare_rooms == {"gh1"}, str(bare_rooms))
    # F2j (bf1031): a keep whose ONLY leisure room is a study (the tower keep)
    # must not herd the family into that closet; the study is capped at 2.
    tower = {"great_hall": ["gh1"], "council": ["cn"], "study": ["stu"],
             "solar": ["sol"]}
    tower_rooms = {sm.castle_room_target(cid, None, 14, DAY, tower, [], "sol")
                   for cid in fam}
    check("F2j a study-only keep keeps the family out of the study",
          tower_rooms == {"gh1"}, str(tower_rooms))
    import tick_engine as _te
    check("F2k the study is capped at 2 in ROLE_CAP, existing caps intact",
          _te.ROLE_CAP.get("study") == 2
          and _te.ROLE_CAP.get("long_gallery") == 8
          and _te.ROLE_CAP.get("antechamber") == 6, str(_te.ROLE_CAP))
    check("F2h mornings and meals are untouched (10:00 and 9:00 in the hall)",
          all(sm.castle_room_target(c, None, h, DAY, POOLS, [], "sol")
              in ("gh1", "gh2") for c in fam for h in (9, 10)))
    check("F2i the advisor still keeps the council hall",
          sm.castle_room_target("adv1", "advisor", 14, DAY, POOLS, [], None)
          == "cn")

    # --- F3: a page / handmaid shares its OWNER's afternoon room ------------
    saved_serves = dict(sm._SERVES["map"])
    try:
        sm._SERVES["map"] = {f"pg{i:02d}": fam[i] for i in range(20)}
        same = True
        for i in range(20):
            for role in ("page", "handmaid"):
                for h in AFTERNOON:
                    if sm.castle_room_target(f"pg{i:02d}", role, h, DAY,
                                             POOLS, [], "dorm") \
                            != placed[fam[i]][h - 12]:
                        same = False
        check("F3 a page/handmaid stands in its owner's afternoon room", same)
        lw = {sm.castle_room_target(f"lw{i}", "lady_in_waiting", 14, DAY,
                                    POOLS, [], "dorm") for i in range(30)}
        check("F3b a lady-in-waiting's afternoon is a family day room",
              lw <= DAY_ROOMS and "cn" not in lw, str(lw))
    finally:
        sm._SERVES["map"] = saved_serves

    # --- F4: small children -------------------------------------------------
    kid_pools = dict(POOLS, nursery=["nur"])
    toddler_ages = range(INFANT_AGE, NO_MEMORY_AGE)
    waking = [h for h in (8, 9, 12, 14, 16, 18, 19)
              if not sm._abed(DAY, h) and sm._evening(h) not in sm.CASTLE_MEAL_HOURS]
    check("F4 a 2-4 year old keeps to the nursery through her waking hours",
          all(sm.castle_room_target("tod", None, h, DAY, kid_pools, [], "sol",
                                    age=a) == "nur"
              for a in toddler_ages for h in waking), str(waking))
    check("F4b ...dines with the family at the meal hours",
          all(sm.castle_room_target("tod", None, h, DAY, kid_pools, [], "sol",
                                    age=3) in ("gh1", "gh2")
              for h in (10, 17)))
    check("F4c ...and sleeps in her own bed",
          sm.castle_room_target("tod", None, 23, DAY, kid_pools, [], "kids",
                                age=3) == "kids")
    saved_owners = dict(sm._ROOM_OWNERS["map"])
    try:
        sm._ROOM_OWNERS["map"].update({"kids": frozenset({"tod", "sib"}),
                                       "sol": frozenset({"lord", "tod"}),
                                       "mum": frozenset({"lady"})})
        check("F4d no nursery: her own (children's) chamber",
              sm.castle_room_target("tod", None, 14, DAY, POOLS, [], "kids",
                                    age=3) == "kids")
        r_sol = sm.castle_room_target("tod", None, 14, DAY, POOLS, [], "sol",
                                      age=3)
        check("F4e ...never the lord's bedchamber, even as an owner",
              r_sol != "sol" and r_sol in DAY_ROOMS, str(r_sol))
        r_mum = sm.castle_room_target("tod", None, 14, DAY, POOLS, [], "mum",
                                      age=3)
        check("F4f ...nor her mother's chamber where her cradle stood",
              r_mum != "mum" and r_mum in DAY_ROOMS, str(r_mum))
    finally:
        sm._ROOM_OWNERS["map"] = saved_owners
    base = sm.castle_room_target("tod", None, 14, DAY, kid_pools, [], "sol")
    check("F4g an infant is untouched by the nursery rule (age 1 == no age)",
          sm.castle_room_target("tod", None, 14, DAY, kid_pools, [], "sol",
                                age=INFANT_AGE - 1) == base)
    check("F4h a child of NO_MEMORY_AGE follows the family day",
          sm.castle_room_target("tod", None, 14, DAY, kid_pools, [], "sol",
                                age=NO_MEMORY_AGE) == base)
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "..", "tick_engine.py"), encoding="utf-8") as fh:
        tick_src = fh.read()
    check("F4i infants stay in the castle pass's skip set",
          "skip = in_parley | away | searching | infants" in tick_src)
    check("F4j the live pass hands the oracle each soul's age",
          "age=ages_on_day.get(cid)" in tick_src)
    with open(os.path.join(here, "drama_engine.py"), encoding="utf-8") as fh:
        check("F4k the drama reconstruction hands the oracle the same age",
              "age=_age_on(m.get(\"dob\"), beat_date)" in fh.read())

    # --- F5: a real world copy ----------------------------------------------
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)
    from db import schema  # noqa: E402
    schema.ensure_migrations(conn)
    from db import drama_engine as de  # noqa: E402
    from db.memory_gen import _age_on  # noqa: E402

    res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
    g_date = res.get_next()[0] if res.has_next() else dt.date(1066, 4, 20)
    if isinstance(g_date, dt.datetime):
        g_date = g_date.date()
    day_key = g_date.isoformat()
    forts = []
    res = conn.execute("MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                       "RETURN f.id ORDER BY f.id")
    while res.has_next():
        forts.append(res.get_next()[0])
    checked, in_council, pairs_bad, pairs = 0, [], [], 0
    kids_seen, kids_bad = 0, []
    in_study = []
    for fid in forts:
        by_role, chambers = sm.build_castle_pools(conn, fid)
        council = set(by_role.get("council") or [])
        roster = de._load_roster(conn, fid)
        where = {}
        for m in roster:
            age = _age_on(m.get("dob"), g_date)
            if age is not None and age < INFANT_AGE:
                continue  # the castle pass skips a babe in arms
            fam_like = (m["role_key"] is None
                        or (sm.CASTLE_DAY.get(m["role_key"]) or (0, 0, ""))[2]
                        == "@family")
            for h in AFTERNOON:
                r = sm.castle_room_target(m["cid"], m["role_key"], h, day_key,
                                          by_role, chambers, m["bed"], age=age)
                where[(m["cid"], h)] = r
                if fam_like:
                    checked += 1
                    if r in council:
                        in_council.append((m["name"], h))
                    if r in set(by_role.get("study") or []):
                        in_study.append((m["name"], h))
            if age is not None and INFANT_AGE <= age < NO_MEMORY_AGE:
                kids_seen += 1
                r = where[(m["cid"], 14)]
                ok = (r in (by_role.get("nursery") or [])
                      or (r == m["bed"]
                          and r not in (by_role.get("solar") or [])))
                if by_role.get("nursery") and not ok:
                    kids_bad.append((m["name"], age, r))
        family_cids = {m["cid"] for m in roster if m["role_key"] is None}
        for m in roster:
            owner = sm._SERVES["map"].get(m["cid"])
            if m["role_key"] in ("page", "handmaid") and owner \
                    and owner in family_cids and (owner, 14) in where \
                    and (sm.CASTLE_DAY.get(m["role_key"]))[2] == "@family":
                pairs += 1
                if where[(m["cid"], 14)] != where[(owner, 14)]:
                    pairs_bad.append(m["name"])
    print(f"  [world] forts={len(forts)} family-hour placements={checked} "
          f"page pairs={pairs} small children={kids_seen}")
    check("F5 on the world copy some family-hour souls were placed",
          checked > 0, "no forts / no family")
    check("F5b no family-hour soul stands in the council hall 12-17",
          not in_council, str(in_council[:6]))
    check("F5b2 no family-hour soul stands in a study 12-17 (bf1031)",
          not in_study, str(in_study[:6]))
    check("F5c every page/handmaid stands with its owner at 14:00",
          not pairs_bad, str(pairs_bad[:6]))
    check("F5d every small child in a fort with a nursery is in it at 14:00",
          not kids_bad, str(kids_bad[:6]))
    conn.close()
    db.close()
except Exception as exc:  # sign the failing path (run_probes reads the line)
    import traceback
    traceback.print_exc()
    check("family_day_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
