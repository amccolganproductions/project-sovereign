"""
word_store_probe.py - THE WORD W0a + W0b: teller, sources, belief, hops,
reaction weight, and hush columns on KNOWS_DEED + rumour columns on Deed +
ALLEGED_IN cast door and rumour/belief guards.

W0a checks:
  (a) a 'told' learn from source S writes source/sources/hops=S's hops+1/
      belief/react_w;
  (b) via 'saw' -> hops 0, belief certain;
  (c) a repeat learn from a NEW source appends to sources, keeps the lower
      hops, raises heard->believed and returns False; from the SAME source
      changes nothing;
  (d) a 'heard' learn moves the knower's opinion of the doer by about half
      what a 'believed' learn does on a twin deed;
  (e) set_belief to 'disbelieved' reverses the move;
  (f) every new column is non-NULL on every KNOWS_DEED, Deed, and ALLEGED_IN
      row in the world after the run.

W0b checks:
  (a) a hand-made rumour Deed (rumour=true, ALLEGED_IN an actor) renders
      through deed_record.lines and deeds.known_lines with that actor named;
  (b) deeds.cast_of / cast_bulk on a rumour returns the alleged cast, and on
      a true deed returns involved;
  (c) learning the rumour moves the knower's OPINION_OF the alleged actor,
      writes no ESTEEM_OF change, no INVOLVED_IN, and no MemoryNode;
  (d) the alleged actor's deeds.infamy rises for a viewer who believes the
      rumour and drops back when set_belief(..., 'disbelieved') is called;
  (e) herald, deeds.press, and deed_witness.worth_queuing refuse the rumour
      (and worth_queuing / herald refuse a 'heard' or 'disbelieved' holding);
  (f) on a true secret deed, a 'heard' KNOWS_DEED does NOT unlock the
      hidden-trait chip in player_api._deed_known_hidden, while a 'believed'
      one DOES.

Run through the runner (it hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe word_store_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402

from db import deed_record  # noqa: E402
from db import deed_witness  # noqa: E402
from db import deeds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import herald  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import schema  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
rows = lambda q, p=None: mp._rows(conn, q, p)  # noqa: E731
schema.ensure_migrations(conn)
deeds.ensure_schema(conn)


def edge_info(cid, did):
    r = rows("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
             "RETURN r.via, r.source, r.sources, r.belief, r.hops, r.react_w, "
             "r.hushed_by, r.hush_day, r.hush_how",
             {"c": cid, "d": did})
    if not r:
        return None
    via, src, srcs, bel, hops, rw, hb, hd, hh = r[0]
    return {"via": via, "source": src, "sources": srcs, "belief": bel,
            "hops": hops, "react_w": rw, "hushed_by": hb, "hush_day": hd,
            "hush_how": hh}


def set_score(frm, to, table, val):
    cur = deeds._score(conn, frm, to, table)
    if int(val) != cur:
        de._bump_edge(conn, frm, to, table, int(val) - cur)


def run():
    pid, county, fort = mp._player_seat(conn)
    if not (pid and county and fort):
        print("SKIP: the player holds no county seat in this world")
        return
    people = [r[0] for r in rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 80")]
    titled = {r[0] for r in rows(
        "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) RETURN c.id")}
    commoners = [c for c in people
                 if not je._is_noble(conn, c) and c not in titled]
    if len(commoners) < 8:
        print("SKIP: too few commoners")
        return
    (DOER, VICTIM, S1, S2, S3, K1, K2, K3) = commoners[:8]
    now = mp._today_ord(conn) * 1440 + 600
    t0 = now - 2 * 1440

    check("A0 has_word_cols is True on the migrated world",
          deeds.has_word_cols(conn))
    check("A0b belief_of semantics (explicit wins; legacy '' by via)",
          deeds.belief_of("saw", "") == "certain"
          and deeds.belief_of("did", "") == "certain"
          and deeds.belief_of("confessed", "") == "certain"
          and deeds.belief_of("worldgen", "") == "certain"
          and deeds.belief_of("told", "") == "believed"
          and deeds.belief_of("moot", "") == "believed"
          and deeds.belief_of("told", "heard") == "heard"
          and deeds.belief_of("saw", "disbelieved") == "disbelieved")

    # ---- (b) via 'saw' -> hops 0, belief certain ---------------------------
    print("\nB. via 'saw' and 'did'")
    d1 = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                      county_id=county, minute=t0, crime_key="theft",
                      deed_id="ws_theft_1", witnesses=[S1])
    e_s1 = edge_info(S1, d1)
    e_doer = edge_info(DOER, d1)
    check("B1 via 'saw' writes hops=0, belief='certain', react_w=100",
          bool(e_s1) and e_s1["via"] == "saw" and e_s1["hops"] == 0
          and e_s1["belief"] == "certain" and e_s1["react_w"] == 100
          and e_s1["source"] == "" and e_s1["sources"] == "",
          str(e_s1))
    check("B2 via 'did' writes hops=0, belief='certain', react_w=100",
          bool(e_doer) and e_doer["via"] == "did" and e_doer["hops"] == 0
          and e_doer["belief"] == "certain" and e_doer["react_w"] == 100,
          str(e_doer))

    # ---- (a) 'told' learn from source S writes source/sources/hops/belief --
    print("\nA. 'told' learn from source S")
    set_score(S2, S1, "TRUST_OF", 10)
    new_s2 = deeds.learn(conn, S2, d1, "told", t0 + 1, source=S1,
                         feel=False, queue=False)
    e_s2 = edge_info(S2, d1)
    check("A1 'told' from hop-0 source S1 (trust < 40) -> hops=1, heard, w=50",
          new_s2 is True and bool(e_s2) and e_s2["source"] == S1
          and e_s2["sources"] == S1 and e_s2["hops"] == 1
          and e_s2["belief"] == "heard" and e_s2["react_w"] == 50,
          str(e_s2))

    set_score(K1, S2, "TRUST_OF", 10)
    new_k1 = deeds.learn(conn, K1, d1, "told", t0 + 2, source=S2,
                         feel=False, queue=False)
    e_k1 = edge_info(K1, d1)
    check("A2 'told' from hop-1 source S2 -> hops=2 (S2's hops + 1)",
          new_k1 is True and bool(e_k1) and e_k1["source"] == S2
          and e_k1["sources"] == S2 and e_k1["hops"] == 2
          and e_k1["belief"] == "heard" and e_k1["react_w"] == 50,
          str(e_k1))

    set_score(S3, S1, "TRUST_OF", 55)
    new_s3 = deeds.learn(conn, S3, d1, "told", t0 + 2, source=S1,
                         feel=False, queue=False)
    e_s3 = edge_info(S3, d1)
    check("A3 'told' from trusted source (trust >= 40) -> belief='believed', w=100",
          new_s3 is True and bool(e_s3) and e_s3["source"] == S1
          and e_s3["hops"] == 1 and e_s3["belief"] == "believed"
          and e_s3["react_w"] == 100,
          str(e_s3))

    # ---- (c) repeat learn from SAME vs NEW source --------------------------
    print("\nC. repeat learn corroboration")
    rep_same = deeds.learn(conn, K1, d1, "told", t0 + 3, source=S2,
                           feel=False, queue=False)
    e_k1_same = edge_info(K1, d1)
    check("C1 repeat learn from SAME source returns False and changes nothing",
          rep_same is False and e_k1_same == e_k1, str(e_k1_same))

    set_score(K1, S1, "TRUST_OF", 10)
    rep_new = deeds.learn(conn, K1, d1, "told", t0 + 4, source=S1,
                          feel=False, queue=False)
    e_k1_new = edge_info(K1, d1)
    check("C2 repeat learn from NEW source appends to sources, keeps lower "
          "hops (min(2, 1)=1), raises heard->believed, returns False",
          rep_new is False and bool(e_k1_new)
          and e_k1_new["source"] == S2
          and e_k1_new["sources"] == f"{S2},{S1}"
          and e_k1_new["hops"] == 1
          and e_k1_new["belief"] == "believed"
          and e_k1_new["react_w"] == 100,
          str(e_k1_new))

    set_score(K1, S3, "TRUST_OF", 10)
    rep_3 = deeds.learn(conn, K1, d1, "told", t0 + 5, source=S3,
                        feel=False, queue=False)
    e_k1_3 = edge_info(K1, d1)
    check("C3 third source with higher hops (2) keeps hops=1 and never lowers belief",
          rep_3 is False and bool(e_k1_3)
          and e_k1_3["sources"] == f"{S2},{S1},{S3}"
          and e_k1_3["hops"] == 1
          and e_k1_3["belief"] == "believed",
          str(e_k1_3))

    # ---- (d) & (e) reaction scaling by belief and reversal -----------------
    print("\nD & E. reaction scaling and set_belief reversal")
    conn.execute("MATCH (c:Character {id: $c}) SET c.values = []", {"c": K2})
    set_score(K2, DOER, "OPINION_OF", 50)
    set_score(K2, DOER, "TRUST_OF", 50)
    set_score(K2, VICTIM, "OPINION_OF", 60)
    set_score(K2, S1, "TRUST_OF", 10)
    set_score(K2, S3, "TRUST_OF", 60)

    d_heard = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                           county_id=county, minute=t0 + 10, crime_key="theft",
                           deed_id="ws_twin_heard", witnesses=[S1])
    d_bel = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0 + 11, crime_key="theft",
                         deed_id="ws_twin_bel", witnesses=[S3])

    op0 = deeds._score(conn, K2, DOER, "OPINION_OF")
    deeds.learn(conn, K2, d_heard, "told", t0 + 12, source=S1,
                feel=True, queue=False)
    op1 = deeds._score(conn, K2, DOER, "OPINION_OF")
    delta_heard = op1 - op0

    deeds.learn(conn, K2, d_bel, "told", t0 + 13, source=S3,
                feel=True, queue=False)
    op2 = deeds._score(conn, K2, DOER, "OPINION_OF")
    delta_bel = op2 - op1

    check("D1 'heard' learn moves opinion of doer by about half of 'believed'",
          delta_heard < 0 and delta_bel < 0
          and abs(delta_heard - (delta_bel / 2.0)) <= 1.0,
          f"delta_heard={delta_heard}, delta_bel={delta_bel}")

    ch_bel = deeds.set_belief(conn, K2, d_bel, "disbelieved", t0 + 14,
                              feel=True)
    op3 = deeds._score(conn, K2, DOER, "OPINION_OF")
    e_bel_dis = edge_info(K2, d_bel)
    check("E1 set_belief to 'disbelieved' reverses the believed move",
          ch_bel is True and op3 == op1
          and bool(e_bel_dis) and e_bel_dis["belief"] == "disbelieved"
          and e_bel_dis["react_w"] == 0,
          f"op3={op3} (want {op1}), edge={e_bel_dis}")

    ch_heard = deeds.set_belief(conn, K2, d_heard, "disbelieved", t0 + 15,
                                feel=True)
    op4 = deeds._score(conn, K2, DOER, "OPINION_OF")
    e_heard_dis = edge_info(K2, d_heard)
    check("E2 set_belief to 'disbelieved' reverses the heard move back to start",
          ch_heard is True and op4 == op0
          and bool(e_heard_dis) and e_heard_dis["belief"] == "disbelieved"
          and e_heard_dis["react_w"] == 0,
          f"op4={op4} (want {op0}), edge={e_heard_dis}")

    ch_noop = deeds.set_belief(conn, K2, d_heard, "disbelieved", t0 + 16,
                               feel=True)
    check("E3 set_belief to same belief returns False and moves nothing",
          ch_noop is False and deeds._score(conn, K2, DOER, "OPINION_OF") == op0)

    # ---- W0b: ALLEGED_IN cast door, rumour guards, belief gates ------------
    print("\nG. W0b rumour cast door, rendering, opinion/esteem/infamy, guards")
    r_id = "ws_rumour_1"
    r_sev = int(deeds.severity_of("theft", "theft"))
    conn.execute(
        "CREATE (:Deed {id: $id, kind: 'theft', place_id: '', "
        "fort_id: $fort, county_id: $county, minute: $minute, "
        "since_year: 0, ongoing: false, crime_key: 'theft', "
        "forum: 'secular', victim_id: $victim, severity: $sev, "
        "facts: '', ref_id: '', punishment: '', absolved: false, "
        "absolved_by: '', origin: 'slander', text: '', "
        "since_text: '', end_minute: 0, part_of: '', "
        "rumour: true, rumour_of: '', rumour_origin: 'slander', "
        "rumour_by: $by})",
        {"id": r_id, "fort": fort, "county": county, "minute": t0 + 20,
         "victim": VICTIM, "sev": r_sev, "by": S1})
    conn.execute(
        "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
        "CREATE (c)-[:ALLEGED_IN {role: 'actor', text: ''}]->(d)",
        {"c": DOER, "d": r_id})
    conn.execute(
        "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
        "CREATE (c)-[:ALLEGED_IN {role: 'victim', text: ''}]->(d)",
        {"c": VICTIM, "d": r_id})
    deeds.learn(conn, S1, r_id, "did", t0 + 20, feel=False, queue=False)

    # W0b (b): cast_of and cast_bulk
    expected_alleged = sorted([(DOER, "actor"), (VICTIM, "victim")],
                              key=lambda x: (x[1], x[0]))
    cb = deeds.cast_bulk(conn, [r_id, d1])
    check("G1 cast_of / cast_bulk return ALLEGED_IN on rumour and INVOLVED_IN on true deed",
          deeds.cast_of(conn, r_id) == expected_alleged
          and deeds.cast_of(conn, d1) == deeds.involved(conn, d1)
          and cb.get(r_id) == expected_alleged
          and cb.get(d1) == deeds.involved(conn, d1),
          f"cast_of(r)={deeds.cast_of(conn, r_id)}, cb={cb}")

    # W0b (c): learning the rumour moves OPINION_OF, writes no ESTEEM_OF change,
    # no INVOLVED_IN, and no MemoryNode
    conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Honest']",
                 {"c": K3})
    set_score(K3, DOER, "OPINION_OF", 50)
    set_score(K3, DOER, "TRUST_OF", 50)
    set_score(K3, DOER, "ESTEEM_OF", 10)
    set_score(K3, VICTIM, "OPINION_OF", 60)
    set_score(K3, S1, "TRUST_OF", 60)
    nk.ensure_knows_name(conn, K3, DOER, "spoken", t0)
    nk.ensure_knows_name(conn, K3, VICTIM, "spoken", t0)

    op_k3_0 = deeds._score(conn, K3, DOER, "OPINION_OF")
    est_k3_0 = deeds._score(conn, K3, DOER, "ESTEEM_OF")
    inf_k3_0 = deeds.infamy(conn, K3, DOER)
    mem_k3_0 = int(rows(
        "MATCH (:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
        "RETURN count(m)", {"c": K3})[0][0])

    deeds.learn(conn, K3, r_id, "told", t0 + 21, source=S1,
                feel=True, queue=False)
    op_k3_1 = deeds._score(conn, K3, DOER, "OPINION_OF")
    est_k3_1 = deeds._score(conn, K3, DOER, "ESTEEM_OF")
    inv_r = int(rows(
        "MATCH ()-[r:INVOLVED_IN]->(:Deed {id: $d}) RETURN count(r)",
        {"d": r_id})[0][0])
    mem_k3_1 = int(rows(
        "MATCH (:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
        "RETURN count(m)", {"c": K3})[0][0])
    check("G2 learning rumour moves OPINION_OF alleged actor, writes no "
          "ESTEEM_OF change, no INVOLVED_IN, and no MemoryNode",
          op_k3_1 < op_k3_0 and est_k3_1 == est_k3_0
          and inv_r == 0 and mem_k3_1 == mem_k3_0,
          f"op={op_k3_0}->{op_k3_1}, est={est_k3_0}->{est_k3_1}, "
          f"inv_r={inv_r}, mem={mem_k3_0}->{mem_k3_1}")

    # W0b (a): rumour renders through deed_record.lines and deeds.known_lines
    doer_name = rows("MATCH (c:Character {id: $c}) RETURN c.name",
                     {"c": DOER})[0][0]
    rec_lines = deed_record.lines(conn, K3, [r_id], as_you=False)
    kn_lines = deeds.known_lines(conn, K3, present_ids=[DOER], now=t0 + 25)
    check("G3 rumour renders through deed_record.lines and deeds.known_lines "
          "with alleged actor named",
          bool(rec_lines) and any(doer_name in ln for ln in rec_lines)
          and bool(kn_lines) and any(doer_name in ln for ln in kn_lines),
          f"doer={doer_name}, rec={rec_lines}, kn={kn_lines}")

    # W0b (d): infamy rises for viewer who believes rumour and drops back on disbelieved
    inf_k3_1 = deeds.infamy(conn, K3, DOER)
    check("G4a alleged actor's infamy rises when viewer believes rumour",
          inf_k3_1 == inf_k3_0 + r_sev,
          f"inf_0={inf_k3_0}, inf_1={inf_k3_1}, r_sev={r_sev}")

    deeds.set_belief(conn, K3, r_id, "disbelieved", t0 + 22, feel=True)
    inf_k3_2 = deeds.infamy(conn, K3, DOER)
    kb_def = [d["id"] for d in deeds.known_by(conn, K3, limit=None)]
    kb_all = [d["id"] for d in deeds.known_by(conn, K3, limit=None,
                                              include_disbelieved=True)]
    check("G4b set_belief('disbelieved') drops rumour from infamy and known_by",
          inf_k3_2 == inf_k3_0 and r_id not in kb_def and r_id in kb_all
          and deeds._score(conn, K3, DOER, "OPINION_OF") == op_k3_0,
          f"inf_2={inf_k3_2}, in_def={r_id in kb_def}, in_all={r_id in kb_all}")

    # Restore believed for W0b (e)
    deeds.set_belief(conn, K3, r_id, "believed", t0 + 23, feel=True)
    herald.ensure_heralds(conn)
    hp = herald.herald_of(conn, pid)
    if not hp:
        cands = herald.candidates(conn, pid)
        if cands:
            herald.appoint(conn, pid, cands[0]["cid"])
            hp = herald.herald_of(conn, pid)
    deeds.learn(conn, pid, r_id, "told", t0 + 23, source=S1,
                feel=False, queue=False)
    deeds.set_belief(conn, pid, r_id, "believed", t0 + 23, feel=False)
    # User's rule (WP-TRUTH): the herald cries any deed the lord holds (true or
    # tale); _knows gates on belief, never on d.rumour.
    proc_r = (herald.proclaim(conn, hp, r_id, fort, now_min=t0 + 24)
              if hp else {"ok": True})
    press_r = deeds.press(conn, K3, r_id, t0 + 24)
    press_case = je.case_of(conn, press_r) if press_r else None
    wq_r = deed_witness.worth_queuing(conn, K3, r_id)
    wq_heard = deed_witness.worth_queuing(conn, S2, d1)
    wq_dis = deed_witness.worth_queuing(conn, K2, d_heard)
    hk_r = herald._knows(conn, K3, r_id)
    hk_heard = herald._knows(conn, S2, d1)
    hk_dis = herald._knows(conn, K2, d_heard)
    check("G5 herald cries a held rumour (user's rule: no truth oracle) while "
          "refusing heard/disbelieved NPC holdings; deed_witness.worth_queuing "
          "refuses rumours and heard/disbelieved; deeds.press marks a rumour "
          "case rumour_deed against its alleged actor",
          bool(proc_r.get("ok"))
          and press_r == f"case_press_{r_id}"
          and bool(press_case) and press_case.get("accused_id") == DOER
          and (press_case.get("detail_obj") or {}).get("rumour_deed") is True
          and wq_r is False
          and wq_heard is False and wq_dis is False
          and hk_r is True and hk_heard is False and hk_dis is False,
          f"proc_r={proc_r}, press_r={press_r}, press_case={press_case}, "
          f"wq_r={wq_r}, wq_heard={wq_heard}, wq_dis={wq_dis}, "
          f"hk=({hk_r},{hk_heard},{hk_dis})")

    # FIX-A (11-29): the HTTP route too never refuses a held tale for being a
    # tale (it had its own d.rumour gate). Any other refusal (herald out, order
    # gate) is fine; only a reason that names the rumour is an oracle.
    import herald_api
    from fastapi import HTTPException
    herald_api.configure(conn)
    try:
        route_r = herald_api.herald_proclaim(
            herald_api.ProclaimBody(deed_id=r_id, place_id=fort)) or {}
        route_why = str(route_r.get("reason") or "")
    except HTTPException as exc:
        route_why = str(exc.detail or "")
    check("G5b POST /api/herald/proclaim never refuses a held tale as a rumour",
          "rumour" not in route_why.lower(), f"reason={route_why!r}")

    # W0b (f): secret deed hidden-trait chip gated on believed/certain
    old_ht = list(rows("MATCH (c:Character {id: $c}) RETURN c.hidden_traits",
                       {"c": DOER})[0][0] or [])
    if "Thief" not in old_ht:
        conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = $h",
                     {"c": DOER, "h": old_ht + ["Thief"]})
    # Clear any prior theft deeds pid might know of DOER so d_sec is the sole test
    conn.execute(
        "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed)"
        "<-[:INVOLVED_IN]-(c:Character {id: $c}) DELETE r",
        {"p": pid, "c": DOER})
    d_sec = deeds.record(conn, "theft", DOER, victim_id=VICTIM, fort_id=fort,
                         county_id=county, minute=t0 + 30, crime_key="theft",
                         deed_id="ws_sec_theft", witnesses=[S1])
    set_score(pid, S1, "TRUST_OF", 10)
    deeds.learn(conn, pid, d_sec, "told", t0 + 31, source=S1,
                feel=False, queue=False)
    ht_heard = player_api._deed_known_hidden(pid, DOER, ["Thief"])
    deeds.set_belief(conn, pid, d_sec, "believed", t0 + 32, feel=False)
    ht_bel = player_api._deed_known_hidden(pid, DOER, ["Thief"])
    deeds.set_belief(conn, pid, d_sec, "disbelieved", t0 + 33, feel=False)
    ht_dis = player_api._deed_known_hidden(pid, DOER, ["Thief"])
    check("G6 a 'told' KNOWS_DEED does NOT unlock hidden-trait chip in "
          "player_api._deed_known_hidden regardless of belief (heard/believed/disbelieved)",
          ht_heard == [] and ht_bel == [] and ht_dis == [],
          f"heard={ht_heard}, bel={ht_bel}, dis={ht_dis}")
    conn.execute(
        "MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
        {"p": pid, "d": d_sec})
    deeds.learn(conn, pid, d_sec, "saw", t0 + 34, feel=False, queue=False)
    ht_saw = player_api._deed_known_hidden(pid, DOER, ["Thief"])
    check("G6b the same deed learned by 'saw' DOES unlock hidden-trait chip",
          ht_saw == ["Thief"], f"saw={ht_saw}")

    # FIX-A: a confession names a real hidden trait from ref_id (Heretic), never a
    # pair marker ('Secret Child') nor a case id
    d_her = deeds.record(conn, "concealment", DOER, fort_id=fort, county_id=county,
                         minute=t0 + 35, ref_id="Heretic", deed_id="ws_conf_heretic")
    d_sc = deeds.record(conn, "intimacy", DOER, partner_ids=[S3], fort_id=fort,
                        county_id=county, minute=t0 + 36, ref_id="Secret Child",
                        deed_id="ws_conf_secret_child")
    for _dx in (d_her, d_sc):
        if _dx:
            deeds.learn(conn, pid, _dx, "confessed", t0 + 37, feel=False, queue=False)
    ht_conf = player_api._deed_known_hidden(pid, DOER, [])
    check("G6c a confession reveals a ref_id hidden trait (Heretic) and never "
          "'Secret Child' as a trait",
          bool(d_her) and "Heretic" in ht_conf and "Secret Child" not in ht_conf,
          f"conf={ht_conf}, d_her={d_her}, d_sc={d_sc}")

    # FIX-A: "What they hide" - a tale the lord PLANTED (via 'did') is never her
    # secret; a tale she confessed reads her own first-person line, as a true
    # secret does (no third-person tell)
    def _tale(tid, victim, minute_):
        conn.execute(
            "CREATE (:Deed {id: $id, kind: 'theft', place_id: '', "
            "fort_id: $fort, county_id: $county, minute: $minute, "
            "since_year: 0, ongoing: false, crime_key: 'theft', "
            "forum: 'secular', victim_id: $victim, severity: $sev, "
            "facts: '', ref_id: '', punishment: '', absolved: false, "
            "absolved_by: '', origin: 'slander', text: '', "
            "since_text: '', end_minute: 0, part_of: '', "
            "rumour: true, rumour_of: '', rumour_origin: 'planted', "
            "rumour_by: $by})",
            {"id": tid, "fort": fort, "county": county, "minute": minute_,
             "victim": victim, "sev": r_sev, "by": pid})
        conn.execute(
            "MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
            "CREATE (c)-[:ALLEGED_IN {role: 'actor', text: ''}]->(d)",
            {"c": DOER, "d": tid})
        return deeds.get(conn, tid)
    t_plant = _tale("ws_tale_planted", S2, t0 + 38)
    t_conf = _tale("ws_tale_confessed", S3, t0 + 39)
    deeds.learn(conn, pid, t_plant["id"], "did", t0 + 38, feel=False, queue=False)
    deeds.learn(conn, pid, t_conf["id"], "confessed", t0 + 39, feel=False, queue=False)
    hide = next((r_["text"] for r_ in player_api._soul_rows(pid, DOER, lambda k: False)
                 if r_.get("key") == "secret"), "")
    ln_plant = deeds.render_secret(conn, DOER, t_plant, inv=deeds.cast_of(conn, t_plant))
    ln_conf = deeds.render_secret(conn, DOER, t_conf, inv=deeds.cast_of(conn, t_conf))
    check("G6d 'What they hide' shows a confessed tale in her own first-person "
          "line and never a tale the lord planted himself",
          bool(ln_conf) and ln_conf in hide and ln_plant not in hide,
          f"hide={hide!r}, conf={ln_conf!r}, plant={ln_plant!r}")

    # ---- (f) no NULLs on any KNOWS_DEED, Deed, or ALLEGED_IN row -----------
    print("\nF. Kuzu law 10 non-NULL check")
    kd_bad = rows(
        "MATCH ()-[r:KNOWS_DEED]->() WHERE r.source IS NULL "
        "OR r.sources IS NULL OR r.belief IS NULL OR r.hops IS NULL "
        "OR r.react_w IS NULL OR r.hushed_by IS NULL "
        "OR r.hush_day IS NULL OR r.hush_how IS NULL RETURN count(r)")
    check("F1 every new column is non-NULL on every KNOWS_DEED row",
          bool(kd_bad) and int(kd_bad[0][0]) == 0, str(kd_bad))

    d_bad = rows(
        "MATCH (d:Deed) WHERE d.rumour IS NULL OR d.rumour_of IS NULL "
        "OR d.rumour_origin IS NULL OR d.rumour_by IS NULL RETURN count(d)")
    check("F2 every new column is non-NULL on every Deed row",
          bool(d_bad) and int(d_bad[0][0]) == 0, str(d_bad))

    al_bad = rows(
        "MATCH ()-[r:ALLEGED_IN]->() WHERE r.role IS NULL "
        "OR r.text IS NULL RETURN count(r)")
    check("F3 every column is non-NULL on every ALLEGED_IN row",
          bool(al_bad) and int(al_bad[0][0]) == 0, str(al_bad))


try:
    run()
except Exception as exc:
    import traceback
    traceback.print_exc()
    check("the probe ran without an exception", False, repr(exc))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
