"""
Presence parity probe (epic on-foot P1.1) - the keep and the street say the same thing about
who walks with the lord.

The player walked out of the keep with his wife on his arm; indoors GET /api/room named her on
his arm, outdoors the street's /life had a thinner row, no `player` block, and left a hand-in-hand
partner out of the lord's company altogether. One payload now (db/presence_payload). Pinned:

  K1  indoors: the arm partner's row says following_you / abreast / hold 'arm'; the hand partner's
      hold 'hold_hands'; both in_earshot; the player block names both as walking partners
  P1  out on the grounds, at the same instant, /api/room's row and /life's row carry the same
      companion keys and values for each (following_you, following_cid, abreast, pose_with, hold,
      leading_you, lead, in_earshot), and /life's rows carry every presence key
  P2  /life has a `player` block whose walking_partners and pose_with match /api/room's
  P3  the hand-in-hand partner is drawn on the street at the lord's side (she scattered before)
  P4  a parley member on the grounds is drawn beside the lord and in earshot
  P5  two NPCs hand in hand on the grounds are both drawn, side by side, hold 'hold_hands'
  W1  a /life read with consume=False (earshot's own call) writes no Kuzu - cold and warm
  C1  the party move's company set (main._party_walkers) and /life's are the ONE set
  T1  (printed, not gated) what the presence payload costs a warm /life poll, by section

Headless (NO_LLM), on a world COPY:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe presence_parity_probe
"""
import math
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu            # noqa: E402
import main            # noqa: E402
import move_engine     # noqa: E402
import world_api       # noqa: E402
from db import drama_engine as de     # noqa: E402
from db import handshake as hs        # noqa: E402
from db import idle_engine as ie      # noqa: E402
from db import pose_book, pose_store  # noqa: E402
from db.ages import is_infant         # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


conn = main.conn
L = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


KEYS = ("following_you", "following_cid", "abreast", "pose_with", "hold", "leading_you", "lead",
        "in_earshot")
PRESENCE = KEYS + ("sneaking", "is_noble", "bearing", "top_role", "posture_line", "pose")

pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows("MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
                 "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = L.get(pid)
check("0. the lord stands in a keep room", bool(ROOM))
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) and 18 * 365 <= (_today - dob).days <= 50 * 365
    except Exception:
        return False


souls = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.dob ORDER BY c.id") if _grown(r[1])][:5]
check("0b. five grown souls", len(souls) == 5)
W, H, P, A2, B2 = souls
for c in souls:
    ie._notes.pop(c, None)
    ie._held_poses.pop(c, None)
    pose_book.release(conn, c)
ie._notes.pop(pid, None)
ie._held_poses.pop(pid, None)
pose_book.release(conn, pid)
for c in (W, H):
    move_engine._write_both(c, ROOM)
now = de.now_abs(conn)

# The arm, offered by the lord and taken (the handshake settle every answered offer passes).
_pl, _np = main.fetch_characters(conn)
_tw = next((n for n in _np if n["id"] == W), {"id": W, "name": "W", "roles": []})
r = hs.settle(conn, "arm", _pl, _tw, True, now, locations=L, player_id=pid)
check("0c. the arm is taken", bool((r or {}).get("done")), str(r))
ie.begin_pose(conn, "hold_hands", [pid, H], now, L)
check("0d. hand in hand", ie.walking_holds_of(pid).get(H) == "hold_hands", str(ie.walking_holds_of(pid)))

# ---- K1 indoors ------------------------------------------------------------------------------
room = main.get_room_details()
rr = {n["id"]: n for n in room.get("npcs") or []}
w_in, h_in = rr.get(W) or {}, rr.get(H) or {}
check("K1 the arm partner: following_you, abreast, hold 'arm', in earshot",
      w_in.get("following_you") is True and w_in.get("abreast") is True
      and w_in.get("hold") == "arm" and w_in.get("in_earshot") is True, str({k: w_in.get(k) for k in KEYS}))
check("K1 the hand partner: hold 'hold_hands', in earshot",
      h_in.get("hold") == "hold_hands" and h_in.get("in_earshot") is True, str({k: h_in.get(k) for k in KEYS}))
check("K1 the room's player block names both walking partners",
      {W, H} <= set((room.get("player") or {}).get("walking_partners") or []))
check("K1 the room's player block keeps every field",
      all(k in (room.get("player") or {}) for k in (
          "id", "name", "role", "is_noble", "sneaking", "pose", "pose_with", "walking_partners",
          "posture", "posture_line", "pair", "is_vampire", "bite_barred_hours", "figure", "body")))

# ---- C1 the one company set -------------------------------------------------------------------
check("C1 the party move's walkers are the one company set (+ the talk)",
      set(main._party_walkers()[3]) == (ie.player_company_cids(pid) | set(main.active_parley_members)) - {pid}
      and {W, H} <= ie.player_company_cids(pid))

# ---- out onto the grounds ---------------------------------------------------------------------
try:
    main.travel_to_room(main.TravelRequest(room_id=fort_id))
except Exception as exc:
    print(f"[probe] step outside raised: {exc}")
GROUND = L.get(pid)
if not move_engine.on_grounds(GROUND, fort_id):
    print("[probe] the walk did not reach the grounds: placing the party by hand")
    for c in (pid, W, H):
        move_engine._write_both(c, fort_id)
    GROUND = fort_id
check("0e. the lord stands on the grounds, his arm and his hand with him",
      move_engine.on_grounds(GROUND, fort_id) and L.get(W) == GROUND and L.get(H) == GROUND,
      f"lord={GROUND} W={L.get(W)} H={L.get(H)}")
pose_store.set_pose(conn, pid, {"kind": "settlement", "ref": fort_id, "x": 40.0, "z": 30.0})
for c in (P, A2, B2):
    move_engine._write_both(c, GROUND)
ie.begin_pose(conn, "hold_hands", [A2, B2], de.now_abs(conn), L)
main.active_parley_members.add(P)

# ---- W1 a consume=False /life writes nothing ---------------------------------------------------
_MUT = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|DROP|ALTER|COPY)\b")
_writes, _reads = [], [0]
_orig_exec = kuzu.Connection.execute


def _spy(self, query, *a, **k):
    _reads[0] += 1
    if isinstance(query, str) and _MUT.search(query):
        _writes.append(" ".join(query.split())[:140])
    return _orig_exec(self, query, *a, **k)


kuzu.Connection.execute = _spy
try:
    t0 = time.perf_counter()
    life = world_api.world_settlement_life(fort_id)           # cold: consume=False
    cold_ms = (time.perf_counter() - t0) * 1000.0
    cold_writes = list(_writes)
    _writes.clear()
    t0 = time.perf_counter()
    life = world_api.world_settlement_life(fort_id)           # warm
    warm_ms = (time.perf_counter() - t0) * 1000.0
    warm_writes = list(_writes)
finally:
    kuzu.Connection.execute = _orig_exec
print(f"[probe] /life on the grounds: cold {cold_ms:.0f} ms, warm {warm_ms:.0f} ms, "
      f"{len(life.get('people') or [])} people")
check("W1 the spy sees /life's reads (not vacuous)", _reads[0] > 0, str(_reads[0]))
check("W1 a consume=False /life writes no Kuzu (cold)", not cold_writes, "; ".join(cold_writes[:6]))
check("W1 ...nor warm", not warm_writes, "; ".join(warm_writes[:6]))

room = main.get_room_details()                                 # the same instant, outdoors
rr = {n["id"]: n for n in room.get("npcs") or []}
lr = {p["id"]: p for p in life.get("people") or []}

# ---- P1 parity -------------------------------------------------------------------------------
for tag, c in (("the arm partner", W), ("the hand partner", H)):
    a, b = rr.get(c), lr.get(c)
    check(f"P1 {tag} is on both rosters", a is not None and b is not None,
          f"room={a is not None} life={b is not None}")
    if a is not None and b is not None:
        diff = {k: (a.get(k), b.get(k)) for k in KEYS if a.get(k) != b.get(k) or k not in b}
        check(f"P1 {tag}: the same companion keys and values", not diff, str(diff))
check("P1 the arm partner on the street: on his arm",
      (lr.get(W) or {}).get("hold") == "arm" and (lr.get(W) or {}).get("abreast") is True
      and (lr.get(W) or {}).get("following_you") is True)
missing = sorted({k for p in lr.values() for k in PRESENCE if k not in p})
check("P1 every /life row carries every presence key", not missing, str(missing))

# ---- P2 the player block ----------------------------------------------------------------------
lp, rp = life.get("player") or {}, room.get("player") or {}
check("P2 /life has a player block with the shared keys",
      all(k in lp for k in ("id", "sneaking", "pose", "pose_with", "walking_partners", "posture",
                            "posture_line", "pair", "is_vampire", "bite_barred_hours")), str(sorted(lp)))
check("P2 ...matching /api/room's walking partners, pose_with and pair verb",
      set(lp.get("walking_partners") or []) == set(rp.get("walking_partners") or []) == {W, H}
      and lp.get("pose_with") == rp.get("pose_with")
      and (lp.get("pair") or {}).get("verb") == (rp.get("pair") or {}).get("verb"),
      f"life={lp.get('walking_partners')} room={rp.get('walking_partners')}")

# ---- P3 / P4 at his side ----------------------------------------------------------------------
lord = world_api._lord_spot(fort_id, {}, 100, pid)


def _near(c, m=3.5):
    p = lr.get(c)
    return p is not None and math.hypot(p["x"] - lord[0], p["z"] - lord[1]) <= m


check("P3 the hand-in-hand partner is drawn at the lord's side", _near(H),
      str((lr.get(H) or {}).get("x")) + "," + str((lr.get(H) or {}).get("z")) + f" lord={lord}")
check("P4 a parley member is drawn beside the lord, in earshot",
      _near(P) and (lr.get(P) or {}).get("in_earshot") is True, str(lr.get(P, {}).get("in_earshot")))

# ---- P5 two NPCs hand in hand -----------------------------------------------------------------
a2, b2 = lr.get(A2), lr.get(B2)
check("P5 both NPCs of a hand-in-hand pair are drawn", a2 is not None and b2 is not None)
if a2 is not None and b2 is not None:
    check("P5 ...side by side, both hold 'hold_hands'",
          math.hypot(a2["x"] - b2["x"], a2["z"] - b2["z"]) <= 1.2
          and a2.get("hold") == b2.get("hold") == "hold_hands",
          f"d={math.hypot(a2['x'] - b2['x'], a2['z'] - b2['z']):.1f}")

# ---- B1 (w1gate C4): batched get_active_temp_traits_bulk matches single & avoids N+1 -----------
from db import temp_traits_engine as tte  # noqa: E402
from db import presence_payload as pp     # noqa: E402
_b1_ids = sorted(set(lr) | {W, H, P})[:20]
_b1_now = de.now_abs(conn)
_b1_bulk = tte.get_active_temp_traits_bulk(conn, _b1_ids, _b1_now)
_b1_single = {c: tte.get_active_temp_traits(conn, c, _b1_now) for c in _b1_ids}
check("B1 get_active_temp_traits_bulk matches get_active_temp_traits per cid",
      _b1_bulk == _b1_single,
      str({c: (_b1_bulk.get(c), _b1_single.get(c)) for c in _b1_ids
           if _b1_bulk.get(c) != _b1_single.get(c)}))
_b1_q = [0]
_b1_orig = kuzu.Connection.execute


def _b1_spy(self, query, *a, **k):
    _b1_q[0] += 1
    return _b1_orig(self, query, *a, **k)


_b1_rows = [{"id": c, "name": (lr.get(c) or {}).get("name") or ""} for c in _b1_ids]
kuzu.Connection.execute = _b1_spy
try:
    pp.enrich_presence_rows(conn, pid, _b1_rows, outdoor=True)
finally:
    kuzu.Connection.execute = _b1_orig
check("B1 enrich_presence_rows uses O(1) batched queries (no N+1 per row)",
      _b1_q[0] <= max(14, len(_b1_ids)), f"queries={_b1_q[0]} for {len(_b1_ids)} rows")

# ---- T1 what the one payload costs a /life poll (printed, not gated) ----------------------------
_real = (pp.enrich_presence_rows, pp.life_truths)
t0 = time.perf_counter()
world_api.world_settlement_life(fort_id)
with_ms = (time.perf_counter() - t0) * 1000.0
pp.enrich_presence_rows = lambda conn_, pid_, rows_, **k: rows_
pp.life_truths = lambda *a, **k: {}
try:
    t0 = time.perf_counter()
    world_api.world_settlement_life(fort_id)
    without_ms = (time.perf_counter() - t0) * 1000.0
finally:
    pp.enrich_presence_rows, pp.life_truths = _real
print(f"[probe] T1 /life warm with the presence payload {with_ms:.0f} ms, without {without_ms:.0f} ms")
_tm = {}


def _timed(name, fn):
    def w(*a, **k):
        t = time.perf_counter()
        try:
            return fn(*a, **k)
        finally:
            _tm[name] = _tm.get(name, 0.0) + (time.perf_counter() - t) * 1000.0
    return w


_saved = {n: getattr(pp, n) for n in ("enrich_presence_rows", "life_truths", "apply_truths", "build_player_block")}
for n, f in _saved.items():
    setattr(pp, n, _timed(n, f))
from db import earshot as earshot_mod  # noqa: E402
_hn = earshot_mod.heard_now
earshot_mod.heard_now = _timed("heard_now", _hn)
try:
    world_api.world_settlement_life(fort_id)
finally:
    for n, f in _saved.items():
        setattr(pp, n, f)
    earshot_mod.heard_now = _hn
print("[probe] T1 split (ms): " + ", ".join(f"{k} {v:.0f}" for k, v in sorted(_tm.items())))

# ---- COL1 (on-foot P2.1a, G#33): travel column riders carry figure and body when met -----------
import tick_engine as _te_col   # noqa: E402
import travel_api as _ta_col    # noqa: E402
from db import body_bake as _bb_col  # noqa: E402

# Ensure W is met and B2 is unmet by the player so met-gating of `body` is verified.
conn.execute(
    "MATCH (p:Character {id: $p})-[r:HAS_MET]->(c:Character {id: $c}) DELETE r",
    {"p": pid, "c": B2})
conn.execute(
    "MATCH (c:Character {id: $c})-[r:HAS_MET]->(p:Character {id: $p}) DELETE r",
    {"p": pid, "c": B2})
if not rows("MATCH (p:Character {id: $p})-[:HAS_MET]-(c:Character {id: $c}) RETURN c.id",
            {"p": pid, "c": W}):
    conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) "
                 "CREATE (p)-[:HAS_MET]->(c)", {"p": pid, "c": W})

_dest_col = next((r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id LIMIT 1")),
    fort_id)
_col_j = {
    "v": 2, "is_player": True, "trip_id": "probe_col_look", "char_id": pid,
    "from": fort_id, "to": _dest_col, "state": "riding", "mode": "foot",
    "leg_index": 0, "minutes_done": 10, "minutes_total": 60, "itinerary": [],
    "party": {"leader": pid, "companions": [W, B2], "knights": [], "guards": []},
}
_prev_journeys = _te_col._load_journeys()
_te_col.register_journey(_col_j)
_orig_bf = _bb_col.body_for
_bb_col.body_for = lambda c_, cid_, prio_=2: {"key": f"stub_{cid_}", "ready": True, "prio": prio_}
try:
    _col_res = _ta_col.travel_column(_ta_col.ColumnBody(on=True))
    _ta_col.travel_column(_ta_col.ColumnBody(on=False))
finally:
    _bb_col.body_for = _orig_bf
    _te_col._save_journeys(_prev_journeys)
_col_pres = _col_res.get("present") or []
_col_by_id = {r["id"]: r for r in _col_pres}
check("COL1a travel column keeps present[0] == player and adds figure/body keys to every rider",
      bool(_col_pres) and _col_pres[0].get("id") == pid
      and all("figure" in r and "body" in r for r in _col_pres),
      str([(r.get("id"), "figure" in r, "body" in r) for r in _col_pres]))
check("COL1b travel column gives met rider & player their body and withholds body from unmet rider",
      (_col_by_id.get(pid) or {}).get("body") == {"key": f"stub_{pid}", "ready": True, "prio": 0}
      and (_col_by_id.get(W) or {}).get("body") == {"key": f"stub_{W}", "ready": True, "prio": 2}
      and (_col_by_id.get(B2) or {}).get("body") is None,
      str({k: (_col_by_id.get(k) or {}).get("body") for k in (pid, W, B2)}))
check("COL1c travel column riders carry figure matching look_fields",
      all((_col_by_id.get(c) or {}).get("figure")
          == pp.look_fields(conn, c, pid, 2, False, include_body=False)["figure"]
          for c in (pid, W, B2)),
      str({k: (_col_by_id.get(k) or {}).get("figure") for k in (pid, W, B2)}))

main.active_parley_members.discard(P)
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED: " + f)
    sys.exit(1)
