"""Offline probe for Epic 3 Wave 1C: Idle Reach Pinning, Poison-Plot Recruits,
Child/Court Hygiene, Pronouns/Truncation, Unified Meal Clock & Thread Cleanup.

Runs on a COPY of the world via run_probes.py (never opens the live DB):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe idle_reach_plots_probe
"""
import datetime
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main                                        # noqa: E402
from db import ages                                # noqa: E402
from db import current_thread as ct                # noqa: E402
from db import drama_engine as de                  # noqa: E402
from db import idle_engine as ie                   # noqa: E402
from db import idle_render as ir                   # noqa: E402
from db import justice_engine as je                # noqa: E402
from db import plot_keep as pk                     # noqa: E402
from db import plots                               # noqa: E402
from db import snapshot_facts as sf                # noqa: E402
from db.drama_probe import pick_fort               # noqa: E402
from db.placeholder_generator import insert_placeholder_char  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
fort, _staff = pick_fort(conn)
assert fort, "no staffed fort in this world"
PID = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0][0]
NOW = (de.now_abs(conn) // 1440) * 1440 + 10 * 60 + 15   # 10:15 AM
TODAY = de.date_of_abs(NOW)
REL = (rows("MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id LIMIT 1") or [["rel_catholic"]])[0][0]
KEEP_SID = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1", {"f": fort})[0][0]
BY_ROLE, _CH = ie._castle_pools(conn, fort)
HALL = BY_ROLE["great_hall"][0]
OTHER_ROOM = next((r[0] for r in rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' AND r.id <> $h RETURN r.id ORDER BY r.id LIMIT 1", {"f": fort, "h": HALL})), HALL)


def mint_char(cid, name, dob, gender="Male", *, noble=False, roles=None, traits=None, loc_id=KEEP_SID):
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        insert_placeholder_char(
            conn, cid, name, dob, gender, is_noble=noble,
            roles=roles or ["Resident", "Household", "Courtier"],
            visible_traits=traits or ["Patient"], religion_id=REL)
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false, c.home_id = $f",
                     {"id": cid, "f": fort})
        conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"id": cid, "l": loc_id})
    return cid


def set_op(a, b, score):
    conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                 {"a": a, "b": b, "s": int(score)})


# ===========================================================================
# 1. Pinning YOUR NOTE & YOUR PLOT targets + Dossier + Workplaces + Town Reach + seek_company
# ===========================================================================
print("\n--- 1: Pinning, Plot Dossier, Officer Workplace, Town Reach & seek_company ---")
bohemond = mint_char("ch_irp_bohemond", "Bohemond de Vere", datetime.date(1038, 3, 4), "Male", noble=True)
oswin = mint_char("ch_irp_oswin", "Oswin de Vere", datetime.date(1024, 5, 6), "Male", noble=True)
crowd_cids = []
for i in range(8):
    c = mint_char(f"ch_irp_crowd_{i}", f"Hamo Crowd{i}", datetime.date(1035, 1, 10 + i), "Male")
    set_op(bohemond, c, 80 - i)
    crowd_cids.append(c)
set_op(bohemond, oswin, 0)
ie._write_plan_note(conn, bohemond, "I must speak privately with Uncle Oswin before vespers.", NOW, kind="aim")

roster = de._load_roster(conn, fort)
bo_mem = next(m for m in roster if m["cid"] == bohemond)
locs = {m["cid"]: OTHER_ROOM for m in roster}
locs[bohemond] = HALL
locs[oswin] = HALL
for c in crowd_cids:
    locs[c] = HALL
locs[PID] = OTHER_ROOM

ctx_beside = ie._snapshot_context(conn, fort, bo_mem, roster, locs, PID, NOW)
beside_cids = [p["cid"] for p in ctx_beside["people_lines"]["beside"]]
check("R1a YOUR NOTE target (Oswin) is pinned into THE PEOPLE BESIDE YOU (cap 6) ahead of higher-opinion crowd",
      oswin in beside_cids and len([p for p in ctx_beside["people_lines"]["beside"] if not p.get("is_lord")]) == 6,
      f"beside={beside_cids}")

locs[oswin] = OTHER_ROOM
ctx_else = ie._snapshot_context(conn, fort, bo_mem, roster, locs, PID, NOW)
else_cids = [p["cid"] for p in ctx_else["people_lines"]["elsewhere"]]
check("R1b YOUR NOTE target (Oswin) is pinned at head of people & ELSEWHERE WITHIN REACH",
      oswin in [p["cid"] for p in ctx_else["people"]] and else_cids[:1] == [oswin],
      f"else_head={else_cids[:3]}")

# Plot target 1-line dossier (words only, zero digits)
set_op(bohemond, oswin, -55)
raw_plot = {"plot_id": "plt_irp_1", "my_role": "leader", "my_job": "hand", "kind": "kill",
            "aim": "poison", "state": "brewing", "leader_id": bohemond, "target_id": oswin,
            "recruits": [], "supporter_count_word": "no quiet backers yet", "ripeness_word": "newly laid",
            "is_ripe": False, "missing_need": "needs someone near the cup or kitchen",
            "odds_word": "slim", "risk_word": "well-kept", "can_strike": False, "strike_mode": "not_ripe"}
yp, _ = sf.format_your_plot(conn, bohemond, raw_plot, {})
rendered_plot = ir.render({"name": "Bohemond de Vere", "age": 28, "sex": "Male", "plot": yp})
plot_sec = rendered_plot.split("YOUR PLOT\n", 1)[1].split("\n\n", 1)[0] if "YOUR PLOT\n" in rendered_plot else ""
check("R1c YOUR PLOT includes 1-line target dossier (role, home, opinion) with zero digits",
      isinstance(yp.get("target_dossier"), dict)
      and "About " in plot_sec and "your regard:" in plot_sec and not re.search(r"\d", plot_sec),
      plot_sec)

# Officer workplace always in WHERE YOUR FEET CAN TAKE YOU
steward = mint_char("ch_irp_steward", "Giles Steward", datetime.date(1030, 4, 2), "Male",
                    roles=["Resident", "Household", "Steward"])
counting_rid = (BY_ROLE.get("counting") or [None])[0]
if not counting_rid:
    counting_rid = f"loc_irp_counting_{fort}"
    conn.execute(
        "CREATE (l:LocationNode {id: $id, name: 'Counting House', type: 'Room', blob: $b, "
        "polygon: '', footprint: '', visual_buildings: '', visual_roads: ''})",
        {"id": counting_rid, "b": json.dumps({"room_role": "counting", "privacy": 0})})
    conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)",
                 {"s": KEEP_SID, "r": counting_rid})
    ie._CASTLE_POOLS_CACHE.clear() if hasattr(ie, "_CASTLE_POOLS_CACHE") else None
roster2 = de._load_roster(conn, fort)
st_mem = next(m for m in roster2 if m["cid"] == steward)
locs[steward] = HALL
main.character_locations[steward] = HALL
ctx_st = ie._snapshot_context(conn, fort, st_mem, roster2, locs, PID, NOW)
wp_rid_chk, wp_nm_chk = ie._officer_workplace_room(conn, fort, steward, "steward")
res_wp_id, res_wp_nm = ie._resolve_place_named(conn, steward, wp_nm_chk or "Counting House")
check("R1d Officer workplace (Counting House) is guaranteed in WHERE YOUR FEET CAN TAKE YOU & resolves",
      bool(wp_rid_chk and wp_nm_chk)
      and wp_nm_chk in (ctx_st.get("reach") or [])
      and res_wp_id == wp_rid_chk,
      f"wp={(wp_rid_chk, wp_nm_chk)} reach={ctx_st.get('reach')}")

# Town-away WHERE YOUR FEET CAN TAKE YOU
town_rows = rows(
    "MATCH (t:LocationNode)-[:CONTAINS]->(st:LocationNode) "
    "WHERE t.type IN ['Settlement', 'Village'] AND st.type = 'Structure' "
    "RETURN DISTINCT t.id, t.name ORDER BY t.id LIMIT 1") or rows(
    "MATCH (t:LocationNode) WHERE t.type IN ['Settlement', 'Village'] RETURN t.id, t.name ORDER BY t.id LIMIT 1")
if town_rows:
    town_id = town_rows[0][0]
    t_locs = {bohemond: town_id, PID: town_id}
    t_ctx = ie._town_ctx(dict(ctx_beside, held=False), town_id, {bohemond}, {bohemond}, t_locs, PID, conn=conn)
    check("R1e Town-away idle_decide populates WHERE YOUR FEET CAN TAKE YOU",
          bool(t_ctx.get("reach_rows")) and bool(t_ctx.get("reach")),
          f"town={town_id} reach={t_ctx.get('reach')}")
else:
    check("R1e (no town in world)", True)

# seek_company honours explicit resolve room + IDLE_STATIC_RULES has seek_person resolve rule
orig_tv = ie._turn_venue
orig_bg = ie._begin_goto
goto_log = []
ie._turn_venue = lambda *a, **k: OTHER_ROOM
ie._begin_goto = lambda c, f, ci, nm, dest, dnm, loc, now, **kw: (goto_log.append((dest, dnm)) or "goto:begin")
try:
    locs_sc = dict(locs, **{bohemond: OTHER_ROOM})
    dec_sc = {"intent": "seek_company", "target": None,
              "resolve": {"place": "Great Hall", "room_id": HALL, "here": False, "minutes": 60, "because": "company"},
              "doing": "", "reasoning": "go to hall", "opening": None, "note_to_self": None}
    ie._execute(conn, fort, {**ctx_beside, "room": OTHER_ROOM, "room_name": "Other"}, dec_sc, locs_sc, PID, [])
finally:
    ie._turn_venue = orig_tv
    ie._begin_goto = orig_bg
check("R1f seek_company honours explicit resolve room (Great Hall) instead of _turn_venue override",
      bool(goto_log) and goto_log[0][0] == HALL, f"goto_log={goto_log}")
check("R1g IDLE_STATIC_RULES clarifies leaving resolve null for seek_person",
      "Leave resolve null when using seek_person" in ie.IDLE_STATIC_RULES)


# ===========================================================================
# 2. Poison-plot kitchen-staff reservation, loyal lover/spouse filter, adult targets
# ===========================================================================
print("\n--- 2: Poison-Plot Kitchen Reservation, Lover Exclusion & Adult Targets ---")
leader = mint_char("ch_irp_ldr", "Tofa Plotter", datetime.date(1036, 2, 1), "Female", traits=["Deceitful", "Ambitious"])
victim = mint_char("ch_irp_vic", "Simon Mark", datetime.date(1034, 7, 1), "Male")
child7 = mint_char("ch_irp_kid7", "Nesta Child", datetime.date(1059, 6, 1), "Female")
cook1 = mint_char("ch_irp_cook1", "Edith Cook", datetime.date(1032, 3, 3), "Female",
                  roles=["Resident", "Household", "Cook"])
butler1 = mint_char("ch_irp_but1", "Wulf Butler", datetime.date(1031, 4, 4), "Male",
                    roles=["Resident", "Household", "Butler"])
loyal_lover = mint_char("ch_irp_lover", "Gwerful Lover", datetime.date(1037, 8, 8), "Female")
hostile_sp = mint_char("ch_irp_hsp", "Hilda Estranged", datetime.date(1035, 9, 9), "Female")

conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_LOVER]->(b)",
             {"a": victim, "b": loyal_lover})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
             {"a": victim, "b": hostile_sp})
set_op(leader, victim, -75)
set_op(leader, child7, -90)
for c in crowd_cids[:5]:
    set_op(c, leader, 90); set_op(c, victim, -60)
set_op(loyal_lover, leader, 95); set_op(loyal_lover, victim, 50)
set_op(hostile_sp, leader, 40); set_op(hostile_sp, victim, -60)
set_op(cook1, leader, 10); set_op(cook1, victim, 0)
set_op(butler1, leader, 5); set_op(butler1, victim, 0)

cands_tgt = pk.candidate_targets_for(conn, fort, leader, {"co_present": [], "people": []}, player_id=PID)
tgt_ids = [t["cid"] for t in cands_tgt]
check("R2a candidate_targets_for excludes minors (<16) while keeping adult grudge target",
      child7 not in tgt_ids and victim in tgt_ids, f"tgt_ids={tgt_ids[:6]}")

stub_plot = {"id": "plt_irp_poison", "kind": "kill", "aim": "poison", "leader_id": leader,
             "target_id": victim, "court_id": fort, "detail": json.dumps({"c2_plot": True})}
recs = pk.recruitable_candidates(conn, fort, stub_plot, [{"cid": leader, "role": "leader", "job": "hand"}],
                                 {}, PID, NOW)
top4 = recs[:4]
top4_food = [r for r in top4 if r["job"] == "food"]
all_rec_ids = [r["cid"] for r in recs]
check("R2b Poison recruitable_candidates reserves 2 key_jobs (food) slots in top-4",
      len(top4_food) >= 2 and len(top4) == 4, f"top4={[(r['name'], r['job']) for r in top4]}")
check("R2c Loyal lover/spouse (op_tgt >= 25) is excluded; hostile spouse (op_tgt < 25) stays eligible",
      loyal_lover not in all_rec_ids and hostile_sp in all_rec_ids,
      f"lover_in={loyal_lover in all_rec_ids} hostile_in={hostile_sp in all_rec_ids}")


# ===========================================================================
# 3. Child & Court Hygiene + Pronoun/Truncation Cleanup
# ===========================================================================
print("\n--- 3: Court Oath Minors, Child Labels, Desire Fence, Pronouns, Truncation & Gossip ---")
accused = mint_char("ch_irp_acc", "Wulfric Accused", datetime.date(1033, 1, 1), "Male", loc_id=HALL)
infant0 = mint_char("ch_irp_inf0", "Sarra Babe", datetime.date(1065, 11, 1), "Female", loc_id=HALL)
toddler4 = mint_char("ch_irp_tod4", "Sebbi Tot", datetime.date(1061, 6, 1), "Male", loc_id=HALL)
teen15 = mint_char("ch_irp_t15", "Aldred Youth", datetime.date(1050, 9, 1), "Male", loc_id=HALL)
adult28 = mint_char("ch_irp_ad28", "Godwin Adult", datetime.date(1038, 1, 1), "Male", loc_id=HALL)
for ch_id in (infant0, toddler4, teen15, adult28):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)",
                 {"a": accused, "b": ch_id})
case_id = je.mint_case(conn, "irp_oath", "theft", accused_id=accused, victim_id=victim,
                       county_id="", court="moot", minted_minute=NOW, state="grievance")
je._set_case(conn, case_id, state="bound_over")
o_cands = je.oath_candidates(conn, je.case_of(conn, case_id))
co_res = je.canvass_oath(conn, case_id, toddler4)
check("R3a oath_candidates bars age-0 infant, age-4 toddler, age-15 minor; keeps adult; canvass_oath refuses minor",
      infant0 not in o_cands and toddler4 not in o_cands and teen15 not in o_cands
      and adult28 in o_cands and co_res.get("ok") is False,
      f"o_cands={o_cands[:8]} co_res={co_res}")

# Child labels, minor-only desire suppression (adult kin keeps desire!), female ruler & officer pronouns, family fix
p_inf = {"cid": "c1", "name": "Sarra", "shown": "Sarra", "age": 1, "age_word": "an infant", "sex": "Female",
         "feel": {"opinion": "indifferent", "attraction": "interested"}, "ties": [], "known": []}
p_boy = {"cid": "c2", "name": "Sebbi", "shown": "Sebbi", "age": 4, "age_word": "four", "sex": "Male",
         "feel": {"opinion": "friendly / warm", "attraction": "interested"}, "ties": [], "known": []}
p_kin = {"cid": "c3", "name": "Oswin", "shown": "Oswin", "age": 34, "age_word": "thirty-four", "sex": "Male",
         "feel": {"opinion": "friendly / warm", "attraction": "interested"},
         "ties": [{"kind": "kin", "word": "brother"}], "known": []}
p_fem_off = {"cid": "c4", "name": "Aelgifu", "shown": "Aelgifu", "age": 30, "age_word": "about thirty",
             "sex": "Female", "activity": "At his letters", "posture": "sitting",
             "feel": {"opinion": "indifferent"}, "ties": [], "known": []}
p_duchess = {"cid": "p_lord", "name": "Judith", "shown": "Judith", "is_lord": True,
             "sex": "Female", "player_title": "Duchess", "station": "the Duchess",
             "rank_rel": "outranks you", "ties": [{"kind": "lord", "word": "your lady"}],
             "feel": {"opinion": "friendly / warm", "fear": "indifferent"},
             "holding_an_audience": True, "known": []}
long_nat = "*sighs heavily* " + "She keeps her counsel close and watches every door in the castle. " * 6
long_mem = "*leans forward and narrows eyes* " + "Meet me by the chapel well after compline, and bring the tallies. " * 4
r_txt = ir.render({
    "name": "Goda Reeve", "age": 32, "sex": "Female", "role": "family", "rank_word": "a commoner",
    "is_noble": False, "duty": "Mixing his simples",
    "player_gender": "Female", "player_title": "Duchess", "player_co_present": False,
    "personality": long_nat,
    "memories_recent": [{"text": long_mem, "count": 1}],
    "people_lines": {"beside": [p_inf, p_boy, p_kin, p_fem_off], "elsewhere": [p_duchess]},
    "gossip_offers": [{"listener_cid": "c4", "listener_name": "Aelgifu", "deed_id": "d_wed",
                       "line": "1066 · Simon de Vere wed Judith · 24 guests"}],
    "plot_choices": ("sell_secret_letter",),
    "plot_targets": {"sell_secret_letter": [{"cid": "b1", "shown": "Lord Hale", "victim_shown": "the Duchess",
                                             "secret_count": 0}]},
})
inf_line = next(l for l in r_txt.splitlines() if "Sarra" in l)
boy_line = next(l for l in r_txt.splitlines() if "Sebbi" in l)
kin_line = next(l for l in r_txt.splitlines() if "Oswin" in l)
off_line = next(l for l in r_txt.splitlines() if "Aelgifu" in l)
nat_line = next(l for l in r_txt.splitlines() if l.startswith("Your nature:"))
mem_line = next(l for l in r_txt.splitlines() if "Meet me by the chapel" in l)
check("R3b <2 renders 'an infant' (no man/woman, no duplicate); 2..15 renders 'a boy'/'a girl'",
      "an infant" in inf_line and "an infant, an infant" not in inf_line
      and "a woman" not in inf_line and "a boy" in boy_line and "a man" not in boy_line,
      f"inf={inf_line} | boy={boy_line}")
check("R3c desire/attraction suppressed on minors (<18) and nuanced on adult immediate kin",
      "desire:" not in inf_line and "attraction:" not in inf_line
      and "desire:" not in boy_line and "attraction:" not in boy_line
      and "attraction: appreciates their looks" in kin_line
      and "desire: interested" not in kin_line,
      f"kin={kin_line}")
check("R3d Gendered ruler labels ('The Duchess is not here', 'She is holding an audience')",
      "The Duchess is not here." in r_txt and "She is holding an audience." in r_txt
      and "The lord is not here." not in r_txt and "He is holding an audience." not in r_txt)
check("R3e Female officer schedule pronouns fixed ('at her letters', 'mixing her simples')",
      "at her letters" in off_line and "mixing her simples" in r_txt and "his letters" not in r_txt)
check("R3f Commoner never gets 'of the lord's family'",
      "of the lord's family" not in r_txt and "of the Duchess's family" not in r_txt)
check("R3g Beat-stripped & word/sentence-boundary truncation on Your nature & WHAT YOU REMEMBER",
      "*sighs" not in nat_line and "*leans" not in mem_line
      and not nat_line.endswith("ca") and (nat_line.endswith(".") or nat_line.endswith("...")),
      f"nat={nat_line[-40:]} | mem={mem_line[-40:]}")
check("R3h sell_secret_letter suppressed at 0 secrets & raw wedding annals excluded from gossip",
      "- sell_secret_letter:" not in r_txt and "wed Judith" not in r_txt)

# AWAY courier excluded from THE PEOPLE BESIDE YOU
courier = mint_char("ch_irp_cour", "Reynold Brook", datetime.date(1039, 2, 2), "Male",
                    roles=["Resident", "Household", "Courier"])
roster3 = de._load_roster(conn, fort)
locs[courier] = HALL
orig_tr = ie.travelling_roster
ie.travelling_roster = lambda c, f: [{"cid": courier, "name": "Reynold Brook", "back_in": "riding to York", "dest": "York", "veiled": False}]
try:
    ctx_aw = ie._snapshot_context(conn, fort, bo_mem, roster3, locs, PID, NOW)
finally:
    ie.travelling_roster = orig_tr
check("R3i AWAY courier is excluded from THE PEOPLE BESIDE YOU even with stale room location",
      courier not in [p["cid"] for p in ctx_aw["people_lines"]["beside"]]
      and courier not in [p["cid"] for p in ctx_aw["co_present"]],
      f"beside={[p['cid'] for p in ctx_aw['people_lines']['beside']]}")

# Blocker 1 regression: child player ruler (age 10) hides desire: & uses 'a boy' (never 'a man')
_orig_pl = rows("MATCH (c:Character {id: $id}) RETURN c.name, c.dob, c.gender", {"id": PID})[0]
_orig_pl_nm, _orig_pl_dob, _orig_pl_gen = _orig_pl[0], _orig_pl[1], _orig_pl[2]
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d, c.gender = 'Male'",
             {"id": PID, "d": datetime.date(1056, 3, 1)})
conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) DELETE r",
             {"a": bohemond, "b": PID})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:ATTRACTION_TO {score: 65}]->(b)",
             {"a": bohemond, "b": PID})
try:
    locs_ch = dict(locs, **{PID: HALL})
    ctx_ch_ruler = ie._snapshot_context(conn, fort, bo_mem, roster3, locs_ch, PID, NOW)
    txt_ch_ruler = ir.render(ctx_ch_ruler)
finally:
    conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d, c.gender = $g",
                 {"id": PID, "d": _orig_pl_dob, "g": _orig_pl_gen})
    conn.execute("MATCH (a:Character {id: $a})-[r:ATTRACTION_TO]->(b:Character {id: $b}) DELETE r",
                 {"a": bohemond, "b": PID})
ruler_ln = next((l for l in txt_ch_ruler.splitlines() if _orig_pl_nm in l and l.strip().startswith("- ")), "")
check("R3j Child player ruler (age 10) omits desire/attraction & renders 'a boy' (never 'a man'), while adult kin uses nuanced wording",
      bool(ruler_ln) and "desire:" not in ruler_ln and "attraction:" not in ruler_ln
      and "a boy" in ruler_ln and "a man" not in ruler_ln
      and "attraction: appreciates their looks" in kin_line
      and "desire: interested" not in kin_line,
      f"ruler_ln={ruler_ln!r}")


# ===========================================================================
# 4. Unified Meal Clock & Stale Thread State Clearing
# ===========================================================================
print("\n--- 4: Unified Meal Clock & Stale Current Business Clearing ---")
sample_roles = [(None, "c_f1"), ("steward", "c_s1"), ("cook", "c_k1"), ("guard", "c_g1"),
                ("courtier", "c_c1"), ("chaplain", "c_ch1"), ("hall_servant", "c_h1")]
meals_1015 = [sf.next_meal(rk, cid, NOW) for rk, cid in sample_roles]
lines_1015 = {ir.format_meal_line({**m, "room_name": "Great Hall"}) for m in meals_1015}
meals_1130 = [sf.next_meal(rk, cid, NOW + 75) for rk, cid in sample_roles]
lines_1130 = {ir.format_meal_line({**m, "room_name": "Great Hall"}) for m in meals_1130}
check("R4a Unified meal clock: all souls agree identically at 10:15 (now) and 11:30 (supper at 5)",
      len(lines_1015) == 1 and "Dinner is being served now" in next(iter(lines_1015))
      and len(lines_1130) == 1 and "supper, at 5 in the afternoon" in next(iter(lines_1130)),
      f"1015={lines_1015} 1130={lines_1130}")

ie._write_plan_note(conn, bohemond, "I have found Oswin de Vere; now to have my word with them.", NOW)
th_stale = ct.build_thread(conn, bohemond, NOW + 5, live_loc=HALL, fort_id=fort,
                           state_note="I have found Oswin de Vere; now to have my word with them.",
                           aim="Speak with the Steward about wool.")
ie.on_parley_exit(bohemond, NOW + 10, boost=False, how="ended", conn=conn)
st_after = rows("MATCH (m:MemoryNode {id: $id}) RETURN m.subjective_summary", {"id": f"mem_state_{bohemond}"})
ctx_post = ie._snapshot_context(conn, fort, bo_mem, roster3, locs, PID, NOW + 12)
check("R4b Stale 'I have found X' filtered from current_thread and cleared on scene/parley finish",
      "i have found" not in (th_stale.get("text") or "").lower()
      and st_after and st_after[0][0] == ""
      and ctx_post.get("state_note") is None,
      f"th={th_stale.get('text')!r} st_after={st_after} snap_sn={ctx_post.get('state_note')!r}")

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
