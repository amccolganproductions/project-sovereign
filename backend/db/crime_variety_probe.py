"""crime_variety_probe.py — Crime Depth & Replayability Epic (§2A & §2B).

Verifies:
  A. Affair privacy (~80-85% unseen regardless of town size) & _affair_weight trait gating
  B. scandal_level scaling (sleepy 0.5x < ordinary 1.0x < lurid 1.5x) & new LAMBDA_MAX/BASE_RATE
  C. Day 1-30 Holy War stagger (0% Days 1-7, linear 0.15 -> 1.0 across Days 8-30)
  D. Player-county market crime cadence (forestalling, false_measure, smuggling prioritized)
  E. Player-county burglary inquiry, trail clues, zero-leak told_unknown & replay safety
  F. Gentle local witchcraft rumor surfacing (zero-oracle, cooldown, quiet week, strict vs tolerant)
  G. Suspicious poisoning mystery template (poison deed + found_slain + cupbearer/apothecary/grudge
     clues + zero-leak) & poaching / boundary disputes surfacing to hall docket
  H. Determinism, replay equivalence (N daily passes == 1 N-day jump) & Kuzu Law #10 (no NULL STRING)

Runs offline on a world COPY through the runner:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe crime_variety_probe
"""
import datetime
import json
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import (  # noqa: E402
    burglary as bg,
    case_trail,
    deeds,
    deed_witness as dw,
    econ_catalog as ec,
    finance_engine as fe,
    justice_engine as je,
    market_crimes as mc,
    name_knowledge as nk,
    off_screen_engine as oe,
    probe_fixtures as pf,
    religion,
    rumours,
    virtues,
    war_engine as we,
    witch_craft as wc,
    witch_law as wl,
    witch_social as ws,
    word,
    world_paths,
)
from db.world_start import START_DATE  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def _mk_soul(conn, cid, name, *, gender="Male", roles=None, noble=False,
             home_id="", loc_id="", sleep_id="", gold=50, traits=None, hidden=None,
             values=None, faith="", dob=datetime.date(1038, 5, 1)):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": dob,
        "is_noble": bool(noble), "roles": list(roles or ["Resident"]),
        "gold": int(gold), "health": 100, "piety": 50, "stress": 10,
        "home_id": str(home_id or ""),
        "visible_traits": list(traits or []), "hidden_traits": list(hidden or []),
        "values": list(values or []), "physical_traits": [],
        "physique": json.dumps({"height": 2}),
    })
    if loc_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
    if sleep_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:SLEEPS_AT]->(l)", {"c": cid, "l": sleep_id})
    if faith:
        religion.follow(conn, cid, faith)


def _mk_item(conn, owner_cid, iid, name, value=10, bonus="", blob=None):
    conn.execute("MATCH (i:ItemNode {id: $i}) DETACH DELETE i", {"i": iid})
    pf.create_full(conn, "ItemNode", {
        "id": iid, "name": str(name), "value": int(value),
        "bonus": str(bonus or ""),
        "blob": json.dumps(blob if isinstance(blob, dict) else {}, separators=(",", ":")),
    })
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": owner_cid, "i": iid})
    return iid


def _fingerprint(conn):
    return {
        "deeds": rows(conn, "MATCH (d:Deed) RETURN d.id, d.kind, d.county_id, d.minute, d.origin ORDER BY d.id"),
        "cases": rows(conn, "MATCH (k:CaseNode) RETURN k.id, k.state, k.crime, k.accused_id, k.victim_id ORDER BY k.id"),
        "knows": rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed) RETURN d.id, c.id, r.via ORDER BY d.id, c.id, r.via"),
    }


def section_a_privacy_and_weights(conn, pid, pcounty, pplace):
    print("\nA. Affair privacy (~80-85% secret) & _affair_weight trait gating")
    small = [{"id": f"s_{i:03d}", "age": 25, "traits": set()} for i in range(6)]
    big = [{"id": f"b_{i:03d}", "age": 25, "traits": set()} for i in range(120)]
    N = 1000
    unseen_s = sum(1 for i in range(N) if not oe._witnesses(small, {"s_000", "s_001"}, "", "intimacy", f"priv_s|{i}"))
    unseen_b = sum(1 for i in range(N) if not oe._witnesses(big, {"b_000", "b_001"}, "", "intimacy", f"priv_b|{i}"))
    two_b = sum(1 for i in range(N) if len(oe._witnesses(big, {"b_000", "b_001"}, "", "intimacy", f"priv_b|{i}")) == 2)
    check("A1 intimacy stays ~80-85% secret in BOTH 6-soul keep and 120-soul town",
          0.77 <= unseen_s / N <= 0.87 and 0.77 <= unseen_b / N <= 0.87,
          f"small={unseen_s/N:.3f} big={unseen_b/N:.3f}")
    check("A2 caught affairs usually pick 1 witness, rarely 2 (never > MAX_WITNESSES)",
          0 < two_b < (N - unseen_b) * 0.40,
          f"two_wit={two_b}/{N - unseen_b}")

    theft_byst = sum(1 for i in range(N) if any(
        w != "b_001" for w in oe._witnesses(big, {"b_000"}, "b_001", "theft", f"thf|{i}")))
    theft_vic = sum(1 for i in range(N) if "b_001" in oe._witnesses(big, {"b_000"}, "b_001", "theft", f"thf|{i}"))
    kill_seen = sum(1 for i in range(N) if oe._witnesses(big, {"b_000"}, "b_001", "kill", f"kl|{i}"))
    check("A3 settlement-wide detection hits target bands (theft byst ~0.15, vic ~0.50, kill ~0.25)",
          0.11 <= theft_byst / N <= 0.20 and 0.44 <= theft_vic / N <= 0.56 and 0.20 <= kill_seen / N <= 0.30,
          f"byst={theft_byst/N:.3f} vic={theft_vic/N:.3f} kill={kill_seen/N:.3f}")

    w_plain = oe._affair_weight({"traits": set()}, {"sp1"})
    w_honest = oe._affair_weight({"traits": {"Honest"}}, {"sp1"})
    w_chaste = oe._affair_weight({"traits": {"Chaste"}}, {"sp1"})
    w_adult = oe._affair_weight({"traits": {"Adulterer"}}, {"sp1"})
    w_lust = oe._affair_weight({"traits": {"Lustful"}}, {"sp1"})
    w_lover = oe._affair_weight({"traits": set()}, {"sp1"}, has_lover=True)
    w_theft = oe._theft_weight({"traits": set()})
    check("A4 _affair_weight gates strongly toward Adulterer/Lustful/secret-lover & cuts traitless/Honest/Chaste",
          w_chaste < w_honest < w_plain < 0.35 * w_theft
          and w_adult > 10 * w_plain and w_lust > 8 * w_plain and w_lover > 8 * w_plain,
          f"chaste={w_chaste:.3f} honest={w_honest:.3f} plain={w_plain:.3f} theft={w_theft:.3f} "
          f"adult={w_adult:.2f} lust={w_lust:.2f} lover={w_lover:.2f}")

    # Live graph privacy test: stage an unseen affair and confirm KNOWS_DEED only on the 2 lovers
    place = next((pl for pl, cty in sorted(oe._places(conn).items()) if cty == pcounty and pl != pplace), pplace)
    _mk_soul(conn, "cv_af_a", "Aelric Lover", gender="Male", home_id=place, loc_id=place, traits=["Adulterer"])
    _mk_soul(conn, "cv_af_b", "Bess Lover", gender="Female", home_id=place, loc_id=place, traits=["Lustful"])
    _mk_soul(conn, "cv_af_sp", "Hilda Spouse", gender="Female", home_id=place, loc_id=place)
    _mk_soul(conn, "cv_af_w1", "Wulf Neighbour", gender="Male", home_id=place, loc_id=place)
    conn.execute("MATCH (a:Character {id: 'cv_af_a'}), (b:Character {id: 'cv_af_sp'}) "
                 "CREATE (a)-[:MARRIED_TO]->(b), (b)-[:MARRIED_TO]->(a)")
    souls_af = [
        {"id": "cv_af_a", "name": "Aelric", "ph": False, "noble": False, "traits": {"Adulterer"}, "roles": ["resident"], "age": 28, "gender": "Male", "place": place},
        {"id": "cv_af_b", "name": "Bess", "ph": False, "noble": False, "traits": {"Lustful"}, "roles": ["resident"], "age": 26, "gender": "Female", "place": place},
        {"id": "cv_af_sp", "name": "Hilda", "ph": False, "noble": False, "traits": set(), "roles": ["resident"], "age": 27, "gender": "Female", "place": place},
        {"id": "cv_af_w1", "name": "Wulf", "ph": False, "noble": False, "traits": set(), "roles": ["resident"], "age": 30, "gender": "Male", "place": place},
    ]
    d_sec = START_DATE.toordinal() + 45
    unseen_key = next(f"offs|{place}|{d_sec}|{k}" for k in range(50)
                      if not oe._witnesses(souls_af, {"cv_af_a", "cv_af_b"}, "", "intimacy", f"offs|{place}|{d_sec}|{k}"))
    st_af = oe.new_stats()
    ok_af = oe._do_affair(conn, place, pcounty, souls_af, souls_af[0], d_sec, 0, unseen_key, st_af,
                         {"cv_af_a": {"cv_af_sp"}, "cv_af_sp": {"cv_af_a"}},
                         lovers={"cv_af_a": {"cv_af_b"}, "cv_af_b": {"cv_af_a"}}, player=pid)
    af_did = f"deed_intimacy_cv_af_a_{d_sec}"
    knowers = {r[0] for r in rows(conn, "MATCH (c:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN c.id", {"d": af_did})}
    check("A5 unseen overnight affair stays a true hidden secret (KNOWS_DEED only on the 2 lovers)",
          ok_af and knowers == {"cv_af_a", "cv_af_b"}, f"ok={ok_af} knowers={knowers}")


def section_b_scandal_scaling(conn):
    print("\nB. scandal_level scaling (sleepy < ordinary < lurid) & new dials")
    check("B1 LAMBDA_MAX=0.08 & BASE_RATE=0.003",
          abs(oe.LAMBDA_MAX - 0.08) < 1e-9 and abs(oe.BASE_RATE - 0.003) < 1e-9,
          f"lam={oe.LAMBDA_MAX} base={oe.BASE_RATE}")
    s_sl, s_or, s_lu = oe.scandal_scale(level="sleepy"), oe.scandal_scale(level="ordinary"), oe.scandal_scale(level="lurid")
    check("B2 scandal_scale maps sleepy=0.5, ordinary=1.0, lurid=1.5",
          s_sl == 0.5 and s_or == 1.0 and s_lu == 1.5, f"{(s_sl, s_or, s_lu)}")
    l_sl, l_or, l_lu = oe.lambda_of(200, s_sl), oe.lambda_of(200, s_or), oe.lambda_of(200, s_lu)
    check("B3 lambda_of scales monotonically & linearly (sleepy < ordinary < lurid)",
          l_sl < l_or < l_lu and abs(l_sl / l_or - 0.5) < 1e-6 and abs(l_lu / l_or - 1.5) < 1e-6,
          f"{(l_sl, l_or, l_lu)}")
    saved = oe._load_state(conn)
    try:
        got = {}
        for lvl in ("sleepy", "ordinary", "lurid"):
            oe._save_state(conn, {**saved, "scandal_level": lvl})
            got[lvl] = (oe.scandal_level_of(conn), oe.scandal_scale(conn))
        check("B4 GameState off_screen_state scandal_level override works cleanly",
              got == {"sleepy": ("sleepy", 0.5), "ordinary": ("ordinary", 1.0), "lurid": ("lurid", 1.5)}, str(got))
        # Count rolled deeds over 500 settlement-nights for each level
        totals = {
            lvl: sum(oe.count_of(oe.lambda_of(120, oe.scandal_scale(level=lvl)), oe.h01(f"sc_sim|{i}"))
                     for i in range(500))
            for lvl in ("sleepy", "ordinary", "lurid")
        }
        check("B5 simulated 500-night deed counts strictly order sleepy < ordinary < lurid",
              totals["sleepy"] < totals["ordinary"] < totals["lurid"] and totals["sleepy"] > 0, str(totals))
    finally:
        oe._save_state(conn, saved)


def section_c_holy_war_stagger():
    print("\nC. Day 1-30 Holy War stagger")
    s0 = START_DATE.toordinal()
    d1_7 = [we.holy_war_stagger(s0 + i, start_ord=s0) for i in range(7)]
    d8 = we.holy_war_stagger(s0 + 7, start_ord=s0)
    d19 = we.holy_war_stagger(s0 + 18, start_ord=s0)
    d30 = we.holy_war_stagger(s0 + 29, start_ord=s0)
    d40 = we.holy_war_stagger(s0 + 39, start_ord=s0)
    ramp = [we.holy_war_stagger(s0 + i, start_ord=s0) for i in range(7, 30)]
    check("C1 Days 1-7 are strictly 0.0 (no opening Holy Wars)",
          all(x == 0.0 for x in d1_7), str(d1_7))
    check("C2 Days 8-30 ramp linearly from 0.15 to 1.0, and Day 30+ is 1.0",
          abs(d8 - 0.15) < 1e-9 and abs(d19 - 0.575) < 1e-6 and abs(d30 - 1.0) < 1e-9
          and d40 == 1.0 and all(ramp[i] < ramp[i + 1] for i in range(len(ramp) - 1)),
          f"d8={d8} d19={d19} d30={d30} d40={d40}")
    import inspect
    src = inspect.getsource(we._evaluate_realm)
    check("C3 war_engine._evaluate_realm wires holy_war_stagger onto cb_holy_war",
          "holy_war_stagger(day_ord)" in src)


def section_d_market_cadence(conn, pcounty):
    print("\nD. Player-county market crime cadence (forestalling, false_measure, smuggling)")
    other_ctys = [r[0] for r in rows(
        conn, "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
              "WHERE c.id <> $pc RETURN c.id ORDER BY c.id LIMIT 12", {"pc": pcounty})]
    check("D0 found >= 6 other counties to compete against realm cap", len(other_ctys) >= 6, str(len(other_ctys)))
    if len(other_ctys) < 6:
        return
    # Mint deterministic greedy commoners: 3 for player county (fs, fm, smug) + 12 for rival NPC counties
    for tag in ("p_fs", "p_fm", "p_sm") + tuple(f"n_{i}" for i in range(12)):
        _mk_soul(conn, f"cv_mc_{tag}", f"Greedy {tag}", traits=["Greedy", "Callous", "Ambitious"],
                 hidden=["Embezzler"], values=["Greedy"])
    base_w = (START_DATE.toordinal() // 7) + 40
    fs_w = next(w for w in range(base_w, base_w + 60)
                if mc.h01("forestalling", pcounty, "cv_mc_p_fs", w) < mc.forestall_chance(100))
    fm_w = next(w for w in range(fs_w + 2, fs_w + 80)
                if mc.h01("false_measure", pcounty, "cv_mc_p_fm", w) < mc.false_measure_chance(100))
    sm_w = fm_w + 2

    # 1. Forestalling: 10 hungry NPC counties with unpaid cogs + 1 hungry player county -> player county STILL hits!
    econ_fs = {
        "counties": {c: {"band": ec.BAND_DEARTH, "industries": []} for c in [pcounty] + other_ctys[:10]},
        "merchants": {pcounty: ["cv_mc_p_fs"], **{c: [f"cv_mc_n_{i}"] for i, c in enumerate(other_ctys[:10])}},
        "cog_log": [{"cog_id": f"npc_cog_{i}", "master": f"cv_mc_n_{i}", "port_county": c,
                     "customs_d": 0, "day": fs_w * 7} for i, c in enumerate(other_ctys[:6])],
        "deed_marks": {},
    }
    r_fs = mc.weekly(conn, econ_fs, {}, fs_w * 7)
    check("D1 player county forestalling reaches hall even when 6+ NPC counties have unpaid cogs",
          r_fs["count"] <= mc.MAX_WEEKLY_CRIMES and any(
              c["county"] == pcounty and c["kind"] == "forestalling" for c in r_fs["crimes"]),
          str(r_fs))

    # 2. False measure in player county while NPC counties compete with forestalling/smuggling
    econ_fm = {
        "counties": {
            pcounty: {"band": ec.BAND_PLENTY, "industries": [{"kind": "mill", "master_cid": "cv_mc_p_fm", "vacant_since": 0}]},
            **{c: {"band": ec.BAND_FAMINE, "industries": []} for c in other_ctys[:8]},
        },
        "merchants": {c: [f"cv_mc_n_{i}"] for i, c in enumerate(other_ctys[:8])},
        "cog_log": [],
        "deed_marks": {},
    }
    r_fm = mc.weekly(conn, econ_fm, {}, fm_w * 7)
    check("D2 player county false_measure reaches hall despite 8 hungry NPC counties",
          r_fm["count"] <= mc.MAX_WEEKLY_CRIMES and any(
              c["county"] == pcounty and c["kind"] == "false_measure" for c in r_fm["crimes"]),
          str(r_fm))

    # 3. Smuggling in player county prioritized first
    econ_sm = {
        "counties": {c: {"band": ec.BAND_PLENTY, "industries": []} for c in [pcounty] + other_ctys[:4]},
        "merchants": {},
        "cog_log": [
            *[{"cog_id": f"other_sm_{i}", "master": f"cv_mc_n_{i}", "port_county": c,
               "customs_d": 0, "day": sm_w * 7} for i, c in enumerate(other_ctys[:4])],
            {"cog_id": "player_sm_1", "master": "cv_mc_p_sm", "port_county": pcounty,
             "customs_d": 0, "day": sm_w * 7},
        ],
        "deed_marks": {},
    }
    r_sm = mc.weekly(conn, econ_sm, {}, sm_w * 7)
    check("D3 player county smuggling lands first while realm total stays <= MAX_WEEKLY_CRIMES",
          r_sm["count"] == mc.MAX_WEEKLY_CRIMES and r_sm["crimes"][0]["county"] == pcounty
          and r_sm["crimes"][0]["kind"] == "smuggling", str(r_sm))


def section_e_burglary_inquiry(conn, pid, pcounty):
    print("\nE. Burglary inquiry, trail clues, zero-leak told_unknown & replay")
    town = next((r[0] for r in rows(
        conn, "MATCH (:LocationNode {id: $c})-[:CONTAINS]->(l:LocationNode) "
              "WHERE l.type IN ['Settlement', 'Village', 'Fortification'] RETURN l.id ORDER BY l.id",
        {"c": pcounty})), pcounty)
    _mk_soul(conn, "cv_bg_vic", "Oswald Merchant", roles=["Resident", "Merchant"],
             home_id=town, loc_id=town, gold=5_000_000, traits=["Greedy"])
    for k in range(4):
        _mk_soul(conn, f"cv_bg_c{k}", f"Commoner {k}", roles=["Resident"], home_id=town, loc_id=town,
                 hidden=["Thief"] if k == 0 else [])
    state = {"burglary": {"month": 0}}
    ev, d_hit = None, None
    for m in range(2, 10):
        d = datetime.date(1066, m, 1)
        out = bg.month_pass(conn, state, {}, d, d.toordinal())
        mine = [e for e in out.get("events", []) if e["victim"] == "cv_bg_vic"]
        if mine:
            ev, d_hit = mine[0], d
            break
    check("E1 wealthy merchant in player county is burgled and opens an inquiry CaseNode",
          ev is not None and bool(ev.get("case_id")), str(ev))
    if not ev or not ev.get("case_id"):
        return
    cid, did, thief = ev["case_id"], ev["deed"], ev["thief"]
    kase = je.case_of(conn, cid)
    tr = case_trail.trail_of(conn, did)
    check("E2 burglary inquiry is state='inquiry', crime='housebreaking', accused_id='' with forced trail",
          bool(kase) and kase["state"] == "inquiry" and kase["crime"] == "housebreaking"
          and kase["accused_id"] == "" and tr.get("spec") == "housebreak"
          and (tr.get("means") or {}).get("kind") == "forced", f"case={kase} tr={tr}")
    words_bg = [json.loads(r[0] or "{}").get("word") or {} for r in rows(
        conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_burglary_report' RETURN e.detail")]
    wd = next((w for w in words_bg if cid in (w.get("case_ids") or [])), None)
    check("E3 word_burglary_report sent without naming thief in subjects/facts",
          wd is not None and thief not in (wd.get("subjects") or [])
          and all(thief not in f for f in (wd.get("facts") or [])), str(wd))
    if wd:
        word._learn_reported_deed(conn, pid, wd, d_hit.toordinal() * 1440 + 500, via="told")
        check("E4 delivering burglary word teaches lord told_unknown and zero thief name leak",
              deeds.via_of(conn, pid, did) == "told_unknown" and not nk.knows_name(conn, pid, thief),
              f"via={deeds.via_of(conn, pid, did)} knows={nk.knows_name(conn, pid, thief)}")
    # Replay safety (cursor intact + cursor wiped)
    c_before = len(rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": did}))
    w_before = len([w for w in words_bg if cid in (w.get("case_ids") or [])])
    r_same = bg.month_pass(conn, state, {}, d_hit, d_hit.toordinal())
    state["burglary"]["month"] = 0
    r_wiped = bg.month_pass(conn, state, {}, d_hit, d_hit.toordinal())
    c_after = len(rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id", {"d": did}))
    check("E5 burglary replay (cursor intact & wiped) never doubles deed or inquiry",
          r_same == {} and not [e for e in r_wiped.get("events", []) if e["victim"] == "cv_bg_vic"]
          and c_before == c_after == 1 and w_before == 1, f"{r_same} {c_before}->{c_after}")


def section_f_witch_rumor_surface(conn, pid, pcounty):
    print("\nF. Gentle local witchcraft rumor surfacing (zero-oracle, cooldown, strict vs tolerant)")
    # Build an isolated strict-faith county + tolerant county to test all gates cleanly
    def _mk_cty(cid, tid, fid, rel_id, name):
        for nid in (cid, fid):
            conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": nid})
        conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": tid})
        pf.create_full(conn, "LocationNode", {"id": cid, "name": name, "type": "County", "blob": ""})
        pf.create_full(conn, "LocationNode", {"id": fid, "name": f"{name} Keep", "type": "Fortification", "blob": ""})
        conn.execute("MATCH (c:LocationNode {id: $c}), (f:LocationNode {id: $f}) CREATE (c)-[:CONTAINS]->(f)", {"c": cid, "f": fid})
        pf.create_full(conn, "TitleNode", {"id": tid, "name": f"County of {name}", "tier": "Count"})
        conn.execute("MATCH (t:TitleNode {id: $t}), (c:LocationNode {id: $c}) CREATE (t)-[:CAPITAL_LOCATION]->(c)", {"t": tid, "c": cid})
        conn.execute("MATCH (t:TitleNode {id: $t}), (r:ReligionNode {id: $r}) CREATE (t)-[:STATE_RELIGION]->(r)", {"t": tid, "r": rel_id})

    _mk_cty("cv_w_strict", "cv_w_stit", "cv_w_sfort", "rel_catholic", "Witcheshire")
    _mk_cty("cv_w_tol", "cv_w_ttit", "cv_w_tfort", "rel_norse", "Skjoldshire")
    # Innocent mortal herbalist (hidden_traits=[]) + zealous priest (zero-oracle proof!)
    _mk_soul(conn, "cv_w_herb", "Edith Herbalist", gender="Female", roles=["Resident", "Herbalist"],
             home_id="cv_w_sfort", loc_id="cv_w_sfort", hidden=[], faith="rel_catholic")
    _mk_soul(conn, "cv_w_priest", "Father Aldous", gender="Male", roles=["Resident", "Chaplain"],
             home_id="cv_w_sfort", loc_id="cv_w_sfort", traits=["Zealous"], faith="rel_catholic")
    _mk_soul(conn, "cv_w_therb", "Astrid Herbalist", gender="Female", roles=["Resident", "Herbalist"],
             home_id="cv_w_tfort", loc_id="cv_w_tfort", hidden=[], faith="rel_norse")
    _mk_soul(conn, "cv_w_tacc", "Bjorn Local", gender="Male", roles=["Resident"],
             home_id="cv_w_tfort", loc_id="cv_w_tfort", faith="rel_norse")
    _mk_item(conn, "cv_w_herb", "cv_w_item", "Dried Nightshade Herbs", 5, blob={"good_key": "fen_nightshade"})
    _mk_item(conn, "cv_w_therb", "cv_w_titem", "Dried Nightshade Herbs", 5, blob={"good_key": "fen_nightshade"})

    # Quiet week check (Day 2)
    q_day = START_DATE.toordinal() + 1
    check("F1 Quiet Week blocks local witchcraft rumor surfacing",
          wl.maybe_surface_local_rumor(conn, "cv_w_strict", q_day, q_day * 1440 + 600) is None)

    # Pick a full-moon day past Quiet Week where keyed roll passes
    hit_d = next(
        d for d in range(START_DATE.toordinal() + 15, START_DATE.toordinal() + 500)
        if wc.is_full_moon(conn, d) and wl._h01(f"witch_surface|cv_w_strict|{d}") < wl.WITCH_SURFACE_BASE_P
    )
    check("F2 tolerant county never surfaces witchcraft accusations",
          wl.maybe_surface_local_rumor(conn, "cv_w_tol", hit_d, hit_d * 1440 + 600) is None)

    res = wl.maybe_surface_local_rumor(conn, "cv_w_strict", hit_d, hit_d * 1440 + 600)
    deed_r = deeds.get(conn, res["deed_id"]) if res else None
    check("F3 strict county surfaces zero-oracle witchcraft inquiry on innocent herbalist (rumour Deed)",
          bool(res and res.get("ok") and res["state"] == "inquiry" and res["accused_id"] == "cv_w_herb"
               and deed_r and deed_r.get("rumour") is True), str(res))

    # Close that inquiry and verify 42-day cooldown prevents spam!
    if res and res.get("case_id"):
        conn.execute("MATCH (k:CaseNode {id: $i}) SET k.state = 'settled'", {"i": res["case_id"]})
    cd_day = next(
        d for d in range(hit_d + 1, hit_d + wl.WITCH_SURFACE_COOLDOWN_DAYS)
        if wl._h01(f"witch_surface|cv_w_strict|{d}") < 0.08
    ) if res else hit_d + 5
    check("F4 42-day cooldown blocks repeat surfacing (never spam)",
          wl.maybe_surface_local_rumor(conn, "cv_w_strict", cd_day, cd_day * 1440 + 600) is None)


def section_g_poison_and_disputes(conn, pid, pcounty, pplace):
    print("\nG. Suspicious poisoning mystery template & poaching / boundary disputes")
    seat = word.seat_of(conn, pid) or pplace
    place = next((pl for pl, cty in sorted(oe._places(conn).items()) if cty == pcounty and pl != pplace), pplace)
    _mk_soul(conn, "cv_p_vic", "Godwin Victim", gender="Male", home_id=seat, loc_id=seat)
    _mk_soul(conn, "cv_p_killer", "Maldred Schemer", gender="Male", roles=["Resident", "Cupbearer"],
             home_id=seat, loc_id=seat, traits=["Schemer", "Deceitful"])
    _mk_soul(conn, "cv_p_cup", "Rowan Butler", gender="Male", roles=["Resident", "Butler"],
             home_id=seat, loc_id=seat)
    _mk_soul(conn, "cv_p_apo", "Sabina Apothecary", gender="Female", roles=["Resident", "Apothecary"],
             home_id=seat, loc_id=seat)
    _mk_soul(conn, "cv_p_rival", "Osric Rival", gender="Male", home_id=seat, loc_id=seat)
    _mk_item(conn, "cv_p_apo", "cv_p_herb", "Bitter Herbs", 4, blob={"good_key": "wild_simples"})
    for a, b in (("cv_p_rival", "cv_p_vic"), ("cv_p_killer", "cv_p_vic")):
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:IS_RIVAL]->(b), (b)-[:IS_RIVAL]->(a)", {"a": a, "b": b})
    souls_p = [
        {"id": "cv_p_vic", "name": "Godwin", "ph": False, "noble": False, "traits": set(), "roles": ["resident"], "age": 32, "gender": "Male", "place": seat},
        {"id": "cv_p_killer", "name": "Maldred", "ph": False, "noble": False, "traits": {"Schemer", "Deceitful"}, "roles": ["resident", "cupbearer"], "age": 30, "gender": "Male", "place": seat},
        {"id": "cv_p_cup", "name": "Rowan", "ph": False, "noble": False, "traits": set(), "roles": ["resident", "butler"], "age": 28, "gender": "Male", "place": seat},
        {"id": "cv_p_apo", "name": "Sabina", "ph": False, "noble": False, "traits": set(), "roles": ["resident", "apothecary"], "age": 35, "gender": "Female", "place": seat},
        {"id": "cv_p_rival", "name": "Osric", "ph": False, "noble": False, "traits": set(), "roles": ["resident"], "age": 29, "gender": "Male", "place": seat},
    ]
    d_p = START_DATE.toordinal() + 60
    p_key = next(f"offs|{seat}|{d_p}|{k}" for k in range(50)
                 if not oe._witnesses(souls_p, {"cv_p_killer"}, "cv_p_vic", "poison", f"offs|{seat}|{d_p}|{k}"))
    st_p = oe.new_stats()
    ok_p = oe.stage_poison_mystery(
        conn, seat, pcounty, souls_p, souls_p[1], souls_p[0], d_p, p_key, st_p,
        rivals={"cv_p_vic": {"cv_p_rival", "cv_p_killer"}}, player=pid)
    p_did = deeds.death_id("cv_p_vic")
    p_deed = deeds.get(conn, p_did)
    p_case_row = one(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id LIMIT 1", {"d": p_did})
    p_case = je.case_of(conn, p_case_row[0]) if p_case_row else None
    p_tr = case_trail.trail_of(conn, p_did)
    pclues = (p_case.get("detail_obj") or {}).get("poison_clues") or {} if p_case else {}
    check("G1 poisoning mystery records existing 'poison' deed & opens found_slain inquiry (crime='poison')",
          ok_p and bool(p_deed) and p_deed["kind"] == "poison" and p_deed["crime_key"] == "poison"
          and bool(p_case) and p_case["state"] == "inquiry" and p_case["crime"] == "poison"
          and p_case["accused_id"] == "" and p_tr.get("spec") == "found_slain"
          and (p_tr.get("means") or {}).get("kind") == "poison"
          and len(p_tr.get("present") or ()) >= 3 and "cv_p_vic" not in (p_tr.get("present") or ()),
          f"ok={ok_p} deed={p_deed and p_deed['kind']} case={p_case and p_case['crime']}/{p_case and p_case['state']} tr={p_tr}")
    check("G2 poisoning mystery carries observable cupbearer, apothecary/herb & grudge clues (zero oracle)",
          "cv_p_cup" in (pclues.get("cupbearers") or ()) and "cv_p_killer" in (pclues.get("cupbearers") or ())
          and "cv_p_apo" in (pclues.get("apothecaries") or ())
          and "cv_p_rival" in (pclues.get("grudges") or ()), str(pclues))
    from db import officer_missions as om
    _m_p = {"id": "m_cv_poison", "case_id": p_case["id"], "owner_pid": pid, "officer_cid": pid, "started_day": d_p}
    _ex_p = om._inq_extra_clues(conn, _m_p, p_did, p_deed, p_tr, pid, pid, {"cv_p_vic"}, p_case, 12, 12)
    _p_leads = {c.get("r"): c.get("c") for c in _ex_p if c.get("k") == "poison_lead"}
    check("G2b poison_clues cupbearers & apothecaries surface as zero-oracle poison_lead inquiry clues",
          "cv_p_cup" in (_p_leads.get("cupbearer") or ()) and "cv_p_apo" in (_p_leads.get("apothecary") or ()),
          str(_p_leads))
    # Verify word_found_slain delivers told_unknown and never leaks poisoner's name
    fs_words = [json.loads(r[0] or "{}").get("word") or {} for r in rows(
        conn, "MATCH (e:EventNode) WHERE e.template_key = 'word_found_slain' RETURN e.detail")]
    p_wd = next((w for w in fs_words if p_case and p_case["id"] in (w.get("case_ids") or [])), None)
    if p_wd:
        word._learn_reported_deed(conn, pid, p_wd, d_p * 1440 + 500, via="told")
    check("G3 delivering poison found_slain word teaches told_unknown & zero poisoner leak",
          p_wd is not None and deeds.via_of(conn, pid, p_did) == "told_unknown"
          and not nk.knows_name(conn, pid, "cv_p_killer"),
          f"wd={bool(p_wd)} via={deeds.via_of(conn, pid, p_did)} knows={nk.knows_name(conn, pid, 'cv_p_killer')}")

    # Poaching & boundary disputes surfacing to hall docket
    _mk_soul(conn, "cv_d_poach", "Wat Poacher", home_id=place, loc_id=place, traits=["Greedy"])
    _mk_soul(conn, "cv_d_bound", "Hugh Encroacher", home_id=place, loc_id=place, traits=["Stubborn"])
    _mk_soul(conn, "cv_d_nb", "Eadric Neighbour", home_id=place, loc_id=place, traits=["Just", "Vengeful"])
    _mk_soul(conn, "cv_d_keep", "Giles Keeper", roles=["Resident", "Huntsman"], home_id=place, loc_id=place, traits=["Just"])
    souls_d = [
        {"id": "cv_d_poach", "name": "Wat", "ph": False, "noble": False, "traits": {"Greedy"}, "roles": ["resident"], "age": 26, "gender": "Male", "place": place},
        {"id": "cv_d_bound", "name": "Hugh", "ph": False, "noble": False, "traits": {"Stubborn"}, "roles": ["resident"], "age": 30, "gender": "Male", "place": place},
        {"id": "cv_d_nb", "name": "Eadric", "ph": False, "noble": False, "traits": {"Just", "Vengeful"}, "roles": ["resident"], "age": 32, "gender": "Male", "place": place},
        {"id": "cv_d_keep", "name": "Giles", "ph": False, "noble": False, "traits": {"Just"}, "roles": ["resident", "huntsman"], "age": 29, "gender": "Male", "place": place},
    ]
    d_disp = START_DATE.toordinal() + 70
    poach_key = next(f"offs|{place}|{d_disp}|{k}" for k in range(80)
                     if oe.h01(f"offs|{place}|{d_disp}|{k}|disp_kind") < 0.50
                     and oe._witnesses(souls_d, {"cv_d_poach"}, pid, "trespass", f"offs|{place}|{d_disp}|{k}"))
    bound_key = next(f"offs|{place}|{d_disp + 1}|{k}" for k in range(80)
                     if oe.h01(f"offs|{place}|{d_disp + 1}|{k}|disp_kind") >= 0.50
                     and oe._witnesses(souls_d, {"cv_d_bound"}, "cv_d_nb", "trespass", f"offs|{place}|{d_disp + 1}|{k}"))
    st_d = oe.new_stats()
    ok_poach = oe._do_rural_dispute(conn, place, pcounty, souls_d, souls_d[0], d_disp, 0, poach_key, st_d, county_lord=pid, player=pid)
    ok_bound = oe._do_rural_dispute(conn, place, pcounty, souls_d, souls_d[1], d_disp + 1, 0, bound_key, st_d, county_lord=pid, player=pid)
    pd_row = deeds.get(conn, f"deed_trespass_cv_d_poach_{d_disp}")
    bd_row = deeds.get(conn, f"deed_trespass_cv_d_bound_{d_disp + 1}")
    # Ensure a witness can press poaching onto the lord's hall docket
    if pd_row:
        deeds.learn(conn, "cv_d_keep", pd_row["id"], "saw", d_disp * 1440, queue=False)
        deeds.press(conn, "cv_d_keep", pd_row["id"], d_disp * 1440 + 10)
    docket_ids = {c["deed_id"] for c in je.moot_docket(conn, pcounty)}
    check("G4 poaching & boundary disputes mint trespass deeds and press cleanly onto hall docket",
          ok_poach and ok_bound and pd_row and "poaching" in (pd_row.get("facts") or ())
          and pd_row.get("victim_id") == pid
          and bd_row and "boundary_dispute" in (bd_row.get("facts") or ())
          and pd_row["id"] in docket_ids,
          f"poach={pd_row and pd_row.get('facts')} bound={bd_row and bd_row.get('facts')} in_docket={pd_row and pd_row['id'] in docket_ids}")


def section_h_replay_and_kuzu10(conn, twin_db_file):
    print("\nH. Determinism, replay equivalence & Kuzu Law #10")
    tdb = kuzu.Database(twin_db_file)
    tconn = kuzu.Connection(tdb)
    try:
        for c in (conn, tconn):
            je.configure(c); deeds.configure(c); oe.configure(c)
        d0 = one(conn, "MATCH (g:GameState) RETURN g.current_date")[0].toordinal()
        # Use a clean fresh twin vs conn snapshot comparison on a fresh copy?
        # Wait: conn already mutated in sections A-G, so test twin replay by copying twin to twin2!
        pass
    finally:
        del tconn
        tdb.close()

    # Run clean replay equivalence on two pristine twins of twin_db_file
    work = os.path.dirname(twin_db_file)
    a_dir, b_dir = os.path.join(work, "rep_a"), os.path.join(work, "rep_b")
    for d in (a_dir, b_dir):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
        shutil.copy2(twin_db_file, os.path.join(d, "world.kuzu"))
        for ext in (".wal", ".shadow"):
            if os.path.exists(twin_db_file + ext):
                shutil.copy2(twin_db_file + ext, os.path.join(d, "world.kuzu") + ext)
    dba, dbb = kuzu.Database(os.path.join(a_dir, "world.kuzu")), kuzu.Database(os.path.join(b_dir, "world.kuzu"))
    ca, cb = kuzu.Connection(dba), kuzu.Connection(dbb)
    try:
        for c in (ca, cb):
            je.configure(c); deeds.configure(c); oe.configure(c)
        d0 = one(ca, "MATCH (g:GameState) RETURN g.current_date")[0].toordinal() + 10
        oe._save_state(ca, {"day": d0})
        oe._save_state(cb, {"day": d0})
        virtues.reset_tallies()
        for d in range(d0 + 1, d0 + 8):
            oe.daily_pass(ca, d)
        virtues.reset_tallies()
        oe.daily_pass(cb, d0 + 7)
        fa, fb = _fingerprint(ca), _fingerprint(cb)
        check("H1 replay equivalence: 7 daily passes == one 7-day jump (deeds, cases, knows)",
              fa == fb, f"deeds={len(fa['deeds'])}/{len(fb['deeds'])} cases={len(fa['cases'])}/{len(fb['cases'])}")
    finally:
        del ca, cb
        dba.close(); dbb.close()
        shutil.rmtree(a_dir, ignore_errors=True)
        shutil.rmtree(b_dir, ignore_errors=True)

    # Kuzu Law #10: zero NULL STRING columns across Deed, CaseNode, EventNode on mutated conn
    bad = []
    for tbl, cols in (
        ("Deed", ("kind", "place_id", "fort_id", "county_id", "crime_key", "forum", "victim_id", "facts", "origin", "trail_data")),
        ("CaseNode", ("state", "crime", "accused_id", "accuser_id", "victim_id", "fort_id", "county_id", "court", "detail", "deed_id")),
    ):
        for col in cols:
            r = one(conn, f"MATCH (x:{tbl}) WHERE x.{col} IS NULL RETURN count(x)")
            if r and int(r[0]):
                bad.append(f"{tbl}.{col}={r[0]}")
    check("H2 Kuzu Law #10: zero NULL STRING columns on Deed / CaseNode", not bad, str(bad))


def main():
    src = world_paths.db_file()
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or os.path.dirname(src)
    twin_dir = os.path.join(work, "crime_variety_twin")
    shutil.rmtree(twin_dir, ignore_errors=True)
    os.makedirs(twin_dir, exist_ok=True)
    twin_db = os.path.join(twin_dir, "world.kuzu")
    shutil.copy2(src, twin_db)
    for ext in (".wal", ".shadow"):
        if os.path.exists(src + ext):
            shutil.copy2(src + ext, twin_db + ext)
    db = kuzu.Database(src)
    conn = kuzu.Connection(db)
    try:
        fe.ensure_schema(conn); je.configure(conn); deeds.configure(conn); oe.configure(conn)
        pid = one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0]
        pplace = word.lord_place(conn, pid)
        pcounty = dw.player_county(conn) or next(iter(sorted(rumours._player_counties(conn))), "")
        check("setup: player county resolved", bool(pid and pcounty), f"pid={pid} pcounty={pcounty}")
        section_a_privacy_and_weights(conn, pid, pcounty, pplace)
        section_b_scandal_scaling(conn)
        section_c_holy_war_stagger()
        section_d_market_cadence(conn, pcounty)
        section_e_burglary_inquiry(conn, pid, pcounty)
        section_f_witch_rumor_surface(conn, pid, pcounty)
        section_g_poison_and_disputes(conn, pid, pcounty, pplace)
        section_h_replay_and_kuzu10(conn, twin_db)
    finally:
        del conn
        db.close()
        shutil.rmtree(twin_dir, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
