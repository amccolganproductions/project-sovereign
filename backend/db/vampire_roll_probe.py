"""
Vampire roll probe — V9: every unwilling bite ROLLS; a failure costs a day;
a bite's talk is no introduction, and an unseen biter stays unknown.

THE LAWS THIS PINS (plans/vampires.md V9, the user 2026-09-29)
------------------------------------------------------------------------------
  R1  every unwilling route rolls the bite's own dice (challenge.roll_challenge,
      ctype "bite", the stake's tier — drain average / turn hard / kill very
      hard): crime_actions.attempt_bite (the idle feed, the NPC act, the room
      menu's sleeper path) and the parley Attempt (_run_challenge). Willing
      bites (offer_neck / ask_drink) never roll.
  R2  bands -> effects: success = the chosen kind; partial success = a drain
      only; partial / full failure = nothing bitten, the victim's memory of
      the attempt (parley_turn's BITE_FAILED / BITE_MISSED lines), the sting
      on a full failure (violence's own), and the biter barred.
  R3  the sleeper with nobody awake is an AUTOMATIC success (no d100) — and
      the room menu bites only such a sleeper (`need_parley` otherwise).
  R4  the cooldown: `bite_fail_until` in the physique JSON (a twin never
      copies it — physique.VAMPIRE_BODY_KEYS); every unwilling route refuses
      for 24 hours (attempt_bite, the parley chip, the room menu, the idle
      feed), then lifts.
  R5  the idle feed rolls; the watched scene opens ONLY with the lord in the
      room (never for the dead, nor a sleeper who slept through it); with him
      away it is silent; the lord as prey is never bitten headless.
  I1  a bite's talk is no introduction: no HAS_MET between biter and bitten
      while it lasts (acquaintance.bar_meeting — main.ensure_has_met is a
      no-op on the pair), the bar lifts with the talk.
  I2  identity: a victim who does not identify the biter (a stranger, or a
      sneak unseen) sees him masked — knows_name, named_set, perceived_player,
      the transcript view and the memory all withhold the name; no KNOWS_NAME
      is written for the pair while masked.
  I3  identity by VOICE: an all-asterisk line (or a silent send) keeps the
      mask; voiced words from a biter she already knows unmask; an unmet
      voice stays a stranger's unless he says his own name (KNOWS_NAME then,
      never HAS_MET).

Runs on a COPY of the world (never the live file):
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe vampire_roll_probe
"""
import json
import os
import sys
import types

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main            # noqa: E402
import move_engine     # noqa: E402
import parley_turn as pt   # noqa: E402
from db import acquaintance as acq       # noqa: E402
from db import challenge as ch           # noqa: E402
from db import crime_actions as ca       # noqa: E402
from db import drama_engine as de        # noqa: E402
from db import idle_engine as ie         # noqa: E402
from db import name_knowledge as nk      # noqa: E402
from db import npc_scene                 # noqa: E402
from db import physique                  # noqa: E402
from db import vampire as vamp           # noqa: E402
from db.ages import is_infant            # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = main.conn
NOW = de.now_abs(conn)

# --- the stage: the lord's keep, a vampire, four grown mortals ---------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
ROOM = main.character_locations.get(pid)
room_ids = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "RETURN r.id ORDER BY r.id", {"s": keep_id})]
ROOM2 = next((r for r in room_ids if r != ROOM), None)
_today = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]


def _grown(dob):
    try:
        return not is_infant((_today - dob).days // 365) \
            and (_today - dob).days >= 17 * 365
    except Exception:
        return False


cands = [r for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL "
    "AND NOT 'Vampire' IN coalesce(c.hidden_traits, []) "
    "RETURN c.id, c.name, c.dob, c.roles ORDER BY c.id")
    if _grown(r[2])]
from db import bulk_reads  # noqa: E402
_kin = bulk_reads.family_set(conn, pid, [r[0] for r in cands])
# Strangers to the lord: not kin, not of any household (no disguise fools
# his own household — name_knowledge._serves_this_lord).
strangers = [r for r in cands if r[0] not in _kin
             and "Household" not in (r[3] or [])]
others = [r for r in cands if r[0] not in {s[0] for s in strangers[:2]}]
check("stage: enough souls", len(strangers) >= 2 and len(others) >= 4,
      f"{len(strangers)} strangers, {len(others)} others")
(X, X_n) = strangers[0][:2]          # a stranger to the lord
(Z, Z_n) = strangers[1][:2]          # another
rest = [r for r in others if r[0] not in (X, Z)]
(V, V_n), (A, A_n), (B, B_n), (Y, Y_n) = [r[:2] for r in rest[:4]]
print(f"vampire {V_n}; victims {A_n}, {B_n}; known {Y_n}; strangers "
      f"{X_n}, {Z_n}")


def _set_hidden(cid, vampire):
    r = rows("MATCH (c:Character {id: $id}) RETURN "
             "coalesce(c.hidden_traits, [])", {"id": cid})
    hid = [t for t in (list(r[0][0]) if r else []) if t != "Vampire"]
    if vampire:
        hid.append("Vampire")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": cid, "h": hid})


def _ensure_sheet(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.physique", {"id": cid})
    raw = r[0][0] if r else None
    try:
        sheet = json.loads(raw) if raw else {}
    except Exception:
        sheet = {}
    if not isinstance(sheet, dict) or not sheet:
        sheet = {"height": "average"}
    sheet.pop("bite_fail_until", None)
    conn.execute("MATCH (c:Character {id: $id}) SET c.physique = $p",
                 {"id": cid, "p": json.dumps(sheet)})


def _unbar(cid):
    _ensure_sheet(cid)


def _sheet(cid):
    r = rows("MATCH (c:Character {id: $id}) RETURN c.physique", {"id": cid})
    try:
        return json.loads(r[0][0] or "{}") if r else {}
    except Exception:
        return {}


def _unmeet(a, b):
    """No HAS_MET, no KNOWS_NAME either way (two directed deletes — Kuzu
    refuses an undirected DELETE)."""
    for rel in ("HAS_MET", "KNOWS_NAME"):
        for x, y in ((a, b), (b, a)):
            conn.execute(f"MATCH (p:Character {{id: $x}})-[r:{rel}]->"
                         f"(q:Character {{id: $y}}) DELETE r",
                         {"x": x, "y": y})


def _met(a, b):
    return bool(rows("MATCH (p:Character {id: $a})-[r:HAS_MET]->"
                     "(q:Character {id: $b}) RETURN count(r)",
                     {"a": a, "b": b})[0][0])


def _named(a, b):
    return bool(rows("MATCH (p:Character {id: $a})-[r:KNOWS_NAME]->"
                     "(q:Character {id: $b}) RETURN count(r)",
                     {"a": a, "b": b})[0][0])


def _mem(cid, mid):
    r = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode "
             "{id: $m}) RETURN m.subjective_summary", {"c": cid, "m": mid})
    return r[0][0] if r else None


def _about(mid):
    r = rows("MATCH (m:MemoryNode {id: $m})-[:ABOUT_CHARACTER]->"
             "(a:Character) RETURN a.id", {"m": mid})
    return r[0][0] if r else None


def _temps(cid, now):
    from db import temp_traits_engine as tte
    return {t["trait"] for t in tte.get_active_temp_traits(conn, cid, now)}


for c in (V, A, B, Y, X, Z, pid):
    _ensure_sheet(c)
_set_hidden(V, True)
for c in (V, A, B, Y, X, Z):
    move_engine._write_both(c, ROOM)
LOCS = {c: ROOM for c in (V, A, B, Y, X, Z, pid)}

# --- the dice spy: the real roll, or a band the probe names -------------------
ROLLS = []
_real_roll = ch.roll_challenge
FORCE = [None]


def _spy_roll(conn_, actor, target, ctype, tier, ctx=None):
    ROLLS.append({"ctype": ctype, "tier": tier, "actor": actor.get("id"),
                  "target": (target or {}).get("id")})
    if FORCE[0] is None:
        return _real_roll(conn_, actor, target, ctype, tier, ctx)
    return {"ctype": ctype, "tier": tier, "dc": 50, "roll": 40, "mod": 0,
            "total": 40, "margin": 10, "band": FORCE[0],
            "directive": ch.build_directive(ctype, FORCE[0], False),
            "breakdown": []}


ch.roll_challenge = _spy_roll

# ===========================================================================
# R1 / R2 — attempt_bite: one roll, bands -> effects
# ===========================================================================
print("\n--- R1/R2: every route rolls; the bands decide ---")
T = NOW + 10
for kind, tier in (("drain", "average"), ("turn", "hard"),
                   ("kill", "hard")):
    ROLLS.clear()
    FORCE[0] = "partial_failure"
    _unbar(V)
    ca.attempt_bite(conn, V, B, kind, ROOM, T, [], locations=LOCS,
                    victim_asleep=False)
    check(f"R1 attempt_bite rolls the bite at the stake's tier ({kind})",
          len(ROLLS) == 1 and ROLLS[0]["ctype"] == "bite"
          and ROLLS[0]["tier"] == tier and ROLLS[0]["actor"] == V,
          str(ROLLS))
    T += 1

_unbar(V)
FORCE[0] = "success"
ev = []
r = ca.attempt_bite(conn, V, A, "drain", ROOM, T, ev, locations=LOCS,
                    victim_asleep=False)
check("R2a success: the chosen kind lands (drain), through bite()",
      r["ok"] and r["kind"] == "drain" and r["band"] == "success"
      and "Wounded" in _temps(A, T) and "Drained" in _temps(A, T), str(r))
check("R2a' ...and no cooldown on a landed bite",
      vamp.bite_barred_hours(conn, V, T) == 0)
T += 5
FORCE[0] = "partial_success"
r = ca.attempt_bite(conn, V, B, "turn", ROOM, T, [], locations=LOCS,
                    victim_asleep=False)
check("R2b partial success: a drain only, whatever was meant",
      r["ok"] and r["kind"] == "drain"
      and not vamp.is_vampire_cid(conn, B), str(r))
T += 5
FORCE[0] = "partial_failure"
r = ca.attempt_bite(conn, V, Y, "drain", ROOM, T, [], locations=LOCS,
                    victim_asleep=False)
_m = _mem(Y, f"mem_bite_{Y}_{T}")
check("R2c partial failure: nothing bitten (no wound, no drain)",
      not r["ok"] and r["rolled"] and r["band"] == "partial_failure"
      and "Wounded" not in _temps(Y, T) and "Drained" not in _temps(Y, T),
      str(r))
check("R2d ...the victim remembers the attempt (BITE_MISSED_MEMORY)",
      bool(_m) and pt.BITE_MISSED_MEMORY.split("{actor}")[1] in _m, str(_m))
check("R2e ...retired 24h cooldown stays 0 and failed bite escalates to fight",
      vamp.bite_barred_hours(conn, V, T) == 0
      and r.get("escalate_fight") is True and r.get("crime_kind") == "bite",
      str(r))

# the full failure, on the REAL dice (d100 pinned low): the sting lands
_unbar(V)
T += 5
_real_d100 = ch.d100
ch.d100 = lambda key: 1
FORCE[0] = None


def _op(a, b):
    r = rows("MATCH (p:Character {id: $a})-[e:OPINION_OF]->(q:Character "
             "{id: $b}) RETURN e.score", {"a": a, "b": b})
    return r[0][0] if r else 0


_op0 = _op(B, V)
r = ca.attempt_bite(conn, V, B, "kill", ROOM, T, [], locations=LOCS,
                    victim_asleep=False)
ch.d100 = _real_d100
_m = _mem(B, f"mem_bite_{B}_{T}")
check("R2f full failure on the real dice: nothing bitten",
      not r["ok"] and r["band"] == "full_failure"
      and r["roll"] and r["roll"]["roll"] == 1, str(r))
check("R2g ...BITE_FAILED_MEMORY on the victim",
      bool(_m) and pt.BITE_FAILED_MEMORY.split("{actor}")[1] in _m, str(_m))
check("R2h ...the sting (violence's own): the victim thinks less of them",
      (_op(B, V) or 0) < (_op0 or 0), f"{_op0} -> {_op(B, V)}")
check("R2i a full-failure bite escalates to fight without 24h lockout",
      vamp.bite_barred_hours(conn, V, T) == 0
      and r.get("escalate_fight") is True)
check("R2j bite_fail_until is a body key a twin never copies",
      "bite_fail_until" in physique.VAMPIRE_BODY_KEYS)

# ===========================================================================
# R3 — the sleeper with nobody awake: automatic, and the menu's only case
# ===========================================================================
print("\n--- R3: the unwatched sleeper ---")
_unbar(V)
T += 5
_real_mv = ch._mod_violence
try:
    ch._mod_violence = lambda *a, **k: (
        0, [{"name": "asleep, nobody awake", "mod": 0}], True)
    check("R3a bite_is_automatic: an unwatched sleeper",
          ca.bite_is_automatic(conn, V, A, ROOM, T, locations=LOCS))
    _set_hidden(Z, True)
    check("R3b ...never a sleeping vampire",
          not ca.bite_is_automatic(conn, V, Z, ROOM, T, locations=LOCS))
    _set_hidden(Z, False)
    ROLLS.clear()
    r = ca.attempt_bite(conn, V, A, "drain", ROOM, T, [], locations=LOCS,
                        victim_asleep=True)
    check("R3c attempt_bite: automatic success, no d100 on the wire",
          r["ok"] and r["auto"] and r["roll"] is None
          and r["band"] == "success", str(r))
finally:
    ch._mod_violence = _real_mv

# the room menu: the lord a vampire; awake -> need_parley, nothing bitten
_set_hidden(pid, True)
_unbar(pid)
_auto_real = ca.bite_is_automatic
ROLLS.clear()
ca.bite_is_automatic = lambda *a, **k: False
res = main.post_bite(main.BiteRequest(target_id=X, kind="drain"))
check("R3d the menu at an awake soul: need_parley, no dice, no bite",
      not res.get("ok") and res.get("need_parley") and not ROLLS, str(res))
ca.bite_is_automatic = lambda *a, **k: True
FORCE[0] = "success"
_bitten_before = "Wounded" in _temps(X, de.now_abs(conn))
res = main.post_bite(main.BiteRequest(target_id=X, kind="drain"))
check("R3e the menu at an unwatched sleeper: rolled (automatic), bitten, "
      "a narration line to show (BITE_FEED_BITER)",
      res.get("ok") and len(ROLLS) == 1 and res.get("narration")
      and res["narration"].startswith(
          ca.BITE_FEED_BITER["drain"].split("{name}")[0])
      and res["narration"] not in (res.get("events") or []), str(res))
ca.bite_is_automatic = _auto_real

# ===========================================================================
# R4 — retired 24h cooldown: no arbitrary lockout; misses escalate to fight
# ===========================================================================
print("\n--- R4: retired cooldown / fight escalation ---")
NOWR = de.now_abs(conn)
_unbar(pid)
FORCE[0] = "full_failure"
ca.bite_missed(conn, pid, A, "full_failure", NOWR)
check("R4a retired cooldown stays 0 after a failed bite by the lord",
      ca.bite_barred_hours(conn, pid, NOWR) == 0)
ROLLS.clear()
r = ca.attempt_bite(conn, pid, A, "drain", ROOM, NOWR, [], locations=LOCS,
                    victim_asleep=False)
check("R4b attempt_bite still rolls and flags escalate_fight on miss",
      not r["ok"] and not r["barred"] and r["hours"] == 0 and len(ROLLS) == 1
      and r.get("escalate_fight") is True and r.get("crime_kind") == "bite",
      str(r))
res = main.post_bite(main.BiteRequest(target_id=A, kind="drain"))
check("R4c the room menu is never locked by a 24h cooldown",
      not res.get("ok") and not res.get("barred_hours"), str(res))
player, npcs = main.fetch_characters(conn)
PLAYER_V = dict(player, hidden_traits=list(player.get("hidden_traits") or [])
                + ["Vampire"])
tgt = next((n for n in npcs if n["id"] == A), {"id": A, "name": A_n})
ROLLS.clear()
_v_r4d = []
d_b, r_b = pt._run_challenge(
    main, conn, None, PLAYER_V, tgt, "line", trade_side_effects=True,
    tag="probe", sess=types.SimpleNamespace(members={A}, challenge_rolls={}),
    attempt={"ctype": "bite", "stake": "drain"}, player=PLAYER_V,
    violence_out=_v_r4d)
check("R4d the parley's Bite chip rolls and flags escalate_fight on failure",
      r_b is not None and len(ROLLS) == 1
      and bool(_v_r4d and _v_r4d[0].get("escalate_fight")), str(_v_r4d))
check("R4e the room payload's hours stays 0",
      main._player_bite_barred_hours(player) == 0)
check("R4f bite_barred_hours stays 0 at any time",
      ca.bite_barred_hours(conn, pid, NOWR + 1440) == 0
      and vamp.bite_barred_hours(conn, pid, NOWR + 1439) == 0)
_unbar(pid)

# willing bites never roll, never read the bar
ca.bite_missed(conn, V, A, "partial_failure", NOWR)
ROLLS.clear()
r = ca.bite(conn, V, B, "drain", ROOM, NOWR + 1, [], locations=LOCS,
            willing=True)
import inspect  # noqa: E402
from db import handshake as hs  # noqa: E402
check("R4g a willing bite: no dice, and the bar does not stop it",
      r.get("ok") and not ROLLS)
check("R4h the consensual settle calls bite(willing=True), never "
      "attempt_bite", "attempt_bite" not in inspect.getsource(hs)
      and "willing=True" in inspect.getsource(hs))
_unbar(V)

# ===========================================================================
# R5 — the idle feed rolls; the scene only with the lord present
# ===========================================================================
print("\n--- R5: the idle feed and its scene ---")
SCENES = []
_real_open = npc_scene.open_scene


def _spy_open(conn_, fort_, a, b, room, now_min, **kw):
    SCENES.append({"a": a["cid"], "b": b["cid"], "room": room, **kw})
    return True


npc_scene.open_scene = _spy_open
_real_live = npc_scene.live
npc_scene.live = lambda: None
ROSTER = [{"cid": c, "name": n, "traits": set(), "age": 30,
           "is_placeholder": False, "role_key": None}
          for c, n in ((V, V_n), (A, A_n), (B, B_n), (Y, Y_n))]
ROSTER[0]["traits"] = {"Vampire"}
_patches = {"_roster_hint": lambda conn_, f: ROSTER,
            "_thirst_of": lambda conn_, cid, now_min: 5,
            "_parley_members": lambda: set(),
            "_pick_prey": lambda *a, **k: dict(PREY[0])}
_saved = {k: getattr(ie, k) for k in _patches}
for k, f in _patches.items():
    setattr(ie, k, f)
PREY = [None]
SEARCHES = []
FIGHTS = []
_real_search = ie._begin_search
ie._begin_search = lambda *a, **k: SEARCHES.append(a[4]) or "seek:begin"
import fight_api as _fa_vr  # noqa: E402
_real_ambush = _fa_vr.start_ambush_fight
_fa_vr.start_ambush_fight = lambda *a, **k: FIGHTS.append((a, k)) or {"ok": True}
try:
    def feed(prey, locs, band, now):
        PREY[0] = prey
        FORCE[0] = band
        SCENES.clear()
        ROLLS.clear()
        FIGHTS.clear()
        _unbar(V)
        return ie._execute_feed(conn, fort_id, {"cid": V, "name": V_n},
                                {"intent": "feed", "target": None,
                                 "feed_kind": None}, None, locs, pid, [],
                                now)

    tA = de.now_abs(conn) + 60
    L_here = {V: ROOM, A: ROOM, pid: ROOM}
    L_away = {V: ROOM, A: ROOM, pid: ROOM2}
    ap = feed({"cid": A, "name": A_n, "in_reach": True, "room": ROOM,
               "asleep": False}, L_away, "success", tA)
    check("R5a the idle feed rolls (the bite's dice)",
          len(ROLLS) == 1 and ROLLS[0]["ctype"] == "bite"
          and ap.startswith("feed:"), f"{ap} {ROLLS}")
    check("R5b the lord away: silent (no scene)", not SCENES, str(SCENES))
    ap = feed({"cid": A, "name": A_n, "in_reach": True, "room": ROOM,
               "asleep": False}, L_here, "full_failure", tA + 5)
    check("R5c a failed feed: escalates to `feed_fight`, no retired 24h lock",
          ap == "feed_fight:full_failure" and len(FIGHTS) == 1
          and ca.bite_barred_hours(conn, V, tA + 5) == 0, f"{ap} fights={len(FIGHTS)}")
    check("R5d the lord in the room: a short scene, the outcome its premise",
          len(SCENES) == 1 and SCENES[0]["a"] == V and SCENES[0]["b"] == A
          and SCENES[0]["premise"][V]
          == ie.BITE_SCENE_PREMISE["biter"]["full_failure"]
          and SCENES[0]["premise"][A]
          == ie.BITE_SCENE_PREMISE["victim"]["full_failure"]
          and SCENES[0]["no_meet"] is True
          and SCENES[0]["max_turns"] == ie.BITE_SCENE_TURNS, str(SCENES))
    ap = feed({"cid": A, "name": A_n, "in_reach": True, "room": ROOM,
               "asleep": True}, L_here, "success", tA + 10)
    check("R5e a sleeper who slept through it: no scene", not SCENES,
          str(SCENES))
    ap = feed({"cid": A, "name": A_n, "in_reach": True, "room": ROOM,
               "asleep": True}, L_here, "partial_failure", tA + 15)
    check("R5f ...but a failed bite woke them: the scene", len(SCENES) == 1,
          str(SCENES))
    ap = feed({"cid": pid, "name": "the lord", "in_reach": True,
               "room": ROOM, "asleep": False, "is_player": True},
              L_here, "success", tA + 20)
    check("R5g the lord as prey: never headless (the approach), no dice",
          not ROLLS and SEARCHES and not SCENES, f"{ap} {ROLLS}")
    # without retired 24h cooldown, a subsequent feed can still attempt
    FORCE[0] = "success"
    PREY[0] = {"cid": A, "name": A_n, "in_reach": True, "room": ROOM,
               "asleep": False}
    ca.bite_missed(conn, V, A, "full_failure", tA + 30)
    ROLLS.clear()
    ap = ie._execute_feed(conn, fort_id, {"cid": V, "name": V_n},
                          {"intent": "feed", "target": None,
                           "feed_kind": None}, None, L_here, pid, [],
                          tA + 31)
    check("R5h without retired cooldown, feed rolls normally",
          ap.startswith("feed:") and len(ROLLS) == 1, ap)
finally:
    for k, f in _saved.items():
        setattr(ie, k, f)
    ie._begin_search = _real_search
    _fa_vr.start_ambush_fight = _real_ambush
    npc_scene.open_scene = _real_open
    npc_scene.live = _real_live
    _unbar(V)

# ===========================================================================
# I1 / I2 — a bite's talk: no meeting, the unseen biter masked
# ===========================================================================
print("\n--- I1/I2: no meeting, no name ---")
_unmeet(pid, X)
_unmeet(pid, Z)
nk.unmask()
acq.lift_meeting_bars()
player, npcs = main.fetch_characters(conn)
main._bite_parley_mark(player, {"target": X, "unseen": False})
main.ensure_has_met(conn, pid, X)         # every door comes through here
check("I1a a bite-opened talk mints NO HAS_MET (either way)",
      not _met(pid, X) and not _met(X, pid))
check("I1b ...nor KNOWS_NAME", not _named(X, pid) and not _named(pid, X))
check("I2a a stranger victim sees him masked",
      nk.is_masked(X, pid) and not nk.knows_name(conn, X, pid)
      and pid not in (nk.named_set(conn, X) or set()))
_pp = nk.perceived_player(conn, X, player)
check("I2b ...perceived_player: a stranger, his name nowhere",
      not _pp["known"] and pname not in _pp["label"]
      and pname not in _pp["name"], str(_pp))
_view = nk.witness_view_of_turns(conn, X, player,
                                 [(pname, "*bares his teeth*")])
check("I2c ...the transcript the victim reads never names him",
      all(pname not in (s + " " + t) for s, t in _view), str(_view))
nk.ensure_knows_name(conn, X, pid, "spoken", NOW)
check("I2d ...no KNOWS_NAME is written while masked", not _named(X, pid))
FORCE[0] = "full_failure"
_tI = de.now_abs(conn) + 200
ca.bite_missed(conn, pid, X, "full_failure", _tI)
_mx = _mem(X, f"mem_bite_{X}_{_tI}")
check("I2e the victim's memory of the miss: the descriptor, never the name",
      bool(_mx) and pname not in _mx
      and _about(f"mem_bite_{X}_{_tI}") is None, str(_mx))
_unbar(pid)
_tI += 5
ca.bite(conn, pid, X, "drain", ROOM, _tI, [], locations=LOCS,
        victim_asleep=False)
_mx = _mem(X, f"mem_bite_{X}_{_tI}")
check("I2f ...and of a landed bite: nameless too",
      bool(_mx) and pname not in _mx
      and _about(f"mem_bite_{X}_{_tI}") is None, str(_mx))
_d = ch.build_directive("bite", "success", False) \
    + ch.stake_clause("bite", "drain")
check("I2g the outcome directive the victim performs names no one",
      pname not in _d)
# The victim's WHOLE dialogue prompt (the fake model captures it): the lord's
# lines and his presence carry what her eyes know, never his name.
_CANNED = ('{"thought": "t", "acts": [], "speech": "Who are you?", '
           '"beat": "", "feelings": [], "mood": null, "voice": "normal", '
           '"stated_facts": []}')


class _FakeComp:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        msg = types.SimpleNamespace(content=_CANNED, reasoning_content=None)
        return types.SimpleNamespace(
            choices=[types.SimpleNamespace(message=msg)])


_calls = []
_fake = types.SimpleNamespace(chat=types.SimpleNamespace(
    completions=_FakeComp(_calls)))
# Make her one who KNOWS him (face and name — raw edges, the probe's own
# hand, past the bar): the mask alone must keep his name out.
for _x, _y in ((X, pid), (pid, X)):
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                 "CREATE (a)-[:HAS_MET]->(b)", {"a": _x, "b": _y})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
             {"a": X, "b": pid})
player, npcs = main.fetch_characters(conn)
_xn = next((n for n in npcs if n["id"] == X), None)
_prompt = ""
try:
    main.run_dialogue_generation(
        _fake, _xn, [(pname, "*bares his teeth and lunges for the throat*")],
        conn, [player] + npcs)
    _prompt = " ".join(str(m.get("content") or "")
                       for m in (_calls[-1]["messages"] if _calls else []))
except Exception as _px:
    print(f"prompt capture failed: {_px!r}")
# The SCENE block's roof facts (whose home, who sleeps here) name the
# household as a fact of the PLACE, not the soul before her — set aside
# (the orchestrator's call, listed in the report); every other line of the
# prompt — the transcript, who is present, whom she speaks with — must not.
# Likewise the world's OWN record of the victim and the souls beside her (a
# newer, fuller court has her spymaster/physician of the lord: "What the record
# holds of you and them", "Feudal Connection ... in <lord>'s court") names the
# lord as a party to THEIR past and office, whoever stands before her.
_ROOF = ("private home of", "private sleeping chamber", "lives here",
         "What the record holds of you and them", "Feudal Connection:")
_lines = [ln for ln in _prompt.split("\n")
          if not any(k in ln for k in _ROOF)]
# "...in <lord>'s court" is the ROOF again: the title-holder of the household
# the soul serves, a fact of the place, never the man before her.
_leak = [ln for ln in _lines if pname in ln.replace(f"{pname}'s court", "")]
check("I2j the victim's whole prompt never names the lord as the one "
      "before her (transcript, presence)", bool(_prompt) and not _leak,
      " | ".join(_leak)[:400])
# control: the same prompt with the mask lifted DOES carry his name (she
# knows him) — so the check above is a real one.
_saved_masks = dict(nk._MASKS)
nk._MASKS.clear()
_calls.clear()
try:
    main.run_dialogue_generation(
        _fake, _xn, [(pname, "*bares his teeth and lunges for the throat*")],
        conn, [player] + npcs)
    _p2 = " ".join(str(m.get("content") or "")
                   for m in (_calls[-1]["messages"] if _calls else []))
except Exception:
    _p2 = ""
nk._MASKS.update(_saved_masks)
check("I2k (control) unmasked, one who knows him reads his name",
      any(pname in ln for ln in _p2.split("\n")
          if not any(k in ln for k in _ROOF)))
_unmeet(pid, X)
main._clear_parley_state()
check("I1c the bar lifts with the talk (the mask stays for its memories)",
      not acq.meeting_barred(pid, X) and nk.is_masked(X, pid))
nk.unmask("parley")

# the sneak: a victim who KNOWS him, but did not see him
acq.ensure_has_met(conn, pid, Y)
nk.ensure_knows_name(conn, Y, pid, "seeded", 0)
check("I2h a victim who knows him and SAW him identifies him",
      ca.identifies_biter(conn, Y, pid, unseen=False))
main._bite_parley_mark(player, {"target": Y, "unseen": True})
check("I2i ...unseen (sneaking), even one who knows him sees a stranger",
      nk.is_masked(Y, pid) and not nk.perceived_player(conn, Y, player)["known"]
      and not ca.identifies_biter(conn, Y, pid))

# ===========================================================================
# I3 — identity by voice
# ===========================================================================
print("\n--- I3: the voice ---")
got = nk.voice_unmask(conn, pid, "*I rush up behind them and bite their "
                                 "neck*", [Y], NOW)
check("I3a all asterisks says nothing aloud: still masked",
      not got and nk.is_masked(Y, pid))
got = nk.voice_unmask(conn, pid, "", [Y], NOW)
check("I3b a silent send says nothing: still masked",
      not got and nk.is_masked(Y, pid))
got = nk.voice_unmask(conn, pid, "Hello there, my dear *bites from "
                                 "behind*", [Y], NOW)
check("I3c voiced words from a biter she KNOWS: unmasked",
      got == [Y] and not nk.is_masked(Y, pid)
      and nk.perceived_player(conn, Y, player)["known"]
      and ca.identifies_biter(conn, Y, pid))
main._clear_parley_state()
nk.unmask("parley")

_unmeet(pid, Z)
main._bite_parley_mark(player, {"target": Z, "unseen": False})
got = nk.voice_unmask(conn, pid, "Be still now.", [Z], NOW)
check("I3d an UNMET voice stays a stranger's voice",
      not got and nk.is_masked(Z, pid) and not _named(Z, pid))
got = nk.voice_unmask(conn, pid, f"I am {pname}, and you will be still.",
                      [Z], NOW)
check("I3e ...until he says his own name: known, KNOWS_NAME written",
      got == [Z] and not nk.is_masked(Z, pid) and _named(Z, pid)
      and ca.identifies_biter(conn, Z, pid))
check("I3f ...and still no HAS_MET", not _met(pid, Z) and not _met(Z, pid))
main._clear_parley_state()
nk.unmask("parley")

# the watched scene: no meeting, the victim masked in the labels
_unmeet(V, X)
nk.unmask()
opened = npc_scene.open_scene(
    conn, fort_id, {"cid": V, "name": V_n}, {"cid": X, "name": X_n}, ROOM,
    NOW, reason="a bite", locations=LOCS,
    premise={V: ie.BITE_SCENE_PREMISE["biter"]["success"],
             X: ie.BITE_SCENE_PREMISE["victim"]["success"]},
    max_turns=ie.BITE_SCENE_TURNS, no_meet=True, masks=[(X, V)])
sc = npc_scene.live() or {}
try:
    main.ensure_has_met(conn, V, X)
    check("I4a the bite scene opens with its premise and its short budget",
          opened and sc.get("tone_extra", {}).get(X)
          == ie.BITE_SCENE_PREMISE["victim"]["success"]
          and sc.get("max_turns") == ie.BITE_SCENE_TURNS
          and not sc.get("date"), str({k: sc.get(k) for k in
                                       ("tone_extra", "max_turns")}))
    check("I4b ...no HAS_MET between them while it runs",
          not _met(V, X) and not _met(X, V))
    check("I4c ...the victim reads the biter masked (the label map)",
          V_n in ((sc.get("labels") or {}).get(X) or {}))
finally:
    npc_scene.close("probe")
check("I4d the scene's bar lifts at its close", not acq.meeting_barred(V, X))
nk.unmask()

ch.roll_challenge = _real_roll
_set_hidden(pid, False)
_set_hidden(V, False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
