"""feudal_player_probe.py — End-to-end verification of Epic 2 Loop 2 (Feudal Statecraft Unlocked for the Player):
1. Inheritance Relief: player Matter (Collect instalments vs Forgive relief), coin conservation,
   same-month idempotency, +10 opinion, relief_forgiven deed & virtues.judge() Forgiving/Generous.
2. Customary Aids (OI-2163): player triggers (eldest daughter marriage, dubbed eldest son, ransom),
   council-tableable ask_aid motion (coin-conserving, aid_asked deed) vs Spare your vassals.
3. King's Fifteenth Subsidy (OI-2164): player King/Emperor cause gating, council-tableable
   levy_subsidy motion, rich/greedy councillor resistance (clergy exempt), coin-conserving collection,
   and subsidy_levied deed.
4. Neighbours Begging for Protection (OI-2180): player included as protector in protection.assess,
   diplomacy protection_offer letter & Matter (no silent swear), Accept vassal (real swear +
   oath_of_fealty deed + border friction) vs Refuse (cooldown blocks spam until expiry).

Run via run_probes.py on a pristine world copy:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe feudal_player_probe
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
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


def chest(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)", {"t": tid})[0])


def set_chest(conn, tid, pence):
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": tid, "g": int(pence)})


def set_gold(conn, cid, pence):
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid, "g": int(pence)})


def total_coin(conn, econ_st=None):
    from db import econ
    t = one(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0]
    c = one(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0]
    st = econ_st if econ_st is not None else econ.load(conn)
    cty = sum(int(rec.get("folk_d") or 0) + int(rec.get("church_d") or 0)
              for rec in (st.get("counties") or {}).values() if isinstance(rec, dict))
    return int(t) + int(c) + int(cty)


def rel_score(conn, table, a, b):
    r = one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score", {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


def set_rel(conn, table, a, b, score):
    conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) CREATE (a)-[:{table} {{score: $s}}]->(b)",
                 {"a": a, "b": b, "s": int(score)})


def deed_count(conn, kind, actor=""):
    if actor:
        return len(rows(conn, "MATCH (c:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                              "WHERE r.role = 'actor' AND d.kind = $k RETURN d.id ORDER BY d.id", {"a": actor, "k": kind}))
    return len(rows(conn, "MATCH (d:Deed) WHERE d.kind = $k RETURN d.id ORDER BY d.id", {"k": kind}))


def mint_war(conn, wid, cb, atk, dfd, started, status, ended=0):
    conn.execute(
        "CREATE (:WarNode {id: $id, cb: $cb, attacker_title: $a, defender_title: $d, "
        "goal_title: $d, claimant_cid: '', started_day: $s, ended_day: $e, status: $st, "
        "outcome: '', score: 0, tier: 'Count', holy: false, detail: '{}'})",
        {"id": wid, "cb": cb, "a": atk, "d": dfd, "s": int(started), "e": int(ended), "st": status})


def run(conn):
    from db import (
        council_division as cdiv,
        deeds,
        diplomacy as dp,
        econ,
        feudal_dues as fd,
        finance_engine as fe,
        lieges,
        matters,
        protection,
        ruler_ai,
        subsidy,
        titles,
        virtues,
        war_engine as we,
    )

    ph.wire(conn)
    dp.ensure_schema(conn)
    deeds.ensure_schema(conn)
    fe.ensure_schema(conn)
    we._configured["done"] = False
    we.configure(conn)

    pid = lieges.player_id(conn)
    w_ord, w_date = econ.world_date(conn)
    check("0a player exists on world copy", bool(pid))
    if not pid:
        return

    # Find an existing King realm and transfer its King title + 1 direct county to player for full loop coverage
    king_pick = None
    for ktid, in rows(conn, "MATCH (t:TitleNode {tier: 'King'}) RETURN t.id ORDER BY t.id"):
        realm = subsidy.realm_counties(conn, ktid)
        vassals = [ct for ct in sorted(realm) if realm[ct]["holder"] and realm[ct]["holder"] != pid]
        if len(vassals) >= 4:
            king_pick = (ktid, realm, vassals)
            break
    check("0b world has a King title with >= 4 vassal counties", king_pick is not None)
    if not king_pick:
        return
    ktid, realm, vassals = king_pick
    # Give player the King title (clear old holder & make King independent)
    conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": ktid})
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": ktid})
    conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": ktid})
    # Wire 2 distinct vassal Counts directly under player's King title for Relief & Aids
    v1_tid, v2_tid = vassals[0], vassals[1]
    v1_cid, v2_cid = realm[v1_tid]["holder"], realm[v2_tid]["holder"]
    for vt in (v1_tid, v2_tid):
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": vt})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                     {"t": vt, "l": ktid})
        titles.clear_independent(conn, vt)
    # Give player direct control of a 3rd county in the realm too
    own_ct = vassals[2]
    conn.execute("MATCH (:Character)-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"t": own_ct})
    conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": own_ct})
    conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": own_ct})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:TitleNode {id: $l}) CREATE (t)-[:DE_FACTO_VASSAL_OF]->(l)",
                 {"t": own_ct, "l": ktid})
    titles.clear_independent(conn, own_ct)
    matters.bump_epoch()
    ptop = lieges.top_title(conn, pid)
    check("0c player now rules King top title with direct vassals", ptop == ktid and lieges.top_tier_of(conn, pid) == "King", f"top={ptop}")

    # Ensure player has at least 4 seated councillors (for council tabling & subsidy debate test)
    existing_c = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE c.council_of = $p AND coalesce(c.is_dead, false) = false "
                                           "RETURN c.id ORDER BY c.id", {"p": pid})]
    pool_c = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                                       "AND c.id <> $p AND NOT c.id IN $ex "
                                       "RETURN c.id ORDER BY c.id LIMIT 12",
                                 {"p": pid, "ex": existing_c + [v1_cid, v2_cid]})]
    for cid_add in pool_c[:max(0, 4 - len(existing_c))]:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": cid_add, "p": pid})
        existing_c.append(cid_add)
    seated = existing_c[:4]

    # ========================================================================
    # 1. INHERITANCE RELIEF (Collect instalments vs Forgive relief)
    # ========================================================================
    print("\n1. Inheritance Relief (player Matter: Collect instalments vs Forgive relief)")
    st = fe._load_state(conn)
    st.setdefault("relief_due", {})[v1_tid] = {"liege_tid": ktid, "owed_d": 600, "inst_d": 50, "since": w_ord}
    st["relief_due"][v2_tid] = {"liege_tid": ktid, "owed_d": 360, "inst_d": 30, "since": w_ord}
    fe._save_state(conn, st)
    set_chest(conn, v1_tid, 400)
    set_chest(conn, ktid, 1000)
    matters.bump_epoch()

    dock1 = matters.docket(conn, pid)
    r1_card = next((m for m in dock1 if m["id"] == f"relief:{v1_tid}"), None)
    r2_card = next((m for m in dock1 if m["id"] == f"relief:{v2_tid}"), None)
    r1_vids = {v["id"] for v in (r1_card or {}).get("verbs") or []}
    check("1a relief_due vassals surface as player Matters with collect_relief and forgive_relief",
          bool(r1_card) and bool(r2_card) and {"collect_relief", "forgive_relief"} <= r1_vids,
          f"r1={bool(r1_card)} r2={bool(r2_card)} verbs={r1_vids}")

    # 1b Collect instalments: moves 1 instalment, coin conserved, same-month idempotent, next-month collects
    coin0 = total_coin(conn)
    rc = matters.act(conn, pid, f"relief:{v1_tid}", "collect_relief")
    coin1 = total_coin(conn)
    st_after_c = fe._load_state(conn)
    dock1b = matters.docket(conn, pid)
    check("1b collect_relief collects first instalment, conserves coin, keeps schedule, clears card",
          rc.get("ok") is True and rc.get("paid_d") == 50 and rc.get("owed_d") == 550
          and chest(conn, v1_tid) == 350 and chest(conn, ktid) == 1050 and coin1 == coin0
          and (st_after_c.get("relief_due") or {}).get(v1_tid, {}).get("owed_d") == 550
          and not any(m["id"] == f"relief:{v1_tid}" for m in dock1b),
          f"rc={rc} v1={chest(conn, v1_tid)} k={chest(conn, ktid)} coin={coin0}->{coin1}")

    mkey_same = f"{w_date.year:04d}-{w_date.month:02d}"
    m1_ord = datetime.date(w_date.year, w_date.month, 1).toordinal()
    diff_day_ord = datetime.date(w_date.year, w_date.month, 15 if w_date.day != 15 else 20).toordinal()
    paid_dup_m1 = fe._pay_relief_instalments(conn, st_after_c, {v1_tid: {}, ktid: {}}, mkey_same, m1_ord)
    rc_dup_day = fd.collect_relief(conn, v1_tid, diff_day_ord, state=st_after_c)
    paid_next = fe._pay_relief_instalments(conn, st_after_c, {v1_tid: {}, ktid: {}}, "9999-12", w_ord + 31)
    check("1c monthly step (day=1) & different-day collect_relief skip same-month double-collection, next month collects cleanly",
          paid_dup_m1 == 0 and rc_dup_day.get("paid_d") == 0 and paid_next == 50
          and chest(conn, v1_tid) == 300 and chest(conn, ktid) == 1100 and total_coin(conn) == coin0,
          f"dup_m1={paid_dup_m1} dup_day={rc_dup_day} next={paid_next}")

    # 1d Forgive relief: +10 opinion, relief_forgiven deed, virtues.judge (Forgiving/Generous), 0 coin moved
    conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Forgiving', 'Generous'], c.visible_traits = ['Forgiving', 'Generous']", {"c": v2_cid})
    set_rel(conn, "OPINION_OF", v2_cid, pid, 10)
    set_rel(conn, "ESTEEM_OF", v2_cid, pid, 0)
    deeds_rf0 = deed_count(conn, "relief_forgiven", pid)
    coin_f0 = total_coin(conn)
    rf = matters.act(conn, pid, f"relief:{v2_tid}", "forgive_relief")
    st_after_f = fe._load_state(conn)
    op_f1 = rel_score(conn, "OPINION_OF", v2_cid, pid)
    est_f1 = rel_score(conn, "ESTEEM_OF", v2_cid, pid)
    check("1d forgive_relief clears debt, moves 0 coin, grants +10 opinion, mints relief_forgiven & moves esteem via virtues.judge",
          rf.get("ok") is True and rf.get("forgiven_d") == 360 and total_coin(conn) == coin_f0
          and v2_tid not in (st_after_f.get("relief_due") or {})
          and op_f1 >= 20 and deed_count(conn, "relief_forgiven", pid) == deeds_rf0 + 1
          and est_f1 > 0 and virtues.DEED_VIRTUES.get("relief_forgiven") == (("Forgiving", "Generous"), ()),
          f"rf={rf} op={op_f1} est={est_f1} deeds={deeds_rf0}->{deed_count(conn, 'relief_forgiven', pid)}")
    rf_dup = fd.forgive_relief(conn, v2_tid, w_ord)
    check("1e forgiving already-settled relief fails cleanly without farming opinion",
          rf_dup.get("ok") is False and rel_score(conn, "OPINION_OF", v2_cid, pid) == op_f1, f"dup={rf_dup}")

    # ========================================================================
    # 2. CUSTOMARY AIDS (OI-2163: marriage, dubbing, ransom; ask vs spare)
    # ========================================================================
    print("\n2. Customary Aids (OI-2163: marriage/dubbing/ransom, council-tableable ask_aid vs spare_vassals)")
    female_cand = one(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.gender = 'Female' "
                            "AND c.id <> $p RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})[0]
    male_cands = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.gender = 'Male' "
                                           "AND c.id <> $p AND NOT c.id IN $ex RETURN c.id ORDER BY c.id LIMIT 2",
                                     {"p": pid, "ex": [v1_cid, v2_cid, *seated]})]
    daughter_cid, son_cid, groom_cid = female_cand, male_cands[0], male_cands[1]
    conn.execute("MATCH (:Character {id: $p})-[r:IS_PARENT_OF]->(:Character) DELETE r", {"p": pid})
    for q in ("MATCH (a:Character {id: $d})-[r:MARRIED_TO]->(:Character) DELETE r",
              "MATCH (:Character)-[r:MARRIED_TO]->(a:Character {id: $d}) DELETE r",
              "MATCH (a:Character {id: $d})-[r:WIDOW_OF]->(:Character) DELETE r"):
        conn.execute(q, {"d": daughter_cid})
    conn.execute("MATCH (p:Character {id: $p}), (d:Character {id: $d}) CREATE (p)-[:IS_PARENT_OF]->(d)", {"p": pid, "d": daughter_cid})
    conn.execute("MATCH (p:Character {id: $p}), (s:Character {id: $s}) CREATE (p)-[:IS_PARENT_OF]->(s)", {"p": pid, "s": son_cid})
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $dob", {"c": daughter_cid, "dob": datetime.date(1045, 1, 1)})
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $dob", {"c": son_cid, "dob": datetime.date(1044, 1, 1)})

    # 2a Eldest daughter marriage trigger -> council-tableable ask_aid
    st_a = fe._load_state(conn)
    st_a.pop("wed_daughters", None)
    st_a.pop("player_aids_due", None)
    st_a.pop("aids_declined", None)
    st_a["aids_asked"] = {k: v for k, v in (st_a.get("aids_asked") or {}).items() if not k.startswith("aid_")}
    fe._save_state(conn, st_a)

    titles_b, lm_b, _dem_b = fe._bulk_world(conn)
    strengths_b = ruler_ai.realm_strengths(titles_b, lm_b)
    res_v1 = fd._vassal_reserve(conn, v1_tid, "Count", v1_cid, st_a, strengths_b)
    set_chest(conn, v1_tid, res_v1 + 3000)
    set_chest(conn, ktid, 1000)

    coin_w0 = total_coin(conn)
    rw = fd.on_wedding_aid(conn, pid, daughter_cid, groom_cid, w_ord)
    matters.bump_epoch()
    aid_key_m = f"aid_marry|{pid}|{daughter_cid}"
    mid_m = f"feudal_aid:{aid_key_m}"
    dock2 = matters.docket(conn, pid)
    card_m = next((m for m in dock2 if m["id"] == mid_m), None)
    check("2a eldest daughter marriage queues player aid trigger (0 coin auto-levied) and surfaces council-tableable Matter",
          rw.get("reason") == "player_asks_by_chip" and total_coin(conn) == coin_w0
          and bool(card_m) and card_m.get("motion", {}).get("kind") == "ask_aid"
          and {"table", "decree", "spare_vassals"} <= {v["id"] for v in card_m.get("verbs") or []},
          f"rw={rw} card={bool(card_m)}")

    rt_m = matters.act(conn, pid, mid_m, "table")
    ag_m = matters.agenda(conn, matters.council_title_id(conn, pid))
    check("2b ask_aid motion tables cleanly onto council agenda with proposal line & table fact",
          rt_m.get("ok") is True and any(it["matter_id"] == mid_m for it in ag_m)
          and bool(matters.strategic_proposal_line(card_m["motion"]))
          and bool(matters.feudal_table_fact(conn, "ask_aid", card_m["motion"]["args"])),
          f"rt={rt_m}")

    deeds_aid0 = deed_count(conn, "aid_asked", pid)
    coin_a0, k_before = total_coin(conn), chest(conn, ktid)
    rd_m = matters.act(conn, pid, mid_m, "decree")
    coin_a1, k_after = total_coin(conn), chest(conn, ktid)
    ag_m2 = matters.agenda(conn, matters.council_title_id(conn, pid))
    check("2c enacting ask_aid raises coin into top title, conserves total coin, mints aid_asked deed & clears agenda/card",
          rd_m.get("ok") is True and k_after > k_before and coin_a1 == coin_a0
          and deed_count(conn, "aid_asked", pid) == deeds_aid0 + 1
          and not any(it["matter_id"] == mid_m for it in ag_m2)
          and not any(m["id"] == mid_m for m in matters.docket(conn, pid)),
          f"rd={rd_m} k={k_before}->{k_after} coin={coin_a0}->{coin_a1}")

    # 2d Eldest son dubbing trigger + Spare your vassals
    deeds.record(conn, "knighting", son_cid, roles={pid: "lord"}, place_id="", fort_id="",
                 minute=w_ord * 1440 + 600, origin="play", witnesses=[], crime_key="")
    matters.bump_epoch()
    mid_kn = f"feudal_aid:aid_heir|{pid}|{son_cid}"
    card_kn = next((m for m in matters.docket(conn, pid) if m["id"] == mid_kn), None)
    coin_sp0 = total_coin(conn)
    matters.act(conn, pid, mid_kn, "table")
    rsp = matters.act(conn, pid, mid_kn, "spare_vassals")
    check("2d dubbed eldest son triggers knighting aid Matter; spare_vassals declines with 0 coin moved & clears card/agenda",
          bool(card_kn) and rsp.get("ok") is True and total_coin(conn) == coin_sp0
          and not any(m["id"] == mid_kn for m in matters.docket(conn, pid))
          and not any(it["matter_id"] == mid_kn for it in matters.agenda(conn, matters.council_title_id(conn, pid))),
          f"card={bool(card_kn)} rsp={rsp}")

    # 2e Player ransom trigger
    rr = fd.on_ransom_aid(conn, pid, w_ord, day=w_ord)
    matters.bump_epoch()
    mid_rn = f"feudal_aid:aid_ransom|{pid}|{w_ord}"
    card_rn = next((m for m in matters.docket(conn, pid) if m["id"] == mid_rn), None)
    rsp_rn = matters.act(conn, pid, mid_rn, "spare_vassals")
    check("2e player ransom demand queues ransom aid Matter and clears cleanly when spared",
          rr.get("reason") == "player_asks_by_chip" and bool(card_rn) and rsp_rn.get("ok") is True
          and not any(m["id"] == mid_rn for m in matters.docket(conn, pid)),
          f"rr={rr} card={bool(card_rn)}")

    # ========================================================================
    # 3. KING'S FIFTEENTH SUBSIDY (OI-2164: council motion + resistance + coin conservation)
    # ========================================================================
    print("\n3. King's Fifteenth Subsidy (OI-2164: cause gating, council resistance, collection & coin conservation)")
    conn.execute("MATCH (w:WarNode) WHERE w.status <> 'ended' SET w.status = 'ended', w.outcome = 'white'")
    st_s = fe._load_state(conn)
    st_s.pop("subsidy", None)
    fe._save_state(conn, st_s)
    matters.bump_epoch()
    check("3a no active cause -> no King's Fifteenth Matter surfaces",
          not any(m["kind"] == "levy_subsidy" for m in matters.docket(conn, pid)))

    mint_war(conn, "war_fpp_sub", "cb_claim", ktid, "title_nowhere", w_ord, "raging")
    matters.bump_epoch()
    mid_sub = "feudal_subsidy:war:war_fpp_sub"
    card_sub = next((m for m in matters.docket(conn, pid) if m["id"] == mid_sub), None)
    rt_sub = matters.act(conn, pid, mid_sub, "table") if card_sub else {}
    ag_sub = matters.agenda(conn, matters.council_title_id(conn, pid))
    check("3b player King at war gets council-tableable levy_subsidy Matter & tables onto agenda",
          bool(card_sub) and card_sub.get("motion", {}).get("kind") == "levy_subsidy"
          and rt_sub.get("ok") is True and any(it["matter_id"] == mid_sub for it in ag_sub),
          f"card={bool(card_sub)} rt={rt_sub}")

    # 3c Rich & greedy councillors naturally resist in council division; poor & exempt clergy do not
    c_rich, c_greedy, c_poor, c_clergy = seated[0], seated[1], seated[2], seated[3]
    for c_ in seated:
        set_rel(conn, "OPINION_OF", c_, pid, 0)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Steward'], c.gold = 5000, c.visible_traits = [], c.hidden_traits = [], c.values = []", {"c": c_rich})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Marshal'], c.gold = 80, c.visible_traits = ['Greedy'], c.hidden_traits = [], c.values = []", {"c": c_greedy})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Chancellor'], c.gold = 20, c.visible_traits = ['Generous'], c.hidden_traits = [], c.values = []", {"c": c_poor})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Priest', 'Chaplain'], c.gold = 5000, c.visible_traits = ['Pious'], c.hidden_traits = [], c.values = []", {"c": c_clergy})
    spec_sub = card_sub["motion"]
    v_rich, r_rich = cdiv.supporter_cast_with_reason(conn, pid, ktid, spec_sub, c_rich, seated)
    v_greedy, r_greedy = cdiv.supporter_cast_with_reason(conn, pid, ktid, spec_sub, c_greedy, seated)
    v_poor, _ = cdiv.supporter_cast_with_reason(conn, pid, ktid, spec_sub, c_poor, seated)
    v_clergy, _ = cdiv.supporter_cast_with_reason(conn, pid, ktid, spec_sub, c_clergy, seated)
    check("3c rich and greedy councillors resist levy_subsidy in council division; poor and exempt clergy do not",
          v_rich == "against" and bool(r_rich) and v_greedy == "against" and bool(r_greedy)
          and v_poor is None and v_clergy is None,
          f"rich=({v_rich},{r_rich}) greedy=({v_greedy},{r_greedy}) poor={v_poor} clergy={v_clergy}")

    # 3d Carrying levy_subsidy calls subsidy.ask, mints subsidy_levied deed, and monthly collect conserves coin
    deeds_sub0 = deed_count(conn, "subsidy_levied", pid)
    res_sub = matters.apply_feudal_motion(conn, pid, ktid, "levy_subsidy", spec_sub["args"], by="council")
    st_sub_now = fe._load_state(conn)
    check("3d levy_subsidy persists active subsidy, mints subsidy_levied deed, and clears card/agenda",
          res_sub.get("ok") is True and "war:war_fpp_sub" in subsidy.active(st_sub_now)
          and deed_count(conn, "subsidy_levied", pid) == deeds_sub0 + 1
          and not any(m["id"] == mid_sub for m in matters.docket(conn, pid)),
          f"res={res_sub}")

    econ_st = econ.load(conn)
    loc_own = realm[own_ct]["loc"]
    econ_st.setdefault("counties", {}).setdefault(loc_own, {})["folk_d"] = 9000
    coin_s0, k_s0 = total_coin(conn, econ_st), chest(conn, ktid)
    next_m_date = datetime.date(w_date.year + (1 if w_date.month == 12 else 0), 1 if w_date.month == 12 else w_date.month + 1, 15)
    got_col = subsidy.collect(conn, st_sub_now, next_m_date, econ_st)
    check("3e next month's subsidy.collect raises coin into player King's chest with strict coin conservation",
          bool(got_col) and got_col[0]["taken_d"] > 0 and chest(conn, ktid) - k_s0 == got_col[0]["taken_d"]
          and total_coin(conn, econ_st) == coin_s0,
          f"col={got_col} k={k_s0}->{chest(conn, ktid)} coin={coin_s0}->{total_coin(conn, econ_st)}")
    conn.execute("MATCH (w:WarNode {id: 'war_fpp_sub'}) SET w.status = 'ended', w.outcome = 'white'")

    # ========================================================================
    # 4. NEIGHBOURS BEGGING FOR PROTECTION (OI-2180: player as protector)
    # ========================================================================
    print("\n4. Neighbours Begging for Protection (OI-2180: offer letter, accept + friction, refuse + cooldown)")
    we._EVAL_CACHE.clear()
    ctx4 = we.WarContext(conn, w_ord)
    # Pick 2 independent bordering counties (or wire 2 outside counties bordering player's realm counties)
    player_locs = {ctx4._county_loc[t] for t in ctx4.members(ktid) if t in ctx4._county_loc}
    border_locs = {r[0] for r in rows(conn, "MATCH (x:LocationNode)-[:BORDERS]-(y:LocationNode) "
                                            "WHERE x.id IN $ids RETURN y.id ORDER BY y.id", {"ids": sorted(player_locs)})} - player_locs
    loc_to_ct = {loc: t for t, loc in ctx4._county_loc.items()}
    cand_nb = []
    for bl in sorted(border_locs):
        ct = loc_to_ct.get(bl)
        if not ct or ct in ctx4.members(ktid):
            continue
        r_ct = ctx4.ruler_of(ct)
        if not r_ct or r_ct == pid or set(ctx4._char_titles.get(r_ct, ())) != {ct}:
            continue
        cand_nb.append((ct, r_ct))
        if len(cand_nb) >= 2:
            break
    # Fallback: if fewer than 2 single-title bordering counts exist, pick any 2 external counts and add BORDERS
    if len(cand_nb) < 2:
        p_loc_any = sorted(player_locs)[0]
        for ct, loc in sorted(ctx4._county_loc.items()):
            if ct in ctx4.members(ktid) or any(x[0] == ct for x in cand_nb):
                continue
            r_ct = ctx4.ruler_of(ct)
            if not r_ct or r_ct == pid or set(ctx4._char_titles.get(r_ct, ())) != {ct}:
                continue
            conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:BORDERS]->(b)",
                         {"a": p_loc_any, "b": loc})
            cand_nb.append((ct, r_ct))
            if len(cand_nb) >= 2:
                break
    check("4a found 2 single-county neighbours bordering player's King realm", len(cand_nb) == 2, str(cand_nb))
    if len(cand_nb) < 2:
        return
    (n1_tid, n1_cid), (n2_tid, n2_cid) = cand_nb
    raider_top = next((t for t in sorted(ctx4._title) if protection._tier(ctx4, t) >= 2
                       and ctx4.ruler_of(t) not in (None, pid, n1_cid, n2_cid) and t != ktid), None)
    raider_cid = ctx4.ruler_of(raider_top) if raider_top else ""
    check("4b found rival higher-tier raider realm for border friction check", bool(raider_top and raider_cid))

    # Make n1 and n2 independent, raided by raider_top, broke, and make player realm strongest + same faith
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 50000", {"t": ktid})
    for idx, (nt, nc) in enumerate(((n1_tid, n1_cid), (n2_tid, n2_cid)), 1):
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->(:TitleNode) DELETE r", {"t": nt})
        titles.set_independent(conn, nt, w_ord - 30)
        set_chest(conn, nt, 0)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = 50", {"t": nt})
        mint_war(conn, f"war_fpp_raid_{idx}", "cb_border_raid", raider_top, nt, w_ord - 40, "ended", w_ord - 30)
        set_rel(conn, "FEAR_OF", nc, raider_cid, 80)
        set_rel(conn, "OPINION_OF", nc, raider_cid, -40)
        set_rel(conn, "OPINION_OF", nc, pid, 20)
        set_rel(conn, "FEAR_OF", nc, pid, 0)
        # Ensure player's realm is also de jure / top choice over any rival by clearing other non-player BORDERS if needed
        n_loc = ctx4._county_loc[nt]
        for (bl_o,) in rows(conn, "MATCH (x:LocationNode {id: $n})-[:BORDERS]-(y:LocationNode) RETURN y.id ORDER BY y.id", {"n": n_loc}):
            if bl_o not in player_locs:
                conn.execute("MATCH (x:LocationNode {id: $n})-[r:BORDERS]->(y:LocationNode {id: $y}) DELETE r", {"n": n_loc, "y": bl_o})
                conn.execute("MATCH (x:LocationNode {id: $y})-[r:BORDERS]->(y:LocationNode {id: $n}) DELETE r", {"n": n_loc, "y": bl_o})

    we._EVAL_CACHE.clear()
    ctx4b = we.WarContext(conn, w_ord)
    borders4 = protection._borders(ctx4b)
    wars4 = we.active_wars(conn)
    a_n1 = protection.assess(conn, ctx4b, wars4, n1_tid, borders4, {pid}, {}, w_ord)
    check("4c protection.assess includes player's realm as first protector (player exclusion removed)",
          bool(a_n1) and a_n1["protectors"][0] == ktid, str(a_n1 and a_n1.get("protectors")))

    # Run protection.run with deterministic forced roll -> queues protection_offer (NO silent swear!)
    st_f4 = fe._load_state(conn)
    st_f4.pop("protection_refused", None)
    fe._save_state(conn, st_f4)
    real_h01 = protection.h01
    protection.h01 = lambda _k: 0.0
    try:
        ev_run = protection.run(conn, w_ord)
        # Run a second time immediately: must NOT create duplicate offers
        dp_before_dup = len([i for i in dp.load_state(conn)["instruments"].values() if i.get("kind") == "protection_offer"])
        protection.run(conn, w_ord + 1)
        dp_after_dup = len([i for i in dp.load_state(conn)["instruments"].values() if i.get("kind") == "protection_offer"])
    finally:
        protection.h01 = real_h01
    offers = [i for i in dp.load_state(conn)["instruments"].values() if i.get("kind") == "protection_offer"]
    inst1 = next((i for i in offers if i.get("from_title") == n1_tid), None)
    inst2 = next((i for i in offers if i.get("from_title") == n2_tid), None)
    check("4d protection.run queues protection_offer instruments instead of silent swear, and does not spam duplicates",
          bool(inst1) and bool(inst2) and dp_after_dup == dp_before_dup
          and titles.is_independent(conn, n1_tid) and lieges.title_liege(conn, n1_tid) is None
          and not any(e.get("title") in (n1_tid, n2_tid) for e in ev_run),
          f"offers={len(offers)} dup={dp_before_dup}->{dp_after_dup}")

    # Arrive & open both letters so they surface in matters.docket
    arrive_d = max(int(inst1["arrive_day"]), int(inst2["arrive_day"])) + 1
    dp.daily_step(conn, arrive_d)
    dp.open_paper(conn, inst1["id"])
    dp.open_paper(conn, inst2["id"])
    matters.bump_epoch()
    dock4 = matters.docket(conn, pid)
    p1_card = next((m for m in dock4 if m["id"] == f"inst:{inst1['id']}"), None)
    p2_card = next((m for m in dock4 if m["id"] == f"inst:{inst2['id']}"), None)
    ans_ids = {c["id"] for c in next((v.get("choices") or [] for v in (p1_card or {}).get("verbs") or [] if v["id"] == "answer"), [])}
    check("4e protection_offer letters surface as player Matters with accept and refuse choices",
          bool(p1_card) and bool(p2_card) and p1_card.get("kind") == "protection_offer"
          and ans_ids == {"accept", "refuse"},
          f"p1={bool(p1_card)} p2={bool(p2_card)} ans={ans_ids}")

    # 4f Accept vassal -> real swear(), oath_of_fealty deed, border friction on raider, +10 on vassal
    set_rel(conn, "OPINION_OF", raider_cid, pid, 10)
    set_rel(conn, "OPINION_OF", n1_cid, pid, 20)
    oaths0 = deed_count(conn, "oath_of_fealty")
    r_acc = matters.act(conn, pid, f"inst:{inst1['id']}", "answer", {"choice": "accept"})
    check("4f Accept vassal executes real swear(), mints oath_of_fealty, applies border friction & vassal goodwill",
          r_acc.get("ok") is True and lieges.title_liege(conn, n1_tid) is not None
          and not titles.is_independent(conn, n1_tid)
          and deed_count(conn, "oath_of_fealty") == oaths0 + 1
          and rel_score(conn, "OPINION_OF", raider_cid, pid) == 10 + protection.BORDER_FRICTION_OPINION
          and rel_score(conn, "OPINION_OF", n1_cid, pid) == 20 + protection.PROTECTED_OPINION
          and not any(m["id"] == f"inst:{inst1['id']}" for m in matters.docket(conn, pid)),
          f"r={r_acc} liege={lieges.title_liege(conn, n1_tid)} raider_op={rel_score(conn, 'OPINION_OF', raider_cid, pid)}")

    # 4g Refuse -> n2 stays independent, refusal cooldown blocks spam, expires after REFUSAL_COOLDOWN_DAYS
    r_ref = matters.act(conn, pid, f"inst:{inst2['id']}", "answer", {"choice": "refuse"})
    until2 = protection._refusal_until(conn, n2_tid, ktid)
    n_off_before = len([i for i in dp.load_state(conn)["instruments"].values()
                        if i.get("kind") == "protection_offer" and i.get("from_title") == n2_tid])
    protection.h01 = lambda _k: 0.0
    try:
        protection.run(conn, until2 - 10)
        n_off_cool = len([i for i in dp.load_state(conn)["instruments"].values()
                          if i.get("kind") == "protection_offer" and i.get("from_title") == n2_tid])
        protection.run(conn, until2 + 1)
        n_off_after = len([i for i in dp.load_state(conn)["instruments"].values()
                           if i.get("kind") == "protection_offer" and i.get("from_title") == n2_tid])
    finally:
        protection.h01 = real_h01
    check("4g Refuse keeps neighbour independent, sets cooldown blocking spam, and allows re-offer after cooldown",
          r_ref.get("ok") is True and titles.is_independent(conn, n2_tid) and lieges.title_liege(conn, n2_tid) is None
          and until2 > w_ord and n_off_cool == n_off_before and n_off_after == n_off_before + 1,
          f"r={r_ref} until={until2} offers={n_off_before}->{n_off_cool}->{n_off_after}")

    # 4h Blocker #5 regression: protection_offer registered at diplomacy.py boot (answers_of & arrive hook live)
    import inspect
    dp_src = inspect.getsource(dp)
    po_spec = dp._KINDS.get("protection_offer") or {}
    po_ans = {a["id"] for a in dp.answers_of({"kind": "protection_offer"})}
    check("4h diplomacy.py boot-registers protection.register_kinds with arrive hook & accept/refuse answers",
          '("protection", "register_kinds")' in dp_src and callable(po_spec.get("arrive"))
          and po_ans == {"accept", "refuse"},
          f"spec_keys={sorted(po_spec)} answers={po_ans}")


def main():
    work = tempfile.mkdtemp(prefix="feudal_player_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "feudal_player_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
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


if __name__ == "__main__":
    sys.exit(main())
