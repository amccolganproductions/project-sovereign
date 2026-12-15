"""
3D Corpses & Room Death Spot Continuity probe (Epic 2.5 Wave 2a — Slice B2:
OI-4780, OI-2131, OI-2134).

Verifies:
  C1  bodies_payload emits non-null `body` + `station` for a met dead NPC.
  C2  bodies_payload emits non-null `body` + `station` for a kin dead NPC even
      without HAS_MET.
  C3  bodies_payload emits non-null `body` + `station` for the player's own
      corpse (both for pid == dead_cid and for their kin successor).
  C4  bodies_payload omits `body` (None, never calling body_bake.body_for) for
      an unmet stranger dead NPC while still emitting `figure`, `station`, and
      a masked stranger descriptor name (fog-of-war rule).
  C5  Room death during a live fight with the lord persists a `spot:X.XX,Z.ZZ`
      on LIES_IN.place beside the lord's room pose (inside room polygon when
      present) and emits matching x/z in bodies_payload.
  C6  Room death while holding a pose_book furnishing persists that furnishing's
      (local_x, local_y) spot on LIES_IN.place and emits matching x/z.
  C7  Explicit `spot=(x, z)` passed to death_engine.kill and player room death
      via pose_store both persist exact `spot:` coordinates on LIES_IN.place.
  C8  Road-column deaths (`_COLUMN_ROOM_ID`) stay transient (no LIES_IN edge).
  C9  Kuzu Law #10 compliance: LIES_IN.state and LIES_IN.place are always
      non-NULL strings (including spot=None, NaN, and bool inputs).
  C10 bodies_payload is strictly read-only against Kuzu (zero write queries).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe corpse_3d_probe
"""
import hashlib
import json
import math
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import main  # noqa: E402
import travel_api  # noqa: E402
from db import bodies  # noqa: E402
from db import body_bake  # noqa: E402
from db import death_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import fight  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import heir as _heir_mod  # noqa: E402
from db import noble_travel  # noqa: E402
from db import pose_book  # noqa: E402
from db import pose_store  # noqa: E402
from db import presence_payload as pp  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


conn = main.conn
L = main.character_locations
bodies.configure(conn)
fight.configure(conn)
pose_store.ensure_column(conn)
pose_book.ensure_column(conn)


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(q, p=None):
    r = rows(q, p)
    return r[0] if r else None


def _place_char(cid, node_id):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $loc}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "loc": node_id})
    L[cid] = node_id


# --- Stage setup --------------------------------------------------------------
prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "AND coalesce(c.is_dead, false) = false "
           "RETURN c.id, c.name ORDER BY c.id LIMIT 1")
assert prow, "world must have a living Player"
pid, pname = prow[0], prow[1]

fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id},
)
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
KEEP_ROOM = L.get(pid)
assert KEEP_ROOM, "need a keep room"

# Find a room in this keep with an AssetPoint (non-hearth) for pose_book test.
asset_row = one(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(rm:LocationNode)"
    "-[:CONTAINS]->(a:LocationNode) "
    "WHERE rm.type = 'Room' AND a.type = 'AssetPoint' "
    "AND a.local_x IS NOT NULL AND a.local_y IS NOT NULL "
    "RETURN rm.id, a.id, coalesce(a.name, ''), a.local_x, a.local_y "
    "ORDER BY rm.id, a.id LIMIT 1",
    {"s": keep_id},
)
if asset_row:
    BOOK_ROOM, BOOK_ASSET_ID, BOOK_ASSET_NAME, BOOK_AX, BOOK_AZ = (
        asset_row[0], asset_row[1], asset_row[2], float(asset_row[3]), float(asset_row[4])
    )
else:
    BOOK_ROOM = KEEP_ROOM
    BOOK_ASSET_ID = "loc_c3d_bench"
    BOOK_ASSET_NAME = "Bench"
    BOOK_AX, BOOK_AZ = 4.25, -3.50
    god._insert_nodes_edges(conn, [{
        "id": BOOK_ASSET_ID, "name": BOOK_ASSET_NAME, "type": "AssetPoint",
        "x": 0.0, "y": 0.0, "elevation": 0.0,
        "local_x": BOOK_AX, "local_y": BOOK_AZ, "width": 0.0, "height": 0.0,
        "z_level": 0, "polygon": "[]", "blob": {},
    }], [{"type": "CONTAINS", "from": BOOK_ROOM, "to": BOOK_ASSET_ID}])

# Pick a valid point inside KEEP_ROOM for the lord's room pose.
keep_ring = bodies._room_ring(conn, KEEP_ROOM)
if keep_ring:
    LORD_RX = round(sum(p[0] for p in keep_ring) / len(keep_ring), 2)
    LORD_RZ = round(sum(p[1] for p in keep_ring) / len(keep_ring), 2)
else:
    LORD_RX, LORD_RZ = 2.0, 2.0

heir_cids = {c["cid"] for c in (_heir_mod.candidates(conn, pid) or [])}
disposable = [
    r[0] for r in rows(
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles "
        "AND c.name IS NOT NULL "
        "RETURN c.id ORDER BY c.id LIMIT 120"
    )
    if r[0] not in heir_cids
       and not one("MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.id ORDER BY t.id LIMIT 1", {"id": r[0]})
]
assert len(disposable) >= 8, f"need >=8 disposable NPCs, got {len(disposable)}"
N_MET, N_KIN, N_STRANGER, N_FIGHT, N_BOOK, N_EXPLICIT, N_COL, N_LAW10 = disposable[:8]

t0 = int(de.now_abs(conn) or (1066 * 365 * 1440 + 600))

# Clear any existing met/kin links on N_MET, N_KIN, N_STRANGER so roles are exact.
for _c in (N_MET, N_KIN, N_STRANGER):
    for _rel in ("HAS_MET", "IS_PARENT_OF", "IS_CHILD_OF", "MARRIED_TO"):
        for _a, _b in ((pid, _c), (_c, pid)):
            conn.execute(
                f"MATCH (a:Character {{id: $a}})-[r:{_rel}]->(b:Character {{id: $b}}) DELETE r",
                {"a": _a, "b": _b},
            )
    try:
        for _a, _b in ((pid, _c), (_c, pid)):
            conn.execute(
                "MATCH (a:Character {id: $a})-[r:WIDOW_OF]->(b:Character {id: $b}) DELETE r",
                {"a": _a, "b": _b},
            )
    except Exception:
        pass

conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:HAS_MET]->(c)",
             {"p": pid, "c": N_MET})
conn.execute("MATCH (p:Character {id: $p}), (c:Character {id: $c}) CREATE (p)-[:IS_PARENT_OF]->(c)",
             {"p": pid, "c": N_KIN})
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Chaplain'], c.is_noble = false",
             {"c": N_MET})
conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Guard'], c.is_noble = false",
             {"c": N_STRANGER})

# Lay met, kin, and unmet stranger dead in KEEP_ROOM.
_place_char(pid, KEEP_ROOM)
for _c in (N_MET, N_KIN, N_STRANGER):
    conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": _c})
    _place_char(_c, KEEP_ROOM)
    death_engine.kill(conn, _c, "slain", at_minute=t0, locations=L)

# --- C1-C4 & C10: bodies_payload body/station gating + R1 read-only -----------
_body_calls = []
_orig_body_for = body_bake.body_for


def _spy_body_for(_conn, cid, priority=2):
    _body_calls.append(str(cid))
    k = hashlib.sha1(str(cid).encode("utf-8")).hexdigest()[:16]
    return {"key": k, "ready": True, "palette": {}}


_MUT = re.compile(r"\b(CREATE|MERGE|SET|DELETE|DETACH|DROP|ALTER|COPY)\b")
_writes = []
_orig_exec = kuzu.Connection.execute


def _spy_exec(self, query, *a, **k):
    if isinstance(query, str) and _MUT.search(query):
        _writes.append(" ".join(query.split())[:140])
    return _orig_exec(self, query, *a, **k)


body_bake.body_for = _spy_body_for
kuzu.Connection.execute = _spy_exec
try:
    payload = pp.bodies_payload(conn, KEEP_ROOM, pid)
finally:
    body_bake.body_for = _orig_body_for
    kuzu.Connection.execute = _orig_exec

by_cid = {b["cid"]: b for b in payload}
b_met = by_cid.get(N_MET) or {}
b_kin = by_cid.get(N_KIN) or {}
b_str = by_cid.get(N_STRANGER) or {}

check("C1 met dead emits non-null body + station",
      isinstance(b_met.get("body"), dict) and len(b_met["body"].get("key", "")) == 16
      and b_met.get("station") == "clergy" and N_MET in _body_calls,
      f"b_met={b_met}")

check("C2 kin dead (without HAS_MET) emits non-null body + station",
      isinstance(b_kin.get("body"), dict) and len(b_kin["body"].get("key", "")) == 16
      and bool(b_kin.get("station")) and N_KIN in _body_calls,
      f"b_kin={b_kin}")

str_real_name = (one("MATCH (c:Character {id: $id}) RETURN coalesce(c.name, '')",
                     {"id": N_STRANGER}) or [""])[0]
check("C4 unmet stranger dead omits body (fog-of-war) while emitting station, figure & masked name",
      b_str.get("body") is None and N_STRANGER not in _body_calls
      and b_str.get("station") == "martial" and isinstance(b_str.get("figure"), dict)
      and bool(b_str.get("name")) and b_str.get("name") != str_real_name,
      f"b_str={b_str} real_name={str_real_name!r} calls={_body_calls}")

check("C10 bodies_payload executes zero Kuzu writes (R1 read-only)",
      len(_writes) == 0, f"writes={_writes}")

# --- C5: room death during live fight persists spot beside lord's pose --------
_place_char(pid, KEEP_ROOM)
_place_char(N_FIGHT, KEEP_ROOM)
pose_store.set_pose(conn, pid, {"kind": "room", "ref": KEEP_ROOM, "x": LORD_RX, "z": LORD_RZ})
conn.execute("MATCH (g:GameState) SET g.fight_state = '', g.succession = ''")
st_f = fight.start(
    conn, [pid], [N_FIGHT], kind="brawl", room_id=KEEP_ROOM, now_min=t0 + 2,
    aims={pid: "hurt", N_FIGHT: "defend"}, locations=L, events_out=[],
)
assert st_f.get("ok"), f"room fight.start failed: {st_f}"
death_engine.kill(conn, N_FIGHT, "slain", at_minute=t0 + 2, locations=L)
fight._clear_fight_state(conn)

r_fight = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN loc.id, coalesce(r.state, ''), coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": N_FIGHT},
)
pl_fight = next((b for b in pp.bodies_payload(conn, KEEP_ROOM, pid) if b["cid"] == N_FIGHT), None)
d_fight = (
    math.hypot(pl_fight["x"] - LORD_RX, pl_fight["z"] - LORD_RZ)
    if pl_fight and "x" in pl_fight and "z" in pl_fight else 999.0
)
inside_ok = (
    True if not keep_ring or not pl_fight or "x" not in pl_fight
    else bodies._point_in_ring(pl_fight["x"], pl_fight["z"], keep_ring)
)
check("C5 room fight death persists spot:X.XX,Z.ZZ beside lord pose and emits x/z",
      bool(r_fight) and r_fight[0] == KEEP_ROOM and r_fight[1] == "fallen"
      and bool(re.match(r"^spot:-?\d+\.\d{2},-?\d+\.\d{2}$", r_fight[2]))
      and pl_fight is not None and d_fight <= 1.25 and inside_ok,
      f"row={r_fight} pl={pl_fight} d={d_fight:.2f} inside={inside_ok}")

# --- C6: room death with pose_book furnishing persists asset spot -------------
_place_char(N_BOOK, BOOK_ROOM)
conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": N_BOOK})
pose_book.claim(
    conn, N_BOOK, BOOK_ROOM,
    {"id": BOOK_ASSET_ID, "name": BOOK_ASSET_NAME, "x": BOOK_AX, "z": BOOK_AZ},
    "sit", t0 + 3, minutes=60,
)
death_engine.kill(conn, N_BOOK, "illness", at_minute=t0 + 3, locations=L)
r_book = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN loc.id, coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": N_BOOK},
)
pl_book = next((b for b in pp.bodies_payload(conn, BOOK_ROOM, pid) if b["cid"] == N_BOOK), None)
d_book = (
    math.hypot(pl_book["x"] - BOOK_AX, pl_book["z"] - BOOK_AZ)
    if pl_book and "x" in pl_book and "z" in pl_book else 999.0
)
check("C6 room death at pose_book station persists asset spot on LIES_IN.place",
      bool(r_book) and r_book[0] == BOOK_ROOM and r_book[1].startswith("spot:")
      and pl_book is not None and d_book <= 0.75,
      f"row={r_book} pl={pl_book} asset=({BOOK_AX},{BOOK_AZ}) d={d_book:.2f}")

# --- C7a: explicit spot kwarg on death_engine.kill ----------------------------
_place_char(N_EXPLICIT, KEEP_ROOM)
conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": N_EXPLICIT})
death_engine.kill(conn, N_EXPLICIT, "slain", at_minute=t0 + 4, locations=L, spot=(3.25, -4.5))
r_exp = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN loc.id, coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": N_EXPLICIT},
)
pl_exp = next((b for b in pp.bodies_payload(conn, KEEP_ROOM, pid) if b["cid"] == N_EXPLICIT), None)
check("C7a death_engine.kill(..., spot=(3.25, -4.5)) persists exact LIES_IN.place + x/z",
      bool(r_exp) and r_exp[0] == KEEP_ROOM and r_exp[1] == "spot:3.25,-4.50"
      and pl_exp is not None and abs(pl_exp.get("x", 0) - 3.25) < 0.01
      and abs(pl_exp.get("z", 0) - (-4.5)) < 0.01,
      f"row={r_exp} pl={pl_exp}")

# --- C8: road-column death stays transient ------------------------------------
travel_api.ensure_column(conn)
_place_char(pid, travel_api.COLUMN_ROOM_ID)
_place_char(N_COL, travel_api.COLUMN_ROOM_ID)
conn.execute("MATCH (c:Character {id: $id}) SET c.needs_live = true", {"id": N_COL})
death_engine.kill(conn, N_COL, "slain", at_minute=t0 + 5, locations=L)
r_col = one("MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state",
            {"id": N_COL})
check("C8 road-column death (_COLUMN_ROOM_ID) leaves no LIES_IN row",
      r_col is None, f"lies={r_col}")

# --- C9: Kuzu Law #10 non-null string compliance on LIES_IN -------------------
bodies.lay(conn, N_LAW10, KEEP_ROOM, t0 + 6, spot=None, place_tag="")
r_l10_none = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state, r.place",
    {"id": N_LAW10},
)
bodies.lay(conn, N_LAW10, KEEP_ROOM, t0 + 6, spot=(float("nan"), 1.0))
r_l10_nan = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state, r.place",
    {"id": N_LAW10},
)
bodies.lay(conn, N_LAW10, KEEP_ROOM, t0 + 6, spot=(True, 2.0))
r_l10_bool = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(:LocationNode) RETURN r.state, r.place",
    {"id": N_LAW10},
)
null_lies = rows(
    "MATCH (:Character)-[r:LIES_IN]->(:LocationNode) "
    "WHERE r.state IS NULL OR r.place IS NULL RETURN r.state, r.place"
)
check("C9 Kuzu Law #10: LIES_IN.state and LIES_IN.place are non-NULL strings for None/NaN/bool spots",
      r_l10_none == ["fallen", ""] and r_l10_nan == ["fallen", ""]
      and r_l10_bool == ["fallen", ""] and len(null_lies) == 0,
      f"none={r_l10_none} nan={r_l10_nan} bool={r_l10_bool} nulls={null_lies}")

# --- C3 & C7b: player room death persists pose_store spot & emits body --------
_place_char(pid, KEEP_ROOM)
pose_store.set_pose(conn, pid, {"kind": "room", "ref": KEEP_ROOM, "x": LORD_RX, "z": LORD_RZ})
death_engine.kill(conn, pid, "slain", at_minute=t0 + 7, locations=L)
r_p = one(
    "MATCH (c:Character {id: $id})-[r:LIES_IN]->(loc:LocationNode) "
    "RETURN loc.id, coalesce(r.state, ''), coalesce(r.place, '') ORDER BY loc.id LIMIT 1",
    {"id": pid},
)
_body_calls.clear()
body_bake.body_for = _spy_body_for
try:
    pl_p_self = next((b for b in pp.bodies_payload(conn, KEEP_ROOM, pid) if b["cid"] == pid), None)
    new_prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles "
                   "AND coalesce(c.is_dead, false) = false "
                   "RETURN c.id ORDER BY c.id LIMIT 1")
    new_pid = new_prow[0] if new_prow else pid
    pl_p_heir = next((b for b in pp.bodies_payload(conn, KEEP_ROOM, new_pid) if b["cid"] == pid), None)
finally:
    body_bake.body_for = _orig_body_for

expected_p_place = f"spot:{LORD_RX:.2f},{LORD_RZ:.2f}"
check("C7b player room death persists lord pose_store spot on LIES_IN.place",
      bool(r_p) and r_p[0] == KEEP_ROOM and r_p[1] == "fallen"
      and r_p[2] == expected_p_place,
      f"row={r_p} expected={expected_p_place}")

check("C3 player corpse emits non-null body + station for player id (and kin heir)",
      pl_p_self is not None and isinstance(pl_p_self.get("body"), dict)
      and bool(pl_p_self.get("station"))
      and (pl_p_heir is not None and (new_pid == pid or isinstance(pl_p_heir.get("body"), dict))),
      f"self={pl_p_self} heir={pl_p_heir} new_pid={new_pid}")

print(f"\nSUMMARY: {len(PASSED)} passed, {len(FAILED)} failed", flush=True)
if FAILED:
    print("FAILED:", FAILED, flush=True)
    sys.exit(1)
