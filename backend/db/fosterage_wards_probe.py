"""fosterage_wards_probe.py - Epic 2 Wave 1 Slice 3 (Loop 3 + Loop 5 contracts).

Verifies:
  1. Quarterly `fosterage_step`: grows ward's skill matching foster parent's strongest skill
     (`skills.add_skill`), builds capped `OPINION_OF`/`TRUST_OF`/`IS_FRIEND` with foster kin,
     and is cursor-guarded, idempotent within the same quarter, and wired into `lifecycle_engine`.
  2. Annual `post_engine` letter to a player parent summarizing growth, flagging BOTH a cruel
     (`Cruel`/`Sadistic`/`Callous`) guardian AND a different-faith guardian.
  3. Age-16 (`ADULT_AGE`) graduation letter + `pending_ward_matters` / `resolve_ward_matter`
     across all three choices: `recall` (`noble_travel` return journey + home move), `service`
     (household service role), and `match` (foster-sibling proposal/betrothal contract).
  4. AI war deterrence (`war_engine.ward_deterrence` + `_evaluate_realm` probability drop)
     when target holds attacker's own child as a live ward.
  5. Wartime ward-hostage dilemma wired from `war_engine._declare_war` -> `kin_abroad.on_war_declared`:
     - `release`: returns ward via `noble_travel`, records registered `prisoner_released` deed,
       and routes `Honest`/`Compassionate` esteem through `virtues.judge()`.
     - `imprison`: calls `dungeon.capture(...)` cleanly into a real cell as `war_hostage` with
       birth-house `home` fort (never captor's keep).
  6. `contracts.py` excommunication acceptance penalty for pious/Zealous same-faith rulers across
     fosterage, marriage proposal, and betrothal (`on_arrive`), and 0 penalty for Cynical /
     different-faith / non-excommunicated pairs.

Run through the runner (pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe fosterage_wards_probe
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
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def _rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _rel(conn, table, a, b):
    row = _one(conn, f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b})
    return int(row[0]) if row and row[0] is not None else 0


def _set_rel(conn, a, b, table, score):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) DELETE r", {"a": a, "b": b})
    if table == "ESTEEM_OF":
        conn.execute(
            "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
            "CREATE (x)-[:ESTEEM_OF {score: $s, reproach: false, admires: false, rolled: ''}]->(y)",
            {"a": a, "b": b, "s": int(score)})
    else:
        conn.execute(
            f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) CREATE (x)-[:{table} {{score: $s}}]->(y)",
            {"a": a, "b": b, "s": int(score)})


def _has_friend(conn, a, b):
    return bool(_one(conn, "MATCH (x:Character {id: $a})-[:IS_FRIEND]-(y:Character {id: $b}) RETURN x.id ORDER BY x.id LIMIT 1",
                     {"a": a, "b": b}))


def _set_faith(conn, cid, rid):
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r", {"c": cid})
    if rid:
        conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)",
                     {"c": cid, "r": rid})


def _mint(conn, cid, name, dob, gender, faith, *, parents=(), traits=(), values=(), piety=50, fort=""):
    from db import placeholder_generator as pg
    pg.insert_placeholder_char(conn, cid, name, dob, gender, is_noble=True, roles=["Courtier"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.values = $v, c.piety = $p, c.hidden_traits = []",
                 {"c": cid, "t": list(traits), "v": list(values), "p": int(piety)})
    if faith:
        _set_faith(conn, cid, faith)
    for p in parents:
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": p, "k": cid})
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": p, "k": cid})
    if fort:
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
    return cid


def _ensure_cell_room(conn, fort):
    from db import crime_actions as ca
    if ca._lockup_rooms(conn, fort):
        return True
    row = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                     "WHERE s.type = 'Structure' AND r.type = 'Room' RETURN r.id, r.blob ORDER BY r.id LIMIT 1",
               {"f": fort})
    if not row:
        return False
    b = json.loads(row[1]) if row[1] else {}
    b["room_role"] = "cell"
    conn.execute("MATCH (r:LocationNode {id: $r}) SET r.blob = $b", {"r": row[0], "b": json.dumps(b)})
    return True


def run(conn):
    from db import (
        ages, contracts, deeds, diplomacy as dp, dungeon as dg, errand_journey as ej,
        household_roles as hr, kin_abroad as ka, lifecycle_engine as le,
        officer_missions as om, post_engine as pe, religion, religion_mechanics as rm,
        skills, war_engine as we,
    )
    we.configure(conn)
    dg.ensure_schema(conn)
    dp.ensure_schema(conn)
    deeds.ensure_schema(conn)
    pe.ensure_schema(conn)
    rm.ensure_schema(conn)
    skills.ensure_schema(conn)
    le.configure(conn)

    pid = dp.player_id(conn)
    _p, p_top, _k = we._player_war_title(conn)
    day0 = dp._today(conn)
    today = datetime.date.fromordinal(day0)
    p_fort = om._seat_fort(conn, pid) or om._fort_of(conn, pid)
    g = om._graph(conn)
    rulers = sorted(ka._rulers(g) - {pid})
    R, R_top, R_fort = "", "", ""
    for rc in rulers:
        rf = om._seat_fort(conn, rc)
        rt = om._top_title_of(g, rc)
        if rf and rt and rf != p_fort and rt != p_top:
            R, R_top, R_fort = rc, rt, rf
            break
    faiths = [r[0] for r in _rows(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id")]
    p_faith = religion.religion_of(conn, pid)[0] or (faiths[0] if faiths else "")
    other_faith = next((f for f in faiths if f != p_faith), "")
    check("0. substrate: player, rival ruler with distinct fort, and 2 faiths",
          bool(pid and p_top and p_fort and R and R_top and R_fort and p_faith and other_faith),
          f"pid={pid} R={R} p_fort={p_fort} R_fort={R_fort}")
    if not (pid and p_top and p_fort and R and R_top and R_fort and p_faith and other_faith):
        return

    # Clear pre-existing kin_abroad ward state on copy for clean deterministic assertions
    dp.edit(conn, lambda s: s.pop("kin_abroad", None))
    _set_faith(conn, pid, p_faith)
    _set_faith(conn, R, p_faith)
    # Pick a second AI ruler R2 for cruel/different-faith letter test
    R2 = next((rc for rc in rulers if rc != R and om._seat_fort(conn, rc) and om._seat_fort(conn, rc) != p_fort), "")
    check("0b. second AI ruler available", bool(R2))
    if not R2:
        return
    R2_fort = om._seat_fort(conn, R2)

    # ------------------------------------------------------------------
    # 1. Quarterly fosterage_step: skill growth, foster-kin bonds, cap & idempotency
    # ------------------------------------------------------------------
    ward1 = _mint(conn, "ch_fw_w1", "Eadwig Ward", datetime.date(today.year - 10, 1, 1), "Male", p_faith,
                  parents=[pid], fort=R_fort)
    fsib1 = _mint(conn, "ch_fw_sib1", "Goda Foster-Sib", datetime.date(today.year - 11, 2, 2), "Female", p_faith,
                  parents=[R], fort=R_fort)
    # Give R a clear strongest skill: martial = 18 (others lower)
    for sk, val in (("diplomacy", 6), ("martial", 18), ("stewardship", 7), ("intrigue", 5), ("learning", 6)):
        conn.execute(f"MATCH (c:Character {{id: $c}}) SET c.{sk} = $v", {"c": R, "v": val})
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 5, c.diplomacy = 5", {"c": ward1})
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Just', 'Kind'], c.hidden_traits = []", {"c": R})
    _set_rel(conn, ward1, R, "OPINION_OF", 25)
    _set_rel(conn, ward1, R, "TRUST_OF", 15)
    _set_rel(conn, ward1, fsib1, "OPINION_OF", 38)
    _set_rel(conn, ward1, fsib1, "TRUST_OF", 23)
    deeds.record(conn, "fosterage", ward1, roles={R: "foster_parent"},
                 minute=(day0 - 100) * 1440, deed_id="deed_fw_foster_1", crime_key="")

    r1 = le.fosterage_step(conn, day0)
    m_after_q1 = skills.skill_of(conn, ward1, "martial")
    op_sib = _rel(conn, "OPINION_OF", ward1, fsib1)
    tr_sib = _rel(conn, "TRUST_OF", ward1, fsib1)
    check("1a. Q1 grows ward's skill matching foster parent's strongest (martial 5->6) & bonds foster kin",
          r1["quarters"] == 1 and m_after_q1 == 6 and op_sib == 42 and tr_sib == 26 and _has_friend(conn, ward1, fsib1),
          f"r1={r1} martial={m_after_q1} op={op_sib} tr={tr_sib} friend={_has_friend(conn, ward1, fsib1)}")

    # Idempotency within the same quarter
    r1_dup = le.fosterage_step(conn, day0 + 5)
    check("1b. fosterage_step is cursor-guarded & idempotent within same quarter",
          r1_dup["quarters"] == 0 and skills.skill_of(conn, ward1, "martial") == 6
          and _rel(conn, "OPINION_OF", ward1, fsib1) == 42, f"dup={r1_dup}")

    # Advance 15 quarters -> verify skill gain cap (FOSTER_SKILL_CAP=6) & bond cap (FOSTER_BOND_CAP=65)
    le.fosterage_step(conn, day0 + 90 * 15)
    check("1c. quarterly growth caps cleanly (bond <= FOSTER_BOND_CAP, skill gain <= FOSTER_SKILL_CAP)",
          _rel(conn, "OPINION_OF", ward1, fsib1) == ka.FOSTER_BOND_CAP
          and _rel(conn, "TRUST_OF", ward1, fsib1) == ka.FOSTER_BOND_CAP
          and skills.skill_of(conn, ward1, "martial") == 5 + ka.FOSTER_SKILL_CAP,
          f"op={_rel(conn, 'OPINION_OF', ward1, fsib1)} tr={_rel(conn, 'TRUST_OF', ward1, fsib1)} m={skills.skill_of(conn, ward1, 'martial')}")

    # ------------------------------------------------------------------
    # 2. Annual post_engine letter with cruel & different-faith warnings
    # ------------------------------------------------------------------
    ward_bad = _mint(conn, "ch_fw_wbad", "Osric Ward", datetime.date(today.year - 9, 3, 3), "Male", p_faith,
                     parents=[pid], fort=R2_fort)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cruel'], c.hidden_traits = ['Sadistic']", {"c": R2})
    _set_faith(conn, R2, other_faith)
    _set_rel(conn, ward_bad, R2, "OPINION_OF", 10)
    deeds.record(conn, "fosterage", ward_bad, roles={R2: "foster_parent"},
                 minute=(day0 + 90 * 15 - 400) * 1440, deed_id="deed_fw_foster_bad", crime_key="")
    d_ann = day0 + 90 * 16
    le.fosterage_step(conn, d_ann)
    bad_ltrs = [l for l in pe.all_letters(conn) if l.get("recipient_cid") == pid
                and l.get("intent") == "fosterage_report" and l.get("foster_ward") == ward_bad]
    flags_bad = set(bad_ltrs[-1].get("foster_flags") or ()) if bad_ltrs else set()
    body_bad = (bad_ltrs[-1].get("body") or "") if bad_ltrs else ""
    check("2. annual post_engine letter flags both cruel guardian and different-faith warning & drops ward regard",
          bool(bad_ltrs) and {"cruel_guardian", "different_faith"} <= flags_bad
          and "cruel" in body_bad.lower() and "faith" in body_bad.lower()
          and _rel(conn, "OPINION_OF", ward_bad, R2) < 10 and not _has_friend(conn, ward_bad, R2),
          f"ltrs={len(bad_ltrs)} flags={flags_bad} op={_rel(conn, 'OPINION_OF', ward_bad, R2)}")

    # ------------------------------------------------------------------
    # 3. Age-16 graduation letter + Matter choices (recall, service, match)
    # ------------------------------------------------------------------
    d_grad = d_ann + 10
    g_date = datetime.date.fromordinal(d_grad)
    dob_16 = datetime.date(g_date.year - ages.ADULT_AGE, g_date.month, g_date.day)
    w_rec = _mint(conn, "ch_fw_g_rec", "Aldred Recall", dob_16, "Male", p_faith, parents=[pid], fort=R_fort)
    w_srv = _mint(conn, "ch_fw_g_srv", "Beorht Service", dob_16, "Male", p_faith, parents=[R], fort=p_fort)
    w_mat = _mint(conn, "ch_fw_g_mat", "Cwen Match", dob_16, "Female", p_faith, parents=[pid], fort=R_fort)
    sib_m = _mint(conn, "ch_fw_a_sib", "Dunstan Sib", datetime.date(g_date.year - 17, 1, 1), "Male", p_faith,
                  parents=[R], fort=R_fort)
    deeds.record(conn, "fosterage", w_rec, roles={R: "foster_parent"}, minute=(d_grad - 500) * 1440, deed_id="deed_fw_g1", crime_key="")
    deeds.record(conn, "fosterage", w_srv, roles={pid: "foster_parent"}, minute=(d_grad - 500) * 1440, deed_id="deed_fw_g2", crime_key="")
    deeds.record(conn, "fosterage", w_mat, roles={R: "foster_parent"}, minute=(d_grad - 500) * 1440, deed_id="deed_fw_g3", crime_key="")
    r_g = le.fosterage_step(conn, d_grad)
    pms = {m["id"]: m for m in ka.pending_ward_matters(conn, pid, d_grad)}
    coa_ltrs = {l.get("foster_ward") for l in pe.all_letters(conn) if l.get("intent") == "fosterage_coming_of_age" and l.get("recipient_cid") == pid}
    check("3a. age-16 graduation sends coming-of-age letters & emits 3 structured graduation Matters",
          r_g["graduated"] >= 3 and {w_rec, w_srv, w_mat} <= coa_ltrs
          and {f"ward_grad:{w_rec}", f"ward_grad:{w_srv}", f"ward_grad:{w_mat}"} <= set(pms)
          and [c["id"] for c in pms[f"ward_grad:{w_mat}"]["choices"]] == ["recall", "service", "match"],
          f"r_g={r_g} ltrs={coa_ltrs} pms={sorted(pms)}")

    # 3b: Recall home via noble_travel
    res_rec = ka.resolve_ward_matter(conn, pid, f"ward_grad:{w_rec}", "recall", d_grad)
    j_rows = [j for j in ej._journeys(conn) if j.get("char_id") == w_rec and j.get("kind") == "npc_return"]
    check("3b. graduation 'recall' dispatches noble_travel return journey & updates ward home",
          res_rec.get("ok") and res_rec.get("journey") and bool(j_rows)
          and f"ward_grad:{w_rec}" not in {m["id"] for m in ka.pending_ward_matters(conn, pid, d_grad)},
          f"res={res_rec} journeys={len(j_rows)}")

    # 3c: Take into service
    res_srv = ka.resolve_ward_matter(conn, pid, f"ward_grad:{w_srv}", "service", d_grad)
    srv_row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.serves_cid, ''), c.roles", {"c": w_srv})
    check("3c. graduation 'service' places ward into household service",
          res_srv.get("ok") and bool(srv_row) and (srv_row[0] == pid or "Squire" in (srv_row[1] or [])),
          f"res={res_srv} row={srv_row}")

    # 3d: Propose foster-sibling match
    res_mat = ka.resolve_ward_matter(conn, pid, f"ward_grad:{w_mat}", "match", d_grad)
    inst_m = dp.load_state(conn)["instruments"].get(res_mat.get("inst_id") or "")
    check("3d. graduation 'match' opens a real contracts/diplomacy match proposal with foster-sibling",
          res_mat.get("ok") and res_mat.get("sibling_cid") == sib_m and bool(inst_m)
          and contracts.contract_of(inst_m) is not None,
          f"res={res_mat} inst={bool(inst_m)}")

    # ------------------------------------------------------------------
    # 4. Political Hostage AI War Deterrence (war_engine)
    # ------------------------------------------------------------------
    w_det = _mint(conn, "ch_fw_det", "Ethelred Hostage", datetime.date(g_date.year - 10, 4, 4), "Male", p_faith,
                  parents=[R], fort=p_fort)
    ctx_no = we.WarContext(conn, d_grad)
    f_before = we.ward_deterrence(conn, ctx_no, R, pid)
    deeds.record(conn, "fosterage", w_det, roles={pid: "foster_parent"}, minute=(d_grad - 20) * 1440,
                 deed_id="deed_fw_det", crime_key="")
    ctx_yes = we.WarContext(conn, d_grad)
    f_after = we.ward_deterrence(conn, ctx_yes, R, pid)
    # Cruel vs Compassionate parent calibration
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Compassionate']", {"c": R})
    f_lov = we.ward_deterrence(conn, we.WarContext(conn, d_grad), R, pid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cruel', 'Callous']", {"c": R})
    f_crl = we.ward_deterrence(conn, we.WarContext(conn, d_grad), R, pid)
    check("4. war_engine.ward_deterrence strongly penalizes AI attacking ruler holding its child ward",
          f_before == 1.0 and f_after <= 0.15 and f_lov < f_crl <= 0.30,
          f"before={f_before} after={f_after} loving={f_lov} cruel={f_crl}")

    # ------------------------------------------------------------------
    # 5. Wartime Ward-Hostage Dilemma (release + virtues.judge vs dungeon.capture)
    # ------------------------------------------------------------------
    # Mint a second enemy ward so we test BOTH release AND imprison cleanly!
    w_imp = _mint(conn, "ch_fw_imp", "Wulfstan Hostage", datetime.date(g_date.year - 11, 5, 5), "Male", p_faith,
                  parents=[R], fort=p_fort)
    deeds.record(conn, "fosterage", w_imp, roles={pid: "foster_parent"}, minute=(d_grad - 15) * 1440,
                 deed_id="deed_fw_imp", crime_key="")
    # Give R Honest + Compassionate values so virtues.judge() moves R's esteem of pid
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Honest'], c.values = ['Honest', 'Compassionate']", {"c": R})
    _set_rel(conn, R, pid, "ESTEEM_OF", 0)
    # Place both wards inside player's keep (as sealed fosterage does) and ensure a real cell room exists
    contracts._move_to_household(conn, pid, w_det)
    contracts._move_to_household(conn, pid, w_imp)
    _ensure_cell_room(conn, p_fort)
    # Declare war through war_engine._declare_war -> kin_abroad.on_war_declared
    wid = we._declare_war(conn, we.WarContext(conn, d_grad + 1), "cb_claim", R_top, p_top,
                          {"goal_title": p_top}, d_grad + 1, [])
    wm = {m["id"]: m for m in ka.pending_ward_matters(conn, pid, d_grad + 1)}
    mid_rel, mid_imp = f"ward_hostage:{w_det}:{wid}", f"ward_hostage:{w_imp}:{wid}"
    check("5a. war declaration opens wartime ward-hostage Matters without auto-imprisoning player's wards",
          mid_rel in wm and mid_imp in wm and not dg.edge_of(conn, w_det) and not dg.edge_of(conn, w_imp),
          f"wid={wid} wm={sorted(wm)}")

    # 5b: Honourably send home -> noble_travel + prisoner_released deed + virtues.judge(Honest/Compassionate)
    est0 = _rel(conn, "ESTEEM_OF", R, pid)
    res_hrel = ka.resolve_ward_matter(conn, pid, mid_rel, "release", d_grad + 1)
    est1 = _rel(conn, "ESTEEM_OF", R, pid)
    j_rel = [j for j in ej._journeys(conn) if j.get("char_id") == w_det and j.get("kind") == "npc_return"]
    deed_ok = bool(res_hrel.get("deed_id") and deeds.get(conn, res_hrel["deed_id"]))
    check("5b. 'release' returns ward via noble_travel, records registered deed & raises esteem via virtues.judge()",
          res_hrel.get("ok") and res_hrel.get("journey") and bool(j_rel) and deed_ok and est1 > est0 and not dg.edge_of(conn, w_det),
          f"res={res_hrel} est={est0}->{est1} deed_ok={deed_ok}")

    # 5c: Commit to the cells -> dungeon.capture into real cell + birth house home_fort
    res_himp = ka.resolve_ward_matter(conn, pid, mid_imp, "imprison", d_grad + 1)
    edge_imp = dg.edge_of(conn, w_imp)
    rec_imp = dg.rec_of(conn, w_imp, adopt=False) if edge_imp else {}
    check("5c. 'imprison' captures ward into real cell as war_hostage with enemy home fort (not captor keep)",
          res_himp.get("ok") and bool(edge_imp) and edge_imp[0] == p_top and edge_imp[1] == wid
          and rec_imp.get("cause") == "war_hostage" and rec_imp.get("place") == "cell"
          and bool(rec_imp.get("room")) and rec_imp.get("home") == R_fort,
          f"edge={edge_imp} rec={rec_imp}")
    dg.release(conn, w_imp, "probe_cleanup", d_grad + 2, send_home=True)

    # ------------------------------------------------------------------
    # 6. Loop 5: contracts.py excommunication acceptance penalty
    # ------------------------------------------------------------------
    ex_lord = _mint(conn, "ch_fw_exlord", "Excomm Lord", datetime.date(g_date.year - 32, 1, 1), "Male", p_faith, fort=p_fort)
    pious_r = _mint(conn, "ch_fw_pious", "Pious Ruler", datetime.date(g_date.year - 35, 1, 1), "Male", p_faith,
                    traits=["Just", "Loyal"], values=["Zealous"], piety=75, fort=R_fort)
    cyn_r = _mint(conn, "ch_fw_cynic", "Cynical Ruler", datetime.date(g_date.year - 35, 1, 1), "Male", p_faith,
                  traits=["Cynical"], piety=80, fort=R_fort)
    diff_r = _mint(conn, "ch_fw_diff", "Other Faith Ruler", datetime.date(g_date.year - 35, 1, 1), "Male", other_faith,
                   traits=["Zealous"], piety=90, fort=R2_fort)
    _set_rel(conn, pious_r, ex_lord, "OPINION_OF", 0)
    _set_rel(conn, pious_r, ex_lord, "ESTEEM_OF", 0)
    _set_rel(conn, pious_r, ex_lord, "TRUST_OF", 0)

    # Baseline (not excommunicated)
    conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = false", {"c": ex_lord})
    c_fost_ok = contracts.new_contract(conn, ex_lord, pious_r, ward1, pious_r, d_grad + 2, kind="fosterage")
    st_ok, _ = contracts._guardian_view(conn, c_fost_ok, None, contracts.party(c_fost_ok, pious_r), "letter")
    pen_clean = contracts.excomm_penalty(conn, pious_r, ex_lord)

    # Now excommunicate ex_lord
    rm.excommunicate(conn, ex_lord, d_grad + 2)
    pen_pious = contracts.excomm_penalty(conn, pious_r, ex_lord)
    pen_cyn = contracts.excomm_penalty(conn, cyn_r, ex_lord)
    pen_diff = contracts.excomm_penalty(conn, diff_r, ex_lord)
    c_fost_ex = contracts.new_contract(conn, ex_lord, pious_r, ward1, pious_r, d_grad + 2, kind="fosterage")
    st_ex, why_ex = contracts._guardian_view(conn, c_fost_ex, None, contracts.party(c_fost_ex, pious_r), "letter")

    # Marriage proposal & betrothal on_arrive refusal
    bride = _mint(conn, "ch_fw_bride", "Elfgiva", datetime.date(g_date.year - 20, 1, 1), "Female", p_faith, parents=[ex_lord], fort=p_fort)
    groom = _mint(conn, "ch_fw_groom", "Aethelstan", datetime.date(g_date.year - 21, 1, 1), "Male", p_faith, parents=[pious_r], fort=R_fort)
    c_prop = contracts.new_contract(conn, ex_lord, pious_r, bride, groom, d_grad + 2, kind="proposal")
    st_prop, why_prop = contracts._guardian_view(conn, c_prop, None, contracts.party(c_prop, pious_r), "letter")
    c_bet = contracts.new_contract(conn, ex_lord, pious_r, bride, groom, d_grad + 2, kind="betrothal")
    inst_bet = {"id": "inst_fw_ex_bet", "from_cid": ex_lord, "to_cid": pious_r, "payload": {"ours": bride, "theirs": groom, "via": "letter", "contract": c_bet}}
    out_bet, why_bet = contracts.on_arrive(conn, inst_bet, c_bet, "accepted", "", d_grad + 2)

    check("6. contracts.py excommunication penalty applies to pious same-faith fosterage/proposal/betrothal only",
          pen_clean == 0 and pen_pious <= -50 and pen_cyn == 0 and pen_diff == 0
          and st_ok != "unwilling" and st_ex == "unwilling" and why_ex == "excommunicated"
          and st_prop == "unwilling" and why_prop == "excommunicated"
          and out_bet == "refused" and why_bet == "excommunicated",
          f"pens=({pen_clean},{pen_pious},{pen_cyn},{pen_diff}) fost=({st_ok}->{st_ex}:{why_ex}) prop=({st_prop}:{why_prop}) bet=({out_bet}:{why_bet})")

    # ------------------------------------------------------------------
    # 7. Wave 2 Integration: matters.build & matters.act for Loop 3 Wards
    # ------------------------------------------------------------------
    from db import matters
    w_m2 = _mint(conn, "ch_fw_m2", "Aldwyn MatterWard", datetime.date(g_date.year - 16, 1, 1), "Male", p_faith,
                 parents=[pid], fort=R_fort)
    st_m = dp.load_state(conn); ka_m = ka._kin_state(st_m)
    mid_mg = f"ward_grad:{w_m2}"
    ka_m["ward_matters"][mid_mg] = {"id": mid_mg, "kind": "ward_graduation", "owner": pid, "ward_cid": w_m2,
                                    "foster_parent": R, "home_ruler": pid, "host_ruler": R, "player_side": "home",
                                    "best_skill": "martial", "raised_day": d_grad + 2, "due_day": d_grad + 32,
                                    "letter_id": "", "resolved": ""}
    dp.save_state(conn, st_m)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(d_grad + 2)})
    ms_before, _, _ = matters.build(conn, pid, light=True, skip=("military",))
    card_mg = next((m for m in ms_before if m["id"] == mid_mg), None)
    act_mg = matters.act(conn, pid, mid_mg, "answer", {"choice": "recall"}, skip=("military",), light=True)
    ms_after, _, _ = matters.build(conn, pid, light=True, skip=("military",))
    check("7. matters.build surfaces Loop 3 ward Matter & matters.act resolves and clears it",
          bool(card_mg) and card_mg["source"] == "wards"
          and any(v["id"] == "answer" and v["enabled"] for v in card_mg.get("verbs") or ())
          and act_mg.get("ok") and act_mg.get("choice") == "recall"
          and all(m["id"] != mid_mg for m in ms_after),
          f"card={bool(card_mg)} act={act_mg}")

    # ------------------------------------------------------------------
    # 8. Blocker #4 & NIT #5b regressions: liveness/ended/post-peace/owner guards & host label
    # ------------------------------------------------------------------
    w_dead = _mint(conn, "ch_fw_deadw", "Bram DeadWard", datetime.date(g_date.year - 16, 1, 1), "Male", p_faith, parents=[pid], fort=R_fort)
    w_peace = _mint(conn, "ch_fw_peacew", "Cerdic PostPeace", datetime.date(g_date.year - 10, 1, 1), "Male", p_faith, parents=[R], fort=p_fort)
    w_hostg = _mint(conn, "ch_fw_hostg", "Leofric HostGrad", datetime.date(g_date.year - 16, 1, 1), "Male", p_faith, parents=[R], fort=p_fort)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": w_dead})
    conn.execute("MATCH (w:WarNode {id: $w}) SET w.status = 'ended'", {"w": wid})
    st_g = dp.load_state(conn); ka_g = ka._kin_state(st_g)
    mid_dw, mid_pw, mid_hg = f"ward_grad:{w_dead}", f"ward_hostage:{w_peace}:{wid}", f"ward_grad:{w_hostg}"
    ka_g["ward_matters"][mid_dw] = {"id": mid_dw, "kind": "ward_graduation", "owner": pid, "ward_cid": w_dead, "foster_parent": R, "home_ruler": pid, "host_ruler": R, "player_side": "home", "best_skill": "martial", "raised_day": d_grad + 2, "due_day": d_grad + 32, "resolved": ""}
    ka_g["ward_matters"][mid_pw] = {"id": mid_pw, "kind": "ward_hostage", "ward_cid": w_peace, "home_ruler": R, "host_ruler": pid, "host_top": p_top, "war_id": wid, "raised_day": d_grad + 2, "due_day": d_grad + 16, "resolved": ""}
    ka_g["ward_matters"][mid_hg] = {"id": mid_hg, "kind": "ward_graduation", "owner": pid, "ward_cid": w_hostg, "foster_parent": pid, "home_ruler": R, "host_ruler": pid, "player_side": "host", "best_skill": "stewardship", "raised_day": d_grad + 2, "due_day": d_grad + 32, "resolved": ""}
    dp.save_state(conn, st_g)
    pm_g = {m["id"]: m for m in ka.pending_ward_matters(conn, pid, d_grad + 2)}
    r_dead = ka.resolve_ward_matter(conn, pid, mid_dw, "service", d_grad + 2)
    r_peace = ka.resolve_ward_matter(conn, pid, mid_pw, "imprison", d_grad + 2)
    r_wrong = ka.resolve_ward_matter(conn, R, mid_hg, "service", d_grad + 2)
    host_rec_lbl = next((c["label"] for c in (pm_g.get(mid_hg) or {}).get("choices") or () if c["id"] == "recall"), "")
    # Ended fosterage guard: mark w_hostg ended and verify both pending & resolve reject it
    st_g2 = dp.load_state(conn); ka._kin_state(st_g2)["wards"].setdefault(w_hostg, {})["ended"] = d_grad + 2; dp.save_state(conn, st_g2)
    pm_g2 = {m["id"] for m in ka.pending_ward_matters(conn, pid, d_grad + 2)}
    r_ended = ka.resolve_ward_matter(conn, pid, mid_hg, "service", d_grad + 2)
    check("8. ward Matters block dead, post-peace, ended & wrong-owner resolutions and use host label 'Send ward home'",
          mid_dw not in pm_g and mid_pw not in pm_g and mid_hg in pm_g and host_rec_lbl == "Send ward home"
          and not r_dead.get("ok") and not r_peace.get("ok") and not dg.edge_of(conn, w_peace)
          and not r_wrong.get("ok") and mid_hg not in pm_g2 and not r_ended.get("ok"),
          f"lbl={host_rec_lbl!r} dead={r_dead} peace={r_peace} wrong={r_wrong} ended={r_ended}")


def main():
    work = tempfile.mkdtemp(prefix="fosterage_wards_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "fosterage_wards_probe"))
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
