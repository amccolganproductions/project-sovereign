"""
Vampire feed probe — the NPC vampire's `feed` lane and the player's bite door.

THE LAWS THIS PINS (plans/vampires.md V3, V6, R7, R12)
------------------------------------------------------
  F1  `feed` is a decidable intent: in INTENTS (which silently demotes any
      unlisted intent to brood), in the schema's enum and the rules' menu,
      and no alias steals another intent's name.
  F2  `_feed_kind`: drain by default; kill only for a cruel nature under the
      kill line; turn only when explicitly asked.
  F3  the prey picker SEES a sleeper (`_seekable` hides them), prefers her to
      the awake, skips a soul in a parley, another vampire and a child; a lone
      awake soul is prey, two awake are witnesses; a reckless (Lunatic)
      vampire takes anyone; by night a sleeper elsewhere is stalked, by day
      not.
  F4  the forced lane forces `feed` at or below THIRST_FORCE with a REAL target
      (resolved before _execute) and the bite goes through crime_actions.bite.
  F5  the lord is NEVER bitten headless: alone with a thirsting vampire, the
      forced lane becomes the seek-the-lord approach; a decided `feed` at the
      lord becomes seek_person in _decide_llm and in _execute.
  F6  a mortal never gets `feed`: no forced feed, and a mortal's `feed`
      decision broods (in _decide_llm and in _execute).
  F7  /api/crime/bite refuses a non-vampire player (403) and a bad kind
      (400); a vampire player's bite reaches crime_actions.bite as the biter;
      the room payload's player carries `is_vampire` for him alone.

crime_actions.bite is STUBBED here (builder C's resolution has its own
probe): this probe pins who is bitten, by whom and how, not what it does.
V9: every bite ROLLS first (crime_actions.attempt_bite); the dice are the
probe's to say here (challenge.roll_challenge stubbed to ROLL_BAND — the
bands have their own probe, vampire_roll_probe), and /api/crime/bite now
bites only an unwatched sleeper — anyone awake answers `need_parley`.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe vampire_feed_probe
"""
import datetime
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
import move_engine     # noqa: E402
from fastapi import HTTPException          # noqa: E402
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import crime_actions               # noqa: E402
from db import needs                       # noqa: E402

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

# --- F1: the gate ------------------------------------------------------------
check("F1 `feed` is a decidable intent (INTENTS)", "feed" in ie.INTENTS)
# Idle v2 (2026-10-06) moved `feed` out of the shared static prefix on purpose
# (byte-identical for every soul; a mortal never needs to read it): the schema
# no longer lists it and the per-soul FEED_CHOICE_TEXT is what offers it, to
# a vampire's user message alone (F1f below pins that end of it).
check("F1b the static prefix never offers it - the schema points at the "
      "per-soul choices instead",
      "- feed:" not in ie.IDLE_STATIC_RULES
      and "feed_kind" not in (ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA)
      and "FURTHER CHOICES FOR YOU" in ie.IDLE_STATIC_SCHEMA)
check("F1c the per-soul text offers it as a menu line, and names the "
      "feed_kind key it adds",
      ie.FEED_CHOICE_TEXT.lstrip().startswith("- feed:")
      and '"feed_kind"' in ie.FEED_CHOICE_TEXT
      and all(k in ie.FEED_CHOICE_TEXT for k in ie.FEED_KINDS))
check("F1d its aliases land on it",
      ie.normalize_intent("bite") == "feed"
      and ie.normalize_intent("drink_blood") == "feed")
check("F1e no alias steals another intent's name",
      all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))

# --- F2: the kind table (Predators & Shadows natural feeding) ----------------
_LOVE_REL = {"trust": 75, "opinion": 75, "esteem_eff": 30}
KT = [
    ((set(), 50, None), None, "drain"),
    ((set(), 5, None), None, "kill"),                        # ravenous (< 10)
    (({"Callous"}, 5, None), None, "kill"),                  # ravenous (< 10)
    (({"Wrathful"}, 9, None), None, "kill"),                 # ravenous (< 10)
    (({"Sadistic"}, 40, None), None, "kill"),                # cruel/sadistic
    (({"Cruel"}, 40, None), None, "kill"),                   # cruel/sadistic
    ((set(), 40, None), {"opinion": -30}, "kill"),           # hated prey
    ((set(), 40, None), {"rival": True}, "kill"),            # rival prey
    (({"Compassionate"}, 50, "kill"), None, "drain"),        # calm non-cruel never kills
    ((set(), 50, "turn"), None, "drain"),                    # lacks regard for turning
    ((set(), 50, "turn"), _LOVE_REL, "turn"),                # meets natural turning gate
    (({"Lunatic"}, 50, "turn"), _LOVE_REL, "drain"),         # Lunatic cannot turn
    (({"Sadistic"}, 5, "drain"), None, "drain"),             # explicit drain honoured
    ((set(), 50, "ask_drink"), None, "ask_drink"),           # explicit ask_drink
]
for (args, rel, want) in KT:
    got = ie._feed_kind(*args, target_rel=rel)
    check(f"F2 _feed_kind{args} rel={rel} -> {want}", got == want, f"got {got}")

# --- The stage ---------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
from db import noble_travel  # noqa: E402
from db import order_engine as _oe_fp  # noqa: E402
from db import physique as _phys_fp  # noqa: E402
from db import placeholder_generator as _pg_fp  # noqa: E402
from db import vampire_balance as _vb_fp  # noqa: E402
fort_id = noble_travel._fort_of(pid)
_now_fp = de.now_abs(conn)
_today_rows_fp = rows("MATCH (g:GameState) RETURN g.current_date")
_today_fp = (_today_rows_fp[0][0] if _today_rows_fp and _today_rows_fp[0][0]
             else datetime.date(1066, 9, 15))
_raw_souls_fp = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL AND NOT 'Vampire' IN coalesce(c.hidden_traits, []) "
    "RETURN c.id, c.name, c.dob ORDER BY c.id LIMIT 200")
# HARNESS (northwatchmoor, 2026-10-27 / 2026-10-29): the forced lane stands off
# any soul who carries a standing order or drama override, and _pick_prey's G3
# guard (vampire_balance.unfit_prey) skips anyone at 0 < health < PREY_MIN_HEALTH
# (50) or carrying a fresh bite mark, while F7's post_bite checks adult DB dob.
_unfit_fp = _vb_fp.unfit_prey(conn, [r[0] for r in _raw_souls_fp], _now_fp)
_overrides_fp = de.live_overrides(conn, fort_id) if fort_id else {}
souls = []
for _cid, _nm, _dob in _raw_souls_fp:
    if _dob is None:
        continue
    _age_fp = (_today_fp.year - _dob.year
               - ((_today_fp.month, _today_fp.day) < (_dob.month, _dob.day)))
    if _age_fp < ie.ADULT_AGE:
        continue
    if _cid in _unfit_fp or _cid in _overrides_fp:
        continue
    if _oe_fp.active_order(conn, _cid, _now_fp):
        continue
    if ie._bite_barred(conn, _cid, _now_fp):
        continue
    if _vb_fp.lying_low(conn, _cid, fort_id, _now_fp):
        continue
    souls.append((_cid, _nm))
    if len(souls) >= 40:
        break
while len(souls) < 7:
    _idx_fp = len(souls)
    _fcid = f"ch_probe_vfeed_{_idx_fp}"
    _fnm = f"Probe FeedSoul{_idx_fp}"
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _fcid}):
        _pg_fp.insert_placeholder_char(
            conn, _fcid, _fnm, datetime.date(_today_fp.year - 30, 5, 10),
            "Female", is_noble=False, roles=["Resident"], health=80,
            religion_id=_phys_fp.SECULAR)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false, c.health = 80",
            {"id": _fcid})
    souls.append((_fcid, _fnm))
(V, V_n), (S, S_n), (A, A_n), (B, B_n), (P, P_n), (W, W_n), (K, K_n) = souls[:7]
print(f"vampire {V_n}; sleeper {S_n}; awake {A_n}, {B_n}; parley {P_n}; "
      f"other vampire {W_n}; child {K_n}")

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
check("stage: the lord stands in a room, with a second room beside it",
      bool(ROOM) and bool(ROOM2), f"{ROOM} / {ROOM2}")


def member(cid, name, traits=(), age=30):
    return {"cid": cid, "name": name, "role_key": None, "rank": "low",
            "gender": "", "traits": set(traits), "is_placeholder": False,
            "age": age, "roles": []}


mV = member(V, V_n, {"Vampire"})
ROSTER = [mV, member(S, S_n), member(A, A_n), member(B, B_n),
          member(P, P_n), member(W, W_n, {"Vampire"}), member(K, K_n, age=8)]

# --- the patches: sleep, parley and roster are the probe's to say -------------
ASLEEP, PARLEY = set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set()
ie._roster_hint = lambda conn_, fort_: ROSTER
BITES = []


def _fake_bite(conn_, biter, target, kind, room_id, now_min, events_out,
               blocked=None, willing=False, **kw):
    BITES.append({"biter": biter, "target": target, "kind": kind,
                  "room": room_id, "blocked": set(blocked or ()),
                  "asleep": kw.get("victim_asleep")})
    return {"ok": True, "kind": kind, "died": False, "turned": False,
            "witnesses": [], "reason": None}


crime_actions.bite = _fake_bite
# V9: the dice are the probe's to say (a failed roll would bar the vampire
# for a day and starve every later section).
from db import challenge as _ch_fp  # noqa: E402
ROLL_BAND = ["success"]


def _fake_roll(conn_, actor, target, ctype, tier, ctx=None):
    return {"ctype": ctype, "tier": tier, "dc": 50, "roll": 50, "mod": 0,
            "total": 50, "margin": 0, "band": ROLL_BAND[0],
            "directive": "OUTCOME.", "breakdown": []}


_ch_fp.roll_challenge = _fake_roll
SEARCHES = []


def _fake_search(conn_, fort_, cid, name, target, decision, locations, roster,
                 player_id, events_out, now_min, hostile=False, **_kw):
    SEARCHES.append({"cid": cid, "target": dict(target or {})})
    return "seek:begin"


ie._begin_search = _fake_search

NOW = de.now_abs(conn)
DAY0 = NOW - NOW % 1440
NIGHT = DAY0 + 2 * 60      # 02:00 — dark in every season
NOON = DAY0 + 12 * 60


def pick(locs, *, reckless=False, prefer=None, now=NIGHT, stalk=True):
    return ie._pick_prey(conn, V, locs, ROSTER, pid, now,
                         reckless=reckless, prefer=prefer, stalk=stalk)


# --- F3: the picker ----------------------------------------------------------
L = {V: ROOM, S: ROOM, A: ROOM, P: ROOM, pid: ROOM2}
ASLEEP.clear(); ASLEEP.update({S, P}); PARLEY.clear(); PARLEY.add(P)
got = pick(L)
check("F3a the picker SEES a sleeper and takes her before the awake",
      bool(got) and got["cid"] == S and got["in_reach"] and got["asleep"],
      str(got))
check("F3a' `_seekable` is untouched (still hides the asleep)",
      "not _is_asleep(m, hour, day_key)" in open(ie.__file__,
                                                 encoding="utf-8").read())
L = {V: ROOM, P: ROOM, A: ROOM2, pid: ROOM2}
got = pick(L, stalk=False)
check("F3b a sleeper in a parley is never prey", got is None, str(got))
PARLEY.clear()
L = {V: ROOM, W: ROOM, K: ROOM, pid: ROOM2}
ASLEEP.clear(); ASLEEP.update({W, K})
got = pick(L, stalk=False)
check("F3c another vampire and a child are never prey", got is None, str(got))
ASLEEP.clear()
L = {V: ROOM, A: ROOM, pid: ROOM2}
got = pick(L, now=NOON)
check("F3d a LONE awake soul is prey", bool(got) and got["cid"] == A, str(got))
L = {V: ROOM, A: ROOM, B: ROOM, pid: ROOM2}
got = pick(L, now=NOON, stalk=False)
check("F3e two awake souls are witnesses, not prey", got is None, str(got))
got = pick(L, now=NOON, reckless=True)
check("F3f a reckless (Lunatic) vampire takes anyone in reach",
      bool(got) and got["cid"] in (A, B), str(got))
got = pick(L, now=NOON, reckless=True, prefer=B)
check("F3g the soul the model named wins when acceptable",
      bool(got) and got["cid"] == B, str(got))
_door_real = ie._door_allows
ie._door_allows = lambda *a, **k: True
L = {V: ROOM, S: ROOM2, pid: ROOM2}
ASLEEP.clear(); ASLEEP.add(S)
got = pick(L, now=NIGHT)
check("F3h by night a sleeper elsewhere is STALKED (not in reach, her room)",
      bool(got) and got["cid"] == S and not got["in_reach"]
      and got["room"] == ROOM2, str(got))
got = pick(L, now=NOON)
check("F3i by day nobody is stalked", got is None, str(got))
ie._door_allows = _door_real

# --- F4 / F5 / F6: the forced lane -------------------------------------------
THIRST = {V: needs.THIRST_FORCE}
ie._thirst_of = lambda conn_, cid, now_min: THIRST.get(cid)
ie._needs_read = lambda conn_, cid, now_min: {
    "hunger": 90, "energy": 90, "social": 90, "ease": 90, "love": 90,
    "purpose": 90}
ie._notes.pop(V, None)
ie._notes.pop(A, None)


def forced(cid_member, locs):
    ie._notes.pop(cid_member["cid"], None)
    return ie._needs_forced_lane(conn, fort_id, [(1.0, cid_member, "")], locs,
                                 ROSTER, pid, [], NOW)


BITES.clear(); SEARCHES.clear()
ASLEEP.clear(); ASLEEP.add(S); PARLEY.clear()
L = {V: ROOM, S: ROOM, A: ROOM2, pid: ROOM2}
took = forced(mV, L)
check("F4a the forced lane takes a thirsting vampire's turn", took is True)
check("F4b ...as `feed`, with a REAL target, through crime_actions.bite",
      len(BITES) == 1 and BITES[0]["biter"] == V and BITES[0]["target"] == S
      and BITES[0]["room"] == ROOM, str(BITES))
check("F4c ...a drain by default, the sleeper known asleep",
      bool(BITES) and BITES[0]["kind"] == "drain" and BITES[0]["asleep"] is True,
      str(BITES))

BITES.clear()
THIRST[V] = 60
took = forced(mV, L)
check("F4d above the force line: no feed", took is False and not BITES,
      f"{took} {BITES}")
THIRST[V] = needs.THIRST_FORCE

# --- F8: berserk prudence (live run 2026-09-29: a berserk newborn bit the
# lord's sister at breakfast in the full Great Hall). A Lunatic vampire is
# reckless ONLY in the ravenous band; otherwise a sleeper or a lone soul. ---
from db import needs as _needs_f8  # noqa: E402
for (tr, th, want) in (({"Vampire", "Lunatic"}, 20, False),
                       ({"Vampire", "Lunatic"}, 40, False),
                       ({"Vampire", "Lunatic"}, 5, True),
                       ({"Vampire", "Lunatic"}, 0, True),
                       ({"Vampire"}, 0, False)):
    got = ie._feed_reckless(tr, th)
    check(f"F8a _feed_reckless({sorted(tr)}, {th}) -> {want}", got is want,
          f"band {_needs_f8.thirst_band(th)}, got {got}")
mVL = member(V, V_n, {"Vampire", "Lunatic"})
ROSTER[0] = mVL     # _execute_feed re-reads the traits from the roster
BITES.clear(); SEARCHES.clear(); ASLEEP.clear(); PARLEY.clear()
L8 = {V: ROOM, A: ROOM, B: ROOM, pid: ROOM2}
THIRST[V] = needs.THIRST_FORCE
took = forced(mVL, L8)
check("F8b a berserk vampire merely PARCHED takes no throat before eyes",
      not BITES, f"{took} {BITES}")
THIRST[V] = 5
took = forced(mVL, L8)
check("F8c ...RAVENOUS, it takes anyone in reach",
      took is True and len(BITES) == 1 and BITES[0]["target"] in (A, B),
      f"{took} {BITES}")
BITES.clear()
THIRST[V] = needs.THIRST_FORCE
ROSTER[0] = mV

# --- F9: the league (live run 2026-09-29: priority_queue dropped sleepers, so
# a vampire abed 20:00-06:00 never fed; and the thirst added no urgency, so
# the settled one starved 25 -> 0 with no turns). ---
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "MERGE (a)-[r:SPOKE_WITH]->(b)", {"a": V, "b": pid})
conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
             "MERGE (a)-[r:SPOKE_WITH]->(b)", {"a": S, "b": pid})
_pq_roster = [mV, member(S, S_n)]


def _league(now=NIGHT):
    return {m["cid"]: sc for sc, m, _w in
            ie.priority_queue(conn, fort_id, _pq_roster, pid, {}, now)}


ASLEEP.clear(); ASLEEP.update({V, S})
THIRST[V] = needs.THIRST_FORCE
lg = _league()
check("F9a a vampire asleep UNDER the force line keeps its league place",
      V in lg, str(lg))
check("F9b ...a mortal sleeper still has none", S not in lg, str(lg))
THIRST[V] = 60
check("F9c a vampire asleep ABOVE the force line sleeps as anyone does",
      V not in _league(), "")
ASLEEP.clear()
THIRST[V] = 60
s_hi = _league(NOON).get(V)
THIRST[V] = 40
s_mild = _league(NOON).get(V)
THIRST[V] = 20
s_lo = _league(NOON).get(V)
THIRST[V] = 5
s_rav = _league(NOON).get(V)
check("F9d a parched vampire outranks itself sated (THIRST_URGENCY_BUMPS)",
      s_hi is not None and s_lo is not None and s_rav is not None
      and s_rav >= s_lo > s_hi, f"{s_hi} {s_lo} {s_rav}")
check("F9e a mild thirst (thirsting band) earns no priority",
      s_mild == s_hi, f"{s_hi} {s_mild}")
THIRST[V] = needs.THIRST_FORCE

BITES.clear(); SEARCHES.clear(); ASLEEP.clear()
L = {V: ROOM, pid: ROOM, A: ROOM2}
took = forced(mV, L)
check("F5a alone with the lord: the turn is taken",
      took is True, str(took))
check("F5b ...never a bite: the lord is sought (the approach)",
      not BITES and len(SEARCHES) == 1
      and SEARCHES[0]["target"].get("is_player"), f"{BITES} {SEARCHES}")

BITES.clear(); SEARCHES.clear()
ctx_v = {"cid": V, "name": V_n, "player_name": pname}
applied = ie._execute(conn, fort_id, ctx_v,
                      {"intent": "feed", "target": {"cid": pid,
                                                    "name": pname},
                       "doing": None, "again_min": None},
                      {V: ROOM, pid: ROOM}, pid, [])
check("F5c a `feed` decided at the lord becomes seek_person in _execute",
      not BITES and len(SEARCHES) == 1
      and SEARCHES[0]["target"].get("is_player"), f"{applied} {SEARCHES}")


class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                SENT.append(kw.get("messages"))
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


SENT = []


SNAP = ie._snapshot_context(conn, fort_id, mV, ROSTER, {V: ROOM, pid: ROOM},
                             pid, NOW)
check("F6' the snapshot knows a vampire and her thirst",
      SNAP.get("is_vampire") is True and SNAP.get("thirst") == needs.THIRST_FORCE,
      f"{SNAP.get('is_vampire')} {SNAP.get('thirst')}")


def decide(reply, **ctx_over):
    ctx = dict(SNAP)
    ctx["letter"] = None
    ctx["co_present"] = [{"cid": pid, "name": pname, "is_player": True}]
    ctx.update(ctx_over)
    return ie._decide_llm(_FakeClient(reply), ctx)


try:
    d = decide({"intent": "feed", "target": pname}, is_vampire=True)
    check("F5d a `feed` decided at the lord becomes seek_person in "
          "_decide_llm", d["intent"] == "seek_person", str(d.get("intent")))
    d = decide({"intent": "feed", "target": None}, is_vampire=False)
    check("F6a a MORTAL's `feed` decision broods in _decide_llm",
          d["intent"] == "brood", str(d.get("intent")))
    d = decide({"intent": "feed", "target": None, "feed_kind": "turn"},
               is_vampire=True)
    check("F6b a vampire's `feed` stands, and an asked-for turn is carried",
          d["intent"] == "feed" and d.get("feed_kind") == "turn", str(d))
    # F1f - the other end of v2's move: SENT[0] was a vampire's decide call,
    # SENT[1] a mortal's, on the same ctx but for is_vampire.
    _vamp_u, _mort_u = SENT[0][1]["content"], SENT[1][1]["content"]
    check("F1f the user message offers `feed` to a vampire, under FURTHER "
          "CHOICES FOR YOU, and to no mortal",
          ie.FEED_CHOICE_TEXT.strip() in _vamp_u
          and "FURTHER CHOICES FOR YOU" in _vamp_u
          and _vamp_u.index("FURTHER CHOICES FOR YOU")
          < _vamp_u.index(ie.FEED_CHOICE_TEXT.strip())
          and ie.FEED_CHOICE_TEXT.strip()[:40] not in _mort_u
          and "feed_kind" not in _mort_u,
          _mort_u[-300:])
except Exception as exc:
    check("F5d/F6a/F6b _decide_llm ran", False, repr(exc))

BITES.clear()
mA = member(A, A_n)
ASLEEP.clear(); ASLEEP.add(S)
L = {A: ROOM, S: ROOM, pid: ROOM2}
took = forced(mA, L)
check("F6c a mortal is never forced to feed", not BITES, str(BITES))
applied = ie._execute(conn, fort_id, {"cid": A, "name": A_n},
                      {"intent": "feed", "target": {"cid": S, "name": S_n},
                       "doing": None, "again_min": None},
                      L, pid, [])
check("F6d a mortal's `feed` decision broods in _execute",
      not BITES and applied == "brood", f"{applied} {BITES}")

# --- F7: the player's bite door ------------------------------------------------
def _set_player_vampire(on):
    r = rows("MATCH (c:Character {id: $id}) RETURN "
             "coalesce(c.hidden_traits, [])", {"id": pid})
    hid = [t for t in (list(r[0][0]) if r else []) if t != "Vampire"]
    if on:
        hid.append("Vampire")
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": pid, "h": hid})


_set_player_vampire(False)
move_engine._write_both(A, main.character_locations.get(pid))
BITES.clear()
try:
    main.post_bite(main.BiteRequest(target_id=A, kind="drain"))
    check("F7a a mortal player is refused (403)", False, "no exception")
except HTTPException as he:
    check("F7a a mortal player is refused (403)", he.status_code == 403,
          str(he.status_code))
check("F7a' ...and nothing was bitten", not BITES, str(BITES))
try:
    main.post_bite(main.BiteRequest(target_id=A, kind="nibble"))
    check("F7b a bad kind is refused (400)", False, "no exception")
except HTTPException as he:
    check("F7b a bad kind is refused (400)", he.status_code == 400,
          str(he.status_code))
check("F7c the room payload's lord is no vampire",
      main._player_is_vampire(main.fetch_characters(conn)[0]) is False)

_set_player_vampire(True)
check("F7d ...until he is one",
      main._player_is_vampire(main.fetch_characters(conn)[0]) is True)
_auto_real = crime_actions.bite_is_automatic
try:
    # V9: an AWAKE soul is bitten in a parley, never from the menu.
    crime_actions.bite_is_automatic = lambda *a, **k: False
    res = main.post_bite(main.BiteRequest(target_id=A, kind="drain"))
    check("F7e an awake soul: the menu answers need_parley, bites nothing",
          not res.get("ok") and res.get("need_parley") and not BITES,
          f"{res} {BITES}")
    # ...an unwatched sleeper is bitten here, as the biter, rolled.
    crime_actions.bite_is_automatic = lambda *a, **k: True
    res = main.post_bite(main.BiteRequest(target_id=A, kind="drain"))
    check("F7e' a sleeper no parley can open on: the lord's bite reaches "
          "crime_actions.bite as the biter",
          res.get("ok") and len(BITES) == 1 and BITES[0]["biter"] == pid
          and BITES[0]["target"] == A and BITES[0]["kind"] == "drain"
          and res.get("band") == "success",
          f"{res} {BITES}")
except HTTPException as he:
    check("F7e a vampire lord's bite reaches crime_actions.bite", False,
          f"{he.status_code} {he.detail}")
finally:
    crime_actions.bite_is_automatic = _auto_real
BITES.clear()
main.active_parley_members = [A]
res = main.post_bite(main.BiteRequest(target_id=A, kind="kill"))
check("F7f a soul the scene holds is refused from the room menu",
      not res.get("ok") and not BITES, f"{res} {BITES}")
main.active_parley_members = []
_set_player_vampire(False)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
