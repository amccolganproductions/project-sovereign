"""
Physician seek probe — a hurt or sick soul goes to the house's physician.

THE LAWS THIS PINS (2026-09-29: physician_engine.treat_patient existed and
nothing called it)
------------------------------------------------------------------------------
  P1  `seek_physician` is a decidable intent: in INTENTS (which silently
      demotes any unlisted intent to brood); no alias steals another
      intent's name. Idle v2 (2026-10-06): it is NOT in the shared static
      prefix any more - it is a per-soul choice, PHYSICIAN_CHOICE_TEXT, that
      rides the end of the user message under FURTHER CHOICES FOR YOU, and
      the static schema only points at that heading.
  P2  OFFERED only to a soul with an active Wounded / Ill / Feverish temp
      trait, when the house has a living Physician who is not itself and is
      in the keep (not on the road). The snapshot carries it; the model's
      user message names the physician (FURTHER CHOICES FOR YOU) only then.
  P3  anyone it is not offered to broods (_decide_llm and _execute).
  P4  the same room: treat_patient ONCE per condition, and once a day — a
      second visit that day is not offered.
  P5  elsewhere: the goto lane walks the patient there and the treatment
      lands on arrival; a physician asleep is a plain "not now".
  P6  the PLAYER is never moved; nor is the physician.
  P7  physician_engine.treat_patient itself runs against the real schema.

treat_patient is STUBBED for P4-P6 (its dice are its own); P7 calls the real
one once.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe physician_seek_probe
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
from db import drama_engine as de          # noqa: E402
from db import idle_engine as ie           # noqa: E402
from db import physician_engine as pe      # noqa: E402
from db import temp_traits_engine as tte   # noqa: E402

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

# --- P1: the gate -------------------------------------------------------------
check("P1 `seek_physician` is a decidable intent (INTENTS)",
      "seek_physician" in ie.INTENTS)
# v2 moved the offer out of the static prefix on purpose (the prefix is
# byte-identical for every soul): the enum no longer lists it, and the
# per-soul text is what offers it.
check("P1b the static prefix never names it - the schema points at the "
      "per-soul choices instead",
      "seek_physician" not in (ie.IDLE_STATIC_RULES + ie.IDLE_STATIC_SCHEMA)
      and "FURTHER CHOICES FOR YOU" in ie.IDLE_STATIC_SCHEMA)
check("P1c the per-soul text offers it, as a menu line naming the physician",
      ie.PHYSICIAN_CHOICE_TEXT.lstrip().startswith("- seek_physician:")
      and "{name}" in ie.PHYSICIAN_CHOICE_TEXT)
check("P1d no alias steals another intent's name",
      all(k not in ie.INTENTS for k in ie._INTENT_ALIASES))

# --- The stage ----------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
souls = [(r[0], r[1]) for r in rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "AND c.name IS NOT NULL RETURN c.id, c.name ORDER BY c.id LIMIT 40")]
assert len(souls) >= 3, "the world needs three souls"
(P, P_n), (D, D_n), (H, H_n) = souls[:3]
print(f"patient {P_n}; physician {D_n}; hale {H_n}")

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
# A room with a door path from ROOM (the walk is real).
ROOM2 = next((r for r in room_ids if r != ROOM
              and ie._first_step(conn, ROOM, r) is not None), None)
check("stage: two joined rooms in the keep", bool(ROOM) and bool(ROOM2),
      f"{ROOM} / {ROOM2}")


def member(cid, name, role_key=None, age=30):
    return {"cid": cid, "name": name, "role_key": role_key, "rank": "low",
            "gender": "", "traits": set(), "is_placeholder": False,
            "age": age, "roles": []}


mP = member(P, P_n)
mD = member(D, D_n, role_key="physician")
mH = member(H, H_n)
ROSTER = [mP, mD, mH]

# --- the patches --------------------------------------------------------------
ASLEEP, PARLEY, RIDERS = set(), set(), set()
ie._is_asleep = lambda m, hour, day_key: m["cid"] in ASLEEP
ie._parley_members = lambda: set(PARLEY)
ie._journey_riders = lambda: set(RIDERS)
ie._roster_hint = lambda conn_, fort_: ROSTER
de.live_overrides = lambda conn_, fort_: {}
TREATS = []
_real_treat = pe.treat_patient


def _fake_treat(conn_, phys, patient, cond, now_min):
    TREATS.append((phys, patient, cond))
    return {"success": True, "roll": 99, "dc": 50, "message": "probe"}


pe.treat_patient = _fake_treat

NOW = de.now_abs(conn)


def _clear_temps(cid):
    for t in ("Wounded", "Ill", "Feverish", "Convalescing"):
        tte.remove_temp_trait(conn, cid, t)


for _c in (P, D, H):
    _clear_temps(_c)
ie._PHYSICIAN_TREATED.clear()

# --- P2: the offer ------------------------------------------------------------
L = {P: ROOM, D: ROOM, H: ROOM, pid: ROOM}
check("P2a a hale soul is not offered it",
      ie._physician_offer(conn, P, ROSTER, L, NOW) is None)
tte.add_temp_trait(conn, P, "Wounded", 3 * 1440, NOW, source="probe")
tte.add_temp_trait(conn, P, "Ill", 3 * 1440, NOW, source="probe")
off = ie._physician_offer(conn, P, ROSTER, L, NOW) or {}
check("P2b a Wounded, Ill soul is offered the house's physician",
      off.get("cid") == D and set(off.get("ailments") or ()) == {"Wounded",
                                                                  "Ill"},
      str(off))
check("P2c ...not with no physician in the house",
      ie._physician_offer(conn, P, [mP, mH], L, NOW) is None)
tte.add_temp_trait(conn, D, "Wounded", 3 * 1440, NOW, source="probe")
check("P2d ...and the physician is never offered himself",
      ie._physician_offer(conn, D, ROSTER, L, NOW) is None)
_clear_temps(D)
RIDERS.add(D)
check("P2e ...nor a physician out on the road",
      ie._physician_offer(conn, P, ROSTER, L, NOW) is None)
RIDERS.clear()
check("P2f ...nor one placed nowhere in the keep",
      ie._physician_offer(conn, P, ROSTER,
                          {P: ROOM, H: ROOM, pid: ROOM}, NOW) is None)

SNAP_P = ie._snapshot_context(conn, fort_id, mP, ROSTER, L, pid, NOW)
SNAP_H = ie._snapshot_context(conn, fort_id, mH, ROSTER, L, pid, NOW)
check("P2g the snapshot carries the offer for the sick, not the hale",
      (SNAP_P.get("physician") or {}).get("cid") == D
      and SNAP_H.get("physician") is None,
      f"{SNAP_P.get('physician')} {SNAP_H.get('physician')}")


# --- P3: the model's choice ---------------------------------------------------
class _Msg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = None


class _Resp:
    def __init__(self, content):
        self.choices = [type("C", (), {"message": _Msg(content)})()]


SENT = []


class _FakeClient:
    def __init__(self, reply):
        outer = self
        self.reply = reply

        class _Comp:
            def create(self, **kw):
                SENT.append(kw.get("messages"))
                return _Resp(json.dumps(outer.reply))

        self.chat = type("Chat", (), {"completions": _Comp()})()


def _user_text(msgs):
    """The user message of the last decide call (idle v2: headed prose)."""
    return msgs[1]["content"]


try:
    SENT.clear()
    d = ie._decide_llm(_FakeClient({"intent": "seek_physician"}),
                       dict(SNAP_P, letter=None))
    check("P3a the sick soul's seek_physician stands, aimed at the physician",
          d["intent"] == "seek_physician"
          and (d.get("target") or {}).get("cid") == D, str(d))
    _ut = _user_text(SENT[-1])
    _offer = ie.PHYSICIAN_CHOICE_TEXT.format(name=D_n)
    check("P3b ...and its message offers the physician by name, under "
          "FURTHER CHOICES FOR YOU",
          _offer in _ut and "FURTHER CHOICES FOR YOU" in _ut
          and _ut.index("FURTHER CHOICES FOR YOU") < _ut.index(_offer),
          _ut[-400:])
    SENT.clear()
    d = ie._decide_llm(_FakeClient({"intent": "seek_physician"}),
                       dict(SNAP_H, letter=None))
    check("P3c a hale soul's seek_physician broods", d["intent"] == "brood",
          str(d.get("intent")))
    _ut = _user_text(SENT[-1])
    check("P3d ...and its message offers no physician",
          "seek_physician" not in _ut
          and ie.PHYSICIAN_CHOICE_TEXT.split("{name}")[0] not in _ut,
          _ut[-400:])
except Exception as exc:
    check("P3 _decide_llm ran", False, repr(exc))

TREATS.clear()
applied = ie._execute(conn, fort_id, SNAP_H,
                      {"intent": "seek_physician", "target": None,
                       "doing": None, "again_min": None}, L, pid, [])
check("P3e a hale soul's seek_physician broods in _execute",
      applied == "brood" and not TREATS, f"{applied} {TREATS}")

# --- P4: the same room, once a day --------------------------------------------
TREATS.clear()
ie._notes.pop(P, None)
L4 = dict(L)
applied = ie._execute(conn, fort_id, SNAP_P,
                      {"intent": "seek_physician",
                       "target": {"cid": D, "name": D_n},
                       "doing": None, "again_min": None}, L4, pid, [])
check("P4a in the same room: treated at once, ONCE per condition",
      applied.startswith("seek_physician:")
      and sorted(c for _d, _p, c in TREATS) == ["Ill", "Wounded"]
      and all(d_ == D and p_ == P for d_, p_, _c in TREATS),
      f"{applied} {TREATS}")
check("P4b the patient never walked", L4[P] == ROOM and not
      (ie._notes.get(P) or {}).get("goto"))
TREATS.clear()
tte.add_temp_trait(conn, P, "Wounded", 3 * 1440, NOW, source="probe")
check("P4c a second visit the same day is not offered",
      ie._physician_offer(conn, P, ROSTER, L, NOW) is None)
applied = ie._execute(conn, fort_id, SNAP_P,
                      {"intent": "seek_physician",
                       "target": {"cid": D, "name": D_n},
                       "doing": None, "again_min": None}, L4, pid, [])
check("P4d ...and a second try that day broods, untreated",
      applied == "brood" and not TREATS, f"{applied} {TREATS}")

# --- P5: elsewhere — the walk, the arrival, "not now" -------------------------
ie._PHYSICIAN_TREATED.clear()
_clear_temps(P)
tte.add_temp_trait(conn, P, "Feverish", 2 * 1440, NOW, source="probe")
ie._notes.pop(P, None)
TREATS.clear()
L5 = {P: ROOM, D: ROOM2, H: ROOM, pid: ROOM}
ASLEEP.clear(); ASLEEP.add(D)
applied = ie._execute(conn, fort_id, SNAP_P,
                      {"intent": "seek_physician",
                       "target": {"cid": D, "name": D_n},
                       "doing": None, "again_min": None}, L5, pid, [])
check("P5a the physician asleep: a plain \"not now\" (no walk, no treat)",
      applied == "brood" and not TREATS
      and not (ie._notes.get(P) or {}).get("goto"), f"{applied} {TREATS}")
ASLEEP.clear()
ie._notes.pop(P, None)
applied = ie._execute(conn, fort_id, SNAP_P,
                      {"intent": "seek_physician",
                       "target": {"cid": D, "name": D_n},
                       "doing": None, "again_min": None}, L5, pid, [])
G = (ie._notes.get(P) or {}).get("goto") or {}
check("P5b elsewhere: the goto lane walks the patient to the physician",
      applied == "seek_physician:walk" and G.get("purpose") == "physician"
      and G.get("dest") == ROOM2 and G.get("physician") == D and not TREATS,
      f"{applied} {G} {TREATS}")
t = NOW
for _i in range(40):
    if not (ie._notes.get(P) or {}).get("goto"):
        break
    t += 1
    ie._advance_gotos(conn, fort_id, L5, ROSTER, pid, [], t)
check("P5c ...she arrives, and is tended on arrival (once)",
      L5[P] == ROOM2 and [c for _d, _p, c in TREATS] == ["Feverish"]
      and not (ie._notes.get(P) or {}).get("goto"),
      f"{L5[P]} {TREATS} {(ie._notes.get(P) or {}).get('goto')}")

# --- P6: nobody else moved ----------------------------------------------------
check("P6a the PLAYER was never moved",
      L[pid] == ROOM and L4[pid] == ROOM and L5[pid] == ROOM)
check("P6b nor the physician", L5[D] == ROOM2 and L4[D] == ROOM)

# --- P7: the real engine on the real schema -----------------------------------
pe.treat_patient = _real_treat
_clear_temps(P)
tte.add_temp_trait(conn, P, "Ill", 2 * 1440, NOW, source="probe")
res = pe.treat_patient(conn, D, P, "Ill", NOW) or {}
check("P7 treat_patient rolls against the real schema",
      "roll" in res and "reason" not in res, str(res))
_clear_temps(P)

# --- P8: P3.4 outdoor physician summon & tend ---------------------------------
import threading                       # noqa: E402
import fight_api                       # noqa: E402
import move_engine                     # noqa: E402
from db import conditions              # noqa: E402
from db import earshot                 # noqa: E402
from db import location_chain          # noqa: E402
from db import order_engine as oe      # noqa: E402
from db import pose_store              # noqa: E402

oe.ensure_schema(conn)
conn.execute(
    "MATCH (c:Character {id: $c}) "
    "SET c.roles = ['Resident', 'Physician'], c.serves_cid = $p, c.home_id = $f",
    {"c": D, "p": pid, "f": fort_id},
)
conn.execute(
    "MATCH (c:Character {id: $c}) SET c.roles = ['Resident', 'Barber-Surgeon']",
    {"c": H},
)
conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 100", {"p": pid})

_towns = [r[0] for r in rows(
    "MATCH (l:LocationNode) WHERE l.type = 'Settlement' RETURN l.id ORDER BY l.id")]
FAR_TOWN = next((t for t in _towns if not location_chain.one_ground(t, fort_id)), None)
if not FAR_TOWN:
    _vils = [r[0] for r in rows(
        "MATCH (l:LocationNode) WHERE l.type = 'Village' RETURN l.id ORDER BY l.id")]
    FAR_TOWN = next((v for v in _vils if not location_chain.one_ground(v, fort_id)), None)
check("P8 setup: a distant town not on the home fort's ground", bool(FAR_TOWN), str(FAR_TOWN))

if FAR_TOWN:
    # Keep every physician serving the lord at the home keep, never in FAR_TOWN.
    for (p_other,) in rows(
        "MATCH (c:Character) WHERE coalesce(c.serves_cid, '') = $p "
        "AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"p": pid},
    ):
        if location_chain.with_each_other(conn, fight_api._char_room(p_other), FAR_TOWN):
            move_engine._write_both(p_other, ROOM2)
    move_engine._write_both(D, ROOM2)
    oe.clear(conn, D)
    ie._notes.pop(D, None)
    move_engine._write_both(pid, FAR_TOWN)
    r_town = fight_api.post_physician_summon(fight_api.PhysicianRequest())
    check("P8a summon from a distant town refuses honestly (no cross-county teleport)",
          r_town.get("ok") is False
          and "no house physician" in (r_town.get("reason") or "")
          and oe.active_order(conn, D, de.now_abs(conn)) is None,
          str(r_town))

# Summon on the bailey: held pump_gate -> busy with NO order; free -> walks out.
# Set phys_id's live room in character_locations (not _write_both to a Room),
# keeping her Kuzu LOCATED_IN -> Structure edge intact as in live play so
# fort_roster(conn, fort_id) keeps finding the same house physician.
move_engine._write_both(pid, fort_id)
phys_id = fight_api._find_house_physician(fort_id, pid) or D
main.character_locations[phys_id] = ROOM2
oe.clear(conn, phys_id)
ie._notes.pop(phys_id, None)
ie._barred_cd.pop(phys_id, None)

_held, _rel = threading.Event(), threading.Event()


def _hold_gate():
    with ie.pump_gate():
        _held.set()
        _rel.wait(timeout=5.0)


_th = threading.Thread(target=_hold_gate, daemon=True)
_th.start()
_held.wait(timeout=5.0)
try:
    r_busy = fight_api.post_physician_summon(fight_api.PhysicianRequest())
finally:
    _rel.set()
    _th.join(timeout=5.0)
check("P8b summon during a held pump_gate replies busy and records NO order",
      r_busy == {"ok": False, "busy": True, "reason": "busy"}
      and oe.active_order(conn, phys_id, de.now_abs(conn)) is None,
      str(r_busy))

r_bailey = fight_api.post_physician_summon(fight_api.PhysicianRequest())
t_step = de.now_abs(conn)
for _i in range(40):
    if main.character_locations.get(phys_id) == fort_id:
        break
    if not (ie._notes.get(phys_id) or {}).get("goto"):
        break
    t_step += 1
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort_id, main.character_locations, [], pid, [], t_step)
check("P8c summon on the bailey orders and walks the house physician out",
      r_bailey.get("ok") is True and r_bailey.get("physician_cid") == phys_id
      and r_bailey.get("room_id") == fort_id
      and main.character_locations.get(phys_id) == fort_id,
      f"r={r_bailey} loc={main.character_locations.get(phys_id)}")

# Summon on bailey, walk into keep, summon again -> order AND walk re-target the new room.
move_engine._write_both(pid, fort_id)
main.character_locations[phys_id] = ROOM2
oe.clear(conn, phys_id)
ie._notes.pop(phys_id, None)
r_s1 = fight_api.post_physician_summon(fight_api.PhysicianRequest())
move_engine._write_both(pid, ROOM)
main.character_locations[phys_id] = ROOM2
r_s2 = fight_api.post_physician_summon(fight_api.PhysicianRequest())
ord2 = oe.active_order(conn, phys_id, de.now_abs(conn))
t_step2 = de.now_abs(conn)
for _i in range(40):
    if main.character_locations.get(phys_id) == ROOM:
        break
    if not (ie._notes.get(phys_id) or {}).get("goto"):
        break
    t_step2 += 1
    ie._pulse_tick["n"] += 1
    ie._advance_gotos(conn, fort_id, main.character_locations, [], pid, [], t_step2)
check("P8d second summon after walking into the keep re-targets her order to the new room",
      r_s1.get("ok") is True and r_s2.get("ok") is True
      and r_s1.get("physician_cid") == phys_id and r_s2.get("physician_cid") == phys_id
      and (ord2 or {}).get("room") == ROOM
      and main.character_locations.get(phys_id) == ROOM,
      f"r1={r_s1} r2={r_s2} ord={ord2} loc={main.character_locations.get(phys_id)}")
oe.clear(conn, phys_id)
ie._notes.pop(phys_id, None)

# Tend on a street: barber 250 m off refused; arm partner tended (across bailey when drawn).
if FAR_TOWN:
    now_s = int(de.now_abs(conn))
    main.active_parley_members.clear()
    move_engine._write_both(pid, FAR_TOWN)
    move_engine._write_both(H, FAR_TOWN)
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]', c.health = 100",
                 {"c": pid})
    conditions.add(conn, pid, "wound", 2, now_s, source="probe", detail="a cut")
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": FAR_TOWN, "x": 0.0, "z": 0.0})
    earshot.note_spots(FAR_TOWN, now_s, [{"id": H, "x": 250.0, "z": 0.0}])
    r_far = fight_api.post_physician_tend(fight_api.PhysicianRequest(physician_cid=H))
    check("P8e tend on a street refuses a barber 250 m off",
          r_far.get("ok") is False, str(r_far))

    emb_pair = None
    for t_id in _towns:
        lk = move_engine.castle_link(t_id)
        if lk and lk.get("town_id") == t_id and lk.get("fort_id") and not lk.get("estate"):
            emb_pair = (t_id, lk["fort_id"])
            break
    s_town, p_node = emb_pair if emb_pair else (FAR_TOWN, FAR_TOWN)
    move_engine._write_both(pid, s_town)
    move_engine._write_both(H, s_town)
    move_engine._write_both(P, p_node)
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = '[]', c.health = 100",
                 {"c": P})
    conditions.add(conn, P, "wound", 2, now_s, source="probe", detail="a cut")
    pose_store.set_pose(conn, pid, {"kind": "stand", "ref": s_town, "x": 0.0, "z": 0.0})
    ie._held_poses[pid] = {"verb": "arm", "partners": [P]}
    try:
        earshot.note_spots(s_town, now_s, [
            {"id": H, "x": 4.0, "z": 0.0},
            {"id": P, "x": 250.0, "z": 0.0, "bailey": p_node != s_town},
        ])
        r_pfar = fight_api.post_physician_tend(
            fight_api.PhysicianRequest(patient_cid=P, physician_cid=H))
        check("P8f1 tend on a street refuses a companion 250 m off",
              r_pfar.get("ok") is False and "not here" in (r_pfar.get("reason") or ""),
              str(r_pfar))
        earshot.note_spots(s_town, now_s, [
            {"id": H, "x": 4.0, "z": 0.0},
            {"id": P, "x": 2.0, "z": 0.0, "bailey": p_node != s_town},
        ])
        r_arm = fight_api.post_physician_tend(
            fight_api.PhysicianRequest(patient_cid=P, physician_cid=H))
        check("P8f2 tend on a street tends an arm partner at hand (across bailey if drawn)",
              r_arm.get("ok") is True and r_arm.get("patient_cid") == P
              and r_arm.get("physician_cid") == H,
              str(r_arm))
    finally:
        ie._held_poses.pop(pid, None)
        earshot.clear()
        pose_store.clear_pose(conn, pid)
        _clear_temps(pid)
        _clear_temps(P)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
