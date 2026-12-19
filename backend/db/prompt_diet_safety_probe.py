"""Prompt-diet & safety probe (Epic 3, Wave 1).

Pins:
  1. `prompt_hygiene.strip_rules_for_participants`: strips BOTH <adult_mode>
     and <professional_legality> whenever ANY participant < ROMANCE_MIN;
     strips <adult_mode> only in fade mode.
  2. `prompt_hygiene.format_other_secret`: excludes sealed confession deeds
     and wraps 1st-person quotes as `in their own words: "..."`.
  3. `prompt_hygiene.should_hide_attraction` & `should_hide_sexual_secret_traits`:
     hides ONLY for minors (< ROMANCE_MIN); keeps adult kin attraction visible.
  4. `prompt_hygiene.format_appearance`: full anatomical measurements ONLY when
     `in_romantic_hold=True`; compact 1-line summary + Physical Traits otherwise.
  5. Furniture collapse (`deed_menu` + `dialogue_actions`): multi-asset benches
     and pews collapse to 1 static representative per kind; lone 2-slot bed
     stays uncollapsed; aliases are occupancy-invariant; execution resolves the
     nearest free concrete slot in the pool.
  6. Garment context gating (`deed_menu`): suppressed in Great Hall / Nave when
     clothed & non-intimate; enabled in Bedchamber, when partly undressed, or
     in an intimate hold.
  7. `offer` `anyOf` branch dedupe, canonical deed-ID dedupe in `tellable_deeds`,
     and multi-party `tell` eligibility (unknown to AT LEAST ONE interlocutor).
  8. Prompt hygiene & companion sync: no `"sticky"` contradiction, `"ashamed"`
     mood wired across backend + `mood.ts` (`sync_check`), `"calm"` clears
     `"uneasy"` without bypassing `"angry"`, `split_conv_history` non-overlap,
     `should_suppress_soul_ease` + `soul.strain_line`, `scene_context` Great
     Hall / Nave sleep-chamber exemption, `arm_wrestle` clergy + servant-vs-
     liege suppression, and `join_system_extra` newline before `SECTION 0`.

Run on a copied world via:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe prompt_diet_safety_probe
"""
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine  # noqa: E402
import parley_session  # noqa: E402
import scene_context  # noqa: E402
import dialogue_actions as dax  # noqa: E402
import dialogue_prompts as dp  # noqa: E402
from db import (  # noqa: E402
    deed_menu,
    deeds,
    drama_engine as de,
    fresh_fixtures,
    mood_sight,
    noble_travel,
    pose_book,
    probe_fixtures,
    prompt_hygiene as ph,
    soul,
    sync_check,
)
from db.ages import ROMANCE_MIN, is_infant  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" ({detail})" if detail and not cond else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn

# ---------------------------------------------------------------------------
# 1. Rules stripping for ALL participants (minor safety + fade mode)
# ---------------------------------------------------------------------------
# adult_mode.local.txt is git-ignored (absent in clean worktrees), so append a
# synthetic <adult_mode> block to real DLG_STATIC_RULES (which carries
# <professional_legality>) to test both tags deterministically everywhere.
_RULES = dp.DLG_STATIC_RULES + (
    "" if "<adult_mode>" in dp.DLG_STATIC_RULES
    else "\n<adult_mode>\nSynthetic adult test block.\n</adult_mode>\n"
)
check("1a. adult+adult play keeps both adult_mode & professional_legality",
      "<adult_mode>" in ph.strip_rules_for_participants(_RULES, [30, 25], False)
      and "<professional_legality>" in ph.strip_rules_for_participants(_RULES, [30, 25], False))
_r_am = ph.strip_rules_for_participants(_RULES, [30, ROMANCE_MIN - 1], False)
check("1b. adult+minor strips BOTH adult_mode and professional_legality",
      "<adult_mode>" not in _r_am and "<professional_legality>" not in _r_am)
_r_ma = ph.strip_rules_for_participants(_RULES, [9, 34], False)
check("1c. minor+adult strips BOTH adult_mode and professional_legality",
      "<adult_mode>" not in _r_ma and "<professional_legality>" not in _r_ma)
_r_fade = ph.strip_rules_for_participants(_RULES, [30, 28], True)
check("1d. adult+adult fade strips adult_mode only",
      "<adult_mode>" not in _r_fade and "<professional_legality>" in _r_fade)
_r_unk = ph.strip_rules_for_participants(_RULES, [None, 30], False)
check("1e. unknown age + adult keeps rules cleanly",
      "<adult_mode>" in _r_unk and "<professional_legality>" in _r_unk)

# ---------------------------------------------------------------------------
# 2. Sacred seal exclusion & 1st-person secret wrapping
# ---------------------------------------------------------------------------
_sec_entries = [
    {"deed_id": "d_sealed", "text": "I poisoned the bailiff's ale"},
    {"deed_id": "d_seal_flag", "text": "I broke my vows", "hush_how": "seal"},
    {"deed_id": "d_open1", "text": "I stole silver from the chest"},
    {"deed_id": "d_open2", "text": "Oswin bribed the reeve"},
    {"deed_id": "d_open1_dup", "text": "I stole silver from the chest"},
]
_sec_out = ph.format_other_secret("Oswin", _sec_entries, sealed_dids={"d_sealed"})
check("2a. sealed confession deeds excluded from Scandalous Secret You Know",
      "poisoned" not in _sec_out and "broke my vows" not in _sec_out, _sec_out)
check("2b. 1st-person secret wrapped cleanly with 'in their own words'",
      'Oswin (in their own words: "I stole silver from the chest")' in _sec_out, _sec_out)
check("2c. 3rd-person secret preserved without double wrapping & deduped",
      "Oswin bribed the reeve" in _sec_out
      and _sec_out.count("I stole silver from the chest") == 1, _sec_out)

# ---------------------------------------------------------------------------
# 3. Attraction & sexual secret traits (USER OVERRIDE: minors only!)
# ---------------------------------------------------------------------------
check("3a. minor viewer or target hides attraction",
      ph.should_hide_attraction(9, 30) and ph.should_hide_attraction(30, 14)
      and ph.should_hide_attraction(15, 15))
check("3b. adult pairs (including adult immediate kin) keep attraction visible",
      not ph.should_hide_attraction(30, 28)
      and not ph.should_hide_attraction(ROMANCE_MIN, 42))
check("3c. sexual secret traits hidden ONLY for minor viewer",
      ph.should_hide_sexual_secret_traits(12)
      and not ph.should_hide_sexual_secret_traits(ROMANCE_MIN)
      and ph.filter_secret_traits(["Against Nature", "Adulterer", "Honest"], 10) == ["Honest"]
      and len(ph.filter_secret_traits(["Against Nature", "Adulterer", "Honest"], 24)) == 3)

# ---------------------------------------------------------------------------
# 4. Appearance gating (USER OVERRIDE: full measurements ONLY in romantic hold)
# ---------------------------------------------------------------------------
_APP = (
    "Height 5 ft 9 in; Weight 11 st 4 lb; Build lean and sinewy; "
    "Shoulders broad; Arms wiry; Waist trim; Bust flat; Hips narrow; "
    "Seat firm; Legs long; Hair dark chestnut; Beard close-trimmed; "
    "Eyes grey-green; Complexion weathered fair; Face angular; Nose aquiline "
    "| Physical Traits: Scarred, Comely"
)
_app_ord = ph.format_appearance(_APP, in_romantic_hold=False)
_app_hold = ph.format_appearance(_APP, in_romantic_hold=True)
check("4a. ordinary scene compresses anatomical measurements while keeping summary & traits",
      "Build lean and sinewy" in _app_ord
      and "Hair dark chestnut" in _app_ord
      and "Eyes grey-green" in _app_ord
      and "Complexion weathered fair" in _app_ord
      and "Physical Traits: Scarred, Comely" in _app_ord
      and all(k not in _app_ord for k in ("Height ", "Weight ", "Shoulders ", "Waist ", "Bust ", "Hips ", "Seat ", "Legs ")),
      _app_ord)
check("4b. romantic hold preserves full detailed anatomical measurements verbatim",
      _app_hold == _APP, _app_hold)

# ---------------------------------------------------------------------------
# 5-7. Live Kuzu copied-world checks (furniture collapse, garments, offers, tell, arm_wrestle)
# ---------------------------------------------------------------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
fresh_fixtures.materialize_player_fort(conn)
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0])

_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) and (_today - dob).days >= 16 * 365
    except Exception:
        return False


grown = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name, c.dob ORDER BY c.id") if _grown(r[2])][:4]
A, B, C, D = grown[0][0], grown[1][0], grown[2][0], grown[3][0]

# Create two synthetic test rooms under the Keep: a Great Hall and a Bedchamber.
HALL_ID = "loc_pds_probe_hall"
BEDROOM_ID = "loc_pds_probe_bedchamber"
for rid, rname in ((HALL_ID, "Great Hall"), (BEDROOM_ID, "Lord's Bedchamber")):
    probe_fixtures.create_cypher(
        conn,
        "CREATE (r:LocationNode {id: $id, name: $n, type: 'Room', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
        "width: 24.0, height: 18.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": rid, "n": rname, "b": json.dumps({})})
    conn.execute(
        "MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)",
        {"s": keep_id, "r": rid})

# Furnish Great Hall with 8 Benches (24 slots), 5 Pews (15 slots), and 1 Bed (2 slots).
bench_ids = []
for i in range(8):
    aid = f"loc_pds_bench_{i:02d}"
    bench_ids.append(aid)
    probe_fixtures.create_cypher(
        conn,
        "CREATE (a:LocationNode {id: $id, name: 'Bench', type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: $z, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "x": float(i * 3), "z": 0.0, "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                 {"r": HALL_ID, "a": aid})

for i in range(5):
    aid = f"loc_pds_pew_{i:02d}"
    probe_fixtures.create_cypher(
        conn,
        "CREATE (a:LocationNode {id: $id, name: 'Pew', type: 'AssetPoint', "
        "x: 0.0, y: 0.0, elevation: 0.0, local_x: $x, local_y: 6.0, "
        "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
        {"id": aid, "x": float(i * 2), "b": json.dumps({"yaw": 0.0})})
    conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
                 {"r": HALL_ID, "a": aid})

SOLO_BED = "loc_pds_solo_bed"
probe_fixtures.create_cypher(
    conn,
    "CREATE (a:LocationNode {id: $id, name: 'Bed', type: 'AssetPoint', "
    "x: 0.0, y: 0.0, elevation: 0.0, local_x: 1.0, local_y: 10.0, "
    "width: 0.0, height: 0.0, z_level: 0, polygon: '[]', blob: $b})",
    {"id": SOLO_BED, "b": json.dumps({"yaw": 0.0})})
conn.execute("MATCH (r:LocationNode {id: $r}), (a:LocationNode {id: $a}) CREATE (r)-[:CONTAINS]->(a)",
             {"r": HALL_ID, "a": SOLO_BED})

for _cid in (pid, A, B, C):
    move_engine._write_both(_cid, HALL_ID)
    pose_book.release(conn, _cid)

player, npcs = main.fetch_characters(conn)
by_id = {n["id"]: n for n in npcs}
npcA = by_id.get(A) or {"id": A, "name": grown[0][1], "roles": [], "is_noble": False}
npcB = by_id.get(B) or {"id": B, "name": grown[1][1], "roles": [], "is_noble": False}
npcC = by_id.get(C) or {"id": C, "name": grown[2][1], "roles": [], "is_noble": False}
ALL = [player, npcA, npcB, npcC]

sess_hall = parley_session.NpcParley([pid, A, B])
m_hall = deed_menu.build_deed_menu(
    conn, npcA, ALL, sess_hall, locations=main.character_locations)
bench_sts = [s for s in m_hall["stations"] if "bench" in s["label"]]
pew_sts = [s for s in m_hall["stations"] if "pew" in s["label"]]
bed_sts = [s for s in m_hall["stations"] if s["id"].startswith(SOLO_BED)]
check("5a. 8 Benches (24 slots) collapse into 1 representative station with pool=24",
      len(bench_sts) == 1 and bench_sts[0]["label"] == "a bench"
      and len(bench_sts[0].get("pool") or ()) == 24, str(bench_sts))
check("5b. 5 Pews (15 slots) collapse into 1 representative station with pool=15",
      len(pew_sts) == 1 and pew_sts[0]["label"] == "a pew"
      and len(pew_sts[0].get("pool") or ()) == 15, str(pew_sts))
check("5c. lone Bed stays uncollapsed (:a and :b both preserved)",
      {s["id"] for s in bed_sts} == {f"{SOLO_BED}:a", f"{SOLO_BED}:b"}, str(bed_sts))

# Occupancy-invariant KV-cache check + nearest-free execution resolution.
now_min = int(de.now_abs(conn) or 0)
_b_alias = m_hall["alias_of"][bench_sts[0]["id"]]
_st_line_before = deed_menu.menu_prompt_lines(m_hall)["stations"]
pose_book.claim(conn, B, HALL_ID, {"id": bench_ids[0], "name": "Bench"}, "sit", now_min, slot="a")
m_hall2 = deed_menu.build_deed_menu(
    conn, npcA, ALL, sess_hall, locations=main.character_locations)
check("5d. collapsed station aliases & stations line are occupancy-invariant",
      m_hall2["alias_of"][bench_sts[0]["id"]] == _b_alias
      and deed_menu.menu_prompt_lines(m_hall2)["stations"] == _st_line_before)

r_free = dax.execute_structured(
    conn, npcA, {"acts": [{"verb": "sit", "target": _b_alias}]}, m_hall2, tag="probe")
check("5e. executing collapsed bench skips occupied pool[0] to next free slot",
      len(r_free) == 1 and r_free[0].get("kind") == "pose"
      and r_free[0].get("station_id") != bench_sts[0]["id"]
      and str(r_free[0].get("station_id") or "").startswith("loc_pds_bench_"),
      str(r_free))

npcA_near7 = dict(npcA, x=21.0, z=0.0)
r_near = dax.execute_structured(
    conn, npcA_near7, {"acts": [{"verb": "sit", "target": _b_alias}]}, m_hall2, tag="probe")
check("5f. executing collapsed bench resolves NEAREST free bench to speaker coords",
      len(r_near) == 1 and str(r_near[0].get("asset_id") or "") == bench_ids[7],
      str(r_near))
pose_book.release(conn, B)

# ---------------------------------------------------------------------------
# 6. Garment context gating (public hall vs bedchamber vs undressed vs intimate)
# ---------------------------------------------------------------------------
_fake_g_clothed = [
    {"id": "g_body_worn", "place": "body", "phrase": "a wool tunic", "worn": True},
    {"id": "g_body_spare", "place": "body", "phrase": "a green surcoat", "worn": False},
]
_fake_g_undressed = [
    {"id": "g_shirt_worn", "place": "shirt", "phrase": "a linen shift", "worn": True},
    {"id": "g_body_spare", "place": "body", "phrase": "a green surcoat", "worn": False},
]
check("6a. Great Hall (clothed, non-intimate) suppresses dress_allowed",
      not deed_menu._is_dress_allowed(conn, A, HALL_ID, _fake_g_clothed, None, None, sess_hall))
check("6b. Bedchamber (clothed) allows dress_allowed",
      deed_menu._is_dress_allowed(conn, A, BEDROOM_ID, _fake_g_clothed, None, None, sess_hall))
check("6c. partly undressed speaker in Great Hall allows dress_allowed",
      deed_menu._is_dress_allowed(conn, A, HALL_ID, _fake_g_undressed, None, None, sess_hall))
check("6d. intimate pose in Great Hall allows dress_allowed",
      deed_menu._is_dress_allowed(
          conn, A, HALL_ID, _fake_g_clothed,
          {"nature": "intimate", "verb": "be_intimate"}, None, sess_hall))

_syn_menu_pub = {
    "people": [], "members": [], "stations": [], "doors": [], "places": [],
    "garments": _fake_g_clothed, "dress_allowed": False,
    "alias": {"g1": "g_body_worn", "g2": "g_body_spare"},
    "alias_of": {"g_body_worn": "g1", "g_body_spare": "g2"},
}
_syn_menu_priv = dict(_syn_menu_pub, dress_allowed=True)
_sch_pub = deed_menu.turn_schema(_syn_menu_pub)
_sch_priv = deed_menu.turn_schema(_syn_menu_priv)
_verbs_pub = {a["properties"]["verb"].get("const") for a in _sch_pub["properties"]["acts"]["items"]["anyOf"]}
_verbs_priv = {a["properties"]["verb"].get("const") for a in _sch_priv["properties"]["acts"]["items"]["anyOf"]}
check("6e. dress schema & DYN_MENU_GARMENTS suppressed when dress_allowed=False, shown when True",
      "dress" not in _verbs_pub and deed_menu.menu_prompt_lines(_syn_menu_pub)["garments"] == ""
      and "dress" in _verbs_priv and bool(deed_menu.menu_prompt_lines(_syn_menu_priv)["garments"]))

# ---------------------------------------------------------------------------
# 7. Offer anyOf dedupe + tell dedupe + multi-party tell eligibility
# ---------------------------------------------------------------------------
_offer_menu = {
    "people": [
        {"id": pid, "label": "Lord"}, {"id": B, "label": "B"}, {"id": C, "label": "C"},
    ],
    "members": [pid, B, C], "stations": [], "doors": [], "places": [],
    "romance_barred": [], "bedded": [], "intimate_held": [],
    "same_sex": [B], "lie_together_open": False,
    "alias": {"c0": pid, "c1": B, "c2": C},
    "alias_of": {pid: "c0", B: "c1", C: "c2"},
    "player_ids": [pid], "out_of_reach": [], "no_hold": [],
}
_offer_vars = [
    a for a in deed_menu.act_variants(_offer_menu)
    if a["properties"]["verb"].get("const") == "offer"
]
_offer_whats_list = [tuple(a["properties"]["what"]["enum"]) for a in _offer_vars]
check("7a. offer anyOf branches have ZERO duplicate 'what' enums",
      len(_offer_whats_list) == len(set(_offer_whats_list)) and len(_offer_whats_list) == 1,
      str(_offer_whats_list))

# Multi-party tell: mint a deed known to A and already known to pid, unknown to B.
main.ensure_has_met(conn, A, pid)
main.ensure_has_met(conn, A, B)
conn.execute("MATCH (:Character {id: $c})-[r:KNOWS_DEED]->(:Deed) DELETE r", {"c": A})
_mp_did = deeds.record(
    conn, "officer_dismissed", C, victim_id=D, fort_id=fort_id,
    minute=now_min, deed_id="pds_mp_deed", teach_doers=False,
)
conn.execute("MATCH (d:Deed {id: $d}) SET d.severity = 5", {"d": _mp_did})
deeds.learn(conn, A, _mp_did, "saw", now_min, feel=False, queue=False)
deeds.learn(conn, pid, _mp_did, "told", now_min, feel=False, queue=False)
_m_tell_1 = deed_menu.build_deed_menu(
    conn, npcA, ALL, parley_session.NpcParley([pid, A]), locations=main.character_locations, now_min=now_min)
_m_tell_2 = deed_menu.build_deed_menu(
    conn, npcA, ALL, parley_session.NpcParley([pid, A, B]), locations=main.character_locations, now_min=now_min)
_tids_1 = [d["id"] for d in _m_tell_1["tellable_deeds"]]
_tids_2 = [d["id"] for d in _m_tell_2["tellable_deeds"]]
check("7b. multi-party tell: hidden when sole listener knows it, shown when >=1 interlocutor doesn't",
      _mp_did not in _tids_1 and _mp_did in _tids_2,
      f"single={_tids_1}, multi={_tids_2}")
check("7c. tellable_deeds deduplicated by canonical deed ID",
      len(_tids_2) == len(set(_tids_2)), str(_tids_2))

# ---------------------------------------------------------------------------
# 8. Prompt hygiene, mood enum sync, ease gate, sleep-chamber exemption, arm_wrestle
# ---------------------------------------------------------------------------
check("8a. no contradictory 'sticky' voice rule in dialogue_prompts",
      "sticky" not in dp.DLG_STATIC_RULES.lower()
      and "sticky" not in dp.DLG_STATIC_SCHEMA.lower())
_mood_prop = deed_menu.turn_schema(_syn_menu_pub)["properties"]["mood"]
_mood_enum = set(
    _mood_prop.get("enum")
    or next((b.get("enum") for b in (_mood_prop.get("anyOf") or ()) if "enum" in b), ())
)
check("8b. 'ashamed' registered across dialogue_prompts, dialogue_actions, deed_menu, mood_sight, soul, mood.ts",
      "ashamed" in dp.DLG_STATIC_SCHEMA
      and "ashamed" in dax._MOODS
      and "ashamed" in dax.CANONICAL_MOODS
      and "ashamed" in _mood_enum
      and "ashamed" in mood_sight.SIGHTS
      and "ashamed" in soul._DEFAULT_REACTIONS
      and sync_check.check_moods() == [],
      str(sync_check.check_moods()))
check("8c. 'calm' clears 'uneasy' bypass helper without weakening hold on 'angry'/'afraid'",
      ph.mood_change_bypasses_hold("uneasy", "calm")
      and not ph.mood_change_bypasses_hold("angry", "calm")
      and not ph.mood_change_bypasses_hold("afraid", "calm"))

_hist = [("Lord", f"Line {i}") for i in range(12)]
_old, _rec = ph.split_conv_history(_hist, npcA)
check("8d. split_conv_history partitions with zero verbatim overlap",
      _old + _rec == _hist and len(set(_old) & set(_rec)) == 0 and len(_old) > 0 and len(_rec) > 0)

_sheet = soul.light_soul_from_traits(["Honest"], gender="Male")
check("8e. DYN_SOUL_EASE suppressed during conflict/slap, summons, confession, or ashamed mood",
      ph.should_suppress_soul_ease(after_fight=True)
      and ph.should_suppress_soul_ease(confession_pending={"deed_id": "x"})
      and ph.should_suppress_soul_ease(summoned=True)
      and ph.should_suppress_soul_ease(recent_history=[("Lord", "*slaps Oswin across the face*")])
      and soul.strain_line(_sheet, 5, mood="calm", suppress_ease=True) == ""
      and soul.strain_line(_sheet, 5, mood="ashamed") == ""
      and bool(soul.strain_line(_sheet, 5, mood="calm", suppress_ease=False)))

# Great Hall & Nave exempt from DYN_SCENE_SLEEP_CHAMBER; Bedchamber keeps it.
_sc_hall = {
    "room_id": HALL_ID, "room_name": "Great Hall", "room_type": "Room",
    "room_role": None, "structure_name": "Keep", "settlement_name": "Wychhope",
    "is_outdoors": False, "is_public_building": False, "is_private_home": True,
    "residents": [{"id": pid, "name": "Lord"}, {"id": A, "name": "Oswin"}],
    "room_sleepers": [{"id": A, "name": "Oswin"}],
    "player_is_resident": True, "objects": [], "doors": [], "road_role": None,
}
_sc_bed = dict(_sc_hall, room_id=BEDROOM_ID, room_name="Lord's Bedchamber")
_blk_hall = scene_context.scene_prompt_block(_sc_hall, player, npcA, include_time=False)
_blk_bed = scene_context.scene_prompt_block(_sc_bed, player, npcA, include_time=False)
check("8f. Great Hall & Nave exempt from DYN_SCENE_SLEEP_CHAMBER; Bedchamber keeps it",
      "private sleeping chamber" not in _blk_hall
      and ph.is_public_hall_room(None, "Nave")
      and ph.is_public_hall_room(None, "Great Hall")
      and not ph.is_public_hall_room(None, "Lord's Bedchamber")
      and "private sleeping chamber" in _blk_bed,
      f"hall={_blk_hall!r}")

# arm_wrestle suppression for clergy and low-station servants vs liege
main.ensure_has_met(conn, A, pid)
main.ensure_has_met(conn, A, B)
_aw_ctx = {"formal": False, "intrusion": False, "busy": False, "mood": "calm"}
_clergy_sp = dict(npcA, roles=["Priest"], is_noble=False)
_servant_sp = dict(npcA, roles=["Kitchen Maid"], is_noble=False, serves_cid=pid)
_aw_clergy = deed_menu.arm_wrestle_targets(
    conn, _clergy_sp, [pid, B], set(), [pid], sess_hall, now_min, HALL_ID,
    None, None, None, None, False, _aw_ctx, False)
_aw_serv = deed_menu.arm_wrestle_targets(
    conn, _servant_sp, [pid, B], set(), [pid], sess_hall, now_min, HALL_ID,
    None, None, None, None, False, _aw_ctx, False)
check("8g. arm_wrestle suppressed for clergy and for low-station servants against their liege",
      _aw_clergy == [] and pid not in _aw_serv,
      f"clergy={_aw_clergy}, servant={_aw_serv}")

check("8h. join_system_extra guarantees newline before SECTION 0",
      ph.join_system_extra("hear their answer, and part when it is said.", "SECTION 0: Hall")
      == "hear their answer, and part when it is said.\nSECTION 0: Hall")

# ---------------------------------------------------------------------------
# 9. Wave 2 main.py integration glue (end-to-end checks)
# ---------------------------------------------------------------------------
import datetime as _dt_w2  # noqa: E402
from db import confession as _cf_w2, idle_engine as _ie_w2  # noqa: E402


class _CapClient:
    _is_fake_preview = True

    def __init__(self):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls.append(kw)
        txt = '{"thought":"ok","action":"*nods*","speech":"Aye.","mood":"calm","voice":"normal","acts":[]}'
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=txt, reasoning_content=""))])


# 9a. Adult speaker + minor interlocutor strips <adult_mode> & <professional_legality> + SECTION 0 newline
_r_main_am = main._rules_for_speaker(_RULES, [30, 9])
check("9a1. main._rules_for_speaker strips BOTH adult tags when any participant < ROMANCE_MIN",
      "<adult_mode>" not in _r_main_am and "<professional_legality>" not in _r_main_am)

_minor_dob = _dt_w2.date(_today.year - 9, 1, 1)
conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d", {"id": C, "d": _minor_dob})
_npcC_minor = dict(npcC, age=9, dob=_minor_dob)
_sess_am = parley_session.NpcParley([A, C])
_cap_am = _CapClient()
main.run_dialogue_generation(
    _cap_am, dict(npcA, age=30), [("Oswin", "Line 1"), ("Nesta", "Line 2"), ("Oswin", "Line 3")],
    conn, [dict(npcA, age=30), _npcC_minor],
    system_extra="Stay brief without trailing newline.", sess=_sess_am, lane="background")
_sys_am = next(m["content"] for m in _cap_am.calls[-1]["messages"] if m["role"] == "system")
_usr_am = next(m["content"] for m in _cap_am.calls[-1]["messages"] if m["role"] == "user")
check("9a2. run_dialogue_generation strips <professional_legality> with adult+minor & adds newline before SECTION 0",
      "<professional_legality>" not in _sys_am and "<adult_mode>" not in _sys_am
      and "Stay brief without trailing newline.\nSECTION 0:" in _sys_am,
      f"has_leg={'<professional_legality>' in _sys_am}")
check("9a3. short talk omits DYN_CONV_SO_FAR and does NOT emit DYN_CONV_NOT_BEGUN",
      "THE CONVERSATION SO FAR" not in _usr_am and "has not yet begun" not in _usr_am
      and "THE LAST EXCHANGES" in _usr_am)

# 9b. Seal-safe wrapped Scandalous Secret, minor-only Attraction, romantic-hold vs normal Appearance, neutral heart
_d_seal_w2 = deeds.record(
    conn, "theft", B, fort_id=fort_id, minute=now_min,
    deed_id="pds_w2_sealed", text="I stole the chapel chalice", teach_doers=False)
_d_open_w2 = deeds.record(
    conn, "bribery", B, fort_id=fort_id, minute=now_min,
    deed_id="pds_w2_open", text="I bribed the bailiff at dusk", teach_doers=False)
deeds.learn(conn, A, _d_seal_w2, "confessed", now_min, feel=False, queue=False, hushed_by=B, hush_how="seal")
deeds.learn(conn, A, _d_open_w2, "told", now_min, feel=False, queue=False)
_sec_blob = json.dumps([
    {"deed_id": _d_seal_w2, "kind": "theft", "text": "I stole the chapel chalice"},
    {"deed_id": _d_open_w2, "kind": "bribery", "text": "I bribed the bailiff at dusk"},
])
conn.execute("MATCH (c:Character {id: $id}) SET c.secret = $s", {"id": B, "s": _sec_blob})
main.ensure_has_met(conn, A, B)
main.ensure_has_met(conn, A, C)
main.ensure_has_met(conn, A, D)
# Make D a neutral non-family bystander with all-zero scores and place D in HALL_ID
move_engine._write_both(D, HALL_ID)
for _rel_t in ("OPINION_OF", "TRUST_OF", "FEAR_OF", "ATTRACTION_TO", "ESTEEM_OF",
               "IS_FRIEND", "IS_RIVAL", "IS_LOVER", "MARRIED_TO", "IS_PARENT_OF", "IS_CHILD_OF"):
    for _dir in (f"-[r:{_rel_t}]->", f"<-[r:{_rel_t}]-"):
        try:
            conn.execute(f"MATCH (a:Character {{id: $a}}){_dir}(b:Character {{id: $b}}) DELETE r", {"a": A, "b": D})
        except Exception:
            pass
_pbox_ord, _heart_ord = [], []
_kf_ord, _ = main.get_known_facts_about_others(
    conn, dict(npcA, age=30), [dict(npcA, age=30), dict(npcB, age=28), _npcC_minor, dict(by_id.get(D) or {"id": D, "name": grown[3][1], "roles": [], "is_noble": False}, age=26)],
    "", heart_out=_heart_ord, present_out=_pbox_ord, interlocutor_ids={A, B, C})
_pv_ord = "".join(_pbox_ord)
_b_seg_ord = _pv_ord.split(f"- About {npcB['name']}", 1)[-1].split("\n- About ", 1)[0]
_c_seg_ord = _pv_ord.split(f"- About {_npcC_minor['name']}", 1)[-1].split("\n- About ", 1)[0]
check("9b1. main.py Scandalous Secret You Know excludes sealed deed & wraps 1st-person secret",
      "chalice" not in _pv_ord
      and f'{npcB["name"]} (in their own words: "I ' in _b_seg_ord,
      f"tail={_b_seg_ord[-350:]!r}")
check("9b2. main.py hides Attraction on minor interlocutor while keeping adult Attraction",
      "Attraction:" not in next((h[1] for h in _heart_ord if h[0] == _npcC_minor["name"]), "")
      and "Attraction:" in next((h[1] for h in _heart_ord if h[0] == npcB["name"]), ""),
      str(_heart_ord))
check("9b3. main.py compresses detailed measurements outside romantic hold & restores them inside romantic hold",
      all(k not in _b_seg_ord for k in ("Height ", "Waist ", "Shoulders ", "Hips ", "Legs ")))
_ie_w2._held_poses[A] = {"verb": "embrace", "partners": [B], "nature": "intimate"}
try:
    _pbox_rom = []
    main.get_known_facts_about_others(
        conn, dict(npcA, age=30), [dict(npcA, age=30), dict(npcB, age=28)],
        "", heart_out=[], present_out=_pbox_rom, interlocutor_ids={A, B})
    _b_seg_rom = "".join(_pbox_rom).split(f"- About {npcB['name']}", 1)[-1].split("\n- About ", 1)[0]
finally:
    _ie_w2._held_poses.pop(A, None)
check("9b4. romantic hold restores full detailed anatomical measurements in main.py dossier",
      any(k in _b_seg_rom for k in ("Height ", "Weight ", "Shoulders ", "Waist ")),
      _b_seg_rom[:400])
_ie_w2._held_poses[A] = {"verb": "embrace", "partners": [C], "nature": "tender"}
try:
    _pbox_min_hold = []
    _kf_min_hold, _ = main.get_known_facts_about_others(
        conn, dict(npcA, age=30), [dict(npcA, age=30), _npcC_minor],
        "", heart_out=[], present_out=_pbox_min_hold, interlocutor_ids={A, C})
    _c_seg_min_hold = "".join(_pbox_min_hold).split(f"- About {_npcC_minor['name']}", 1)[-1].split("\n- About ", 1)[0]
finally:
    _ie_w2._held_poses.pop(A, None)
_ANAT_KEYS = ("Height ", "Weight ", "Shoulders ", "Waist ", "Bust ", "Hips ")
check("9b4b. tender embrace with 9yo minor omits anatomical measurements on BOTH adult own profile & minor dossier",
      all(k not in _kf_min_hold for k in _ANAT_KEYS)
      and all(k not in _c_seg_min_hold for k in _ANAT_KEYS),
      f"own={_kf_min_hold[:350]!r} | minor={_c_seg_min_hold[:350]!r}")
check("9b5. all-zero neutral bystander D collapses in heart_out (empty detail slot)",
      any(h[0] == (by_id.get(D, {}).get("name") or grown[3][1]) and h[1] == "" for h in _heart_ord),
      str(_heart_ord))

# 9c. Long talk non-overlapping DYN_CONV_SO_FAR vs THE LAST EXCHANGES + set_mood uneasy->calm bypass
_long_hist = [(npcB["name"] if i % 2 else npcA["name"], f"UniqueTurnToken_{i:02d}") for i in range(14)]
_cap_lh = _CapClient()
main.run_dialogue_generation(
    _cap_lh, dict(npcA, age=30), _long_hist, conn, [dict(npcA, age=30), dict(npcB, age=28)],
    sess=parley_session.NpcParley([A, B]), lane="background")
_usr_lh = next(m["content"] for m in _cap_lh.calls[-1]["messages"] if m["role"] == "user")
_so_far_seg = _usr_lh.split("THE CONVERSATION SO FAR", 1)[-1].split("THE LAST EXCHANGES", 1)[0]
_last_ex_seg = _usr_lh.split("THE LAST EXCHANGES", 1)[-1]
_dup_toks = [f"UniqueTurnToken_{i:02d}" for i in range(14) if f"UniqueTurnToken_{i:02d}" in _so_far_seg and f"UniqueTurnToken_{i:02d}" in _last_ex_seg]
check("9c1. DYN_CONV_SO_FAR and THE LAST EXCHANGES have zero overlapping turns",
      len(_dup_toks) == 0 and "UniqueTurnToken_00" in _so_far_seg and "UniqueTurnToken_13" in _last_ex_seg,
      f"dups={_dup_toks}")

main.set_mood(A, "uneasy", now_min, source="affect")
_un_clear = main.set_mood(A, "calm", now_min + 1, source="dialogue")
_mood_after_un = main.character_moods.get(A)
main.set_mood(A, "angry", now_min + 2, source="affect")
_ang_hold = not main.set_mood(A, "calm", now_min + 3, source="dialogue")
check("9c2. main.set_mood lets 'calm' clear 'uneasy' within hold while keeping 'angry' held",
      _un_clear and _mood_after_un == "calm" and _ang_hold and main.character_moods.get(A) == "angry",
      f"un_clear={_un_clear}, after_un={_mood_after_un}, ang_hold={_ang_hold}, final={main.character_moods.get(A)}")

# 9d. /api/confession/sins in_holy_place + fast_end_day calendar date & dual POV + humanized refusal
_sins_hall = main.get_confession_sins(priest_id=B)
check("9d1. /api/confession/sins reports in_holy_place=False + friendly reason in Great Hall",
      _sins_hall.get("in_holy_place") is False
      and "chapel or church" in (_sins_hall.get("holy_place_reason") or "").lower(),
      str(_sins_hall))

_CHAP_ID = "loc_pds_probe_chapel"
probe_fixtures.create_cypher(
    conn,
    "CREATE (r:LocationNode {id: $id, name: 'Castle Chapel', type: 'Room', "
    "x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, local_y: 0.0, "
    "width: 10.0, height: 10.0, z_level: 0, polygon: '[]', blob: $b})",
    {"id": _CHAP_ID, "b": json.dumps({"room_role": "chapel"})})
conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) CREATE (s)-[:CONTAINS]->(r)",
             {"s": keep_id, "r": _CHAP_ID})
move_engine._write_both(pid, _CHAP_ID)
_sins_chap = main.get_confession_sins(priest_id=B)
check("9d2. /api/confession/sins reports in_holy_place=True in Castle Chapel",
      _sins_chap.get("in_holy_place") is True and _sins_chap.get("holy_place_reason") == "",
      str(_sins_chap))
move_engine._write_both(pid, HALL_ID)

# Test penance fast dual-POV + calendar date via _execute_player_tokens
_d_pl_sin = deeds.record(conn, "theft", pid, fort_id=fort_id, minute=now_min, deed_id="pds_w2_pl_sin", teach_doers=True)
_day_w2 = _dt_w2.date(1066, 1, 19).toordinal()
_st_cf = _cf_w2._st(conn)
_st_cf.setdefault("pending_confessions", {})[f"{pid}|{B}|{_d_pl_sin}"] = {
    "penitent_id": pid, "priest_id": B, "deed_id": _d_pl_sin, "day": _day_w2,
    "kind": "fast", "fee_d": 0, "fast_days": 5, "label": "A 5-day fast",
}
_cf_w2._st(conn, _st_cf)
main._pending_reach["offer"] = {"what": "penance", "from_cid": B, "from_name": "Father Aldred", "deed_id": _d_pl_sin}
_p_out_cf = {"deeds": []}
_p_beats_cf, _, _, _, _, _p_verd_cf, _ = main._execute_player_tokens(
    conn, player, [npcA, npcB], [{"verb": "take", "target_cid": B}],
    _day_w2 * 1440 + 600, out=_p_out_cf)
_deed_txt = " ".join(d.get("text") or "" for d in (_p_out_cf.get("deeds") or ()))
_beat_txt = " ".join(_p_beats_cf or ())
check("9d3. penance fast acceptance uses calendar date (no raw ordinal) + dual POV",
      "24 January 1066" in _deed_txt and "day 389" not in _deed_txt
      and "You accept Father Aldred's fast until 24 January 1066." in _deed_txt
      and f"{player['name']} accepts your fast until 24 January 1066." in _beat_txt,
      f"deeds={_deed_txt!r}, beats={_beat_txt!r}")

# Test confess refusal outside holy place returns humanized text (never raw not_holy_place)
# Ensure both penitent & priest follow a confession-capable faith (world-independent)
conn.execute("MATCH (c:Character {id: $id}) SET c.roles = ['Chaplain', 'Priest']", {"id": B})
for _cf_c in (pid, B):
    conn.execute("MATCH (c:Character {id: $id})-[r:FOLLOWS_RELIGION]->() DELETE r", {"id": _cf_c})
    conn.execute(
        "MATCH (c:Character {id: $id}), (rel:ReligionNode {id: 'rel_catholic'}) CREATE (c)-[:FOLLOWS_RELIGION]->(rel)",
        {"id": _cf_c})
main.active_parley_members.add(B)
_ref_out_cf = {"deeds": []}
_, _, _ref_verd = main._deed_chips(
    conn, player, [npcA, npcB], [{"verb": "confess", "target_cid": B, "deed_id": _d_pl_sin}],
    "", _day_w2 * 1440 + 600, out=_ref_out_cf)
_ref_txt = " ".join(v.get("line") or "" for v in (_ref_verd or ()))
check("9d4. confess refusal outside holy place is humanized (no raw not_holy_place)",
      "not_holy_place" not in _ref_txt.lower()
      and "chapel or church" in _ref_txt.lower(),
      f"verdicts={_ref_verd!r}")

# 9e. Officer portfolio header for Chaplain in run_dialogue_generation
_chap_row = rows(
    "MATCH (c:Character) WHERE 'Chaplain' IN c.roles AND coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name ORDER BY c.id LIMIT 1")
_ch_cid = _chap_row[0][0] if _chap_row else B
move_engine._write_both(_ch_cid, HALL_ID)
_pl_ch, _npcs_ch = main.fetch_characters(conn)
_ch_npc = next((n for n in _npcs_ch if n["id"] == _ch_cid), None)
_cap_ch = _CapClient()
if _ch_npc:
    main.run_dialogue_generation(_cap_ch, _ch_npc, [], conn, [_pl_ch] + _npcs_ch)
_sys_ch = next((m["content"] for m in _cap_ch.calls[-1]["messages"] if m["role"] == "system"), "") if _cap_ch.calls else ""
check("9e. Chaplain prompt uses SECTION 0.77: THE FAITH & PARISHES (never THE CHEST)",
      "SECTION 0.77: THE FAITH & PARISHES" in _sys_ch and "SECTION 0.77: THE CHEST" not in _sys_ch,
      f"found_faith={'THE FAITH' in _sys_ch}, found_chest={'THE CHEST' in _sys_ch}")

# 9f. write_scene_stm attaches ABOUT_CHARACTER only to speakers (not silent bystanders)
_stm_mid = main.write_scene_stm(
    A, [(npcA["name"], "A quiet word."), (npcB["name"], "Indeed.")],
    present_ids=[A, B, D], own=False)
_stm_about = {r[0] for r in rows(
    "MATCH (m:MemoryNode {id: $m})-[:ABOUT_CHARACTER]->(t:Character) RETURN t.id", {"m": _stm_mid})} if _stm_mid else set()
check("9f. main.write_scene_stm links ABOUT_CHARACTER only to actual speakers, not silent bystander D",
      B in _stm_about and D not in _stm_about, str(_stm_about))

import parley_turn as _pt_w2  # noqa: E402
from db import when as _when_w2  # noqa: E402
_masked_turns = [("a bearded man", _when_w2.said("Keep quiet.", speaker_id=B))]
_sp_masked = _pt_w2.speaker_ids_from_turns(conn, _masked_turns, candidate_ids=[A, B, D])
_stm_m_mid = main.write_scene_stm(A, _masked_turns, present_ids=[A, B, D], own=False)
_stm_m_about = {r[0] for r in rows(
    "MATCH (m:MemoryNode {id: $m})-[:ABOUT_CHARACTER]->(t:Character) RETURN t.id", {"m": _stm_m_mid})} if _stm_m_mid else set()
check("9f2. masked speaker with stamped speaker_id retains ABOUT_CHARACTER on STM & speaker_ids_from_turns (excludes bystander D)",
      B in _sp_masked and D not in _sp_masked and B in _stm_m_about and D not in _stm_m_about,
      f"sp={_sp_masked}, stm={_stm_m_about}")

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:", FAILED)
    sys.exit(1)
