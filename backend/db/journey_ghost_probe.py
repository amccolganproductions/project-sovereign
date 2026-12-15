"""
The journey ghost: a legacy solo road row nothing ever advanced.

THE BUG
-------
POST /api/player/travel registered an old-style journey row (no `v`) for the
player and left it for ticks to carry. Only /api/tick's journey pass advanced
one; normal play spends time through world_clock.advance, which never touches
journeys. The county map's descend called it on a mere LOOK at a town in the
lord's own county, so a player who clicked Crowsnest City and walked on was
"on the road, 0 of 841 minutes" for good: the world map drew his party parked
on his own seat, and main.seat_lord_indoors yielded to the row and left him
standing outdoors at every boot.

THE LAW UNDER TEST
------------------
  G1 THE DOCTOR     — a stranded legacy player row planted in the world is
                      dropped at BOOT (the journey-ghost runtime doctor), with
                      one [doctor] line; the demo courier and an NPC party
                      row planted beside it come through byte-identical.
  G2 THE SEAT       — the same boot seats the lord indoors despite the ghost.
  G3 THE READER     — seat_lord_indoors, on its own (no doctor), does not
                      yield to a legacy row; it still yields to a LIVE party
                      journey (v == 2) — commit 5c02843's law, not undone.
  G4 THE SCALPEL    — run directly, the doctor keeps a live party journey of
                      the player's, the courier and NPC rows, drops only the
                      legacy player row, and writes nothing when clean.
  G5 THE DOOR       — /api/player/travel only WALKS. A short trip (the same
                      place, or <= SIMPLE_WALK_MAX_MIN on foot) lands in the
                      one request and leaves no row; the clock moves by the
                      walk's minutes. A longer one is a 409 "too_far" that
                      changes nothing — no row, no clock, no step — because a
                      journey is the map table's. The dock's "trivial" test
                      reads the same rule, so it never offers a walk the door
                      refuses. The courier and NPC rows are never touched.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py \\
        --probe journey_ghost_probe
"""
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


def _all(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


# ---------------------------------------------------------------------------
print("\n--- SETUP (before boot): plant the ghost in the world copy ---")
# ---------------------------------------------------------------------------
# The world file is the runner's private copy (SOVEREIGN_WORLD_DIR). It is
# opened, written and CLOSED here, before `import main` boots on it — so the
# boot's doctors meet the ghost exactly as a player's world carries it.
DB_FILE = os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
_db0 = kuzu.Database(DB_FILE)
_c0 = kuzu.Connection(_db0)
try:
    _c0.execute("ALTER TABLE GameState ADD journeys STRING DEFAULT ''")
except Exception:
    pass                                  # the booted master already has it

PID = _all(_c0, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                "RETURN c.id ORDER BY c.id")[0][0]
_here = _all(_c0, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
                  "RETURN l.id, l.type ORDER BY l.id", {"p": PID})
FORT = None
_cur = _here[0] if _here else None
for _ in range(8):                        # walk CONTAINS up to his fort
    if _cur is None:
        break
    if _cur[1] == "Fortification":
        FORT = _cur[0]
        break
    _up = _all(_c0, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode {id: $id}) "
                    "RETURN p.id, p.type ORDER BY p.id", {"id": _cur[0]})
    _cur = _up[0] if _up else None
if FORT is None:
    _c0.close()
    _db0.close()
    print("SKIP: the lord is not under any fort in this world; nothing to seat.")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(0)
_fx, _fy = _all(_c0, "MATCH (f:LocationNode {id: $f}) RETURN f.x, f.y",
                {"f": FORT})[0]
_town = _all(_c0, "MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
                  "RETURN s.id, s.x, s.y ORDER BY s.id LIMIT 1")[0]
print(f"  lord {PID} on {_here[0] if _here else None}; fort {FORT}")

GHOST = {"char_id": PID, "char_name": "the lord", "from": FORT,
         "to": _town[0], "path": [[_fx or 0.0, _fy or 0.0],
                                  [_town[1] or 0.0, _town[2] or 0.0]],
         "minutes_total": 841, "minutes_done": 0, "is_player": True}
COURIER = {"char_id": "courier_demo", "char_name": "A royal courier",
           "from": FORT, "to": _town[0], "path": GHOST["path"],
           "minutes_total": 240, "minutes_done": 30, "is_player": False}
NPC = {"v": 2, "kind": "npc_visit", "char_id": "probe_ghost_npc_rider",
       "char_name": "A probe's rider", "is_player": False,
       "from": _town[0], "to": FORT, "path": GHOST["path"],
       "minutes_total": 600, "minutes_done": 120, "leg_index": 0,
       "state": "riding", "itinerary": [],
       "party": {"leader": "probe_ghost_npc_rider", "companions": [],
                 "guards": []}}

# Clean slate first, said out loud: any player row this world already carries
# (a live party trip would rightly keep him on the road) goes, so the only
# player row the boot meets is the ghost.
_raw0 = (_all(_c0, "MATCH (g:GameState) RETURN g.journeys")[0][0]) or ""
_pre = [j for j in (json.loads(_raw0) if _raw0 else [])
        if not j.get("is_player")
        and j.get("char_id") not in ("courier_demo", NPC["char_id"])]
_c0.execute("MATCH (g:GameState) SET g.journeys = $j",
            {"j": json.dumps(_pre + [GHOST, COURIER, NPC])})
# And he stands on his own grass, so the seat step has work to do.
_c0.execute("MATCH (c:Character {id: $p})-[l:LOCATED_IN]->(:LocationNode) "
            "DELETE l", {"p": PID})
_c0.execute("MATCH (c:Character {id: $p}), (f:LocationNode {id: $f}) "
            "CREATE (c)-[:LOCATED_IN]->(f)", {"p": PID, "f": FORT})
_c0.close()
_db0.close()
print(f"  planted: ghost -> {_town[0]} (0/841m), courier, NPC party row; "
      f"{len(_pre)} other row(s) kept; the lord stands on the fort node")


# ---------------------------------------------------------------------------
print("\n--- BOOT ---")
# ---------------------------------------------------------------------------
class _Tee(io.TextIOBase):
    """Echo the boot as usual, and keep a copy to look for the doctor's line."""

    def __init__(self, real):
        self.real, self.buf = real, io.StringIO()

    def write(self, s):
        self.buf.write(s)
        return self.real.write(s)

    def flush(self):
        self.real.flush()

    # main.py reconfigures stdout (errors="replace") so a stray non-ASCII
    # print can never kill a line; that must still reach the real stream.
    def reconfigure(self, **kw):
        return self.real.reconfigure(**kw)

    @property
    def encoding(self):
        return getattr(self.real, "encoding", "utf-8")


_tee = _Tee(sys.stdout)
sys.stdout = _tee
try:
    import main  # noqa: E402  (the import IS the boot)
finally:
    sys.stdout = _tee.real
BOOT_LOG = _tee.buf.getvalue()

import tick_engine  # noqa: E402
import player_api  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import probe_harness  # noqa: E402
from db import world_doctors  # noqa: E402
from db.schedule_model import _journey_of  # noqa: E402

probe_harness.assert_single_identity()
conn = main.conn


def rows(q, p=None):
    return _all(conn, q, p)


def journeys():
    raw = rows("MATCH (g:GameState) RETURN g.journeys")[0][0] or ""
    return json.loads(raw) if raw else []


def raw_journeys():
    return rows("MATCH (g:GameState) RETURN g.journeys")[0][0] or ""


def set_journeys(arr):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": json.dumps(arr)})


def row_of(cid, arr=None):
    return next((j for j in (arr if arr is not None else journeys())
                 if j.get("char_id") == cid), None)


def where():
    r = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
             "RETURN l.id, l.name, l.type ORDER BY l.id", {"p": PID})
    return r[0] if r else (None, None, None)


def stand_on(node_id):
    conn.execute("MATCH (c:Character {id: $p})-[l:LOCATED_IN]->(:LocationNode) "
                 "DELETE l", {"p": PID})
    conn.execute("MATCH (c:Character {id: $p}), (f:LocationNode {id: $f}) "
                 "CREATE (c)-[:LOCATED_IN]->(f)", {"p": PID, "f": node_id})
    main.character_locations[PID] = node_id


def clock_abs():
    d, t = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
    return d.toordinal() * 1440 + int(t if t is not None else 480)


# ---------------------------------------------------------------------------
print("\n--- G1: the doctor drops the ghost at boot ---")
# ---------------------------------------------------------------------------
_after = journeys()
check("G1 no player road row survives the boot", row_of(PID, _after) is None)
check("G1 ...and the doctor said so, once, as a [doctor] line",
      BOOT_LOG.count("[doctor] journey-ghost: dropped 1 ") == 1)
check("G1 the demo courier's legacy row came through byte-identical",
      row_of("courier_demo", _after) == COURIER)
check("G1 the NPC party row came through byte-identical",
      row_of(NPC["char_id"], _after) == NPC)

# ---------------------------------------------------------------------------
print("\n--- G2: the lord is seated despite the ghost ---")
# ---------------------------------------------------------------------------
_l, _n, _t = where()
check(f"G2 the boot seated him under his own roof ({_t}: {_n})", _t == "Room")
check("G2 ...and the live location map agrees",
      main.character_locations.get(PID) == _l)
check("G2 the boot did not report him on the road",
      "[realm] the lord is on the road" not in BOOT_LOG)

# ---------------------------------------------------------------------------
print("\n--- G3: seat_lord_indoors counts only a LIVE party journey ---")
# ---------------------------------------------------------------------------
# Without the doctor: a legacy row alone must not hold him outdoors.
set_journeys([GHOST, COURIER, NPC])
stand_on(FORT)
_res = main.seat_lord_indoors(conn)
_l, _n, _t = where()
check(f"G3 a legacy row alone does not stop the seat ({_res} -> {_t})",
      _res != "road" and _t == "Room")
check("G3 player_journey does not report the legacy row as a road",
      main.player_journey(conn) is None)
# 5c02843, kept: a LIVE party journey still wins over the indoor doctor.
LIVE = {"v": 2, "char_id": PID, "char_name": "the lord", "is_player": True,
        "from": FORT, "to": _town[0], "path": GHOST["path"],
        "minutes_total": 331, "minutes_done": 0, "leg_index": 0,
        "state": "riding", "itinerary": [],
        "party": {"leader": PID, "companions": [], "guards": []}}
set_journeys([LIVE, COURIER, NPC])
stand_on(FORT)
_res = main.seat_lord_indoors(conn)
_l, _n, _t = where()
check(f"G3 a lord on a LIVE party road is left on it ({_res})",
      _res == "road" and _t != "Room")
check("G3 ...and player_journey finds that live road, his own",
      (main.player_journey(conn) or {}).get("char_id") == PID)

# ---------------------------------------------------------------------------
print("\n--- G4: the doctor, run directly, is a scalpel ---")
# ---------------------------------------------------------------------------
set_journeys([LIVE, COURIER, GHOST, NPC])
world_doctors._rt_journey_ghosts(conn)
_arr = journeys()
check("G4 the live party journey is untouched", row_of(PID, _arr) == LIVE)
check("G4 the ghost is gone (one row for the lord, the live one)",
      sum(1 for j in _arr if j.get("char_id") == PID) == 1)
check("G4 the courier and the NPC row are untouched",
      row_of("courier_demo", _arr) == COURIER and row_of(NPC["char_id"], _arr) == NPC)
_clean = raw_journeys()
world_doctors._rt_journey_ghosts(conn)
check("G4 with nothing to mend it writes nothing", raw_journeys() == _clean)
check("G4 it is registered in the RUNTIME band (every boot, ungated)",
      "journey-ghost" in world_doctors.names(world_doctors.RUNTIME)
      and world_doctors.due(next(d for d in world_doctors.REGISTRY
                                 if d.name == "journey-ghost"), 999))

# ---------------------------------------------------------------------------
print("\n--- G5: /api/player/travel only walks; a journey is a 409 ---")
# ---------------------------------------------------------------------------
import travel_api  # noqa: E402

set_journeys([COURIER, NPC])
stand_on(FORT)
main.seat_lord_indoors(conn)              # home, indoors, as a player would be
_chain, _p = player_api._player_chain(PID)
check("G5 the walk limit is the shared half hour",
      player_api.SIMPLE_WALK_MAX_MIN == 30)


def _judge(tid):
    try:
        return player_api.simple_trip(_chain, tid)
    except HTTPException:
        return None


def _trivial(tid):
    """What the route dock would call this trip (None = the plan refused)."""
    try:
        return bool(travel_api._build_plan(travel_api.PlanBody(
            target_id=tid, mode="horse")).get("trivial"))
    except HTTPException as e:
        print(f"  (the dock refused {tid}: {e.status_code} {e.detail})")
        return None


# Nearest settlements first, so the walk (if any) stays cheap.
_towns = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' "
              "RETURN s.id, s.name, s.x, s.y ORDER BY s.id")
_towns.sort(key=lambda r: ((r[2] or 0.0) - (_fx or 0.0)) ** 2
            + ((r[3] or 0.0) - (_fy or 0.0)) ** 2)
FAR = SHORT = None
for _tid, _tname, _tx, _ty in _towns[:25]:
    _j = _judge(_tid)
    if _j is None:
        continue
    if FAR is None and not _j["simple"] and _j["minutes"] <= 3000:
        FAR = (_tid, _tname, _j["minutes"])
    if SHORT is None and _j["simple"] and not _j["same_place"]:
        SHORT = (_tid, _tname, _j["minutes"])
    if FAR and SHORT:
        break
if SHORT is None:
    # No other town within a walk here: a hop inside his own fort is the short
    # trip (the same place — instant, and still no row): another building of
    # the fort, else out onto his own grounds (the fort node itself).
    _in_chain = {l["id"] for l in _chain}
    _hops = [(s, n) for s, n in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
        {"f": FORT}) if s not in _in_chain]
    _hops.append((FORT, "his own grounds"))
    for _sid, _sname in _hops:
        _j = _judge(_sid)
        if _j is not None and _j["simple"]:
            SHORT = (_sid, _sname, _j["minutes"])
            break

check("G5 a place past a half-hour walk was found", FAR is not None)
check("G5 a place within a walk was found", SHORT is not None)

if FAR:
    _tid, _tname, _m = FAR
    print(f"  far: {_tname} ({_tid}), {_m} minutes on foot")
    check("G5 the dock plans it as a journey, not a walk (one rule)",
          _trivial(_tid) is False)
    _raw_b, _where_b, _clk_b = raw_journeys(), where(), clock_abs()
    _code = _detail = None
    try:
        player_api.player_travel(player_api.PlayerTravelBody(target_id=_tid))
    except HTTPException as e:
        _code, _detail = e.status_code, e.detail
    check(f"G5 a long trip is a 409 too_far ({_code} {_detail})",
          _code == 409 and isinstance(_detail, dict)
          and _detail.get("reason") == "too_far")
    check("G5 ...that changed nothing: no row, same place, same clock",
          raw_journeys() == _raw_b and row_of(PID) is None
          and where() == _where_b and clock_abs() == _clk_b)

if SHORT:
    _tid, _tname, _m = SHORT
    print(f"  short: {_tname} ({_tid}), {_m} minutes on foot")
    check("G5 the dock offers it as a simple walk (one rule)",
          _trivial(_tid) is True)
    _j = _judge(_tid)
    _clk_b = clock_abs()
    _out = player_api.player_travel(player_api.PlayerTravelBody(target_id=_tid))
    _arr = journeys()
    check("G5 a short trip lands in the one request",
          _out.get("journey") is None and bool(_out.get("arrived")))
    check("G5 ...and leaves NO row for the lord",
          row_of(PID, _arr) is None and _journey_of(conn, PID) is None)
    check("G5 the courier and the NPC row are untouched",
          row_of("courier_demo", _arr) == COURIER
          and row_of(NPC["char_id"], _arr) == NPC)
    _d = clock_abs() - _clk_b
    _want = 0 if _j["same_place"] else _j["minutes"]
    check(f"G5 the clock moved by the walk ({_d} == {_want})", _d == _want)
    _chain2, _p2 = player_api._player_chain(PID)
    check("G5 the response's chain is the one he stands in",
          [l["id"] for l in (_out.get("arrived") or {}).get("chain") or []]
          == [l["id"] for l in _chain2])

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
