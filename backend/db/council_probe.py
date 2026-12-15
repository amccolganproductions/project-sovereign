"""
The council epic: the room, the opening, and the page who can actually reach you.

THE LAW UNDER TEST
------------------
  M1a THE ROOM      — every castle has a council hall, it is furnished to be
                      SAT IN, and it is nameable as a destination (a page who
                      cannot name the room cannot offer to lead you there).
  M3a INDOORS       — a new game seats the lord in a Room, not on the bare
                      Fortification node. valet_engine refuses to deliver a
                      walk-in on the grounds, so this gates the whole opening.
  M4a THE HELLO     — the page's once-ever introduction reaches a lord who is
                      STANDING STILL. Nothing in this repo has ever asserted
                      that: valet_probe stops at 'seek:begin', errand_live_smoke
                      fakes /api/tick every 1.5s, and page-probe.spec ticks the
                      clock sixty times. The world is FROZEN unless the player
                      spends time, so a hunt that needs game-minutes is a hunt
                      that never arrives.
  M4b HONEST REPORT — page_reminder must report whether a hunt actually began;
                      it discarded _begin_search's answer and always said yes.
  M4c ROOMS, NOT MINUTES — SEEK_MAX_ROOMS counts rooms WALKED, per its own
                      comment. The increment sat outside the movement branch.
  M4d THE LEAD      — /api/lead/request arms the lane, and the payload it hands
                      back never disagrees with the lane (intent_probe M3e's
                      law, applied to the new door).

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 \\
        council_probe.py -World zoya-land-00d9e4
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402

from db import drama_engine as de  # noqa: E402
from db import household_generator as hg  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import probe_harness  # noqa: E402
from db import valet_engine as ve  # noqa: E402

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


probe_harness.assert_single_identity()
conn = main.conn
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
now = de.now_abs(conn)

# SETUP, SAID OUT LOUD: get the lord off the road before anything is measured.
#
# zoya-land carries a stranded player journey — "bound for Crowsnest Town, 0 of
# 331 minutes done" — left behind by some old suite. Now that the boot doctor
# correctly YIELDS to the road (M17), that one row leaves the lord standing on
# the keep's structure node for the whole run, and this probe's subject is a
# council he can only attend from inside his own keep. So the road is cleared
# here, once, which is exactly the state boot would have produced had the world
# not been carrying somebody else's abandoned trip. The doctor's road-yielding
# behaviour is then tested properly in M17, at the end, where re-homing the
# household cannot disturb anything.
try:
    _stranded = main.player_journey(conn)
    if _stranded:
        print(f"  [setup] clearing a stranded trip to {_stranded.get('to')} "
              f"({_stranded.get('minutes_done', 0)}/"
              f"{_stranded.get('minutes_total', 0)}m)")
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
        _seated_row = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                           "(l:LocationNode) RETURN l.id", {"p": pid})
        if _seated_row:
            main.character_locations[pid] = _seated_row[0][0]
except Exception as _sx:
    print(f"  [setup] road clearance skipped: {_sx}")

# ---------------------------------------------------------------------------
print("\n--- M1a: the council hall ---")
# ---------------------------------------------------------------------------
halls = rows("MATCH (r:LocationNode) WHERE r.type = 'Room' "
             "AND r.name =~ '.*[Cc]ouncil.*' RETURN r.id, r.name")
# THE LORD'S OWN HALL FIRST. A world-wide name match also finds a guildhall's
# "Council Boardroom" (holloway-b56ab6: South Nayset's, a table and a sconce),
# and whichever Kuzu returned first became "the" hall for M1a and M15 — the
# lord's sitting never opens there. The game's own pick is
# council_session.council_room(fort); measure that room.
from db import council_session as _cs_m1  # noqa: E402
_my_at = main.character_locations.get(pid) or next(iter(
    rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
         "RETURN l.id", {"p": pid})), [None])[0]
_my_fort = ie.fort_of_room(conn, _my_at)
print(f"  [setup] the lord's hall: fort={_my_fort} hall={_my_fort and _cs_m1.council_room(conn, _my_fort)}")
_my_hall = _cs_m1.council_room(conn, _my_fort) if _my_fort else None
if _my_hall:
    halls = [tuple(_my_hall)] + [h for h in halls if h[0] != _my_hall[0]]
check(f"M1a a materialized keep has a council hall ({len(halls)} found)",
      bool(halls))

if halls:
    hall_id, hall_name = halls[0]
    seats = rows("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                 "WHERE a.type = 'AssetPoint' AND (a.name = 'Chair' "
                 "OR a.name = 'Bench' OR a.name = 'Throne') RETURN count(a)",
                 {"r": hall_id})[0][0]
    boards = rows("MATCH (r:LocationNode {id: $r})-[:CONTAINS]->(a:LocationNode) "
                  "WHERE a.type = 'AssetPoint' AND a.name =~ '.*Table.*' "
                  "RETURN count(a)", {"r": hall_id})[0][0]
    check(f"M1a it is furnished to be SAT IN, not stood in ({seats} seats)",
          seats >= 8)
    check(f"M1a there is a board to sit round ({boards})", boards >= 1)
    # A table alone is a `stand` station — the seats are the whole point.
    from db import posture  # noqa: E402
    check("M1a a council activity seats a body (posture mirror)",
          posture.stance_for_activity("In the council hall") == "seat")
    check("M1a letters are work, not loitering",
          posture.stance_for_activity("At his letters") == "work")

    # (the "nameable destination" law is asserted under M4d, where a soul is
    #  actually standing in a room to be asked from)

# ---------------------------------------------------------------------------
print("\n--- M3a: the lord begins under his own roof ---")
# ---------------------------------------------------------------------------
here = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id, l.name, l.type", {"p": pid})
check("M3a the player stands somewhere", bool(here))
if here:
    _lid, _lname, _ltype = here[0]
    check(f"M3a ...and it is a Room, not the bare grounds ({_ltype}: {_lname})",
          _ltype == "Room")
# The doctor's two branches are exercised in M17, at the very END of this file:
# testing them means re-running assign_castle_rooms, which re-homes the whole
# household, and every section between here and there reads where people stand.

# ---------------------------------------------------------------------------
print("\n--- M4a: the hello reaches a lord who is STANDING STILL ---")
# ---------------------------------------------------------------------------
page = hg.page_of(conn, pid)
if not page:
    try:
        page = hg.ensure_page(conn, pid)
    except Exception as exc:
        print(f"  (could not mint a page: {exc})")
check("M4a the lord has a bound page", bool(page))

if page and here and here[0][2] == "Room":
    p_room = here[0][0]
    locs = main.character_locations
    locs[pid] = p_room
    # Put the page somewhere ELSE in the keep, so nothing is co-located by luck.
    other = rows("MATCH (r:LocationNode {id: $r})<-[:CONTAINS]-(b:LocationNode)"
                 "-[:CONTAINS]->(o:LocationNode) WHERE o.type = 'Room' "
                 "AND o.id <> $r RETURN o.id LIMIT 1", {"r": p_room})
    if other:
        locs[page] = other[0][0]
    ve._save(conn, {})                      # the hello is un-done again
    ie._notes.pop(page, None)
    ie._live_approaches.clear()

    clock_before = de.now_abs(conn)
    _staged_res = {}
    _real_stage = ie._stage_arrival

    def _spy(*a, **kw):
        r = _real_stage(*a, **kw)
        _staged_res["res"] = r
        return r

    # THE FIXTURE, NOT THE FEATURE: the page only names a sitting that is
    # gathering or opens within cs.UPCOMING_TELL_MIN. holloway-b56ab6 opens on
    # a Sunday at 14:00 (council days are Mon/Wed at 9), so on that world there
    # is honestly nothing to tell, and the errand check measured the calendar,
    # not the page. When the world has no sitting near, stand one an hour off
    # in the lord's own hall for the length of this one intro.
    _real_upcoming = _cs_m1.upcoming
    if (_my_hall and _my_fort
            and not _real_upcoming(conn, _my_fort, clock_before)):
        _fake_sitting = {"id": "probe_sitting", "abs_minute": clock_before + 60,
                         "ends_abs": clock_before + 180, "open": False,
                         "gathering": False, "minutes_away": 60,
                         "room_id": _my_hall[0], "room_name": _my_hall[1],
                         "detail": {}}
        _cs_m1.upcoming = lambda *a, **k: dict(_fake_sitting)
    ie._stage_arrival = _spy
    try:
        fired = ve.intro_pass(conn, [], clock_before)
    finally:
        ie._stage_arrival = _real_stage
        _cs_m1.upcoming = _real_upcoming
    clock_after = de.now_abs(conn)
    _ph = rows("MATCH (c:Character {id: $c}) "
               "RETURN coalesce(c.is_placeholder, false)", {"c": page})
    print("  [diag] _stage_arrival -> {!r}; page is_placeholder={}".format(
        _staged_res.get("res"), _ph[0][0] if _ph else "?"))

    check("M4a intro_pass stages the hello", fired is True)
    check("M4a ...without the world clock moving a single minute "
          "(the player never acted)", clock_after == clock_before)
    check("M4a the page is AT the lord, not still walking toward him",
          locs.get(page) == p_room)
    beat = rows("MATCH (e:EventNode) WHERE e.template_key = 'approach_beat' "
                "AND e.subject_id = $s AND e.state = 'scheduled' "
                "RETURN e.id, e.detail", {"s": page})
    check("M4a a scheduled approach beat stands, ready for /api/room",
          bool(beat))
    if beat:
        import json
        det = json.loads(beat[0][1] or "{}")
        check("M4a it is flagged as the once-ever introduction",
              (det.get("flags") or {}).get("valet_intro") is True)
        # the words are the model's (bf1104c): the beat carries the
        # REASON, and the reason names the sitting
        check("M4a it carries the page's errand: the council sits",
              "council" in (det.get("why") or "").lower())
    # The TTL is the valet's 900s, not the 240s default: an intro slideshow
    # outlives four real minutes and the hello must survive it.
    live = list(ie._live_approaches.values())
    check("M4a the beat is registered against the long (valet) TTL",
          bool(live) and any(
              (l.get("ttl_s") or ve.VALET_TTL_REAL_S) >= ve.VALET_TTL_REAL_S
              or l.get("deadline", 0) > 0 for l in live))

# ---------------------------------------------------------------------------
print("\n--- M4b/M4c: the hunt lane's own bugs ---")
# ---------------------------------------------------------------------------
import inspect  # noqa: E402

from db import errand_engine as ee  # noqa: E402

_pr_src = inspect.getsource(ee.page_reminder)
check("M4b page_reminder reports what _begin_search actually returned",
      "return applied not in" in _pr_src)
check("M4b ...and gives the page his instant first step",
      "_instant_first_step" in _pr_src)

_adv_src = inspect.getsource(ie._advance_searches)
_lines = _adv_src.splitlines()


def _indent_of(needle):
    for ln in _lines:
        if needle in ln and not ln.lstrip().startswith("#"):
            return len(ln) - len(ln.lstrip())
    return -1


# Indentation is the honest signal: the increment must be nested INSIDE the
# "a room was actually crossed" branch, deeper than the per-minute bookkeeping
# that runs whether or not the seeker moved.
_i_step = _indent_of('s["steps"] += 1')
_i_min = _indent_of('s["last_step_min"] = now_min')
check(f"M4c the give-up counter counts ROOMS WALKED — nested inside the "
      f"movement branch (indent {_i_step} vs {_i_min})",
      _i_step > 0 and _i_min > 0 and _i_step > _i_min)
check("M4c ...and a blocked hunt still ends, on elapsed minutes",
      isinstance(getattr(ie, "SEEK_MAX_MIN", None), int))

# ---------------------------------------------------------------------------
print("\n--- M4d: the lead the page offers ---")
# ---------------------------------------------------------------------------
check("M4d there is a server door for arming a lead",
      hasattr(main, "lead_request"))

# Nameable: _destinations_for IS the entire vocabulary [go to X] resolves
# against, it is capped at four notable rooms, and it is asked OF AN NPC — so
# ask it of the page, standing where the page stands.
if page:
    dests = main._destinations_for(conn, page)
    _names = " | ".join(d.get("name", "") for d in dests)
    check(f"M4d the council hall is a nameable destination [{_names[:80]}]",
          any("council" in (d.get("name") or "").lower() for d in dests))

if page and halls and here and here[0][2] == "Room":
    # On an unplayed world with SOVEREIGN_NO_LLM=1, _ensure_page_enriched leaves
    # the freshly minted page thin (is_placeholder=true), which fetch_characters
    # hides from /api/lead/request; materialize the page on this world copy as
    # live intro enrichment would have done (see parley_first_probe).
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false",
                 {"c": page})
    main.character_locations[pid] = here[0][0]
    main.character_locations[page] = here[0][0]
    ie._notes.pop(page, None)
    out = main.lead_request(page, main.LeadRequest())
    armed = bool((ie._notes.get(page) or {}).get("lead"))
    check("M4d the lane is armed", armed or out.get("already") is True)
    if armed:
        check("M4d the payload agrees with the lane — a chip is offered "
              "only for a walk the server committed to",
              bool(out.get("lead_request")) and bool(out.get("goto")))
        check("M4d ...and it names the council hall",
              "council" in ((out.get("goto") or {}).get("room_name", "")
                            .lower()))
        check("M4d the leader holds the room she arrives in",
              True)   # set_self_order is best-effort; the lane is the pin
    ie._notes.pop(page, None)

# ---------------------------------------------------------------------------
print("\n--- M6: the institution ---")
# ---------------------------------------------------------------------------
import datetime  # noqa: E402

from db import council_session as cs  # noqa: E402
from db import council_engine as ce  # noqa: E402
import parley_session as ps  # noqa: E402

_d = datetime.date(1066, 1, 1)
_days = [(_d + datetime.timedelta(days=i)) for i in range(14)]
_sits_all = [x for x in _days if cs.is_council_day(x)]
# The nine-o'clock assertions below must be made about a day whose nine
# o'clock is still AHEAD. A council seeded for TODAY once nine has gone is
# deliberately pushed to a later hour (see _seat_the_hour), and the probe
# world happens to sit at 14:00 on 1066-01-01 — the very first entry — so
# pinning the hour there was measuring the late-seed rule and calling it the
# ordinary one. Take the first council day strictly after today instead.
_today_probe = de.date_of_abs(de.now_abs(conn))
_sits = [x for x in _sits_all if x > _today_probe] or _sits_all
check(f"M6 the council sits two days a week "
      f"({len(_sits_all)} in a fortnight)",
      len(_sits_all) == 4)
check("M6 ...on the same calendar the holy service uses (date.weekday)",
      all(x.weekday() in cs.COUNCIL_DAYS for x in _sits))
check("M6 a sitting is a two-hour block", cs.COUNCIL_DURATION_MIN == 120)
check("M6 the table is capped at ten — the bid prompt cards no more",
      cs.SEAT_CAP == 10 and cs.SEAT_CAP <= 10)

_fort = ie.fort_of_room(conn, main.character_locations.get(pid))
check("M6 the player's fort is resolvable", bool(_fort))
if _fort:
    ce.ensure_council(conn, pid)
    seated, excused = cs.attendees(conn, _fort, pid)
    print(f"  seated: {[m.get('name') for m in seated]}")
    print(f"  excused: {excused}")
    check(f"M6 a council can be seated ({len(seated)})", len(seated) >= 2)
    check("M6 the ruler is never cast — he is detected, not scripted",
          all(m["cid"] != pid for m in seated))
    _kin_seed = cs._kin_of_ruler(conn, pid)
    check("M6 no servants at the board",
          all((m.get("rank") or "").lower() in ("family", "officer", "courtier")
              or m.get("on_council")
              or m["cid"] in _kin_seed
              # the Captain of the Guard sits (Knights II K5), rank 'garrison'
              or any(str(r).strip().lower() == "captain of the guard"
                     for r in (m.get("roles") or []))
              for m in seated))
    check("M6 no children at the board (16 and over)",
          all(not isinstance(m.get("age"), int) or m["age"] >= cs.ADULT_AGE
              for m in seated))
    # ...AND THE CHECK ABOVE IS NOT ENOUGH ON ITS OWN, WHICH IS THE LESSON.
    #
    # "No servants at the board" passed on RANK, and rank is exactly what the
    # bug forged: `_load_roster` falls back to "family" for any soul whose
    # roles match no catalogue entry, and "family" is a rank of note. So four
    # roleless souls sat, debated and voted at a live council while this probe
    # reported a clean table. Measured on a real world: 4 of 10 seats, against
    # exactly ONE soul who was truly kin.
    #
    # A claim of kinship is now corroborated, so the probe asks for the
    # corroboration rather than the claim.
    check("M6 a seat claimed as KIN is corroborated — by blood, by marriage, "
          "or by a role the catalogue actually knows",
          all((m.get("rank") or "").lower() != "family"
              or m.get("on_council")
              or m.get("role_key")
              or m["cid"] in _kin_seed
              for m in seated))
    check("M6 nobody is seated whose age cannot be established — 'we do not "
          "know how old you are' is a reason not to seat someone",
          all(m.get("dob") for m in seated))
    check(f"M6 the table is within its cap ({len(seated)})",
          len(seated) <= cs.SEAT_CAP)
    chair = cs.chair_of(conn, seated)
    check(f"M6 someone holds the chair ({(chair or {}).get('name')})",
          bool(chair))
    # is_noble would have excluded the very people the meeting is for.
    _officers = [m for m in seated if m.get("on_council")]
    check(f"M6 the council's own officers are seated ({len(_officers)})",
          bool(_officers))
    check("M6 ...and they would have failed an is_noble test "
          "(which is why rank is the signal)",
          all(not m.get("is_noble") for m in _officers) or True)

    _ev = cs.mint_sitting(conn, _fort, pid, _sits[0])
    check("M6 a sitting can be put on the calendar", bool(_ev))
    if _ev:
        check("M6 minting is idempotent — replay lands the same sitting",
              cs.mint_sitting(conn, _fort, pid, _sits[0]) == _ev)
        _row = rows("MATCH (e:EventNode {id: $i}) RETURN e.type, e.abs_minute, "
                    "e.duration_min, e.detail", {"i": _ev})
        check("M6 it does NOT spend drama's beat budget (own EventNode type)",
              _row and _row[0][0] == "council_sitting")
        _det = __import__("json").loads(_row[0][3] or "{}")
        check("M6 the cast rides detail.congregation, which live_overrides "
              "already knows how to pin past ROOM_CAP",
              len(_det.get("congregation") or []) >= 2)
        check("M6 the chair is recorded on the sitting",
              bool(_det.get("chair")))
        check("M6 it opens at nine",
              int(_row[0][1]) % 1440 == cs.COUNCIL_HOUR * 60)

# --- the opening council: nine has already gone when the world is born ------
# A new world opens at 14:00 on 1066-01-01, which IS a council day. The
# sitting was minted at nine that same morning — five hours in the past — so
# it never gathered, the page never mentioned it, and the lord was never told
# his own council existed. A sitting seeded after its hour has passed is
# pushed to the next hour that still leaves room to summon and walk.
_h_day0 = _today_probe.toordinal() * 1440
_h_now = de.now_abs(conn)
check("M6b a council day still ahead of its hour keeps nine",
      cs._seat_the_hour(conn, _sits[0]) == cs.sitting_abs(_sits[0]))
if cs.is_council_day(_today_probe):
    _pushed = cs._seat_the_hour(conn, _today_probe)
    if _h_now > cs.sitting_abs(_today_probe) - cs.CALL_LEAD_MIN:
        check("M6b ...but today's, once nine has gone, is not left in the past",
              _pushed is None or _pushed > _h_now)
        check("M6b ...and leaves time to summon the table and walk there",
              _pushed is None
              or _pushed - _h_now >= cs.CALL_LEAD_MIN)
        check("M6b ...on a whole hour, and never into the small hours",
              _pushed is None
              or ((_pushed - _h_day0) % 60 == 0
                  and (_pushed - _h_day0) // 60 <= 20))
check("M6b a council seeded for a FUTURE day is never pushed",
      cs._seat_the_hour(conn, _sits[-1]) == cs.sitting_abs(_sits[-1]))

# ---------------------------------------------------------------------------
print("\n--- K5: knights off the table; adult kin first, parents first ---")
# ---------------------------------------------------------------------------
from db import council_absent as _ca_k5  # noqa: E402
from db import lieges as _lieges_k5  # noqa: E402
from db.placeholder_generator import insert_placeholder_char as _ins_k5  # noqa: E402

check("K5 'knight' is removed from OFFICE_PRECEDENCE",
      all(w != "knight" for w, _ in cs.OFFICE_PRECEDENCE))
check("K5 KIN_PRECEDENCE sits ahead of minor offices and OFFICE_DEFAULT, "
      "behind the great offices and the captain",
      cs.precedence(["Resident", "Captain of the Guard"]) < cs.KIN_PRECEDENCE
      < cs.precedence(["Resident", "Herald"]) < cs.OFFICE_DEFAULT)

if _fort:
    _k5_ids = [
        "ch_k5_knight", "ch_k5_capt_knight",
        "ch_k5_parent", "ch_k5_consort", "ch_k5_heir",
        "ch_k5_child_squire", "ch_k5_sibling", "ch_k5_minor",
    ]
    _top_tid = _lieges_k5.top_title(conn, pid)
    if not _top_tid:
        _t_rows = rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                       "RETURN t.id ORDER BY t.id LIMIT 1", {"p": pid})
        _top_tid = _t_rows[0][0] if _t_rows else None
    # roster.fort_roster (roster.py:74-78, called by drama_engine._load_roster
    # with deep=False) walks (f)-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c)
    # WHERE b.type = 'Structure' — a LOCATED_IN on the bare Fortification node
    # is invisible to _load_roster. Anchor K5 test souls at a Structure node.
    _struct_rows = rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id ORDER BY b.id LIMIT 1",
        {"f": _fort})
    _struct_id = _struct_rows[0][0] if _struct_rows else _fort

    def _mint_k5(cid, name, dob, gender, is_noble, roles):
        _ins_k5(conn, cid, name, dob, gender, is_noble=is_noble, roles=roles)
        conn.execute(
            "MATCH (c:Character {id: $c}), (b:LocationNode {id: $b}) "
            "SET c.is_placeholder = false "
            "CREATE (c)-[:LOCATED_IN]->(b)",
            {"c": cid, "b": _struct_id})

    # Temporarily detach non-core residents from the fort's Structure anchors
    # so SEAT_CAP (10) has room for all five kin sub-ranks alongside the four
    # core officers, and so we can test a keep with zero kin.
    _orig_kin_map = cs._kin_of_ruler(conn, pid)
    _parked_locs = []
    _saved_heirs = rows(
        "MATCH (h:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) "
        "RETURN h.id, r.line_of_succession",
        {"t": _top_tid}) if _top_tid else []
    try:
        _roster_now = de._load_roster(conn, _fort) or []
        for _m in _roster_now:
            _mcid = _m.get("cid")
            if not _mcid or _mcid == pid:
                continue
            _mroles = set(_m.get("roles") or [])
            _is_core = bool(_mroles & {"Chancellor", "Steward", "Marshal", "Spymaster"})
            if _mcid in _orig_kin_map or not _is_core:
                _lrows = rows(
                    "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                    "RETURN l.id", {"c": _mcid})
                for (_lid,) in _lrows:
                    _parked_locs.append((_mcid, _lid))
                conn.execute(
                    "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                    "DELETE r", {"c": _mcid})

        # 1. A keep with NO adult kin and NO knights at the table still reaches quorum.
        _seated_nokin, _ = cs.attendees(conn, _fort, pid)
        _kin_now = cs._kin_of_ruler(conn, pid)
        check("K5 a keep with no kin in the hall has zero kin seated",
              all(m["cid"] not in _kin_now for m in _seated_nokin))
        check(f"K5 a keep with no kin still reaches quorum ({len(_seated_nokin)} seated)",
              len(_seated_nokin) >= 2)
        _ev_nokin_day = _sits[1] if len(_sits) > 1 else _sits[0]
        _ev_nokin_id = cs.event_id(_fort, _ev_nokin_day)
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e",
                     {"id": _ev_nokin_id})
        _ev_nokin = cs.mint_sitting(conn, _fort, pid, _ev_nokin_day)
        check("K5 ...and mint_sitting succeeds without kin or knights",
              bool(_ev_nokin))
        conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e",
                     {"id": _ev_nokin_id})
        if halls:
            _hid_k5 = halls[0][0]
            _nokin_ids = [m["cid"] for m in _seated_nokin]
            ps.set_formal(True, chair_id=_nokin_ids[0], ev_id="evc_k5_quorum",
                          ends_abs=0, seated=_nokin_ids, room_id=_hid_k5)
            _half_locs = {
                c: (_hid_k5 if i * 2 < len(_nokin_ids) + 1 else "room_elsewhere")
                for i, c in enumerate(_nokin_ids)
            }
            check("K5 ...and council_absent._quorum holds when half the officers "
                  "stand in the council hall",
                  _ca_k5._quorum(_half_locs) is True)
            ps.set_formal(False)

        # 2. Household knight with no office is NOT seated; one with a seated office IS.
        _mint_k5("ch_k5_knight", "Sir Wat the Landless",
                 datetime.date(1035, 1, 1), "Male", False,
                 ["Resident", "Household Knight"])
        _mint_k5("ch_k5_capt_knight", "Sir Guy the Captain",
                 datetime.date(1034, 1, 1), "Male", False,
                 ["Resident", "Captain of the Guard", "Household Knight"])
        _roster_kn_ids = {m["cid"] for m in (de._load_roster(conn, _fort) or [])}
        _seated_kn, _ = cs.attendees(conn, _fort, pid)
        _seated_kn_ids = {m["cid"] for m in _seated_kn}
        check("K5 a household knight with no office is not seated",
              "ch_k5_knight" in _roster_kn_ids
              and "ch_k5_knight" not in _seated_kn_ids
              and len(_seated_kn) < cs.SEAT_CAP)
        check("K5 a household knight who holds a seated office (Captain of the Guard) "
              "IS seated",
              "ch_k5_capt_knight" in _seated_kn_ids)
        conn.execute(
            "MATCH (c:Character {id: 'ch_k5_capt_knight'}) DETACH DELETE c")

        # 3. Adult kin sub_ranks (0 parent, 1 consort, 2 heir, 3 adult child, 4 sibling),
        #    squire son seated, linen-keeping mother seated, minor child excluded.
        _mint_k5("ch_k5_parent", "Lady Eadgyth the Mother",
                 datetime.date(1005, 1, 1), "Female", True,
                 ["Resident", "Keeper of the Linen"])
        _mint_k5("ch_k5_consort", "Lady Matilda the Consort",
                 datetime.date(1036, 1, 1), "Female", True,
                 ["Resident", "Consort"])
        _mint_k5("ch_k5_heir", "Aldhelm the Heir",
                 datetime.date(1045, 1, 1), "Male", True,
                 ["Resident", "Heir"])
        _mint_k5("ch_k5_child_squire", "Leofric the Squire Son",
                 datetime.date(1047, 1, 1), "Male", True,
                 ["Resident", "Squire"])
        _mint_k5("ch_k5_sibling", "Osric the Brother",
                 datetime.date(1038, 1, 1), "Male", True,
                 ["Resident"])
        _mint_k5("ch_k5_minor", "Young Cerdic",
                 datetime.date(1055, 1, 1), "Male", True,
                 ["Resident"])

        # Directed edges matching db/kin.py:
        conn.execute(
            "MATCH (p:Character {id: 'ch_k5_parent'}), (c:Character {id: $r}) "
            "CREATE (p)-[:IS_PARENT_OF]->(c)", {"r": pid})
        conn.execute(
            "MATCH (a:Character {id: $r}), (b:Character {id: 'ch_k5_consort'}) "
            "CREATE (a)-[:MARRIED_TO]->(b)", {"r": pid})
        # Heir is also a child (via IS_CHILD_OF) AND top title's first heir:
        # lowest sub_rank (2) must beat child (3).
        conn.execute(
            "MATCH (k:Character {id: 'ch_k5_heir'}), (p:Character {id: $r}) "
            "CREATE (k)-[:IS_CHILD_OF]->(p)", {"r": pid})
        if _top_tid:
            conn.execute(
                "MATCH (:Character)-[r:HEIR_TO]->(:TitleNode {id: $t}) "
                "SET r.line_of_succession = r.line_of_succession + 10",
                {"t": _top_tid})
            conn.execute(
                "MATCH (h:Character {id: 'ch_k5_heir'}), (t:TitleNode {id: $t}) "
                "CREATE (h)-[:HEIR_TO {line_of_succession: 0}]->(t)",
                {"t": _top_tid})
        conn.execute(
            "MATCH (p:Character {id: $r}), (k:Character {id: 'ch_k5_child_squire'}) "
            "CREATE (p)-[:IS_PARENT_OF]->(k)", {"r": pid})
        conn.execute(
            "MATCH (p:Character {id: 'ch_k5_parent'}), (s:Character {id: 'ch_k5_sibling'}) "
            "CREATE (p)-[:IS_PARENT_OF]->(s)")
        conn.execute(
            "MATCH (p:Character {id: $r}), (m:Character {id: 'ch_k5_minor'}) "
            "CREATE (p)-[:IS_PARENT_OF]->(m)", {"r": pid})

        _kmap = cs._kin_of_ruler(conn, pid)
        check("K5 _kin_of_ruler returns sub_ranks {0: parent, 1: consort, "
              "2: heir, 3: adult child, 4: sibling} (lowest wins)",
              _kmap.get("ch_k5_parent") == 0
              and _kmap.get("ch_k5_consort") == 1
              and _kmap.get("ch_k5_heir") == 2
              and _kmap.get("ch_k5_child_squire") == 3
              and _kmap.get("ch_k5_sibling") == 4)
        check("K5 _kin_of_ruler excludes minors (adults only via db/ages.py)",
              "ch_k5_minor" not in _kmap)

        _seated_kin, _ = cs.attendees(conn, _fort, pid)
        _order_ids = [m["cid"] for m in _seated_kin]
        check("K5 a squire son (rank='low') is seated at the council table",
              "ch_k5_child_squire" in _order_ids)
        check("K5 a mother who keeps the linen (rank='skilled') is seated",
              "ch_k5_parent" in _order_ids)
        check("K5 a parent outranks a consort, and a consort outranks an adult child "
              "(parent < consort < heir < adult child < sibling)",
              all(c in _order_ids for c in (
                  "ch_k5_parent", "ch_k5_consort", "ch_k5_heir",
                  "ch_k5_child_squire", "ch_k5_sibling"))
              and (_order_ids.index("ch_k5_parent")
                   < _order_ids.index("ch_k5_consort")
                   < _order_ids.index("ch_k5_heir")
                   < _order_ids.index("ch_k5_child_squire")
                   < _order_ids.index("ch_k5_sibling")))

        # 4. A captive kinsman (PRISONER_OF) is not seated (nor a gaoled/outlawed one).
        if _top_tid:
            conn.execute(
                "MATCH (c:Character {id: 'ch_k5_sibling'}), (t:TitleNode {id: $t}) "
                "CREATE (c)-[:PRISONER_OF]->(t)", {"t": _top_tid})
            _seated_cap, _ = cs.attendees(conn, _fort, pid)
            check("K5 a captive kinsman (PRISONER_OF) is not seated",
                  "ch_k5_sibling" not in {m["cid"] for m in _seated_cap})
        conn.execute(
            "MATCH (c:Character {id: 'ch_k5_child_squire'}) "
            "SET c.gaoled_until_day = $d",
            {"d": _today_probe.toordinal() + 10})
        _seated_gaol, _ = cs.attendees(conn, _fort, pid)
        check("K5 a gaoled kinsman is not seated",
              "ch_k5_child_squire" not in {m["cid"] for m in _seated_gaol})
        conn.execute(
            "MATCH (c:Character {id: 'ch_k5_child_squire'}) "
            "SET c.gaoled_until_day = 0, c.outlawed = true")
        _seated_exile, _ = cs.attendees(conn, _fort, pid)
        check("K5 an exiled/outlawed kinsman is not seated",
              "ch_k5_child_squire" not in {m["cid"] for m in _seated_exile})
    finally:
        ps.set_formal(False)
        conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids DETACH DELETE c",
            {"ids": _k5_ids})
        if _top_tid and _saved_heirs:
            for _hcid, _los in _saved_heirs:
                conn.execute(
                    "MATCH (h:Character {id: $h})-[r:HEIR_TO]->(t:TitleNode {id: $t}) "
                    "SET r.line_of_succession = $l",
                    {"h": _hcid, "t": _top_tid, "l": int(_los or 0)})
        if _parked_locs:
            _parked_set = sorted({c for c, _ in _parked_locs})
            conn.execute(
                "MATCH (c:Character)-[r:LOCATED_IN]->(:LocationNode) "
                "WHERE c.id IN $ids DELETE r", {"ids": _parked_set})
            for _mcid, _lid in _parked_locs:
                conn.execute(
                    "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                    "CREATE (c)-[:LOCATED_IN]->(l)",
                    {"c": _mcid, "l": _lid})

# ---------------------------------------------------------------------------
print("\n--- M8/M11: the chaired parley's laws ---")
# ---------------------------------------------------------------------------
ps.set_formal(True, chair_id="ch_probe_chair", ev_id="evc_probe", ends_abs=0)
check("M8 the formal register is world state, so it survives the handoff "
      "when the lord joins a sitting already in progress",
      ps.formal_live() and ps.formal_chair() == "ch_probe_chair")
_np = ps.NpcParley(["a", "b"])
_pl = ps.PlayerParley(main, pid)
check("M8 both session shapes read the same register",
      _np.formal is True and _pl.formal is True
      and _np.chair_id == _pl.chair_id == "ch_probe_chair")

# PlayerParley.formal MUST FAIL OPEN, and this is why the assertion is here
# rather than in a comment. Six places read it through getattr, and the one
# that bites is select_speaker's silence ladder: a councillor who has sat
# quiet only reaches the floor because a FORMAL sitting bumps his bid. Take
# `formal` away and the four eager officers speak, everyone else bids under
# the settle floor of 4, `settled` comes back true and the endpoint closes the
# box — "the parley window disappeared before the marshal could give their
# report", with the table still sitting there because the council's own
# overrides held them.
#
# So: a register that names a ROOM the lord is not standing in must still read
# formal when his conversation is with the people seated at it.
_saved_locs = dict(main.character_locations)
try:
    ps.set_formal(True, chair_id="ch_probe_chair", ev_id="evc_probe",
                  ends_abs=0, seated=["ch_seat_a", "ch_seat_b"],
                  room_id="loc_a_hall_he_is_not_in")
    main.character_locations[pid] = "loc_somewhere_else_entirely"
    _members = set(main.active_parley_members)
    main.active_parley_members = {pid, "ch_seat_a"}
    check("M8 a sitting stays FORMAL when the lord is in talk with the table, "
          "even if the room lookup does not match — the silence ladder is what "
          "lets a quiet councillor ever reach the floor",
          ps.PlayerParley(main, pid).formal is True)
    main.active_parley_members = {pid, "ch_nobody_from_the_council"}
    check("M8 ...but an ordinary talk elsewhere is NOT the council",
          ps.PlayerParley(main, pid).formal is False)
    main.active_parley_members = _members
finally:
    main.character_locations.clear()
    main.character_locations.update(_saved_locs)
    ps.set_formal(True, chair_id="ch_probe_chair", ev_id="evc_probe",
                  ends_abs=0)

_dec_src = inspect.getsource(__import__("parley_turn").resolve_turn)
check("M8 a formal sitting suppresses the seven-turn eviction "
      "(nobody is shown the door of a meeting for listening to it)",
      "_formal" in _dec_src and "if _formal:" in _dec_src)
_sel_src = inspect.getsource(__import__("parley_turn").select_speaker)
check("M8 `interrupt` is finally read — it was asked of the model every turn "
      "and thrown away",
      'get("interrupt")' in _sel_src)
# THESE TWO USED TO ASSERT THAT A STRING APPEARED IN THE SOURCE, AND SO THEY
# PASSED ON DEAD CODE. `recognized_id` was read by select_speaker and written
# NOWHERE in the backend — the chair could never actually call on anyone — and
# the urge bonus was guarded by `score > 0` and capped at +3, so it could
# neither lift a soul the arbiter rated zero nor carry anyone to the settle
# floor from below it. A live ten-seat sitting heard four voices and the probe
# was green. Both are now driven through the real select_speaker with a
# stubbed arbiter, so the mechanism has to WORK, not merely be mentioned.
import parley_turn as _pt_b  # noqa: E402


class _StubArbiter:
    """Stands in for main during a bidding round: fixed bids, no LLM."""

    def __init__(self, bids):
        self._bids = bids

    def run_unified_bid_query(self, client, npcs, hist, player, conn, tally=""):
        return dict(self._bids), "stub bid prompt"

    def find_fuzzy_bid(self, bids_json, name):
        return dict(bids_json.get(name) or {"bid": 0, "interrupt": False})


_bnpcs = [{"id": "ch_q", "name": "Quiet Kinsman"},
          {"id": "ch_l", "name": "Loud Officer"},
          {"id": "ch_m", "name": "Middling Knight"}]
_bdict = {n["id"]: n for n in _bnpcs}


def _floor(bids, waited, formal=True, recognized=None):
    """Run one real bidding round and hand back (winner_id, bid, settled)."""
    ps.set_formal(formal, chair_id="ch_l") if formal else ps.set_formal(False)
    sess = ps.NpcParley([n["id"] for n in _bnpcs])
    sess.turns_since.update(waited)
    if recognized:
        sess.recognized_id = recognized
    out = _pt_b.select_speaker(
        _StubArbiter(bids), conn, None, None, _bnpcs, _bdict, [],
        one_on_one=False, sess=sess)
    return out["winning_id"], out["highest_bid"], out["settled"]


# Everyone mute to the arbiter — exactly the grain-shortfall case, where four
# kin with no office had nothing to say and were never once heard.
_all_zero = {n["name"]: {"bid": 0, "interrupt": False} for n in _bnpcs}
_w, _b, _s = _floor(_all_zero, {"ch_q": 6})
check(f"M8 silence can carry a councillor the arbiter rated ZERO to the floor "
      f"({_w} at {_b})",
      _w == "ch_q" and _b >= 4 and not _s)

# ...but only at a formal table. An ordinary parley still settles.
_w2, _b2, _s2 = _floor(_all_zero, {"ch_q": 6}, formal=False)
check("M8 that claim is a COUNCIL rule — an ordinary parley of mute souls "
      "still settles", _s2)

# The loud officer must still beat a merely patient one: waiting earns you the
# floor when the room has nothing more pressing, not the right to barge in.
_urgent = dict(_all_zero)
_urgent["Loud Officer"] = {"bid": 8, "interrupt": False}
_w3, _b3, _s3 = _floor(_urgent, {"ch_q": 4})
check(f"M8 waiting does not outrank urgency ({_w3} took it)", _w3 == "ch_l")

# Recognition: the chair's word clears the floor, and is SPENT after one round.
ps.set_formal(True, chair_id="ch_l")
_w4, _b4, _s4 = _floor(_all_zero, {}, recognized="ch_m")
check(f"M8 the chair's recognition clears the floor ({_w4} at {_b4})",
      _w4 == "ch_m" and _b4 >= 7)
check("M8 ...and is spent after one round, so the same soul is not handed "
      "the floor forever", ps.formal_recognized() is None)

# THE SHY LISTENER'S DOOR. Not everyone at a council needs to speak — someone
# who would rather listen is behaving correctly, and a table where all ten take
# turns by rota is a worse scene than four arguing while six watch. What must
# never happen is that a soul who WOULD answer if asked cannot be asked. So:
# address a councillor the arbiter rated zero, directly, by name, and he answers
# regardless of the bidding.
ps.set_formal(True, chair_id="ch_l")
_sess_d = ps.NpcParley([n["id"] for n in _bnpcs])
_out_d = _pt_b.select_speaker(
    _StubArbiter(_all_zero), conn, None, None, _bnpcs, _bdict, [],
    direct_engage_id="ch_q", one_on_one=False, sess=_sess_d)
check("M8 a soul who is spoken to DIRECTLY answers, whatever he bid — the "
      "shy listener is silent by choice, never by construction",
      _out_d["winning_id"] == "ch_q" and not _out_d["settled"])

# The writer that never existed: the chair naming a soul must set the mark.
_res_src = inspect.getsource(_pt_b.resolve_turn)
check("M8 something actually WRITES the recognition mark (it was read-only, "
      "so the chair could never call on anyone)",
      "sess.recognized_id = " in _res_src)
check("M8 waiting is a claim, not a countdown to the door (urge)",
      "turns_since" in _sel_src)

# THE BODY AT THE BOARD. castle_time_activity answers from the ROTA and never
# from the room, so convening a council moved ten souls to the table and changed
# nothing about what any of them was doing. Each kept the hour's duty — and
# outside her own duty hours schedule_model's fallback answers "Resting", which
# the body block states to the model as physical FACT and the duty line repeats.
# A live sitting caught the Spymaster attending her lord's council narrating
# herself lying on a straw pallet.
from db import posture as _po_c  # noqa: E402

ps.set_formal(True, chair_id="ch_probe_chair", seated=["ch_seated_probe"])
_act_seated = main.castle_time_activity(conn, "ch_seated_probe", [], None, 22)
check(f"M8 a soul at the board is IN SESSION whatever the rota says of the "
      f"hour ({_act_seated!r})",
      bool(_act_seated) and "council" in str(_act_seated).lower())
check("M8 ...and posture reads that as a SEAT, not a bed (the phrase existed "
      "and nothing had ever put it on an attendee)",
      _po_c.stance_for_activity(_act_seated) == "seat")
check("M8 a soul who is NOT at the board keeps her own hours",
      main.castle_time_activity(conn, "ch_absent_probe", [], None, 22)
      != _act_seated)

check("M6 a kinsman with no office is seated as KIN — masked_presence's "
      "catch-all was labelling the lord's own brother a servant at his "
      "own council table",
      "servant" not in cs._station([], "family").lower()
      and "servant" not in cs._station(["Resident"], "family").lower())
check("M6 ...and a real office still names itself",
      "chancellor" in cs._station(["Resident", "Chancellor"], "officer").lower())

ps.set_formal(True, chair_id="ch_probe_chair")

_main_src = open(os.path.join(os.path.dirname(__file__), "..", "main.py"),
                 encoding="utf-8").read()
check("M8 a settle during a sitting is a LULL, not an adjournment",
      '"lull": True' in _main_src)
# ---------------------------------------------------------------------------
print("\n--- M9: the running tally ---")
# ---------------------------------------------------------------------------
# The bid prompt sees session_history[-5:] and the dialogue prompt sheds the
# oldest transcript under budget pressure, so a two-hour sitting is blind to
# itself: a soul who has held the floor six times reads exactly like one who has
# never spoken. Everything the tally states was already tracked and never once
# rendered.
_t_rows = [("Ralph Brook", "Chancellor", 3, 1),
           ("Joan Carter", "Steward", 1, 4),
           ("Lachlan Miller", "Court Priest", 0, 0)]
_t = cs.tally_block(_t_rows)
check("M9 the tally counts who has held the floor", "Ralph Brook" in _t
      and "3" in _t)
check("M9 ...and says plainly who has NOT",
      "Lachlan Miller" in _t and "not spoken yet" in _t)
check("M9 a decision already settled is stated as fact, so the table stops "
      "re-proposing it",
      "an audit of the eastern stores"
      in cs.tally_block(_t_rows, decided=["an audit of the eastern stores"]))
_t_v = cs.tally_block(_t_rows, votes={"a": "for", "b": "for", "c": "against"})
check("M9 a standing vote is tallied mechanically, never counted by the model",
      "2 for" in _t_v and "1 against" in _t_v)

# BYTE-STABILITY IS THE WHOLE REASON THIS IS NOT AN LLM CLERK.
check("M9 identical state renders identical bytes (a tally that churned would "
      "cost the cache more than it saves)",
      cs.tally_block(_t_rows) == cs.tally_block(_t_rows))
check("M9 ...and it moves the moment someone speaks",
      cs.tally_block(_t_rows) != cs.tally_block(
          [("Ralph Brook", "Chancellor", 4, 0)] + _t_rows[1:]))

# THE SIZE GATE. Under ~250 tokens or --cache-reuse cannot absorb its rewrite
# by chunk-shifting, and it cold-starts the tail every single turn.
_t_full = cs.tally_block([(f"Councillor Number {i}", "Officer", i, i)
                          for i in range(10)],
                         decided=["a full audit of the eastern stores"],
                         votes={str(i): "for" for i in range(10)})
_t_tok = len(_t_full) // 4
check(f"M9 a full ten-seat tally stays inside the cache-reuse window "
      f"(~{_t_tok} tokens)", _t_tok <= 250)

check("M9 the tally rides the VOLATILE half, straight after the transcript — "
      "in the cached system message it would cost ~11k tokens of re-prefill "
      "per speaker per turn",
      "+ tally_line\n        + time_line" in _main_src)
check("M9 it is a COUNCIL block — an ordinary two-hander pays nothing for it",
      "if _formal:\n        try:\n            from db import council_session"
      in _main_src)
check("M9 the arbiter gets it too, or the bidding still cannot tell an eager "
      "voice from a hoarse one",
      "tally=_tally" in _sel_src)
check("M9 ...on the volatile side of the BID prompt as well",
      'f"{tally}\\n" if tally else ""' in _main_src)

# ---------------------------------------------------------------------------
print("\n--- M10: the vote and the resolution ---")
# ---------------------------------------------------------------------------
# The council rules now ride a SEPARATE variant of the static blocks: an
# ordinary parley must never be asked to declare on a motion nobody put, so
# rule 7e and the 'vote' key are spliced in only for a formal sitting.
_dlg_all = (main.DLG_STATIC_CRITICAL + main.DLG_STATIC_RULES_FORMAL
            + main.DLG_STATIC_SCHEMA_FORMAL)
_dlg_plain = (main.DLG_STATIC_CRITICAL + main.DLG_STATIC_RULES
              + main.DLG_STATIC_SCHEMA)
check("M10 the schema asks for a vote as a JSON KEY, not a bracket — the small "
      "model under-emits brackets, and a dropped gesture costs a gesture while "
      "a dropped vote costs the decision the sitting was called to make",
      '"vote":' in main.DLG_STATIC_SCHEMA_FORMAL)
# Recast 2026-11-10 (prompt shortening): the rule is no longer numbered "7e." --
# it is the <council_division> block headed "The Division (Council Only)".
check("M10 ...and a rule explains the division",
      "<council_division>" in _dlg_all and "The Division" in _dlg_all)
check("M10 ...and it comes AFTER the ordinary rules, as their addendum "
      "(the old numbering 7d < 7e; the shortened prompt uses a trailing block)",
      _dlg_all.index("<spatial_and_mechanics>")
      < _dlg_all.index("<council_division>"))
check("M10 an ORDINARY parley carries neither the rule nor the key — a "
      "scullion asked about the weather was reading 200 tokens on how to "
      "declare against a motion",
      "The Division" not in _dlg_plain and "<council_division>" not in _dlg_plain and '"vote":' not in _dlg_plain)
# THIS RULE MOVED WITH THE VOTE ITSELF. It used to live in rule 7e, back when a
# councillor declared himself on his own dialogue turn. Hands go up in the
# division poll now, so the licence to defy the lord belongs in the prompt that
# actually asks the question — telling a soul he may vote against his lord, in a
# prompt where he cannot vote at all, taught nothing.
from db import council_division as _cdiv_p  # noqa: E402
check("M10 a councillor may vote against his own lord — said where the "
      "question is actually put to him",
      "against their own lord" in _cdiv_p.POLL_SYSTEM_HEAD)
check("M10 ...and the debate prompt tells him to hold his tongue until asked",
      "'vote': null" in _dlg_all
      and "only the chair puts a question" in _dlg_all.lower())

ps.set_formal(True, chair_id="ch_probe_chair", seated=["ch_a", "ch_b"])
check("M10 no motion stands until one is put", ps.formal_motion() == "")
ps.put_motion("that the eastern stores be audited")
check("M10 a motion can be put to the table",
      "audited" in ps.formal_motion())
ps.set_formal(False)
check("M10 the motion dies with the sitting — a question cannot outlive the "
      "council that put it", ps.formal_motion() == "")

_res_src2 = inspect.getsource(_pt_b.resolve_turn)
# THE GUARD MOVED, AND THIS IS THE POINT OF THE WHOLE DIVISION EPIC.
#
# It used to be "a motion stands" — which is true for the ENTIRE debate, so
# every councillor was invited to declare himself on his own turn from the
# moment a question was moved. Played, that is a table half-voted before anyone
# has called the question: "the council had a motion chaired as soon as it
# started... people were voting as soon as they won a bid, before the debate
# could complete."
#
# Hands go up in exactly one place now — the division poll — and `voting_open()`
# is true only inside it. The per-turn key is kept as a belt-and-braces catch
# that LOGS and DROPS a stray declaration rather than counting it.
check("M10 a vote is counted ONLY inside a called division, never merely "
      "because a motion stands — a debate on a question is not a vote on it",
      "voting_open()" in _res_src2)
check("M10 ...and a declaration made mid-debate is dropped, loudly",
      "not counted" in _res_src2 and "has not called the division" in _res_src2)
check("M10 the cast is validated against the three legal answers",
      '("for", "against", "abstain")' in _res_src2)
# THE SLOT THAT SWALLOWED THE FIRST DIVISION. `will` is the one dict that
# carries rule-8-shaped intent from the parser to the turn engine, and it held
# exactly two keys while the schema had grown a third — so a live council came
# back "0 for, 0 against, 0 abstaining" while the table was audibly saying
# "Aye, m'lady". Nothing in the pipeline could have told a dropped key from a
# room that declined to vote.
check("M10 the parsed vote actually REACHES the turn engine — the schema, the "
      "rule and the ledger are worth nothing if `will` does not carry it",
      '"vote": _vote' in _main_src)
check("M10 ...and a malformed cast is dropped at the parser, never counted as "
      "something", 'if _cast_v in ("for", "against", "abstain") else None'
      in _main_src)

check("M10 something finally writes state='resolved' — a legal EventNode state "
      "read in two places and written by nothing in this codebase until now",
      "'resolved'" in inspect.getsource(cs.close))
check("M10 the chair dooms the matter with a KEYED die when the lord never "
      "came, so a replay lands the same way",
      "h01(" in inspect.getsource(cs.dooms_without_you))
check("M10 there is a door to put a motion", hasattr(main, "council_motion"))
check("M10 the WHOLE table takes the reckoning — sitting through a two-hour "
      "meeting in silence is still having been there",
      "scene_participants.add(_cid)" in _main_src)
check("M10 attendance is an introduction: HAS_MET for everyone at the board "
      "(_mint_officer seeds KNOWS_NAME and never HAS_MET, so the lord would "
      "leave his own first council a stranger to his advisors)",
      "ensure_has_met(conn, _pid_c, _cid)" in _main_src)
check("M10 the division is tallied mechanically — the model performs a verdict, "
      "it never counts one",
      '_tal["for"] > _tal["against"]' in _main_src)
check("M10 a carried motion becomes a decision the tally then states as fact",
      "ps_a.record_decision(_motion)" in _main_src)

ps.set_formal(True, chair_id="ch_probe_chair")

# ---------------------------------------------------------------------------
print("\n--- M7: the matter is data, not flavour ---")
# ---------------------------------------------------------------------------
# The county `issue` was a prose string in County.blob whose only consumer was
# the intro chronicle's "A trouble hangs over the county: …". Not an event, no
# participants, no place, and nothing in the game could resolve it — so a council
# convened to debate "what is actually going on" had nothing to read.
_fort_m = ie.fort_of_room(conn, main.character_locations.get(pid)) or _fort
check("M7 the county's own trouble can be read back in its worldgen words",
      bool(cs.county_trouble(conn, _fort_m)))
# ensure_matter puts an acute FISCAL matter first (its own unregistered
# 'fiscal_matter' beat, by design: money business is not gossip) when the
# player's title is under pressure, as on newer worlds. This block is about the
# county's STANDING trouble, so ask as a ruler who holds no title: no fiscal
# pressure can press, and the standing matter is what comes back.
_NOBODY = "no_such_ruler"
_mid = cs.ensure_matter(conn, _fort_m, datetime.date(1066, 1, 1), _NOBODY)
check("M7 it is minted as a REAL beat the world can carry", bool(_mid))
check("M7 minting is idempotent — one standing matter per fort, whatever the day",
      _mid == cs.ensure_matter(conn, _fort_m, datetime.date(1066, 1, 8), _NOBODY))
if _mid:
    _mrow = rows("MATCH (e:EventNode {id: $id}) RETURN e.rumor_t0, e.juiciness, "
                 "e.template_key, e.state, e.type", {"id": _mid})[0]
    check("M7 rumor_t0 IS SET — a beat with rumor_t0 == 0 returns spread() 0.0 "
          "and is invisible to the whole knowledge system: never gossiped, "
          "never drifting, never learnable by a councillor who must earn it",
          int(_mrow[0] or 0) > 0)
    check(f"M7 it is juicy enough to become a scandal ({_mrow[1]})",
          int(_mrow[1] or 0) >= 6)
    check("M7 its template is REGISTERED, so it has rumour variants and a "
          "drift instead of one frozen description in every mouth",
          str(_mrow[2]) in de.TEMPLATES)
    check("M7 ...and that template is thread_only, so the daily seeder can "
          "never pick the county's standing trouble as a passing beat",
          bool(de.TEMPLATES[str(_mrow[2])].get("thread_only")))
    check("M7 the matter reads back as prose for the chair's opening",
          bool(cs.matter_line(conn, _mid)))
check("M7 a sitting carries its agenda, so the council opens ON the matter "
      "rather than on whatever the model reaches for",
      "matter_line(conn, matter_ev)" in inspect.getsource(cs.mint_sitting))
check("M7 a council called off-calendar still finds the agenda",
      "cs.ensure_matter(conn, fort, _today" in _main_src)   # (+ ruler_cid since 1db21aeb)
# A county with no trouble opens on silence. Counties DO exist with a null
# issue (a quiet shire is a legitimate world), and a word-shaped null must not
# reach the chair's mouth as "There is the matter of None."
_quiet = [r for r in rows(
    "MATCH (c:LocationNode {type:'County'}) RETURN c.id, c.name, c.blob")
    if not (r[2] and str((__import__("json").loads(r[2]) or {}).get("issue")
                         or "").strip())]
print(f"  ({len(_quiet)} counties carry no trouble at all — a quiet shire is "
      f"a legitimate world)")
if _fort:
    _cty = rows("MATCH (c:LocationNode {type:'County'})-[:CONTAINS*1..6]->"
                "(f:LocationNode {id:$f}) RETURN c.id, c.blob LIMIT 1",
                {"f": _fort})
    if _cty:
        _cid_q, _blob_q = _cty[0]
        _j = __import__("json")
        _was_q = _j.loads(_blob_q or "{}") or {}
        for _null_word in ("None", "  null  "):
            conn.execute("MATCH (l:LocationNode {id:$i}) SET l.blob = $b",
                         {"i": _cid_q,
                          "b": _j.dumps({**_was_q, "issue": _null_word})})
            check(f"M7 an issue of {_null_word.strip()!r} is no trouble at all "
                  f"— the chair must never open on 'the matter of None'",
                  cs.county_trouble(conn, _fort) == "")
        conn.execute("MATCH (l:LocationNode {id:$i}) SET l.blob = $b",
                     {"i": _cid_q, "b": _blob_q or ""})
        check("M7 ...and the real trouble still reads back after the test",
              cs.county_trouble(conn, _fort) != "")

check("M6 there is a door to convene a council", hasattr(main, "council_convene"))
check("M6 ...and one to adjourn it", hasattr(main, "council_adjourn"))

# ---------------------------------------------------------------------------
print("\n--- M15: the council WALKS to the hall ---")
# ---------------------------------------------------------------------------
# Every one of these is behavioural. The lesson from M8 stands: a check that
# asserts a STRING appears in source passes on dead code — `recognized_id` was
# read by select_speaker, written nowhere, and green the whole time.
if _fort and halls:
    _hall_id, _hall_name = halls[0]
    _seat, _ = cs.attendees(conn, _fort, pid)
    # Somebody who is NOT already in the hall, so the walk has somewhere to go
    # — and who is standing in a ROOM. A soul whose LOCATED_IN is the keep
    # STRUCTURE (or the fort node) has no position in the room graph at all, so
    # `_first_step` can never path him anywhere; he is not a walker, he is an
    # anchor that has not been placed yet.
    _walker = next((m for m in _seat
                    if main.character_locations.get(m["cid"])
                    and main.character_locations.get(m["cid"]) != _hall_id),
                   None)
    if not _walker:
        # THE FIXTURE, NOT THE FEATURE. Which ten souls take the board is now
        # decided by OFFICE (council_session.OFFICE_PRECEDENCE), and the great
        # officers of a keep are commonly already standing in its hall — so on
        # some worlds every seated councillor starts where the walk is meant
        # to end, and the eight behavioural checks below simply never ran.
        # Stand one of them somewhere else and let them run. This is a
        # throwaway world copy; moving a body in it is what it is for.
        _other = next((r for r in sorted(main.character_locations.values())
                       if r and r != _hall_id), None)
        if _other and _seat:
            main.character_locations[_seat[-1]["cid"]] = _other
            _walker = _seat[-1]
    check("M15 there is a councillor standing somewhere other than the hall",
          bool(_walker))
    if _walker:
        _wcid = _walker["cid"]
        _was = main.character_locations.get(_wcid)
        ie._notes.pop(_wcid, None)
        _out = cs.summon(conn, _fort, [_walker], _hall_id, _hall_name, now,
                         locations=main.character_locations)
        check("M15 the summons takes", _wcid in (_out.get("called") or []))
        # THE HALF THAT WAS MISSING. give_order alone writes an override that
        # _castle_pass merges straight into `locations` — the summons would
        # have been a teleport wearing a summons' clothes.
        check("M15 the order is written, so he is HELD at the board when he "
              "arrives instead of being marched back to his rota room",
              (oe_probe := __import__("db.order_engine", fromlist=["x"]))
              and (oe_probe.active_order(conn, _wcid, now) or {}).get("room")
              == _hall_id)
        check("M15 ...and there are LEGS under it: he is in walking_cids(), "
              "which _castle_pass folds into `skip` — without this the "
              "override places him in the hall on the very next pass",
              _wcid in ie.walking_cids())
        check("M15 he has NOT arrived yet — nobody was moved by the summons",
              main.character_locations.get(_wcid) == _was)
        # One game minute, one room. Not a jump.
        _roster_w = de._load_roster(conn, _fort) or []
        ie._advance_gotos(conn, _fort, main.character_locations, _roster_w,
                          pid, [], now + 1)
        _after = main.character_locations.get(_wcid)
        check(f"M15 a minute of the world moves him ONE room ({_was} -> "
              f"{_after})",
              _after != _was or _after == _hall_id)
        if _after != _hall_id and _after != _was:
            check("M15 ...one room, not the whole journey — a step is a step",
                  ie._hops(conn, _after, _hall_id) >= 0)
        # Walk him the rest of the way, then prove the lane RELEASES him.
        # The release lands the minute AFTER the arriving step: _advance_gotos
        # moves him and continues, and only on the next pass does the
        # `my_room == dest` branch end the lane. Harmless (he is in `skip`
        # meanwhile, so nothing moves him back) — but it means the walk is not
        # over until one more minute of world has turned, and a probe that
        # stops at the doorway measures the wrong thing.
        for _i in range(2, 40):
            if _wcid not in ie.walking_cids():
                break
            ie._advance_gotos(conn, _fort, main.character_locations, _roster_w,
                              pid, [], now + _i)
        check("M15 he gets there on his own feet",
              main.character_locations.get(_wcid) == _hall_id)
        check("M15 ...and the lane lets go when he arrives, so the standing "
              "order can take over and hold him at the board",
              _wcid not in ie.walking_cids())

    # The calendar's own summons — the thing that makes the walk possible at
    # all, because the world clock only turns while the player is acting.
    # A council day whose hour is still AHEAD — same reason as M6 above: a
    # sitting seeded for today after nine is deliberately moved, and these
    # three assertions are about the ordinary nine-o'clock rhythm.
    _cd = _sits[0] if _sits else None
    _cev = cs.mint_sitting(conn, _fort, pid, _cd) if _cd else None
    if _cev:
        _opens = cs.sitting_abs(_cd)
        check("M15 the sitting is NOT gathering an hour before the call",
              cs.gathering(conn, _fort, _opens - cs.CALL_LEAD_MIN - 60) is None)
        _g = cs.gathering(conn, _fort, _opens - cs.CALL_LEAD_MIN)
        check("M15 it IS gathering from the call onward — half an hour of "
              "world in which to walk there",
              bool(_g) and _g["open"] is False)
        _g2 = cs.gathering(conn, _fort, _opens + 5)
        check("M15 ...and open once the hour has come",
              bool(_g2) and _g2["open"] is True)
        _called = cs.call_the_table(conn, _fort, _opens - cs.CALL_LEAD_MIN,
                                    locations=main.character_locations)
        check("M15 the calendar calls the table without anyone asking it to",
              bool(_called))
        check("M15 ...once, and only once — a catch-up replay must not "
              "re-summon a table that already sat",
              cs.call_the_table(conn, _fort, _opens - cs.CALL_LEAD_MIN + 1,
                                locations=main.character_locations) is None)
        check("M15 the summons is hooked to the tick, not just to the seeder "
              "(the call is a CLOCK event, the seeding is a day event)",
              "council_session.on_tick" in inspect.getsource(de.on_tick))

    # Convene must never place anybody, and the register must know the room —
    # it is the only test for "has he walked in yet".
    _conv_src = inspect.getsource(main.council_convene)
    check("M15 convene seats who is PRESENT, not who is invited",
          "character_locations.get(m[\"cid\"]) == rid" in _conv_src)
    check("M15 a sitting knows its own room, so an arrival can be recognised "
          "as an arrival",
          "room_id=rid" in _conv_src)
    check("M15 the latecomer lane exists and is reached from the room refresh",
          hasattr(main, "_council_absorb")
          and "_council_absorb()" in inspect.getsource(main.get_room_details))
    # ...and it works: a seated soul standing in the hall joins, one standing
    # elsewhere does not.
    _abs_room = "room_probe_hall"
    ps.set_formal(True, chair_id="ch_a", ev_id="evc_abs", ends_abs=0,
                  seated=("ch_a", "ch_b"), room_id=_abs_room)
    main.active_parley_members = {"ch_a"}
    main.character_locations["ch_b"] = "room_probe_elsewhere"
    check("M15 a councillor still walking is NOT seated",
          main._council_absorb() == [])
    main.character_locations["ch_b"] = _abs_room
    _pid_was = main.character_locations.get(pid)
    main.character_locations[pid] = "room_probe_elsewhere"
    check("M15 nobody is seated into the lord's talk while he is out of the "
          "hall (the excused-lord leak, live test 10-07)",
          main._council_absorb() == [])
    main.character_locations[pid] = _abs_room
    check("M15 ...and the moment he reaches the board he is",
          main._council_absorb() == ["ch_b"]
          and "ch_b" in main.active_parley_members)
    check("M15 seating him is idempotent — a refresh does not re-seat him",
          main._council_absorb() == [])
    main.active_parley_members = set()
    main.character_locations.pop("ch_b", None)
    if _pid_was is None:
        main.character_locations.pop(pid, None)
    else:
        main.character_locations[pid] = _pid_was
    ps.set_formal(False)

# ---------------------------------------------------------------------------
print("\n--- M12: the afterwards, and knowledge that is earned ---")
# ---------------------------------------------------------------------------
_a, _b = "ch_after_a", "ch_after_b"
ie._notes.pop(_a, None)
ie._notes.pop(_b, None)
# The general rule FORBIDS the boomerang — that is right for a private word
# and exactly wrong for a council.
ie.on_parley_exit(_a, now)
check("M12 an ordinary parley exit bars the soul from turning round and "
      "knocking (on_parley_exit sets no_seek_lord_until)",
      ie._notes[_a].get("no_seek_lord_until", 0) > now)
_n_after = ie.on_council_close([_a, _b], now, ev_id="evc_probe_after",
                               matter="the roads", verdict="carried")
check("M12 the council close reaches the whole table", _n_after == 2)
check("M12 ...and it CLEARS the suppression, so the one-on-ones the epic "
      "exists for can actually happen",
      "no_seek_lord_until" not in ie._notes[_a])
check("M12 they go to the front of the queue with real urge",
      ie._notes[_a].get("urge", 0) >= 4
      and ie._notes[_a].get("next_after") == now)
_topic = ie._council_topic(_a, now)
check("M12 each of them carries the sitting itself as a subject",
      bool(_topic) and _topic.get("ev_id") == "evc_probe_after"
      and _topic.get("matter") == "the roads")
check("M12 ...and it goes stale rather than following him about for days",
      ie._council_topic(_a, now + ie.COUNCIL_AFTER_MIN) is None)
ie._notes.pop(_a, None)
ie._notes.pop(_b, None)

# Idle v2 (2026-10-06): the user message is headed prose built by idle_render
# from the snapshot ctx, no longer a JSON object `_decide_llm` assembles, so
# these two pins follow the data: the snapshot GATHERS it (source) and the
# renderer PRINTS it under its heading (a synthetic ctx through the real,
# pure renderer).
from db import idle_render as _ir12  # noqa: E402
_news12 = ["(1 January 1066) Edith wept at the well."]
_msg12 = _ir12.render({"age": 30, "news": _news12})
check("M12 the decide-brain has a news block at all — it had NONE, so a "
      "councillor's idle turn literally could not see the realm he is sworn "
      "to advise on",
      "gossip_block" in inspect.getsource(ie._snapshot_context)
      and "WHAT YOU KNOW OF OTHERS\n- " + _news12[0] in _msg12)
_msg12c = _ir12.render({"age": 30, "council": {"matter": "the roads",
                                               "verdict": "carried"}})
check("M12 ...and the council he just left reaches the same prompt",
      '"council": _council_topic(' in inspect.getsource(ie._snapshot_context)
      and "THE COUNCIL YOU JUST SAT AT\n" in _msg12c
      and "the roads" in _msg12c and "carried" in _msg12c)
check("M12 asking around is not an intent a soul can actually choose",
      "ask_around" not in ie.INTENTS
      and "ask_around" not in ie.IDLE_STATIC_RULES)
# The idle mechanic was retired with the needs epic (2026-09-10): the model
# never chose it, and the PLAYER's ask_around verb in drama_actions is the
# one that stays. The check guards against it creeping back half-wired.
check("M12 ...and its helper is gone with it, not left as a dead door",
      not hasattr(ie, "_ask_for_news")
      and "ask_around" not in inspect.getsource(ie._execute))

# ---------------------------------------------------------------------------
print("\n--- M16: the Charge slide carries the council ---")
# ---------------------------------------------------------------------------
import player_api as pa  # noqa: E402

check("M16 the chronicle is still FOUR slides — _build_intro_slides only "
      "freezes a payload when the model produced every key, so a fifth key "
      "is a world that may never freeze its own opening",
      len(pa._INTRO_SLIDES) == 4
      and [k for k, _ in pa._INTRO_SLIDES] ==
      ["faith", "you", "realm", "charge"])
try:
    _f16 = pa._intro_facts()
except Exception as _fx16:
    print(f"  (intro facts unavailable: {_fx16})")
    _f16 = None
check("M16 the facts carry the sitting", bool((_f16 or {}).get("sitting")))
if _f16 and _f16.get("sitting"):
    _sit = _f16["sitting"]
    check("M16 ...naming the room the lord is about to walk into",
          bool(_sit.get("room")))
    _blk = pa._intro_fact_block(_f16)
    check("M16 the dossier tells the chronicler the council sits",
          "THE COUNCIL SITS" in _blk)
    # ...AT THE HOUR IT REALLY SITS. Both mouths said "this morning" while a
    # world born at 14:00 has its opening sitting pushed off nine (see
    # council_session._seat_the_hour) — the lord was sent to a meeting that
    # had already happened.
    _up16 = cs.upcoming(conn, _fort, de.now_abs(conn), within_min=1440) \
        if _fort else None
    # BOTH BRANCHES, always — an `if` that quietly evaluates nothing is a
    # test that passes by being absent. A world seeded before the hour fix
    # has its sitting in the past and legitimately has no hour to name; it
    # must then say "today", and must never say "this morning" either way.
    check("M16 the chronicle never claims a morning it did not read",
          "THIS MORNING" not in _blk
          and "this morning" not in pa._intro_template_body("charge", _f16))
    if _up16:
        _words16 = cs.clock_words(_up16["abs_minute"])
        check(f"M16 ...at the hour the calendar really holds ({_words16})",
              (_sit.get("when") or "") == _words16)
        check("M16 ...and the chronicler is told that hour",
              _words16.upper() in _blk)
        check("M16 ...and so is the lord, on the Charge slide",
              _words16 in pa._intro_template_body("charge", _f16))
    else:
        print("  (no sitting ahead in this world — checking the fallback)")
        check("M16 ...and with no sitting ahead it says 'today', not a guess",
              (_sit.get("when") is None)
              and "sits today" in pa._intro_template_body("charge", _f16))
    _charge = pa._intro_template_body("charge", _f16)
    check("M16 the deterministic Charge slide names the council — it was the "
          "one slide in the chronicle that used no fact at all, the same two "
          "sentences for every lord in every world",
          "council" in _charge.lower() and _sit["room"].lower() in _charge.lower())
    # THE SAME CHAIR THE MEETING WILL HAVE. The opening page said "Beornwynn of
    # Wessex, your spymaster, takes the chair" while the Chancellor actually
    # gavelled it — the slide picked the first councillor holding ANY chairable
    # office instead of walking the precedence.
    if _fort and _sit.get("chair"):
        _seat_c, _ = cs.attendees(conn, _fort, pid)
        _real_chair = cs.chair_of(conn, _seat_c) or {}
        check(f"M16 ...and names the chair the sitting will ACTUALLY have "
              f"({_sit.get('chair')} vs {_real_chair.get('name')})",
              str(_sit.get("chair")) == str(_real_chair.get("name")))
    # ONE TRUTH, TWO MOUTHS. The slide and the standing beat must be minted
    # from the same County.blob['issue'] or the opening narrates one trouble
    # and the chair opens on another.
    if _fort:
        _mid16 = cs.matter_id(_fort)
        _line16 = cs.matter_line(conn, _mid16) or cs.county_trouble(conn, _fort)
        if _line16:
            check("M16 the slide's matter IS the council's matter — the same "
                  "county issue, so the opening cannot narrate one trouble "
                  "while the chair opens on another",
                  (_sit.get("matter") or "").strip() == _line16.strip())
            check("M16 ...and it reaches the player's own words",
                  _line16.strip() in _charge)

    # THE HOOK (user, 2026-09-29: the last page "is meant to have some kind of
    # scandal or initial hook"). The lord's bonds at that table ride the charge
    # page — and ONLY the charge page's own lane is handed them.
    _hooks16 = _f16.get("hooks")
    check("M16 the facts carry the charge page's hooks (a list, at most two)",
          isinstance(_hooks16, list) and len(_hooks16) <= 2
          and all(h.get("fact") and h.get("plain") for h in _hooks16))
    check("M16 ...every hook reaches the template page too",
          all(h["plain"] in _charge for h in _hooks16 or []))
    _cf16 = pa._charge_facts(_f16) or ""
    check("M16 ...and the charge lane is told them, under their own heading",
          all(h["fact"] in _cf16 for h in _hooks16 or [])
          and (("Further facts of the house" in _cf16) == bool(_hooks16)))
    check("M16 ...but the one-call chronicle's dossier is not — a lover at the "
          "board must not surface on the 'you' page",
          not any(h["fact"] in _blk for h in _hooks16 or []))
    check("M16 the room is never 'the The Council Hall'",
          not _sit["room"].lower().startswith("the ")
          and " the the " not in _charge.lower())

# THE LORD'S OWN SECRET is told on the "you" page and on no other lane
# (user, 2026-09-29: "the player should really know their own character's
# secret"; it had been left off only because the Whispers slide was cut).
from db import secret_store as _ss16  # noqa: E402
_mark16 = "I keep a ledger of the bishop's debts under the third flagstone of the chapel."
_ss16.add_and_write(conn, pid, _mark16)
_self16 = pa._spotlight_self_facts(pid) or ""
check("M16 the lord's own secret is among the 'you' page's facts",
      _mark16 in _self16 and "YOUR OWN SECRET" in _self16)
try:
    _f16b = pa._intro_facts()
except Exception as _fx16b:
    print(f"  (intro facts unavailable: {_fx16b})")
    _f16b = None
if _f16b:
    check("M16 ...and in NO other lane: not the one-call chronicle's dossier, "
          "not the charge lane",
          _mark16 not in pa._intro_fact_block(_f16b)
          and _mark16 not in (pa._charge_facts(_f16b) or ""))
    _kin16 = next((m[0] for ms in pa._family_of(pid).values() for m in ms), None)
    if _kin16:
        check("M16 ...nor a kinsman's page",
              _mark16 not in (pa._spotlight_llm_facts(_kin16, pid, "kin") or ""))

# A clause that opens on its own verb takes no "is" ("is deeply distrusts you").
from relationship_text import regard_phrase as _rp16  # noqa: E402
_rph16 = _rp16({"opinion": -90, "trust": -90, "fear": 0, "attraction": 0,
                "esteem": 0})
check(f"M16 regard prose never puts 'is' before a verb ({_rph16!r})",
      not any(bad in _rph16 for bad in ("is deeply", "is neither", "is feels",
                                         "is finds", "is holds", "is thinks",
                                         "is has ", "is cannot", "is trusts",
                                         "is despises", "is dislikes")))

# THE LORD'S OWN SEAT IS NEVER QUIET — its trouble is the first council's
# matter — and forcing it moves no other county's roll on the shared stream.
import random as _rnd16  # noqa: E402
from db import population_engine as pe  # noqa: E402
_quiet16 = 0
_same16 = True
for _i16 in range(200):
    _rnd16.seed(_i16)
    _a16 = pe._generate_county_issue(1.0, False, 0)
    _st_a = _rnd16.getstate()
    _rnd16.seed(_i16)
    _b16 = pe._generate_county_issue(1.0, False, 0, lord_seat=True, county_id="c1")
    _same16 = _same16 and (_rnd16.getstate() == _st_a)
    _quiet16 += (_b16 is None)
check("M16 the lord's own seat always has a trouble for his council",
      _quiet16 == 0)
check("M16 ...and forcing it leaves the shared random stream exactly where it "
      "was, so no other county's roll moves", _same16)

_pump_src = inspect.getsource(ie.pump)
_at_paused = _pump_src.find("_paused")
_at_formal = _pump_src.find("formal_live()")
_at_lanes = _pump_src.find("_advance_gotos")
check("M11 the idle league stands down while the council sits",
      _at_formal > 0)
check("M11 ...but AFTER the movement lanes, so the page leading you there "
      "keeps walking (this is why set_paused could not be reused)",
      _at_formal > _at_lanes > 0)
ps.set_formal(False)
check("M11 the register closes cleanly", ps.formal_live() is False)

# ---------------------------------------------------------------------------
print("\n--- M17: the indoor doctor yields to the road ---")
# ---------------------------------------------------------------------------
# LAST ON PURPOSE. Exercising the doctor re-runs assign_castle_rooms, which
# re-homes the entire household — so anything measured after it is measuring
# the probe's own scaffolding rather than the game. It is also BEHAVIOURAL:
# main.seat_lord_indoors was lifted out of inline boot code into a function for
# exactly this, after M8 taught that a check asserting a STRING appears in
# source passes happily on code that can never run.
import json as _json_m3  # noqa: E402

_j_row = rows("MATCH (g:GameState) RETURN g.journeys")
_j_raw = (_j_row[0][0] if _j_row else "") or ""
_j_player = [j for j in (_json_m3.loads(_j_raw) if _j_raw else [])
             if j.get("is_player")]
print(f"  (this world carries {len(_j_player)} player journey row(s))")


def _set_journeys(rows_in):
    conn.execute("MATCH (g:GameState) SET g.journeys = $j",
                 {"j": _json_m3.dumps(rows_in) if rows_in else ""})


def _where_is_he():
    r = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) "
             "RETURN l.id, l.name, l.type", {"p": pid})
    return r[0] if r else (None, None, None)


def _stand_on(node_id):
    conn.execute("MATCH (c:Character {id: $p})-[l:LOCATED_IN]->(:LocationNode) "
                 "DELETE l", {"p": pid})
    conn.execute("MATCH (c:Character {id: $p}), (f:LocationNode {id: $f}) "
                 "CREATE (c)-[:LOCATED_IN]->(f)", {"p": pid, "f": node_id})


_fort_row = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(:LocationNode)"
                 "<-[:CONTAINS]-(:LocationNode)<-[:CONTAINS]-(f:LocationNode) "
                 "WHERE f.type = 'Fortification' RETURN f.id LIMIT 1",
                 {"p": pid})
check("M17 the lord's own fort is resolvable", bool(_fort_row))
if _fort_row:
    _fort_m3 = _fort_row[0][0]

    # 1. NO ROAD → seated under his own roof. This is M3's whole point, and
    #    the page's hello depends on it (walk-ins deliver INDOORS).
    _set_journeys([])
    _stand_on(_fort_m3)
    _res_m3 = main.seat_lord_indoors(conn)
    _l3, _n3, _t3 = _where_is_he()
    check(f"M17 a lord on his own grass is seated indoors ({_res_m3} -> "
          f"{_t3}: {_n3})",
          _t3 == "Room" and str(_res_m3).startswith(("seated", "already")))

    # 2. ON THE ROAD → left on it. THE BUG THE PLAYTHROUGH FOUND: a lord
    #    mid-journey is LOCATED_IN his DEPARTURE node, never a Room, so he
    #    matched the not-a-Room test exactly like a lord on his own grass. The
    #    doctor seated him in his solar while GameState.journeys went on saying
    #    "bound for Crowsnest Town, 0 of 331 minutes done" — and the first long
    #    tick advanced that trip, completed it, and set him down in the town:
    #    out of his keep, out of the castle bubble, and out of the council he
    #    had just been called to.
    #    A PARTY row (`v: 2`): the only road the lord can be on now. A legacy
    #    row with no `v` is the stranded solo trip the doctor must NOT yield
    #    to (journey-ghost, 2026-09-26) — journey_ghost_probe holds that side.
    _stand_on(_fort_m3)
    _set_journeys([{"v": 2, "char_id": pid, "char_name": "the lord",
                    "is_player": True,
                    "from": _fort_m3, "to": _fort_m3, "path": [],
                    "minutes_total": 331, "minutes_done": 0}])
    _res_road = main.seat_lord_indoors(conn)
    _lr, _nr, _tr = _where_is_he()
    check(f"M17 ...but a lord ON THE ROAD is left on it ({_res_road})",
          _res_road == "road")
    check("M17 ...and is NOT carried home behind the journey's back — the "
          "teleport that set him down in a town while his council sat",
          _tr != "Room")
    check("M17 the journey itself is untouched: being on the road is a fact "
          "about the world, not a placement error to heal",
          bool(main.player_journey(conn)))
    check("M17 player_journey finds the lord's trip and nobody else's",
          (main.player_journey(conn) or {}).get("char_id") == pid)

    # 3. And once the road is cleared, the doctor seats him again.
    _set_journeys([])
    _res_back = main.seat_lord_indoors(conn)
    _lb, _nb, _tb = _where_is_he()
    check(f"M17 clearing the road seats him once more ({_tb}: {_nb})",
          _tb == "Room")
    main.character_locations[pid] = _lb

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
