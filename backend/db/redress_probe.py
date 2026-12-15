"""
Redress probe (user 11-08: "Current Clothing: Nothing at all" long after an
intimate scene; NPCs who undressed never dressed again).

  D1  undress, then the parley scene closes (main._clear_parley_state):
      the NPC wears her set again and `last` is spent
  D2  the PLAYER is never dressed automatically (scene close, morning pass)
  D3  a soul still in a hold stays bare; once the hold is gone she dresses
  D4  the morning pass dresses a bare NPC (one query finds her), skips a
      soul mid-talk, and a soul asleep is dressed by it (the night is over)
  D5  clothes out of reach are not conjured: a set left in another room
      stays there, she stays bare, and nothing raises

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe redress_probe
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
from db import dressing              # noqa: E402
from db import idle_engine as ie     # noqa: E402
from db import outfit_store          # noqa: E402
from db import verb_law              # noqa: E402
from db import wardrobe              # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


conn = main.conn
LOC = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _setm(ms):
    main.active_parley_members.clear()
    main.active_parley_members.update(ms)


def worn_of(cid):
    rec = outfit_store.load_outfit(conn, cid) or {}
    return {s: i for s, i in (rec.get("worn") or {}).items() if i}


def last_of(cid):
    return (outfit_store.load_outfit(conn, cid) or {}).get("last")


def strip(cid):
    outfit_store.ensure_dressed(conn, cid)
    wardrobe.ensure(conn, cid)
    r = dressing.undress(conn, cid, locations=LOC)
    return r.get("ok") and not worn_of(cid) and bool(last_of(cid))


souls = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
             "AND coalesce(c.is_placeholder, false) = false "
             "AND NOT 'Player' IN c.roles "
             "RETURN c.id ORDER BY c.id LIMIT 8")
cids = [r[0] for r in souls]
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id "
           "ORDER BY c.id LIMIT 1")[0][0]
check("setup: souls found", len(cids) >= 5, str(len(cids)))
A, B, C, D, E = cids[:5]

# The rota's sleep verdict is not under test: awake unless a case says so.
_real_asleep = verb_law._asleep
verb_law._asleep = lambda conn_, cid_, now_: False
ie._held_poses.clear()

# D1 -------------------------------------------------------------------------
check("D1 setup: A is bare with a kept set", strip(A))
_setm([A])
main._clear_parley_state()
check("D1 scene close dresses A", bool(worn_of(A)), str(worn_of(A)))
check("D1 last is spent", not last_of(A), str(last_of(A)))

# D2 -------------------------------------------------------------------------
outfit_store.ensure_dressed(conn, pid)
wardrobe.ensure(conn, pid)
dressing.undress(conn, pid, locations=LOC)
check("D2 setup: the lord is bare", not worn_of(pid))
check("D2 redress_if_bare refuses the player",
      dressing.redress_if_bare(conn, pid) is False and not worn_of(pid))
_setm([pid])
main._clear_parley_state()
check("D2 scene close leaves the player bare", not worn_of(pid))
check("D2 the bare scan never lists the player", pid not in dressing.bare_with_last(conn))
dressing.morning_pass(conn)
check("D2 morning pass leaves the player bare", not worn_of(pid))
dressing.redress(conn, pid, locations=LOC)     # tidy: his own chip would

# D3 -------------------------------------------------------------------------
check("D3 setup: B is bare", strip(B))
ie._held_poses[B] = {"verb": "embrace", "partners": [C], "since_min": 0, "room": None}
ie._held_poses[C] = {"verb": "embrace", "partners": [B], "since_min": 0, "room": None}
check("D3 held B is not dressed", dressing.redress_if_bare(conn, B) is False
      and not worn_of(B))
_setm([])
dressing.morning_pass(conn)
check("D3 the morning pass leaves a held soul bare", not worn_of(B))
ie._held_poses.clear()
check("D3 once the hold is gone she dresses", dressing.redress_if_bare(conn, B)
      and bool(worn_of(B)))

# D4 -------------------------------------------------------------------------
check("D4 setup: C and D bare", strip(C) and strip(D))
check("D4 one query finds them", {C, D} <= set(dressing.bare_with_last(conn)))
n = dressing.morning_pass(conn, skip=[D])
check("D4 morning pass dresses C", bool(worn_of(C)), str(n))
check("D4 morning pass skips the soul mid-talk", not worn_of(D))
verb_law._asleep = lambda conn_, cid_, now_: True
check("D4 an asleep soul is not dressed at a scene close",
      dressing.redress_if_bare(conn, D) is False and not worn_of(D))
dressing.morning_pass(conn)
check("D4 but the morning pass dresses her", bool(worn_of(D)))
verb_law._asleep = lambda conn_, cid_, now_: False

# D5 -------------------------------------------------------------------------
check("D5 setup: E bare", strip(E))
ids = [i.get("item_id") for i in (last_of(E) or {}).values() if i]
for iid in ids:
    r = rows("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": iid})
    b = json.loads(r[0][0])
    b["kept"] = "room_far_away_probe"
    b["carrier"] = None
    conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                 {"i": iid, "b": json.dumps(b)})
ok = dressing.redress_if_bare(conn, E)
check("D5 clothes out of reach are not conjured", ok is False and not worn_of(E),
      str(worn_of(E)))
check("D5 her kept set is still there", bool(last_of(E)))

# D6 (G#38) - a FULL STRIP BY HAND: the Wardrobe's "No ..." in every slot -------
outfit_store.ensure_dressed(conn, A)
wardrobe.ensure(conn, A)
dressing.redress(conn, A, locations=LOC)
_w6 = worn_of(A)
_r6 = dressing.dress(conn, A, {s: None for s in _w6}, locations=LOC)
check("D6 setup: every slot emptied by hand strips her",
      bool(_w6) and _r6.get("ok") and not worn_of(A), str(_r6))
check("D6 ...and keeps what came off as `last`, as undress does",
      set((last_of(A) or {}).keys()) == set(_w6.keys()), str(last_of(A)))
check("D6 Dress again puts it back on",
      dressing.redress(conn, A, locations=LOC).get("ok") and bool(worn_of(A)))
if len(_w6) > 1:
    _r6b = dressing.dress(conn, A, {next(iter(_w6)): None}, locations=LOC)
    check("D6 one slot emptied (still dressed) leaves `last` as it was",
          _r6b.get("ok") and bool(worn_of(A)) and not last_of(A),
          str(last_of(A)))

# D7 (W4.3) - departure redress on _set_room and the bare index ---------------
from db import door_locks as _dl7    # noqa: E402
from db import drama_engine as _de7  # noqa: E402
from db import sneak_state as _ss7   # noqa: E402

_r7_list = [r[0] for r in rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id")]
_now7 = _de7.now_abs(conn)
_R7_A = _R7_B = None
for _r7 in _r7_list:
    for _nb7 in _ss7._adjacent_rooms(conn, _r7):
        if (not _dl7.lock_engaged(conn, _r7, _nb7)
                and not _dl7.shut_in(conn, A, _r7, _now7, {A: _r7})):
            _R7_A, _R7_B = _r7, _nb7
            break
    if _R7_A:
        break
check("D7 setup: two adjacent unlocked rooms found", bool(_R7_A and _R7_B))
_setm([])

# (h) a bare, unheld, awake NPC taking a goto step dresses before she arrives
ie._held_poses.clear()
ie._notes.clear()
verb_law._asleep = lambda conn_, cid_, now_: False
LOC[A] = _R7_A
check("D7h setup: A is bare and in the bare index",
      strip(A) and dressing.is_bare_now(conn, A))
_dl7._grant(A, _R7_B, _now7)
ie._begin_goto(conn, "", A, "A", _R7_B, "next", LOC, _now7 - 10)
_g7 = ie._note(A).get("goto")
if _g7:
    _g7["last_step_min"] = _now7 - 10
    _g7["last_step_tick"] = ie._pulse_tick["n"] - 1
ie._advance_gotos(conn, "", LOC, [{"cid": A, "name": "A"}], pid, [], _now7)
check("D7h bare unheld awake NPC dresses on goto step",
      LOC.get(A) == _R7_B and bool(worn_of(A)) and not dressing.is_bare_now(conn, A),
      f"loc={LOC.get(A)} worn={bool(worn_of(A))} bare_idx={dressing.is_bare_now(conn, A)}")

# (i) NEGATIVES: bare NPC in a hold stays bare; player stays bare; asleep soul stays bare
LOC[B] = _R7_A
check("D7i setup: B is bare", strip(B))
ie._held_poses[B] = {"verb": "embrace", "partners": [C], "since_min": _now7, "room": _R7_A}
ie._held_poses[C] = {"verb": "embrace", "partners": [B], "since_min": _now7, "room": _R7_A}
ie._set_room(conn, LOC, B, _R7_B, now_min=_now7)
check("D7i1 NEGATIVE: bare NPC in a hold stays bare on room change",
      not worn_of(B), str(worn_of(B)))
ie._held_poses.clear()
dressing.redress_if_bare(conn, B, locations=LOC)

outfit_store.ensure_dressed(conn, pid)
wardrobe.ensure(conn, pid)
LOC[pid] = _R7_A
dressing.undress(conn, pid, locations=LOC)
ie._set_room(conn, LOC, pid, _R7_B, now_min=_now7)
check("D7i2 NEGATIVE: player stays bare on room change",
      not worn_of(pid), str(worn_of(pid)))
dressing.redress(conn, pid, locations=LOC)

LOC[C] = _R7_A
check("D7i3 setup: C is bare", strip(C))
verb_law._asleep = lambda conn_, cid_, now_: cid_ == C
ie._set_room(conn, LOC, C, _R7_B, now_min=_now7)
check("D7i3 NEGATIVE: asleep soul stays bare on room change",
      not worn_of(C), str(worn_of(C)))
verb_law._asleep = lambda conn_, cid_, now_: False
dressing.redress_if_bare(conn, C, locations=LOC)

# (j) clearing the index re-seeds from bare_with_last; dress_many leaves a fresh soul out
LOC[D] = _R7_A
check("D7j setup: D is bare", strip(D) and dressing.is_bare_now(conn, D))
outfit_store.clear_bare_index()
check("D7j1 clearing the index and reading re-seeds from bare_with_last",
      not outfit_store._BARE and dressing.is_bare_now(conn, D))
dressing.redress_if_bare(conn, D, locations=LOC)
check("D7j2 dressing discards D from the index", not dressing.is_bare_now(conn, D))

# dress_many over a fresh soul (no outfit record) leaves her out of the index
_fresh_cids = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 12")]
_F = next((x for x in _fresh_cids if x not in (A, B, C, D, E)), E)
conn.execute("MATCH (c:Character {id: $id}) SET c.outfit = ''", {"id": _F})
outfit_store.bare_index(conn).add(_F)
outfit_store.dress_many(conn, [_F])
check("D7j3 dress_many over a fresh soul leaves her dressed and out of the index",
      bool(worn_of(_F)) and not dressing.is_bare_now(conn, _F),
      f"worn={bool(worn_of(_F))} bare_idx={dressing.is_bare_now(conn, _F)}")

# (k) B1 (N4 + C9): bare_index seeds ALL bare souls (player and no-`last`
# included), arrival into a naked player's room fires pda_reaction.on_arrival,
# and a naked player stepping room to room skips departure redress_if_bare.
from db import pda_reaction as _pda7  # noqa: E402
outfit_store.ensure_dressed(conn, pid)
wardrobe.ensure(conn, pid)
LOC[pid] = _R7_B
dressing.undress(conn, pid, locations=LOC)
outfit_store.clear_bare_index()
check("D7k1 bare_index re-seed includes naked player",
      not outfit_store._BARE and dressing.is_bare_now(conn, pid),
      f"bare_idx={dressing.is_bare_now(conn, pid)}")

_arr_calls = []
_real_on_arr = _pda7.on_arrival
_pda7.on_arrival = lambda *a, **kw: _arr_calls.append((a, kw))
try:
    LOC[A] = _R7_A
    ie._set_room(conn, LOC, A, _R7_B, arrival=True, player_id=pid, now_min=_now7)
finally:
    _pda7.on_arrival = _real_on_arr
check("D7k2 NPC arriving in naked player's room fires pda_reaction.on_arrival",
      len(_arr_calls) >= 1, f"calls={len(_arr_calls)}")

_rib_calls = []
_real_rib = dressing.redress_if_bare
dressing.redress_if_bare = lambda *a, **kw: (_rib_calls.append(a), False)[1]
try:
    ie._set_room(conn, LOC, pid, _R7_A, arrival=False, player_id=pid, now_min=_now7)
finally:
    dressing.redress_if_bare = _real_rib
check("D7k3 naked player stepping room to room skips departure redress_if_bare",
      len(_rib_calls) == 0, f"calls={len(_rib_calls)}")
dressing.redress(conn, pid, locations=LOC)

# Bare NPC with NO `last` set is still seeded into bare_index across reload.
outfit_store.wear(conn, E, {}, last=None)
outfit_store.clear_bare_index()
check("D7k4 bare_index re-seed includes bare soul with no kept `last`",
      not outfit_store._BARE and dressing.is_bare_now(conn, E),
      f"bare_idx={dressing.is_bare_now(conn, E)}")
outfit_store.dress(conn, E)

verb_law._asleep = _real_asleep
ie._held_poses.clear()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
