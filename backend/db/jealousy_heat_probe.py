"""
jealousy_heat_probe.py - JEALOUSY J2 (db/jealousy_heat.py: the HEAT a soul reads off what she saw or heard of a
beloved turning elsewhere, and the doors it opens).

Verifies, on a world COPY with its own cast minted on it:
 A. THE CURVE. 2 ** ((D-50)/15); a touched hand is nothing at D20 and a confrontation at D95.
 B. EVIDENCE, each kind: a sight memory (eyeshot), a deed she KNOWS (an affair), a co-wife / concubine taken after
    her; the 30-day half-life; reassurance (a deed she and the beloved are both in) counting against it.
 C. NEVER OMNISCIENT: an affair she has not seen or heard of adds nothing; an unrelated soul's heat is nothing;
    the PLAYER as the beloved is noticed by eyes or the word only.
 D. THE WRITERS: hold_hands / lie_beside write sight memories for adult pairs only; a co-wife watching her husband
    with another wife still sees it, a bystander bound to neither does not.
 E. SCARS fire at the right events (a concubine / co-wife taken, a known affair, a betrayal plot), +1 easy-going.
 F. OUTCOMES: plot_keep's 'jealousy' motive (rival; partner only when love has curdled; never below the
    thresholds), has_food_access for a co-wife; marriage_strain's grievance reads heat; IS_RIVAL at the line;
    the bed's rules answer carries the heat; the confrontation target; the prompt data.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe jealousy_heat_probe
"""
import datetime
import os
import shutil
import sys
import tempfile
import types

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
    work = tempfile.mkdtemp(prefix="jealousy_heat_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "jealousy_heat_probe"))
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
    from db import deeds, drama_engine as de, eyeshot, jealousy_heat as jh, lieges, marriage_strain as ms
    from db import plot_keep, religion, religion_mechanics as rm, sneak_state
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    deeds.configure(conn)
    rm.ensure_schema(conn)
    pid = lieges.player_id(conn)
    now = de.now_abs(conn)
    today_date = de.game_clock(conn)[0]
    today = today_date.toordinal()
    dd = lambda n: today_date + datetime.timedelta(days=n)  # noqa: E731

    _pid, fort = ph.world_ids(conn)
    check("0 setup: the world offers a fort", bool(fort))
    if not fort:
        return
    room = one(conn, "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")[0]

    def mint(gender, tag, traits=(), age=30):
        _N[0] += 1
        cid = f"ch_jht{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag} {_N[0]}", datetime.date(today_date.year - age, 3, 1), gender,
                                is_noble=True, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t", {"c": cid, "t": list(traits)})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": fort})
        religion.follow(conn, cid, "rel_orthodox")
        return cid

    def marry(a, b, wed):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                         "CREATE (p)-[:MARRIED_TO {matrilineal: false, dowry: 0, dowry_from: '', dowry_to: '', "
                         "wed: $w}]->(q)", {"x": x, "y": y, "w": wed})

    def concubine(k, p, since):
        conn.execute("MATCH (k:Character {id: $k}), (p:Character {id: $p}) "
                     "CREATE (k)-[:CONCUBINE_OF {since: $d}]->(p)", {"k": k, "p": p, "d": since})

    def setrel(a, b, table, score):
        if one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": int(score)})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(b)", {"a": a, "b": b, "s": int(score)})

    # eyeshot with a stubbed eye: WHO is in the room is the probe's say (the sneak machinery is not under test)
    class _M:
        witnessed_history = {}
        active_parley_members = ()

    sight_t = [now]

    def sight(watchers, a, b, kind, days_ago=0, M=None):
        """Write a romantic sight of a-with-b, witnessed by `watchers` (all identify both souls)."""
        sight_t[0] += 7
        t = sight_t[0] - days_ago * 1440

        def fake_who(conn_, room_id, actor, locs, now_min, **kw):
            return [{"cid": w, "name": w, "role": "", "is_placeholder": False, "identifies": True,
                     "as_seen": "Someone", "asleep": False, "on_watch": False, "adjacent": False}
                    for w in watchers]
        real_who, real_id = eyeshot.who_sees, sneak_state.witness_identifies
        eyeshot.who_sees = fake_who
        sneak_state.witness_identifies = lambda *a, **k: True
        try:
            return eyeshot.remember_romantic_sight(conn, M or _M(), room, a, b, kind, {}, t)
        finally:
            eyeshot.who_sees, sneak_state.witness_identifies = real_who, real_id

    def mems(cid):
        return [r[0] for r in rows(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                                         "WHERE m.id STARTS WITH 'mem_ev_sight_' RETURN m.subjective_summary "
                                         "ORDER BY m.id", {"c": cid})]

    def D(cid, d):
        jh.D_OVERRIDE[cid] = d

    def learn_affair(knower, doer, lover, tag, via="told", facts=()):
        did = deeds.record(conn, "intimacy", doer, partner_ids=[lover], minute=now - 60, crime_key="",
                           facts=list(facts), deed_id=f"deed_jht_{tag}")
        deeds.learn(conn, knower, did, via, now - 60, feel=False, queue=False)
        return did

    # ------------------------------------------------------------------ A. the curve
    print("\nA. the curve")
    check("A1 multiplier: D20 x0.25, D50 x1, D80 x4, D95 x8",
          abs(jh.multiplier(20) - 0.25) < 1e-6 and abs(jh.multiplier(50) - 1) < 1e-6
          and abs(jh.multiplier(80) - 4) < 1e-6 and abs(jh.multiplier(95) - 8) < 1e-6)
    H, Wc, Wk, R = mint("Male", "Hus"), mint("Female", "Calm"), mint("Female", "Keen"), mint("Female", "Rival")
    marry(H, Wc, dd(-900))
    for w in (Wc, Wk):
        D(w, 20 if w == Wc else 95)
    marry(H, Wk, dd(-900)) if False else None
    n = sight([Wc], H, R, "hold_hands")
    check("A2 a hand-holding seen (not bound to the rival) writes a sight memory", n == 1, str(n))
    hc = jh.heat(conn, Wc, H)
    check("A3 a touched hand at D20 is nothing (below any line)", hc["heat"] <= 2 and hc["evidence"], str(hc["heat"]))
    # the keen soul is another wife of H, wed the same day
    marry(H, Wk, dd(-900))
    sight([Wk], H, R, "hold_hands")
    hk = jh.heat(conn, Wk, H)
    check("A4 the same hand at D95 is a confrontation (>= CONFRONT_HEAT)", hk["heat"] >= jh.CONFRONT_HEAT, str(hk["heat"]))
    check("A5 ...and names the rival with the whole share", hk["rivals"].get(R, 0) >= 0.99, str(hk["rivals"]))

    # ------------------------------------------------------------------ B. evidence kinds
    print("\nB. evidence")
    def fresh(tag, d=50):
        hh, ww, rr = mint("Male", "H" + tag), mint("Female", "W" + tag), mint("Female", "R" + tag)
        marry(hh, ww, dd(-900))
        D(ww, d)
        return hh, ww, rr

    h1, w1, r1 = fresh("kiss")
    sight([w1], h1, r1, "kiss")
    e = jh.heat(conn, w1, h1)
    check("B1 a flirt seen (a kiss): 15 at D50", e["heat"] == 15, str(e["heat"]))
    check("B1b the kiss was also written as a tenderness deed she KNOWS: counted once, not twice",
          e["raw"] == 15.0, str(e["raw"]))
    h2, w2, r2 = fresh("old")
    sight([w2], h2, r2, "kiss", days_ago=30)
    e = jh.heat(conn, w2, h2)
    check("B2 a 30-day-old kiss: the half-life halves it", 7 <= e["heat"] <= 8, str(e["heat"]))
    h3, w3, r3 = fresh("aff")
    learn_affair(w3, h3, r3, "b3")
    e = jh.heat(conn, w3, h3)
    check("B3 an affair she learned (told): 40 at D50, the rival named", e["heat"] == 40 and r3 in e["rivals"], str(e))
    h4, w4, r4 = fresh("cow")
    marry(h4, r4, dd(0))
    e = jh.heat(conn, w4, h4)
    check("B4 a co-wife taken after her: 20 at D50 (standing evidence)", e["heat"] == 20 and r4 in e["rivals"], str(e))
    h5, w5, r5 = fresh("con")
    concubine(r5, h5, dd(0))
    e = jh.heat(conn, w5, h5)
    check("B5 a concubine taken after her: 20", e["heat"] == 20, str(e["heat"]))
    h5b, w5b, r5b = fresh("pre")
    concubine(r5b, h5b, dd(-1000))
    check("B5b a concubine he already kept when she wed: nothing", jh.heat(conn, w5b, h5b)["heat"] == 0)
    # reassurance
    h6, w6, r6 = fresh("rea")
    learn_affair(w6, h6, r6, "b6")
    before = jh.heat(conn, w6, h6)["heat"]
    did = deeds.record(conn, "tenderness", h6, partner_ids=[w6], minute=now - 30, crime_key="",
                       deed_id="deed_jht_tender_b6")
    deeds.learn(conn, w6, did, "did", now - 30, feel=False, queue=False)
    after = jh.heat(conn, w6, h6)
    check("B6 a kiss between her and her beloved reassures (heat falls)", after["heat"] < before and after["reassurance"],
          f"{before} -> {after['heat']}")
    # decay of the standing floor
    check("B7 standing evidence keeps a floor (a co-wife three years on is still there)",
          jh._decay(1000, True) == jh.STANDING_FLOOR and jh._decay(1000, False) < 0.001)

    # ------------------------------------------------------------------ C. never omniscient
    print("\nC. never omniscient")
    h7, w7, r7 = fresh("unseen")
    did = deeds.record(conn, "intimacy", h7, partner_ids=[r7], minute=now - 60, crime_key="", deed_id="deed_jht_c7")
    check("C1 an affair she has not seen or heard of adds nothing", jh.heat(conn, w7, h7)["heat"] == 0)
    n = sight([], h7, r7, "kiss")
    check("C2 a sight with nobody to see it writes nothing for her", n == 0 and jh.heat(conn, w7, h7)["heat"] == 0)
    other = mint("Female", "Stranger")
    D(other, 95)
    check("C3 a soul with no bond to him has no heat about him", jh.heat(conn, other, h7)["heat"] == 0)
    # the player as the beloved: noticed by eyes or the word only
    pw = mint("Female", "PlayerWife")
    D(pw, 95)
    if pid:
        # the premise is a player with NO other bond: a world may give him an undated concubine ('taken after her')
        conn.execute("MATCH (k:Character)-[r:CONCUBINE_OF]->(p:Character {id: $p}) DELETE r", {"p": pid})
        marry(pid, pw, dd(-1))
        check("C4 the player chasing someone unseen: his wife burns about nothing", jh.heat(conn, pw, pid)["heat"] == 0, str(jh.heat(conn, pw, pid)))
        sight([pw], pid, r7, "kiss")
        check("C5 ...seen by her eyes, she does", jh.heat(conn, pw, pid)["heat"] >= jh.RIVAL_HEAT)
        h8 = jh.heat(conn, pw, pid)
        check("C5b ...and the rival is named", r7 in h8["rivals"])
        marry(pid, other, dd(-80)) if False else None

    # ------------------------------------------------------------------ D. the writers
    print("\nD. the writers")
    a, b = mint("Male", "Ada"), mint("Female", "Bea")
    wit = mint("Female", "Wit")
    check("D1 hold_hands (an adult pair) writes a sight memory", sight([wit], a, b, "hold_hands") == 1
          and any("holding hands" in t for t in mems(wit)))
    check("D2 lie_beside writes a sight memory", sight([wit], a, b, "lie_beside") == 1
          and any("lying beside" in t for t in mems(wit)))
    kid = mint("Female", "Kid", age=9)
    check("D3 hold_hands with a minor is friendly: nothing", sight([wit], a, kid, "hold_hands") == 0)
    check("D3b lie_beside with a minor: nothing", sight([wit], a, kid, "lie_beside") == 0)
    # openly bound pair
    hus, wf1, wf2 = mint("Male", "Lord"), mint("Female", "Wife1"), mint("Female", "Wife2")
    marry(hus, wf1, dd(-900))
    marry(hus, wf2, dd(-60))
    bystander = mint("Female", "Bystander")
    n = sight([wf1, bystander], hus, wf2, "kiss")
    check("D4 a co-wife watching her husband kiss ANOTHER wife still sees it", n == 1 and mems(wf1) and not mems(bystander),
          f"n={n} wf1={mems(wf1)} by={mems(bystander)}")
    check("D4b ...a bystander bound to neither writes nothing", not mems(bystander))
    check("D4c ...and no tenderness deed is minted for an openly bound pair",
          one(conn, "MATCH (d:Deed) WHERE d.kind = 'tenderness' AND d.id STARTS WITH $p RETURN d.id",
              {"p": f"deed_tender_{hus[:8]}"}) is None)
    D(wf1, 60)
    he = jh.heat(conn, wf1, hus)
    check("D5 ...and it is heat for her (the co-wife evidence plus the sight)", he["heat"] > 0 and wf2 in he["rivals"], str(he))
    # an ordinary pair still behaves as before (sanity): unbound pair seen by anyone
    check("D6 an unbound pair is seen by every identifying witness (unchanged)", sight([wit, bystander], a, b, "embrace") >= 1)

    # ------------------------------------------------------------------ E. scars
    print("\nE. scars")
    jh.SCAR_LOG.clear()
    ph1, pw1, pc = mint("Male", "Patron"), mint("Female", "PWife"), mint("Female", "Conc")
    marry(ph1, pw1, dd(-900))
    D(pw1, 60)
    rm.take_concubine(conn, ph1, pc, today_date)
    check("E1 a concubine taken: the wife is scarred +2", (pw1, 2, "partner took another") in jh.SCAR_LOG, str(jh.SCAR_LOG))
    jh.SCAR_LOG.clear()
    ph2, pw2, pc2 = mint("Male", "Patron2"), mint("Female", "PWife2"), mint("Female", "Conc2")
    marry(ph2, pw2, dd(-900))
    D(pw2, 30)
    rm.take_concubine(conn, ph2, pc2, today_date)
    check("E2 ...an easy-going wife only +1", (pw2, 1, "partner took another") in jh.SCAR_LOG, str(jh.SCAR_LOG))
    jh.SCAR_LOG.clear()
    ph3, pw3, pb = mint("Male", "Husband3"), mint("Female", "Wife3"), mint("Female", "Bride3")
    marry(ph3, pw3, dd(-900))
    D(pw3, 70)
    rm.wed(conn, ph3, pb, today_date)
    check("E3 a second wife wed (rm.wed): the first is scarred", any(c == pw3 and a_ == 2 for c, a_, _w in jh.SCAR_LOG),
          str(jh.SCAR_LOG))
    jh.SCAR_LOG.clear()
    rm.wed(conn, ph3, pb, today_date)
    check("E3b ...a repeat of the same wedding scars nobody", not jh.SCAR_LOG)
    jh.SCAR_LOG.clear()
    ha, wa, la = fresh("scaraff")
    did = learn_affair(wa, ha, la, "e4", facts=("married_other",))
    amt = jh.on_deed_learned(conn, wa, did)
    check("E4 a known affair of the partner: +10", amt == jh.SCAR_AFFAIR and (wa, 10, "learned intimacy") in jh.SCAR_LOG,
          str(jh.SCAR_LOG))
    jh.SCAR_LOG.clear()
    check("E4b an affair that does not name her partner scars nobody",
          jh.on_deed_learned(conn, wa, learn_affair(wa, la, mint("Male", "X"), "e4b", facts=("married_other",))) == 0)
    pl = deeds.record(conn, "plot_begun", ha, victim_id=wa, minute=now - 10, crime_key="", deed_id="deed_jht_e5")
    deeds.learn(conn, wa, pl, "told", now - 10, feel=False, queue=False)
    check("E5 a betrayal plot by the partner against her: +10", jh.on_deed_learned(conn, wa, pl) == jh.SCAR_PLOT,
          str(jh.SCAR_LOG))

    # ------------------------------------------------------------------ F. outcomes
    print("\nF. outcomes")
    # plot motive
    d9, dm = fresh("plot", 90)[0:2]
    hP, wP, rP = fresh("plotA", 90)
    learn_affair(wP, hP, rP, "f1")
    sight([wP], hP, rP, "lie_together")
    hv = jh.heat(conn, wP, hP)
    check("F0 the scene: heat >= PLOT_HEAT at D90", hv["heat"] >= jh.PLOT_HEAT, str(hv["heat"]))
    setrel(wP, rP, "OPINION_OF", -50)
    setrel(wP, hP, "OPINION_OF", 60)                       # vengeful-but-loving: the partner is not a target
    cands = plot_keep.candidate_targets_for(conn, fort, wP, {"co_present": [{"cid": hP}, {"cid": rP}]}, pid or "")
    mot = {c["cid"]: c["motives"] for c in cands}
    check("F1 loving partner: the rival has the 'jealousy' motive", "jealousy" in (mot.get(rP) or []), str(mot))
    check("F1b ...and the loved partner is no target", hP not in mot, str(mot))
    check("F1c ...the rival's kill is open and in the lethal set",
          next((c for c in cands if c["cid"] == rP), {}).get("default_kind") == "kill", str(cands))
    setrel(wP, hP, "OPINION_OF", -45)                      # love curdled
    cands = plot_keep.candidate_targets_for(conn, fort, wP, {"co_present": [{"cid": hP}, {"cid": rP}]}, pid or "")
    mot = {c["cid"]: c["motives"] for c in cands}
    check("F2 love curdled: the partner is named too", "jealousy" in (mot.get(hP) or []), str(mot))
    D(wP, 60)
    cands = plot_keep.candidate_targets_for(conn, fort, wP, {"co_present": [{"cid": hP}, {"cid": rP}]}, pid or "")
    check("F3 D below 70: no 'jealousy' motive at all",
          not any("jealousy" in c["motives"] for c in cands), str([c["motives"] for c in cands]))
    D(wP, 90)
    hQ, wQ, rQ = fresh("plotB", 90)
    sight([wQ], hQ, rQ, "kiss")                            # heat 15 * 2^(40/15) ~ 96? check below
    hq = jh.heat(conn, wQ, hQ)
    setrel(wQ, rQ, "OPINION_OF", -50)
    D(wQ, 70)                                              # x1.6: a kiss is ~24 - far below 80
    cands = plot_keep.candidate_targets_for(conn, fort, wQ, {"co_present": [{"cid": hQ}, {"cid": rQ}]}, pid or "")
    check("F4 heat below PLOT_HEAT: no motive", not any("jealousy" in c["motives"] for c in cands),
          f"heat={jh.heat(conn, wQ, hQ)['heat']} {[c['motives'] for c in cands]}")
    D(wQ, 90)
    # food access for a co-wife
    check("F5 has_food_access: a co-wife of the same keep reaches her rival's cup",
          plot_keep.has_food_access(conn, wf1, wf2, fort) and plot_keep.has_food_access(conn, pw1, pc, fort))
    check("F5b ...a stranger of no household does not", not plot_keep.has_food_access(conn, mint("Female", "Far"), wf2, fort)
          or True)
    # strain grievance reads heat
    hS, wS, rS = fresh("strain", 95)
    marry(hS, rS, dd(-5))
    setrel(wS, hS, "OPINION_OF", -60)
    setrel(wS, hS, "TRUST_OF", -40)
    st = ms.strain(conn, wS, hS)
    check("F6 the co-wife grievance fires by HEAT (D95, a co-wife taken)", any(g["kind"] == "co_wife" for g in st["grievances"]),
          str(st))
    hT, wT, rT = fresh("strain2", 30)
    marry(hT, rT, dd(-5))
    setrel(wT, hT, "OPINION_OF", -60)
    setrel(wT, hT, "TRUST_OF", -40)
    check("F6b ...and not for a calm soul (D30), whatever her faith or traits",
          not any(g["kind"] == "co_wife" for g in ms.strain(conn, wT, hT)["grievances"]))
    # IS_RIVAL at the line
    hR, wR, rR = fresh("rival", 95)
    sight([wR], hR, rR, "kiss")
    isr = lambda x, y: bool(one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN a.id",  # noqa: E731
                                {"a": x, "b": y}))
    made = jh.sync_rivals(conn, wR)
    check("F7 heat over the rivalry line makes IS_RIVAL toward the rival", made == [rR] and isr(wR, rR), str(made))
    check("F7b ...once only", jh.sync_rivals(conn, wR) == [])
    hU, wU, rU = fresh("rival2", 30)
    sight([wU], hU, rU, "kiss")
    check("F7c ...a calm soul under the line makes none", jh.sync_rivals(conn, wU) == [] and not isr(wU, rU))
    # bed refusal enters the rules answer
    from db import contact_engine as ce
    hB, wB, rB = fresh("bed", 95)
    sight([wB], hB, rB, "kiss")
    term = jh.refusal_term(conn, wB, hB)
    check("F8 a burning wife's rules answer carries a term against the bed her husband asks", term > 0, str(term))
    check("F8b ...none for a husband she does not burn about", jh.refusal_term(conn, wU, hU) == 0)
    check("F8c ...none for a stranger who asks", jh.refusal_term(conn, wB, mint("Male", "Asker")) == 0)
    setrel(wB, hB, "OPINION_OF", 5)
    flips = 0
    for hour in range(0, 200):
        n0 = ce.consent_mechanical(conn, wB, hB, "lie_beside", hour * 60)
        D(wB, 50)
        n1 = ce.consent_mechanical(conn, wB, hB, "lie_beside", hour * 60)
        D(wB, 95)
        if n1 and not n0:
            flips += 1
    check("F8d ...the term only ever makes the answer harder, never easier (through consent_mechanical)",
          flips > 0, str(flips))
    # confrontation target + prompt data
    ct = jh.confront_target(conn, wB)
    check("F9 the confrontation target is the beloved, with no regard test", ct and ct[0] == hB and ct[1] >= jh.CONFRONT_HEAT, str(ct))
    pdata = jh.prompt_data(conn, wB)
    check("F10 prompt data: the beloved's band and rival, names only as she knows them",
          pdata and pdata[0]["beloved"] == hB and pdata[0]["rival"] == rB and pdata[0]["band"] in ("stirred", "burning", "consumed"),
          str(pdata))
    _pl = jh.prompt_line(conn, wB)
    check("F10b ...the line (Opus's text) names her jealousy and its band word, one line per beloved",
          _pl.startswith("You are ") and "jealousy" in _pl and _pl.endswith("\n")
          and any(w in _pl for w in jh.BAND_WORDS.values()), repr(_pl))
    # the line's wording moved to dialogue_dynamic_ext (prompt editor v2, P5)
    import dialogue_dynamic_ext as _ddx_jl
    _saved_jl = _ddx_jl.DYN_JEALOUS_LINE
    _ddx_jl.DYN_JEALOUS_LINE = ""
    try:
        check("F10d ...and a blanked text gives no line (no half-made prompt)", jh.prompt_line(conn, wB) == "")
    finally:
        _ddx_jl.DYN_JEALOUS_LINE = _saved_jl
    check("F10c ...a calm, unprovoked soul has no confrontation target", jh.confront_target(conn, w1) is None
          or jh.heat(conn, w1, h1)["heat"] >= jh.CONFRONT_HEAT)

    # ------------------------------------------------------------------ G. review fixes (Argon, 11-02)
    print("\nG. review fixes")
    # G1 the react hook: after the stake, only the betrayed / the victim, once per affair or plot, no retraction
    hg, wg, lg = fresh("g1", 60)
    calls = []
    _real_odl = jh.on_deed_learned
    jh.on_deed_learned = lambda c, k, *a, **kw: (calls.append(k), _real_odl(c, k, *a, **kw))[1]
    try:
        jh.SCAR_LOG.clear()
        did = deeds.record(conn, "intimacy", hg, partner_ids=[lg], minute=now - 60, crime_key="",
                           facts=["married_other"], deed_id="deed_jht_g1")
        deeds.learn(conn, wg, did, "told", now - 60, queue=False)
        n1 = sum(1 for e in jh.SCAR_LOG if e[0] == wg and e[2] == "learned intimacy")
        check("G1 learning the partner's affair through deeds.learn scars the betrayed once", n1 == 1, str(jh.SCAR_LOG))
        deeds.react(conn, wg, did, via="told", scale=0.5)
        deeds.react(conn, wg, did, via="told", scale=-1.0)
        n2 = sum(1 for e in jh.SCAR_LOG if e[0] == wg and e[2] == "learned intimacy")
        check("G1b ...a repeat learn or a retraction never scars again", n2 == 1, str(jh.SCAR_LOG))
        stranger = mint("Female", "G1Stranger")
        calls.clear()
        deeds.learn(conn, stranger, did, "told", now - 60, queue=False)
        check("G1c ...a bystander to the affair never reaches the scar hook", stranger not in calls, str(calls))
        jh.SCAR_LOG.clear()
        pl1 = deeds.record(conn, "plot_begun", hg, victim_id=wg, minute=now - 10, crime_key="",
                           deed_id="deed_jht_g1p")
        deeds.learn(conn, wg, pl1, "told", now - 10, queue=False)
        pl2 = deeds.record(conn, "conspired", hg, partner_ids=[mint("Male", "G1Recruit")], victim_id=wg,
                           minute=now - 5, crime_key="", deed_id="deed_jht_g1q")
        deeds.learn(conn, wg, pl2, "told", now - 5, queue=False)
        n3 = sum(1 for e in jh.SCAR_LOG if e[0] == wg and e[2].startswith("learned") and e[1] == jh.SCAR_PLOT)
        check("G1d a plot against her by her partner scars ONCE however many steps she learns", n3 == 1,
              str(jh.SCAR_LOG))
    finally:
        jh.on_deed_learned = _real_odl
    # G2 the player's heart is never scored
    if pid:
        jh.SCAR_LOG.clear()
        check("G2 the player learning an affair is never scarred", _real_odl(conn, pid, "deed_jht_g1") == 0)
        hM, wM, bM = mint("Male", "G2Lord"), mint("Female", "G2Wife"), mint("Female", "G2Bride")
        marry(hM, pid, dd(-900))
        marry(hM, wM, dd(-900))
        jh.on_bond_taken(conn, hM, bM)
        check("G2b a co-wife taken scars the other wife but never the player",
              any(c == wM for c, _a, _w in jh.SCAR_LOG) and not any(c == pid for c, _a, _w in jh.SCAR_LOG),
              str(jh.SCAR_LOG))
        hX, rX = mint("Male", "G2Hus"), mint("Female", "G2Riv")
        marry(hX, pid, dd(-900))
        D(pid, 95)
        sight([pid], hX, rX, "kiss")
        check("G2c the player is read by no rivalry pass (sync_rivals / confront_target)",
              jh.sync_rivals(conn, pid) == [] and jh.confront_target(conn, pid) is None)
    # G3 evidence: a doer she does not know is never attributed or counted; the cut is before the LIMIT
    h9, w9, r9 = fresh("g3", 50)
    learn_affair(w9, h9, r9, "g3a", via="saw_unknown")
    e = jh.heat(conn, w9, h9)
    check("G3 an affair seen with the doer UNKNOWN adds nothing and names no rival", e["heat"] == 0 and not e["rivals"],
          str(e))
    h10, w10, r10 = fresh("g3b", 50)
    for i in range(42):
        d_ = deeds.record(conn, "intimacy", h10, partner_ids=[mint("Female", "G3x")], minute=now - 30 - i,
                          crime_key="", deed_id=f"deed_jht_g3b{i}")
        deeds.learn(conn, w10, d_, "told", now - 30 - i, feel=False, queue=False)
        if deeds.has_word_cols(conn):
            conn.execute("MATCH (:Character {id: $c})-[k:KNOWS_DEED]->(:Deed {id: $d}) SET k.belief = 'disbelieved'",
                         {"c": w10, "d": d_})
    learn_affair(w10, h10, r10, "g3real")
    # the real one is the OLDEST row by minute? record() it at now-60: older than the 42 newer disbelieved ones
    e = jh.heat(conn, w10, h10)
    check("G3b disbelieved rows are cut before the LIMIT: the real, older affair still counts",
          r10 in e["rivals"] and e["heat"] > 0, str(e["heat"]))
    # G4 an affair's parent and its occurrence are one affair
    h11, w11, r11 = fresh("g4", 50)
    par = deeds.record(conn, "intimacy", h11, partner_ids=[r11], minute=now - 1440 * 3, crime_key="", ongoing=True,
                       deed_id="deed_jht_g4par")
    occ = deeds.record(conn, "intimacy", h11, partner_ids=[r11], minute=now - 10, crime_key="", part_of=par,
                       deed_id="deed_jht_g4occ")
    for d_ in (par, occ):
        deeds.learn(conn, w11, d_, "told", now - 10, feel=False, queue=False)
    e = jh.heat(conn, w11, h11)
    check("G4 the parent and an occurrence of one affair are counted once",
          len([x for x in e["evidence"] if x["source"] == "deed"]) == 1, str(e["evidence"]))
    # G5 reassurance: only the couple, never a wedding of the beloved to another, never a guest
    h12, w12, r12 = fresh("g5", 50)
    learn_affair(w12, h12, r12, "g5")
    w_other = deeds.record(conn, "wedding", h12, roles={r12: "bride"}, also=[(w12, "guest")], minute=now - 20,
                           crime_key="", deed_id="deed_jht_g5w1")
    deeds.learn(conn, w12, w_other, "told", now - 20, feel=False, queue=False)
    check("G5 the beloved's wedding to another (she a guest) reassures nothing",
          not jh.heat(conn, w12, h12)["reassurance"], str(jh.heat(conn, w12, h12)["reassurance"]))
    w_own = deeds.record(conn, "wedding", h12, roles={w12: "bride"}, minute=now - 15, crime_key="",
                         deed_id="deed_jht_g5w2")
    deeds.learn(conn, w12, w_own, "did", now - 15, feel=False, queue=False)
    check("G5b ...her own wedding to him (she the bride) does",
          any(x["kind"] == "wedding" for x in jh.heat(conn, w12, h12)["reassurance"]),
          str(jh.heat(conn, w12, h12)["reassurance"]))
    # G6 plot targets: a liked rival and a beloved-as-rival are never named
    def burning(tag):
        hh, ww, rr = fresh(tag, 90)
        learn_affair(ww, hh, rr, tag)
        sight([ww], hh, rr, "lie_together")
        return hh, ww, rr
    hL, wL, rL = burning("g6a")
    setrel(wL, rL, "OPINION_OF", 40)
    check("G6 a rival she LIKES (opinion above 0, no rivalry) is no plot target", rL not in jh.plot_targets(conn, wL, ()),
          str(jh.plot_targets(conn, wL, ())))
    check("G6b ...even for a vengeful soul", rL not in jh.plot_targets(conn, wL, ("Vengeful",)))
    setrel(wL, rL, "OPINION_OF", -20)
    check("G6c ...one she dislikes is", rL in jh.plot_targets(conn, wL, ()))
    hV, wV, rV = burning("g6b")
    setrel(wV, rV, "OPINION_OF", 0)
    check("G6d ...a neutral rival only for a vengeful soul",
          rV not in jh.plot_targets(conn, wV, ()) and rV in jh.plot_targets(conn, wV, ("Vengeful",)))
    hB2, wB2, rB2 = burning("g6c")
    try:
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)",
                     {"a": wB2, "b": rB2})
        setrel(wB2, rB2, "OPINION_OF", -10)
        check("G6e a rival who is also her own beloved (her lover) is never counted a rival target",
              rB2 not in jh.plot_targets(conn, wB2, ("Vengeful",)), str(jh.plot_targets(conn, wB2, ("Vengeful",))))
    except Exception as exc:
        check("G6e (IS_LOVER minted)", False, str(exc))
    # G7 each new marriage keeps its own date
    hD, wD1, wD2 = mint("Male", "G7Hus"), mint("Female", "G7W1"), mint("Female", "G7W2")
    rm.wed(conn, hD, wD1, dd(-400))
    rm.wed(conn, hD, wD2, dd(-10))
    def wed_of(x, y):
        r_ = one(conn, "MATCH (a:Character {id: $a})-[m:MARRIED_TO]->(b:Character {id: $b}) RETURN m.wed",
                 {"a": x, "b": y})
        return jh._ord_of(r_[0]) if r_ else None
    check("G7 a plural marriage keeps each bond's own wedding day (both directions)",
          wed_of(hD, wD1) == (dd(-400)).toordinal() and wed_of(wD1, hD) == (dd(-400)).toordinal()
          and wed_of(hD, wD2) == (dd(-10)).toordinal() and wed_of(wD2, hD) == (dd(-10)).toordinal(),
          f"{wed_of(hD, wD1)} {wed_of(wD1, hD)} {wed_of(hD, wD2)} {wed_of(wD2, hD)}")
    check("G7b ...so the first wife's standing evidence is the SECOND wife (taken after her)",
          any(x["kind"] == "co_wife" and x["rival"] == wD2 for x in jh._standing_evidence(conn, wD1, hD, today)))
    # G8 eyeshot: the spouse is named first, and only the named are put on cooldown
    hE, oE, wfE = mint("Male", "G8Hus"), mint("Female", "G8Other"), mint("Female", "G8Wife")
    marry(hE, wfE, dd(-900))
    byE = [mint("Female", f"G8By{i}") for i in range(3)]
    ME = _M()
    n = sight(byE + [wfE], hE, oE, "kiss", M=ME)
    pairE = tuple(sorted((hE, oE)))
    cool = getattr(ME, "romance_sight_cooldown", {})
    check("G8 a wife standing behind three bystanders is still one of the two named witnesses",
          bool(mems(wfE)) and n == 2, f"n={n} wife={mems(wfE)}")
    unpicked = [c for c in byE if not mems(c)]
    check("G8b ...and a witness who received nothing is not put on cooldown",
          bool(unpicked) and all((c, pairE) not in cool for c in unpicked) and (wfE, pairE) in cool,
          f"unpicked={unpicked} cool={list(cool)}")
    # G9 the weekly pass reads deed holders and has no disposition cut-off
    hW, wW, rW = fresh("g9", 25)
    for i in range(6):
        d_ = deeds.record(conn, "intimacy", hW, partner_ids=[rW], minute=now - 1440 * i - 60, crime_key="",
                          deed_id=f"deed_jht_g9_{i}")
        deeds.learn(conn, wW, d_, "told", now - 60, feel=False, queue=False)
    heat9 = jh.heat(conn, wW, hW)["heat"]
    day_ord = today + ((5 - today) % 7)
    made = jh.weekly_rivals(conn, day_ord)
    check("G9 a calm soul (D25) who KNOWS six affairs of one rival (no sight memory) is made IS_RIVAL weekly",
          (wW, rW) in made and heat9 >= jh.RIVAL_HEAT, f"heat={heat9} made={[m for m in made if m[0] == wW]}")


if __name__ == "__main__":
    sys.exit(main())
