"""
Contact probe — the /api/contact door after deed channel A2.

THE LAW THIS PINS
-----------------
The server, never the client, decides which verbs need the other's
agreement (contact_engine's tables). Since A2 (the user's decision of
2026-09-27) that agreement is NEVER asked here: a deed of two bodies is an
OFFER TOKEN on the player's line, answered in the target's own turn
(db/handshake_probe.py pins that lane). So /api/contact refuses every
handshake verb with a 409 that names the token to send instead — and asks
no LLM, calls no consent_mechanical, moves no body, writes no beat. What
remains is the unilateral shove: no ask, stress through the ONE affect door,
the beat filed under the PLAYER (the caption law). consent_mechanical itself
survives for souls outside anyone's turn (ambient/idle) and stays
deterministic.

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe contact_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
from fastapi import HTTPException   # noqa: E402
from db import contact_engine as ce  # noqa: E402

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


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
named = [r[0] for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id LIMIT 8")]
FIRST, SECOND = named[0], named[1]

from db import noble_travel  # noqa: E402
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_player_fort(main.conn)  # a fresh world's keep is a shell
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
for cid in (FIRST, SECOND):
    move_engine._write_both(cid, room)

# ---------------------------------------------------------------------------
# 1. The tables, not the client, route consent.
# ---------------------------------------------------------------------------
check("every handshake verb needs the other's agreement",
      all(ce.needs_consent(v) for v in ce.HANDSHAKE_WHATS))
check("push does not", not ce.needs_consent("push")
      and "push" in ce.UNILATERAL_VERBS)
try:
    main.contact_request(FIRST, main.ContactRequest(verb="tickle"))
    check("an unknown deed is refused", False)
except HTTPException as e:
    check("an unknown deed is refused (400)", e.status_code == 400)

# ---------------------------------------------------------------------------
# 2. A handshake verb is an OFFER TOKEN now: refused here, asking nobody.
# ---------------------------------------------------------------------------
from db import idle_engine as _ie  # noqa: E402
main.conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.active_parley_members = {pid, FIRST, SECOND}
main.turns_since_last_speech = {FIRST: 0, SECOND: 0}
main.session_history = []
main.witnessed_history = {}
_ie.clear_held_poses()
_ie._notes.pop(FIRST, None)

_asked = []
_orig_cm = ce.consent_mechanical
_orig_gen = main.run_dialogue_generation
ce.consent_mechanical = lambda *a, **k: _asked.append(("cm", a)) or True
main.run_dialogue_generation =     lambda *a, **k: _asked.append(("llm", k.get("decision_ask"))) or None
_codes = {}
try:
    for _v in ce.HANDSHAKE_WHATS:
        try:
            main.contact_request(FIRST, main.ContactRequest(verb=_v))
            _codes[_v] = ("no raise", None)
        except HTTPException as e:
            _codes[_v] = (e.status_code, e.detail)
finally:
    ce.consent_mechanical = _orig_cm
    main.run_dialogue_generation = _orig_gen
check("every handshake verb is refused with 409",
      all(c == 409 for c, _d in _codes.values()))
check("...the detail names the offer token to send instead",
      all(isinstance(d, dict)
          and (d.get("token") or {}).get("verb") == "offer"
          and (d.get("token") or {}).get("what") == v
          and (d.get("token") or {}).get("target_cid") == FIRST
          for v, (c, d) in _codes.items()))
check("...and nobody was asked: no LLM, no consent_mechanical", not _asked)
check("...no body moved, no pose held",
      _ie.pose_of(FIRST) is None and _ie.pose_of(pid) is None)
check("...no beat entered the transcript", not main.session_history)

# ---------------------------------------------------------------------------
# 3. The mechanical mind is deterministic — no dice-farming a refusal. It
#    survives for souls outside anyone's turn (ambient/idle).
# ---------------------------------------------------------------------------
_a1 = ce.consent_mechanical(main.conn, FIRST, pid, "hug", 600)
_a2 = ce.consent_mechanical(main.conn, FIRST, pid, "hug", 630)  # same hour
check("the same ask in the same hour gets the same answer", _a1 == _a2)

# ---------------------------------------------------------------------------
# 4. A shove: no ask, a struck-shaped block, stress through the ONE door,
#    the beat filed under the PLAYER and fanned to every witness.
# ---------------------------------------------------------------------------
from db import affect as _affect  # noqa: E402
_felt = []
_orig_feel = _affect.feel


def _spy_feel(conn_, cid_, **kw):
    _felt.append((cid_, kw.get("stress"), kw.get("tag")))
    return _orig_feel(conn_, cid_, **kw)


_affect.feel = _spy_feel
try:
    r_push = main.contact_request(FIRST, main.ContactRequest(verb="push"))
finally:
    _affect.feel = _orig_feel

check("a shove lands without an ask", r_push.get("accepted") is True)
_cp = r_push.get("contact") or {}
check("the block is violent and not consented",
      _cp.get("violent") is True and not _cp.get("consented"))
check("the shoved soul pays stress through affect.feel",
      any(c == FIRST and s == 6 and t == "contact" for c, s, t in _felt))
check("the room hears a shove-shaped beat",
      "shove" in (r_push.get("narration") or "").lower())
_player_name = rows("MATCH (c:Character {id:$i}) RETURN c.name",
                    {"i": pid})[0][0]
check("the beat is stage direction filed under the PLAYER",
      any(sp == _player_name and (tx or "").startswith("*")
          for sp, tx in main.session_history))
check("every other member witnessed it",
      all(any((tx or "").startswith("*") for _, tx in
              main.witnessed_history.get(nid, []))
          for nid in (FIRST, SECOND)))

# ---------------------------------------------------------------------------
# 5. The bracket parser: handshakes are their own kind now.
# ---------------------------------------------------------------------------
import dialogue_actions as da  # noqa: E402
_speaker = {"id": SECOND, "name": "Probe Soul"}
_clean, _raws = da.parse_and_strip("So good to see you. [hug Fiona]")
_res = da.execute_actions(main.conn, _speaker, _raws, {"Fiona": FIRST})
_hs = [a for a in _res if a.get("kind") == "handshake"]
check("[hug X] parses as a staged handshake",
      len(_hs) == 1 and _hs[0].get("ok") is True
      and _hs[0].get("verb") == "hug")
_clean2, _raws2 = da.parse_and_strip("Have at you! [wrestle Wat]")
_res2 = da.execute_actions(main.conn, _speaker, _raws2, {"Wat": FIRST})
_hs2 = [a for a in _res2 if a.get("kind") == "handshake"]
check("[wrestle X] still waits for its ring",
      len(_hs2) == 1 and _hs2[0].get("ok") is False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
