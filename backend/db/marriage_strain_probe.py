"""
marriage_strain_probe.py - MARRIAGE UNDER STRAIN, P3 (db/marriage_strain.py: who ends a marriage, and when).

Verifies, on a world COPY with a cast minted on it (the weekly pass is run directly, week by week):
 A. COLD IS NOT ENOUGH. Hatred without a known grievance, a grievance without hatred, opinion without
    trust: none ever ends a marriage (60 weeks).
 B. HATRED + A KNOWN GRIEVANCE ends it, by each faith's own door: the get (Orthodox) and the easy
    declaration (Norse), the Sunni husband's repudiation, the Catholic annulment (40 piety + 5 pounds to the
    church, paid exactly as the player's petition pays). A Catholic without the piety, without the coin, or
    a Zealous one ENDURES. The week it ends is the keyed die's week (deterministic: no randomness).
    A rumour is no grievance; a lawful concubine is no affair.
 C. KHUL'. A Sunni wife asks her blood family head: his refusal HOLDS (the dowry stays at stake), his yes
    dissolves with how='khul' and the dowry is forfeit; a titleholder wife (or one with no kin) needs no
    permission; a head who is a prisoner passes the question to the next free adult kin, a child head to
    his regent; when the one to answer is the PLAYER a pending request is left and nothing is decided.
 D. CONCUBINES both ways: an NPC patron who hates one (+ a grievance) puts her aside; a concubine who hates
    her patron asks, his refusal holds, his yes puts her aside; the PLAYER patron gets a pending request.
 E. THE PLAYER. He is never the deciding soul; an NPC spouse of his may end it (a deed, no notice).
 F. THE POISON MOTIVE (plot_keep): dropped where a divorce road is open to the spouse (unless Ambitious /
    Callous / the death pays him), kept where the road is shut (a Catholic who cannot pay).
 G. THE KEEP: the reaction_lane kind 'marriage' is registered, queued for an enriched soul in the bubble
    only when its prompt is written, answered by the soul's own act, and the rules answer stands on stale.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe marriage_strain_probe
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

import tick_engine  # noqa: E402,F401
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []
WEEKS = 60

_N = [0]


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def main():
    work = tempfile.mkdtemp(prefix="marriage_strain_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "marriage_strain_probe"))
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
    from db import alliances, deeds, dungeon as dg, household_roles as hr, lieges, marriage_end as me
    from db import marriage_strain as ms, noble_travel as nt, plot_keep, portions, reaction_lane as rl
    from db import religion, religion_mechanics as rm, econ, regency
    from db.placeholder_generator import insert_placeholder_char
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    import travel_api
    engine = RouteEngine(conn)
    nt.configure(conn, engine)
    travel_api.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    try:
        dg.ensure_schema(conn)
    except Exception as exc:
        print(f"dungeon schema: {exc}")
    deeds.configure(conn)
    rm.ensure_schema(conn)
    pid = lieges.player_id(conn)
    w_ord, _w_date = econ.world_date(conn)
    today = w_ord + 5
    base = today + ((ms.WEEK_DAY - today) % 7)          # the first day of the weekly pass (day_ord % 7 == 5)
    state = {"base": base}

    courts, seen = [], set()
    for cid, _n, _t in sorted(nt._rulers(), key=lambda r: r[0]):
        f = nt._fort_of(cid)
        if f and cid != pid and f not in seen:
            seen.add(f)
            courts.append((cid, f))
    check("0 setup: the world offers three NPC courts in distinct forts", len(courts) >= 3, str(len(courts)))
    if len(courts) < 3:
        return
    (lordA, fortA), (lordB, fortB), (lordD, fortD) = courts[0], courts[1], courts[2]

    # ------------------------------------------------------------------ fixtures
    def mint(gender, tag, fort=fortA, gold=0, faith="rel_orthodox", piety=50, traits=(), age_year=1030, noble=True):
        _N[0] += 1
        cid = f"ch_mstr{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag} {_N[0]}", datetime.date(age_year, 3, 1), gender,
                                is_noble=noble, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.piety = $p, c.visible_traits = $t",
                     {"c": cid, "g": int(gold), "p": int(piety), "t": list(traits)})
        if fort:
            place(cid, fort)
        religion.follow(conn, cid, faith)
        return cid

    def place(cid, fort):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": fort})

    def marry(a, b, dowry=0, wed=None):
        wed = wed or datetime.date(1060, 5, 1)
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                         "CREATE (p)-[:MARRIED_TO {matrilineal: false, dowry: $d, dowry_from: '', dowry_to: '', "
                         "wed: $w}]->(q)", {"x": x, "y": y, "d": dowry, "w": wed})

    def concubine(k, p, since=None):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                     "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)",
                     {"k": k, "p": p, "d": since or datetime.date(1061, 1, 1)})

    def child_of(kid, parent):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) CREATE (k)-[:IS_CHILD_OF]->(p)",
                     {"k": kid, "p": parent})

    def setrel(a, b, table, score):
        if one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": int(score)})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(b)", {"a": a, "b": b, "s": int(score)})

    def hate(a, b, op=-60, tr=-40):
        setrel(a, b, "OPINION_OF", op)
        setrel(a, b, "TRUST_OF", tr)

    def affair_known(wronged, doer, tag):
        lover = mint("Male" if _gender(conn, doer) == "Female" else "Female", "Lover" + tag)
        did = deeds.record(conn, "intimacy", doer, partner_ids=[lover], minute=today * 1440, crime_key="",
                           deed_id=f"deed_mstr_aff_{tag}")
        deeds.learn(conn, wronged, did, "told", today * 1440, feel=False, queue=False)
        return did

    def poison_known(victim, doer, tag):
        did = deeds.record(conn, "poison", doer, victim_id=victim, minute=today * 1440, crime_key="",
                           deed_id=f"deed_mstr_poi_{tag}")
        deeds.learn(conn, victim, did, "told", today * 1440, feel=False, queue=False)
        return did

    def married(a, b):
        return bool(one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                        {"a": a, "b": b}))

    def concubine_of(k, p):
        return bool(one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->(p:Character {id: $p}) RETURN k.id",
                        {"k": k, "p": p}))

    def gold(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0]) if r else 0

    def piety(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": cid})
        return int(r[0]) if r else 0

    def deed_kind_of(actor, kind):
        r = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
                      "WHERE d.kind = $k RETURN d.id ORDER BY d.id", {"c": actor, "k": kind})
        return r[0] if r else None

    def run_weeks(n, until=None, start=0):
        """Run the weekly pass for n weeks from week `start`; stop once until() holds. -> weeks run."""
        for k in range(start, start + n):
            ms.weekly(conn, base + 7 * k, [], {})
            if until is not None and until():
                return k + 1
        return start + n

    def predicted_week(ini, other, kind="marriage", n=WEEKS):
        """The first week the keyed die hits - no randomness anywhere (the probe recomputes it)."""
        p = ms.weekly_p(conn, ini, other, kind)
        for k in range(n):
            wk = (base + 7 * k) // 7
            if ms._h01(f"mstrain|{kind}|{ms._pair(ini, other)}|{ini}|{wk}") < p:
                return k + 1
        return None

    def req_status(kind, asker, other):
        return (ms.requests(conn).get(ms._req_id(kind, asker, other)) or {}).get("status")

    # =====================================================================================================
    print("\nA. cold is not enough")
    Ha, Wa = mint("Male", "HA", faith="rel_norse"), mint("Female", "WA", faith="rel_norse")
    marry(Ha, Wa)
    hate(Wa, Ha, -90, -90)                              # bitter, and no grievance at all
    e = ms.strain(conn, Wa, Ha)
    check("A1 hatred with no known grievance: hatred true, not eligible", e["hatred"] and not e["eligible"], str(e))
    Hb, Wb = mint("Male", "HB", faith="rel_norse"), mint("Female", "WB", faith="rel_norse")
    marry(Hb, Wb)
    affair_known(Wb, Hb, "b")
    setrel(Wb, Hb, "OPINION_OF", -10)
    setrel(Wb, Hb, "TRUST_OF", -10)
    e = ms.strain(conn, Wb, Hb)
    check("A2 a known grievance with no hatred: not eligible (regard only mildly sour)", not e["eligible"], str(e))
    Hc, Wc = mint("Male", "HC", faith="rel_norse"), mint("Female", "WC", faith="rel_norse")
    marry(Hc, Wc)
    affair_known(Wc, Hc, "c")
    setrel(Wc, Hc, "OPINION_OF", -90)
    setrel(Wc, Hc, "TRUST_OF", -10)
    e = ms.strain(conn, Wc, Hc)
    check("A3 opinion hatred but trust still above the line: not eligible", e["hatred"] is False and not e["eligible"], str(e))
    # a rumour about him (ALLEGED_IN, not INVOLVED_IN) is no grievance; the wife's own lover is lawful
    Hd, Wd = mint("Male", "HD", faith="rel_norse"), mint("Female", "WD", faith="rel_norse")
    Cd = mint("Female", "CD")
    marry(Hd, Wd)
    concubine(Cd, Hd)
    did_lawful = deeds.record(conn, "intimacy", Hd, partner_ids=[Cd], minute=today * 1440, crime_key="",
                              deed_id="deed_mstr_lawful_d")
    deeds.learn(conn, Wd, did_lawful, "told", today * 1440, feel=False, queue=False)
    hate(Wd, Hd)
    e = ms.strain(conn, Wd, Hd)
    check("A4 lying with his own concubine is no affair: no grievance", e["hatred"] and not e["eligible"], str(e))
    n_end = run_weeks(WEEKS)
    check("A5 sixty weeks of the weekly pass: none of the four marriages ends",
          all(married(a, b) for a, b in ((Ha, Wa), (Hb, Wb), (Hc, Wc), (Hd, Wd))))

    # =====================================================================================================
    print("\nB. hatred + a known grievance ends it, by each faith's door")
    st = {}
    for tag, faith, hg, wg, extra in (
            ("orth", "rel_orthodox", 0, 0, {}), ("norse", "rel_norse", 0, 0, {}),
            ("jew", "rel_jewish", 0, 0, {}), ("sisters", "rel_matriarchal", 0, 0, {})):
        H, W = mint("Male", "H" + tag, faith=faith), mint("Female", "W" + tag, faith=faith)
        marry(H, W)
        affair_known(W, H, tag)
        hate(W, H)
        e = ms.strain(conn, W, H)
        check(f"B1 {tag}: eligible once he has wronged her and she hates him", e["eligible"], str(e))
        pw = predicted_week(W, H)
        st[tag] = (H, W, pw)
    n = run_weeks(WEEKS, until=lambda: all(not married(H, W) for H, W, _p in st.values()))
    for tag, (H, W, pw) in st.items():
        check(f"B2 {tag}: the marriage is ended, by the get / the easy declaration",
              not married(H, W) and not married(W, H) and bool(deed_kind_of(W, "divorce")))
        wk_end = _ended_week(conn, W, H, base)
        check(f"B2b {tag}: it ended in the keyed die's week (deterministic)", wk_end == pw, f"{wk_end} vs {pw}")

    # the Sunni husband repudiates (HE hates HER: she is the doer)
    Hs, Ws = mint("Male", "Hsun", faith="rel_sunni"), mint("Female", "Wsun", faith="rel_sunni")
    marry(Hs, Ws)
    affair_known(Hs, Ws, "sun")
    hate(Hs, Ws)
    run_weeks(WEEKS, until=lambda: not married(Hs, Ws))
    check("B3 a Sunni husband repudiates (a 'repudiation' deed)", not married(Hs, Ws) and bool(deed_kind_of(Hs, "repudiation")))

    # the Catholic: annulment costs 40 piety + 5 pounds to the church
    Hk, Wk = mint("Male", "Hcat", faith="rel_catholic", gold=5000, piety=80), mint("Female", "Wcat", faith="rel_catholic")
    marry(Hk, Wk)
    affair_known(Hk, Wk, "cat")
    hate(Hk, Wk)
    g0, p0 = gold(Hk), piety(Hk)
    run_weeks(WEEKS, until=lambda: not married(Hk, Wk))
    check("B4 a Catholic with the piety and the coin: annulment (an 'annulment' deed)",
          not married(Hk, Wk) and bool(deed_kind_of(Hk, "annulment")))
    check("B4b he paid 40 piety and 5 pounds to the church (plus the 25% settlement to her)",
          piety(Hk) == p0 - rm.ANNUL_COST and g0 - gold(Hk) >= rm.ANNUL_GOLD,
          f"piety {p0}->{piety(Hk)} gold {g0}->{gold(Hk)}")
    for tag, kw in (("poor in piety", dict(gold=5000, piety=20)), ("poor in coin", dict(gold=100, piety=80)),
                    ("a zealot", dict(gold=5000, piety=80, traits=["Zealous"]))):
        H, W = mint("Male", "Hc", faith="rel_catholic", **kw), mint("Female", "Wc", faith="rel_catholic")
        marry(H, W)
        affair_known(H, W, "c" + tag[:3])
        hate(H, W)
        run_weeks(WEEKS)
        check(f"B5 a Catholic {tag} ENDURES (the road is shut)", married(H, W) and not ms.door(conn, H, W)["open"])

    # =====================================================================================================
    print("\nC. khul'")
    # the wife's blood head: lordD, her father; her husband a Sunni man; a dowry at stake
    def sunni_wife(tag, father=lordD, dowry=0, hus_gold=500):
        H, W = mint("Male", "Hk" + tag, faith="rel_sunni", gold=hus_gold), mint("Female", "Wk" + tag, faith="rel_sunni")
        if father:
            child_of(W, father)
        marry(H, W, dowry=dowry)
        poison_known(W, H, "k" + tag)                      # HE poisoned HER: her grievance
        hate(W, H)
        return H, W

    Hr, Wr = sunni_wife("ref", dowry=2400)
    head, why = portions.blood_house_head_of(conn, Wr)
    check("C1 setup: her blood head is her father", head == lordD, f"{head} {why}")
    giver, role = ms.permission_giver(conn, Wr, Hr)
    check("C1b permission_giver names the head", (giver, role) == (lordD, "head"), f"{giver} {role}")
    setrel(lordD, Wr, "OPINION_OF", -100)
    setrel(lordD, Hr, "OPINION_OF", 100)
    p_no = ms.khul_yes_p(conn, lordD, Wr, Hr)
    check("C2 he loves the husband's house and the dowry is 10 pounds: the odds of yes are at the floor", p_no <= 0.06, str(p_no))
    g_w, g_h = gold(Wr), gold(Hr)
    run_weeks(40)
    check("C3 his refusal HOLDS: still married after 40 weeks, the refusal on file",
          married(Hr, Wr) and req_status("khul", Wr, Hr) == "refused", str(ms.requests(conn)))
    # he relents? the hold stands - a year, not a week
    Hy, Wy = sunni_wife("yes", dowry=2400)
    setrel(lordD, Wy, "OPINION_OF", 100)
    setrel(lordD, Hy, "OPINION_OF", -100)
    check("C4 a father who loves her and hates the husband: the odds of yes are high",
          ms.khul_yes_p(conn, lordD, Wy, Hy) >= 0.5, str(ms.khul_yes_p(conn, lordD, Wy, Hy)))
    gw0, gh0 = gold(Wy), gold(Hy)
    run_weeks(WEEKS, until=lambda: not married(Hy, Wy))
    check("C5 his yes dissolves it as a khul' (deed 'khul', the reason recorded)",
          not married(Hy, Wy) and bool(deed_kind_of(Wy, "khul"))
          and (one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]->(b:Character {id: $b}) RETURN r.reason",
                   {"a": Wy, "b": Hy}) or [""])[0] == "khul")
    check("C5b the dowry is forfeit and no settlement moves (khul' pays nothing back)",
          gold(Wy) == gw0 and gold(Hy) == gh0, f"{gw0}->{gold(Wy)} {gh0}->{gold(Hy)}")
    # a husband who is not Sunni-faithed cannot be asked this: the Orthodox wife has the get (section B)

    # a titleholder wife needs no permission; one with no kin decides alone
    fem_head = one(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE h.gender = 'Female' "
                         "AND coalesce(h.is_dead, false) = false AND NOT 'Player' IN h.roles RETURN h.id ORDER BY h.id")
    if fem_head:
        Wt = fem_head[0]
        Ht = mint("Male", "Hti", faith="rel_sunni")
        check("C6 a titleholder wife is her own head: no permission", ms.permission_giver(conn, Wt, Ht) == (Wt, "self"),
              str(ms.permission_giver(conn, Wt, Ht)))
    else:
        orig = portions.blood_house_head_of
        Wt = mint("Female", "Wti", faith="rel_sunni")
        portions.blood_house_head_of = lambda c, x: (x, "") if x == Wt else orig(c, x)
        try:
            Ht = mint("Male", "Hti", faith="rel_sunni")
            check("C6 a titleholder wife is her own head: no permission (the world has no woman holding a title; "
                  "the head read is stubbed)", ms.permission_giver(conn, Wt, Ht) == (Wt, "self"))
        finally:
            portions.blood_house_head_of = orig
    Wo, Ho = mint("Female", "Worphan", faith="rel_sunni"), mint("Male", "Horphan", faith="rel_sunni")
    marry(Ho, Wo)
    poison_known(Wo, Ho, "orph")
    hate(Wo, Ho)
    check("C7 a wife with no blood kin at all decides alone", ms.permission_giver(conn, Wo, Ho) == (Wo, "alone"),
          str(ms.permission_giver(conn, Wo, Ho)))
    run_weeks(WEEKS, until=lambda: not married(Ho, Wo))
    check("C7b ... and the khul' goes through with no request on file",
          not married(Ho, Wo) and req_status("khul", Wo, Ho) is None)

    # a head who is a prisoner passes the question to the next free adult kin; a child head to his regent
    brother = mint("Male", "Bro", faith="rel_sunni", age_year=1035)
    Hp, Wp = mint("Male", "Hp", faith="rel_sunni"), mint("Female", "Wp", faith="rel_sunni")
    child_of(Wp, lordD)
    child_of(brother, lordD)
    orig_held = ms._held
    ms._held = lambda c, x: True if x == lordD else orig_held(c, x)
    try:
        g2, r2 = ms.permission_giver(conn, Wp, Hp)
        g_, = (portions._graph(conn),)
        up_, down_ = portions._updown(g_)
        kin_line = portions.line_of(up_, down_, Wp)
        check("C8 the head is a prisoner: the nearest free adult blood kin answers (her mother or a sibling - "
              "in her line of blood, not the head, not herself, not her descendant)",
              r2 == "kin" and g2 in kin_line and kin_line[g2][0] > 0 and g2 not in (lordD, Wp), f"{g2} {r2}")
        check("C8b ... and the nearest of them is chosen by (distance, id), deterministically",
              ms.permission_giver(conn, Wp, Hp) == (g2, r2))
    finally:
        ms._held = orig_held
    reg_cid = mint("Male", "Regent", faith="rel_sunni", age_year=1020)
    orig_age, orig_reg = deeds.age_now, regency.regent_of
    deeds.age_now = lambda c, x, at_date=None: 9 if x == lordD else orig_age(c, x)
    regency.regent_of = lambda c, x: {"regent_cid": reg_cid, "reason": "minor"} if x == lordD else orig_reg(c, x)
    try:
        g3, r3 = ms.permission_giver(conn, Wp, Hp)
        check("C9 the head is a child: his regent answers", (g3, r3) == (reg_cid, "regent"), f"{g3} {r3}")
    finally:
        deeds.age_now, regency.regent_of = orig_age, orig_reg

    # the player as the one to answer
    if pid:
        Hq, Wq = sunni_wife("pl", father=None, dowry=0)
        child_of(Wq, pid)
        check("C10 setup: the player is her blood head", portions.blood_house_head_of(conn, Wq)[0] == pid,
              str(portions.blood_house_head_of(conn, Wq)))
        run_weeks(WEEKS, until=lambda: req_status("khul", Wq, Hq) == "pending")
        check("C10b the player's pending request is left, nothing is decided for him",
              married(Hq, Wq) and req_status("khul", Wq, Hq) == "pending"
              and any(r["asker"] == Wq for r in ms.pending_for(conn, pid)))
        run_weeks(20, start=WEEKS)
        check("C10c ... and it stays pending, one record, while the weeks pass",
              married(Hq, Wq) and len([1 for r in ms.requests(conn).values() if r["asker"] == Wq]) == 1)
        res = ms.answer_request(conn, ms._req_id("khul", Wq, Hq), True, base + 7 * 90)
        check("C10d the player's yes (P4's chip) dissolves it as khul'", res.get("result") == "ended" and not married(Hq, Wq))
        Hq2, Wq2 = sunni_wife("pl2", father=None, dowry=0)
        child_of(Wq2, pid)
        run_weeks(WEEKS, until=lambda: req_status("khul", Wq2, Hq2) == "pending")
        res = ms.answer_request(conn, ms._req_id("khul", Wq2, Hq2), False, base + 7 * 90)
        check("C10e the player's no files a refusal that holds", res.get("result") == "refused"
              and married(Hq2, Wq2) and req_status("khul", Wq2, Hq2) == "refused")

    # =====================================================================================================
    print("\nD. concubines")
    Pn = mint("Male", "PatN", faith="rel_norse")
    Kn = mint("Female", "ConN", faith="rel_norse")
    concubine(Kn, Pn)
    poison_known(Pn, Kn, "dpat")                           # she poisoned him: his grievance
    hate(Pn, Kn)
    pw = predicted_week(Pn, Kn, "patron_puts")
    run_weeks(WEEKS, until=lambda: not concubine_of(Kn, Pn))
    check("D1 an NPC patron who hates her and has a grievance puts her aside",
          not concubine_of(Kn, Pn) and me.was_put_aside_by(conn, Kn, Pn) and bool(deed_kind_of(Pn, "concubine_put_aside")))
    # he is cold to her, no grievance: stays
    Pc, Kc = mint("Male", "PatC", faith="rel_norse"), mint("Female", "ConC", faith="rel_norse")
    concubine(Kc, Pc)
    hate(Pc, Kc, -95, -95)
    run_weeks(WEEKS)
    check("D2 a patron who merely hates her (no wrong known) keeps her", concubine_of(Kc, Pc))
    # she asks: his regard and the children hold her
    Pa, Ka = mint("Male", "PatA", faith="rel_norse"), mint("Female", "ConA", faith="rel_norse")
    concubine(Ka, Pa)
    did_assault = deeds.record(conn, "assault", Pa, victim_id=Ka, minute=today * 1440, crime_key="", deed_id="deed_mstr_ass_a")
    deeds.learn(conn, Ka, did_assault, "told", today * 1440, feel=False, queue=False)
    hate(Ka, Pa)
    setrel(Pa, Ka, "OPINION_OF", 100)
    for i in range(3):
        kid = mint("Male", f"Kid{i}", age_year=1058)
        for parent in (Pa, Ka):
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) CREATE (p)-[:IS_PARENT_OF]->(k)",
                         {"p": parent, "k": kid})
    check("D3 a patron who dotes on her and has three children by her: odds at the floor",
          ms.release_yes_p(conn, Pa, Ka) <= 0.06, str(ms.release_yes_p(conn, Pa, Ka)))
    run_weeks(40)
    check("D3b her asking is refused and the refusal HOLDS", concubine_of(Ka, Pa) and req_status("release", Ka, Pa) == "refused")
    Py, Ky = mint("Male", "PatY", faith="rel_norse"), mint("Female", "ConY", faith="rel_norse")
    concubine(Ky, Py)
    did_a2 = deeds.record(conn, "assault", Py, victim_id=Ky, minute=today * 1440, crime_key="", deed_id="deed_mstr_ass_y")
    deeds.learn(conn, Ky, did_a2, "told", today * 1440, feel=False, queue=False)
    hate(Ky, Py)
    setrel(Py, Ky, "OPINION_OF", -100)
    check("D4 a patron who despises her lets her go readily", ms.release_yes_p(conn, Py, Ky) >= 0.5)
    run_weeks(WEEKS, until=lambda: not concubine_of(Ky, Py))
    check("D4b ... she is put aside (FORMER_CONCUBINE_OF)", not concubine_of(Ky, Py) and me.was_put_aside_by(conn, Ky, Py))
    if pid:
        Kp = mint("Female", "ConP", faith="rel_norse")
        concubine(Kp, pid)
        did_a3 = deeds.record(conn, "assault", pid, victim_id=Kp, minute=today * 1440, crime_key="", deed_id="deed_mstr_ass_p")
        deeds.learn(conn, Kp, did_a3, "told", today * 1440, feel=False, queue=False)
        hate(Kp, pid)
        run_weeks(WEEKS, until=lambda: req_status("release", Kp, pid) == "pending")
        check("D5 the PLAYER as patron: a pending request is left and he is not decided for",
              concubine_of(Kp, pid) and req_status("release", Kp, pid) == "pending")
        res = ms.answer_request(conn, ms._req_id("release", Kp, pid), True, base + 7 * 90)
        check("D5b his yes puts her aside", res.get("result") == "ended" and not concubine_of(Kp, pid))

    # =====================================================================================================
    print("\nE. the player")
    if pid:
        Hx = pid
        Wx = mint("Female", "WifeOfPlayer", faith="rel_norse")
        marry(Hx, Wx)
        pdid = poison_known(Wx, Hx, "plr")
        hate(Wx, Hx)
        hate(Hx, Wx)                                        # he hates her too and knows a wrong
        deeds.learn(conn, Hx, deeds.record(conn, "poison", Wx, victim_id=Hx, minute=today * 1440, crime_key="",
                                           deed_id="deed_mstr_plr2"), "told", today * 1440, feel=False, queue=False)
        check("E1 the player is never the deciding soul", ms.eligible_now(conn, Hx, Wx, "marriage") is None)
        run_weeks(WEEKS, until=lambda: not married(Wx, Hx))
        check("E2 his wife (NPC, eligible) ends it herself: the marriage is gone", not married(Wx, Hx))
        check("E3 and it is a deed - no notice written for him",
              bool(deed_kind_of(Wx, "divorce")))

    # =====================================================================================================
    print("\nF. the poison motive")
    Hm, Wm = mint("Male", "Hmot", faith="rel_orthodox"), mint("Female", "Wmot", faith="rel_orthodox")
    marry(Hm, Wm)
    setrel(Wm, Hm, "OPINION_OF", -60)
    check("F1 the Orthodox wife's road is OPEN (the get)", ms.road_open(conn, Wm, Hm))
    check("F2 ... so the 'marriage' motive is dropped", not plot_keep._marriage_motive_holds(conn, Wm, Hm, set(), False))
    check("F3 ... unless she is Ambitious", plot_keep._marriage_motive_holds(conn, Wm, Hm, {"Ambitious"}, False))
    check("F3b ... or Callous", plot_keep._marriage_motive_holds(conn, Wm, Hm, {"Callous"}, False))
    check("F4 ... or his death pays her", plot_keep._marriage_motive_holds(conn, Wm, Hm, set(), True))
    Hn, Wn = mint("Male", "Hshut", faith="rel_catholic", gold=10, piety=90), mint("Female", "Wshut", faith="rel_catholic", gold=10, piety=90)
    marry(Hn, Wn)
    check("F5 a Catholic who cannot pay: the road is SHUT", not ms.road_open(conn, Wn, Hn))
    check("F5b ... so the motive stays", plot_keep._marriage_motive_holds(conn, Wn, Hn, set(), False))
    # through the real candidate list
    setrel(Wm, Hm, "OPINION_OF", -60)
    setrel(Wn, Hn, "OPINION_OF", -60)
    cand_m = plot_keep.candidate_targets_for(conn, fortA, Wm, {"co_present": [{"cid": Hm}]}, pid or "")
    cand_n = plot_keep.candidate_targets_for(conn, fortA, Wn, {"co_present": [{"cid": Hn}]}, pid or "")
    mot = lambda lst, t: next((c["motives"] for c in lst if c["cid"] == t), None)   # noqa: E731
    check("F6 candidate_targets_for: no 'marriage' motive where the road is open",
          "marriage" not in (mot(cand_m, Hm) or []), str(mot(cand_m, Hm)))
    check("F6b ... and the motive where it is shut", "marriage" in (mot(cand_n, Hn) or []), str(mot(cand_n, Hn)))

    # =====================================================================================================
    print("\nG. the keep")
    check("G1 reaction_lane registers the kind 'marriage'", "marriage" in rl.KINDS)
    check("G2 the prompt text is written (Opus) and every act and wrong has its words",
          bool(rl.MARRIAGE_SYSTEM) and "{wrongs}" in rl.MARRIAGE_FACTS
          and all(rl.ACT_WORDS_MARRIAGE.values()) and all(rl.MARRIAGE_WRONG_WORDS.values())
          and all(rl.MARRIAGE_BOND_WORDS.values()) and all(rl.MARRIAGE_ROLE_WORDS.values()))
    Hg, Wg = mint("Male", "Hgk", faith="rel_orthodox"), mint("Female", "Wgk", faith="rel_orthodox")
    marry(Hg, Wg)
    affair_known(Wg, Hg, "g")
    hate(Wg, Hg)
    check("G3 with no prompt written the weekly pass never queues (the rules answer runs)", not ms._asks_the_soul(conn, Wg))
    # the queue path, with a stubbed prompt, a stubbed model and a soul in the bubble
    rl.reset()
    saved = (rl.MARRIAGE_SYSTEM, rl.model_available, rl.enriched, ms.in_bubble)
    rl.MARRIAGE_SYSTEM = "x"
    rl.model_available = lambda: True
    rl.enriched = lambda c, x: x == Wg
    ms.in_bubble = lambda c, x: x == Wg
    try:
        check("G4 an enriched eligible soul in the bubble is ASKED", ms._asks_the_soul(conn, Wg))
        ok = rl.request(conn, Wg, "marriage", {"soul": Wg, "other": Hg, "kind": "marriage", "week": 1}, base * 1440)
        check("G4b the request queues", ok and len(rl.pending(Wg)) == 1)
        pk = rl.KINDS["marriage"].build(conn, rl.pending(Wg)[0], base * 1440)
        check("G4c the packet carries the soul's own two acts, never a verdict on another",
              pk is not None and [k for k, _w in pk["acts"]] == ["end_marriage", "endure"] and pk["stances"] == [])
        got = rl.KINDS["marriage"].apply(conn, rl.pending(Wg)[0], {"act": "endure", "stance": "", "line": ""}, None)
        check("G5 the soul's 'endure' leaves the marriage standing", got["act"] == "endure" and married(Hg, Wg))
        got = rl.KINDS["marriage"].apply(conn, rl.pending(Wg)[0],
                                         {"act": "end_marriage", "stance": "", "line": ""}, {"now_min": base * 1440 + 800})
        check("G6 the soul's 'end_marriage' acts: dissolve through the door", got.get("result") == "ended" and not married(Hg, Wg), str(got))
    finally:
        rl.MARRIAGE_SYSTEM, rl.model_available, rl.enriched, ms.in_bubble = saved
        rl.reset()
    Hh, Wh = mint("Male", "Hgs", faith="rel_orthodox"), mint("Female", "Wgs", faith="rel_orthodox")
    marry(Hh, Wh)
    affair_known(Wh, Hh, "gs")
    hate(Wh, Hh)
    rl.KINDS["marriage"].on_stale(conn, {"payload": {"soul": Wh, "other": Hh, "kind": "marriage", "week": 1}}, base * 1440 + 900)
    check("G7 a stale entry: the RULES answer (end it) stands", not married(Hh, Wh))

    # =====================================================================================================
    print("\nH. determinism and cost")
    a1, a2 = ms.strain(conn, Wm, Hm), ms.strain(conn, Wm, Hm)
    check("H1 strain is a pure read: the same answer twice", a1 == a2)
    check("H2 the weekly pass off its day does nothing", ms.weekly(conn, base + 1, [], {})["ended"] == [])
    import time
    t0 = time.time()
    ms.weekly(conn, base + 7 * 200, [], {})
    check("H3 one weekly pass over the whole world is cheap (< 5 s)", time.time() - t0 < 5.0, f"{time.time() - t0:.2f}s")


def _gender(conn, cid):
    r = one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
    return r[0] if r else ""


def _ended_week(conn, a, b, base):
    """The week index (1-based) in which a marriage ended, from the deed's day in its id (…_<day_ord>)."""
    row = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) WHERE d.kind = 'divorce' "
                    "RETURN d.id ORDER BY d.id", {"c": a})
    if not row:
        return None
    day_ord = int(str(row[0]).rsplit("_", 1)[1])
    return (day_ord - base) // 7 + 1


if __name__ == "__main__":
    sys.exit(main())
