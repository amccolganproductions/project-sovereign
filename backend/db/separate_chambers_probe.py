"""separate_chambers_probe — the lord sleeps alone; each wife and each concubine
keeps a chamber of her own.

The user's decision (2026-10-06): a lord's wife and his concubines must not
sleep in the lord's bedchamber (Count Bohemond's wife, her handmaid and his
concubine all bedded in "Bohemond's Solar"). household_manifest now emits, for
EVERY lord it serves:

  * the Lord's Bedchamber: the lord alone, in the Lord's Bed (it still takes two
    — a wife or concubine visits, nobody owns the second place);
  * each WIFE (the consort AND any second wife, noble or not): her own
    canopy_chamber on the family floor, her own dependants (children of hers
    who are not the lord's) on trundle beds;
  * each CONCUBINE: her own canopy_chamber, never paired with anyone.

A world COPY (run through the runner, which hands every probe a pristine one):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe separate_chambers_probe

Checks, in the order they are made:
  S1  the manifest: the lord's chamber owns the lord alone; the consort, a noble
      second wife and a concubine each own a DISTINCT canopy_chamber (never
      lodging_chamber, which the budget pairs two to a room); the second wife's
      step-child lies on her trundle; every requirement carries beds >= owners;
      nobody is owned twice; a babe in arms owns no bed and is cradled in her
      MOTHER's chamber.
  S2  the plan: castle_plan.validate_plan passes (one failure would throw the
      whole castle back to the minimal synthetic keep), and every woman is an
      owner of a distinct room that is not the lord's.
  S3  the beds: after the castle is built and assigned, no wife or concubine
      SLEEPS_AT the lord's room; each sleeps in her own.
  S4  the attendants: after valet_engine.ensure_pallets a lady's handmaid
      sleeps in HER lady's room, not the lord's.
"""
import datetime as dt
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


try:
    _wd = os.environ.get("SOVEREIGN_WORLD_DIR")
    DB_PATH = (os.path.join(_wd, "world.kuzu") if _wd
               else os.path.join(os.path.dirname(__file__), "kuzu_data"))
    db = kuzu.Database(DB_PATH)
    conn = kuzu.Connection(db)

    from db import household_generator as hg  # noqa: E402
    from db import schema, sleep_assign  # noqa: E402
    from db import religion_mechanics as rm  # noqa: E402
    from db import valet_engine as ve  # noqa: E402
    from db.castle_plan import build_castle_plan, validate_plan  # noqa: E402
    from db.castle_household_assign import assign_castle_rooms  # noqa: E402
    from db.generate_on_demand import (ensure_poi_structures,  # noqa: E402
                                       ensure_structure_interior)
    from db.placeholder_generator import insert_placeholder_char  # noqa: E402

    schema.ensure_migrations(conn)
    rm.ensure_schema(conn)   # CONCUBINE_OF is a lazy table

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    today = hg._game_date(conn)
    if isinstance(today, dt.datetime):
        today = today.date()

    def years_ago(y, days=0):
        return dt.date(today.year - y, today.month, min(today.day, 28)) \
            - dt.timedelta(days=days)

    def room_count(fort_id):
        return rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                    "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
                    "RETURN count(r)", {"f": fort_id})[0][0]

    # --- the fort: a lord who is under his own roof, a castle not yet built ---
    fort = lord = None
    all_forts = [r[0] for r in rows(
        "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
        "RETURN f.id ORDER BY f.id")]
    for fid in all_forts:
        try:
            man = hg.household_manifest(conn, fid)
        except Exception:
            continue
        if (man.get("lord") and int(man["tier"]) >= 2 and room_count(fid) == 0
                and any(m["cid"] == man["lord"] for m in hg._residents(conn, fid))):
            fort, lord = fid, man["lord"]
            break
    check("S0 substrate: an unbuilt castle whose lord lives in it", bool(fort),
          f"{len(all_forts)} forts")
    if not fort:
        raise SystemExit("wrong world")
    hg.ensure_castle_household(conn, fort)
    print(f"  [world] fort={fort} lord={lord} today={today}")

    # --- the fixture: a consort, a noble second wife, a concubine, a step-child
    # and a lord's babe by the second wife -----------------------------------
    n_minted = [0]

    def mint(name, gender, age_years, roles, noble=False, days=0):
        n_minted[0] += 1
        cid = f"ch_probe_sep_{n_minted[0]:03d}"
        insert_placeholder_char(conn, cid, name, years_ago(age_years, days),
                                gender, is_noble=noble, roles=roles)
        conn.execute("MATCH (c:Character {id: $c}), (f:LocationNode {id: $f}) "
                     "CREATE (c)-[:LOCATED_IN]->(f)", {"c": cid, "f": fort})
        return cid

    def marry(a, b):
        conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                     "CREATE (x)-[:MARRIED_TO]->(y), (y)-[:MARRIED_TO]->(x)",
                     {"a": a, "b": b})

    def kin(child, *parents):
        for p in parents:
            conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                         "CREATE (k)-[:IS_CHILD_OF]->(p), (p)-[:IS_PARENT_OF]->(k)",
                         {"k": child, "p": p})

    if not rows("MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
                "RETURN b.id", {"id": lord}):
        first_wife = mint("Probe First Wife", "Female", 27, ["Resident"], noble=True)
        marry(lord, first_wife)
    wife2 = mint("Probe Second Wife", "Female", 24, ["Resident"], noble=True)
    marry(lord, wife2)
    step = mint("Probe Stepson", "Male", 9, ["Resident"])
    kin(step, wife2)
    babe = mint("Probe Babe", "Female", 0, ["Resident"], days=60)
    kin(babe, lord, wife2)
    concubine = mint("Probe Concubine", "Female", 22, ["Resident", "Concubine"])
    conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                 "CREATE (k)-[:CONCUBINE_OF]->(p)", {"k": concubine, "p": lord})

    spouses = [r[0] for r in rows(
        "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
        "RETURN DISTINCT b.id ORDER BY b.id", {"id": lord})]
    consort = spouses[0]
    women = spouses + [concubine]
    print(f"  [fixture] consort={consort} wives={spouses} concubine={concubine} "
          f"step={step} babe={babe}")

    # --- S1: the manifest ----------------------------------------------------
    man = hg.household_manifest(conn, fort)
    reqs = man["requirements"]
    lord_reqs = [r for r in reqs if r.get("label") == "Lord's Bedchamber"]
    check("S1 exactly one Lord's Bedchamber", len(lord_reqs) == 1, str(len(lord_reqs)))
    lreq = lord_reqs[0] if lord_reqs else {"owners": [], "beds": []}
    check("S1a the Lord's Bedchamber owns the lord ALONE",
          list(lreq["owners"]) == [lord], str(lreq["owners"]))
    check("S1b ...in the Lord's Bed (it still takes two)",
          [tuple(b) for b in lreq["beds"]] == [("Lord's Bed", 1)],
          str(lreq["beds"]))

    def chamber_of(cid):
        got = [r for r in reqs if cid in r["owners"]]
        return got[0] if len(got) == 1 else None

    for label, cid in (("consort", consort), ("second wife", wife2),
                       ("concubine", concubine)):
        req = chamber_of(cid)
        check(f"S1c the {label} owns exactly one requirement", req is not None)
        if req is None:
            continue
        check(f"S1d the {label}'s chamber is a canopy_chamber on the family floor, "
              "never a lodging",
              req["kind"] == "canopy_chamber" and req["z"] == "top"
              and req is not lreq, req["kind"])
        check(f"S1e the {label} owns it first and shares it with no other woman",
              req["owners"][0] == cid
              and not (set(req["owners"][1:]) & set(women)), str(req["owners"]))
    cc = chamber_of(concubine)
    check("S1f the concubine's chamber is hers ALONE (never paired)",
          cc is not None and list(cc["owners"]) == [concubine],
          str(cc and cc["owners"]))
    check("S1g the three women are in three DISTINCT chambers",
          len({id(chamber_of(c)) for c in (consort, wife2, concubine)}) == 3)
    wc = chamber_of(wife2)
    check("S1h the second wife's step-child lies on a trundle in HER chamber",
          wc is not None and list(wc["owners"]) == [wife2, step]
          and ("Trundle Bed", 1) in [tuple(b) for b in wc["beds"]],
          str(wc))

    def capacity(req):
        return sum(sleep_assign.BED_CAPACITY.get(a, 1) * int(n)
                   for a, n in req["beds"])
    short = [r["label"] or r["kind"] for r in reqs
             if r["kind"] != "guest_chamber" and len(r["owners"]) > capacity(r)]
    check("S1i every requirement carries beds >= owners (validate_plan's law)",
          not short, str(short))
    seen, twice = set(), set()
    for r in reqs:
        for c in r["owners"]:
            (twice if c in seen else seen).add(c)
    check("S1j nobody is owned by two requirements", not twice, str(twice))
    check("S1k the babe in arms owns no bed",
          babe not in seen and babe not in {c for p in man["pallets"]
                                            for c in p["owners"]})
    mothers = sorted(p for p in (lord, wife2) if rows(
        "MATCH (c:Character {id: $c}) WHERE c.gender = 'Female' RETURN c.id",
        {"c": p}))
    mreq = chamber_of(mothers[0]) if mothers else None
    check("S1l ...and is cradled in her MOTHER's chamber",
          mreq is not None and int(mreq.get("cradles", 0)) == 1
          and sum(int(r.get("cradles", 0)) for r in reqs) >= 1,
          str(mreq))

    # --- S2: the plan ---------------------------------------------------------
    plan = build_castle_plan(conn, fort)
    issues = validate_plan(plan)
    check("S2 validate_plan passes (no fall back to the minimal keep)",
          not issues, str(issues[:3]))
    owners_of = {}
    for r in plan["rooms"]:
        for c in r.get("owner_cids") or []:
            owners_of.setdefault(c, []).append(r["key"])
    check("S2a every woman is an owner in the PLAN (the fallback has no owners)",
          all(owners_of.get(c) for c in women + [lord]),
          str([c for c in women + [lord] if not owners_of.get(c)]))
    lord_room = (owners_of.get(lord) or [None])[0]
    wrooms = {c: (owners_of.get(c) or [None])[0] for c in women}
    check("S2b the three women's rooms are three distinct rooms, none the lord's",
          len(set(wrooms[c] for c in (consort, wife2, concubine))) == 3
          and lord_room not in wrooms.values(), f"{lord_room} {wrooms}")
    lroom = next((r for r in plan["rooms"] if r["key"] == lord_room), {})
    check("S2c the lord's room in the plan owns the lord alone",
          list(lroom.get("owner_cids") or []) == [lord],
          str(lroom.get("owner_cids")))
    croom = next((r for r in plan["rooms"] if r["key"] == wrooms[concubine]), {})
    check("S2d the concubine's room owns her alone",
          list(croom.get("owner_cids") or []) == [concubine],
          str(croom.get("owner_cids")))

    # --- S2e-g: THE SLEEPERS FIT's owner law on this very castle -------------
    # (review 2026-10-18: a children's chamber or a step-child's trundle that
    # had no floor spilled into the solar's free place in the Lord's Bed.)
    # The same solve with the fit stubbed out, then fitted: no private chamber
    # gains anyone, none loses its master. Then the same castle with every
    # private chamber crowded past its floor (test_castle_plan.crowded).
    import copy as _copy
    from db import castle_plan as _cp
    from db.castle_placement_audit import owner_law
    from db.test_castle_plan import crowded
    try:
        from db import religion as _religion
        _faith = _religion.fort_faith(conn, fort)
    except Exception:
        _faith = None
    _real_fit = _cp.fit_sleepers
    _cp.fit_sleepers = lambda plan, log=None: []
    try:
        pre = _cp.solve_plan(fort, man, _cp._owner_names(conn, man), faith_id=_faith)
    finally:
        _cp.fit_sleepers = _real_fit
    post = _copy.deepcopy(pre)
    _cp.fit_sleepers(post)
    law, law_ex = owner_law(pre, post)
    check("S2e THE SLEEPERS FIT gives no private chamber a stranger, empties none of its master",
          law["private"] > 0 and not law["gained"] and not law["lost_owner"],
          f"{dict(law)} {law_ex}")
    check("S2f ...and is the very plan build_castle_plan cached (owners room by room)",
          {r["key"]: r["owner_cids"] for r in post["rooms"]}
          == {r["key"]: r["owner_cids"] for r in plan["rooms"]})
    cr0 = crowded(pre)
    cr = _copy.deepcopy(cr0)
    _cp.fit_sleepers(cr)
    claw, claw_ex = owner_law(cr0, cr)
    csolar = next((r for r in cr["rooms"] if r["key"] == lord_room), {})
    check("S2g crowded past their floors: still no stranger in a private chamber, no master "
          "moved out, the lord's room the lord's alone, everyone housed, the plan valid",
          not claw["gained"] and not claw["lost_owner"]
          and list(csolar.get("owner_cids") or []) == [lord]
          and {c for r in cr0["rooms"] for c in r["owner_cids"]}
          <= {c for r in cr["rooms"] for c in r["owner_cids"]}
          and not validate_plan(cr),
          f"{dict(claw)} {claw_ex} solar={csolar.get('owner_cids')} {validate_plan(cr)[:2]}")

    # --- S3: build and assign ------------------------------------------------
    for s in ensure_poi_structures(conn, fort) or []:
        sid = s.get("id") if isinstance(s, dict) else s
        ensure_structure_interior(conn, sid)
        assign_castle_rooms(conn, sid)

    def bed_of(cid):
        r = rows("MATCH (c:Character {id: $c})-[:SLEEPS_AT]->(r:LocationNode) "
                 "RETURN r.id ORDER BY r.id", {"c": cid})
        return r[0][0] if r else None

    lbed = bed_of(lord)
    check("S3 the lord has a bed room", bool(lbed))
    check("S3a no wife and no concubine sleeps in the lord's room",
          all(bed_of(c) != lbed for c in women),
          str({c: bed_of(c) for c in women}))
    wbeds = {c: bed_of(c) for c in (consort, wife2, concubine)}
    check("S3b each of the three has a bed, and the three differ",
          all(wbeds.values()) and len(set(wbeds.values())) == 3, str(wbeds))
    check("S3c the step-child sleeps in her mother's room",
          bed_of(step) == wbeds[wife2], f"{bed_of(step)} vs {wbeds[wife2]}")
    rooms_built = {r[0]: json.loads(r[1]) if r[1] else {} for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id, r.blob",
        {"f": fort})}
    check("S3d the built rooms agree with the plan: the lord's room owns him alone",
          list((rooms_built.get(lbed) or {}).get("owner_cids") or []) == [lord],
          str((rooms_built.get(lbed) or {}).get("owner_cids")))

    # --- S4: the attendants --------------------------------------------------
    maid2 = hg.ensure_page(conn, fort, wife2)
    check("S4 the second wife keeps a handmaid", bool(maid2))
    ve.ensure_pallets(conn, fort)
    check("S4a the second wife's handmaid sleeps in HER lady's room",
          bool(maid2) and bed_of(maid2) == wbeds[wife2] != lbed,
          f"{bed_of(maid2)} vs {wbeds[wife2]}")
    maid1 = hg.page_of(conn, consort)
    if maid1:
        check("S4b the consort's handmaid sleeps in the consort's room, not the lord's",
              bed_of(maid1) == wbeds[consort] != lbed,
              f"{bed_of(maid1)} vs {wbeds[consort]}")
    else:
        maid1 = hg.ensure_page(conn, fort, consort)
        ve.ensure_pallets(conn, fort)
        check("S4b the consort's (new) handmaid sleeps in the consort's room",
              bool(maid1) and bed_of(maid1) == wbeds[consort] != lbed,
              f"{bed_of(maid1)} vs {wbeds[consort]}")
    check("S4c no handmaid of a wife was left in the lord's room",
          bed_of(maid2) != lbed and (not maid1 or bed_of(maid1) != lbed))

    conn.close()
    db.close()
except SystemExit as exc:
    print(f"stopped: {exc}")
    FAILED.append("stopped early")
except Exception as exc:  # sign the failing path (run_probes reads the line)
    import traceback
    traceback.print_exc()
    check("separate_chambers_probe ran to the end", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
