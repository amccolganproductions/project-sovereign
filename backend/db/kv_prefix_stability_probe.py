"""
KV prefix stability probe (#14): verifies that volatile room-presence diffs
(SECTION 2), own-thread plans/decisions (SECTION 0.95), and short-term
memories (* SHORT-TERM MEMORIES) live in `user_prompt`, leaving `system_prompt`
byte-identical across room joins/leaves, decision updates, and STM appends.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe kv_prefix_stability_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import decisions as _dec, drama_engine as de, probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


class _Msg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _Resp:
    def __init__(self, c):
        self.choices = [type("Ch", (), {"message": _Msg(c)})()]
        self.usage = None


class _FakeClient:
    def __init__(self):
        self.calls = []
        outer = self

        class _Comp:
            def create(self, **kw):
                outer.calls.append(kw)
                return _Resp(json.dumps({
                    "thought": "t", "acts": [], "speech": "Aye, my lord.",
                    "beat": "", "feelings": [], "mood": None, "voice": "normal",
                    "leave_room": False, "order": None, "resolve": None,
                    "order_response": None, "note_to_self": None,
                    "stated_facts": {}, "change_clothing": None,
                }))
        self.chat = type("C", (), {})()
        self.chat.completions = _Comp()


def _prompt_pair(speaker, all_chars, hist=()):
    fk = _FakeClient()
    main.run_dialogue_generation(fk, speaker, list(hist), main.conn, all_chars)
    msgs = fk.calls[-1]["messages"]
    return (next(m["content"] for m in msgs if m["role"] == "system"),
            next(m["content"] for m in msgs if m["role"] == "user"))


def _sec2(usr):
    tail = usr.split("SECTION 2: CHARACTERS PRESENT IN THE ROOM", 1)[1]
    for stop in ("SECTION 0.95:", "* SHORT-TERM MEMORIES"):
        if stop in tail:
            tail = tail.split(stop, 1)[0]
    return tail


conn = main.conn
ph.assert_single_identity()
pid = ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
room = main.character_locations.get(pid) or ph.rows(
    conn, "MATCH (r:LocationNode {type: 'Room'}) RETURN r.id ORDER BY r.id LIMIT 1")[0][0]
other_room = ph.rows(
    conn, "MATCH (r:LocationNode {type: 'Room'}) WHERE r.id <> $r RETURN r.id ORDER BY r.id LIMIT 1",
    {"r": room})[0][0]
main.character_locations[pid] = room

npcs_rows = ph.rows(
    conn,
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id ORDER BY c.id LIMIT 5")
check("cast has >= 2 enriched NPCs", len(npcs_rows) >= 2, str(len(npcs_rows)))
spk_id, by_id = npcs_rows[0][0], npcs_rows[1][0]
main.character_locations[spk_id] = room
main.character_locations[by_id] = other_room
main.ensure_has_met(conn, spk_id, by_id)

# Give bystander an edge-linked LTM so edge_ids decoupling is also exercised.
gd = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0] or datetime.date(1066, 1, 1)
conn.execute(
    "CREATE (m:MemoryNode {id: 'mem_kv_probe_edge', subjective_summary: 'Shared council bread.', "
    "memory_type: 'long_term', current_date: $d, current_time: 500, "
    "importance: 7, emotional_resonance: 5, moments: '', deed_id: ''})", {"d": gd})
conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: 'mem_kv_probe_edge'}) "
             "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": spk_id})
conn.execute("MATCH (m:MemoryNode {id: 'mem_kv_probe_edge'}), (b:Character {id: $b}) "
             "CREATE (m)-[:ABOUT_CHARACTER]->(b)", {"b": by_id})

main.active_parley_members = {pid, spk_id}
p1, n1 = main.fetch_characters(conn)
spk1 = next(n for n in n1 if n["id"] == spk_id)
sys1, usr1 = _prompt_pair(spk1, [p1] + n1)

check("volatile sections moved out of system_prompt into user_prompt",
      "SECTION 2: CHARACTERS PRESENT IN THE ROOM" not in sys1
      and "SECTION 3: OTHER PEOPLE OF IMPORTANCE OUTSIDE THE ROOM" not in sys1
      and "SECTION 0.95: YOUR OWN THREAD" not in sys1
      and "* SHORT-TERM MEMORIES" not in sys1
      and "SECTION 2: CHARACTERS PRESENT IN THE ROOM" in usr1
      and "* SHORT-TERM MEMORIES" in usr1
      and "* LONG-TERM MEMORIES" in sys1)

# (a) Bystander enters the room mid-talk.
main.character_locations[by_id] = room
p2, n2 = main.fetch_characters(conn)
spk2 = next(n for n in n2 if n["id"] == spk_id)
sys2, usr2 = _prompt_pair(spk2, [p2] + n2)
check("a. system_prompt is byte-identical when a bystander joins the room",
      sys1 == sys2 and usr1 != usr2,
      f"len1={len(sys1)} len2={len(sys2)}")

# (b) Decision / mem_state updates mid-talk.
_dec.record(conn, spk_id, "gate_watch", {"order": "Hold the gate watch"},
            reason="The roads are restless", day=gd.toordinal(), minute=700)
sys3, usr3 = _prompt_pair(spk2, [p2] + n2)
check("b. system_prompt is byte-identical after decision update (usr carries SECTION 0.95)",
      sys2 == sys3 and "SECTION 0.95: YOUR OWN THREAD" in usr3,
      f"len2={len(sys2)} len3={len(sys3)}")

# (c) New short-term memory appended mid-talk.
conn.execute(
    "CREATE (m:MemoryNode {id: 'mem_kv_probe_stm', subjective_summary: 'Saw a messenger arrive.', "
    "memory_type: 'short_term', current_date: $d, current_time: 720, "
    "importance: 5, emotional_resonance: 4, moments: '', deed_id: ''})", {"d": gd})
conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: 'mem_kv_probe_stm'}) "
             "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": spk_id})
sys4, usr4 = _prompt_pair(spk2, [p2] + n2)
check("c. system_prompt is byte-identical after STM append (usr carries new STM)",
      sys3 == sys4 and "Saw a messenger arrive." in usr4,
      f"len3={len(sys3)} len4={len(sys4)}")

# (d) Known non-is_on_mind acquaintance (NOT alphabetically first in SECTION 4) joins & leaves.
_all_npc_rows = ph.rows(
    conn,
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name ORDER BY c.name")
_by_name_map = {r[1]: r[0] for r in _all_npc_rows if r[0] not in (spk_id, by_id)}
_s4_lines = [ln for ln in sys4.split("SECTION 4:", 1)[-1].split("\n\n", 1)[0].splitlines()
             if ln.strip().startswith("* ")]
_acq = next(
    ((_nm, _by_name_map[_nm]) for _nm in (ln.split(":")[0].strip("* ").strip() for ln in reversed(_s4_lines[1:]))
     if _nm in _by_name_map),
    None)
if _acq is None:
    _cands = [(cid, nm) for cid, nm in _all_npc_rows
              if cid not in (spk_id, by_id) and nm not in usr4 and nm not in sys4]
    for _cid, _cnm in _cands[:3]:
        main.ensure_has_met(conn, spk_id, _cid)
    sys4b, usr4b = _prompt_pair(spk2, [p2] + n2)
    _s4_lines = [ln for ln in sys4b.split("SECTION 4:", 1)[-1].split("\n\n", 1)[0].splitlines()
                 if ln.strip().startswith("* ")]
    _acq = next(
        ((_nm, _by_name_map[_nm]) for _nm in (ln.split(":")[0].strip("* ").strip() for ln in reversed(_s4_lines[1:]))
         if _nm in _by_name_map),
        None)
assert _acq is not None, f"no non-first SECTION 4 acquaintance found: {_s4_lines}"
_acq_name, _acq_id = _acq
main.character_locations[_acq_id] = other_room
_p_d0, _n_d0 = main.fetch_characters(conn)
_sys_d0, _usr_d0 = _prompt_pair(next(n for n in _n_d0 if n["id"] == spk_id), [_p_d0] + _n_d0)
main.character_locations[_acq_id] = room
_p_d1, _n_d1 = main.fetch_characters(conn)
_sys_d1, _usr_d1 = _prompt_pair(next(n for n in _n_d1 if n["id"] == spk_id), [_p_d1] + _n_d1)
main.character_locations[_acq_id] = other_room
_p_d2, _n_d2 = main.fetch_characters(conn)
_sys_d2, _usr_d2 = _prompt_pair(next(n for n in _n_d2 if n["id"] == spk_id), [_p_d2] + _n_d2)
_sec2_d0, _sec2_d1, _sec2_d2 = (_sec2(_u) for _u in (_usr_d0, _usr_d1, _usr_d2))
check("d. non-is_on_mind acquaintance join/leave keeps system_prompt byte-identical (SECTION 4 invariant) and toggles SECTION 2",
      _sys_d0 == _sys_d1 == _sys_d2 and _acq_name in _sec2_d1
      and _acq_name not in _sec2_d0 and _acq_name not in _sec2_d2,
      f"acq={_acq_name} len0={len(_sys_d0)} len1={len(_sys_d1)} len2={len(_sys_d2)}")

# (e) Two non-is_on_mind acquaintances sharing identical full name ("Osmund Twin")
# with distinct roles/opinions: entering/leaving room keeps system_prompt byte-identical.
_e_cands = [
    _by_name_map[nm] for nm in (ln.split(":")[0].strip("* ").strip() for ln in _s4_lines)
    if nm in _by_name_map and _by_name_map[nm] not in (spk_id, by_id, _acq_id)
]
for _cid, _cnm in _all_npc_rows:
    if len(_e_cands) >= 2:
        break
    if _cid not in (spk_id, by_id, _acq_id) and _cid not in _e_cands and _cnm not in _usr_d0 and _cnm not in _sys_d0:
        _e_cands.append(_cid)
assert len(_e_cands) >= 2, f"need >=2 candidates for duplicate-name test: {_e_cands}"
_dup_a, _dup_b = _e_cands[0], _e_cands[1]
main.character_locations[_dup_a] = other_room
main.character_locations[_dup_b] = other_room
conn.execute("MATCH (c:Character {id: $id}) SET c.name = 'Osmund Twin', c.roles = ['Captain of the Guard']", {"id": _dup_a})
conn.execute("MATCH (c:Character {id: $id}) SET c.name = 'Osmund Twin', c.roles = ['Court Godi']", {"id": _dup_b})
main.ensure_has_met(conn, spk_id, _dup_a)
main.ensure_has_met(conn, spk_id, _dup_b)
for _tid, _sc in ((_dup_a, 0), (_dup_b, 45)):
    conn.execute("MATCH (s:Character {id: $s})-[r:OPINION_OF]->(t:Character {id: $t}) DELETE r", {"s": spk_id, "t": _tid})
    conn.execute("MATCH (s:Character {id: $s}), (t:Character {id: $t}) CREATE (s)-[:OPINION_OF {score: $sc}]->(t)", {"s": spk_id, "t": _tid, "sc": _sc})
_move_id = ph.rows(conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id", {"ids": [_dup_a, _dup_b]})[-1][0]
_p_e0, _n_e0 = main.fetch_characters(conn)
_sys_e0, _usr_e0 = _prompt_pair(next(n for n in _n_e0 if n["id"] == spk_id), [_p_e0] + _n_e0)
main.character_locations[_move_id] = room
_p_e1, _n_e1 = main.fetch_characters(conn)
_sys_e1, _usr_e1 = _prompt_pair(next(n for n in _n_e1 if n["id"] == spk_id), [_p_e1] + _n_e1)
main.character_locations[_move_id] = other_room
_p_e2, _n_e2 = main.fetch_characters(conn)
_sys_e2, _usr_e2 = _prompt_pair(next(n for n in _n_e2 if n["id"] == spk_id), [_p_e2] + _n_e2)
_sec2_e0, _sec2_e1, _sec2_e2 = (_sec2(_u) for _u in (_usr_e0, _usr_e1, _usr_e2))
check("e. identical-name non-is_on_mind acquaintances join/leave keeps system_prompt byte-identical and updates SECTION 2",
      _sys_e0 == _sys_e1 == _sys_e2 and "Osmund Twin" in _sec2_e1
      and "Osmund Twin" not in _sec2_e0 and "Osmund Twin" not in _sec2_e2,
      f"len0={len(_sys_e0)} len1={len(_sys_e1)} len2={len(_sys_e2)}")

# (f) Case-only name difference ("Osmund Twin" vs "osmund twin") with identical
# role & opinion: moving either twin into/out of room keeps system_prompt byte-identical.
conn.execute("MATCH (c:Character {id: $id}) SET c.name = 'Osmund Twin', c.roles = [], c.is_noble = true", {"id": _dup_a})
conn.execute("MATCH (c:Character {id: $id}) SET c.name = 'osmund twin', c.roles = [], c.is_noble = true", {"id": _dup_b})
for _tid in (_dup_a, _dup_b):
    conn.execute("MATCH (s:Character {id: $s})-[r:OPINION_OF]->(t:Character {id: $t}) DELETE r", {"s": spk_id, "t": _tid})
    conn.execute("MATCH (s:Character {id: $s}), (t:Character {id: $t}) CREATE (s)-[:OPINION_OF {score: 0}]->(t)", {"s": spk_id, "t": _tid})
_f_turns = []
for _la, _lb in ((other_room, other_room), (room, other_room), (other_room, room), (other_room, other_room)):
    main.character_locations[_dup_a], main.character_locations[_dup_b] = _la, _lb
    _pf, _nf = main.fetch_characters(conn)
    _f_turns.append(_prompt_pair(next(n for n in _nf if n["id"] == spk_id), [_pf] + _nf))
_f_sys = [s for s, _ in _f_turns]
_s2_f0, _s2_fa, _s2_fb, _s2_f2 = (_sec2(u) for _, u in _f_turns)
check("f. case-only twin acquaintances with identical role/opinion keep system_prompt byte-identical and toggle SECTION 2",
      len(set(_f_sys)) == 1 and "Osmund Twin" in _s2_fa and "osmund twin" not in _s2_fa
      and "osmund twin" in _s2_fb and "Osmund Twin" not in _s2_fb
      and all("Osmund Twin" not in s and "osmund twin" not in s for s in (_s2_f0, _s2_f2)),
      f"lens={[len(s) for s in _f_sys]}")

main.active_parley_members = set()
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print(f"  FAILED: {f}")
sys.exit(1 if FAILED else 0)
