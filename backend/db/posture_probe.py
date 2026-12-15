"""
Posture probe — the body is a FACT the model is told, not a guess it makes.

Pins db/posture.py (the server mirror of SpotManager's two tables) and the
YOUR BODY RIGHT NOW / BODIES AROUND YOU injection in run_dialogue_generation:
a hall diner's prompt says seated-and-eating, an off-post soul reads as
standing with no meal claim, a mid-scene move_to override wins, and the
/api/room payload carries the same stance the prompt states.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 posture_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import posture  # noqa: E402  — pure, safe before main boots

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# ---------------------------------------------------------------------------
# 1. Pure mapping pins — the mirror must judge exactly as the client does.
# ---------------------------------------------------------------------------
for act, want in [
    ("Dining in the hall", "seat"), ("At supper", "seat"),
    ("Dining after service", "seat"), ("At the servers' supper", "seat"),
    ("Breaking their fast", "seat"), ("An evening cup at the Green Man", "seat"),
    ("At the offices", "seat"),           # prayer/worship/offices sit
    ("On watch", "stand"), ("Keeping the gate", "stand"),
    # Ledgers and letters are WORK now, not standing about (Council epic M2):
    # the `work` phrase — "at the {f}, hands busy with the task" — existed and
    # was unreachable for a clerk at a desk. Holding COURT stays standing: that
    # is a lord on his feet before petitioners, not a man at a board.
    ("At the ledgers", "work"), ("At his letters", "work"),
    ("Holding court", "stand"),
    # A council SITS. It used to fall through to the labour row and stand.
    ("In the council hall", "seat"), ("At the council board", "seat"),
    ("Asleep", "rest"), ("Resting", "rest"),
    ("At the hearth", "warm"),
    ("At the roasting spit", "work"), ("Serving the hall", "work"),
    ("Keeping the wardrobe", "work"), ("At the wash", "work"),
    ("About the streets", None), ("Attending the lady", None), (None, None),
]:
    check(f"stance({act!r}) == {want!r}",
          posture.stance_for_activity(act) == want)

# Furniture order: labour stations before the generic tables (client parity).
check("furniture_kind('Counting Table') == work",
      posture.furniture_kind("Counting Table") == "work")
check("furniture_kind('Long Table') == stand",
      posture.furniture_kind("Long Table") == "stand")
check("furniture_kind('Oak Bench') == seat",
      posture.furniture_kind("Oak Bench") == "seat")
check("furniture_kind('Workbench') == stand (not a pew)",
      posture.furniture_kind("Workbench") == "stand")

# Within a stance the humbler furniture wins the phrase, whatever the
# room's listing order: a steward dines on the bench, not the lord's dais.
check("seat prefers bench over dais/throne",
      posture.furniture_for(
          "seat", ["Dais", "Throne", "Refectory Table", "Bench"]) == "Bench")
# A DAIS IS NOT A SEAT (bug inbox 10-31): it is the platform the throne
# stands on, with no seat surface; seated "on" it, a body was drawn inside
# the throne. (It used to be the humble order's last resort.)
check("a dais is no seat",
      posture.furniture_kind("Dais") != "seat"
      and posture.furniture_for("seat", ["Dais", "Banner"]) is None)
# The THRONE outranks every other seat by its ROW for the proud, never by
# how names sort; and no two different seat words share a row (a shared row
# ties, and a tie fell to the alphabet — "Dais" < "Throne").
from db import pose_book as _pb  # noqa: E402
_proud = lambda n: _pb._pref_rank("seat", n, True)  # noqa: E731
_humble = lambda n: _pb._pref_rank("seat", n, False)  # noqa: E731
check("proud order: throne < chair < pew < bench < stool",
      _proud("Throne") < _proud("Chair") < _proud("Pew")
      < _proud("Bench") < _proud("Stool"))
check("Pews Row matches pew row in both tables and outranks stool for proud",
      _proud("Pews Row") == _proud("Pew")
      and _proud("Chair") < _proud("Pews Row") < _proud("Bench") < _proud("Stool")
      and _humble("Pews Row") == _humble("Pew")
      and _humble("Pews Row") < _humble("Throne")
      and posture.slots_for("Pews Row") == ("a", "b", "c")
      and posture.slots_for("Pew") == ("a", "b", "c"))
for _tbl_name, _tbl in (("PRECEDENCE", posture.FURNITURE_PRECEDENCE),
                        ("PREFERENCE", posture.FURNITURE_PREFERENCE)):
    _words = ["Throne", "Chair", "Bench", "Stool", "Pew", "Dais"]
    _rows = {}
    for _w in _words:
        _r = next((i for i, p in enumerate(_tbl["seat"]) if p.search(_w)),
                  None)
        if _r is not None and posture.furniture_kind(_w) == "seat":
            _rows.setdefault(_r, []).append(_w)
    check(f"{_tbl_name}: no two seat words share a row",
          all(len(v) == 1 for v in _rows.values()))
st = posture.physical_state("Dining in the hall",
                            ["Dais", "Throne", "Refectory Table", "Bench"])
check("dais-first hall still seats the diner on the bench",
      "seated on the bench at the refectory table" in st["phrase"])
check("furniture_kind('Straw Pallet') == rest",
      posture.furniture_kind("Straw Pallet") == "rest")

# Every move_to verb the JSON schema offers maps to a stance.
check("MOVE_STANCES covers the schema verbs",
      set(posture.MOVE_STANCES) == {"seat", "hearth", "window",
                                    "approach", "door"})

# ---------------------------------------------------------------------------
# 2. physical_state composition.
# ---------------------------------------------------------------------------
HALL = ["Long Table", "Bench", "Hearth", "Window"]
st = posture.physical_state("Dining in the hall", HALL)
check("diner: seated on the bench", st["stance"] == "seat"
      and st["furniture"] == "Bench" and "seated on the bench" in st["phrase"])
check("diner: at the long table", st["at_table"] == "Long Table"
      and "at the long table" in st["phrase"])
check("diner: mid-meal, board laid", st["meal"]
      and "midway through a meal" in st["phrase"])

st = posture.physical_state("At their labours", [])
check("bare room degrades to standing, no meal",
      st["stance"] == "stand" and st["phrase"] == "standing"
      and not st["meal"])

st = posture.physical_state("Asleep", ["Straw Pallet"])
check("sleeper lies on the pallet", st["stance"] == "rest"
      and "lying on the straw pallet" in st["phrase"])

st = posture.physical_state("Dining in the hall", HALL, move_override="window")
check("move_to window beats the meal", st["stance"] == "gaze"
      and not st["meal"] and "looking out" in st["phrase"])

st = posture.physical_state("An evening cup at the Green Man",
                            ["Bench", "Long Table"])
check("tavern cup: seated, cup at hand", st["stance"] == "seat"
      and st["drink"] and "a cup at hand" in st["phrase"])

st = posture.state_for_station("Bench")
check("station Bench reads seated", st["stance"] == "seat"
      and "seated on the bench" in st["phrase"])

# ---------------------------------------------------------------------------
# 3. The world: a hall diner's prompt states the body as fact.
# ---------------------------------------------------------------------------
import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
import parley_session  # noqa: E402
from db.schedule_model import resolve_schedule  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _FakeMsg:
    def __init__(self, content):
        self.content = content
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, content):
        self.message = _FakeMsg(content)


class _FakeResp:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


CANNED_TURN = ('{"thought": "…", "action": "*She nods.*", '
               '"speech": "Aye.", "stated_facts": [], '
               '"change_clothing": null, "whisper": false, '
               '"transition_to_passive": false, "leave_room": false, '
               '"approve_join": null, "move_to": "none"}')


class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        return _FakeResp(CANNED_TURN)


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
check("player has a fort", bool(fort_id))

from db import roster as _roster  # noqa: E402
members = _roster.fort_roster(main.conn, fort_id, exclude_player=True)
# SORT, BECAUSE fort_roster's query CARRIES NO `ORDER BY` (db/roster.py). Kuzu
# hands back storage order, which differs per world and shifts whenever WAL
# recovery runs as a copy is opened -- so "the first soul who is dining" was a
# different person run to run, and the tests below silently changed subject.
# Sorting here and not in roster.py on purpose: that query feeds the live game,
# and its ordering is not this probe's to change.
members = sorted(members, key=lambda m: m["id"])

# Materialize the keep FIRST: interiors are LAZY, and without real rooms
# the castle schedule falls back to structure-level labours — nobody would
# ever resolve to "Dining in the hall" on a fresh copy.
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
check("fort has a keep", keep_id is not None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))

# Find a diner by the SAME oracle the body block reads
# (castle_time_activity): role-keyed staff by castle_activity, role-less
# family by family_hour. Sittings are hash-staggered per (soul, day), so
# scan a few in-game days and both meal hours — deterministic for a given
# world, luckless for none. Placeholders count (the hall's diners are
# often the placeholder staff); the winner is promoted to a real soul
# below — this is a throwaway world copy.
import datetime as _dt  # noqa: E402
from db.household_generator import role_key_of as _rko  # noqa: E402
from db import schedule_model as _sm2  # noqa: E402
base_date = rows("MATCH (g:GameState) RETURN g.current_date")[0][0]
diner = None
for day_off in range(8):
    _dk = str(base_date + _dt.timedelta(days=day_off))
    for minute in (600, 1020):
        _hr = minute // 60
        for m in members:
            _key = _rko(m.get("roles") or [])
            if _key:
                _, act = _sm2.castle_activity(_key, m["id"], _dk, _hr)
            else:
                _, act = _sm2.family_hour(_hr)
            if (posture.is_meal(act)
                    and posture.stance_for_activity(act) == "seat"):
                diner = m
                main.conn.execute(
                    "MATCH (g:GameState) SET g.current_date = $d, "
                    "g.current_time = $t",
                    {"d": base_date + _dt.timedelta(days=day_off),
                     "t": minute})
                print(f"[probe] diner: {m['name']} "
                      f"({_key or 'family'}) — {act!r} at {_hr}:00")
                break
        if diner:
            break
    if diner:
        break
check("found a hall diner at a meal hour", diner is not None)

# The body goes in a real hall ROOM under the diner's own home (the
# castle-time oracle only speaks under their own roof). Prefer a
# seat-and-table room so the phrase has a board to name.
hall_id = None
if diner:
    _home_d = _sm2._home_of(main.conn, diner["id"])
    _hid_d = (_home_d.get("id") if isinstance(_home_d, dict) else _home_d)
    cands = rows(
        "MATCH (n:LocationNode {id: $n})-[:CONTAINS*0..2]->"
        "(r:LocationNode) WHERE r.type = 'Room' "
        "MATCH (r)-[:CONTAINS]->(a:LocationNode) "
        "WHERE a.type = 'AssetPoint' RETURN r.id, collect(a.name)",
        {"n": _hid_d})
    for rid, assets in cands:
        names = " | ".join(a or "" for a in assets)
        if (posture.furniture_for("seat", assets)
                and posture.TABLE_RE.search(names)):
            hall_id = rid
            break
    if hall_id is None and cands:
        hall_id = cands[0][0]
check("a hall room stands under the diner's home", hall_id is not None)

if diner:
    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
        {"id": diner["id"]})
    move_engine._write_both(pid, hall_id)
    move_engine._write_both(diner["id"], hall_id)
    player, npcs = main.fetch_characters(main.conn)
    npc = next((n for n in npcs if n["id"] == diner["id"]), None)
    check("diner enriched into the scene", npc is not None)

    if npc:
        fake = _FakeClient()
        main.run_dialogue_generation(fake, npc, [], main.conn,
                                     [player] + npcs)
        msgs = fake.calls[-1]["messages"]
        sysm = next(m["content"] for m in msgs if m["role"] == "system")
        userm = next(m["content"] for m in msgs if m["role"] == "user")

        check("rule 1c on the cached side", "Body Fact ('YOUR BODY RIGHT NOW')" in sysm)
        check("8b demands matching move_to",
              "Prose in 'beat' NEVER moves" in sysm)  # the deed channel: acts, not prose
        # 2026-12-07 (commit 3cf9c42f, m1-prompt-mask-idle): present-hour schedule/doing moved off
        # the cached system_prompt (keeping KV cache stable across hours and preventing castle-rota
        # leaks) onto the volatile user_prompt under dialogue_dynamic_prompts.DYN_CURRENT_THREAD_HEADER.
        import dialogue_dynamic_prompts as _ddp
        check("schedule line moved off cached system_prompt to volatile user_prompt",
              "Schedule this hour" not in sysm
              and _ddp.DYN_CURRENT_THREAD_HEADER in userm)
        def _own_line(userm):
            """The speaker's own body sentence — co-present BODIES AROUND
            YOU lines may honestly carry other diners' meals."""
            seg = userm.split("YOUR BODY RIGHT NOW — ", 1)[-1]
            return seg.split("BODIES AROUND YOU", 1)[0]

        check("body block present", "YOUR BODY RIGHT NOW" in userm)
        check("diner told they are seated",
              _own_line(userm).startswith("seated"))
        # SCOPE THIS TO HIS OWN BODY LINE, like every sibling below does.
        # It read the WHOLE user message, and "midway through a meal" is also
        # emitted for anyone else in the hall under BODIES AROUND YOU. So when
        # the roster handed us a speaker who was NOT dining but someone beside
        # him was, this passed on another soul's dinner while its neighbour
        # "eat-as-you-talk nudge" (which really is scoped to the speaker) failed.
        # That is the whole of the probe's flakiness: same 58/4 every run, with
        # this test and "off-post diner reads as standing" trading places
        # depending on who came back first.
        check("diner told the meal is real",
              "midway through a meal" in _own_line(userm))
        check("eat-as-you-talk nudge", "A meal is before you" in _own_line(userm))
        check("co-present bodies listed", "BODIES AROUND YOU" in userm)

        # Mid-scene override: the recorded stance beats the schedule.
        main.parley_stances[npc["id"]] = "window"
        fake2 = _FakeClient()
        main.run_dialogue_generation(fake2, npc, [], main.conn,
                                     [player] + npcs)
        userm2 = next(m["content"] for m in fake2.calls[-1]["messages"]
                      if m["role"] == "user")
        check("stance override: at the window, meal gone",
              "looking out" in _own_line(userm2)
              and "midway through a meal" not in _own_line(userm2))
        main.parley_stances.clear()

        # Off-post (the W9 truthful-present gate): the ORACLE anchors most
        # souls' duty to wherever they stand (a family's "home" node, an
        # officer's workroom, follow them), so a genuinely off-post soul is
        # world-luck. The gate BRANCH is what this change added — pin it
        # directly: silence the castle-time oracle (as if away from their
        # own roof) and force at_scheduled_post to say no; the diner's
        # body must degrade to standing with the meal stripped.
        _orig_ap = move_engine.at_scheduled_post
        _orig_ct = main.castle_time_activity
        move_engine.at_scheduled_post = lambda cid, sched: False
        main.castle_time_activity = lambda *a, **k: None
        try:
            fake3 = _FakeClient()
            main.run_dialogue_generation(fake3, npc, [], main.conn,
                                         [player] + npcs)
        finally:
            move_engine.at_scheduled_post = _orig_ap
            main.castle_time_activity = _orig_ct
        userm3 = next(m["content"] for m in fake3.calls[-1]["messages"]
                      if m["role"] == "user")
        _ok3 = (_own_line(userm3).startswith("standing")
                and "midway through a meal" not in _own_line(userm3))
        if not _ok3:
            print("[probe] off-post own-line was: "
                  + repr(_own_line(userm3)[:300]))
        check("off-post diner reads as standing, no meal", _ok3)

        # /api/room carries the same stance the prompt states.
        payload = main.get_room_details()
        entry = next((n for n in payload.get("npcs", [])
                      if n["id"] == npc["id"]), None)
        check("roster diner posture == 'seat'",
              entry is not None and entry.get("posture") == "seat")
        # NOBODY IS SENT 'seat' WITH NOTHING TO SIT ON (bug inbox 10-31):
        # the schedule's word with no seat free is a body pose_book stood
        # up, and a client told "seat" perched him on a bed's foot. Every
        # 'seat' on the roster has a seat station, a lap, or a chosen sit
        # on the floor or on a bed's edge.
        _bad = []
        for _n in payload.get("npcs", []):
            if _n.get("posture") != "seat":
                continue
            _p = _n.get("pose") or {}
            _ok = bool(_p.get("on") or _p.get("ground")
                       or (_p.get("station_id")
                           and (posture.furniture_kind(
                               _p.get("furniture_name")) == "seat"
                               or _p.get("verb") == "sit")))
            if not _ok:
                _bad.append((_n.get("name"), _p.get("station_id"),
                             _p.get("furniture_name"), _p.get("source")))
        if _bad:
            print("[probe] 'seat' with no seat:", _bad[:6])
        check("no roster soul is 'seat' without a seat under them",
              not _bad)

        # ...and a crowded hall: every seat in it taken, the overflow stands.
        # Stage it on the book alone: resolve the hall with more diners than
        # its seats hold, read-only.
        import re
        import act_engine as _ae
        from db import drama_engine
        from db import pose_book as _pbk
        _hall_assets = _ae.affordances_for(main.conn, hall_id)["assets"]
        _cap = sum(posture.capacity(a.get("name")) for a in _hall_assets
                   if posture.furniture_kind(a.get("name")) == "seat")
        _cast = [m["id"] for m in members][: _cap + 3]
        if len(_cast) > _cap:
            _now = drama_engine.now_abs(main.conn)
            _over = _pbk.resolve_room(
                main.conn, hall_id, _cast, _now, assets=_hall_assets,
                activity_of={c: "Dining in the hall" for c in _cast},
                write=False)
            _free = [r for r in _over.values() if not r.get("station_id")]
            check("a crowded hall's overflow is told to STAND, not sit",
                  bool(_free) and all(r.get("kind") == "stand"
                                      for r in _free))
            # A throne in the room: only the ruler may hold it, and no seat
            # is ever a dais.
            check("nobody in the crowded hall is seated on a dais",
                  not any(re.search(r"dais", r.get("furniture_name") or "",
                                    re.I) for r in _over.values()))
        else:
            print(f"[probe] crowded-hall check skipped: {len(_cast)} souls "
                  f"for {_cap} seats")

        # A STAFF diner under their own roof lives on castle time: the
        # body oracle must consult castle_activity (resolve_schedule
        # surfaces only the castle day's outdoor posts), or a servant
        # visibly at her meat would be told she was at her labours.
        from db.household_generator import role_key_of as _rko
        from db import schedule_model as _sm2
        staff, staff_day = None, None
        for day_off in range(8):
            _dk = str(base_date + _dt.timedelta(days=day_off))
            for m in members:
                _key = _rko(m.get("roles") or [])
                _plan = _sm2.CASTLE_DAY.get(_key) if _key else None
                if not _plan or _plan[2] == "@watch" \
                        or _key in _sm2.MEAL_EXEMPT:
                    continue
                if _sm2._meal_sitting(m["id"], _dk, 10) == 0:
                    staff, staff_day = m, day_off
                    break
            if staff:
                break
        check("found a sitting-0 staff soul", staff is not None)
        if staff:
            print(f"[probe] staff diner: {staff['name']} "
                  f"({_rko(staff.get('roles') or [])}, day +{staff_day})")
            main.conn.execute(
                "MATCH (c:Character {id: $id}) "
                "SET c.is_placeholder = false", {"id": staff["id"]})
            main.conn.execute(
                "MATCH (g:GameState) SET g.current_date = $d, "
                "g.current_time = $t",
                {"d": base_date + _dt.timedelta(days=staff_day), "t": 600})
            # The hall must stand under THEIR home, or the castle-time
            # branch rightly declines (they are not under their own roof).
            _home_s = _sm2._home_of(main.conn, staff["id"])
            _hid_s = (_home_s.get("id") if isinstance(_home_s, dict)
                      else _home_s)
            _hall_s = hall_id
            if _hid_s and _hid_s not in move_engine.ancestry(hall_id) \
                    and _hid_s != hall_id:
                _cands_s = rows(
                    "MATCH (n:LocationNode {id: $n})-[:CONTAINS*1..2]->"
                    "(r:LocationNode) WHERE r.type = 'Room' "
                    "RETURN r.id LIMIT 1", {"n": _hid_s})
                _hall_s = _cands_s[0][0] if _cands_s else hall_id
            move_engine._write_both(pid, _hall_s)
            move_engine._write_both(staff["id"], _hall_s)
            print("[probe] staff home:", _hid_s, "hall:", _hall_s,
                  "under-roof:", bool(_hid_s) and (
                      _hid_s == _hall_s
                      or _hid_s in move_engine.ancestry(_hall_s)))
            player4, npcs4 = main.fetch_characters(main.conn)
            npc4 = next((n for n in npcs4 if n["id"] == staff["id"]), None)
            fake4 = _FakeClient()
            main.run_dialogue_generation(fake4, npc4, [], main.conn,
                                         [player4] + npcs4)
            userm4 = next(m["content"] for m in fake4.calls[-1]["messages"]
                          if m["role"] == "user")
            _ok4 = (_own_line(userm4).startswith("seated")
                    and "midway through a meal" in _own_line(userm4))
            if not _ok4:
                print("[probe] staff own-line was: "
                      + repr(_own_line(userm4)[:300]))
            check("staff diner seated at their meat", _ok4)

# ---------------------------------------------------------------------------
# 4. Session plumbing: stances live per conversation and reach the engine.
# ---------------------------------------------------------------------------
sess_npc = parley_session.NpcParley(["a", "b"])
check("NpcParley owns a stance map", sess_npc.stances == {})
sess_pl = parley_session.PlayerParley(main, pid)
main.parley_stances["probe_x"] = "seat"
check("PlayerParley.stances reads main by reference",
      sess_pl.stances.get("probe_x") == "seat")
main.parley_stances.clear()
check("clear empties the shared map", sess_pl.stances == {})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
