"""Scene continuity, proximity, stale-banquet, fight aftermath & court-verdict probe (Epic 3, 2.D).

Runs on a pristine world copy via:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe scene_continuity_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import parley_session  # noqa: E402
import parley_turn  # noqa: E402
from db import (  # noqa: E402
    affect,
    body_truth,
    church_court,
    conditions,
    deeds,
    drama_engine,
    fight,
    idle_engine,
    justice_engine,
    keep_table,
    npc_scene,
    order_engine,
    pose_book,
    posture,
    town_court,
    when,
)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if (detail and not cond) else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
now_min = int(drama_engine.now_abs(conn) or (datetime.date(1066, 1, 15).toordinal() * 1440 + 720))

# Pick player, living NPCs, and real rooms (materialize keep first).
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")), keep_rows[0][0])
main.travel_to_room(main.TravelRequest(room_id=keep_id))

room_rows = rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id, r.name, coalesce(r.blob, '') ORDER BY r.id", {"s": keep_id})
hall_id = next((r[0] for r in room_rows if "great hall" in (r[1] or "").lower()), room_rows[0][0])
chapel_row = next((r for r in room_rows if any(w in (r[1] or "").lower() for w in ("chapel", "nave", "oratory"))), None)
if not chapel_row:
    world_chapels = rows(
        "MATCH (r:LocationNode) WHERE r.type = 'Room' AND "
        "(toLower(r.name) CONTAINS 'chapel' OR toLower(r.name) CONTAINS 'nave' OR toLower(r.name) CONTAINS 'church') "
        "RETURN r.id, r.name, coalesce(r.blob, '') ORDER BY r.id LIMIT 1")
    chapel_row = world_chapels[0] if world_chapels else None
assert chapel_row is not None, "Expected at least one Chapel/Nave room in world"
chapel_id, chapel_name = chapel_row[0], chapel_row[1]
chamber_row = next((r for r in room_rows if r[0] not in (hall_id, chapel_id)), room_rows[-1])
chamber_id, chamber_name = chamber_row[0], chamber_row[1]

npc_rows = rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false RETURN c.id, c.name ORDER BY c.id LIMIT 6")
assert len(npc_rows) >= 4, f"Need >=4 living written NPCs, found {len(npc_rows)}"
A, A_NM = npc_rows[0]
B, B_NM = npc_rows[1]
C, C_NM = npc_rows[2]
D, D_NM = npc_rows[3]

# ---------------------------------------------------------------------------
# 1. Execute `tell` acts inside npc_scene (Req 1)
# ---------------------------------------------------------------------------
d_pub = deeds.record(conn, "gift", D, victim_id=A, place_id=hall_id, minute=now_min - 30, deed_id="deed_probe_tell_pub")
deeds.learn(conn, A, d_pub, "saw", now_min - 25, queue=False)
conn.execute("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE c.id IN $ids DELETE k",
             {"d": d_pub, "ids": [B, C]})

d_wh = deeds.record(conn, "theft", D, victim_id=A, place_id=hall_id, minute=now_min - 20, deed_id="deed_probe_tell_wh")
deeds.learn(conn, A, d_wh, "saw", now_min - 15, queue=False)
conn.execute("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE c.id IN $ids DELETE k",
             {"d": d_wh, "ids": [B, C]})

locs = {A: hall_id, B: hall_id, C: hall_id, pid: chamber_id}
main.character_locations.update(locs)
npc_scene.close("probe reset")
ok_open = npc_scene.open_scene(conn, fort_id, {"cid": A, "name": A_NM}, {"cid": B, "name": B_NM},
                               hall_id, now_min, tone="talk", locations=locs)
check("1a. npc_scene opened cleanly", ok_open is True and npc_scene.live() is not None)
sc = npc_scene.live()
sc["bystanders"] = [{"cid": C, "name": C_NM}]
# Simulate spoken non-whispered tell via _teach_tell_deed (same path advance() calls on turn["actions"]/turn["tells"])
taught1 = npc_scene._teach_tell_deed(conn, sc, {"cid": A, "name": A_NM}, [{"cid": B, "name": B_NM}],
                                     "I saw the gift given.", False, False, pid, now_min, deed_ids=[d_pub])
check("1b. non-whispered tell in npc_scene propagates to partner AND bystander",
      d_pub in taught1 and deeds.via_of(conn, B, d_pub) == "told" and deeds.via_of(conn, C, d_pub) == "told",
      f"B={deeds.via_of(conn, B, d_pub)} C={deeds.via_of(conn, C, d_pub)}")

taught2 = npc_scene._teach_tell_deed(conn, sc, {"cid": A, "name": A_NM}, [{"cid": B, "name": B_NM}],
                                     "Keep this low — theft.", False, True, pid, now_min, deed_ids=[d_wh])
check("1c. whispered tell in npc_scene propagates to partner ONLY (not bystander)",
      d_wh in taught2 and deeds.via_of(conn, B, d_wh) == "told" and not deeds.via_of(conn, C, d_wh),
      f"B={deeds.via_of(conn, B, d_wh)} C={deeds.via_of(conn, C, d_wh)}")

# Also verify _advance_gen handles actions=[{"verb": "tell", "deed_id": ...}] (without turn["tells"])
d_act = deeds.record(conn, "slight", D, victim_id=A, place_id=hall_id, minute=now_min - 10, deed_id="deed_probe_tell_act")
deeds.learn(conn, A, d_act, "saw", now_min - 5, queue=False)
conn.execute("MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) WHERE c.id IN $ids DELETE k",
             {"d": d_act, "ids": [B, C]})
_orig_rt = parley_turn.resolve_turn
try:
    parley_turn.resolve_turn = lambda *a, **k: {
        "speech": "Hear this slight he dealt me.", "action": "*leans in*", "tells": [],
        "actions": [{"verb": "tell", "deed_id": d_act, "ok": True}],
        "leave_room": False, "end_parley_requested": False, "invited": [],
    }
    sc["sess"].set_voice(A, False)
    npc_scene.advance(conn, fort_id, locs, [A, B, C], pid, [], object(), now_min)
finally:
    parley_turn.resolve_turn = _orig_rt
check("1d. advance() executes {'verb':'tell','deed_id':...} action through _teach_tell_deed",
      deeds.via_of(conn, B, d_act) == "told", f"via={deeds.via_of(conn, B, d_act)}")

# ---------------------------------------------------------------------------
# 2. Stale Banquet Fix, 8x Meal Collapse & Dish Flavor (Req 2)
# ---------------------------------------------------------------------------
check("2a. keep_table allows meal in Great Hall, forbids in Castle Chapel",
      keep_table.room_allows_meal(conn, hall_id) is True and keep_table.room_allows_meal(conn, chapel_id) is False)

dish = keep_table.meal_dish(conn, fort_id=fort_id, room_id=hall_id, now_min=now_min)
check("2b. meal_dish returns concrete medieval dish string",
      bool(dish) and "," in dish and " and " in dish, repr(dish))

tr_hall, _ = body_truth.resolve_room(
    conn, hall_id, [A, B], now_min,
    activity_of={A: "Dining in the hall", B: "Dining in the hall"},
    speaker_id=A, compact_others=True, write=False)
hdr = body_truth.room_meal_header(conn, hall_id, tr_hall, now_min=now_min, fort_id=fort_id)
check("2c. room_meal_header names dish once & other diners collapse to 'dining'",
      dish in hdr and ", dining" in tr_hall[B]["state"]["phrase"]
      and "the board is laid" not in tr_hall[B]["state"]["phrase"]
      and "midway through a meal" in tr_hall[A]["state"]["phrase"],
      f"hdr={hdr!r} A={tr_hall[A]['state']['phrase']!r} B={tr_hall[B]['state']['phrase']!r}")

tr_chapel, _ = body_truth.resolve_room(
    conn, chapel_id, [A], now_min,
    activity_of={A: "Dining in the hall"}, objects=["Pew", "Altar"], write=False)
check("2d. chapel clears stale dining/ale posture (no meal or cup on chapel pew)",
      not tr_chapel[A]["state"]["meal"] and not tr_chapel[A]["state"]["drink"]
      and "meal" not in tr_chapel[A]["state"]["phrase"] and "cup" not in tr_chapel[A]["state"]["phrase"],
      repr(tr_chapel[A]["state"]))

st_nave = posture.physical_state("At the hearth", ["Pew", "Altar"])
st_nave_pose = posture.state_for_pose({"kind": "warm", "furniture_name": None, "source": "free"}, "At the hearth", objects=["Pew"])
check("2e. hearthless Nave suppresses 'warming at the fire'",
      st_nave["stance"] == "stand" and "warming" not in st_nave["phrase"]
      and st_nave_pose["stance"] == "stand" and "warming" not in st_nave_pose["phrase"],
      f"phys={st_nave['phrase']!r} pose={st_nave_pose['phrase']!r}")

# ---------------------------------------------------------------------------
# 3. Spatial Proximity Cues & Whisper Proximity Enforcement (Req 3)
# ---------------------------------------------------------------------------
check("3a. posture.proximity_cue classifies beside / across the board / across the room",
      posture.proximity_cue((0, 0), (1.0, 0.5)) == "beside you"
      and posture.proximity_cue((0, 0), (3.5, 0), same_table=True) == "across the board"
      and posture.proximity_cue((0, 0), (9.5, 0)) == "across the room")

fake_assets = [
    {"id": "bench_near", "name": "Bench", "x": 0.0, "z": 0.0},
    {"id": "bench_far", "name": "Bench", "x": 10.0, "z": 0.0},
]
pose_book.release(conn, A)
pose_book.release(conn, B)
pose_book.claim(conn, A, hall_id, fake_assets[0], "sit", now_min, assets=fake_assets)
pose_book.claim(conn, B, hall_id, fake_assets[1], "sit", now_min, assets=fake_assets)
tr_far, _ = body_truth.resolve_room(conn, hall_id, [A, B], now_min, assets=fake_assets, write=False)
check("3b. body_truth.proximity_cues flags souls 10m apart as 'across the room'",
      body_truth.proximity_cues(tr_far, A).get(B) == "across the room",
      str(body_truth.proximity_cues(tr_far, A)))

ok_step = body_truth.ensure_whisper_proximity(conn, hall_id, A, [B], now_min, locations={A: hall_id, B: hall_id}, assets=fake_assets)
rec_a = pose_book.peek(conn, A, now_min)
check("3c. ensure_whisper_proximity auto-steps far initiator beside target",
      ok_step is True and (rec_a or {}).get("place") == "beside" and (rec_a or {}).get("place_to") == B,
      str(rec_a))

sc["threshold"] = (hall_id, chamber_id)
check("3d. threshold scene cannot step beside -> returns False to force normal voice",
      npc_scene._ensure_whisper_proximity(conn, sc, A, B, now_min, locs) is False)
sc["threshold"] = None

# ---------------------------------------------------------------------------
# 4. Per-Speaker Voice, Continuity, Bare `go` Hold, YOUR LAST TALK, Masking, Fetch Room (Req 4)
# ---------------------------------------------------------------------------
s_npc = parley_session.NpcParley([A, B])
s_npc.set_voice(A, True)
check("4a. NpcParley tracks voice per speaker (no cross-speaker sticky whisper leak)",
      s_npc.voice_of(A) is True and s_npc.voice_of(B) is False)
s_leg = parley_session.NpcParley([A, B])
s_leg.whispering = True
check("4a2. legacy direct .whispering=True stays backward-compatible", s_leg.voice_of(B) is True)

# 4b. False MOMENTS AGO interrupted
npc_scene._TURN_TLS.in_scene_gen = True
try:
    rx_during = npc_scene.room_exchange(hall_id)
finally:
    npc_scene._TURN_TLS.in_scene_gen = False
check("4b1. room_exchange returns None during own npc_scene turn build (no false interrupted)",
      rx_during is None and npc_scene.was_interrupted_for(A, hall_id, now_min, sess=sc["sess"]) is None)
npc_scene.close("said their fill")
pl_sess = parley_session.PlayerParley(main, pid)
check("4b2. normal close does NOT emit MOMENTS AGO interrupted on fresh Turn 1",
      npc_scene.was_interrupted_for(A, hall_id, now_min, sess=pl_sess) is None)

# 4d. YOUR LAST TALK names real NPC scene partner (never 'the lord')
lp_a = idle_engine._note(A).get("last_parley") or {}
check("4d. YOUR LAST TALK names actual NPC partner (never None / 'the lord')",
      bool(lp_a.get("with")) and lp_a.get("with") != "the lord" and B_NM in lp_a.get("with", ""),
      str(lp_a))

# Verify genuine interruption DOES fire was_interrupted_for
npc_scene.open_scene(conn, fort_id, {"cid": A, "name": A_NM}, {"cid": B, "name": B_NM}, hall_id, now_min, locations=locs)
sc2 = npc_scene.live()
npc_scene._speak_opening(conn, sc2, {"cid": A, "name": A_NM}, "Did you see him?", now_min, locs, pid)
npc_scene.close("the lord joined them")
check("4b3. genuine interruption DOES return interrupted line",
      npc_scene.was_interrupted_for(A, hall_id, now_min, sess=pl_sess) == "Did you see him?")

# 4c. Bare go arrival hold (15-30m)
check("4c1. bare go arrival hold constants within 15-30m",
      15 <= parley_turn.BARE_GO_HOLD_MIN <= 30 and 15 <= npc_scene.GO_ARRIVAL_HOLD_MIN <= 30)
order_engine.clear_self(conn, A)
npc_scene.open_scene(conn, fort_id, {"cid": A, "name": A_NM}, {"cid": B, "name": B_NM}, hall_id, now_min, locations=locs)
sc3 = npc_scene.live()
sc3["walk"] = {"leader": A, "follower": B, "to": chamber_id, "name": chamber_name, "from": hall_id, "ticks": 1}
locs[A] = locs[B] = chamber_id
npc_scene._arrive(conn, sc3, locs, pid, now_min)
ord_a = order_engine.active_order(conn, A, now_min)
check("4c2. scene walk arrival sets 20m arrival hold overriding schedule snapback",
      bool(ord_a) and ord_a.get("room") == chamber_id and int(ord_a.get("dwell") or 0) == npc_scene.GO_ARRIVAL_HOLD_MIN
      and ord_a.get("arrived_min") == now_min, str(ord_a))
npc_scene.close("probe done")

# 4e. Unified name masking in hist_tail + Within earshot
conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r", {"a": A, "b": B})
conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r", {"a": A, "b": C})
lmap = npc_scene._label_maps_for(conn, [{"cid": A, "name": A_NM}, {"cid": B, "name": B_NM}])
masked_b = (lmap.get(A) or {}).get(B_NM, "")
check("4e. unmet partner is masked in npc_scene label_maps",
      bool(masked_b) and masked_b != B_NM, f"lmap={lmap}")

# 4f. Fetch completion includes 'found in <Room>'
idle_engine._note_sighting(C, B, chapel_id, now_min - 2)
enriched = parley_turn.enrich_fetch_entry_reason(
    conn, C, f"I fetched {B_NM} at the lord's word; {B_NM} is here with me.", members=[C, B], locations=locs)
check("4f. fetch completion entry reason includes 'found in <Room>'",
      f"found in {chapel_name}" in enriched, repr(enriched))

# ---------------------------------------------------------------------------
# 5. Fight Aftermath, Court Verdict Memories & Kinship / Speaker Grounding (Req 5)
# ---------------------------------------------------------------------------
# 5a. Fight / knockout aftermath
ko_outcome = {
    "fight_id": f"probe_ko_{now_min}", "kind": "brawl", "room_id": hall_id,
    "ended_by": "out", "winner_side": "a", "drew_first": "", "log": [], "meta": {},
    "fighters": {
        A: {"side": "a", "sev_dealt": 1, "sev_taken": 0, "dead": False, "out": False, "fled": False, "yielded": False, "spared": False, "restrained": False, "weapon": "fists", "struck_yielding": False, "eldest_kin": ""},
        B: {"side": "b", "sev_dealt": 0, "sev_taken": 1, "dead": False, "out": True, "fled": False, "yielded": False, "spared": False, "restrained": False, "weapon": "fists", "struck_yielding": False, "eldest_kin": ""},
    },
}
locs_f = {A: hall_id, B: hall_id, C: hall_id}
conditions.remove(conn, B, "Wounded")
stress_b0 = int(affect.get_stress(conn, B) or 0)
fdids = fight._record_fight_law(conn, ko_outcome, now_min, [], locations=locs_f)
fmids = fight._ground_fight_aftermath(conn, ko_outcome, now_min, locations=locs_f, deed_ids=fdids)
b_conds = conditions.conditions_of(conn, B)
stress_b1 = int(affect.get_stress(conn, B) or 0)
c_mems = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.id IN $ms RETURN m.subjective_summary", {"c": C, "ms": fmids})]
b_mems = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.id IN $ms RETURN m.subjective_summary", {"c": B, "ms": fmids})]
d0_facts = (deeds.get(conn, fdids[0]) or {}).get("facts") if fdids else []
check("5a1. fight knockout tags deed with 'knockout' & records visible bruise state",
      bool(fdids) and "knockout" in (d0_facts or ()) and conditions.worst_sev(b_conds) >= 1,
      f"fdids={fdids} facts={d0_facts} conds={b_conds}")
check("5a2. fight knockout shifts stress & writes short-term memories on fighter and witness",
      stress_b1 > stress_b0 and any("knocked out" in m for m in b_mems) and any("knocked out" in m for m in c_mems),
      f"stress {stress_b0}->{stress_b1} b_mems={b_mems} c_mems={c_mems}")

# 5b. Court verdict memories (moot / town_court & church_court)
county_row = rows("MATCH (l:LocationNode {type: 'County'}) RETURN l.id ORDER BY l.id LIMIT 1")
county_id = county_row[0][0] if county_row else ""
case_moot = {"id": f"case_probe_moot_{now_min}", "crime": "theft", "accused_id": B, "fort_id": fort_id, "county_id": county_id}
town_court.record_judgement(conn, case_moot, "wite", A, now_min, ["court:town"], place_id=hall_id)
jm_moot = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.subjective_summary CONTAINS 'Court ruling (town court)' RETURN m.subjective_summary", {"c": A})]
dm_moot = [r[0] for r in rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) WHERE m.subjective_summary CONTAINS 'Court ruling (town court)' RETURN m.subjective_summary", {"c": B})]
check("5b1. town/moot ruling writes 2-line verdict memory on both judge and defendant",
      bool(jm_moot) and bool(dm_moot) and "\n" in jm_moot[-1] and "theft" in jm_moot[-1] and "fine (wite)" in dm_moot[-1],
      f"J={jm_moot} D={dm_moot}")

case_ch = {"id": f"case_probe_church_{now_min}", "crime": "adultery", "accused_id": B, "fort_id": fort_id, "county_id": county_id, "detail_obj": {}}
vm_ch = town_court.write_verdict_memories(conn, case_ch, "public_penance", A, now_min, court_label="church court")
ch_sums = [r[0] for r in rows("MATCH (m:MemoryNode) WHERE m.id IN $ms RETURN m.subjective_summary", {"ms": vm_ch})]
check("5b2. church-court ruling writes 2-line verdict memory with readable doom (no raw underscore)",
      len(vm_ch) == 2 and all("\n" in s and "adultery" in s and "public penance" in s and "public_penance" not in s for s in ch_sums),
      str(ch_sums))
ch_narrs = [r[0] for r in rows("MATCH (m:MemoryNode) WHERE m.id IN $ms RETURN m.narrative", {"ms": vm_ch})]
check("5b3. town_court.write_short_memory writes explicit non-NULL narrative STRING (Kuzu Law #10)",
      len(ch_narrs) == 2 and all(n == "" for n in ch_narrs), str(ch_narrs))

# 5c. Kinship-grounded summarizer & speaker-only attachment (reuse 4 existing NPCs; zero CREATE Character)
kin_rows = rows(
    "MATCH (c:Character) WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false "
    "AND NOT c.id IN $used RETURN c.id ORDER BY c.id LIMIT 4", {"used": [A, B, C, D]})
assert len(kin_rows) == 4, f"Need 4 extra NPCs for kinship fixture, got {len(kin_rows)}"
K_GP, K_P, K_U, K_N = (r[0] for r in kin_rows)
for _kc, _kg in ((K_GP, "Male"), (K_P, "Male"), (K_U, "Male"), (K_N, "Female")):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gender = $g", {"id": _kc, "g": _kg})
    conn.execute("MATCH (c:Character {id: $id})-[r:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]->(:Character) DELETE r", {"id": _kc})
    conn.execute("MATCH (:Character)-[r:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]->(c:Character {id: $id}) DELETE r", {"id": _kc})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": K_GP, "b": K_P})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": K_GP, "b": K_U})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_PARENT_OF]->(b)", {"a": K_P, "b": K_N})

u_clause = parley_turn.build_memory_kinship_clause(conn, K_U, K_N)
gp_clause = parley_turn.build_memory_kinship_clause(conn, K_GP, K_N)
p_clause = parley_turn.build_memory_kinship_clause(conn, K_P, K_N)
check("5c1. explicit kinship distinguishes niece & granddaughter from daughter",
      "your niece" in u_clause and "NOT your own child" in u_clause
      and "your granddaughter" in gp_clause and "NOT your own child" in gp_clause
      and p_clause == "your daughter",
      f"uncle={u_clause!r} gp={gp_clause!r} father={p_clause!r}")

sp_only = parley_turn.speaker_ids_from_turns(conn, [(A_NM, "Well met."), (B_NM, "Good morrow.")], candidate_ids=[A, B, C, D])
check("5c2. speaker_ids_from_turns attaches memories ONLY to actual speakers, never random bystanders",
      set(sp_only) == {A, B} and C not in sp_only and D not in sp_only, str(sp_only))

from db import when as _when_sc  # noqa: E402
masked_t = [("a bearded man", _when_sc.said("Keep quiet.", speaker_id=B))]
sp_masked = parley_turn.speaker_ids_from_turns(conn, masked_t, candidate_ids=[A, B, C, D])
stm_mid_m = main.write_scene_stm(A, masked_t, present_ids=[A, B, C, D], own=False)
stm_ab_m = {r[0] for r in rows("MATCH (m:MemoryNode {id: $m})-[:ABOUT_CHARACTER]->(t:Character) RETURN t.id", {"m": stm_mid_m})} if stm_mid_m else set()
check("5c3. masked speaker turn retains ABOUT_CHARACTER via stamped speaker_id (excludes bystander D)",
      sp_masked == [B] and B in stm_ab_m and D not in stm_ab_m, f"sp={sp_masked} stm={stm_ab_m}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
