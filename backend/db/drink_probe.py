"""
Drink probe — the cup and the bite are DEEDS, on the drinker's own sheet.

THE LAWS THIS PINS (the deed overhaul, A4)
------------------------------------------
The 2026-09-26 playtest: "A cup of wine…" on the object wheel was prose in the
pen, nothing executed it, and the close-of-talk Reckoning guessed the drinker
from the transcript — it made the lord's mother Drunk off the lord's own cup.
Now:

  1. a player `drink` token raises ONLY the player's cups, and at the
     threshold puts Tipsy / Drunk on the player alone; nobody in the room is
     touched;
  2. an NPC's `act_engine.consume(..., 'drink')` makes only that NPC
     Tipsy / Drunk, at the same thresholds;
  3. a Reckoning verdict naming the player AND an NPC in `drank_wine` for a
     talk the player is in changes neither;
  4. an NPC-only background verdict makes nobody Drunk or Tipsy (only cups do);
  5. `eat` fills hunger;
  6. the deed payload names the drinker.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe drink_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import act_engine      # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import needs                       # noqa: E402
from db import reckoning as rk             # noqa: E402
from db import temp_traits_engine as tte   # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
tte.ensure_temp_traits_schema(conn)


def cards(cid):
    now = de.now_abs(conn)
    return {t.get("trait") for t in (tte.get_active_temp_traits(conn, cid, now)
                                     or [])} & {"Tipsy", "Drunk"}


def cups(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN coalesce(c.drink_cups, 0)",
             {"id": cid})
    return int(r[0][0]) if r else -1


def sober(cid):
    """A clean slate: no cards, no cups in the window."""
    conn.execute("MATCH (c:Character {id: $id}) SET c.temp_traits = '[]', "
                 "c.drink_cups = 0, c.last_drink_min = 0", {"id": cid})


def is_drunkard(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN "
             "coalesce(c.visible_traits, []), coalesce(c.hidden_traits, [])",
             {"id": cid})
    return bool(r) and "Drunkard" in (list(r[0][0]) + list(r[0][1]))


pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL "
    "RETURN c.id, c.name ORDER BY c.id LIMIT 40")]
souls = [s for s in souls if not is_drunkard(s[0])]
(A, A_name), (B, B_name), (C, C_name) = souls[0], souls[1], souls[2]
print(f"player {pname}; A {A_name}; B {B_name}; C {C_name}")

from db import econ, finance_engine as fe, keep_table as kt, noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
# S1b (2026-12-07): _act_consume gates eat/drink on a real stocked board or bottle
# (never thin air in an unstocked Solar or dry legacy barn). Seat the cast in the
# keep's dining hall (or stock a bottle at hand) and stock the fort's barn honestly.
_fort_rooms = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode {type: 'Structure'})"
    "-[:CONTAINS]->(r:LocationNode {type: 'Room'}) RETURN r.id, r.name ORDER BY r.id",
    {"f": fort_id})
_hall_id = next((rid for rid, _nm in _fort_rooms if kt.is_dining_room(conn, rid)), None)
if _hall_id:
    move_engine._write_both(pid, _hall_id)
with econ.ECON_LOCK:
    _est = econ.load(conn)
    _barn = econ.barn(_est, fort_id)
    _barn["grain_sack"] = max(40.0, float(_barn.get("grain_sack") or 0.0))
    _barn["ale_cask"] = max(5.0, float(_barn.get("ale_cask") or 0.0))
    _barn["wine_cask"] = max(3.0, float(_barn.get("wine_cask") or 0.0))
    econ.sync_larder(conn, _est, fort_id)
    econ.save(conn, _est)
_fin = fe._load_state(conn) or {}
if isinstance(_fin.get("barn_shortfall"), dict) and fort_id in _fin["barn_shortfall"]:
    _fin["barn_shortfall"].pop(fort_id, None)
    fe._save_state(conn, _fin)
room = main.character_locations.get(pid)
if not _hall_id:
    kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=room, now_min=de.now_abs(conn))
for cid in (A, B, C):
    move_engine._write_both(cid, room)
player_row, npcs = main.fetch_characters(main.conn)
for cid in (pid, A, B, C):
    sober(cid)


def drink_token():
    now = de.now_abs(conn)
    beats, _e, act, _r, _pc, _v, _l = main._execute_player_tokens(
        conn, player_row, npcs, [{"verb": "drink"}], now)
    return beats, act


# ---------------------------------------------------------------------------
# 1. The player's token: his cups, his card, nobody else's.
# ---------------------------------------------------------------------------
beats1, act1 = drink_token()
check("1a a drink token executes through the act lane",
      bool(act1) and act1.get("ok") and act1.get("act") == "drink")
check("1b one cup on the player", cups(pid) == 1)
check("1c no card at one cup", cards(pid) == set())
beats2, act2 = drink_token()
check("1d two cups -> Tipsy on the player", cups(pid) == 2
      and cards(pid) == {"Tipsy"})
drink_token()
beats4, act4 = drink_token()
check("1e four cups -> Drunk on the player, Tipsy replaced",
      cups(pid) == 4 and cards(pid) == {"Drunk"})
check("1f nobody in the room drank: A, B, C have no cups",
      cups(A) == 0 and cups(B) == 0 and cups(C) == 0)
check("1g ...and no card", not cards(A) and not cards(B) and not cards(C))
check("1h the beat rides the record behind the words (same-turn reply)",
      any(pname in b and "drink" in b for b in (beats1 or [])))

# ---------------------------------------------------------------------------
# 2. An NPC's consume: only that NPC.
# ---------------------------------------------------------------------------
sober(pid)
now = de.now_abs(conn)
r_a1 = act_engine.consume(conn, A, "drink", now, who=A_name)
check("2a consume answers ok with one cup", r_a1.get("ok")
      and r_a1.get("cups") == 1 and r_a1.get("trait") is None)
r_a2 = act_engine.consume(conn, A, "drink", de.now_abs(conn), who=A_name)
check("2b two cups -> Tipsy on A", r_a2.get("trait") == "Tipsy"
      and cards(A) == {"Tipsy"})
act_engine.consume(conn, A, "drink", de.now_abs(conn))
r_a4 = act_engine.consume(conn, A, "drink", de.now_abs(conn))
check("2c four cups -> Drunk on A", r_a4.get("trait") == "Drunk"
      and cards(A) == {"Drunk"})
check("2d the player and B were not touched",
      cups(pid) == 0 and not cards(pid) and cups(B) == 0 and not cards(B))
check("2e the NPC's line names her", A_name in (r_a1.get("history_line") or ""))

# ---------------------------------------------------------------------------
# 3. The Reckoning of a player talk: drank_wine is honoured for nobody.
# ---------------------------------------------------------------------------
for cid in (pid, A, B):
    sober(cid)
parts = [{"id": pid, "name": pname, "is_player": True},
         {"id": A, "name": A_name}]
rk.score_and_apply(conn, {
    "drank_wine": [pname, A_name],
    "temp_traits_added": [{"name": A_name, "trait": "Drunk"},
                          {"name": A_name, "trait": "Tipsy"}],
}, parts, {})
check("3a the player's cups untouched by the verdict", cups(pid) == 0
      and not cards(pid))
check("3b the NPC made nothing by the verdict", cups(A) == 0
      and not cards(A))

# ---------------------------------------------------------------------------
# 4. An NPC-only background verdict makes nobody Drunk or Tipsy (only cups do).
# ---------------------------------------------------------------------------
rk.score_and_apply(conn, {"drank_wine": [B_name]},
                   [{"id": A, "name": A_name}, {"id": B, "name": B_name}], {})
check("4a the background scene's drinker is not made Drunk",
      cups(B) == 0 and not cards(B))
check("4b ...and neither is the other speaker",
      cups(A) == 0 and not cards(A))

# ---------------------------------------------------------------------------
# 5. Eat lifts energy, stamps last_meal_min, and mints no card (hunger retired).
# ---------------------------------------------------------------------------
now = de.now_abs(conn)
needs.activate_player(conn, pid, now)
needs.set_level(conn, pid, now, energy=40)
e0 = (needs.read(conn, pid, now) or {}).get("energy")
beats_e, act_e = (lambda r: (r[0], r[2]))(main._execute_player_tokens(
    conn, player_row, npcs, [{"verb": "eat"}], now))
e1 = (needs.read(conn, pid, de.now_abs(conn)) or {}).get("energy")
check("5a an eat token executes", bool(act_e) and act_e.get("ok")
      and act_e.get("act") == "eat")
check(f"5b eating lifted energy ({e0} -> {e1})", e0 is not None and e1 is not None
      and e1 >= e0 + needs.EAT_ENERGY - 1)
check("5c eating mints no card", not cards(pid))
# An NPC whose bars run (activate() refuses a soul with no sheet, so ask the
# world for one that is already live rather than forcing one on).
_live = rows("MATCH (c:Character) WHERE coalesce(c.needs_live, false) = true "
             "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
if not _live:
    for (_cand,) in rows(
            "MATCH (c:Character) WHERE c.soul IS NOT NULL AND c.soul <> '' "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 20"):
        if needs.activate(conn, _cand, now):
            _live = [(_cand,)]
            break
if _live:
    L = _live[0][0]
    needs.set_level(conn, L, now, energy=40)
    r_c = act_engine.consume(conn, L, "eat", now)
    e_npc = (needs.read(conn, L, now) or {}).get("energy")
    check(f"5d an NPC's consume('eat') lifts energy cleanly ({e_npc})",
          r_c.get("ok") and (e_npc or 0) >= 40 + needs.EAT_ENERGY - 1)
else:
    print("NOTE 5d skipped: no NPC's bars would go live on this world")

# ---------------------------------------------------------------------------
# 6. The deed payload names the drinker.
# ---------------------------------------------------------------------------
sober(pid)
res6 = act_engine.perform_act(conn, player_row, "drink", in_parley=False)
wire = act_engine.act_payload(res6)
check("6a the witnessed line names the player",
      pname in (res6.get("history_line") or ""))
check("6b the wire payload carries whose sheet moved",
      (wire.get("consumed") or {}).get("cid") == pid
      and (wire.get("consumed") or {}).get("what") == "drink")
check("6c second person for the drinker's own box",
      (wire.get("narration") or "").startswith("You "))
check("6d the drink moved no pose", res6.get("pose") is None)

# ---------------------------------------------------------------------------
# 7. A cup armed BESIDE a seat: both happen (2026-09-27). The old guard ran
#    only the first station verb of a line, so "sit + drink" drank nothing.
# ---------------------------------------------------------------------------
_aff7 = act_engine.affordances_for(conn, main.character_locations.get(pid))
_seat7 = next((a for a in _aff7["assets"] if a.get("kind") == "seat"), None)
if _seat7 is None:
    # The keep room may hold no seat: walk the lord to one that does.
    from db import posture as _posture7
    _r7 = conn.execute(
        "MATCH (r:LocationNode)-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' RETURN r.id, a.name")
    _seat_rooms7 = []
    while _r7.has_next():
        _rid7, _anm7 = _r7.get_next()
        if _posture7.furniture_kind(_anm7) == "seat"                 and _rid7 not in _seat_rooms7:
            _seat_rooms7.append(_rid7)
    _seat_room7 = None
    for _cand7 in _seat_rooms7:          # the first one within walking reach
        try:
            main.travel_to_room(main.TravelRequest(room_id=_cand7))
            _seat_room7 = _cand7
            break
        except Exception:
            continue
    if _seat_room7:
        player_row, npcs = main.fetch_characters(main.conn)
        _aff7 = act_engine.affordances_for(
            conn, main.character_locations.get(pid))
        _seat7 = next((a for a in _aff7["assets"]
                       if a.get("kind") == "seat"), None)
if _seat7:
    # HARNESS (northwatchmoor, 2026-10-27): the chosen seat may already be held
    # by a soul the world seated there ("has it ... in their lap"); the probe
    # is about the player's cup-then-seat, so it clears the room's other seats.
    from db import pose_book as _pb7
    for _cid7, _rec7 in list(_pb7._load(conn).items()):
        if _rec7.get("room") == main.character_locations.get(pid) and _cid7 != pid:
            _pb7.release(conn, _cid7)
    sober(pid)
    # S1b (2026-12-07): if the seated room has no board/bottle at hand, place a real bottle.
    _cur7 = main.character_locations.get(pid)
    if not kt.drink_source_in_room(conn, pid, _cur7, locations=main.character_locations):
        kt.mint_bottle(conn, "wine_bottle", owner_cid=pid, room_id=_cur7, now_min=de.now_abs(conn))
    _c7 = cups(pid)
    _b7, _e7, _act7, _r7, _pc7, _v7, _l7 = main._execute_player_tokens(
        conn, player_row, npcs,
        [{"verb": "drink"}, {"verb": "sit", "target_id": _seat7["id"]}],
        de.now_abs(conn))
    check("7a drink armed first, then a seat: the cup still counts",
          cups(pid) == _c7 + 1)
    check("7b ...and the seat is taken (the posture is the staged act)",
          bool(_act7) and _act7.get("act") == "sit" and _act7.get("ok"))
else:
    check("7 setup: a free seat in the keep room", False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
