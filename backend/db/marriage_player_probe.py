"""
marriage_player_probe.py - MARRIAGE UNDER STRAIN, P4 (db/marriage_player.py: the player's side).

On a world COPY with a cast minted on it (the real player is re-faithed / re-sexed per section):
 A. END_MARRIAGE eligibility mirrors the doctrine both ways: 'easy' (either sex) and 'male_repudiation' (a
    husband) are offered; 'mutual_get' (Orthodox, Cathar, Atheism) and the Catholic annulment are NOT (they keep
    the cleric's faith_petition); a Sunni wife is not offered it (she seeks khul'); a non-spouse, a captive
    spouse and a lord under regency are refused with a reason; the piety the word costs is checked.
    Resolution goes through religion_mechanics.divorce -> marriage_end.dissolve on both channels, the piety is
    paid, and a second chip finds nobody wed.
 B. PUT_ASIDE_CONCUBINE: only his own concubine; marriage_end.put_aside; a second chip refused.
 C. ASK_KHUL: a Sunni wife player; the chip is on her blood head (permission_giver), not on her husband; the
    head's answer is the KEYED rule (khul_yes_p, nothing reads her words) both ways; a refusal holds a year (the
    chip is refused with its date); by letter the ask rides, the head reads it on arrival and an answer letter
    rides back; with none to ask (she is her own head) the chip is offered on her husband and ends it directly.
 D. THE PLAYER AS DECIDER: a pending khul' request / a concubine's release becomes (in his keep) a PETITION - the
    walk-up, on the docket with Grant it / Refuse it - whose answer is marriage_strain.answer_request; away from
    his keep a LETTER (instrument marriage_ask) rides, unknown to him until read, answered from the docket; a
    lapsed petition withdraws the request (no refusal on file).
 E. AGAINST THE PLAYER: his spouse (or patron) ends it -> the deed is NOT taught to him at mint, no memory is
    written for him, and the word is sent (in his keep the soul who ended it is the bearer; away, a letter);
    when the word lands he knows it. The bond he ends HIMSELF is known to him at once.
 F. DECLARE: declare_faith (only with a secret faith; once, and the chip is gone), declare_realm_faith (only a
    ruler whose public faith differs from the realm's); the self-acts read the player API serves.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe marriage_player_probe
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

import tick_engine  # noqa: E402,F401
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


_N = [0]


def main():
    work = tempfile.mkdtemp(prefix="marriage_player_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "marriage_player_probe"))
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
    from db import deeds, diplomacy as dp, dungeon as dg, lieges, marriage_end as me, marriage_player as mp
    from db import marriage_strain as ms, matters, noble_travel as nt, offer_eligibility as oe, offers
    from db import petitions, portions, regency, religion, religion_mechanics as rm, econ, word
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
    base = today + ((ms.WEEK_DAY - today) % 7)

    courts, seen = [], set()
    for cid, _n, _t in sorted(nt._rulers(), key=lambda r: r[0]):
        f = nt._fort_of(cid)
        if f and cid != pid and f not in seen:
            seen.add(f)
            courts.append((cid, f))
    check("0 setup: the world offers three NPC courts in distinct forts", len(courts) >= 3, str(len(courts)))
    if len(courts) < 3 or not pid:
        return
    (lordA, fortA), (lordB, fortB), (lordD, fortD) = courts[0], courts[1], courts[2]

    # ------------------------------------------------------------------ fixtures
    def mint(gender, tag, fort=fortA, gold=0, faith="rel_norse", piety=50, age_year=1030):
        _N[0] += 1
        cid = f"ch_mpl{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag}{'abcdefghij'[_N[0] % 10]}", datetime.date(age_year, 3, 1), gender,
                                is_noble=True, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.piety = $p", {"c": cid, "g": int(gold), "p": int(piety)})
        if fort:
            place(cid, fort)
        religion.follow(conn, cid, faith)
        return cid

    def place(cid, fort):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": fort})

    def marry(a, b, dowry=0):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                         "CREATE (p)-[:MARRIED_TO {matrilineal: false, dowry: $d, dowry_from: '', dowry_to: '', "
                         "wed: $w}]->(q)", {"x": x, "y": y, "d": dowry, "w": datetime.date(1060, 5, 1)})

    def unmarry(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x})-[r:MARRIED_TO]->(q:Character {id: $y}) DELETE r", {"x": x, "y": y})

    def concubine(k, p):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                     "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)", {"k": k, "p": p, "d": datetime.date(1061, 1, 1)})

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

    def hate(a, b):
        setrel(a, b, "OPINION_OF", -60)
        setrel(a, b, "TRUST_OF", -40)

    def poison_known(victim, doer, tag):
        did = deeds.record(conn, "poison", doer, victim_id=victim, minute=today * 1440, crime_key="",
                           deed_id=f"deed_mpl_poi_{tag}")
        deeds.learn(conn, victim, did, "told", today * 1440, feel=False, queue=False)
        return did

    def married(a, b):
        return bool(one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                        {"a": a, "b": b}))

    def is_concubine(k, p):
        return bool(one(conn, "MATCH (k:Character {id: $k})-[:CONCUBINE_OF]->(p:Character {id: $p}) RETURN k.id",
                        {"k": k, "p": p}))

    def piety(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": cid})
        return int(r[0]) if r else 0

    def former_reason(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[r:FORMER_SPOUSE_OF]->(b:Character {id: $b}) RETURN r.reason",
                {"a": a, "b": b})
        return r[0] if r else None

    def deed_of(kind, actor):
        r = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
                      "WHERE d.kind = $k RETURN d.id ORDER BY d.id", {"c": actor, "k": kind})
        return r[0] if r else None

    def knows(cid, did):
        return bool(did) and bool(one(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                                       {"c": cid, "d": did}))

    def mends(cid):
        return [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                                         "WHERE m.id STARTS WITH 'mem_mend_' RETURN m.id ORDER BY m.id", {"c": cid})]

    def req_status(kind, asker, other):
        return (ms.requests(conn).get(ms._req_id(kind, asker, other)) or {}).get("status")

    def ofr(target, kind, channel=None):
        return oe.one(conn, pid, target, kind, today=today)

    def as_player(gender, faith, pty=50):
        """Strip the real player's bonds and make him this sex / faith."""
        for tbl in ("MARRIED_TO", "CONCUBINE_OF", "FORMER_SPOUSE_OF", "FORMER_CONCUBINE_OF"):
            conn.execute(f"MATCH (a:Character {{id: $p}})-[r:{tbl}]->(:Character) DELETE r", {"p": pid})
            conn.execute(f"MATCH (:Character)-[r:{tbl}]->(a:Character {{id: $p}}) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gender = $g, c.piety = $pt, c.gold = 5000",
                     {"p": pid, "g": gender, "pt": int(pty)})
        religion.follow(conn, pid, faith)
        conn.execute("MATCH (c:Character {id: $p})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"p": pid})

    def cry_all():
        """Run the herald's cry for every pending divorce decree (bf1103b-D: the word is staged, the cry ends it)."""
        pend = mp.pending_decrees(conn)
        if pend:
            mp.decree_pass(conn, max(int(r["cry_at"]) for r in pend))

    def kinds_offered(target):
        return {o["kind"] for o in offers.eligible_for(conn, pid, target, today=today)}

    # =====================================================================================================
    print("\nA. end_marriage mirrors the doctrine")
    table = [("rel_norse", "Male", True), ("rel_norse", "Female", True), ("rel_matriarchal", "Female", True),
             ("rel_tengri", "Male", True), ("rel_sunni", "Male", True), ("rel_sunni", "Female", False),
             ("rel_orthodox", "Male", False), ("rel_cathar", "Female", False), ("rel_atheism", "Male", False),
             ("rel_catholic", "Male", False), ("rel_catholic", "Female", False)]
    for faith, sex, want in table:
        as_player(sex, faith)
        S = mint("Female" if sex == "Male" else "Male", "Sp")
        marry(pid, S)
        e = ofr(S, "end_marriage")
        check(f"A1 {faith} {sex}: end_marriage {'offered' if want else 'NOT offered'}",
              bool(e["ok"]) == want and (want or bool(e["reason"])), str(e))
        check(f"A1b {faith} {sex}: eligible_for agrees", ("end_marriage" in kinds_offered(S)) == want)
        if faith == "rel_catholic" and sex == "Male":
            check("A1c the Catholic is sent to the Church, in words", "Church" in e["reason"], e["reason"])
    as_player("Male", "rel_norse")
    S = mint("Female", "Sp")
    marry(pid, S)
    stranger = mint("Female", "Str")
    check("A2 a soul who is not his spouse: refused", not ofr(stranger, "end_marriage")["ok"]
          and "wed" in ofr(stranger, "end_marriage")["reason"])
    orig_edge = dg.edge_of
    dg.edge_of = lambda c, x: True if x == S else orig_edge(c, x)
    try:
        r = ofr(S, "end_marriage")
        check("A3 a spouse in a cell: refused (a prisoner keeps her cell)", not r["ok"] and "captiv" in r["reason"], str(r))
    finally:
        dg.edge_of = orig_edge
    orig_reg = regency.under_regency
    regency.under_regency = lambda c, x: True if x == pid else orig_reg(c, x)
    try:
        r = ofr(S, "end_marriage")
        check("A4 under regency: refused with a reason", not r["ok"] and "regency" in r["reason"], str(r))
    finally:
        regency.under_regency = orig_reg
    p0 = piety(pid)
    res = offers.make(conn, pid, S, "end_marriage", {}, "parley", today)
    check("A5a the chip is a STAGED decree: still wed until the herald cries it", res.get("ok")
          and res.get("status") == "staged" and married(pid, S), str(res))
    cry_all()
    check("A5 the cry ends it through the door (easy: reason 'easy', a divorce deed, no piety)",
          res.get("ok") and not married(pid, S) and former_reason(pid, S) == "easy"
          and bool(deed_of("divorce", pid)) and piety(pid) == p0, str(res))
    check("A5b ... he knows it (his own act)", knows(pid, deed_of("divorce", pid)))
    res2 = offers.make(conn, pid, S, "end_marriage", {}, "parley", today)
    check("A6 ending it twice: the second finds nobody wed", not res2.get("ok") and "wed" in (res2.get("reason") or ""), str(res2))
    S2 = mint("Female", "Sp")
    marry(pid, S2)
    res = offers.make(conn, pid, S2, "end_marriage", {}, "letter", today)
    cry_all()
    check("A7 by letter it lands the same", res.get("ok") and not married(pid, S2), str(res))
    as_player("Male", "rel_sunni", pty=50)
    S3 = mint("Female", "Sp", faith="rel_sunni")
    marry(pid, S3)
    res = offers.make(conn, pid, S3, "end_marriage", {}, "parley", today)
    check("A8a the 5 piety is paid at the word, once, while still wed", piety(pid) == 45 and married(pid, S3), str(piety(pid)))
    cry_all()
    check("A8 Sunni husband: repudiation, 5 piety paid, deed 'repudiation'",
          res.get("ok") and not married(pid, S3) and piety(pid) == 45 and bool(deed_of("repudiation", pid)), f"{res} {piety(pid)}")
    as_player("Male", "rel_sunni", pty=3)
    S4 = mint("Female", "Sp", faith="rel_sunni")
    marry(pid, S4)
    r = ofr(S4, "end_marriage")
    check("A9 too little piety for the word: refused, still married", not r["ok"] and "mosque" in r["reason"] and married(pid, S4), str(r))
    # the cleric's petitions are unchanged
    as_player("Male", "rel_orthodox", pty=80)
    S5 = mint("Female", "Sp", faith="rel_orthodox")
    marry(pid, S5)
    check("A10 the get stays the cleric's: faith_petition still lists 'divorce', end_marriage does not",
          "divorce" in rm.eligible_petition_kinds(conn, pid) and not ofr(S5, "end_marriage")["ok"])

    # =====================================================================================================
    print("\nB. put_aside_concubine")
    as_player("Male", "rel_norse")
    K = mint("Female", "Con")
    concubine(K, pid)
    check("B1 his concubine: offered, labelled", ofr(K, "put_aside_concubine")["ok"]
          and "put_aside_concubine" in kinds_offered(K))
    other_patron = mint("Male", "Pat")
    K2 = mint("Female", "Con")
    concubine(K2, other_patron)
    check("B2 another man's concubine: refused (he is not her patron)", not ofr(K2, "put_aside_concubine")["ok"])
    res = offers.make(conn, pid, K, "put_aside_concubine", {}, "parley", today)
    check("B3 resolution: marriage_end.put_aside (edge gone, FORMER_CONCUBINE_OF in, deed)",
          res.get("ok") and not is_concubine(K, pid)
          and bool(one(conn, "MATCH (k:Character {id: $k})-[:FORMER_CONCUBINE_OF]->(p:Character {id: $p}) RETURN k.id",
                       {"k": K, "p": pid})) and bool(deed_of("concubine_put_aside", pid)), str(res))
    res = offers.make(conn, pid, K, "put_aside_concubine", {}, "parley", today)
    check("B4 twice: the second is refused", not res.get("ok"), str(res))

    # =====================================================================================================
    print("\nC. ask_khul")
    as_player("Female", "rel_sunni")
    child_of(pid, lordD)
    orig_head = portions.blood_house_head_of          # the real player holds a seat (his own head): stub her father
    portions.blood_house_head_of = lambda c, x: (lordD, "") if x == pid else orig_head(c, x)
    check("C0 setup: her blood head is her father", portions.blood_house_head_of(conn, pid)[0] == lordD)

    def player_wife(tag, yes):
        H = mint("Male", "Hk" + tag, faith="rel_sunni", gold=500)
        marry(H, pid)
        # her head's regard for HER is one shared edge: keep it fixed, and let his regard for the husband carry
        # the yes / no (flipping it per husband made the second setup undo the first's odds)
        setrel(lordD, pid, "OPINION_OF", 0)
        setrel(lordD, H, "OPINION_OF", -100 if yes else 100)
        return H

    H = player_wife("a", True)
    e = ofr(lordD, "ask_khul")
    check("C1 the chip is on her HEAD (not on her husband)", e["ok"] and e["detail"]["giver"] == lordD
          and not e["detail"]["direct"] and not ofr(H, "ask_khul")["ok"], str(e))
    check("C1b end_marriage is NOT offered to a Sunni wife", not ofr(H, "end_marriage")["ok"])

    def predicted(giver, wife, husband, d):
        return ms._h01(f"mreq|khul|{giver}|{wife}|{husband}|{d // 7}") < ms.khul_yes_p(conn, giver, wife, husband)

    # find a husband for whom the keyed die says YES and one for whom it says NO (p at its extremes)
    yes_h = no_h = None
    for i in range(40):
        for want, store in ((True, "y"), (False, "n")):
            if (yes_h if want else no_h) is not None:
                continue
            Hc = player_wife(f"{store}{i}", want)
            if predicted(lordD, pid, Hc, today) == want:
                if want:
                    yes_h = Hc
                else:
                    no_h = Hc
            else:
                unmarry(pid, Hc)
        if yes_h and no_h:
            break
    check("C2 setup: two husbands whose keyed die says yes / no", bool(yes_h and no_h), f"{yes_h} {no_h}")
    # a husband already married to the player from C1 remains: take him out so only one wife-bond answers at a time
    unmarry(pid, H)
    # the NO first (she keeps the yes husband too: ask_khul takes a chip per (head, husband) pair)
    married_to = rm.spouses_of(conn, pid)
    check("C2b she is wed to both", yes_h in married_to and no_h in married_to, str(married_to))
    # the chip targets the head; with two husbands the head's answer is for the one the chip names
    e = ofr(lordD, "ask_khul")
    check("C3 eligible with two husbands (the first in id order)", e["ok"], str(e))
    first = e["detail"]["husband"]
    res = offers.make(conn, pid, lordD, "ask_khul", {}, "parley", today)
    check("C4 the head's answer IS the keyed rule (yes -> khul', no -> a refusal on file)",
          (res.get("ok") and (not married(first, pid)) == (first == yes_h)), f"{res} first={first == yes_h}")
    if first == yes_h:
        check("C4b yes: dissolved as khul' (reason, deed 'khul' by her)", former_reason(pid, first) == "khul"
              and bool(deed_of("khul", pid)))
        # now the NO husband
        e2 = ofr(lordD, "ask_khul")
        check("C4c the second husband can be asked", e2["ok"] and e2["detail"]["husband"] == no_h, str(e2))
        res2 = offers.make(conn, pid, lordD, "ask_khul", {}, "parley", today)
        check("C5 no: she is still wed and the refusal is on file, holding",
              res2.get("status") == "refused" and married(no_h, pid) and req_status("khul", pid, no_h) == "refused", str(res2))
        again = ofr(lordD, "ask_khul")
        check("C5b the refusal HOLDS: the chip is refused with the date", not again["ok"] and "refused you" in again["reason"], str(again))
        later = oe.one(conn, pid, lordD, "ask_khul", today=today + ms.REFUSAL_HOLD_DAYS + 1)
        check("C5c ... and offered again after the year", later["ok"], str(later))
    else:
        check("C4b no: still wed, refusal on file", married(first, pid) and req_status("khul", pid, first) == "refused")

    # by letter: the ask rides, the head reads it on arrival, the answer rides back
    as_player("Female", "rel_sunni")
    child_of(pid, lordD)
    Hl = None
    for i in range(40):
        Hc = player_wife(f"l{i}", True)
        if True:
            Hl = Hc
            break
    res = offers.make(conn, pid, lordD, "ask_khul", {"channel": "letter"}, "letter", today)
    check("C6 by letter: sealed and riding (still wed)", res.get("ok") and res.get("status") == "sent"
          and married(Hl, pid) and bool(res.get("inst_id")), str(res))
    r_dup = ofr(lordD, "ask_khul")
    check("C6b ... and a second ask while it rides is refused", not r_dup["ok"], str(r_dup))
    arrive = int(res["arrive_day"])
    exp_yes = predicted(lordD, pid, Hl, arrive)
    descs = dp.daily_step(conn, arrive)
    dp.after_commit(conn, descs)
    st = dp.load_state(conn)
    replies = [i for i in st["instruments"].values() if i["kind"] == mp.KHUL_REPLY and i.get("reply_of") == res["inst_id"]]
    check("C7 on arrival the head's keyed rule answered and a reply rides back to her",
          len(replies) == 1 and (not married(Hl, pid)) == exp_yes, f"{replies} yes={exp_yes}")
    if replies:
        txt = dp.narrate(conn, replies[0])
        check("C7b the reply's narration is fixed text", isinstance(txt, str) and len(txt) > 10, txt)
    # nobody to ask: she is her own head -> the chip is on her husband and ends it directly
    as_player("Female", "rel_sunni")
    Ho = mint("Male", "Ho", faith="rel_sunni")
    marry(Ho, pid)
    portions.blood_house_head_of = lambda c, x: (x, "") if x == pid else orig_head(c, x)
    try:
        e = ofr(Ho, "ask_khul")
        check("C8 her own head: the chip is on her HUSBAND and direct", e["ok"] and e["detail"]["direct"], str(e))
        check("C8b ... labelled as the ending it is", offers.label_for("ask_khul", e["detail"]) == "End the Marriage by Khul'")
        res = offers.make(conn, pid, Ho, "ask_khul", {}, "parley", today)
        check("C8c ... and it ends it with no request on file", res.get("ok") and not married(Ho, pid)
              and former_reason(pid, Ho) == "khul" and req_status("khul", pid, Ho) is None, str(res))
    finally:
        portions.blood_house_head_of = orig_head
    as_player("Male", "rel_sunni")
    Wm = mint("Female", "Wm", faith="rel_sunni")
    marry(pid, Wm)
    check("C9 a husband is not offered khul'", not ofr(lordD, "ask_khul")["ok"] and not ofr(Wm, "ask_khul")["ok"])

    # =====================================================================================================
    print("\nD. the player as decider")
    as_player("Male", "rel_sunni")
    fortP = petitions._household_fort(conn, pid)
    check("D0 setup: the player has a household fort", bool(fortP), str(fortP))
    if not fortP:
        return

    def sunni_kin_wife(tag, fort):
        Hq = mint("Male", "Hq" + tag, faith="rel_sunni", gold=500)
        Wq = mint("Female", "Wq" + tag, faith="rel_sunni", fort=fort)
        child_of(Wq, pid)
        marry(Hq, Wq)
        poison_known(Wq, Hq, "d" + tag)
        hate(Wq, Hq)
        return Hq, Wq

    def run_weeks(n, until):
        for k in range(n):
            ms.weekly(conn, base + 7 * k, [], {})
            if until():
                return k + 1
        return n

    Hq, Wq = sunni_kin_wife("keep", fortP)
    check("D1 setup: the player is her blood head", portions.blood_house_head_of(conn, Wq)[0] == pid)
    run_weeks(ms.WEEKS if hasattr(ms, "WEEKS") else 60, lambda: req_status("khul", Wq, Hq) == "pending")
    rid = ms._req_id("khul", Wq, Hq)
    pet = next((p for p in petitions.open_petitions(conn) if p.get("req_id") == rid), None)
    check("D2 in his keep she WALKS UP: a khul_permission petition bears the request (no letter)",
          req_status("khul", Wq, Hq) == "pending" and pet is not None and pet["kind"] == "khul_permission"
          and ms.requests(conn)[rid].get("via") == "petition", str(pet))
    check("D2b ... its ask reads as narration, its walk-up directive is written (Opus)",
          "your leave" in pet["ask"] and "{name}" in petitions.PETITION_KINDS["khul_permission"]["why"]
          and "{name}" in petitions.PETITION_KINDS["concubine_leave"]["why"])
    docket, _n, _c = matters.build(conn, pid)
    card = next((m for m in docket if m["id"] == pet["id"]), None)
    check("D3 the matter stands on the docket with Grant it / Refuse it",
          card is not None and {"grant", "refuse"} <= {v["id"] for v in card["verbs"] if v["enabled"]}, str(card and card["verbs"]))
    r = matters.act(conn, pid, pet["id"], "grant", {})
    check("D4 Grant it -> marriage_strain.answer_request: the khul' goes through the door",
          r.get("ok") and not married(Hq, Wq) and former_reason(Wq, Hq) == "khul" and req_status("khul", Wq, Hq) is None, str(r))
    Hq2, Wq2 = sunni_kin_wife("keep2", fortP)
    run_weeks(60, lambda: req_status("khul", Wq2, Hq2) == "pending")
    pet2 = next((p for p in petitions.open_petitions(conn) if p.get("req_id") == ms._req_id("khul", Wq2, Hq2)), None)
    r = matters.act(conn, pid, pet2["id"], "refuse", {}) if pet2 else {}
    check("D5 Refuse it -> the refusal is filed and holds; she stays wed",
          r.get("ok") and married(Hq2, Wq2) and req_status("khul", Wq2, Hq2) == "refused", str(r))
    # away: a LETTER
    Hq3, Wq3 = sunni_kin_wife("far", fortD)
    run_weeks(60, lambda: req_status("khul", Wq3, Hq3) == "pending")
    rid3 = ms._req_id("khul", Wq3, Hq3)
    st = dp.load_state(conn)
    inst = next((i for i in st["instruments"].values() if i["kind"] == mp.MARRIAGE_ASK
                 and (i.get("payload") or {}).get("req_id") == rid3), None)
    check("D6 away from his keep a LETTER rides (instrument marriage_ask, no petition)",
          inst is not None and ms.requests(conn)[rid3].get("via") == "letter"
          and not any(p.get("req_id") == rid3 for p in petitions.open_petitions(conn)), str(inst))
    if inst:
        descs = dp.daily_step(conn, int(inst["arrive_day"]) + 1)
        dp.after_commit(conn, descs)
        known = [p["inst_id"] for p in dp.pending_for(conn, pid, known_only=True) if p["kind"] == mp.MARRIAGE_ASK]
        every = [p["inst_id"] for p in dp.pending_for(conn, pid) if p["kind"] == mp.MARRIAGE_ASK]
        check("D7 ... it arrives, but he cannot know it until the letter is read (known_only hides it)",
              inst["id"] in every and inst["id"] not in known, f"{every} {known}")
        r = dp.answer(conn, inst["id"], "grant", int(inst["arrive_day"]) + 1)
        check("D8 answered from the docket: the khul' goes through", r.get("ok") and not married(Hq3, Wq3), str(r))
    # a concubine asks to be released
    Pc = pid
    Kc = mint("Female", "Kc", faith="rel_norse", fort=fortP)
    concubine(Kc, Pc)
    poison_known(Kc, Pc, "kc")
    hate(Kc, Pc)
    run_weeks(80, lambda: req_status("release", Kc, Pc) == "pending")
    ridk = ms._req_id("release", Kc, Pc)
    petk = next((p for p in petitions.open_petitions(conn) if p.get("req_id") == ridk), None)
    check("D9 a concubine in his keep walks up with a concubine_leave petition",
          petk is not None and petk["kind"] == "concubine_leave", str(ms.requests(conn).get(ridk)))
    if petk:
        # a lapsed petition withdraws the request: no refusal on file, she may ask again
        keep_day = int(petk["asked_day"])
        petitions.daily(conn, keep_day + petitions.PETITION_LAPSE_DAYS)
        check("D10 it lapses unanswered: the request is withdrawn, no refusal on file",
              req_status("release", Kc, Pc) is None and is_concubine(Kc, Pc))
        run_weeks(80, lambda: req_status("release", Kc, Pc) == "pending")
        petk = next((p for p in petitions.open_petitions(conn) if p.get("req_id") == ridk), None)
        instk = next((i for i in dp.load_state(conn)["instruments"].values() if i["kind"] == mp.MARRIAGE_ASK
                      and (i.get("payload") or {}).get("req_id") == ridk and i.get("state") == "riding"), None)
        # (her petition rests 30 days after a lapse: asking again before then she WRITES instead)
        check("D10b asked again, it comes by petition or by her letter - never lost", petk is not None or instk is not None)
        if petk:
            r = matters.act(conn, pid, petk["id"], "grant", {})
        elif instk:
            nxt = max(int(instk["arrive_day"]), int(dp.load_state(conn)["cursor"])) + 1
            dp.after_commit(conn, dp.daily_step(conn, nxt))
            r = dp.answer(conn, instk["id"], "grant", nxt)
        else:
            r = {}
        check("D11 he lets her go: put_aside through the door", r.get("ok") and not is_concubine(Kc, Pc)
              and bool(deed_of("concubine_put_aside", pid)), str(r))

    # =====================================================================================================
    print("\nE. against the player")
    as_player("Male", "rel_norse")
    Wn = mint("Female", "Wn", fort=fortP)
    marry(pid, Wn)
    mm0 = len(mends(pid))
    res = me.dissolve(conn, Wn, pid, "divorce", day=datetime.date.fromordinal(today), reason="easy")
    did = res.get("deed")
    check("E1 she ended it: the deed exists", res.get("ok") and bool(did), str(res))
    check("E2 he does NOT just know it (no KNOWS_DEED, no memory written for him)",
          not knows(pid, did) and len(mends(pid)) == mm0, f"{knows(pid, did)} {mends(pid)}")
    items = [(ev, det, w) for ev, det, w in word._open_items(conn) if w.get("deed_id") == did]
    check("E3 the word is sent: household scope, she herself is the bearer", len(items) == 1
          and items[0][2].get("scope") == word.HOUSEHOLD and items[0][2].get("bearer") == Wn,
          str([(w.get("scope"), w.get("bearer")) for _e, _d, w in items]))
    if items:
        word._learn_reported_deed(conn, pid, {"deed_id": did, "case_ids": [], "subjects": [Wn], "belief": {}},
                                  today * 1440 + 700, via="told")
        check("E4 when the word lands he knows it", knows(pid, did))
    # away: the bond ended while he is elsewhere -> a letter
    as_player("Male", "rel_norse")
    Wa = mint("Female", "Wa", fort=fortD)
    marry(pid, Wa)
    res = me.dissolve(conn, Wa, pid, "divorce", day=datetime.date.fromordinal(today + 1), reason="easy")
    did2 = res.get("deed")
    items = [(ev, det, w) for ev, det, w in word._open_items(conn) if w.get("deed_id") == did2]
    check("E5 she ended it far from his keep: not known at once, and the word rides as a letter or waits for his seat",
          not knows(pid, did2) and len(items) == 1 and items[0][2].get("scope") in (word.FAR, word.HOUSEHOLD),
          str([(w.get("scope"), w.get("sender"), w.get("bearer")) for _e, _d, w in items]))
    # a patron puts aside a player concubine
    as_player("Female", "rel_norse")
    Pt = mint("Male", "Pt", fort=fortD)
    concubine(pid, Pt)
    res = me.put_aside(conn, Pt, pid, day=datetime.date.fromordinal(today + 2))
    did3 = res.get("deed")
    check("E6 an NPC patron puts the player aside: not taught, the word is sent",
          bool(did3) and not knows(pid, did3)
          and any(w.get("deed_id") == did3 for _e, _d, w in word._open_items(conn)))
    # the player's own act is known at once, no word needed
    as_player("Male", "rel_norse")
    Wo = mint("Female", "Wo", fort=fortP)
    marry(pid, Wo)
    offers.make(conn, pid, Wo, "end_marriage", {}, "parley", today)
    cry_all()
    check("E7 ... but what he ends himself he knows at once", knows(pid, deed_of("divorce", pid)))

    # =====================================================================================================
    print("\nF. declare_faith / declare_realm_faith")
    as_player("Male", "rel_norse")
    why, _d = mp.declare_faith_check(conn, pid)
    check("F1 no secret faith: not offered, with a reason", why is not None and "secret" in why, str(why))
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: 'rel_atheism'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": pid})
    acts = mp.self_acts(conn, pid)
    check("F2 a secret faith: the chip stands, naming the faith", acts["declare_faith"]["ok"]
          and acts["declare_faith"]["faith"] == "rel_atheism", str(acts))
    res = mp.declare_faith(conn, pid)
    check("F3 declared: his public faith is now atheism, the secret is gone, the deed minted",
          res.get("ok") and religion.religion_of(conn, pid)[0] == "rel_atheism"
          and religion.secret_religion_of(conn, pid) is None and bool(res.get("deed")), str(res))
    again = mp.declare_faith(conn, pid)
    check("F4 declared once: a second time refused, and the chip is gone",
          not again.get("ok") and not mp.self_acts(conn, pid)["declare_faith"]["ok"], str(again))
    # the realm: a ruler whose public faith differs from the realm's
    landless = mint("Male", "Landless")
    why, d = mp.declare_realm_faith_check(conn, landless)
    check("F5 no realm held: refused", why is not None and "realm" in why, str(why))
    held = [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id ORDER BY t.id",
                               {"c": lordA})]
    if held:
        rid_a = religion.religion_of(conn, lordA)[0]
        other = "rel_catholic" if religion_mechanics_same(rid_a, "rel_catholic") is False else "rel_sunni"
        for t in held:
            religion.set_state_faith(conn, t, other)
        why, d = mp.declare_realm_faith_check(conn, lordA)
        check("F6 a ruler whose faith differs from the realm's: offered", why is None and set(d["titles"]) == set(held), f"{why} {d}")
        res = mp.declare_realm_faith(conn, lordA)
        check("F7 declared: every title he holds keeps his faith", res.get("ok")
              and all(religion.state_religion_of_title(conn, t) == rid_a for t in held), str(res))
        why, _d = mp.declare_realm_faith_check(conn, lordA)
        check("F8 once done, not offered again", why is not None and "already" in why, str(why))
    else:
        check("F6 the world has a titled ruler", False)
    check("F9 the player API's self-acts shape is {act: {ok, reason, ...}}",
          set(mp.self_acts(conn, pid)) == {"declare_faith", "declare_realm_faith", "take_people_faith", "seize_church"})


def religion_mechanics_same(a, b):
    from db import religion_catalog as c
    return c.resolve_id(a) == c.resolve_id(b)


if __name__ == "__main__":
    sys.exit(main())
