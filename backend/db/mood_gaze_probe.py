"""Mood inertia + the gaze that turns the body.

The laws under test:
  * a dialogue [mood:x] within MOOD_HOLD_MIN of the last change does not
    LAND (the bug: a soul walks in angry, says one pleasantry, and is
    'calm') — but it is QUEUED, and arrives when the hold runs out
  * the hold lapses; re-declaring the mood you already wear is free
  * a FELT event (affect.feel) overrides the hold, re-stamps it, and voids
    anything the talk had queued
  * [gaze at X] parses as an EMOTE that keeps its target (it used to fall
    into the pose lane and die silently on any target that was a person)
  * [bow to Fiona] keeps its target too; end-scene clears the stamps

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 mood_gaze_probe.py -World zoya-land-00d9e4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  {detail}" if detail and not cond else ""))


import main  # noqa: E402 — boots the world copy exactly as uvicorn would
import dialogue_actions as dax  # noqa: E402
from db import affect, drama_engine  # noqa: E402

conn = main.conn
NOW = drama_engine.now_abs(conn)

# ---------------------------------------------------------------------------
print("\n--- 1: moods have inertia ---")
CID = "probe_mood_soul"
main.character_moods.pop(CID, None)
main.character_mood_at.pop(CID, None)
main.character_mood_pending.pop(CID, None)

check("the hold is six in-game minutes", main.MOOD_HOLD_MIN == 6)
check("a first mood lands", main.set_mood(CID, "angry", NOW)
      and main.character_moods[CID] == "angry")
check("a change one minute later is held back",
      not main.set_mood(CID, "calm", NOW + 1)
      and main.character_moods[CID] == "angry")
check("and the held mood is QUEUED, not thrown away",
      main.character_mood_pending.get(CID) == "calm")
check("still held one minute short of the window",
      not main.set_mood(CID, "happy", NOW + main.MOOD_HOLD_MIN - 1)
      and main.character_moods[CID] == "angry")
check("the queue keeps only the LAST thing asked for",
      main.character_mood_pending.get(CID) == "happy")
check("re-declaring the mood you wear is free, does not restart the hold, "
      "and cancels the queue",
      main.set_mood(CID, "angry", NOW + 3)
      and main.character_mood_at[CID] == NOW
      and CID not in main.character_mood_pending)
check("the hold lapses",
      main.set_mood(CID, "calm", NOW + main.MOOD_HOLD_MIN)
      and main.character_moods[CID] == "calm")
check("and the lapse re-stamps",
      main.character_mood_at[CID] == NOW + main.MOOD_HOLD_MIN)

# ---------------------------------------------------------------------------
print("\n--- 1b: a queued mood arrives on its own ---")
# The whole point of the queue: nobody has to ask again. The mood turns the
# moment the hold expires, on the READ path, because that is the only thing
# guaranteed to run after the window closes.
QID = "probe_mood_queued"
for _d in (main.character_moods, main.character_mood_at,
           main.character_mood_pending):
    _d.pop(QID, None)

main.set_mood(QID, "angry", NOW)
check("the second ask is refused and queued",
      not main.set_mood(QID, "cheerful", NOW + 2)
      and main.character_mood_pending.get(QID) == "cheerful")
check("and nothing has changed yet", main.character_moods[QID] == "angry")
check("a read inside the hold does NOT land it early",
      main.mood_for({"id": QID}, NOW + main.MOOD_HOLD_MIN - 1) == "angry")
check("a read after the hold lands it, with no second ask",
      main.mood_for({"id": QID}, NOW + main.MOOD_HOLD_MIN + 20) == "cheerful")
check("stamped when the hold EXPIRED, not when it happened to be read",
      main.character_mood_at[QID] == NOW + main.MOOD_HOLD_MIN)
check("and the queue is empty behind it",
      QID not in main.character_mood_pending)

# ---------------------------------------------------------------------------
print("\n--- 2: a felt event outranks the hold ---")
_soul = None
res = conn.execute("MATCH (c:Character) WHERE c.is_dead = false "
                   "AND NOT 'Player' IN c.roles RETURN c.id LIMIT 1")
if res.has_next():
    _soul = res.get_next()[0]
check("a soul stands ready", _soul is not None)
if _soul:
    main.set_mood(_soul, "calm", NOW)
    affect.feel(conn, _soul, stress=0, mood="afraid",
                moods=main.character_moods, now_min=NOW + 2, why="probe")
    check("the event mood lands inside the hold",
          main.character_moods.get(_soul) == "afraid")
    check("and re-stamps the clock",
          main.character_mood_at.get(_soul) == NOW + 2)
    check("so dialogue cannot immediately talk it away",
          not main.set_mood(_soul, "happy", NOW + 4)
          and main.character_moods[_soul] == "afraid")
    # ...and it must not talk it away six minutes LATE either. A pleasantry
    # queued before the terror is void the moment the terror lands.
    main.set_mood(_soul, "content", NOW + 5)
    check("a queue sits behind the fear",
          main.character_mood_pending.get(_soul) == "content")
    affect.feel(conn, _soul, stress=0, mood="furious",
                moods=main.character_moods, now_min=NOW + 6, why="probe")
    check("and a second felt event VOIDS that queue",
          main.character_moods.get(_soul) == "furious"
          and _soul not in main.character_mood_pending)
    check("so the read path cannot resurrect it",
          main.mood_for({"id": _soul}, NOW + 600) == "furious")

# ---------------------------------------------------------------------------
print("\n--- 3: the gaze keeps its target ---")
_clean, raws = dax.parse_and_strip('So be it. [gaze at the hearth]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_g = next((a for a in acts if a.get("verb") == "gaze"), None)
check("[gaze at the hearth] is an emote", _g is not None
      and _g.get("kind") == "emote", str(acts))
check("and the target survives parsing",
      _g is not None and "hearth" in (_g.get("target") or "").lower(),
      str(_g))
check("the bracket is stripped from the words", "[" not in _clean, _clean)

_clean, raws = dax.parse_and_strip('As you wish. [gaze]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_g = next((a for a in acts if a.get("verb") == "gaze"), None)
check("a bare [gaze] still plays", _g is not None
      and _g.get("kind") == "emote", str(acts))

_clean, raws = dax.parse_and_strip('My lady. [bow to Fiona]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_b = next((a for a in acts if a.get("verb") == "bow"), None)
check("[bow to Fiona] keeps Fiona", _b is not None
      and _b.get("kind") == "emote"
      and "fiona" in (_b.get("target") or "").lower(), str(_b))

_clean, raws = dax.parse_and_strip('Enough. [sit on Bench]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_s = next((a for a in acts if a.get("verb") == "sit"), None)
check("[sit on Bench] still takes the pose lane", _s is not None
      and _s.get("kind") == "pose", str(_s))

# ---------------------------------------------------------------------------
print("\n--- 4: one body reaching another ---")
# THE VERB FENCE (2026-11-10): an emote is an EXPRESSION only. `stomp` is
# one; `fume` is a mood, and left the list with the other moods.
check("stomp is an expression; fume (a mood) is not",
      "stomp" in dax._EMOTES and "fume" not in dax._EMOTES
      and set(dax.EXPRESSIONS) == dax._EMOTES)

_clean, raws = dax.parse_and_strip('How DARE you. [punch Godwin]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_c = next((a for a in acts if a.get("verb") == "punch"), None)
check("[punch Godwin] is a contact, and violent", _c is not None
      and _c.get("kind") == "contact" and _c.get("ok")
      and _c.get("violent") is True
      and "godwin" in (_c.get("target") or "").lower(), str(_c))

_clean, raws = dax.parse_and_strip("Come here. [kiss Aldith's cheek]")
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_c = next((a for a in acts if a.get("verb") == "kiss"), None)
# A KISS IS ASKED, NOT LANDED — the pose epic moved it out of _CONTACT_VERBS and
# into _HANDSHAKE_VERBS, where a two-body deed needs both bodies to agree and
# enters a held joint pose when taken (dialogue_actions.py:255-260 says so in as
# many words). This check still demanded kind == "contact", the pre-pose model,
# and had been red ever since. It is a handshake, offered and staged; her reply
# decides whether it lands.
check("[kiss Aldith's cheek] is ASKED, not landed", _c is not None
      and _c.get("kind") == "handshake" and _c.get("ok")
      and not _c.get("violent")
      and "aldith" in (_c.get("target") or "").lower(), str(_c))

_clean, raws = dax.parse_and_strip('Useless thing. [kick the bench]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_c = next((a for a in acts if a.get("verb") == "kick"), None)
check("[kick the bench] parses — a thing can be kicked too",
      _c is not None and _c.get("kind") == "contact"
      and "bench" in (_c.get("target") or "").lower(), str(_c))

_clean, raws = dax.parse_and_strip('Ha! [wrestle Godwin]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_c = next((a for a in acts if a.get("verb") == "wrestle"), None)
# Same stale model: wrestle is a HANDSHAKE too, and the one handshake that stays
# parsed and unstaged — "the ring can wait" is the note the engine writes
# (dialogue_actions.py:586-590). The intent of this check is unchanged:
# acknowledged, never staged.
check("[wrestle X] is acknowledged but NOT staged", _c is not None
      and _c.get("kind") == "handshake" and not _c.get("ok")
      and "ring can wait" in (_c.get("note") or ""), str(_c))
check("and the bracket still vanishes from the words",
      "[" not in _clean, _clean)

# ---------------------------------------------------------------------------
print("\n--- 5: a rise is a stand (the wife who would not leave the throne) ---")
# The screenshot bug: bare [stand] fell to the EMOTE lane (a 0.1m bob that
# decays back into the seat) because the pose lane demanded a target, so the
# narration said she rose and the server still believed her seated. Every
# spelling of rising must land in the POSE lane as the executor verb "stand".
for _tok in ("[stand]", "[rise]", "[rises]", "[get up]", "[stand up]"):
    _clean, raws = dax.parse_and_strip(f"As you wish, m'lord. {_tok}")
    acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
    _p = next((a for a in acts if a.get("kind") == "pose"), None)
    check(f"{_tok} takes the POSE lane as 'stand'",
          _p is not None and _p.get("verb") == "stand", str(acts))

_clean, raws = dax.parse_and_strip('Very well. [stand by the hearth]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_p = next((a for a in acts if a.get("kind") == "pose"), None)
check("[stand by the hearth] keeps its target",
      _p is not None and _p.get("verb") == "stand"
      and "hearth" in (_p.get("target") or "").lower(), str(_p))

_clean, raws = dax.parse_and_strip('I am weary. [sit]')
acts = dax.execute_actions(conn, {"id": CID, "name": "Probe"}, raws, {})
_e = next((a for a in acts if a.get("verb") == "sit"), None)
# THE VERB FENCE (2026-11-10): `sit` is a posture, not an expression, so a
# bare [sit] (no seat named) no longer plays as an emote - it moves nothing.
check("bare [sit] moves nothing — no seat was named, and sit is no emote",
      _e is not None and _e.get("kind") not in ("emote", "pose")
      and not _e.get("ok"), str(_e))

# The verb_law pin: every door verb it offers is one act_engine executes.
import act_engine as _ae  # noqa: E402
from db import verb_law as _vl  # noqa: E402
_door_verbs = [v for v in _vl.VERBS if v.endswith("_door")]
check("verb_law's door verbs are exactly ones the executor carries "
      "(shut_door was a promise the server refused)",
      all(v in _ae._DOOR_ACTS for v in _door_verbs), str(_door_verbs))

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
