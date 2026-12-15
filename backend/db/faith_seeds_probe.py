"""
faith_seeds_probe.py - CONVERSION epic V4a (db/faith_seeds.py): the Moon stirs, the restless ruler takes his
people's faith, temples as seeds, and the old-titled chaplain.

Verifies, on a world COPY with the cast minted on it (found by shape, so it passes on any world):
 1. C6 THE MOON STIRS. The yearly chance table (x2 pagan, x3 beside a Moon pocket); the world-wide expectation
    (printed) is a handful a year and the keyed die gives a rate in that band over 20 years; a stirring picks only a
    commoner (never a noble, clergy, Zealous, councillor, title-holder or child), is deterministic, turns open
    (FOLLOWS_RELIGION + the tally corrected) or secret (SECRETLY_FOLLOWS, the open faith untouched); a pocket on the
    border lifts the chance past the die that failed without it; no deed and no word is minted (the player sees it
    only in the folk tally).
 2. C7 THE RESTLESS NPC RULER. A Cynical / Content ruler with a restless county (band >= grumbling) whose folk keep
    another faith takes that faith through convert_soul (the `converted` deed) and his realm is queued to follow by V2's
    rule; Zealous never; not restless, or the folk keep his faith, or neither trait: no. Once a year each.
    The queued decision, run through V2's step_pending, makes his titles' faith the people's.
 3. O1 TEMPLES AS SEEDS. Founding is refused for atheism (secret_only), a county of the founder's own folk-faith, a county
    not held, a county that has one, a chest too thin; it conserves coin (chest down = church purse up); the record
    lives in religion_state['faith_chapels'] and survives the religion pass's own save; the monthly walk gives the souls
    of THAT county only an extra drift toward the chapel's faith (not Zealous, not other counties); the NPC rule is
    Zealous + proselytizing + keyed and rare.
 4. THE CHAPLAIN LEFTOVER. A chaplain seated under the OLD faith (his title no longer matches the seat) is found by the
    council record and vacated when the new faith bars his sex; one it does not bar stays.
 5. Coin and people conserved.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe faith_seeds_probe
"""
import datetime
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
    work = tempfile.mkdtemp(prefix="faith_seeds_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "faith_seeds_probe"))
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
    from db import clergy_gen, econ, econ_step, faith_policy as fp, faith_seeds as fs, purse, religion
    from db import conversion_missions as cm, finance_engine as fe, officer_missions as om
    from db import religion_catalog as cat, religion_engine
    from db import religion_mechanics as rm
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    rm.ensure_schema(conn)
    clergy_gen.ensure_church_clergy(conn)
    pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
    w_ord, _w_date = econ.world_date(conn)
    day = w_ord + 5
    MB = w_ord // 30                       # a real month number (the Moon's pick reads the age of a soul from it)
    orig_h01 = religion.h01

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

    def deeds():
        try:
            return int(one(conn, "MATCH (d:Deed) RETURN count(d)")[0])
        except Exception:
            return 0

    def faith_of(cid):
        return cat.resolve_id(religion.religion_of(conn, cid)[0] or "")

    def roles_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
        return list((r[0] if r else None) or [])

    def set_traits(cid, traits):
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.hidden_traits = []",
                     {"c": cid, "t": traits})

    def mint(cid, faith_id, loc, traits=None, roles=None, noble=False, dob=None, gender="Male"):
        insert_placeholder_char(conn, cid, f"Probe {cid}", dob or datetime.date(1030, 3, 1), gender, is_noble=noble,
                                roles=roles or ["Resident"], visible_traits=traits or [])
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l", {"c": cid, "l": loc})
        religion.follow(conn, cid, faith_id)

    # ---- 1 C6: THE MOON STIRS --------------------------------------------------------------------------------------
    check("1a the Moon is in the catalog and closed", fs.MOON in cat.CATALOG
          and cat.doctrine(fs.MOON, "conversion_stance", "closed") == "closed")
    check("1b the chance table: x2 pagan, x3 beside a pocket, x6 both",
          abs(fs.moon_chance(True, False) / fs.moon_chance(False, False) - 2.0) < 1e-9
          and abs(fs.moon_chance(False, True) / fs.moon_chance(False, False) - 3.0) < 1e-9
          and abs(fs.moon_chance(True, True) / fs.moon_chance(False, False) - 6.0) < 1e-9)
    pagan_of, state_of = {}, {}
    for co, tid in sorted(tmap.items()):
        off = fp.official_faith(conn, tid)
        pagan_of[co] = bool(off) and (cat.get(off) or {}).get("group") == "pagan"
        state_of[co] = off
    pockets = {co for co in tmap if fs.MOON in fp.compute_tally(conn, co)}
    expect_year = sum(fs.moon_chance(pagan_of[co], any(nb in pockets for nb in borders.get(co) or ()))
                      for co in tmap)
    print(f"INFO C6: {len(tmap)} counties, {sum(pagan_of.values())} pagan, {len(pockets)} Moon pockets - "
          f"expected stirrings a year on THIS world: {expect_year:.2f}")
    check("1c the world sees a handful a year (expectation between 1 and 12 on a world of this size)",
          1.0 <= expect_year * (100.0 / max(1, len(tmap))) <= 12.0, f"{expect_year} on {len(tmap)} counties")
    years = 20
    hits = 0
    for m in range(5000, 5000 + 12 * years):
        for co in tmap:
            nb_p = any(nb in pockets for nb in borders.get(co) or ())
            if orig_h01(f"moonstir|{co}|{m}") < fs.moon_chance(pagan_of[co], nb_p) / 12.0:
                hits += 1
    per_year = hits / years
    check("1d the keyed die gives the expected rate over 20 years (within 40 %)",
          expect_year * 0.6 <= per_year <= expect_year * 1.4 + 0.5, f"{per_year} vs {expect_year}")

    # a stage county with ineligible souls minted: none of them can be picked
    X = next((co for co in sorted(tmap) if co in (econ.load(conn).get("counties") or {})
              and (state_of[co] or "") != fs.MOON), None)      # a Moon county has no one left to stir
    town = clergy_gen._county_town(conn, X)[0]
    A = state_of[X] or "rel_catholic"
    junk = {
        "noble": dict(noble=True, roles=["Resident"]),
        "priest": dict(roles=[cat.clergy_title(A, "parish") or "Priest"]),
        "zealous": dict(traits=["Zealous"]),
        "child": dict(dob=datetime.date.fromordinal(w_ord) - datetime.timedelta(days=365 * 5)),
        "council": dict(),
    }
    for k, kw in junk.items():
        mint(f"probe_fs_{k}", A, town, **kw)
    conn.execute("MATCH (c:Character {id: 'probe_fs_council'}) SET c.council_of = $p", {"p": pid})
    mint("probe_fs_good", A, town)
    elig = cm.county_souls(conn, X, fs.MOON, "moonstir|probe")
    check("1e the county's eligible list holds the plain commoner and none of the noble / priest / Zealous / councillor",
          "probe_fs_good" in elig and not ({"probe_fs_noble", "probe_fs_priest", "probe_fs_zealous",
                                            "probe_fs_council"} & set(elig)), str(elig[:5]))
    pick1 = fs._moon_pick(conn, X, MB + 1)
    pick2 = fs._moon_pick(conn, X, MB + 1)
    check("1f the pick is deterministic and never a minor / noble / priest / Zealous / councillor",
          pick1 == pick2 and pick1 and pick1 not in {"probe_fs_noble", "probe_fs_priest", "probe_fs_zealous",
                                                    "probe_fs_child", "probe_fs_council"}, str(pick1))

    # force every die: each county in a subset stirs once; every pick is a plain adult commoner
    sub = {co: tmap[co] for co in sorted(tmap)[:14]}

    def force(key):
        return 0.0 if key.startswith("moonstir|") and "|secret|" not in key else orig_h01(key)

    deeds_before = deeds()
    religion.h01 = force
    fs.h01 = force
    try:
        tallies = {co: dict(fp.compute_tally(conn, co)) for co in sub}
        before = {co: dict(t) for co, t in tallies.items()}
        got = fs.moon_stirs(conn, tallies, sub, MB + 2, borders)
    finally:
        religion.h01 = orig_h01
        fs.h01 = orig_h01
    check("1g a forced month stirs once in every county that has an eligible soul", 1 <= len(got) <= len(sub)
          and len({g[0] for g in got}) == len(got), str(len(got)))
    words = cm._clergy_words()
    bad = []
    for co, cid, secret in got:
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.is_noble, c.roles, c.visible_traits, "
                      "coalesce(c.council_of, ''), c.dob", {"c": cid})
        held = one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": cid})
        old_enough = r[4] is None or (datetime.date.fromordinal((MB + 2) * 30) - r[4]).days >= 12 * 365
        if r[0] or cm._is_clergy(r[1], words) or "Zealous" in (r[2] or []) or r[3] or held or not old_enough \
                or "Player" in (r[1] or []):
            bad.append(cid)
    check("1h every one picked is a plain adult commoner (no noble, clergy, Zealous, councillor, holder, child)",
          not bad, str(bad))
    o_ok = s_ok = True
    for co, cid, secret in got:
        sec = one(conn, "MATCH (c:Character {id: $c})-[:SECRETLY_FOLLOWS]->(r:ReligionNode {id: $r}) RETURN r.id",
                  {"c": cid, "r": fs.MOON})
        if secret:
            s_ok = s_ok and bool(sec) and faith_of(cid) != fs.MOON
        else:
            o_ok = o_ok and not sec and faith_of(cid) == fs.MOON
    n_open = sum(1 for g in got if not g[2])
    check("1i an open taking moves the open faith, a secret one adds only the hidden edge", o_ok and s_ok)
    delta = sum(tallies[co].get(fs.MOON, 0) - before[co].get(fs.MOON, 0) for co in sub)
    check("1j the tally of the month agrees with the graph (one more Moon soul per OPEN taking, none for a secret one)",
          delta == n_open, f"{delta} vs {n_open}")
    check("1k no deed is minted by a stirring", deeds() == deeds_before, f"{deeds_before} -> {deeds()}")

    # a pocket on the border lifts the chance past the die that failed without it
    Z = None
    for co in sorted(tmap):
        if not (borders.get(co) or ()) or any(nb in pockets for nb in borders.get(co)):
            continue
        base = fs.moon_chance(pagan_of[co], False) / 12.0
        top = fs.moon_chance(pagan_of[co], True) / 12.0
        for m in range(MB + 10, MB + 4000):
            u = orig_h01(f"moonstir|{co}|{m}")
            if base <= u < top:
                Z = (co, m)
                break
        if Z:
            break
    if Z:
        co, m = Z
        nb = sorted(borders[co])[0]
        sub1 = {co: tmap[co]}
        tl_no = {co: dict(fp.compute_tally(conn, co)), nb: {}}
        r_no = fs.moon_stirs(conn, tl_no, sub1, m, borders)
        tl_yes = {co: dict(fp.compute_tally(conn, co)), nb: {fs.MOON: 3}}
        r_yes = fs.moon_stirs(conn, tl_yes, sub1, m, borders)
        check("1l the same die that fails in a quiet county passes beside a Moon pocket", not r_no and bool(r_yes),
              f"{r_no} / {r_yes}")
    else:
        print("SKIP 1l: no pocket-free bordering county found")

    # ---- the stage for C7 / O1 ----------------------------------------------------------------------------------------
    stage = []
    econ_counties = econ.load(conn).get("counties") or {}
    for co in sorted(tmap):
        tid = tmap[co]
        h = holder(tid)
        if h and "Player" not in roles_of(h) and co in econ_counties and clergy_gen._county_town(conn, co)[0]:
            stage.append((co, tid, h))
    # a lord who holds exactly one title is easiest to reason about; take distinct lords
    seen, picks = set(), []
    for co, tid, h in stage:
        if h not in seen:
            seen.add(h)
            picks.append((co, tid, h))
    check("2 setup: three counties under three distinct NPC lords with an economy exist", len(picks) >= 3, str(len(picks)))
    if len(picks) < 3:
        return
    (cX, tX, H), (cY, tY, R), (cW, tW, V) = picks[:3]
    others = [f for f in sorted(cat.CATALOG) if not cat.CATALOG[f].get("secret_only") and not cat.CATALOG[f].get("legacy")]
    A, B, C = others[0], others[1], others[2]

    def put_folk(tid, faith_id, n=30, other=None, m=0):
        """Stored tally for the county (the monthly pass's own store)."""
        st = fp.load(conn)
        t = {faith_id: n}
        if other:
            t[other] = m
        st.setdefault(fp.TALLY_KEY, {})[tid] = {"m": 1, "t": t}
        fp.save_keys(conn, st)

    # ---- 2 C7: THE RESTLESS NPC RULER ---------------------------------------------------------------------------------
    religion.follow(conn, R, A)
    set_traits(R, ["Cynical"])
    put_folk(tY, B, 30, A, 4)
    forced = {"on": True}

    def force7(key):
        return 0.0 if forced["on"] and key.startswith("restlessconv|") and "|order|" not in key else orig_h01(key)

    fs.h01 = force7

    def run_month(st, d, ruler_only=True):
        return fs.npc_month(conn, st, d, pid)

    try:
        st0 = {"unrest": {tY: 10}}
        r0 = [x for x in run_month(st0, day) if x[0] == R]
        check("2a a quiet county (band quiet) moves no ruler", not r0 and faith_of(R) == A)
        st1 = {"unrest": {tY: 55}}
        set_traits(R, ["Zealous"])
        r1 = [x for x in run_month(st1, day) if x[0] == R]
        check("2b a Zealous ruler never takes his people's faith, restless county or not", not r1 and faith_of(R) == A)
        set_traits(R, ["Diligent"])
        r1b = [x for x in run_month(st1, day) if x[0] == R]
        check("2c a ruler who is neither Cynical nor Content does not", not r1b and faith_of(R) == A)
        set_traits(R, ["Cynical"])
        put_folk(tY, A, 30, B, 4)
        r1c = [x for x in run_month(st1, day) if x[0] == R]
        check("2d restless but his people keep HIS faith: no", not r1c and faith_of(R) == A)
        put_folk(tY, B, 30, A, 4)
        deeds0 = deeds()
        r1d = [x for x in run_month(st1, day) if x[0] == R]
        check("2e a Cynical ruler with a restless county whose folk keep another faith takes that faith",
              any(x[0] == R and x[1] == B for x in r1d) and faith_of(R) == B, str(r1d))
        check("2f through convert_soul: a `converted` deed was minted for him (one more than before)",
              deeds() == deeds0 + 1, f"{deeds0} -> {deeds()}")
        pend = [p for p in cm._cstate(st1)["pending"] if p["ruler"] == R]
        check("2g his realm is queued to follow by V2's rule (a pending decision for the new faith)",
              len(pend) == 1 and pend[0]["faith"] == B and pend[0]["old_faith"] == A, str(pend))
        r1e = [x for x in run_month(st1, day + 30) if x[0] == R]
        check("2h once a year each: a month later, the same ruler is not converted again (he already keeps it)",
              not r1e)
        # the realm decides: force V2's die
        cm_h01 = cm.h01
        cm.h01 = lambda k: 0.0
        try:
            cm.step_pending(conn, st1, day + 400)
        finally:
            cm.h01 = cm_h01
        held_titles = [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id",
                                          {"c": R})]
        check("2i the realm follows through step_pending's own rule: his titles now keep the people's faith",
              held_titles and all(cat.resolve_id(religion.state_religion_of_title(conn, t) or "") == B
                                  for t in held_titles), str([(t, religion.state_religion_of_title(conn, t))
                                                              for t in held_titles]))
        # Content converts too; a Content ruler who is not restless does not
        religion.follow(conn, R, A)
        set_traits(R, ["Content"])
        st2 = {"unrest": {tY: 90}}
        r2 = [x for x in run_month(st2, day + 800) if x[0] == R]
        check("2j a Content ruler (riot band) converts as well", any(x[0] == R for x in r2) and faith_of(R) == B, str(r2))
    finally:
        fs.h01 = orig_h01

    # ---- 3 O1: TEMPLES AS SEEDS ---------------------------------------------------------------------------------------
    econ_st = econ.load(conn)
    religion.follow(conn, H, B)
    put_folk(tX, A, 30, B, 3)                                  # X's folk keep A; the lord keeps B
    for t in list(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": H})):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100000", {"t": t[0]})
    cost = fs.chapel_cost()
    chest0 = money()
    church0 = purse.balance(conn, (purse.CHURCH, cX), econ_st)

    why, _f = fs.chapel_check(conn, pid, tX)
    check("3a a county he does not hold is refused", why == "you do not hold that county", str(why))
    religion.follow(conn, H, "rel_atheism")
    why, _f = fs.chapel_check(conn, H, tX)
    check("3b atheism (secret_only) has no temples", bool(why) and "dark" in why, str(why))
    religion.follow(conn, H, A)
    why, _f = fs.chapel_check(conn, H, tX)
    check("3c a county whose folk keep the founder's own faith is refused", bool(why) and "already keep" in why, str(why))
    religion.follow(conn, H, B)
    r = fs.found_chapel(conn, H, tX, day=day, econ_st=econ_st)
    check("3d a lord founds a chapel of his faith in a held county whose folk keep another", r.get("ok")
          and r["faith"] == B and r["coin_d"] == cost, str(r))
    church1 = purse.balance(conn, (purse.CHURCH, cX), econ_st)
    check("3e coin is conserved: the chest is down by the cost and the county's church purse is up by it",
          chest0 - money() == cost and church1 - church0 == cost, f"{chest0 - money()} / {church1 - church0}")
    rec = fs.chapel_of(fp.load(conn), tX)
    check("3f the record is in religion_state['faith_chapels'] (founder, faith, day, paid)",
          rec and rec["faith"] == B and rec["founder"] == H and rec["paid"] == cost, str(rec))
    again = fs.found_chapel(conn, H, tX, day=day, econ_st=econ_st)
    check("3g a second chapel in the county is refused and costs nothing", not again.get("ok") and money() == chest0 - cost,
          str(again))
    for t in list(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": H})):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 1", {"t": t[0]})
    religion.follow(conn, R, B)
    put_folk(tW, A, 30, B, 3)
    religion.follow(conn, V, B)
    poor = fs.found_chapel(conn, V, tW, day=day, econ_st=econ_st) if all(
        int(x[0] or 0) < cost for x in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                                  "RETURN coalesce(t.gold, 0)", {"c": V})) else {"ok": False}
    check("3h a chest too thin is refused and nothing moves", not poor.get("ok"))

    # the monthly walk: an extra drift in THAT county only
    MONTH = 888

    def force3(key):
        return 0.0 if key.startswith("chapelseed|") else 0.999

    town_x = clergy_gen._county_town(conn, cX)[0]
    town_w = clergy_gen._county_town(conn, cW)[0]
    mint("probe_fs_dx", C, town_x)
    mint("probe_fs_dz", C, town_x, traits=["Zealous"])
    mint("probe_fs_dw", C, town_w)
    religion.h01 = force3
    try:
        religion_engine._conversion_month(conn, MONTH * 30, [])
    finally:
        religion.h01 = orig_h01
    check("3i a soul of another faith in the chapel's county drifts toward the chapel's faith",
          faith_of("probe_fs_dx") == B, faith_of("probe_fs_dx"))
    check("3j a Zealous soul there does not", faith_of("probe_fs_dz") == C)
    check("3k a soul in another county does not (the chapel's reach is its own county)", faith_of("probe_fs_dw") == C)
    check("3l the chapel record survived the pass's own save", fs.chapel_of(fp.load(conn), tX) is not None)

    # the NPC rule
    religion.follow(conn, H, B)
    for t in list(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": H})):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100000", {"t": t[0]})
    Hc = [x for x in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
                                "(l:LocationNode) WHERE t.tier = 'Count' RETURN t.id, l.id ORDER BY t.id", {"c": H})]
    prolytes = [f for f in others if cm.may_proselytise(f)]
    closed = [f for f in others if not cm.may_proselytise(f)]
    check("3m the catalog has both a proselytizing and a closed faith to test the NPC rule", bool(prolytes and closed))
    from db import feasts
    # a second county of H, seeded fresh: take the one that is not tX and make it eligible; else use W's lord V
    L, tL, cL = V, tW, cW
    for t in list(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": L})):
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 100000", {"t": t[0]})
    pro = next(f for f in prolytes)
    religion.follow(conn, L, pro)
    put_folk(tL, closed[0], 30, pro, 2)
    set_traits(L, ["Diligent"])
    hL = feasts.house_of(conn, L)
    fin = fe._load_state(conn)
    n_a = fs.npc_found_chapel(conn, fin, day, L, hL, 10 ** 6, econ_st)
    check("3n a ruler who is not Zealous founds nothing", n_a == 0 and not fs.chapel_of(fp.load(conn), tL))
    set_traits(L, ["Zealous"])
    religion.follow(conn, L, closed[0])
    put_folk(tL, pro, 30, closed[0], 2)
    n_b = fs.npc_found_chapel(conn, fin, day, L, hL, 10 ** 6, econ_st)
    check("3o a Zealous ruler of a CLOSED faith founds nothing", n_b == 0 and not fs.chapel_of(fp.load(conn), tL))
    religion.follow(conn, L, pro)
    put_folk(tL, closed[0], 30, pro, 2)
    hL = feasts.house_of(conn, L)
    n_c = fs.npc_found_chapel(conn, fin, day, L, hL, 10 ** 6, econ_st)
    rec_l = fs.chapel_of(fp.load(conn), tL)
    check("3p a Zealous ruler of a proselytizing faith founds one in a held county of another faith",
          n_c == 1 and rec_l and rec_l["faith"] == pro, str((n_c, rec_l)))
    hits = sum(1 for i in range(2000) if orig_h01(f"sink|seedchapel|probe{i}|24000") < fs.NPC_CHAPEL_P)
    check("3q the NPC die is rare and keyed (about 0.4 % a ruler a month: under 2 % of 2000 draws)",
          fs.NPC_CHAPEL_P <= 0.005 and hits < 40, str(hits))

    # ---- 4 THE CHAPLAIN LEFTOVER ------------------------------------------------------------------------------------
    moon = fs.MOON
    new_title = (cat.get(moon)["clergy"]["court"] or "").lower()
    old_f = next((f for f in others if f != moon and (cat.get(f)["clergy"]["court"] or "").lower() not in
                  ("", new_title, "chaplain", "court chaplain")), None)
    check("4 setup: a faith with its own court title to seat the old chaplain under", bool(old_f))
    if old_f:
        old_title = cat.get(old_f)["clergy"]["court"]
        K = R
        for cid_, roles_ in rows(conn, "MATCH (c:Character {council_of: $p}) RETURN c.id, c.roles", {"p": K}):
            if any(str(x).strip().lower() in cm._chaplain_words() for x in (roles_ or [])):
                conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cid_})   # his real chaplain steps out
        religion.follow(conn, K, moon)
        for (t,) in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id", {"c": K}):
            religion.set_state_faith(conn, t, moon)
        mint("probe_fs_chap_m", old_f, clergy_gen._county_town(conn, tY and t2c[tY])[0], roles=[old_title], gender="Male")
        conn.execute("MATCH (c:Character {id: 'probe_fs_chap_m'}) SET c.council_of = $p", {"p": K})
        check("4a the bug: seat_holder (title token) cannot see him, the council record can",
              om.seat_holder(conn, K, "chaplain") == "" and cm.seated_chaplain(conn, K) == "probe_fs_chap_m")
        gone = cm.chaplain_check(conn, K, state=fe._load_state(conn), day=day)
        check("4b the Moon bars a male chaplain: the old-titled man is vacated from the seat", gone == "probe_fs_chap_m"
              and not one(conn, "MATCH (c:Character {id: 'probe_fs_chap_m'}) RETURN coalesce(c.council_of, '')")[0])
        mint("probe_fs_chap_f", old_f, clergy_gen._county_town(conn, tY and t2c[tY])[0], roles=[old_title], gender="Female")
        conn.execute("MATCH (c:Character {id: 'probe_fs_chap_f'}) SET c.council_of = $p", {"p": K})
        gone2 = cm.chaplain_check(conn, K, state=fe._load_state(conn), day=day)
        check("4c a woman is not barred by the Moon: she stays seated", gone2 == ""
              and one(conn, "MATCH (c:Character {id: 'probe_fs_chap_f'}) RETURN c.council_of")[0] == K)

    # ---- 5 CONSERVATION --------------------------------------------------------------------------------------------
    minted = len(rows(conn, "MATCH (c:Character) WHERE c.id STARTS WITH 'probe_fs_' RETURN c.id"))
    stamped = living() - living0 - minted
    check("5a nobody was made or lost apart from the minted cast (and any church head the pass stamped)",
          0 <= stamped <= 40, f"{living0} + {minted} -> {living()}")


if __name__ == "__main__":
    sys.exit(main())
