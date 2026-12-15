"""
faith_policy_probe.py - CONVERSION epic V1 (db/faith_policy.py): the faith of a county is a policy its lord sets.

Verifies, on a world COPY with the cast minted on it (found by shape, so it passes on any world):
 0. BOOT. Every county reads TOLERATE with no record at all (absent = tolerate): a world needs no migration.
 1. THE TALLY. The monthly walk (religion_engine._conversion_month) stores, per county, exactly the count a direct
    FOLLOWS_RELIGION count gives; a county never counted is counted lazily on first read; a county split three ways has a
    deterministic plurality.
 2. DRIFT. Tolerate x1, Encourage x3, Enforce x10 toward the county's official faith (Cynical still x2 on top, the
    Zealous never): three minted souls whose keyed drift die sits in the three bands drift at exactly the stage that
    should take them. Encourage / Enforce make the lord's faith the county's STATE_RELIGION; Tolerate after them restores
    the folk plurality's faith.
 3. UNREST, THE SHOCK, THE LATCH. Enforce lands +15 once (Enforce -> Tolerate -> Enforce never re-shocks); +4 a month
    (Encourage +1, Tolerate 0) while the folk's plurality keeps another faith, none when it keeps the official one;
    idempotent per month. The persecuted faith gains fervor and the bordering rulers who keep it lose opinion of the
    enforcer - once.
 4. FLIGHT. relocate_households moves every unbound commoner placeholder of the old faith (whole households) and NEVER a
    noble, a council member, a church head, a staff role or a bound industry master; the monthly flight moves headcount
    by manpower.migrate AND souls, to a bordering county that keeps the faith; capped with the famine flight; nowhere
    to go -> nobody flees; people and souls are conserved.
 5. THE CHURCH. The old faith's church court is moot under Enforce until the county turns; when the folk plurality turns
    to the official faith the old head loses the office and the new faith's head is stamped (the clergy_gen S1/S2 shape
    holds across the world); apostasy is heard under Tolerate, and under Enforce only against one gone to a third faith.
 6. NEWLY WON LAND. titles.on_transferred: an NPC decides by rule (Zealous enforce / Cynical tolerate / else encourage), a
    lord of the county's own faith has no question, the PLAYER leaves it on tolerate and the docket carries a matter
    whose chips set the policy; death_engine's hook is DEFERRED while a succession screen is pending and run by heir.ack;
    a player-inherited county is queued, not decided for him.
 7. THE API. list_for / the POST door; war_engine's peace term resets the record (faith_policy.reset).
 8. Coin and people conserved across all of it.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe faith_policy_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def main():
    work = tempfile.mkdtemp(prefix="faith_policy_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "faith_policy_probe"))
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
    for f in FAILED:
        print(f"  FAILED: {f}")
    return 1 if FAILED else 0


def run(conn):
    import copy
    from db import clergy_gen, econ, econ_step, faith_policy as fp, heir, manpower, matters
    from db import merchant_travel, religion, religion_catalog as cat, religion_engine, titles
    from db import religion_mechanics as rm
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    rm.ensure_schema(conn)
    clergy_gen.ensure_church_clergy(conn)
    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    w_ord, _w_date = econ.world_date(conn)
    day = w_ord + 5

    def money():
        a = one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0] or 0
        b = one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0] or 0
        return int(a) + int(b)

    def living():
        return int(one(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false RETURN count(c)")[0])

    money0, living0 = money(), living()

    tmap = econ_step._county_titles_map(conn)                       # county -> Count title
    t2c = {t: c for c, t in tmap.items()}
    borders = econ_step._county_borders(conn)

    def holder(tid):
        return fp.holder_of(conn, tid)

    def faith(tid):
        return fp.official_faith(conn, tid)

    def fervor(rid):
        return int(one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN coalesce(r.fervor, 50)", {"r": rid})[0])

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[e:OPINION_OF]->(b:Character {id: $b}) RETURN e.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def roles_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        return list((r[0] if r else None) or [])

    def loc_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id", {"c": cid})
        return r[0] if r else None

    def faith_of(cid):
        return cat.resolve_id(religion.religion_of(conn, cid)[0] or "")

    def rec_of(tid):
        return fp.record_of(fp.load(conn), tid) or {}

    def set_traits(cid, traits):
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": cid, "t": traits})

    # ---- 0 BOOT -----------------------------------------------------------------------------------------------------
    check("0a boot: every county reads tolerate", all(fp.get_policy(conn, t) == "tolerate" for t in tmap.values()))
    check("0b boot: no policy record is stored anywhere (absent = tolerate, no migration)",
          not (fp.load(conn).get(fp.KEY) or {}))
    check("0c the multiplier of an untouched county is x1", fp.drift_mult(fp.load(conn), next(iter(tmap.values()))) == 1.0)

    # ---- the stage: found by shape ----------------------------------------------------------------------------------
    X = Y = None
    for co in sorted(tmap):
        tx = tmap[co]
        hx = holder(tx)
        a = faith(tx)
        if not hx or "Player" in roles_of(hx) or not a or not cat.church_forum(a):
            continue
        if not clergy_gen.church_head_of(conn, co):
            continue
        if fp.folk_majority(conn, tx) != a:                        # the premise: the folk keep the county's own faith
            continue
        for nb in sorted(borders.get(co) or ()):
            hy = holder(tmap.get(nb, ""))
            if (nb in tmap and hy and hy != hx and "Player" not in roles_of(hy)
                    and fp.folk_majority(conn, tmap[nb]) == a):    # the neighbour's folk keep A too (9f/9h restore it)
                X, Y = co, nb
                break
        if X:
            break
    check("0 setup: a forum-faith county with an NPC lord and a bordering county under another NPC lord exists",
          bool(X), "no such pair in this world")
    if not X:
        return
    tX, tY = tmap[X], tmap[Y]
    H, R = holder(tX), holder(tY)
    A = faith(tX)
    forum = [r for r in sorted(cat.CATALOG) if cat.church_forum(r) and r != A and not cat.CATALOG[r].get("secret_only")
             and not fp.is_closed_faith(r)
             and rows(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r})]
    B = forum[0]
    C = next(r for r in ("rel_catholic", "rel_orthodox", "rel_sunni", "rel_cathar")
             if r not in (A, B) and rows(conn, "MATCH (r:ReligionNode {id: $r}) RETURN r.id", {"r": r}))
    religion.follow(conn, H, B)                                    # the lord of X keeps B; X's folk and church keep A
    set_traits(H, ["Diligent"])
    if faith(tY) != A:
        religion.set_state_faith(conn, tY, A)
    religion.follow(conn, R, A)                                     # the neighbouring ruler keeps A
    town = clergy_gen._county_town(conn, X)[0]
    town_y = clergy_gen._county_town(conn, Y)[0]
    old_head = clergy_gen.church_head_of(conn, X)

    def mint(cid, faith_id, loc, traits=None, roles=None, noble=False):
        insert_placeholder_char(conn, cid, f"Probe {cid}", datetime.date(1030, 3, 1), "Male", is_noble=noble,
                                roles=roles or ["Resident"], visible_traits=traits or [])
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l", {"c": cid, "l": loc})
        religion.follow(conn, cid, faith_id)

    # ---- 1 THE TALLY ------------------------------------------------------------------------------------------------
    MONTH = 777
    religion_engine._conversion_month(conn, MONTH * 30, [])
    st = fp.load(conn)
    bad = [co for co, t in tmap.items()
           if (st.get(fp.TALLY_KEY) or {}).get(t, {}).get("t") != fp.compute_tally(conn, co)]
    check("1a the stored monthly tally of EVERY county equals a direct FOLLOWS_RELIGION count", not bad, str(bad[:2]))
    check("1b every county carries the month it was counted", all(
        (st[fp.TALLY_KEY][t] or {}).get("m") == MONTH for t in tmap.values()))
    st2 = fp.load(conn)
    st2[fp.TALLY_KEY].pop(tX)
    lazy = fp.folk_tally(conn, tX, st2)
    check("1c a county never counted is counted lazily on first read and stored",
          lazy == fp.compute_tally(conn, X) and tX in st2[fp.TALLY_KEY])
    check("1d the folk majority of X is its direct plurality", fp.folk_majority(conn, tX) ==
          sorted(lazy, key=lambda f: (-lazy[f], f))[0])
    split = {"rel_a": 5, "rel_b": 5, "rel_c": 5}
    check("1e a county split three ways has a deterministic plurality (ties by id)",
          fp._plurality(split) == "rel_a" and fp._plurality({}) is None)
    maj_x = fp.folk_majority(conn, tX)
    check("1f X's folk mostly keep the county's own faith A", maj_x == A, f"{maj_x} vs {A}")

    # ---- 2 DRIFT multipliers and the official faith ----------------------------------------------------------------
    from db.religion_mechanics import DRIFT_P_MONTH
    h01 = religion.h01
    DM = 4242
    m_enc, m_enf = fp.DRIFT_MULT["encourage"], fp.DRIFT_MULT["enforce"]
    want = {"a": lambda h: h < DRIFT_P_MONTH, "b": lambda h: DRIFT_P_MONTH <= h < m_enc * DRIFT_P_MONTH,
            "c": lambda h: m_enc * DRIFT_P_MONTH <= h < m_enf * DRIFT_P_MONTH, "z": lambda h: h < DRIFT_P_MONTH,
            "y": lambda h: m_enf * DRIFT_P_MONTH <= h < 2 * m_enf * DRIFT_P_MONTH}
    ids = {}
    for k in range(400000):
        cid = f"probe_fpd_{k}"
        h = h01(f"drift|{cid}|{DM}")
        for tag, fn in want.items():
            if tag not in ids and fn(h):
                ids[tag] = cid
                break
        if len(ids) == len(want):
            break
    check("2 setup: souls whose keyed drift die sits in each band were found", len(ids) == len(want), str(ids))
    for tag, cid in ids.items():
        mint(cid, C, town, traits=["Zealous"] if tag == "z" else ["Cynical"] if tag == "y" else [])

    def moved_to(official):
        return {t: faith_of(c) == official for t, c in ids.items()}

    religion_engine._conversion_month(conn, DM * 30, [])
    s1 = moved_to(A)
    check("2a TOLERATE x1: only the soul under 0.4% drifts to the county's own faith",
          s1 == {"a": True, "b": False, "c": False, "z": False, "y": False}, str(s1))
    r = fp.set_policy(conn, tX, "encourage", H, day)
    check("2b Encourage makes the lord's faith the county's STATE_RELIGION and remembers the old one",
          r["ok"] and faith(tX) == B and rec_of(tX)["old_faith"] == A and rec_of(tX)["policy"] == "encourage", str(r))
    religion_engine._conversion_month(conn, DM * 30, [])
    s2 = moved_to(B)
    check(f"2c ENCOURAGE x{m_enc:g}: the encourage-band soul now drifts to the lord's faith; the enforce-band soul does not",
          s2["b"] and not s2["c"] and not s2["z"] and not s2["y"], str(s2))
    fin = {"unrest": {tX: 10}}
    f_a, o_rc, op0 = fervor(A), opinion(R, H), opinion(R, H)
    r = fp.set_policy(conn, tX, "enforce", H, day, fin_state=fin)
    check("2d Enforce keeps the lord's faith official and lands the shock", r["ok"] and r["shock"] and faith(tX) == B, str(r))
    religion_engine._conversion_month(conn, DM * 30, [])
    s3 = moved_to(B)
    check(f"2e ENFORCE x{m_enf:g}: the enforce-band soul and the Cynical x2 soul drift; the Zealous never, in any stage",
          s3["c"] and s3["y"] and not s3["z"], str(s3))
    check("2f a month the tolerate-stage rules would not have moved them: the Cynical soul was still not drifted at x1/encourage",
          not s1["y"] and not s2["y"])

    # the policy's pull moves COMMONER placeholders only: a noble keeps the base drift, clergy never drift at all
    band_c = []
    for k in range(400000):
        cid = f"probe_fpg_{k}"
        if m_enc * DRIFT_P_MONTH <= h01(f"drift|{cid}|{DM}") < m_enf * DRIFT_P_MONTH:
            band_c.append(cid)
            if len(band_c) == 2:
                break
    c_noble, c_priest = band_c
    mint(c_noble, C, town, noble=True)
    mint(c_priest, C, town, roles=["Priest"])
    religion_engine._conversion_month(conn, DM * 30, [])
    check("2g under Enforce a NOBLE keeps the base drift (the enforce mult is for commoners) and a PRIEST does not drift at all",
          faith_of(c_noble) == C and faith_of(c_priest) == C, f"{faith_of(c_noble)} {faith_of(c_priest)}")

    # ---- 3 UNREST, SHOCK, LATCH, PUSHBACK ---------------------------------------------------------------------------
    check("3a the Enforce shock is +15 unrest on the Count title", int(fin["unrest"][tX]) == 25, str(fin))
    check("3b the persecuted faith gains fervor (+5)", fervor(A) == min(100, f_a + 5), f"{f_a} -> {fervor(A)}")
    check("3c a bordering ruler who keeps the persecuted faith thinks less of the enforcer (-15)",
          opinion(R, H) == max(-100, op0 - 15) and rec_of(tX)["pushed"], f"{op0} -> {opinion(R, H)}")
    r = fp.set_policy(conn, tX, "tolerate", H, day, fin_state=fin)
    check("3d Tolerate restores the folk plurality's faith as the county's official faith",
          r["ok"] and faith(tX) == A and rec_of(tX)["policy"] == "tolerate", f"{r} {faith(tX)}")
    f_b, op1 = fervor(A), opinion(R, H)
    r = fp.set_policy(conn, tX, "enforce", H, day, fin_state=fin)
    check("3e Enforce -> Tolerate -> Enforce never re-shocks: no unrest, no fervor, no opinion, the latch holds",
          r["ok"] and not r["shock"] and int(fin["unrest"][tX]) == 25 and fervor(A) == f_b and opinion(R, H) == op1
          and rec_of(tX)["shocked"], f"{r} {fin} {fervor(A)} {opinion(R, H)}")

    # stub the neighbourhood: X and Y border each other and nobody else (the fixture names every neighbour)
    orig_borders, orig_hop = econ_step._county_borders, merchant_travel.hop_table
    econ_step._county_borders = lambda c_: {X: {Y}, Y: {X}}
    merchant_travel.hop_table = lambda c_: {"hops": {}}
    try:
        est = econ.load(conn)
        mst = manpower.load_state(conn)
        manpower.ensure_all(conn, mst)
        have = bool(est["counties"].get(X)) and bool(est["counties"].get(Y)) and isinstance(mst["counties"].get(X), dict) \
            and isinstance(mst["counties"].get(Y), dict)
        check("4 setup: both counties have an economy record and a people record", have)
        if not have:
            return
        for cid_ in (X, Y):
            est["counties"][cid_]["band"] = "enough"
        est["counties"][Y]["stock"] = {"grain_sack": 1.0e6}
        est["counties"][X]["stock"] = {"grain_sack": 1.0e6}
        for cid_ in (X, Y):
            mst["counties"][cid_]["total"] = max(int(mst["counties"][cid_].get("total") or 0), 2000)
            manpower.ensure_cohorts(mst["counties"][cid_])
        fin2 = {"unrest": {tX: 10, tY: 0}}

        # ---- 3 monthly unrest -------------------------------------------------------------------------------------
        def month(d, pol, mp_res=None, fin_state=None):
            fp.set_policy(conn, tX, pol, H, day, fin_state=fin2)
            f = fin_state if fin_state is not None else fin2
            return fp.month_effects(conn, est, mst, f, d, mp_res)

        u0 = fin2["unrest"][tX]
        month(datetime.date(1067, 1, 1), "tolerate")
        check("3f Tolerate: no unrest from faith", fin2["unrest"][tX] == u0, str(fin2))
        month(datetime.date(1067, 2, 1), "encourage")
        check("3g Encourage: +1 a month while the folk's plurality keeps another faith",
              fin2["unrest"][tX] == u0 + 1, str(fin2))
        month(datetime.date(1067, 3, 1), "enforce")
        un3 = fin2["unrest"][tX]
        check("3h Enforce: +4 a month", un3 == u0 + 1 + 4, str(fin2))
        again = fp.month_effects(conn, est, mst, fin2, datetime.date(1067, 3, 1), None)
        check("3i the same month twice adds nothing (idempotent per month)", fin2["unrest"][tX] == un3 and not again["unrest"])
        st3 = fp.load(conn)
        st3[fp.TALLY_KEY][tX] = {"m": 9, "t": {B: 30, A: 2}}
        fp.save_keys(conn, st3)
        fp.month_effects(conn, est, mst, fin2, datetime.date(1067, 4, 1), None)
        check("3j no faith unrest once the folk's plurality keeps the official faith", fin2["unrest"][tX] == un3, str(fin2))
        st3[fp.TALLY_KEY][tX] = {"m": 9, "t": fp.compute_tally(conn, X)}
        fp.save_keys(conn, st3)

        # ---- 4 FLIGHT ---------------------------------------------------------------------------------------------
        fp.set_policy(conn, tX, "enforce", H, day)
        for k in range(150):
            mint(f"probe_fpf_{k}", A, town)
        mint("probe_fp_head", A, town, roles=["Resident", "Church Head"])
        mint("probe_fp_noble", A, town, noble=True)
        mint("probe_fp_council", A, town)
        conn.execute("MATCH (c:Character {id: 'probe_fp_council'}) SET c.council_of = $h", {"h": H})
        mint("probe_fp_staff", A, town, roles=["Resident", "Smith"])
        mint("probe_fp_master", A, town)
        est["counties"][X].setdefault("industries", []).append({"kind": "probe_mill", "master_cid": "probe_fp_master"})
        protected = ["probe_fp_head", "probe_fp_noble", "probe_fp_council", "probe_fp_staff", "probe_fp_master"]
        locs_x = fp.county_locs(conn, X)
        elig = [c for (c, ro, no, co_, rid) in rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                  "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                  "MATCH (c)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                  "RETURN c.id, c.roles, coalesce(c.is_noble, false), coalesce(c.council_of, ''), r.id",
            {"ids": locs_x})
                if cat.resolve_id(rid) == A and set(ro or []) <= {"Resident"} and not no and not co_
                and c != "probe_fp_master"]
        rec = copy.deepcopy(rec_of(tX))
        before_y = set(c for (c,) in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                                                "RETURN c.id", {"ids": fp.county_locs(conn, Y)}))
        n = fp.relocate_households(conn, est, X, Y, A, 1000.0, 1000.0, rec, 5)
        check("4a relocate_households moves every unbound commoner placeholder of the old faith, whole households",
              n == len(elig) and len(elig) >= 150, f"moved {n} of {len(elig)}")
        after_y = set(c for (c,) in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                                               "RETURN c.id", {"ids": fp.county_locs(conn, Y)}))
        check("4b they stand in the receiving county's town, home and all",
              all(loc_of(c) == town_y for c in elig) and all(
                  one(conn, "MATCH (c:Character {id: $c}) RETURN c.home_id", {"c": c})[0] == town_y for c in elig[:20]))
        check("4c a noble, a council member, a church head, a staff role and a bound master NEVER move",
              all(loc_of(c) == town and c not in after_y for c in protected), str([loc_of(c) for c in protected]))

        # the monthly flight: headcount by manpower.migrate with its own carry, souls in proportion
        for cid_ in elig:                                           # put the souls back at X for the headcount test
            from db.faith_policy import _relocate
            _relocate(conn, cid_, town)
        people_sum0 = sum(int(p.get("total") or 0) for p in mst["counties"].values() if isinstance(p, dict))
        px, py = int(mst["counties"][X]["total"]), int(mst["counties"][Y]["total"])
        tally = fp.compute_tally(conn, X)
        rem0 = float(mst["counties"][X].get("faith_flight_rem") or 0.0)
        share = tally.get(A, 0) / float(sum(tally.values()))
        import math
        W = int(math.floor(fp.FAITH_FLIGHT_RATE * px * share + rem0 + 1e-9))
        rec = rec_of(tX)
        souls_x0 = len([1 for _ in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                                              "RETURN c.id", {"ids": fp.county_locs(conn, X)})])
        d4 = datetime.date(1067, 5, 1)
        moved = fp.flight(conn, est, mst, rec, X, tally, d4, famine_moved=0)
        px1, py1 = int(mst["counties"][X]["total"]), int(mst["counties"][Y]["total"])
        souls_y1 = len(rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids RETURN c.id",
                            {"ids": fp.county_locs(conn, Y)})) - len(before_y)
        check("4e the old faith's believers flee an ENFORCED county to the bordering county that keeps their faith",
              W > 0 and moved == W and px1 == px - moved and py1 == py + moved, f"W={W} moved={moved} {px}->{px1} {py}->{py1}")
        check("4f ... and a proportional number of souls go with them", souls_y1 > 0, f"souls into Y: {souls_y1}")
        check("4g the faith flight has its OWN carry key", "faith_flight_rem" in mst["counties"][X])
        rem1 = float(mst["counties"][X]["faith_flight_rem"])
        px_b = int(mst["counties"][X]["total"])
        W2 = int(math.floor(fp.FAITH_FLIGHT_RATE * px_b * share + rem1 + 1e-9))
        m2 = fp.flight(conn, est, mst, rec, X, tally, datetime.date(1067, 6, 1), famine_moved=W2 + 5)
        check("4h a famine flight that already moved the month's want leaves the faith flight nothing "
              "(max of the two, never both)", m2 == 0, str(m2))
        rem2 = float(mst["counties"][X]["faith_flight_rem"])
        px_c = int(mst["counties"][X]["total"])
        W3 = int(math.floor(fp.FAITH_FLIGHT_RATE * px_c * share + rem2 + 1e-9))
        m3 = fp.flight(conn, est, mst, rec, X, tally, datetime.date(1067, 7, 1), famine_moved=max(0, W3 - 1))
        check("4i a famine flight of want-1 leaves the faith flight exactly the one person that tops it up",
              m3 == (1 if W3 >= 1 else 0), f"W3={W3} m3={m3}")
        religion.set_state_faith(conn, tY, C)                       # the neighbour no longer keeps the old faith
        px_d = int(mst["counties"][X]["total"])
        m4 = fp.flight(conn, est, mst, rec, X, tally, datetime.date(1067, 8, 1), famine_moved=0)
        check("4j no neighbour keeps the faith -> nobody flees (headcount and the carry reset)",
              m4 == 0 and int(mst["counties"][X]["total"]) == px_d and float(mst["counties"][X]["faith_flight_rem"]) == 0.0)
        religion.set_state_faith(conn, tY, A)
        people_sum1 = sum(int(p.get("total") or 0) for p in mst["counties"].values() if isinstance(p, dict))
        check("4k people are conserved by the flight (a county's loss is the neighbour's gain)",
              people_sum1 == people_sum0, f"{people_sum0} -> {people_sum1}")
        full = fp.month_effects(conn, est, mst, fin2, datetime.date(1067, 9, 1), {"migrated": {X: 0}})
        check("4l the monthly pass drives it: unrest and flight reported for the enforced county",
              full["unrest"].get(tX) == 4, str(full))
    finally:
        econ_step._county_borders, merchant_travel.hop_table = orig_borders, orig_hop

    # ---- 5 THE CHURCH -----------------------------------------------------------------------------------------------
    check("5a the old faith's court is moot under Enforce while the old head sits (X not yet turned)",
          fp.church_court_sits(conn, X) is False and clergy_gen.church_head_of(conn, X) == old_head
          and faith_of(old_head) == A)
    fp.set_policy(conn, tX, "tolerate", H, day)
    check("5b ... and sits under Tolerate", fp.church_court_sits(conn, X) is True)
    fp.set_policy(conn, tX, "enforce", H, day)
    mint("probe_fp_third", C, town)
    mint("probe_fp_old", A, town)
    check("5d apostasy gate: a soul of a third faith is heard, a soul of the old faith is not",
          fp.apostasy_heard(conn, X, "probe_fp_third") is True and fp.apostasy_heard(conn, X, "probe_fp_old") is False)
    fp.set_policy(conn, tX, "tolerate", H, day)
    check("5e ... and under Tolerate both are heard", fp.apostasy_heard(conn, X, "probe_fp_old") is True)
    fp.set_policy(conn, tX, "enforce", H, day)
    for (cid_,) in rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) WHERE l.id IN $ids "
                              "AND NOT 'Player' IN c.roles RETURN c.id", {"ids": fp.county_locs(conn, X)}):
        religion.follow(conn, cid_, B)                              # the whole county has come round
    religion_engine._conversion_month(conn, (MONTH + 5) * 30, [])
    rec = rec_of(tX)
    new_head = clergy_gen.church_head_of(conn, X)
    check("5f the folk plurality turned -> the record is marked turned", rec.get("turned") is True, str(rec))
    check("5g the old church head lost the office and a head of the NEW faith was stamped",
          "Church Head" not in roles_of(old_head) and new_head and new_head != old_head and faith_of(new_head) == B,
          f"{old_head} {new_head}")
    check("5h the new faith's court sits again", fp.church_court_sits(conn, X) is True)
    heads = {co: clergy_gen.church_head_of(conn, co) for co in tmap}
    forum_counties = {co for co, t in tmap.items() if cat.church_forum(cat.resolve_id(religion.county_faith(conn, co)))}
    check("5i clergy_gen S1 holds across the world: church heads exist exactly for the counties whose faith keeps a forum",
          {co for co, h in heads.items() if h} == forum_counties and len({h for h in heads.values() if h}) ==
          len([h for h in heads.values() if h]))
    bad = [co for co, h in heads.items() if h and (cat.church_head_title(cat.resolve_id(religion.county_faith(conn, co)))
                                                  not in roles_of(h) or "Church Head" not in roles_of(h))]
    check("5j clergy_gen S2 holds: each head holds the faith's own title and the role", not bad,
          str([(co, roles_of(heads[co]), religion.county_faith(conn, co), faith_of(heads[co])) for co in bad[:2]]))

    # ---- 6 NEWLY WON LAND ---------------------------------------------------------------------------------------------
    spare = [co for co in sorted(tmap) if co not in (X, Y) and holder(tmap[co]) and "Player" not in roles_of(holder(tmap[co]))
             and faith(tmap[co]) and fp.folk_majority(conn, tmap[co]) == faith(tmap[co])]   # folk keep the county's faith (6e)
    other_faith = lambda f: next(r for r in ("rel_cathar", "rel_sunni", "rel_catholic", "rel_orthodox") if r != f)

    def new_lord(tag, trait, county):
        lid = f"probe_fpl_{tag}"
        t = tmap[county]
        insert_placeholder_char(conn, lid, f"Lord {tag}", datetime.date(1030, 3, 1), "Male", is_noble=True,
                                roles=["Resident"], visible_traits=[trait] if trait else [])
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": lid, "l": town})
        religion.follow(conn, lid, other_faith(faith(t)))
        return lid, t

    results = {}
    for tag, trait, county in (("z", "Zealous", spare[0]), ("c", "Cynical", spare[1]), ("n", "Diligent", spare[2])):
        lid, t = new_lord(tag, trait, county)
        official_before = faith(t)
        desc = titles.transfer(conn, t, lid, "probe", day)
        titles.on_transferred(conn, desc)
        results[tag] = (rec_of(t).get("policy"), faith(t), official_before, faith_of(lid))
    check("6a an NPC Zealous lord ENFORCES his faith on newly won land", results["z"][0] == "enforce" and results["z"][1] == results["z"][3],
          str(results["z"]))
    check("6b an NPC Cynical lord TOLERATES it (the county keeps its faith)", results["c"][0] == "tolerate" and results["c"][1] == results["c"][2],
          str(results["c"]))
    check("6c any other NPC lord ENCOURAGES", results["n"][0] == "encourage" and results["n"][1] == results["n"][3], str(results["n"]))
    lid4, t4 = new_lord("same", "Zealous", spare[3])
    religion.follow(conn, lid4, faith(t4))
    desc = titles.transfer(conn, t4, lid4, "probe", day)
    titles.on_transferred(conn, desc)
    check("6d a lord of the county's OWN faith has no policy question at all (nothing stored, nothing asked)",
          not rec_of(t4) and fp.on_new_holder(conn, t4, lid4, day) == "none")
    f_before = faith(t4)
    r = fp.set_policy(conn, t4, "enforce", lid4, day)
    check("6e ... and Enforce on a county whose folk already keep his faith lands no shock",
          fp.folk_majority(conn, t4) == f_before and r["ok"] and not r["shock"], str(r))

    # the player: the county stays on tolerate and the docket asks
    tP = tmap[spare[4]]
    pf = other_faith(faith(tP))
    religion.follow(conn, pid, pf)
    desc = titles.transfer(conn, tP, pid, "probe", day)
    titles.on_transferred(conn, desc)
    off_p = faith(tP)
    check("6f the PLAYER's newly won county stays on tolerate, its faith untouched, and a question is left",
          rec_of(tP).get("policy") == "tolerate" and rec_of(tP).get("ask") and off_p != pf, str(rec_of(tP)))
    ms, _notes, _ctx = matters.build(conn, pid)
    card = next((m for m in ms if m["id"] == f"faithpol:{tP}"), None)
    dec = next((v for v in (card or {}).get("verbs", []) if v["id"] == "decree"), None)
    check("6g the docket carries the matter with three chips: tolerate / encourage / enforce",
          bool(card) and bool(dec) and [c["id"] for c in dec.get("choices", [])] == ["tolerate", "encourage", "enforce"],
          str(card and card.get("verbs")))
    res = matters.act(conn, pid, f"faithpol:{tP}", "decree", {"choice": "encourage"})
    check("6h the chip sets the policy through faith_policy.set_policy: the county takes the lord's faith",
          res.get("ok") and rec_of(tP).get("policy") == "encourage" and faith(tP) == pf and not rec_of(tP).get("ask"), str(res))
    ms2, _n2, _c2 = matters.build(conn, pid)
    check("6i the answered matter leaves the docket", not any(m["id"] == f"faithpol:{tP}" for m in ms2))

    # death_engine's hook: deferred while the succession screen is pending, run by heir.ack
    lid5, t5 = new_lord("succ", "Zealous", spare[5])
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t5})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lid5, "t": t5})
    conn.execute("MATCH (g:GameState) SET g.succession = $s", {"s": json.dumps({"state": "pending", "candidates": []})})
    fp.on_succession(conn, [{"tier": "Count", "title_id": t5, "successor_id": lid5, "player_inherited": False}], day, None)
    q = fp.load(conn).get(fp.PENDING_KEY) or []
    check("6j the succession hook is DEFERRED while heir.pending: the county is queued, nothing decided",
          any(e["tid"] == t5 for e in q) and not rec_of(t5).get("policy"), str(q))
    off5 = faith(t5)
    heir.ack(conn)
    check("6k heir.ack (the screen closed) asks the queued counties: the Zealous heir enforces his faith",
          rec_of(t5).get("policy") == "enforce" and faith(t5) == faith_of(lid5) != off5
          and not (fp.load(conn).get(fp.PENDING_KEY) or []), str(rec_of(t5)))
    conn.execute("MATCH (g:GameState) SET g.succession = ''")
    lid6, t6 = new_lord("succ2", "Zealous", spare[6])
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t6})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lid6, "t": t6})
    fp.on_succession(conn, [{"tier": "Count", "title_id": t6, "successor_id": lid6, "player_inherited": False}], day, None)
    check("6l with no screen up an NPC heir is decided at once", rec_of(t6).get("policy") == "enforce")
    lid7, t7 = new_lord("succ3", "", spare[7])
    conn.execute("MATCH (c:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": t7})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": lid7, "t": t7})
    fp.on_succession(conn, [{"tier": "Count", "title_id": t7, "successor_id": lid7, "player_inherited": True}], day, lid7)
    check("6m a county inherited by the player's heir is QUEUED, never decided for him",
          any(e["tid"] == t7 for e in (fp.load(conn).get(fp.PENDING_KEY) or [])) and not rec_of(t7).get("policy"))
    fp.flush_pending(conn)
    check("6n and flushed it is decided by whoever holds it then (an NPC again: by rule)",
          rec_of(t7).get("policy") == "encourage")

    # ---- 7 THE API, and the war term ----------------------------------------------------------------------------------
    lst = fp.list_for(conn, pid)
    mine = next((c for c in lst["counties"] if c["title_id"] == tP), None)
    check("7a GET: the player's own counties with policy, official faith, folk shares and an unrest band",
          bool(mine) and mine["policy"] == "encourage" and mine["official"] == pf
          and abs(sum(f["share"] for f in mine["folk"]) - 1.0) < 1e-6 and mine["unrest_band"], str(mine))
    try:
        import rulers_api
        rulers_api.configure(conn)
        out = rulers_api.faith_policy_set(rulers_api.FaithPolicyBody(title_id=tP, policy="tolerate"))
        check("7b POST goes through the same door (back to tolerate restores the folk plurality's faith)",
              out.get("ok") and rec_of(tP).get("policy") == "tolerate", str(out))
        bad = rulers_api.faith_policy_set(rulers_api.FaithPolicyBody(title_id=tX, policy="enforce"))
        check("7c POST refuses a county that is not the player's", not bad.get("ok") and bad.get("reason"), str(bad))
    except ImportError as exc:
        print(f"SKIP 7b/7c: rulers_api not importable here: {exc}")
    check("7d a peace term that converts the realm drops the county's policy record",
          fp.reset(conn, tX) and not rec_of(tX))

    # ---- 9 THE REVIEW FIXES (strict majority, the church of an un-turned county, a county changing hands) -----------
    check("9a a strict majority is MORE than half: 36/33/31 has none, 50/50 has none, 51/49 has one",
          fp.strict_majority({B: 36, A: 33, C: 31}) is None and fp.strict_majority({B: 50, A: 50}) is None
          and fp.strict_majority({B: 51, A: 49}) == B and not fp.holds_majority({B: 36, A: 33, C: 31}, B)
          and fp.holds_majority({B: 51, A: 49}, B))
    rs9 = {fp.KEY: {tX: {"policy": "enforce", "turned": False, "old_faith": A, "county": X}},
           fp.TALLY_KEY: {tX: {"m": 1, "t": {B: 36, A: 33, C: 31}}}}
    religion.set_state_faith(conn, tX, B)
    t9 = fp.after_conversion_month(conn, rs9, 1)
    check("9b a county whose lord's faith is a plurality of 36% has NOT turned", not t9 and not rs9[fp.KEY][tX]["turned"], str(t9))
    rs9[fp.TALLY_KEY][tX]["t"] = {B: 51, A: 49}
    t9 = fp.after_conversion_month(conn, rs9, 1)
    check("9c ... and one holding 51% has", bool(t9) and rs9[fp.KEY][tX]["turned"] is True, str(t9))
    rs9[fp.KEY][tX]["turned"] = False
    check("9d the church court of an un-turned county is moot even when it has no church head at all",
          fp.church_court_sits(conn, X, rs9) is False)
    head9 = clergy_gen.church_head_of(conn, X)
    roles9 = roles_of(head9) if head9 else []
    if head9:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": head9, "r": [r_ for r_ in roles9 if r_ != "Church Head" and r_ != cat.church_head_title(B)]})
        made9 = clergy_gen.ensure_church_clergy(conn, rs9)
        check("9e ensure_church_clergy stamps no head into a county whose lord presses another faith and has not turned",
              made9["heads"] == 0 and clergy_gen.church_head_of(conn, X) is None, str(made9))
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": head9, "r": roles9})
    # a county changing hands: the previous holder's Encourage left the county's official faith on HIS faith
    save9 = fp.load(conn)
    r9 = fp._new_record()
    r9.update(policy="enforce", old_faith=A, county=Y, by="gone", turned=False, shocked=True)
    save9.setdefault(fp.KEY, {})[tY] = r9
    fp.save_keys(conn, save9)
    religion.set_state_faith(conn, tY, B)
    fp.folk_tally(conn, tY)
    res9 = fp.on_new_holder(conn, tY, R, day)
    check("9f a new holder of the folk's own faith gets the county back on that faith, policy tolerate",
          res9 == "none" and faith(tY) == A and rec_of(tY).get("policy") == "tolerate", f"{res9} {faith(tY)} {rec_of(tY)}")
    r9 = fp.record_of(fp.load(conn), tY) or fp._new_record()
    save9 = fp.load(conn)
    r9 = dict(r9)
    r9.update(policy="enforce", old_faith=A, county=Y, by="gone", turned=False)
    save9[fp.KEY][tY] = r9
    fp.save_keys(conn, save9)
    religion.set_state_faith(conn, tY, B)
    religion.follow(conn, R, C)
    set_traits(R, ["Zealous"])
    res9 = fp.on_new_holder(conn, tY, R, day)
    check("9g a Zealous holder of a THIRD faith enforces it, and the faith the county kept (not his predecessor's) is remembered",
          res9 == "enforce" and faith(tY) == C and rec_of(tY).get("old_faith") == A, f"{res9} {faith(tY)} {rec_of(tY)}")
    religion.follow(conn, R, A)
    set_traits(R, [])
    fp.set_policy(conn, tY, "tolerate", R, day)
    check("9h ... and back to tolerate restores the folk's faith", faith(tY) == A and rec_of(tY).get("policy") == "tolerate", faith(tY))
    try:
        import rulers_api
        from db import regency
        real_ur = regency.under_regency
        regency.under_regency = lambda _c, _p: True
        try:
            out9 = rulers_api.faith_policy_set(rulers_api.FaithPolicyBody(title_id=tP, policy="enforce"))
        finally:
            regency.under_regency = real_ur
        check("9i POST /api/faith_policy refuses a set under regency", not out9.get("ok") and "regent" in (out9.get("reason") or ""), str(out9))
    except ImportError as exc:
        print(f"SKIP 9i: rulers_api not importable here: {exc}")

    # ---- 10 CLOSED FAITHS & 2-4 YEAR PACING -------------------------------------------------------------------------
    religion.follow(conn, R, "rel_matriarchal")
    set_traits(R, ["Zealous"])
    r_cl = fp.set_policy(conn, tY, "enforce", R, day)
    check("10a a closed faith (Sisters of the Moon) is refused 'enforce' on a county",
          not r_cl["ok"] and r_cl["reason"] == fp.CLOSED_ENFORCE_REFUSAL, str(r_cl))
    r_enc = fp.set_policy(conn, tY, "encourage", R, day)
    r_tol = fp.set_policy(conn, tY, "tolerate", R, day)
    check("10b ... but a closed faith may still choose 'encourage' and 'tolerate'",
          r_enc["ok"] and r_tol["ok"], f"{r_enc} {r_tol}")
    check("10c a Zealous NPC ruler of a closed faith caps at 'encourage' (never 'enforce')",
          fp.npc_choice(conn, R) == "encourage" and fp.allowed_policies("rel_matriarchal") == ("tolerate", "encourage"))
    legacy_rs = {fp.KEY: {tY: {"policy": "enforce", "faith": "rel_matriarchal"}}}
    check("10d drift_mult caps a closed faith at encourage even on a legacy enforce record",
          fp.drift_mult(legacy_rs, tY) == fp.DRIFT_MULT["encourage"]
          and fp.drift_mult({fp.KEY: {tY: {"policy": "enforce"}}}, tY, faith_id="rel_norse") == fp.DRIFT_MULT["encourage"])
    religion.follow(conn, pid, "rel_matriarchal")
    lst_cl = fp.list_for(conn, pid)
    mine_cl = next((c for c in lst_cl["counties"] if c["title_id"] == tP), None)
    check("10e list_for omits 'enforce' from allowed_policies and provides enforce_why_not for a closed-faith player",
          bool(mine_cl) and mine_cl.get("allowed_policies") == ["tolerate", "encourage"]
          and mine_cl.get("enforce_why_not") == fp.CLOSED_ENFORCE_REFUSAL, str(mine_cl))
    religion.follow(conn, R, A)
    set_traits(R, [])

    # Pacing: proselytizing faith with enforce + chapel converts a 98%-other-faith cohort over 2-4 years (never 2 months)
    from db import faith_seeds as fs
    pace_c = spare[8] if len(spare) > 8 else Y
    tPace = tmap[pace_c]
    pace_town = clergy_gen._county_town(conn, pace_c)[0]
    pace_holder = holder(tPace)
    old_p = faith(tPace)
    pro_p = "rel_sunni" if old_p != "rel_sunni" else "rel_catholic"
    religion.follow(conn, pace_holder, pro_p)
    cohort = []
    for k in range(100):
        cid_ = f"probe_fp_pace_{k}"
        mint(cid_, pro_p if k < 2 else old_p, pace_town)
        cohort.append(cid_)
    fp.set_policy(conn, tPace, "enforce", pace_holder, day)
    rs_p = fp.load(conn)
    rs_p.setdefault(fs.CHAPELS_KEY, {})[tPace] = {"faith": pro_p, "founder": pace_holder, "day": day, "paid": 0, "county": pace_c}
    rm._save_religion_state(conn, rs_p)
    for m in (1, 2):
        religion_engine._conversion_month(conn, (9000 + m) * 30, [])
    share_2m = sum(1 for c in cohort if faith_of(c) == pro_p) / float(len(cohort))
    check("10f proselytizing enforce+chapel does NOT flip a 98%-other-faith county in 2 months",
          share_2m < 0.25, f"share_2m={share_2m}")
    # Full 48-month curve using the exact drift_mult + chapel formula across 500 commoners
    p_drift = DRIFT_P_MONTH * fp.drift_mult(rs_p, tPace)
    p_chapel = DRIFT_P_MONTH * fs.CHAPEL_DRIFT_X
    sim = [k < 10 for k in range(500)]   # 2% lord's faith, 98% old faith
    curve = {}
    for m in range(1, 49):
        for k in range(500):
            if not sim[k]:
                if h01(f"drift|pace_{k}|{9000 + m}") < p_drift or h01(f"chapelseed|pace_{k}|{9000 + m}") < p_chapel:
                    sim[k] = True
        if m in (2, 24, 36, 48):
            curve[m] = sum(sim) / 500.0
    check("10g ... and steadily converts it to majority over 2-3 years and dominance by year 4",
          curve[2] < 0.20 and 0.35 <= curve[24] <= 0.60 and curve[36] >= 0.50 and curve[48] >= 0.65, str(curve))

    # ---- 8 CONSERVATION -------------------------------------------------------------------------------------------------
    check("8a coin is conserved by every policy, flight and docket act", money() == money0, f"{money0} -> {money()}")
    minted = len(rows(conn, "MATCH (c:Character) WHERE c.id STARTS WITH 'probe_fp' RETURN c.id"))
    stamped = 1 if (new_head and new_head != old_head) else 0       # the turned county's new church head (5g)
    check("8b souls are conserved: only the minted cast and the one stamped church head were added, nobody lost",
          living() == living0 + minted + stamped, f"{living0} + {minted} + {stamped} -> {living()}")


if __name__ == "__main__":
    sys.exit(main())
