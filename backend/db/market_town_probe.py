"""Open-air Market repair probe (B1-B9, MKT gate fixes).

One check per item B1-B9 that fails without the fix:
  B1  /api/hail keeps a Market Ground soul's live node (never re-homes to Settlement).
  B2  Fish Market is NOT the open-air market square (poi_generator, move_engine legacy
      plaza guard, trade_engine.MARKET_SUBCATS, street_crowd._MARKET_RE).
  B3  world_settlement_lot raising an unlinked Market seeds minted staff into
      main.character_locations at Market Ground immediately for /life.
  B4  move_engine.on_drawn_ground (Structure, Market Ground, lot:<i>), idle_engine
      guide arrival + abandon test, player_api._settle_drawn_arrival, main._pw_arr.
  B5  Market night/after-hours shut (room_shop, counter_view, buy, sell, note_haggle,
      master_facts; fair day extension), sleep_assign._bedrooms + tick_engine
      town_night target skip Market Ground, /life hides Asleep Market Ground souls.
  B6  _lord_at_market_ring requires lord on town + matching pose ref; master_facts,
      trade_api buy/sell/shop, and parley_turn armed haggle refuse away from market
      with no roll and no session latch.
  B7  npc_scene._street_town / scene_scope_of / scene_rooms / _player_sees run
      Market Ground talks in street mode; street_spots cold fallback places on market.
  B8  Old save standing in Market Ground: player_api._player_chain / player_hud lift
      before LOCATED_IN; _nav_from_chain omits plaza interior; place_player lifts MG.
  B9  cutpurse.cut case_trail present and cutpurse.step crowd include on_grounds.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe market_town_probe
"""
import datetime
import json
import os
import sys
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""))


if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import move_engine  # noqa: E402
import parley_turn  # noqa: E402
import player_api  # noqa: E402
import tick_engine  # noqa: E402
import trade_api  # noqa: E402
import world_api  # noqa: E402
from db import case_trail  # noqa: E402
from db import cutpurse  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import merchant_travel as mt  # noqa: E402
from db import npc_scene as ns  # noqa: E402
from db import poi_generator as pg  # noqa: E402
from db import pose_store  # noqa: E402
from db import probe_fixtures as pf  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import sleep_assign as sa  # noqa: E402
from db import street_crowd as sc  # noqa: E402
from db import town_fair as tf  # noqa: E402
from db import trade_engine as te  # noqa: E402
from db.generate_on_demand import (  # noqa: E402
    ensure_layout_geometry,
    load_cached_layout,
    materialize_single_lot,
    save_layout,
)
from db.placeholder_generator import generate_placeholder_staff, insert_placeholder_char  # noqa: E402

conn = main.conn
L = main.character_locations

# No model, ever (matches town_idle_probe / handshake_probe): main.py builds
# ai_client unconditionally, and hail_npc materializes placeholders on demand.
main.ai_client = None
tick_engine._ai_client = None
player_api._ai_client = None
main._llama_answers = lambda *a, **k: False
main.generate_placeholder_character_on_demand = lambda conn_, cid_: None


def rows(q, p=None):
    return ph.rows(conn, q, p)


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


PID = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id")[0][0]
TODAY = rows("MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 3, 1)
if hasattr(TODAY, "date"):
    TODAY = TODAY.date()


def set_clock(minute, day):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": day, "t": int(minute)})


# Find a town with a Market lot (preferring one with NO Market Structure in Kuzu for B3).
towns = [r[0] for r in rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id")]
TOWN = MKT_IDX = None
UNLINKED_TOWN = UNLINKED_IDX = None
OTHER_MKT_TOWN = OTHER_MKT_IDX = None
OTHER_TOWN = None
for t in towns:
    lay = load_cached_layout(t)
    if not lay:
        try:
            ensure_layout_geometry(conn, t)
            lay = load_cached_layout(t)
        except Exception:
            continue
    blds = (lay or {}).get("buildings") or []
    idx = next((i for i, b in enumerate(blds) if (b or {}).get("name") == "Market"), None)
    if idx is not None:
        if TOWN is None:
            TOWN, MKT_IDX = t, idx
        else:
            if OTHER_MKT_TOWN is None:
                OTHER_MKT_TOWN, OTHER_MKT_IDX = t, idx
            if OTHER_TOWN is None:
                OTHER_TOWN = t
        if (UNLINKED_TOWN is None and not (blds[idx] or {}).get("structure_id")
                and mt.market_structure_of(conn, t) is None):
            UNLINKED_TOWN, UNLINKED_IDX = t, idx
    elif OTHER_TOWN is None and t != TOWN:
        OTHER_TOWN = t

check("substrate: a town with a Market lot exists", TOWN is not None)
if TOWN is None:
    sys.exit(1)

lay0 = load_cached_layout(TOWN) or {}
MSID = (lay0.get("buildings") or [])[MKT_IDX].get("structure_id")
if not MSID:
    MSID, _ = materialize_single_lot(conn, TOWN, MKT_IDX)
MG = move_engine.entrance_room_of(MSID)
plan = sc.plan_for(TOWN, load_cached_layout(TOWN) or {})
cx, cz = plan.square_centre()
ORDINARY = next(TODAY + datetime.timedelta(days=k) for k in range(1, 14)
                if (TODAY + datetime.timedelta(days=k)).weekday() in (1, 2)
                and not tf.fair_on(conn, TOWN, TODAY + datetime.timedelta(days=k)))
set_clock(10 * 60, ORDINARY)

warden_cid = (te.shop_of(conn, MSID).get("master") or {}).get("cid")
if not warden_cid:
    generate_placeholder_staff(conn, MSID, "Market", current_date=TODAY)
    warden_cid = (te.shop_of(conn, MSID).get("master") or {}).get("cid")
    move_engine.seed_plaza_staff(MSID)
check("substrate: Market has Market Ground and a living Market Warden", bool(MG and warden_cid))

# ===== B1: /api/hail keeps a Market Ground soul's live node ==========================
L[PID] = TOWN
L[warden_cid] = MG
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx, "z": cz})
world_api.world_settlement_life(TOWN)
main.hail_npc(main.HailRequest(npc_id=warden_cid, at_x=cx, at_z=cz))
check("B1 /api/hail keeps a Market Ground soul at Market Ground (never set_npc_live onto Settlement)",
      L.get(warden_cid) == MG, f"loc={L.get(warden_cid)} want={MG}")
ie.release_hailed(warden_cid)

# ===== B2: Fish Market is NOT the open-air market square =============================
fnodes, _fedges = [], []
pg.generate_house_interior(fnodes, _fedges, "probe_b2_fish_gen", "Fish Market",
                           0.0, 0.0, 18.0, 20.0, 0.0, 0.0, TOWN)
frooms = [n for n in fnodes if n["type"] == "Room"]
check("B2 poi_generator gives a new Fish Market no plaza role or style.kind",
      bool(frooms) and all((r["blob"].get("room_role") != "plaza"
                            and (r["blob"].get("style") or {}).get("kind") != "plaza")
                           for r in frooms), str(frooms and frooms[0]["blob"]))

# Existing-save Fish Market whose room still carries role='plaza' / style.kind='plaza'
fish_sid, fish_rm = "loc_probe_b2_fish_struct", "loc_probe_b2_fish_room"
pf.create_full(conn, "LocationNode", {
    "id": fish_sid, "name": "Fish Market", "type": "Structure",
    "blob": json.dumps({"charter_subcategory": "Fish Market", "parent_settlement_id": TOWN}),
})
pf.create_full(conn, "LocationNode", {
    "id": fish_rm, "name": "Market Ground", "type": "Room",
    "blob": json.dumps({"room_role": "plaza", "style": {"kind": "plaza"}}),
})
conn.execute("MATCH (t:LocationNode {id: $t}), (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
             "CREATE (t)-[:CONTAINS]->(s), (s)-[:CONTAINS]->(r)",
             {"t": TOWN, "s": fish_sid, "r": fish_rm})
move_engine._grounds_cache.pop(fish_rm, None)
check("B2 legacy Fish Market room with role='plaza' is NOT town ground and stays enterable",
      move_engine.grounds_of(fish_rm) is None
      and move_engine._town_grounds_of(fish_rm) is None
      and move_engine.resolve_target(fish_sid) == (fish_rm, "Room", fish_sid)
      and "Fish Market" not in te.MARKET_SUBCATS
      and sc._MARKET_RE.search("Fish Market") is None,
      f"g={move_engine.grounds_of(fish_rm)} rt={move_engine.resolve_target(fish_sid)}")

# ===== B3: world_settlement_lot seeds newly minted Market staff at Market Ground =====
b3_town, b3_idx = UNLINKED_TOWN, UNLINKED_IDX
if b3_town is None:
    # Detach existing Market Structure(s) from another town on this copy so
    # sanitize_layout_links cannot re-link them and world_settlement_lot truly raises a fresh Market.
    b3_town, b3_idx = (OTHER_MKT_TOWN, OTHER_MKT_IDX) if OTHER_MKT_TOWN is not None else (TOWN, MKT_IDX)
    for (old_msid,) in rows(
        "MATCH (t:LocationNode {id: $t})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' AND s.blob CONTAINS '\"Market\"' RETURN s.id",
        {"t": b3_town},
    ):
        conn.execute(
            "MATCH (t:LocationNode {id: $t})-[r:CONTAINS]->(s:LocationNode {id: $s}) DELETE r",
            {"t": b3_town, "s": old_msid},
        )
    lay_b3 = load_cached_layout(b3_town) or {}
    lay_b3["buildings"][b3_idx] = dict(lay_b3["buildings"][b3_idx])
    lay_b3["buildings"][b3_idx]["structure_id"] = ""
    save_layout(b3_town, lay_b3)
b3_res = world_api.world_settlement_lot(b3_town, b3_idx)
b3_sid = b3_res["structure_id"]
b3_mg = move_engine.entrance_room_of(b3_sid)
b3_staff = [r[0] for r in rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
    "WHERE NOT 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
    {"s": b3_sid})]
b3_locs_now = [L.get(c) for c in b3_staff]    # snapshot BEFORE /life to prove lot raise itself seeded L
b3_life = world_api.world_settlement_life(b3_town)
b3_drawn = {p["id"] for p in b3_life["people"]}
# (the lot call raises the Market, or re-links the structure its lot already names: materialize_single_lot
#  reuses the lot's deterministic id, so a detached Market comes back as generated=False. Either way the
#  call seeds its staff - the case a player meets the first time he walks to an unraised market.)
check("B3 world_settlement_lot seeds the Market's staff into character_locations at Market Ground for /life",
      bool(b3_sid) and bool(b3_staff)
      and all(loc == b3_mg for loc in b3_locs_now)
      and any(c in b3_drawn for c in b3_staff),
      f"gen={b3_res.get('generated')} mg={b3_mg} locs={b3_locs_now} drawn={b3_drawn & set(b3_staff)}")
# Restore TOWN's handles if we reset TOWN's Market lot for B3
if b3_town == TOWN:
    MSID, MG = b3_sid, b3_mg
    warden_cid = (te.shop_of(conn, MSID).get("master") or {}).get("cid") or warden_cid

# ===== B4: ONE drawn-ground arrival system for the Market ============================
L[PID] = TOWN
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx, "z": cz})
lot_dest = f"lot:{MKT_IDX}"
check("B4 on_drawn_ground accepts Market Structure, Market Ground, and lot:<i> on the market (false away)",
      move_engine.on_drawn_ground(TOWN, MSID, cx, cz)
      and move_engine.on_drawn_ground(TOWN, MG, cx, cz)
      and move_engine.on_drawn_ground(TOWN, lot_dest, cx, cz)
      and not move_engine.on_drawn_ground(TOWN, MSID, cx + 200.0, cz + 200.0)
      and ie.at_lead_dest(conn, TOWN, MSID)
      and ie.at_lead_dest(conn, TOWN, MG))

# Guide arrival in MG while lord stands on TOWN at the market ring settles immediately (no stranded lead_arrived)
guide_cid = "probe_b4_guide"
insert_placeholder_char(conn, guide_cid, "Aldric Guide", datetime.date(1035, 1, 1), "Male",
                        is_noble=False, roles=["Resident"], dynasty="")
L[guide_cid] = MG
ie._note(guide_cid).pop("lead", None)
ie._note(guide_cid).pop("lead_arrived", None)
ie._note(guide_cid)["lead"] = {
    "dest": MG, "dest_name": "Market Square", "t_cid": PID,
    "seeker_name": "Aldric Guide", "waits": 0, "started": de.now_abs(conn),
}
main.active_parley_members.add(guide_cid)
ie._advance_leads(conn, TOWN, L, [], PID, [], de.now_abs(conn))
check("B4 guide arriving in Market Ground while lord stands at the market ring settles without stranding lead_arrived",
      "lead" not in ie._note(guide_cid) and "lead_arrived" not in ie._note(guide_cid),
      str(ie._note(guide_cid)))

# Guide arrived ahead -> lead_arrived parked -> lord walks onto market ring -> _settle_drawn_arrival clears it
ie._note(guide_cid)["lead_arrived"] = {
    "dest": MG, "dest_name": "Market Square", "t_cid": PID,
    "name": "Aldric Guide", "arrived_min": de.now_abs(conn),
}
player_api._settle_drawn_arrival(PID, TOWN, cx, cz)
check("B4 _settle_drawn_arrival settles pending lead_arrived when lord steps onto the market ring",
      "lead_arrived" not in ie._note(guide_cid) and (ie._arrived.get(guide_cid) or {}).get("dest") == MG,
      f"note={ie._note(guide_cid)} arr={ie._arrived.get(guide_cid)}")

# _pw_arr mark_arrived records the Market (resolved_from), not the whole Settlement
# Arm the walking hold first (player_walk() clears itself without a live walking hold).
L[guide_cid] = TOWN
ie.begin_pose(conn, "hold_hands", [PID, guide_cid], de.now_abs(conn), L)
main.active_parley_members.add(guide_cid)
ie.set_player_walk(PID, MSID, guide_cid)
main.travel_to_room(main.TravelRequest(room_id=MSID))
check("B4 _pw_arr mark_arrived records Market resolved_from rather than Settlement",
      ie.player_walk() is None and (ie._arrived.get(guide_cid) or {}).get("dest") == MSID,
      f"pw={ie.player_walk()} arr={ie._arrived.get(guide_cid)}")
ie.clear_held_poses()
main.active_parley_members.discard(guide_cid)

# ===== B5: the market at night =======================================================
L[PID] = TOWN
L[warden_cid] = MG
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx, "z": cz})
import world_clock as _wc_mt
_ord_cl = _wc_mt.market_hours(ORDINARY, is_fair=False)[1]
set_clock(_ord_cl, ORDINARY)    # seasonal ordinary close -> shut
rs_shut = te.room_shop(conn, MSID, pid=PID)
cv_shut = te.counter_view(conn, PID, MSID)
buy_shut = te.buy(conn, PID, MSID, "loaf")
hag_shut = te.note_haggle(conn, TOWN, warden_cid, "success")
mf_shut = te.master_facts(conn, warden_cid, TOWN)
check("B5 Market shuts at seasonal market_hours close (room_shop, counter_view, buy, note_haggle, master_facts)",
      bool(rs_shut and rs_shut.get("shut"))
      and cv_shut.get("ok") is False and cv_shut.get("reason") == rs_shut["shut"]
      and buy_shut.get("ok") is False and buy_shut.get("reason") == rs_shut["shut"]
      and hag_shut is None
      and not any(l.startswith("FOR SALE:") for l in mf_shut),
      f"rs={rs_shut} cv={cv_shut} buy={buy_shut} hag={hag_shut} mf={mf_shut}")

# Fair day stays open past ordinary close until seasonal fair close
fair_day = next((datetime.date(TODAY.year, 6, 1) + datetime.timedelta(days=k)
                 for k in range(95)
                 if tf.fair_on(conn, TOWN, datetime.date(TODAY.year, 6, 1) + datetime.timedelta(days=k))), None)
if fair_day is not None:
    _f_ord_cl = _wc_mt.market_hours(fair_day, is_fair=False)[1]
    _f_cl = _wc_mt.market_hours(fair_day, is_fair=True)[1]
    set_clock(_f_ord_cl + 5, fair_day)
    rs_fair_open = te.room_shop(conn, MSID, pid=PID)
    set_clock(_f_cl, fair_day)
    rs_fair_shut = te.room_shop(conn, MSID, pid=PID)
    check("B5 fair day stays open past ordinary close and shuts at seasonal fair close",
          _f_cl > _f_ord_cl and rs_fair_open.get("shut") is None and bool(rs_fair_shut.get("shut")),
          f"ord={_f_ord_cl} fair={_f_cl} open={rs_fair_open} shut={rs_fair_shut}")

# sleep_assign._bedrooms skips open-air Market Ground; tick_engine town_night never picks MG
check("B5 sleep_assign._bedrooms skips open-air Market Ground",
      sa._bedrooms(conn, MSID) == [], str(sa._bedrooms(conn, MSID)))
conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": warden_cid})
conn.execute("MATCH (c:Character {id: $c})-[r:SLEEPS_AT]->(:LocationNode) DELETE r", {"c": warden_cid})
conn.execute("MATCH (c:Character {id: $c}), (r:LocationNode {id: $r}) CREATE (c)-[:SLEEPS_AT]->(r)",
             {"c": warden_cid, "r": MG})
set_clock(2 * 60, ORDINARY)
L[PID] = TOWN
L[warden_cid] = MG
main.active_parley_members.discard(warden_cid)
ie.release_hailed(warden_cid)
tick_engine._schedule_pass(1, [], dispatch_idle=False, heavy=False, ambience=False, walk=False)
check("B5 tick_engine town_night never picks open-air Market Ground as sleeping target",
      L.get(warden_cid) != MG, f"loc={L.get(warden_cid)} mg={MG}")

# /life hides an Asleep Market Ground soul at 02:00 unless in parley
set_clock(2 * 60, ORDINARY)
L[warden_cid] = MG
life_night = world_api.world_settlement_life(TOWN)
drawn_night = {p["id"] for p in life_night["people"]}
main.active_parley_members.add(warden_cid)
life_night_parley = world_api.world_settlement_life(TOWN)
drawn_night_parley = {p["id"] for p in life_night_parley["people"]}
main.active_parley_members.discard(warden_cid)
check("B5 /life hides Asleep Market Ground soul at night (draws when in parley)",
      warden_cid not in drawn_night and warden_cid in drawn_night_parley,
      f"night={warden_cid in drawn_night} parley={warden_cid in drawn_night_parley}")

# ===== B6: _lord_at_market_ring & parley_turn armed haggle walk-away =================
set_clock(10 * 60, ORDINARY)
# Pose whose ref names another room/town is NEVER at the market
L[PID] = TOWN
pose_store.set_pose(conn, PID, {"kind": "interior", "ref": fish_rm, "x": 1.0, "z": 1.0})
check("B6 _lord_at_market_ring and master_facts reject a pose whose ref names another room",
      not te._lord_at_market_ring(conn, TOWN, pid=PID, master_cid=warden_cid)
      and te.master_facts(conn, warden_cid, MG) == [])

# Lord on another node altogether (even with no pose) is NOT at the market
pose_store.clear_pose(conn, PID)
L[PID] = fish_rm
check("B6 _lord_at_market_ring and master_facts reject a lord standing off the town",
      not te._lord_at_market_ring(conn, TOWN, pid=PID, master_cid=warden_cid)
      and te.master_facts(conn, warden_cid, MG) == []
      and trade_api.get_shop(MSID).get("not_here") is True)

# Armed haggle sent after walking away from the market ring: refused with no roll and no latch
L[PID] = TOWN
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx + 200.0, "z": cz + 200.0})
sess_b6 = types.SimpleNamespace(challenge_rolls={})
actor_b6 = {"id": PID, "name": "Lord"}
winner_b6 = {"id": warden_cid, "name": "Warden"}
dir_b6, roll_b6 = parley_turn._run_challenge(
    main, conn, None, actor_b6, winner_b6, "knock off a penny",
    trade_side_effects=True, tag="probe", sess=sess_b6,
    attempt={"ctype": "haggle", "stake": "low"}, player=actor_b6)
check("B6 armed haggle away from the market ring is refused with no roll and no session latch",
      dir_b6 is None and roll_b6 is None and not sess_b6.challenge_rolls,
      f"dir={dir_b6!r} roll={roll_b6!r} rolls={sess_b6.challenge_rolls}")

# ===== B7: npc_scene Market Ground runs in town's street mode ========================
ns._STREET_TOWN.pop(MG, None)
check("B7 npc_scene._street_town and scene_scope_of resolve Market Ground to its town",
      ns._street_town(conn, {"room": MG}) == TOWN and ns.scene_scope_of(conn, MG) == TOWN,
      f"st={ns._street_town(conn, {'room': MG})} sc={ns.scene_scope_of(conn, MG)}")

L[PID] = TOWN
L[warden_cid] = MG
L[guide_cid] = MG
earshot._SPOTS.pop(TOWN, None)
ns._STREET_MEMO["key"] = None
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx, "z": cz})
_lord_sp, _spots_b7 = ns.street_spots(conn, TOWN, [warden_cid, guide_cid], PID, L)
check("B7 street_spots cold fallback places Market Ground souls on the market",
      _spots_b7.get(warden_cid) is not None
      and (plan.market is None or plan.on_market(*_spots_b7[warden_cid])),
      str(_spots_b7))

prev_scene = ns._scene
ns._scene = {"room": MG, "a": {"cid": warden_cid, "name": "Warden"},
             "b": {"cid": guide_cid, "name": "Aldric Guide"}, "members": []}
sees_near = ns._player_sees(L, PID, conn, [warden_cid])
pose_store.set_pose(conn, PID, {"kind": "settlement", "ref": TOWN, "x": cx + 200.0, "z": cz + 200.0})
sees_far = ns._player_sees(L, PID, conn, [warden_cid])
ns._scene = prev_scene
check("B7 lord at the market hears a Market Ground talk and walking away stops hearing it",
      TOWN in ns.scene_rooms({"room": MG}) and sees_near and not sees_far,
      f"near={sees_near} far={sees_far}")

# ===== B8: old save standing in Market Ground lifted before /api/player/hud ==========
conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": PID})
conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
             {"c": PID, "l": MG})
L.pop(PID, None)
pose_store.clear_pose(conn, PID)
hud_b8 = player_api.player_hud()
hud_nav = (hud_b8.get("location") or {}).get("nav") or {}
hud_text = str((hud_b8.get("location") or {}).get("text") or "")
check("B8 old save in Market Ground: player_hud lifts to Settlement before reading LOCATED_IN",
      L.get(PID) == TOWN and hud_nav.get("settlement") == TOWN
      and "room" not in hud_nav and "interior" not in hud_nav
      and "Market Ground" not in hud_text,
      f"loc={L.get(PID)} nav={hud_nav} text={hud_text!r}")

npc_nav_b8 = player_api._nav_from_chain([
    {"id": MG, "name": "Market Ground", "type": "Room", "x": 0.0, "y": 0.0},
    {"id": MSID, "name": "Market", "type": "Structure", "x": 0.0, "y": 0.0},
    {"id": TOWN, "name": "Town", "type": "Settlement", "x": 0.0, "y": 0.0},
])
placed_b8 = move_engine.place_player(MG)
check("B8 _nav_from_chain omits plaza interior and place_player lifts Market Ground to Settlement",
      npc_nav_b8.get("settlement") == TOWN and "room" not in npc_nav_b8
      and "interior" not in npc_nav_b8 and placed_b8 == TOWN,
      f"nav={npc_nav_b8} placed={placed_b8}")

# ===== B9: cutpurse includes Market Ground souls via on_grounds ======================
thief_b9, vic_b9, bys_b9 = "probe_b9_thief", "probe_b9_victim", "probe_b9_bystander"
for cid_9, nm_9, gold_9 in ((thief_b9, "Cut Thief", 5), (vic_b9, "Cut Victim", 100), (bys_b9, "Cut Eye", 10)):
    insert_placeholder_char(conn, cid_9, nm_9, datetime.date(1035, 1, 1), "Male",
                            is_noble=False, roles=["Resident"], dynasty="")
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": cid_9, "g": gold_9})
locs_b9 = {thief_b9: TOWN, vic_b9: TOWN, bys_b9: MG}
cut_res = cutpurse.cut(conn, TOWN, thief_b9, vic_b9, 10, de.now_abs(conn),
                       ORDINARY.toordinal(), 99, locs_b9, PID, [])
trail_b9 = case_trail.trail_of(conn, cut_res["deed"]) if cut_res else None
check("B9 cutpurse.cut includes Market Ground bystanders in case_trail present",
      bool(cut_res and trail_b9 and bys_b9 in (trail_b9.get("present") or [])),
      f"trail={trail_b9}")

# cutpurse.step counts Market Ground souls in crowd (even with 0 souls on bare TOWN)
step_crowd = {}
for k in range(cutpurse.CROWD_MIN + 2):
    cid_s = f"probe_b9_mg_{k}"
    insert_placeholder_char(conn, cid_s, f"Market Folk {k}", datetime.date(1035, 1, 1), "Male",
                            is_noble=False, roles=["Resident"], dynasty="")
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 200", {"c": cid_s})
    if k == 0:
        tf.VISITING[cid_s] = {"sid": TOWN}
    else:
        conn.execute("MATCH (c:Character {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:LOCATED_IN]->(s)",
                     {"c": cid_s, "s": TOWN})
    step_crowd[cid_s] = MG
# Find a (day, slot) in HOUR_FROM..HOUR_TO where day_ok, _h01 < P_SLOT, and not storming
hit_day, hit_slot = None, None
for dk in range(1, 45):
    cand_d = TODAY + datetime.timedelta(days=dk)
    if not cutpurse.day_ok(conn, TOWN, cand_d):
        continue
    for sl in range(cutpurse.HOUR_FROM * 60 // cutpurse.SLOT_MIN,
                    cutpurse.HOUR_TO * 60 // cutpurse.SLOT_MIN):
        m_day = sl * cutpurse.SLOT_MIN + 5
        if (cutpurse._h01(f"cut|{TOWN}|{cand_d.toordinal()}|{sl}") < cutpurse.P_SLOT
                and cutpurse._wet(conn, TOWN, m_day) < 2):
            hit_day, hit_slot = cand_d, sl
            break
    if hit_day is not None:
        break
if hit_day is not None:
    cutpurse._DONE.pop((TOWN, hit_day.toordinal(), hit_slot), None)
    step_out = cutpurse.step(conn, TOWN, step_crowd, PID,
                             hit_day.toordinal() * 1440 + hit_slot * cutpurse.SLOT_MIN + 5,
                             events_out=[], g_date=hit_day)
    check("B9 cutpurse.step includes Market Ground souls in crowd pool",
          bool(step_out and step_out.get("deed")), str(step_out))
else:
    check("B9 substrate: found a dry market/fair slot for cutpurse.step", False)
tf.VISITING.pop("probe_b9_mg_0", None)

set_clock(480, TODAY)
pose_store.clear_pose(conn, PID)
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    print("FAILED:")
    for f in FAILED:
        print(f"  {f}")
sys.exit(1 if FAILED else 0)
