"""Orientation penalty, taste-axis guard, nuanced prompt wording & Span kin-flirt probe.

Pins every rule of the orientation-nuance spec:
  1. Penalty & Taste-Axis Fix (NO hard ceiling/gate):
     - calculate_attraction orientation-mismatch penalty is -100 (up from -80)
     - .startswith("Asexual") across generator, virtues.orientation_ok, idle_engine, idle_render
     - Rare extreme outliers can still reach positive attraction (no hard cap)
     - taste.taste_score stops inapplicable anatomical axes (e.g. bust on male target)
       from redistributing extra weight onto remaining axes for incompatible orientation,
       while preserving redistribution for compatible-sex pairs
     - regard_seed.seed_default_regard applies the -100 orientation penalty (no hard cap)
  2. Nuanced Prompt Wording for incompatible orientation AND adult immediate blood kin:
     - +20..+59 -> appreciative/aesthetic wording ("appreciates their looks"), never "interested"
     - >= +60 -> "conflicted pull" + <= 1 compact sentence cue (no quoted samples),
       and "Conflicted Pull" (not "Secret Crush") / conflicted flame tie
     - Compatible non-kin adult wording ("interested", "very attracted", "Secret Crush") unchanged
     - Minors (< ROMANCE_MIN) remain hidden/barred everywhere
  3. Span flirt adult blood-kin threshold (span_choice.menu_for + span_pursuits):
     - Non-kin adults >= 20
     - Adult blood kin: ordinary <= 60 excluded / > 60 included; Lustful >= 20 included;
       Deviant (hidden_traits) >= 20 included
     - Minor kin and minor actors ALWAYS barred in menu_for and span_pursuits.resolve_beat

Run on a copied world via:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe orientation_nuance_probe
"""
import datetime
import json
import os
import random
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine  # noqa: E402
from db import (  # noqa: E402
    feel_words as fw,
    fresh_fixtures,
    generator as gen,
    idle_engine as ie,
    idle_render as ir,
    noble_travel,
    physique as phys,
    probe_fixtures,
    prompt_hygiene as ph,
    regard_seed,
    snapshot_facts as sf,
    span_choice,
    span_pursuits,
    taste as T,
    virtues,
)
from db.ages import ROMANCE_MIN  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn


def mock_soul(cid, gender, age=30, sexuality="Heterosexual",
              phys_traits=(), vis_traits=(), physique=""):
    return SimpleNamespace(
        id=cid, gender=gender, age=age, sexuality=sexuality,
        physical_traits=list(phys_traits),
        visible_traits=list(vis_traits),
        hidden_traits=[], physique=physique,
    )


# ---------------------------------------------------------------------------
# 1a. -100 orientation penalty, .startswith("Asexual"), NO hard ceiling
# ---------------------------------------------------------------------------
print("\n-- 1a. -100 orientation penalty & Asexual prefix (no hard cap) --")
_real_randint = random.randint
random.randint = lambda lo, hi: hi  # forced +70 base roll
try:
    s_m = mock_soul("on_m1", "Male", 30, "Heterosexual")
    t_m = mock_soul("on_m2", "Male", 30, "Heterosexual")
    t_m_fair = mock_soul("on_m3", "Male", 30, "Heterosexual", phys_traits=["Beautiful/Handsome"])
    s_m_syn = mock_soul("on_m4", "Male", 30, "Heterosexual", vis_traits=["Brave", "Honest", "Just"])
    t_m_extreme = mock_soul("on_m5", "Male", 30, "Heterosexual",
                            phys_traits=["Beautiful/Handsome"], vis_traits=["Brave", "Honest", "Just"])
    t_f = mock_soul("on_f1", "Female", 30, "Heterosexual")
    s_gay_m = mock_soul("on_gm", "Male", 30, "Homosexual")
    s_ace = mock_soul("on_ace", "Female", 30, "Asexual")
    s_ace_u = mock_soul("on_aceu", "Female", 30, "Asexual / Undeveloped")
    t_kid = mock_soul("on_kid", "Female", 12, "Asexual / Undeveloped")

    att_same_plain = gen.calculate_attraction(s_m, t_m)[1]
    att_same_fair = gen.calculate_attraction(s_m, t_m_fair)[1]
    att_same_extreme = gen.calculate_attraction(s_m_syn, t_m_extreme, admiration=True)[1]
    att_compat = gen.calculate_attraction(s_m, t_f)[1]
    att_gay_mis = gen.calculate_attraction(s_gay_m, t_f)[1]
    att_ace = gen.calculate_attraction(s_ace, t_f)[1]
    att_ace_u = gen.calculate_attraction(s_ace_u, t_f)[1]
    att_minor = gen.calculate_attraction(s_m, t_kid)[1]
finally:
    random.randint = _real_randint

check("1a.1 hetero same-sex plain forced +70 -> 70 - 100 = -30",
      att_same_plain == -30, f"got {att_same_plain}")
check("1a.2 hetero same-sex Beautiful/Handsome forced +70 -> 70 + 30 - 100 = 0 (not +20)",
      att_same_fair == 0, f"got {att_same_fair}")
check("1a.3 NO hard ceiling: extreme synergy+beauty+admiration outlier still goes positive",
      att_same_extreme > 20, f"got {att_same_extreme}")
check("1a.4 compatible pair unpenalized (+70)", att_compat == 70, f"got {att_compat}")
check("1a.5 homosexual mismatch uses -100 penalty (-30)", att_gay_mis == -30, f"got {att_gay_mis}")
check("1a.6 Asexual AND 'Asexual / Undeveloped' both take -100 penalty",
      att_ace == -30 and att_ace_u == -30, f"ace={att_ace} ace_u={att_ace_u}")
check("1a.7 minor mask still pins to -100", att_minor == -100, f"got {att_minor}")
check("1a.8 virtues.orientation_ok & feel_words.orientation_matches handle 'Asexual / Undeveloped'",
      not virtues.orientation_ok("Asexual", "Male", "Female")
      and not virtues.orientation_ok("Asexual / Undeveloped", "Female", "Male")
      and not virtues.orientation_ok("Heterosexual", "Male", "Male")
      and virtues.orientation_ok("Heterosexual", "Male", "Female")
      and virtues.orientation_ok("Homosexual", "Male", "Male")
      and not virtues.orientation_ok("Homosexual", "Male", "Female")
      and virtues.orientation_ok("Bisexual", "Male", "Male")
      and not fw.orientation_matches("Asexual / Undeveloped", "Male", "Female"))

# ---------------------------------------------------------------------------
# 1b. taste.py: no _REDISTRIBUTE inflation on inapplicable axes for mismatched orientation
# ---------------------------------------------------------------------------
print("\n-- 1b. taste.py inapplicable-axis non-redistribution for incompatible orientation --")
buster = next((c for c in (f"ch_on_b_{i}" for i in range(400))
               if "bust" in [a for a, _, _ in T.taste_sheet(c)["axes"]]), None)
check("1b.1 found deterministic taste sheet naming 'bust'", buster is not None)
if buster:
    males = [
        mock_soul(f"on_tm_{i}", "Male", 30, "Heterosexual",
                  physique=json.dumps(phys.roll_physique(f"on_tm_{i}", "Male", 30, [])))
        for i in range(30)
    ]
    ev_hm = mock_soul(buster, "Male", 30, "Heterosexual")
    ev_au = mock_soul(buster, "Female", 30, "Asexual / Undeveloped")
    ev_hf = mock_soul(buster, "Female", 30, "Homosexual")
    ev_compat = mock_soul(buster, "Female", 30, "Heterosexual")

    T._REDISTRIBUTE = False
    off_hm = [T.taste_score(ev_hm, m) for m in males]
    off_au = [T.taste_score(ev_au, m) for m in males]
    off_hf = [T.taste_score(ev_hf, m) for m in males]
    off_compat = [T.taste_score(ev_compat, m) for m in males]
    T._REDISTRIBUTE = True
    on_hm = [T.taste_score(ev_hm, m) for m in males]
    on_au = [T.taste_score(ev_au, m) for m in males]
    on_hf = [T.taste_score(ev_hf, m) for m in males]
    on_compat = [T.taste_score(ev_compat, m) for m in males]

    check("1b.2 hetero male scoring males does NOT redistribute bust weight onto remaining axes",
          on_hm == off_hm, f"on={on_hm[:5]} off={off_hm[:5]}")
    check("1b.3 Asexual / Undeveloped scoring males does NOT redistribute bust weight",
          on_au == off_au)
    check("1b.4 homosexual female scoring males does NOT redistribute bust weight",
          on_hf == off_hf)
    check("1b.5 compatible hetero female scoring males STILL redistributes bust weight",
          (max(on_compat) - min(on_compat)) > (max(off_compat) - min(off_compat)),
          f"span on={max(on_compat)-min(on_compat)} off={max(off_compat)-min(off_compat)}")

# ---------------------------------------------------------------------------
# Live copied-world fixtures (for regard_seed, main, idle_engine, span_choice/pursuits)
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
p_info = rows("MATCH (c:Character {id: $p}) RETURN c.name, c.gender, c.dob", {"p": pid})[0]
p_name, p_gender, p_dob = p_info[0], p_info[1] or "Male", p_info[2]
opp_gender = "Female" if p_gender == "Male" else "Male"

fresh_fixtures.materialize_player_fort(conn)
fort_id = noble_travel._fort_of(pid)
today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name ORDER BY r.id LIMIT 1",
    {"f": fort_id},
)
room_id = keep_rows[0][0]
move_engine._write_both(pid, room_id)

adult_dob = datetime.date(today.year - 28, 1, 15)
minor_dob = datetime.date(today.year - 12, 1, 15)


def mk_char(cid, name, gender, dob, sexuality="Heterosexual", vis=(), hid=()):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (c:Character {id: $id, name: $n, dob: $dob, gender: $g, "
        "sexuality: $sx, health: 90, piety: 50, stress: 10, gold: 10, "
        "military_strength: 0, roles: ['Resident'], visible_traits: $vis, "
        "hidden_traits: $hid, physical_traits: [], goals: [], values: ['Brave'], "
        "voice_profile: '', physical_description: '', personality_description: 'Steady.', "
        "clothing: 'plain tunic', secret: '', is_noble: false, is_dead: false, "
        "is_placeholder: false, outlook: 50, physique: '', soul: '', "
        "serves_cid: '', council_of: '', temp_traits: '[]'})",
        {"id": cid, "n": name, "dob": dob, "g": gender, "sx": sexuality,
         "vis": list(vis), "hid": list(hid)},
    )
    move_engine._write_both(cid, room_id)


def set_edge(table, a, b, score):
    conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{table}]->(y:Character {{id: $b}}) DELETE r",
                 {"a": a, "b": b})
    conn.execute(f"MATCH (x:Character {{id: $a}}), (y:Character {{id: $b}}) "
                 f"CREATE (x)-[:{table} {{score: $s}}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


def clear_regard(a, b):
    for t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO", "ESTEEM_OF"):
        conn.execute(f"MATCH (x:Character {{id: $a}})-[r:{t}]->(y:Character {{id: $b}}) DELETE r",
                     {"a": a, "b": b})


# ---------------------------------------------------------------------------
# 1c. regard_seed.seed_default_regard orientation penalty
# ---------------------------------------------------------------------------
print("\n-- 1c. regard_seed orientation penalty --")
mk_char("on_rs_mis", "Tofa Mismatch", p_gender, adult_dob, "Heterosexual")
mk_char("on_rs_ace", "Wynn Ace", opp_gender, adult_dob, "Asexual / Undeveloped")
mk_char("on_rs_ok", "Alda Compat", opp_gender, adult_dob, "Heterosexual")
mk_char("on_rs_kid", "Pip Child", opp_gender, minor_dob, "Asexual / Undeveloped")

for cid_r, age_r in (("on_rs_mis", 28), ("on_rs_ace", 28), ("on_rs_ok", 28), ("on_rs_kid", 12)):
    clear_regard(cid_r, pid)
    regard_seed.seed_default_regard(conn, cid_r, pid, [], age_r)


def read_att(a, b):
    r = rows("MATCH (x:Character {id: $a})-[r:ATTRACTION_TO]->(y:Character {id: $b}) RETURN r.score",
             {"a": a, "b": b})
    return r[0][0] if r else None


att_rs_mis = read_att("on_rs_mis", pid)
att_rs_ace = read_att("on_rs_ace", pid)
att_rs_ok = read_att("on_rs_ok", pid)
att_rs_kid = read_att("on_rs_kid", pid)

check("1c.1 regard_seed applies -100 penalty for incompatible orientation (not +20)",
      att_rs_mis is not None and att_rs_mis <= -75, f"got {att_rs_mis}")
check("1c.2 regard_seed applies -100 penalty for 'Asexual / Undeveloped'",
      att_rs_ace is not None and att_rs_ace <= -75, f"got {att_rs_ace}")
check("1c.3 regard_seed leaves compatible adult unpenalized",
      att_rs_ok is not None and att_rs_ok >= -5, f"got {att_rs_ok}")
check("1c.4 regard_seed pins minor to -100",
      att_rs_kid == -100, f"got {att_rs_kid}")

# Check idle_engine._romance_offers Asexual / Undeveloped prefix fix
_ro_ctx = {"co_present": [{"cid": "on_rs_ok", "name": "Alda Compat", "stranger": False}],
           "people_lines": {"beside": [], "elsewhere": []}}
_no_fl_ace, _no_sk_ace = ie._romance_offers(
    conn, {"cid": "on_rs_ace"}, _ro_ctx, pid, today.toordinal() * 1440 + 600)
check("1c.5 idle_engine._romance_offers treats 'Asexual / Undeveloped' as asexual (no_seek=True)",
      _no_sk_ace is True, f"no_flirt={_no_fl_ace} no_seek={_no_sk_ace}")
check("1c.6 idle_render._orientation_line handles 'Asexual / Undeveloped'",
      "no carnal desire" in ir._orientation_line("Asexual / Undeveloped", "female").lower())

# ---------------------------------------------------------------------------
# 2. Nuanced prompt wording (feel_words, prompt_hygiene, main.py, snapshot_facts, idle_render, idle_engine)
# ---------------------------------------------------------------------------
print("\n-- 2. Nuanced prompt wording (dialogue + idle) --")
check("2a.1 compatible non-kin adult words unchanged",
      fw.approx_attraction_nuanced(35, nuanced=False) == "interested"
      and fw.approx_attraction_nuanced(72, nuanced=False) == "very attracted"
      and fw.approx_attraction_nuanced(100, nuanced=False) == "deeply infatuated"
      and ph.attraction_connection_label(nuanced=False) == "Secret Crush"
      and ph.conflicted_pull_suffix(72, immediate_kin=False, orientation_mismatch=False) == "")

_cue_ori = fw.conflicted_pull_cue(orientation_mismatch=True)
_cue_kin = fw.conflicted_pull_cue(immediate_kin=True)
_cue_both = fw.conflicted_pull_cue(immediate_kin=True, orientation_mismatch=True)
check("2a.2 nuanced +20..+59 -> appreciative wording; >= +60 -> conflicted pull + <=1 compact sentence cue (no quotes)",
      fw.approx_attraction_nuanced(35, nuanced=True) == "appreciates their looks"
      and fw.approx_attraction_nuanced(35, nuanced=True, toward_you=True) == "appreciates your looks"
      and fw.approx_attraction_nuanced(72, nuanced=True) == "conflicted pull"
      and fw.approx_attraction_nuanced(100, nuanced=True) == "conflicted pull"
      and ph.attraction_connection_label(nuanced=True) == "Conflicted Pull"
      and ph.conflicted_pull_suffix(55, orientation_mismatch=True) == ""
      and all(
          c and '"' not in c and "'" not in c and c.count(".") == 1 and len(c) <= 100
          and "tempts you" in c and "nature" in c
          for c in (_cue_ori, _cue_kin, _cue_both)
      )
      and "blood" in _cue_kin and "blood" in _cue_both,
      f"ori={_cue_ori!r} kin={_cue_kin!r}")

# Live Kuzu dialogue prompt tests via main.get_known_facts_about_others
mk_char("on_spk", "Edric Speaker", "Male", adult_dob, "Heterosexual")
mk_char("on_par", "Beorn Parent", "Male", datetime.date(today.year - 55, 1, 1), "Heterosexual")
mk_char("on_sis", "Gunnora Sister", "Female", adult_dob, "Heterosexual")
mk_char("on_man", "Osbert SameSex", "Male", adult_dob, "Heterosexual")
mk_char("on_abs_man", "Wulfstan AbsentMan", "Male", adult_dob, "Heterosexual")
mk_char("on_abs_wom", "Aethel AbsentWoman", "Female", adult_dob, "Heterosexual")
mk_char("on_wom", "Edith CompatWoman", "Female", adult_dob, "Heterosexual")
mk_char("on_kid_t", "Brictric Minor", "Female", minor_dob, "Asexual / Undeveloped")

# Link on_spk and on_sis as immediate siblings via on_par
for ch_id in ("on_spk", "on_sis"):
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
                 {"p": "on_par", "c": ch_id})
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (c)-[:IS_CHILD_OF]->(p)",
                 {"p": "on_par", "c": ch_id})

for tid_m in ("on_sis", "on_man", "on_abs_man", "on_abs_wom", "on_wom", "on_kid_t"):
    main.ensure_has_met(conn, "on_spk", tid_m)
    set_edge("OPINION_OF", "on_spk", tid_m, 25)
    set_edge("OPINION_OF", tid_m, "on_spk", 25)

# Put absent targets outside the room so they hit Connection Summary (Secret Crush vs Conflicted Pull)
other_room = rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $rid RETURN r.id ORDER BY r.id LIMIT 1",
    {"rid": room_id},
)
if other_room:
    move_engine._write_both("on_abs_man", other_room[0][0])
    move_engine._write_both("on_abs_wom", other_room[0][0])
set_edge("ATTRACTION_TO", "on_spk", "on_abs_man", 72)
set_edge("ATTRACTION_TO", "on_spk", "on_abs_wom", 72)

# Moderate band (+35)
set_edge("ATTRACTION_TO", "on_spk", "on_wom", 35)
set_edge("ATTRACTION_TO", "on_spk", "on_man", 35)
set_edge("ATTRACTION_TO", "on_man", "on_spk", 45)
set_edge("ATTRACTION_TO", "on_spk", "on_sis", 35)
set_edge("ATTRACTION_TO", "on_spk", "on_kid_t", 75)

_, all_npcs = main.fetch_characters(conn)
npc_map = {n["id"]: n for n in all_npcs}
spk_dict = npc_map["on_spk"]
pres_list = [npc_map[x] for x in ("on_spk", "on_wom", "on_man", "on_sis", "on_kid_t")]

heart_mod = []
kf_mod, _ = main.get_known_facts_about_others(conn, spk_dict, pres_list, heart_out=heart_mod)
h_mod = {row[0]: (row[1], row[2] or "") for row in heart_mod}

check("2b.1 dialogue (+35): compatible woman keeps '+35 (interested)'",
      "+35 (interested)" in h_mod["Edith CompatWoman"][0], h_mod.get("Edith CompatWoman"))
check("2b.2 dialogue (+35): same-sex man renders '+35 (appreciates their looks)' (no 'interested')",
      "+35 (appreciates their looks)" in h_mod["Osbert SameSex"][0]
      and "(interested)" not in h_mod["Osbert SameSex"][0]
      and "tempts you" not in h_mod["Osbert SameSex"][0],
      h_mod.get("Osbert SameSex"))
check("2b.3 dialogue (+35): perceived read from straight same-sex man never says '(interested)'",
      "(interested)" not in h_mod["Osbert SameSex"][1]
      and "(very attracted)" not in h_mod["Osbert SameSex"][1],
      h_mod.get("Osbert SameSex"))
check("2b.4 dialogue (+35): adult sister renders '+35 (appreciates their looks)' (no 'interested')",
      "+35 (appreciates their looks)" in h_mod["Gunnora Sister"][0]
      and "(interested)" not in h_mod["Gunnora Sister"][0],
      h_mod.get("Gunnora Sister"))
check("2b.5 dialogue: minor target hides Attraction & conflicted cue completely",
      "Attraction:" not in h_mod["Brictric Minor"][0]
      and "tempts you" not in h_mod["Brictric Minor"][0],
      h_mod.get("Brictric Minor"))
check("2b.6 dialogue connection summary: same-sex >=60 -> 'Conflicted Pull', compatible -> 'Secret Crush'",
      "Wulfstan AbsentMan:" in kf_mod
      and "Conflicted Pull" in kf_mod.split("Wulfstan AbsentMan:", 1)[1].splitlines()[0]
      and "Secret Crush" not in kf_mod.split("Wulfstan AbsentMan:", 1)[1].splitlines()[0]
      and "Aethel AbsentWoman:" in kf_mod
      and "Secret Crush" in kf_mod.split("Aethel AbsentWoman:", 1)[1].splitlines()[0],
      "absent summary check")

# High band (+72)
set_edge("ATTRACTION_TO", "on_spk", "on_wom", 72)
set_edge("ATTRACTION_TO", "on_spk", "on_man", 72)
set_edge("ATTRACTION_TO", "on_sis", "on_spk", 72)
set_edge("ATTRACTION_TO", "on_spk", "on_sis", 72)

heart_hi = []
main.get_known_facts_about_others(conn, spk_dict, pres_list, heart_out=heart_hi)
h_hi = {row[0]: (row[1], row[2] or "") for row in heart_hi}

check("2b.7 dialogue (+72): compatible woman keeps '+72 (very attracted)' without conflicted cue",
      "+72 (very attracted)" in h_hi["Edith CompatWoman"][0]
      and "tempts you" not in h_hi["Edith CompatWoman"][0],
      h_hi.get("Edith CompatWoman"))
check("2b.8 dialogue (+72): same-sex man renders '+72 (conflicted pull)' + 1-sentence nature cue",
      "+72 (conflicted pull)" in h_hi["Osbert SameSex"][0]
      and "cuts against your nature" in h_hi["Osbert SameSex"][0]
      and "(very attracted)" not in h_hi["Osbert SameSex"][0],
      h_hi.get("Osbert SameSex"))
check("2b.9 dialogue (+72): adult sister renders '+72 (conflicted pull)' + blood/nature cue",
      "+72 (conflicted pull)" in h_hi["Gunnora Sister"][0]
      and "blood and nature forbid it" in h_hi["Gunnora Sister"][0]
      and "(very attracted)" not in h_hi["Gunnora Sister"][0],
      h_hi.get("Gunnora Sister"))

# Idle pipeline: snapshot_facts + idle_render (incompatible orientation, kin, lord, flame, minor)
bulk = sf.gather(conn, "on_spk", ["on_wom", "on_man", "on_sis", "on_kid_t", pid])
set_edge("ATTRACTION_TO", "on_spk", "on_man", 35)
set_edge("ATTRACTION_TO", "on_spk", "on_wom", 35)
bulk_mod = sf.gather(conn, "on_spk", ["on_wom", "on_man", "on_sis", "on_kid_t", pid])

_base_ctx_args = dict(
    me="on_spk", member={"cid": "on_spk", "rank": "low", "gender": "Male", "traits": []},
    my_noble=False, my_age=28, today=today,
    kin_all=[{"cid": "on_sis", "name": "Gunnora Sister", "tie": "sister"}],
    spouse=None, friends=[], lover=None, grudge=None,
    flames=[{"cid": "on_sis", "name": "Gunnora Sister", "conflicted": True},
            {"cid": "on_wom", "name": "Edith CompatWoman"}],
    else_order=[],
    co_present=[
        {"cid": "on_wom", "name": "Edith CompatWoman", "shown": "Edith CompatWoman", "stranger": False},
        {"cid": "on_man", "name": "Osbert SameSex", "shown": "Osbert SameSex", "stranger": False},
        {"cid": "on_sis", "name": "Gunnora Sister", "shown": "Gunnora Sister", "stranger": False},
        {"cid": "on_kid_t", "name": "Brictric Minor", "shown": "Brictric Minor", "stranger": False},
    ],
    co_tiers={"on_wom": 2, "on_man": 2, "on_sis": 2, "on_kid_t": 2},
    guest_ages={"on_wom": 28, "on_man": 28, "on_sis": 28, "on_kid_t": 12},
    roster_by_cid={}, locations={}, riders=set(), away_cids=set(), overrides={}, busy=set(),
    activity_of=lambda m: None, asleep_of=lambda m: False,
    player_id=pid, player_name=p_name, player_beside=True, player_audience=False,
    opinion_of_player=20, fear_of_player=10, player_grudge=False,
    attraction_to_player=72, player_gender="Male", player_title="Count", player_age=30,
)
pl_res = sf.build_people_lines(bulk_mod, **_base_ctx_args)
idle_ctx = {
    "cid": "on_spk", "name": "Edric Speaker", "sex": "Male", "age": 28,
    "sexuality": "Heterosexual", "role": "resident", "rank_word": "a commoner",
    "clock": {"hhmm": "2:00 PM", "phase": "afternoon", "hour": 14},
    "world_date": "1 January 1066", "room_name": "Great Hall", "keep_name": "Keep",
    "people_lines": pl_res, "player_co_present": True,
}
rendered_idle = ir.render(idle_ctx)
by_line = {
    nm: next((ln for ln in rendered_idle.splitlines() if ln.startswith(f"- {nm}")), "")
    for nm in ("Edith CompatWoman", "Osbert SameSex", "Gunnora Sister", "Brictric Minor", p_name)
}

check("2c.1 idle: compatible adult woman keeps 'desire: interested' & 'you are drawn to them'",
      "desire: interested" in by_line["Edith CompatWoman"]
      and "you are drawn to them" in by_line["Edith CompatWoman"],
      by_line["Edith CompatWoman"])
check("2c.2 idle: same-sex man (+35) renders 'attraction: appreciates their looks' (no 'desire: interested')",
      "attraction: appreciates their looks" in by_line["Osbert SameSex"]
      and "desire: interested" not in by_line["Osbert SameSex"]
      and "their desire for you: interested" not in by_line["Osbert SameSex"],
      by_line["Osbert SameSex"])
check("2c.3 idle: adult sister (+72) renders 'attraction: conflicted pull', conflicted flame & 1-sentence cue",
      "attraction: conflicted pull" in by_line["Gunnora Sister"]
      and "a conflicted pull draws you to them" in by_line["Gunnora Sister"]
      and "blood and nature forbid it" in by_line["Gunnora Sister"]
      and "desire: very attracted" not in by_line["Gunnora Sister"],
      by_line["Gunnora Sister"])
check("2c.4 idle: same-sex lord (+72) renders 'attraction: conflicted pull' + nature cue",
      "attraction: conflicted pull" in by_line[p_name]
      and "cuts against your nature" in by_line[p_name]
      and "desire: very attracted" not in by_line[p_name],
      by_line[p_name])
check("2c.5 idle: minor hides desire/attraction/cue completely",
      "desire:" not in by_line["Brictric Minor"]
      and "attraction:" not in by_line["Brictric Minor"]
      and "tempts you" not in by_line["Brictric Minor"],
      by_line["Brictric Minor"])

# Live idle_engine._snapshot_context flames nuance check:
#   on_man (same-sex, att=55) excluded from flames (< 60);
#   on_sis (adult kin, att=72) included with conflicted=True and skipped by mechanical `flame`;
#   on_wom (compatible, att=55) included non-conflicted and chosen as `flame`.
set_edge("ATTRACTION_TO", "on_spk", "on_man", 55)
set_edge("ATTRACTION_TO", "on_spk", "on_sis", 72)
set_edge("ATTRACTION_TO", "on_spk", "on_wom", 55)
_fl_roster = [
    {"cid": "on_spk", "name": "Edric Speaker", "gender": "Male", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
    {"cid": "on_man", "name": "Osbert SameSex", "gender": "Male", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
    {"cid": "on_sis", "name": "Gunnora Sister", "gender": "Female", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
    {"cid": "on_wom", "name": "Edith CompatWoman", "gender": "Female", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
]
_fl_locs = {m["cid"]: room_id for m in _fl_roster}
_fl_locs[pid] = room_id
_snap_fl = ie._snapshot_context(
    conn, fort_id, _fl_roster[0], _fl_roster, _fl_locs, pid, today.toordinal() * 1440 + 600)
_fl_by_id = {f["cid"]: f for f in (_snap_fl.get("flames") or ())}
check("2c.6 idle_engine flames: same-sex +55 excluded, adult kin +72 conflicted=True, compat +55 direct & mechanical flame",
      "on_man" not in _fl_by_id
      and _fl_by_id.get("on_sis", {}).get("conflicted") is True
      and "on_wom" in _fl_by_id and not _fl_by_id["on_wom"].get("conflicted")
      and (_snap_fl.get("flame") or {}).get("cid") == "on_wom",
      f"flames={_snap_fl.get('flames')} flame={_snap_fl.get('flame')}")

# Blocker 2 regression: IS_PARENT_OF-only adult sibling (no IS_CHILD_OF edge)
# must still be detected by idle_engine._kin_in_fort -> nuanced flames & idle_render.
mk_char("on_par2", "Leofric ParentOnly", "Male", datetime.date(today.year - 55, 1, 1), "Heterosexual")
mk_char("on_sib_a", "Cuthbert SibA", "Male", adult_dob, "Heterosexual")
mk_char("on_sib_b", "Hilda SibB", "Female", adult_dob, "Heterosexual")
for _ch_p in ("on_sib_a", "on_sib_b"):
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
                 {"p": "on_par2", "c": _ch_p})
main.ensure_has_met(conn, "on_sib_a", "on_sib_b")
set_edge("OPINION_OF", "on_sib_a", "on_sib_b", 25)
set_edge("ATTRACTION_TO", "on_sib_a", "on_sib_b", 72)
_po_roster = [
    {"cid": "on_sib_a", "name": "Cuthbert SibA", "gender": "Male", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
    {"cid": "on_sib_b", "name": "Hilda SibB", "gender": "Female", "age": 28, "dob": adult_dob,
     "roles": ["Resident"], "role_key": None, "rank": "low", "traits": set()},
]
_po_locs = {"on_sib_a": room_id, "on_sib_b": room_id, pid: room_id}
_po_kin = ie._kin_in_fort(conn, "on_sib_a", sf.EVERYONE)
_po_snap = ie._snapshot_context(
    conn, fort_id, _po_roster[0], _po_roster, _po_locs, pid, today.toordinal() * 1440 + 600)
_po_txt = ir.render(_po_snap)
_po_ln = next((ln for ln in _po_txt.splitlines() if ln.startswith("- Hilda SibB")), "")
_po_fl = {f["cid"]: f for f in (_po_snap.get("flames") or ())}
check("2c.7 IS_PARENT_OF-only adult sibling gets kin tie, conflicted flame & nuanced idle wording",
      any(k["cid"] == "on_sib_b" and k.get("tie") == "sister" for k in _po_kin)
      and _po_fl.get("on_sib_b", {}).get("conflicted") is True
      and _po_snap.get("flame") is None
      and "attraction: conflicted pull" in _po_ln
      and "a conflicted pull draws you to them" in _po_ln
      and "blood and nature forbid it" in _po_ln
      and "desire: very attracted" not in _po_ln,
      f"kin={_po_kin} fl={_po_fl} ln={_po_ln!r}")

# ---------------------------------------------------------------------------
# 3. Span flirt adult blood-kin threshold (span_choice.menu_for + span_pursuits)
# ---------------------------------------------------------------------------
print("\n-- 3. Span flirt adult blood-kin thresholds --")
mk_char("on_sp_ord", "Ord Actor", "Male", adult_dob, "Heterosexual", vis=["Honest"], hid=[])
mk_char("on_sp_lus", "Lust Actor", "Male", adult_dob, "Heterosexual", vis=["Lustful"], hid=[])
mk_char("on_sp_dev", "Dev Actor", "Male", adult_dob, "Heterosexual", vis=["Honest"], hid=["Deviant"])
mk_char("on_sp_min_act", "Young Actor", "Male", minor_dob, "Asexual / Undeveloped", vis=["Lustful"], hid=["Deviant"])
mk_char("on_sp_parent", "Span Parent", "Male", datetime.date(today.year - 55, 1, 1), "Heterosexual")
mk_char("on_sp_kin", "Adult Kin", "Female", adult_dob, "Heterosexual")
mk_char("on_sp_nonkin", "Adult NonKin", "Female", adult_dob, "Heterosexual")
mk_char("on_sp_minkin", "Minor Kin", "Female", minor_dob, "Asexual / Undeveloped")

for ch_id in ("on_sp_ord", "on_sp_lus", "on_sp_dev", "on_sp_min_act", "on_sp_kin", "on_sp_minkin"):
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
                 {"p": "on_sp_parent", "c": ch_id})
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (c)-[:IS_CHILD_OF]->(p)",
                 {"p": "on_sp_parent", "c": ch_id})

_league = ["on_sp_ord", "on_sp_lus", "on_sp_dev", "on_sp_min_act",
           "on_sp_kin", "on_sp_nonkin", "on_sp_minkin"]
for act_id in ("on_sp_ord", "on_sp_lus", "on_sp_dev", "on_sp_min_act"):
    for tgt_id in ("on_sp_kin", "on_sp_nonkin", "on_sp_minkin"):
        main.ensure_has_met(conn, act_id, tgt_id)


def flirt_targets_of(actor_id):
    menu = span_choice.menu_for(
        conn, actor_id, {"id": "spn_on_test", "days": 7, "fort_id": fort_id},
        league_cids=_league, lord_id=pid,
    )
    item = next((m for m in menu if m.get("id") == "flirt"), None)
    return {p[0] for p in (item.get("people") or ())} if item else set()


# Ordinary actor: non-kin >= 20 included; adult kin <= 60 excluded, > 60 included
set_edge("ATTRACTION_TO", "on_sp_ord", "on_sp_nonkin", 20)
set_edge("ATTRACTION_TO", "on_sp_ord", "on_sp_kin", 60)
set_edge("ATTRACTION_TO", "on_sp_ord", "on_sp_minkin", 100)
ft_ord_60 = flirt_targets_of("on_sp_ord")
check("3.1 ordinary actor: non-kin at 20 included, adult kin at 60 excluded, minor kin barred",
      "on_sp_nonkin" in ft_ord_60
      and "on_sp_kin" not in ft_ord_60
      and "on_sp_minkin" not in ft_ord_60, str(ft_ord_60))

set_edge("ATTRACTION_TO", "on_sp_ord", "on_sp_kin", 61)
ft_ord_61 = flirt_targets_of("on_sp_ord")
check("3.2 ordinary actor: adult blood kin at 61 (> 60) INCLUDED",
      "on_sp_kin" in ft_ord_61 and "on_sp_minkin" not in ft_ord_61, str(ft_ord_61))

# Lustful actor: adult blood kin 19 excluded, 20 included; minor kin at 100 still barred
set_edge("ATTRACTION_TO", "on_sp_lus", "on_sp_kin", 19)
set_edge("ATTRACTION_TO", "on_sp_lus", "on_sp_minkin", 100)
ft_lus_19 = flirt_targets_of("on_sp_lus")
set_edge("ATTRACTION_TO", "on_sp_lus", "on_sp_kin", 20)
ft_lus_20 = flirt_targets_of("on_sp_lus")
check("3.3 Lustful actor: adult blood kin 19 excluded, 20 included; minor kin ALWAYS barred",
      "on_sp_kin" not in ft_lus_19
      and "on_sp_kin" in ft_lus_20
      and "on_sp_minkin" not in ft_lus_20,
      f"at19={ft_lus_19} at20={ft_lus_20}")

# Deviant (hidden_traits) actor: adult blood kin 19 excluded, 20 included; minor kin barred
set_edge("ATTRACTION_TO", "on_sp_dev", "on_sp_kin", 19)
set_edge("ATTRACTION_TO", "on_sp_dev", "on_sp_minkin", 100)
ft_dev_19 = flirt_targets_of("on_sp_dev")
set_edge("ATTRACTION_TO", "on_sp_dev", "on_sp_kin", 20)
ft_dev_20 = flirt_targets_of("on_sp_dev")
check("3.4 Deviant (hidden_traits) actor: adult blood kin 19 excluded, 20 included; minor kin barred",
      "on_sp_kin" not in ft_dev_19
      and "on_sp_kin" in ft_dev_20
      and "on_sp_minkin" not in ft_dev_20,
      f"at19={ft_dev_19} at20={ft_dev_20}")

# Minor actor (even with Lustful + Deviant and att=100): ALWAYS barred
set_edge("ATTRACTION_TO", "on_sp_min_act", "on_sp_kin", 100)
set_edge("ATTRACTION_TO", "on_sp_min_act", "on_sp_nonkin", 100)
ft_min_act = flirt_targets_of("on_sp_min_act")
check("3.5 minor actor (even Lustful+Deviant, att=100) NEVER offered flirt",
      ft_min_act == set(), str(ft_min_act))

# Downstream span_pursuits verification: adult blood kin NOT silently blocked; minor kin IS blocked
check("3.6 span_pursuits._romance_blocked allows eligible adult blood kin and blocks minor kin",
      not span_pursuits._romance_blocked(conn, "on_sp_ord", "on_sp_kin")
      and span_pursuits._romance_blocked(conn, "on_sp_ord", "on_sp_minkin")
      and span_pursuits._romance_blocked(conn, "on_sp_min_act", "on_sp_kin"))

_span_stub = {
    "id": "spn_on_exec", "days": 7, "fort_id": fort_id, "lord_id": pid,
    "start_day": today.toordinal(), "day_ord": today.toordinal() + 1,
    "now_min": (today.toordinal() + 1) * 1440 + 600,
    "edge_caps": {}, "beats": [], "news": [],
}
_res_adult_kin = span_pursuits.resolve_beat(
    conn, _span_stub, "on_sp_ord", 0, 1, pursuit="flirt", target="on_sp_kin",
)
_res_minor_kin = span_pursuits.resolve_beat(
    conn, _span_stub, "on_sp_lus", 0, 1, pursuit="flirt", target="on_sp_minkin",
)
check("3.7 span_pursuits.resolve_beat runs flirt for eligible adult blood kin and bars minor kin",
      not _res_adult_kin.get("skipped")
      and _res_minor_kin.get("skipped") is True
      and _res_minor_kin.get("reason") == "romance barred",
      f"adult={_res_adult_kin.get('skipped')}/{_res_adult_kin.get('reason')} "
      f"minor={_res_minor_kin.get('skipped')}/{_res_minor_kin.get('reason')}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
