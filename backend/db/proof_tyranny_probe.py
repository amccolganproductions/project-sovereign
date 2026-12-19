"""
proof_tyranny_probe.py - Crime Depth & Replayability Epic (§2E):
  1. Voluntary confession heard by the lord or an officer weighs 1.5x (fixing the
     `c not in skip` bug) and outweighs a coerced confession (0.5x).
  2. Tied physical findings in `detail.found` (`item`, `record`, `box`, `witchcraft`,
     `hidden_tally`) count 1.0x each (capped at PHYSICAL_FIND_CAP = 3.0) in
     `prosecution_weight()` and clear `hearsay_only()`; untied / empty-box / non-physical
     entries count 0.
  3. Shire `tally()` inherits the fixed `prosecution_weight()` and `hearsay_only()` directly,
     swinging doomsmen from acquittal (hearsay-only) to conviction (hard proof).
  4. Moot doom chips (`justice_api.moot_doom_chips` / `main._moot_chips`) expose
     `thin_proof: True` + concise `warning` on punishing dooms when hard proof is absent,
     never on acquit/pardon/bind-over, and clear when hard proof exists.
  5. Sentencing on thin proof still succeeds (tyrant play stays viable!), records
     `"thin_proof"` on the `judgement` deed's `facts`, moves `Just` (and `Compassionate`
     on corporal/lethal/harsh dooms) exclusively through `virtues.judge()`, applies bounded
     court-audience OPINION_OF/TRUST_OF penalties (capped), and bumps county unrest on harsh
     dooms (`hang`/`flog`/`stocks`/`brand`/`banish`/`gaol`).
  6. `charge_names_doer` stays intact: railroading a scapegoat charged from an inquiry
     never leaks or teaches the underlying crime deed to the hall.

Run through the runner (hands this probe a pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe proof_tyranny_probe
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

import main as m  # noqa: E402
import justice_api  # noqa: E402
import parley_session as ps  # noqa: E402

from db import clergy_gen  # noqa: E402
from db import deeds  # noqa: E402
from db import econ_step  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import justice_engine as je  # noqa: E402
from db import justice_model as jm  # noqa: E402
from db import moot_probe as mp  # noqa: E402
from db import moot_session as ms  # noqa: E402
from db import probe_harness  # noqa: E402
from db import shire_probe as sp  # noqa: E402
from db import shire_session as ss  # noqa: E402
from db import testimony  # noqa: E402
from db import town_court as tc  # noqa: E402
from db import virtues  # noqa: E402
from db.placeholder_generator import generate_dob, insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""),
          flush=True)


probe_harness.assert_single_identity()
conn = m.conn


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def score(tbl, a, b):
    r = one(f"MATCH (x:Character {{id: $a}})-[r:{tbl}]->(y:Character {{id: $b}}) RETURN r.score",
            {"a": a, "b": b})
    return int(r[0] or 0) if r else 0


def esteem(a, b):
    return int(virtues.esteem_row(conn, a, b)["score"])


def county_unrest(county_id):
    tid = (econ_step._county_titles_map(conn) or {}).get(county_id) or ""
    if not tid:
        _l, tid, _ip, _lg = je._county_lord(conn, county_id)
    st = fe._load_state(conn)
    return tid, int((st.get("unrest") or {}).get(tid) or 0)


pid, county, fort = mp._player_seat(conn)
if not (pid and county and fort):
    print("SKIP: player holds no county seat in this world")
    sys.exit(0)

today_row = one("MATCH (g:GameState) RETURN g.current_date")
D0 = (today_row[0].toordinal() if today_row and today_row[0] else 389000) + 1
TODAY = datetime.date.fromordinal(D0)
M0 = D0 * 1440 + jm.MOOT_HOUR * 60


def set_abs(minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(minute) // 1440), "t": int(minute) % 1440})


def mk_soul(cid, name, *, noble=False, values=(), written=True, gold=120):
    conn.execute("MATCH (c:Character {id: $c}) DETACH DELETE c", {"c": cid})
    insert_placeholder_char(conn, cid, name, generate_dob(30, TODAY), "Male",
                            is_noble=bool(noble), roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = $p, "
                 "c.values = $v, c.visible_traits = [], c.hidden_traits = [], c.gold = $g",
                 {"c": cid, "p": not written, "v": list(values), "g": int(gold)})
    clergy_gen._locate(conn, cid, fort)
    return cid


def mk_case(key, crime, accused, *, accuser="", victim="", deed_id="", court="hall",
            state="accused", detail=None, minute=M0):
    conn.execute("MATCH (k:CaseNode {id: $id}) DELETE k", {"id": f"case_{key}"})
    cid = je.mint_case(conn, key, crime, accused_id=accused, accuser_id=accuser,
                       victim_id=victim, fort_id=fort, county_id=county,
                       minted_minute=int(minute), court=court, state="grievance",
                       deed_id=deed_id, detail=detail or {})
    if state != "grievance":
        je._set_case(conn, cid, state=state)
    return je.case_of(conn, cid)


deeds.configure(conn)
deeds.ensure_schema(conn)
je.configure(conn)
justice_api.configure(conn)

room_info = ms.moot_room(conn, fort)
hall_room = (room_info[0] if room_info else "") or ""
if not hall_room:
    rrow = one("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
               "RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort})
    hall_room = rrow[0] if rrow else ""

saved_ai = (m.ai_client, m._llama_answers, m.fire_reckoning, m.close_scene_memories)
m.ai_client = None
m._llama_answers = lambda: False
m.fire_reckoning = lambda *a, **k: None
m.close_scene_memories = lambda *a, **k: None

try:
    set_abs(M0)

    # =========================================================================
    # 1. Voluntary confession heard by lord / officer (1.5x) vs tortured (0.5x)
    # =========================================================================
    print("\n--- 1: voluntary confession (1.5x) vs coerced confession (0.5x) ---")
    ACC_V = mk_soul("pt_acc_vol", "Aldwin Confessor")
    OFF_V = mk_soul("pt_off_vol", "Bram Constable")
    VIC_V = mk_soul("pt_vic_vol", "Cwen Wronged")
    ACC_T = mk_soul("pt_acc_tor", "Dalf Tortured")

    # 1a: Voluntary confession heard ONLY by the player-lord (who is ALSO accuser_id)
    d_vol = deeds.record(conn, "theft", ACC_V, victim_id=VIC_V, fort_id=fort, county_id=county,
                         minute=M0 - 1000, origin="play", crime_key="theft",
                         deed_id="deed_pt_vol_lord", witnesses=())
    deeds.learn(conn, pid, d_vol, "confessed", M0 - 500, source=ACC_V, feel=False, queue=False)
    k_vol = mk_case("pt_vol_lord", "theft", ACC_V, accuser=pid, victim=VIC_V, deed_id=d_vol)
    pw_vol = je.prosecution_witnesses(conn, k_vol)
    w_vol = je.prosecution_weight(conn, k_vol)
    check("1a voluntary confession heard by lord (also accuser) is counted at 1.5x",
          pid in je.confessed_hearers(conn, k_vol)
          and any(c == pid and abs(b - 1.5) < 1e-6 for c, b, _cr in pw_vol)
          and abs(w_vol - 1.5) < 1e-6 and not je.hearsay_only(conn, k_vol),
          f"hearers={je.confessed_hearers(conn, k_vol)} pw={pw_vol} w={w_vol}")

    # 1b: Voluntary confession heard by an officer who is also accuser_id
    d_off = deeds.record(conn, "theft", ACC_V, victim_id=VIC_V, fort_id=fort, county_id=county,
                         minute=M0 - 900, origin="play", crime_key="theft",
                         deed_id="deed_pt_vol_off", witnesses=())
    deeds.learn(conn, OFF_V, d_off, "confessed", M0 - 400, source=ACC_V, feel=False, queue=False)
    k_off = mk_case("pt_vol_off", "theft", ACC_V, accuser=OFF_V, victim=VIC_V, deed_id=d_off)
    w_off = je.prosecution_weight(conn, k_off)
    check("1b voluntary confession heard by officer (accuser) weighs 1.5x and clears hearsay_only",
          abs(w_off - 1.5) < 1e-6 and not je.hearsay_only(conn, k_off),
          f"pw={je.prosecution_witnesses(conn, k_off)} w={w_off}")

    # 1c: Tortured (coerced:1) confession weighs 0.5 base (< voluntary 1.5) and stays hearsay
    d_tor = deeds.record(conn, "theft", ACC_T, victim_id=VIC_V, fort_id=fort, county_id=county,
                         minute=M0 - 800, origin="play", crime_key="theft",
                         deed_id="deed_pt_tor", witnesses=())
    deeds.learn(conn, pid, d_tor, "told", M0 - 600, feel=False, queue=False)
    k_tor = mk_case("pt_tor", "theft", ACC_T, accuser=pid, victim=VIC_V, deed_id=d_tor)
    testimony.record(conn, ACC_T, k_tor, "what_saw",
                     {"id": "confess", "kind": "confess", "refs": {}, "coerced": True},
                     ears=(pid,))
    pw_tor = je.prosecution_witnesses(conn, k_tor)
    w_tor = je.prosecution_weight(conn, k_tor)
    check("1c voluntary lord confession (1.5) strictly outweighs tortured confession (0.5 base)",
          je.coerced_confession(conn, k_tor)
          and any(c.startswith("coerced:") and abs(b - 0.5) < 1e-6 for c, b, _cr in pw_tor)
          and w_vol > w_tor and je.hearsay_only(conn, k_tor),
          f"vol={w_vol} tor={w_tor} pw_tor={pw_tor}")

    # =========================================================================
    # 2. Tied physical findings in detail.found (1.0x each, capped, clears hearsay)
    # =========================================================================
    print("\n--- 2: tied physical findings in detail.found ---")
    ACC_F = mk_soul("pt_acc_find", "Edric Pilferer")
    OTH_F = mk_soul("pt_oth_find", "Fulk Bystander")
    d_find = deeds.record(conn, "theft", ACC_F, victim_id=VIC_V, fort_id=fort, county_id=county,
                          minute=M0 - 700, origin="play", crime_key="theft",
                          deed_id="deed_pt_find", witnesses=())
    deeds.learn(conn, pid, d_find, "told", M0 - 500, feel=False, queue=False)
    k_find = mk_case("pt_find", "theft", ACC_F, accuser=pid, victim=VIC_V, deed_id=d_find)
    check("2a baseline hearsay-only case has weight 0 and hearsay_only=True",
          je.prosecution_weight(conn, k_find) == 0.0 and je.hearsay_only(conn, k_find),
          f"w={je.prosecution_weight(conn, k_find)} hs={je.hearsay_only(conn, k_find)}")

    # Untied item, empty box, and non-physical suspect/unmask count 0
    k_find["detail_obj"]["found"] = [
        {"k": "item", "c": [OTH_F], "r": "cup_other", "by": pid, "d": D0},
        {"k": "box", "c": [ACC_F], "r": "0", "by": pid, "d": D0},
        {"k": "suspect", "c": [ACC_F], "r": "", "by": OFF_V, "d": D0},
        {"k": "unmask", "c": [ACC_F], "r": "", "by": OFF_V, "d": D0},
    ]
    check("2b untied item, empty box, and non-physical findings count 0 and stay hearsay_only",
          je.physical_proof_weight(k_find) == 0.0
          and je.prosecution_weight(conn, k_find) == 0.0
          and je.hearsay_only(conn, k_find),
          f"finds={je.tied_physical_findings(k_find)}")

    # Each of the 5 physical kinds counts 1.0 and clears hearsay_only
    each_ok = True
    for fk, fref in (("item", "cup_1"), ("record", "short_render"), ("box", "240"),
                     ("witchcraft", "poppet_1"), ("hidden_tally", "tally_1")):
        k_find["detail_obj"]["found"] = [{"k": fk, "c": [ACC_F], "r": fref, "by": pid, "d": D0}]
        if abs(je.prosecution_weight(conn, k_find) - 1.0) > 1e-6 or je.hearsay_only(conn, k_find):
            each_ok = False
    check("2c each physical finding kind (item/record/box/witchcraft/hidden_tally) counts 1.0x and clears hearsay_only",
          each_ok)

    # Duplicate (kind, ref) counts once; 5 distinct tied findings cap at PHYSICAL_FIND_CAP (3.0)
    k_find["detail_obj"]["found"] = [
        {"k": "item", "c": [ACC_F], "r": "cup_1", "by": pid, "d": D0},
        {"k": "item", "c": [ACC_F], "r": "cup_1", "by": OFF_V, "d": D0},
    ]
    check("2d duplicate (kind, ref) finding counts once (1.0)",
          abs(je.prosecution_weight(conn, k_find) - 1.0) < 1e-6,
          str(je.prosecution_weight(conn, k_find)))

    k_find["detail_obj"]["found"] = [
        {"k": "item", "c": [ACC_F], "r": "cup_1", "by": pid, "d": D0},
        {"k": "record", "c": [ACC_F], "r": "short_render", "by": OFF_V, "d": D0},
        {"k": "box", "c": [ACC_F], "r": "240", "by": pid, "d": D0},
        {"k": "witchcraft", "c": [ACC_F], "r": "poppet_1", "by": OFF_V, "d": D0},
        {"k": "hidden_tally", "c": [ACC_F], "r": "tally_1", "by": pid, "d": D0},
    ]
    check("2e 5 distinct tied physical findings cap at PHYSICAL_FIND_CAP (3.0)",
          abs(je.physical_proof_weight(k_find) - je.PHYSICAL_FIND_CAP) < 1e-6
          and abs(je.prosecution_weight(conn, k_find) - 3.0) < 1e-6,
          str(je.prosecution_weight(conn, k_find)))

    # =========================================================================
    # 3. Shire tally() swings from acquittal to conviction with hard proof
    # =========================================================================
    print("\n--- 3: Shire tally() swings with detective work + voluntary confession ---")
    ACC_SH = mk_soul("pt_sh_acc", "Godwin Noble", noble=True)
    HLP1 = mk_soul("pt_sh_h1", "Hal Oath1", noble=True)
    DOOMS = [mk_soul(f"pt_sh_d{i}", f"Doomsman {i}", noble=True) for i in range(5)]
    d_sh = deeds.record(conn, "theft", ACC_SH, victim_id=VIC_V, fort_id=fort, county_id=county,
                        minute=M0 - 700, origin="play", crime_key="theft",
                        deed_id="deed_pt_shire", witnesses=())
    deeds.learn(conn, pid, d_sh, "told", M0 - 500, feel=False, queue=False)
    k_sh = mk_case("pt_shire", "theft", ACC_SH, accuser=pid, victim=VIC_V, deed_id=d_sh,
                   court="shire", state="bound_over", detail={"oaths_sworn": [HLP1]})
    with sp.Pin(0.50):
        t_weak = ss.tally(conn, k_sh, DOOMS)
    check("3a hearsay-only Shire case acquits (hearsay voter floor >= 0.70 beats 0.50)",
          t_weak["verdict"] == "clear" and t_weak["clear"] == 5 and t_weak["seen"] == 0.0,
          str(t_weak))

    # Add tied physical findings (2.0) + voluntary lord confession (1.5) -> seen = 3.5, hearsay = False
    k_sh["detail_obj"]["found"] = [
        {"k": "item", "c": [ACC_SH], "r": "signet_1", "by": pid, "d": D0},
        {"k": "hidden_tally", "c": [ACC_SH], "r": "tally_sh", "by": pid, "d": D0},
    ]
    je._save_case_detail(conn, k_sh)
    deeds.learn(conn, pid, d_sh, "confessed", M0 - 300, source=ACC_SH, feel=False, queue=False)
    with sp.Pin(0.50):
        t_hard = ss.tally(conn, je.case_of(conn, k_sh["id"]), DOOMS)
    check("3b hard proof (2 physical findings + lord voluntary confession = 3.5) swings Shire tally to guilty",
          t_hard["verdict"] == "guilty" and t_hard["guilty"] == 5
          and abs(t_hard["seen"] - 3.5) < 1e-6,
          str(t_hard))

    # =========================================================================
    # 4. Moot doom chips expose thin_proof + warning when proof is absent
    # =========================================================================
    print("\n--- 4: Moot doom chips expose thin_proof + warning ---")
    ACC_M = mk_soul("pt_acc_moot", "Ivo ThinProof")
    d_thin = deeds.record(conn, "theft", ACC_M, victim_id=VIC_V, fort_id=fort, county_id=county,
                          minute=M0 - 600, origin="play", crime_key="theft",
                          deed_id="deed_pt_thin_chip", witnesses=())
    deeds.learn(conn, pid, d_thin, "told", M0 - 400, feel=False, queue=False)
    k_thin = mk_case("pt_thin_chip", "theft", ACC_M, accuser=pid, victim=VIC_V, deed_id=d_thin)
    chips_thin = justice_api.moot_doom_chips(conn, pid, k_thin)
    by_v = {c["verb"]: c for c in chips_thin}
    pun_verbs = [v for v in by_v if v in justice_api._MOOT_PUNISH_VERBS]
    safe_verbs = [v for v in ("acquit", "pardon", "send_to_shire") if v in by_v]
    check("4a punishing doom chips flag thin_proof=True + concise warning when proof is absent",
          bool(pun_verbs) and all(by_v[v].get("thin_proof") is True and bool(by_v[v].get("warning"))
                                  for v in pun_verbs)
          and "unrest" in (by_v.get("doom_gaol", {}).get("warning") or "").lower(),
          str({v: by_v[v] for v in pun_verbs}))
    check("4b non-punishing chips (acquit/pardon/send_to_shire) never flag thin_proof",
          bool(safe_verbs) and all(by_v[v].get("thin_proof") is False and not by_v[v].get("warning")
                                   for v in safe_verbs),
          str({v: by_v[v] for v in safe_verbs}))

    # Adding tied physical finding by lord clears thin_proof on all chips
    k_thin["detail_obj"]["found"] = [{"k": "item", "c": [ACC_M], "r": "brooch_1", "by": pid, "d": D0}]
    chips_ok = justice_api.moot_doom_chips(conn, pid, k_thin)
    check("4c tied physical finding clears thin_proof on all Moot doom chips",
          all(not c.get("thin_proof") and not c.get("warning") for c in chips_ok),
          str(chips_ok))

    # =========================================================================
    # 5. Thin-proof sentencing blowback (viable tyrant play + virtues.judge + unrest)
    # =========================================================================
    print("\n--- 5: thin-proof sentencing blowback & virtues.judge() ---")
    check("5a virtues.deed_virtues_for('judgement', ...) scores thin_proof accurately",
          virtues.deed_virtues_for("judgement", ["plain", "doom:bot", "thin_proof"]) == ((), ("Just",))
          and virtues.deed_virtues_for("judgement", ["severe", "doom:hang", "thin_proof"]) == ((), ("Just", "Compassionate"))
          and virtues.deed_virtues_for("judgement", ["severe", "doom:flog", "thin_proof"]) == ((), ("Just", "Compassionate"))
          and virtues.deed_virtues_for("judgement", ["plain", "doom:bot"]) == (("Just",), ())
          and virtues.deed_virtues_for("judgement", ["mercy", "doom:pardon", "thin_proof"]) == (("Compassionate", "Forgiving"), ())
          and virtues.deed_virtues_for("judgement", ["cleared", "doom:acquit", "thin_proof"]) == (("Just",), ()))

    # Stage a keep moot audience: Just, Compassionate, Arbitrary, plus 14 extra bystanders to verify cap
    W_JUST = mk_soul("pt_w_just", "Jocelin Just", values=["Just"])
    W_COMP = mk_soul("pt_w_comp", "Katerina Kind", values=["Compassionate"])
    W_ARB = mk_soul("pt_w_arb", "Lancelin Arbitrary", values=["Arbitrary"])
    EXTRAS = [mk_soul(f"pt_z_ex{i:02d}", f"Extra {i}") for i in range(14)]
    HALL = hall_room
    moot_day = jm.next_moot_day(D0 + 14)
    moot_min = moot_day * 1440 + jm.MOOT_HOUR * 60
    set_abs(moot_min)
    ev_moot = ms.event_id(fort, moot_day)

    # 5b: Mild thin-proof doom (`doom_bot`) via moot_doom on an NPC-pressed hearsay case
    ACC_MILD = mk_soul("pt_acc_mild", "Miles Mild")
    NPC_ACC = mk_soul("pt_npc_acc", "Nigel Gossip")
    d_mild = deeds.record(conn, "theft", ACC_MILD, victim_id=VIC_V, fort_id=fort, county_id=county,
                          minute=moot_min - 2000, origin="play", crime_key="theft",
                          deed_id="deed_pt_mild", witnesses=())
    deeds.learn(conn, NPC_ACC, d_mild, "told", moot_min - 1500, feel=False, queue=False)
    deeds.learn(conn, pid, d_mild, "told", moot_min - 1400, source=NPC_ACC, feel=False, queue=False)
    k_mild = mk_case("pt_mild", "theft", ACC_MILD, accuser=NPC_ACC, victim=VIC_V,
                     deed_id=d_mild, minute=moot_min - 1000)

    # 5c: Harsh thin-proof doom (`doom_gaol`) via moot_doom (player-pressed hearsay)
    ACC_HARSH = mk_soul("pt_acc_harsh", "Osric Harsh")
    d_harsh = deeds.record(conn, "theft", ACC_HARSH, victim_id=VIC_V, fort_id=fort, county_id=county,
                           minute=moot_min - 2000, origin="play", crime_key="theft",
                           deed_id="deed_pt_harsh", witnesses=())
    deeds.learn(conn, pid, d_harsh, "told", moot_min - 1400, feel=False, queue=False)
    k_harsh = mk_case("pt_harsh", "theft", ACC_HARSH, accuser=pid, victim=VIC_V,
                      deed_id=d_harsh, minute=moot_min - 900)

    # 5d: Proven doom (`doom_bot`) with tied item found by lord -> no thin_proof blowback
    ACC_PROV = mk_soul("pt_acc_prov", "Piers Proven")
    d_prov = deeds.record(conn, "theft", ACC_PROV, victim_id=VIC_V, fort_id=fort, county_id=county,
                          minute=moot_min - 2000, origin="play", crime_key="theft",
                          deed_id="deed_pt_prov", witnesses=())
    deeds.learn(conn, pid, d_prov, "told", moot_min - 1400, feel=False, queue=False)
    k_prov = mk_case("pt_prov", "theft", ACC_PROV, accuser=pid, victim=VIC_V, deed_id=d_prov,
                     detail={"found": [{"k": "item", "c": [ACC_PROV], "r": "chalice_p", "by": pid, "d": moot_day}]},
                     minute=moot_min - 800)

    # Open a minimal live court register with player as judge in HALL
    m.character_locations.clear()
    for c in [pid, ACC_MILD, ACC_HARSH, ACC_PROV, W_JUST, W_COMP, W_ARB, *EXTRAS]:
        m.character_locations[c] = HALL
    ps.set_formal(True, chair_id=pid, ev_id=ev_moot, room_id=HALL, mode=ps.MODE_COURT,
                  judge_id=pid, seated=[W_JUST, W_COMP, W_ARB, ACC_MILD, ACC_HARSH, ACC_PROV])
    ps.set_court([k_mild["id"], k_harsh["id"], k_prov["id"]], 0, [], called=k_mild["id"])

    # Verify live _moot_state exposes thin_proof chips for k_mild
    st_live = m._moot_state()
    bot_chip = next((c for c in st_live.get("chips") or [] if c["verb"] == "doom_bot"), {})
    check("5b live _moot_state() exposes thin_proof=True + warning on doom_bot",
          bot_chip.get("thin_proof") is True and bool(bot_chip.get("warning")),
          str(bot_chip))

    virtues.reset_tallies()
    tid_u, u0 = county_unrest(county)
    op0_j, tr0_j, es0_j = score("OPINION_OF", W_JUST, pid), score("TRUST_OF", W_JUST, pid), esteem(W_JUST, pid)
    es0_c, es0_a = esteem(W_COMP, pid), esteem(W_ARB, pid)
    ex_before = {c: score("OPINION_OF", c, pid) for c in EXTRAS}

    res_mild = m.moot_doom(m.MootDoom(verb="doom_bot"))
    jd_mild = deeds.get(conn, f"deed_judgement_{k_mild['id']}")
    _tid_u1, u1 = county_unrest(county)
    moved_all = [c for c in (W_JUST, W_COMP, W_ARB, *EXTRAS)
                 if score("OPINION_OF", c, pid) < (op0_j if c == W_JUST else ex_before.get(c, 0))]
    check("5c mild thin-proof doom succeeds (tyrant play viable) & records 'thin_proof' fact",
          res_mild.get("ok") is True and bool(jd_mild) and "thin_proof" in (jd_mild.get("facts") or ()),
          f"res={res_mild.get('ok')} facts={(jd_mild or {}).get('facts')}")
    check("5d mild thin-proof doom: Just loses esteem, Arbitrary gains (axis rule), Compassionate untouched",
          esteem(W_JUST, pid) < es0_j and esteem(W_ARB, pid) > es0_a and esteem(W_COMP, pid) == es0_c,
          f"just={es0_j}->{esteem(W_JUST, pid)} arb={es0_a}->{esteem(W_ARB, pid)} comp={es0_c}->{esteem(W_COMP, pid)}")
    check("5e mild thin-proof doom: bounded audience opinion/trust drop (<= cap 12, tail spared), no unrest bump",
          score("OPINION_OF", W_JUST, pid) == op0_j + je.THIN_PROOF_OPINION
          and score("TRUST_OF", W_JUST, pid) == tr0_j + je.THIN_PROOF_TRUST
          and len(moved_all) <= je.THIN_PROOF_AUDIENCE_CAP
          and score("OPINION_OF", EXTRAS[-1], pid) == ex_before[EXTRAS[-1]]
          and u1 == u0,
          f"op={op0_j}->{score('OPINION_OF', W_JUST, pid)} tr={tr0_j}->{score('TRUST_OF', W_JUST, pid)} moved={len(moved_all)} tail={score('OPINION_OF', EXTRAS[-1], pid)} u={u0}->{u1}")

    # Advance to next day so virtues daily cap never masks harsh doom's esteem move
    moot_min2 = moot_min + 1440
    set_abs(moot_min2)
    virtues.reset_tallies()
    # Keep ONLY W_JUST, W_COMP, W_ARB + accused in hall so none are truncated by cap
    m.character_locations.clear()
    for c in [pid, ACC_HARSH, ACC_PROV, W_JUST, W_COMP, W_ARB]:
        m.character_locations[c] = HALL
    op1_j, tr1_j, es1_j = score("OPINION_OF", W_JUST, pid), score("TRUST_OF", W_JUST, pid), esteem(W_JUST, pid)
    es1_c = esteem(W_COMP, pid)

    res_harsh = m.moot_doom(m.MootDoom(verb="doom_gaol"))
    jd_harsh = deeds.get(conn, f"deed_judgement_{k_harsh['id']}")
    _tid_u2, u2 = county_unrest(county)
    check("5f harsh thin-proof doom (gaol) succeeds & records 'thin_proof' + 'severe' facts",
          res_harsh.get("ok") is True and bool(jd_harsh)
          and "thin_proof" in (jd_harsh.get("facts") or ())
          and "severe" in (jd_harsh.get("facts") or ()),
          f"res={res_harsh.get('ok')} facts={(jd_harsh or {}).get('facts')}")
    check("5g harsh thin-proof doom: BOTH Just AND Compassionate lose esteem via virtues.judge()",
          esteem(W_JUST, pid) < es1_j and esteem(W_COMP, pid) < es1_c,
          f"just={es1_j}->{esteem(W_JUST, pid)} comp={es1_c}->{esteem(W_COMP, pid)}")
    check("5h harsh thin-proof doom: harsh audience opinion (-8) & trust (-6) + county unrest bump (+4)",
          score("OPINION_OF", W_JUST, pid) == op1_j + je.THIN_PROOF_HARSH_OPINION
          and score("TRUST_OF", W_JUST, pid) == tr1_j + je.THIN_PROOF_HARSH_TRUST
          and (not tid_u or u2 == min(100, u1 + je.THIN_PROOF_UNREST)),
          f"op={op1_j}->{score('OPINION_OF', W_JUST, pid)} tr={tr1_j}->{score('TRUST_OF', W_JUST, pid)} u={u1}->{u2} tid={tid_u}")

    # 5i: Proven doom (`k_prov` is now called next!) -> NO thin_proof fact, Just gains esteem, no unrest bump
    moot_min3 = moot_min2 + 1440
    set_abs(moot_min3)
    virtues.reset_tallies()
    op2_j, tr2_j, es2_j = score("OPINION_OF", W_JUST, pid), score("TRUST_OF", W_JUST, pid), esteem(W_JUST, pid)
    res_prov = m.moot_doom(m.MootDoom(verb="doom_bot"))
    jd_prov = deeds.get(conn, f"deed_judgement_{k_prov['id']}")
    _tid_u3, u3 = county_unrest(county)
    check("5i proven doom carries NO 'thin_proof' fact, Just gains esteem, no thin-proof penalty or unrest",
          res_prov.get("ok") is True and bool(jd_prov)
          and "thin_proof" not in (jd_prov.get("facts") or ())
          and esteem(W_JUST, pid) > es2_j
          and score("OPINION_OF", W_JUST, pid) == op2_j
          and score("TRUST_OF", W_JUST, pid) == tr2_j
          and u3 == u2,
          f"facts={(jd_prov or {}).get('facts')} es={es2_j}->{esteem(W_JUST, pid)} op={op2_j}->{score('OPINION_OF', W_JUST, pid)} u={u2}->{u3}")

    # =========================================================================
    # 6. charge_names_doer invariant stays intact (zero oracle leak)
    # =========================================================================
    print("\n--- 6: charge_names_doer stays intact ---")
    REAL_DOER = mk_soul("pt_real_doer", "Quin RealCulprit")
    SCAPE = mk_soul("pt_scapegoat", "Ralf Scapegoat")
    HALL_OBS = mk_soul("pt_hall_obs", "Sigebert Observer", values=["Just"])
    d_sec = deeds.record(conn, "theft", REAL_DOER, victim_id=VIC_V, fort_id=fort, county_id=county,
                         minute=moot_min3 - 500, origin="play", crime_key="theft",
                         deed_id="deed_pt_secret", witnesses=())
    deeds.learn(conn, pid, d_sec, "saw_unknown", moot_min3 - 400, feel=False, queue=False)
    inq = je.open_inquiry(conn, d_sec, "", opened_by=pid, minute=moot_min3 - 300)
    je.charge_from_inquiry(conn, inq["case_id"], SCAPE, "theft", accuser_cid=pid)
    k_scape = je.case_of(conn, inq["case_id"])
    check("6a charge_names_doer is False for a scapegoat charged from an inquiry",
          je.charge_names_doer(conn, k_scape) is False)

    # Sentence scapegoat on thin proof at moot -> judgement deed carries thin_proof, crime deed NOT taught!
    moot_min4 = moot_min3 + 1440
    set_abs(moot_min4)
    virtues.reset_tallies()
    m.character_locations.clear()
    for c in [pid, SCAPE, HALL_OBS]:
        m.character_locations[c] = HALL
    ps.set_court([k_scape["id"]], 0, [], called=k_scape["id"])
    res_sc = m.moot_doom(m.MootDoom(verb="doom_bot"))
    jd_sc = deeds.get(conn, f"deed_judgement_{k_scape['id']}")
    check("6b sentencing scapegoat teaches thin_proof judgement but NEVER leaks underlying crime deed",
          res_sc.get("ok") is True and bool(jd_sc)
          and "thin_proof" in (jd_sc.get("facts") or ())
          and deeds.via_of(conn, HALL_OBS, jd_sc["id"]) == "saw"
          and deeds.via_of(conn, HALL_OBS, d_sec) == "",
          f"jd_via={deeds.via_of(conn, HALL_OBS, jd_sc['id'] if jd_sc else '')} crime_via={deeds.via_of(conn, HALL_OBS, d_sec)}")

    # Contrast: direct accusation by eyewitness naming real doer -> charge_names_doer is True
    WIT_REAL = mk_soul("pt_wit_real", "Tovi Eyewitness")
    deeds.learn(conn, WIT_REAL, d_sec, "saw", moot_min4 - 100, feel=False, queue=False)
    k_direct = mk_case("pt_direct", "theft", REAL_DOER, accuser=WIT_REAL, victim=VIC_V,
                       deed_id=d_sec, minute=moot_min4 - 50)
    check("6c charge_names_doer is True for a direct charge naming the deed's real doer",
          je.charge_names_doer(conn, k_direct) is True)

    # =========================================================================
    # 7. Wave 2 Blocker #6 & NIT #6 regressions (cracked finder, untied record,
    #    pending mission delivery, and parley-chip _resolve_doom blowback)
    # =========================================================================
    print("\n--- 7: cracked-finder exclusion, untied record, pending mission & parley _resolve_doom ---")
    ACC_P6 = mk_soul("pt_acc_p6", "Wulfstan Parley")
    OFF_CRK = mk_soul("pt_off_crk", "Hamo Cracked")
    d_p6 = deeds.record(conn, "theft", ACC_P6, victim_id=VIC_V, fort_id=fort, county_id=county,
                        minute=moot_min4 + 10, origin="play", crime_key="theft", deed_id="deed_pt_p6", witnesses=())
    k_p6 = mk_case("pt_p6_case", "theft", ACC_P6, accuser=pid, victim=VIC_V, deed_id=d_p6, minute=moot_min4 + 20,
                   detail={"found": [{"k": "item", "c": [ACC_P6], "r": "brooch_crk", "by": OFF_CRK, "d": D0},
                                     {"k": "record", "c": [], "r": "short_render", "by": pid, "d": D0}],
                           "cracked": [OFF_CRK]})
    p6_parts = je.case_proof_parts(conn, pid, k_p6, ACC_P6)
    check("7a cracked officer's finding & untied record (c=[]) are excluded from case_proof_parts & keep is_thin_proof=True",
          p6_parts["found"] == 0 and je.is_thin_proof(conn, pid, k_p6) is True, str(p6_parts))
    # Pending/undelivered mission finding excluded from tied_physical_findings(case, conn=conn)
    from db import officer_missions as _om_p6
    OFF_PND = mk_soul("pt_off_pnd", "Eadwig Pending")
    k_pnd = mk_case("pt_pnd_case", "theft", ACC_P6, accuser=pid, victim=VIC_V, deed_id=d_p6, minute=moot_min4 + 25,
                    detail={"found": [{"k": "item", "c": [ACC_P6], "r": "cup_pnd", "by": OFF_PND, "d": D0}]})
    st_pnd = _om_p6._fe()._load_state(conn)
    _om_p6._missions(st_pnd).append({"id": "m_pt_pnd", "kind": "inquire", "case_id": k_pnd["id"], "owner_pid": pid,
                                     "officer_cid": OFF_PND, "started_day": D0, "state": "active"})
    _om_p6._fe()._save_state(conn, st_pnd)
    check("7b active/undelivered mission finding excluded from tied_physical_findings(case, conn=conn)",
          len(je.tied_physical_findings(k_pnd, conn=conn)) == 0, str(je.tied_physical_findings(k_pnd, conn=conn)))
    # Parley-chip drama_actions._resolve_doom triggers thin_proof_doom + judgement deed with 'thin_proof'
    from db import drama_actions as da
    moot_min5 = moot_min4 + 1440
    set_abs(moot_min5)
    virtues.reset_tallies()
    k_parley = mk_case("pt_parley_case", "theft", ACC_P6, accuser=pid, victim=VIC_V, deed_id=d_p6, minute=moot_min5 - 30)
    m.character_locations.clear()
    for c in [pid, ACC_P6, W_JUST]:
        m.character_locations[c] = HALL
    ps.set_formal(False)
    op_p6_0, es_p6_0 = score("OPINION_OF", W_JUST, pid), esteem(W_JUST, pid)
    import tick_engine as _te_p6
    _orig_gl = _te_p6._get_locations
    _te_p6._get_locations = lambda: dict(m.character_locations)
    try:
        r_par = da._resolve_doom(conn, {"id": pid, "name": "Lord"}, {"id": ACC_P6, "name": "Wulfstan"},
                                 "doom_bot", k_parley["id"], fort, moot_min5)
    finally:
        _te_p6._get_locations = _orig_gl
    jd_par = deeds.get(conn, f"deed_judgement_{k_parley['id']}")
    check("7c drama_actions._resolve_doom applies thin_proof_doom & records thin_proof judgement via virtues.judge()",
          r_par.get("ok") is True and bool(jd_par) and "thin_proof" in (jd_par.get("facts") or ())
          and score("OPINION_OF", W_JUST, pid) == op_p6_0 + je.THIN_PROOF_OPINION
          and esteem(W_JUST, pid) < es_p6_0,
          f"ok={r_par.get('ok')} facts={(jd_par or {}).get('facts')} op={op_p6_0}->{score('OPINION_OF', W_JUST, pid)} es={es_p6_0}->{esteem(W_JUST, pid)}")

finally:
    m.ai_client, m._llama_answers, m.fire_reckoning, m.close_scene_memories = saved_ai
    ps.set_formal(False)

print(f"\n=== {len(PASSED)} passed, {len(FAILED)} failed ===")
for f in FAILED:
    print("  FAILED:", f)
sys.exit(1 if FAILED else 0)
