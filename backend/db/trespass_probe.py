"""
The trespass probe (doors epic WP3) — deterministic, world-copy, no LLM.

Pins the user's decision of 2026-09-28: a door refused on PRIVACY alone (a
private room with its owner inside) may be walked through anyway — "Go in
anyway", or "Slip in" while sneaking — and whoever has eyes on it may see:

  * a privacy refusal raises MoveBarred kind 'privacy', and the 423 body
    says can_trespass;
  * trespass=True walks the player in; a bar and an iron lock still refuse;
  * walking in OPENLY on an awake occupant is seen — the caught machinery
    (catch_sneaker kind 'trespass') mints its event and the witness memory;
  * SNEAKING into a room whose only occupant sleeps is not seen;
  * catch_sneaker(kind='trespass') does not raise;
  * the deed engine's prose lane ("I slip into the solar") no longer moves
    the player through a refused door (since 2026-10-06 the lane itself - the
    lord's free-text solo deed box - is gone; section 5 pins that);
  * the gaoler's round lets out a soul locked in a gaol with no warrant, at
    the first daytime pass, and leaves a sentenced prisoner in — an escort
    into the room beyond, the lock left turned (doors review 2026-09-28).

Runs on a COPY of the world (never the live file), through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe trespass_probe
"""
import json
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import tick_engine  # noqa: E402
import deed_engine  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import door_locks as dl  # noqa: E402
from db import door_state as ds  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import eyeshot  # noqa: E402
from db import probe_fixtures  # noqa: E402
from db import sneak_state as sn  # noqa: E402
from db.household_generator import role_key_of  # noqa: E402

conn = main.conn
LOCS = main.character_locations


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob_of(b):
    if isinstance(b, str):
        try:
            b = json.loads(b)
        except ValueError:
            b = {}
    return b if isinstance(b, dict) else {}


def now():
    return de.now_abs(conn)


def set_time(minute):
    conn.execute("MATCH (g:GameState) SET g.current_time = $t",
                 {"t": int(minute)})


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        for f in FAILED:
            print(f"  FAILED: {f}")
        sys.exit(1)
    sys.exit(0)


_p = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
          "RETURN c.id, c.name ORDER BY c.id")[0]
pid, pname = _p[0], _p[1]


def put(cid, rid):
    if cid == pid:
        move_engine._write_both(pid, rid)
    else:
        LOCS[cid] = rid


# ---------------------------------------------------------------------------
# Every keep's rooms.
# ---------------------------------------------------------------------------
from db import fresh_fixtures  # noqa: E402
fresh_fixtures.materialize_fort_with_role(conn, 'gaol', limit=4)  # a fresh world's keeps are shells
FORTS = {}              # fort -> {rid: {name, role, z, owners, privacy}}


def load_forts():
    FORTS.clear()
    for f_id, r_id, r_name, r_z, r_blob in rows(
            "MATCH (f:LocationNode)-[:CONTAINS]->(s:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE f.type = 'Fortification' AND s.type = 'Structure' "
            "AND r.type = 'Room' "
            "RETURN f.id, r.id, r.name, r.z_level, r.blob ORDER BY f.id, r.id"):
        b = blob_of(r_blob)
        FORTS.setdefault(f_id, {})[r_id] = {
            "name": r_name, "role": b.get("room_role") or "", "z": r_z or 0,
            "owners": [c for c in (b.get("owner_cids") or []) if c],
            "privacy": int(b.get("privacy") or 0)}
    dl.forget_keys()


load_forts()


def nbrs(rid):
    return (dl._geo(conn, rid) or {"nbrs": {}})["nbrs"]


# A private room (privacy 3, owned, the lord not among its owners) with a
# plain neighbouring room on the same floor: that door is refused on manners
# alone while an owner is inside.
def find_fixture():
    FORT = PRIV = NEXT = OWNER = None
    for f_id in sorted(FORTS):
        rooms = FORTS[f_id]
        for rid in sorted(rooms):
            info = rooms[rid]
            if info["privacy"] < 3 or not info["owners"] or pid in info["owners"]:
                continue
            cands = [o for o, n in sorted(nbrs(rid).items())
                     if n["room"] and not n["locked"] and o in rooms
                     and rooms[o]["z"] == info["z"]
                     and rooms[o]["role"] not in ("gaol", "stairs")
                     and not rooms[o]["owners"]]
            # HARNESS: only a REAL soul keeps a memory of the catch (sneak_state
            # skips a placeholder witness), so the owner is the first owner who
            # is not a placeholder: a world's lesser keeps house placeholders.
            real = [c for c in info["owners"] if not rows(
                "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_placeholder, "
                "false) RETURN c.id", {"c": c})]
            # PREMISE: the sleeper is a STRANGER to the player's bed. The night
            # bar spares a lover / concubine / spouse (door_locks paramour rule),
            # and since the runner's first boot materializes the player's own
            # fort, his wife's chamber is the first private room found - rightly
            # open to him. Pick an owner who is no partner of his.
            real = [c for c in real if not rows(
                "MATCH (a:Character {id: $a})-[:IS_LOVER|CONCUBINE_OF|MARRIED_TO]"
                "-(b:Character {id: $b}) RETURN a.id LIMIT 1", {"a": pid, "b": c})]
            # trespass_noticed asks the room's owners first, in cid order, so the
            # pinned owner is the lowest-cid one: with two owners at home, the
            # list-order first could be the SECOND to be asked (the witness is
            # then the other owner and the probe's premise silently breaks).
            real.sort()
            if cands and real:
                FORT, PRIV, NEXT, OWNER = f_id, rid, cands[0], real[0]
                break
        if FORT:
            break
    return FORT, PRIV, NEXT, OWNER


FORT, PRIV, NEXT, OWNER = find_fixture()
# A fresh world builds only the player's keep (and the first with a gaol), and
# its private chambers are the player's own household's, all barred from this
# premise (wife / concubine / the player's own). Build the other keeps, in id
# order, until some lord's household gives a stranger a private room.
if not FORT:
    _all = [r[0] for r in rows("MATCH (f:LocationNode) WHERE f.type = "
                               "'Fortification' RETURN f.id ORDER BY f.id")]
    for _fid in _all[:40]:
        if fresh_fixtures.materialize_fort(conn, _fid):
            load_forts()
            FORT, PRIV, NEXT, OWNER = find_fixture()
            if FORT:
                break
check("the world holds a private room with a plain room beside it",
      FORT is not None)
if FORT is None:
    finish()
ROOMS = FORTS[FORT]
PRIV_NAME = ROOMS[PRIV]["name"] or "the room"
print(f"   private room {PRIV_NAME} ({PRIV}), owner {OWNER}, "
      f"neighbour {ROOMS[NEXT]['name']} ({NEXT})")


def empty_room(rid, into, keep=()):
    for c, r in list(LOCS.items()):
        if r == rid and c != pid and c not in keep:
            LOCS[c] = into


# The owner is PINNED in the private room by a story override (a sickbed) —
# otherwise the schedule pass each walk runs would walk them to their rota
# post, and the room would be empty by the time anyone rolled to notice.
_gd = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
PIN_EV = "ev_probe_trespass_pin"


def pin(cid, room, fort):
    probe_fixtures.ensure_node(conn, "EventNode", PIN_EV)  # not MERGE: Kuzu Law #10
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.type = 'probe'",
                 {"id": PIN_EV})
    for col, val in (("fort_id", fort), ("created_date", _gd),
                     ("state", "occurred"), ("template_key", "probe"),
                     ("subject_id", ""), ("target_id", ""),
                     ("abs_minute", now()), ("duration_min", 0),
                     ("room_id", ""), ("room_name", ""), ("juiciness", 0),
                     ("rumor_t0", 0), ("is_public", False),
                     ("detail", json.dumps({"sick": {
                         "cid": cid, "room": room,
                         "until": now() + 7 * 1440}}))):
        try:
            conn.execute(f"MATCH (e:EventNode {{id: $id}}) SET e.{col} = $v",
                         {"id": PIN_EV, "v": val})
        except Exception as exc:
            print(f"   (event column {col} not set: {exc})")


def unpin():
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e",
                 {"id": PIN_EV})


def travel(room_id, trespass=False):
    """(status, body): 200 and the route's response, or the HTTP error."""
    try:
        return 200, main.travel_to_room(
            main.TravelRequest(room_id=room_id, trespass=trespass))
    except HTTPException as ex:
        return ex.status_code, ex.detail


def tres_events(minute=None):
    q = ("MATCH (e:EventNode) WHERE e.id STARTS WITH 'evw_tres_' "
         "AND e.subject_id = $p RETURN e.id, e.abs_minute ORDER BY e.id")
    return [r for r in rows(q, {"p": pid})
            if minute is None or r[1] == minute]


sn.clear_sneaking(conn, pid)
ds.clear(conn, NEXT, PRIV)
pin(OWNER, PRIV, FORT)

# ============================ 1. the refusal ================================
print("\n1. a privacy refusal says so, and says it may be walked through")
set_time(14 * 60)
put(pid, NEXT)
empty_room(PRIV, NEXT)
put(OWNER, PRIV)
ok, _n, _k, kind = dl.door_verdict(conn, {"id": pid}, PRIV, now(),
                                   locations=LOCS, from_room=NEXT)
check("(precondition) the owner inside makes it a privacy refusal",
      not ok and kind == dl.PRIVACY, f"ok={ok} kind={kind}")

raised = None
try:
    move_engine.move_player(PRIV)
except move_engine.MoveBarred as bar:
    raised = bar
check("move_player raises MoveBarred kind 'privacy'",
      raised is not None and raised.kind == "privacy"
      and raised.can_trespass and raised.can_knock,
      str(raised and raised.__dict__))
code, body = travel(PRIV)
check("the 423 body carries kind 'privacy' and can_trespass",
      code == 423 and isinstance(body, dict) and body.get("kind") == "privacy"
      and body.get("can_trespass") is True and body.get("room_id") == PRIV,
      f"{code} {body}")
check("...and the refused walk moved nobody", LOCS.get(pid) == NEXT)

# The path check says the same about a door further along.
TWO = next((m for m, n in sorted(nbrs(NEXT).items())
            if n["room"] and m != PRIV and m in ROOMS
            and move_engine.room_path(m, PRIV) == [NEXT, PRIV]
            and dl.door_verdict(conn, {"id": pid}, NEXT, now(),
                                locations=LOCS, from_room=m)[0]), None)
if TWO:
    put(pid, TWO)
    pc = main.check_room_path(PRIV)
    b = pc.get("blocked") or {}
    check("path_check's blocked carries kind and can_trespass",
          b.get("kind") == "privacy" and b.get("can_trespass") is True, str(pc))
    pc2 = main.check_room_path(PRIV, trespass=True)
    check("...and ?trespass=true clears a privacy refusal on the way",
          pc2.get("blocked") is None and pc2.get("stop_at") == PRIV, str(pc2))
    put(pid, NEXT)
else:
    print("   (no two-door approach to the private room — path_check skipped)")

# ======================= 2. going in openly is seen =========================
print("\n2. walking in openly on an awake owner is seen")
watch = eyeshot.who_sees(conn, PRIV, pid, LOCS, now(), include_player=False)
check("(precondition) the owner is awake at 14:00",
      any(w["cid"] == OWNER for w in watch), str(watch))
before = tres_events()
code, body = travel(PRIV, trespass=True)
check("trespass=True walks the player in",
      code == 200 and body.get("room_id") == PRIV and LOCS.get(pid) == PRIV,
      f"{code} {body if code != 200 else body.get('room_id')}")
tr = (body or {}).get("trespass") if code == 200 else None
check("the response says he was seen, by the owner",
      bool(tr) and tr.get("seen") is True and tr.get("observer") == OWNER,
      str(tr))
after = tres_events()
check("a caught event (evw_tres_*) was minted", len(after) == len(before) + 1,
      f"{len(before)} -> {len(after)}")
if tr and tr.get("event_id"):
    tmpl = rows("MATCH (e:EventNode {id: $id}) RETURN e.template_key, "
                "e.detail", {"id": tr["event_id"]})
    check("...on the caught_sneaking template, typed 'trespass' (a crime "
          "when pressed - C4 reversed the 2026-09-28 rule)",
          bool(tmpl) and tmpl[0][0] == "caught_sneaking"
          and json.loads(tmpl[0][1] or "{}").get("flags", {})
          .get("crime_kind") == "trespass", str(tmpl))
    mem = rows("MATCH (c:Character {id: $c})-[:HAS_MEMORY]->"
               "(m:MemoryNode {id: $m}) RETURN m.subjective_summary",
               {"c": OWNER, "m": f"mem_{tr['event_id']}_{OWNER}"})
    check("the owner remembers it", bool(mem), str(mem))
    case = rows("MATCH (e:EventNode) WHERE e.type = 'justice' "
                "AND e.detail CONTAINS $ev RETURN e.id",
                {"ev": tr["event_id"]})
    check("no justice case was opened (none until the deed is pressed)",
          not case, str(case))
check("the caught line rides the walk's events",
      code == 200 and any("unbidden" in (e or "")
                          for e in body.get("events") or []),
      str(body.get("events") if code == 200 else body))
rec = sn.pop_pending_challenge()
check("the witness reaction is queued for /api/room, kind 'trespass'",
      bool(rec) and rec.get("kind") == "trespass"
      and rec.get("observer") == OWNER, str(rec))

# catch_sneaker's new kind never raises (the KeyError the entry prevents).
_err = None
try:
    _obs = sn.roster_for_rooms(conn, LOCS, {PRIV})
    _obs = next((m for m in _obs if m["cid"] == OWNER), None) \
        or {"cid": OWNER, "name": "someone", "role_key": None}
    sn.catch_sneaker(conn, FORT, pid, pname, _obs, PRIV, now() + 7, [],
                     kind="trespass")
    sn.pop_pending_challenge()
except Exception as exc:
    _err = exc
check("catch_sneaker(kind='trespass') does not raise", _err is None,
      repr(_err))

# ================== 3. slipping in on a sleeper is not seen ==================
print("\n3. sneaking into a room whose only occupant sleeps")
asleep_at = None
for h in (2, 3, 1, 4, 23, 0):
    set_time(h * 60 + 10)
    put(pid, NEXT)
    empty_room(PRIV, NEXT, keep=(OWNER,))
    put(OWNER, PRIV)
    if not eyeshot.who_sees(conn, PRIV, pid, LOCS, now(),
                            include_player=False):
        asleep_at = h
        break
check("(precondition) there is an hour the owner sleeps in the room",
      asleep_at is not None)
if asleep_at is not None:
    # NIGHT BEFORE PRIVACY (orchestrator, 2026-09-28): a chamber whose owner
    # sleeps inside at night is BARRED, not merely private — so there is no
    # slipping into it. This section used to walk the player in here; the
    # door law now refuses it, and the trespass chip cannot open a bar.
    ok, _n, _k, kind = dl.door_verdict(conn, {"id": pid}, PRIV, now(),
                                       locations=LOCS, from_room=NEXT)
    check(f"at {asleep_at:02d}:10 a sleeper's chamber is night-barred",
          not ok and kind == dl.NIGHT_BAR, f"ok={ok} kind={kind}")
    sn.dev_set(conn, pid, "on", now())
    before = tres_events()
    code, body = travel(PRIV, trespass=True)
    check("...and slipping in is refused (423, night_bar, no trespass)",
          code == 423 and LOCS.get(pid) == NEXT
          and (body or {}).get("kind") == "night_bar"
          and not (body or {}).get("can_trespass"), f"{code} {body}")
    check("...no caught event minted", tres_events() == before)
    sn.pop_pending_challenge()
    sn.clear_sneaking(conn, pid)

# ======================= 4. wood and iron still refuse =======================
print("\n4. a bar and a lock are not trespassable")
set_time(14 * 60)
put(pid, NEXT)
empty_room(PRIV, NEXT, keep=(OWNER,))
put(OWNER, PRIV)
ds.set_state(conn, NEXT, PRIV, "bolted", OWNER, PRIV, now())
ok, _n, _k, kind = dl.door_verdict(conn, {"id": pid}, PRIV, now(),
                                   locations=LOCS, from_room=NEXT)
check("(precondition) a bolt thrown from within reads kind 'bar'",
      not ok and kind == dl.BAR, f"ok={ok} kind={kind}")
raised = None
try:
    move_engine.move_player(PRIV, trespass=True)
except move_engine.MoveBarred as bar:
    raised = bar
check("a bar refuses even with trespass=True",
      raised is not None and raised.kind == "bar"
      and not raised.can_trespass and LOCS.get(pid) == NEXT,
      str(raised and raised.__dict__))
code, body = travel(PRIV, trespass=True)
check("...and its 423 says can_trespass False",
      code == 423 and body.get("kind") == "bar"
      and body.get("can_trespass") is False, f"{code} {body}")
ds.clear(conn, NEXT, PRIV)

# An iron lock the lord holds no key to. A one-keep world makes him the
# key-holder of every lock there is (the seat's lord carries its keys), so
# for this one check he is stripped of them — the question is only what
# move_player does with a LOCK refusal under trespass=True.
LOCK_FROM = LOCK_TO = None
for f_id in sorted(FORTS):
    for rid in sorted(FORTS[f_id]):
        for o, n in sorted(nbrs(rid).items()):
            if n["room"] and n["locked"] and o in FORTS[f_id] \
                    and dl.lock_engaged(conn, rid, o):
                LOCK_FROM, LOCK_TO = rid, o
                break
        if LOCK_FROM:
            break
    if LOCK_FROM:
        break
check("the world holds a turned iron lock", LOCK_FROM is not None)
_orig_holds_key = dl.holds_key
dl.holds_key = (lambda c, cid, a, b:
                False if cid == pid else _orig_holds_key(c, cid, a, b))
if LOCK_FROM:
    put(pid, LOCK_FROM)
    ok, _n, _k, kind = dl.door_verdict(conn, {"id": pid}, LOCK_TO, now(),
                                       locations=LOCS, from_room=LOCK_FROM)
    check("(precondition) it refuses with kind 'lock'",
          not ok and kind == dl.LOCK, f"ok={ok} kind={kind}")
    raised = None
    try:
        move_engine.move_player(LOCK_TO, trespass=True)
    except move_engine.MoveBarred as bar:
        raised = bar
    check("an iron lock refuses even with trespass=True",
          raised is not None and raised.kind == "lock"
          and not raised.can_trespass and LOCS.get(pid) == LOCK_FROM,
          str(raised and raised.__dict__))
    put(pid, NEXT)
dl.holds_key = _orig_holds_key

# ===================== 5. the prose door lane is retired =====================
print("\n5. a typed deed moves nobody through a refused door")
check("the passage helpers are gone from deed_engine",
      not any(hasattr(deed_engine, n) for n in
              ("_execute_passage", "_match_passage", "_adjacent_passages")))
# RETIRED 2026-10-06 (user decision): this section used to drive
# deed_engine.resolve_deed("I slip into the <room>") eight times and assert that
# even a winning roll moved nobody through the refused door. The lord's
# free-text solo deed box that made the call is gone altogether - no typed deed
# is resolved, so none can move him through a door; the removal itself is pinned
# by deed_probe ("retired: deed_engine carries no free-text deed lane").
check("a typed deed cannot be resolved at all (resolve_deed is gone)",
      not hasattr(deed_engine, "resolve_deed"))
unpin()

# ========================= 6. the gaoler's round =============================
print("\n6. the gaoler's round")
GFORT = GAOL = GUARD = None
for f_id in sorted(FORTS):
    for rid in sorted(FORTS[f_id]):
        if FORTS[f_id][rid]["role"] != "gaol":
            continue
        # HARNESS: the gaol passage of a cell-block keep has a locked door to
        # every CELL as well as the gate to the guard room, and the escort
        # (dl.let_out) leads the freed to the room beyond the GATE; so the
        # door asked about is the one that is not a cell's.
        g = next((o for o, n in sorted(nbrs(rid).items())
                  if n["room"] and n["locked"]
                  and FORTS[f_id].get(o, {}).get("role") not in ("cell", "gaol")),
                 None)
        if g:
            GFORT, GAOL, GUARD = f_id, rid, g
            break
    if GFORT:
        break
check("the world holds a gaol behind an iron lock", GFORT is not None)
if GFORT is None:
    finish()
try:
    conn.execute("ALTER TABLE Character ADD gaoled_until_day INT64 DEFAULT 0")
except Exception:
    pass
residents = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode)"
    "<-[:CONTAINS]-(f:LocationNode {id: $f}) "
    "RETURN c.id, c.name, c.roles ORDER BY c.id", {"f": GFORT})
plain = []
_holds = de.live_overrides(conn, GFORT)
for cid, nm, roles in residents:
    if cid == pid or cid in _holds:
        continue
    rk = role_key_of(list(roles or []))
    if rk in dl.KEY_OFFICES or dl._is_key_office(roles):
        continue
    if dl.holds_key(conn, cid, GUARD, GAOL):
        continue
    plain.append((cid, nm))
check("the household has two plain souls with no key", len(plain) >= 2,
      str(len(plain)))
if len(plain) < 2:
    finish()
(S, S_NAME), (S2, S2_NAME) = plain[0], plain[1]
DAY = "1066-01-05"
TODAY = now() // 1440


def set_sentence(cid, until_day):
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = $d",
                 {"id": cid, "d": int(until_day)})


def relock():
    ds.set_lock(conn, GUARD, GAOL, False, pid, now())


def round_at(hour):
    tick_engine._castle_pass(GFORT, hour, DAY, LOCS, set(), [],
                             random.Random(7))


set_sentence(S, 0)
set_sentence(S2, 0)
relock()
put(S, GAOL)
put(S2, GUARD)
check("(precondition) the warrantless soul is shut in",
      dl.shut_in(conn, S, GAOL, now(), LOCS))

tick_engine._GAOL_ROUND_DAY.pop(GFORT, None)
round_at(2)
check("the round is not walked at night",
      dl.lock_engaged(conn, GAOL, GUARD) and LOCS.get(S) == GAOL)
round_at(10)
check("at the first daytime pass: let out — escorted, the lock left turned",
      dl.lock_engaged(conn, GAOL, GUARD) and LOCS.get(S) != GAOL,
      str(LOCS.get(S)))
check("...and she keeps her rota again, out of the cell",
      LOCS.get(S) != GAOL, str(LOCS.get(S)))
# The escort itself, without the pass's schedule moving her on: through the
# locked door into the room beyond, the key turned behind her.
relock()
put(S, GAOL)
_to = dl.let_out(conn, S, now(), LOCS, by="gaoler")
check("the gaoler's escort walks her into the room beyond",
      _to == GUARD and LOCS.get(S) == GUARD, f"to={_to}")
check("...and the gaol lock is still turned for the next prisoner",
      dl.lock_engaged(conn, GAOL, GUARD))
check("the round is walked once a day",
      tick_engine._GAOL_ROUND_DAY.get(GFORT) == TODAY)

# A sentenced prisoner stays.
relock()
put(S, GUARD)
put(S2, GAOL)
set_sentence(S2, TODAY + 5)
tick_engine._GAOL_ROUND_DAY.pop(GFORT, None)
round_at(10)
check("a sentenced prisoner is left in (the lock still turned)",
      dl.lock_engaged(conn, GAOL, GUARD) and LOCS.get(S2) == GAOL,
      str(LOCS.get(S2)))

# ...and a warrantless cellmate is escorted out while he stays in: letting
# one out is an escort, not an unlock (doors review 2026-09-28).
put(S, GAOL)
tick_engine._GAOL_ROUND_DAY.pop(GFORT, None)
round_at(10)
check("a warrantless cellmate is let out; the sentenced prisoner stays in",
      dl.lock_engaged(conn, GAOL, GUARD) and LOCS.get(S2) == GAOL
      and LOCS.get(S) != GAOL,
      f"S={LOCS.get(S)} S2={LOCS.get(S2)}")

# A lapsed sentence is no warrant.
set_sentence(S2, TODAY - 1)
put(S, GUARD)
tick_engine._GAOL_ROUND_DAY.pop(GFORT, None)
round_at(10)
check("a lapsed sentence holds nobody: let out (the lock left turned)",
      LOCS.get(S2) != GAOL and dl.lock_engaged(conn, GAOL, GUARD),
      str(LOCS.get(S2)))
set_sentence(S2, 0)
relock()

finish()
