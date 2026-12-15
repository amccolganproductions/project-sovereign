"""
Met/named wire probe (homes & honest strangers, workstream B).

Presence is not acquaintance and a name is not a face. The wire must keep
three ideas apart: `met` (HAS_MET — figure, portrait, dossier depth),
`named` (KNOWS_NAME — abstract name knowledge), and mere presence (never
creates either). Pins, on a booted world copy:

  M1  honest wire    — /api/room ships met = the actual HAS_MET edge; the
                       unmet carry no figure and no real name (station
                       descriptors only, however famous).
  M2  named ≠ met    — a heraldry-named unmet noble is named, unmet,
                       descriptor-labeled, figureless.
  M3  the flood undone — artificially mint evidence-free HAS_MET, re-arm
                       the marker, boot the doctor: bogus edges die,
                       kin/council/conversation survivors stand; a second
                       run is a no-op.
  M4  portrait queue — pruned to souls the world still calls met.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 met_wire_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402  — boots the world copy exactly as uvicorn would

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail else ""))


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
prow = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id")
player_id = prow[0][0] if prow else None
check("M0 player exists", bool(player_id))

real_names = {r[0]: r[1] for r in rows("MATCH (c:Character) RETURN c.id, c.name")}

# Walk the player into his keep so the roster is a real room (a cold boot
# may leave him outdoors, where /api/room shows nobody).
fort_room = None
prow2 = rows(
    "MATCH (p:Character {id: $pid})-[:LOCATED_IN]->(l:LocationNode) "
    "RETURN l.id, l.type", {"pid": player_id})
nid, ntype = (prow2[0] if prow2 else (None, None))
fort_id = None
for _ in range(4):
    if not nid:
        break
    if ntype == "Fortification":
        fort_id = nid
        break
    up = rows("MATCH (a:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
              "RETURN a.id, a.type", {"id": nid})
    if not up:
        break
    nid, ntype = up[0]
fort_rooms = []
if fort_id:
    fort_rooms = [r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode) "
        "WHERE b.type = 'Structure' AND r.type = 'Room' "
        "RETURN r.id ORDER BY r.id", {"f": fort_id})]

met_now = {r[0] for r in rows(
    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(b:Character) RETURN DISTINCT b.id",
    {"pid": player_id})}

# --- M1/M2: the wire — walk rooms until we stand in a peopled one ----------
payload = main.get_room_details()
for rid in fort_rooms[:8]:
    if payload.get("npcs"):
        break
    main.travel_to_room(main.TravelRequest(room_id=rid))
    payload = main.get_room_details()
npcs = list(payload.get("npcs") or [])
check("M1a the roster is a room, not a census", 0 < len(npcs) <= 60,
      f"{len(npcs)} in room")

# (kin are HAS_MET-seeded at boot, so the family belt-and-braces in the
# payload's `met` never disagrees with the edge set)
bad_met = [n["id"] for n in npcs
           if bool(n.get("met")) != (n["id"] in met_now)]
check("M1b wire met == HAS_MET edge", not bad_met, f"{bad_met[:3]}")

# Every soul is a body (8f6512f7 / d80e4691, bug inbox 10-20: an unmet child was
# drawn adult-sized), so the unmet DO carry a figure now - what they must never
# carry is the exact age: figure_of exposes only an age_bucket.
leaky_figures = [n["id"] for n in npcs if not n.get("met") and n.get("figure")
                 and ("age" in n["figure"] or "dob" in n["figure"])]
check("M1c the unmet carry a figure but never an exact age",
      not leaky_figures, f"{leaky_figures[:3]}")

leaky_names = [n["id"] for n in npcs
               if not n.get("met") and n.get("name") == real_names.get(n["id"])]
check("M1d the unmet carry no real name", not leaky_names, f"{leaky_names[:3]}")

named_unmet = [n for n in npcs if n.get("named") and not n.get("met")]
if named_unmet:
    sample = named_unmet[0]
    check("M2 named-but-unmet ships a descriptor",
          str(sample.get("name", "")).lower().startswith(("a ", "an ")),
          f"{sample.get('name')!r}")
else:
    print("SKIP M2 — no named-but-unmet soul in this room")

# --- M3: the flood undone --------------------------------------------------
# Mint evidence-free acquaintances with distant strangers (no kin edge, no
# SPOKE_WITH, no facts, no earned name, not of the player's roof — pure
# flood artifacts the doctor must delete without survivors).
fort_tree = []
if fort_id:
    from db.roster import fort_tree_ids as _ftids
    fort_tree = list(_ftids(conn, fort_id))
strangers = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND NOT 'Player' IN c.roles "
    "AND NOT EXISTS { MATCH (c)-[:HAS_MET]-(p:Character {id: $pid}) } "
    "AND NOT EXISTS { MATCH (c)-[:SPOKE_WITH]-(p2:Character {id: $pid}) } "
    "AND NOT EXISTS { MATCH (c)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO|WIDOW_OF]-"
    "(p3:Character {id: $pid}) } "
    "AND NOT EXISTS { MATCH (p4:Character {id: $pid})-[k:KNOWS_FACT]->(c) } "
    "AND NOT EXISTS { MATCH (p5:Character {id: $pid})-[n:KNOWS_NAME]->(c) "
    "  WHERE coalesce(n.via, '') <> 'seeded' } "
    "AND NOT EXISTS { MATCH (c)-[:LOCATED_IN]->(l:LocationNode) "
    "  WHERE l.id IN $tree } "
    "AND coalesce(c.council_of, '') <> $pid "
    "RETURN c.id ORDER BY c.id LIMIT 40",
    {"pid": player_id, "tree": fort_tree})]
check("M3a found flood-candidate strangers", len(strangers) >= 10,
      f"{len(strangers)}")

for cid in strangers:
    main.ensure_has_met(conn, player_id, cid)
minted = {r[0] for r in rows(
    "MATCH (p:Character {id: $pid})-[:HAS_MET]->(b:Character) "
    "WHERE b.id IN $ids RETURN b.id", {"pid": player_id, "ids": strangers})}
check("M3b flood minted", len(minted) == len(strangers),
      f"{len(minted)}/{len(strangers)}")

survivors_before = {r[0] for r in rows(
    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(b:Character) "
    "WHERE EXISTS { MATCH (p)-[:SPOKE_WITH]-(b) } "
    "OR EXISTS { MATCH (p)-[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(b) } "
    "OR b.council_of = $pid RETURN DISTINCT b.id", {"pid": player_id})}

conn.execute("MATCH (g:GameState) SET g.met_repair_v1 = false")
removed = main.repair_met_flood(conn)
check("M3c doctor unmade the flood", removed >= len(strangers) * 0.9,
      f"removed {removed}, minted {len(strangers)}")

still_met = {r[0] for r in rows(
    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(b:Character) "
    "WHERE b.id IN $ids RETURN DISTINCT b.id",
    {"pid": player_id, "ids": strangers})}
check("M3d no flood edge survives", not still_met, f"{sorted(still_met)[:3]}")

survivors_after = {r[0] for r in rows(
    "MATCH (p:Character {id: $pid})-[:HAS_MET]-(b:Character) "
    "RETURN DISTINCT b.id", {"pid": player_id})}
check("M3e evidence-bearing acquaintances survive",
      survivors_before <= survivors_after,
      f"lost {sorted(survivors_before - survivors_after)[:3]}")

removed_again = main.repair_met_flood(conn)
check("M3f second run is a marker-guarded no-op", removed_again == 0,
      f"{removed_again}")

# --- M4: portrait queue ----------------------------------------------------
try:
    import portrait_engine as _pe
    q = _pe._load_queue(conn)
    unmet_q = [c for c in q if not _pe.has_met(conn, c)]
    check("M4 portrait queue holds only the met", not unmet_q,
          f"{len(unmet_q)} unmet of {len(q)}")
except Exception as e:
    check("M4 portrait queue holds only the met", False, str(e))

# --- M5: stranger activity masking (#23) -------------------------------------
from db import presence_payload as _pp_m  # noqa: E402
check("M5a visible_activity hides private schedules when unmet, keeps visual tags",
      _pp_m.visible_activity("Visiting Eirik Brook at Northwatch Castle", False) is None
      and _pp_m.visible_activity("Visiting kin", False) is None
      and _pp_m.visible_activity("At the hearth", False) is None
      and _pp_m.visible_activity("Serving at council", False) is None
      and _pp_m.visible_activity("At their letters", False) is None
      and _pp_m.visible_activity("At the market", False) == "At the market"
      and _pp_m.visible_activity("About the streets", False) == "About the streets"
      and _pp_m.visible_activity("At their labours", False) == "At their labours"
      and _pp_m.visible_activity("On patrol", False) == "On patrol"
      and _pp_m.visible_activity("Asleep", False) == "Asleep"
      and _pp_m.visible_activity("At drill in the yard", False) == "At drill in the yard"
      and _pp_m.visible_activity("Visiting Eirik Brook at Northwatch Castle", True)
      == "Visiting Eirik Brook at Northwatch Castle")

if strangers and fort_rooms:
    import world_api as _wa_m  # noqa: E402
    _str_id = strangers[0]
    _prev_str_loc = main.character_locations.get(_str_id)
    _prev_pid_loc = main.character_locations.get(player_id)
    _sett_r = rows("MATCH (s:LocationNode {type: 'Settlement'}) RETURN s.id ORDER BY s.id LIMIT 1")
    try:
        conn.execute("MATCH (c:Character {id: $id}) SET c.is_placeholder = false", {"id": _str_id})
        if _sett_r:
            _sid_m = _sett_r[0][0]
            main.character_locations[_str_id] = _sid_m
            main.character_locations[player_id] = _sid_m
            _life_m = _wa_m.world_settlement_life(_sid_m, consume=False)
            _unmet_life = [p for p in (_life_m.get("people") or []) if not p.get("met")]
            check("M5b /life masks unmet strangers' private activity",
                  bool(_unmet_life) and all(
                      p.get("activity") is None
                      or p.get("activity") in _pp_m._VISUAL_ACTIVITIES
                      or bool(_pp_m._VISUAL_ACT_RX.search(str(p.get("activity"))))
                      for p in _unmet_life),
                  f"n={len(_unmet_life)} acts={[p.get('activity') for p in _unmet_life[:5]]}")
            from db import schedule_model as _sm_life
            _orig_rs_m = _sm_life.resolve_schedule
            _priv_life_p = None
            try:
                def _rs_priv_m(_conn, _cid, *a, **kw):
                    if _cid == _str_id:
                        return {"activity": "Visiting Eirik Brook at Northwatch Castle",
                                "node": {"id": _sid_m, "type": "Settlement", "name": ""}}
                    return _orig_rs_m(_conn, _cid, *a, **kw)
                _sm_life.resolve_schedule = _rs_priv_m
                main.character_locations[_str_id] = _sid_m
                _life_priv = _wa_m.world_settlement_life(_sid_m, consume=False)
                _priv_life_p = next((p for p in (_life_priv.get("people") or [])
                                     if p.get("id") == _str_id), None)
            finally:
                _sm_life.resolve_schedule = _orig_rs_m
            check("M5b2 /life masks monkeypatched private schedule to None for unmet stranger",
                  _priv_life_p is not None and not _priv_life_p.get("met")
                  and _priv_life_p.get("activity") is None,
                  f"priv_p={_priv_life_p}")
        if _prev_pid_loc:
            main.character_locations[player_id] = _prev_pid_loc
        main.travel_to_room(main.TravelRequest(room_id=fort_rooms[0]))
        main.character_locations[_str_id] = fort_rooms[0]
        _rm_m = main.get_room_details()
        _rnpc = next((n for n in (_rm_m.get("npcs") or []) if n["id"] == _str_id), None)
        check("M5c /api/room masks unmet stranger private activity",
              _rnpc is not None and not _rnpc.get("met")
              and (_rnpc.get("activity") is None
                   or _rnpc.get("activity") in _pp_m._VISUAL_ACTIVITIES
                   or bool(_pp_m._VISUAL_ACT_RX.search(str(_rnpc.get("activity"))))),
              f"rnpc={_rnpc.get('activity') if _rnpc else None!r}")
        from db import door_state as _ds_m, drama_engine as _de_m, room_preload as _rp_m, schedule_model as _sm_m
        _orig_cta, _orig_ca = main.castle_time_activity, _sm_m.castle_activity
        _occ, _pre, _got_ap = None, None, False
        try:
            main.castle_time_activity = lambda *_a, **_kw: "Visiting Eirik Brook at Northwatch Castle"
            _sm_m.castle_activity = lambda *_a, **_kw: ("court", "Visiting Eirik Brook at Northwatch Castle")
            for _cand_r in fort_rooms[:6]:
                main.travel_to_room(main.TravelRequest(room_id=_cand_r))
                for _ap in (main.get_room_details().get("adjacent_presence") or []):
                    if _ap.get("via_room") or _ap.get("door") not in ("open", "closed"):
                        continue
                    _ar = _ap["room_id"]
                    _ds_m.set_state(conn, _cand_r, _ar, "open", player_id, _cand_r, _de_m.now_abs(conn))
                    main.character_locations[_str_id] = _ar
                    _rp_m._MEMO.clear()
                    _ap2 = next((a for a in (main.get_room_details().get("adjacent_presence") or [])
                                 if a.get("room_id") == _ar), {})
                    if _ap2.get("preload") is not None:
                        _occ = next((o for o in (_ap2.get("occupants") or []) if o.get("id") == _str_id), None)
                        _pre = next((p for p in (_ap2.get("preload") or []) if p.get("id") == _str_id), None)
                        _got_ap = True
                        break
                if _got_ap:
                    break
        finally:
            main.castle_time_activity, _sm_m.castle_activity = _orig_cta, _orig_ca
            _rp_m._MEMO.clear()
        check("M5d /api/room adjacent_presence occupants and preload mask unmet stranger private activity",
              _got_ap and _occ is not None and _occ.get("activity") is None
              and _pre is not None and not _pre.get("met") and _pre.get("activity") is None,
              f"got={_got_ap} occ={_occ} pre={_pre}")
    finally:
        if _prev_str_loc:
            main.character_locations[_str_id] = _prev_str_loc
        if _prev_pid_loc:
            main.character_locations[player_id] = _prev_pid_loc

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed.")
sys.exit(1 if FAILED else 0)
