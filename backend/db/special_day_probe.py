"""
Special-day probe — the calendar a soul carries in their head.

Pins special_day_line and its wiring into run_dialogue_generation's
volatile THE MOMENT line: the date always rides beside the clock; New
Year's Day, the county faith's feasts and loved ones' birthdays surface
as awareness (never an order to remark); a quiet day says nothing; the
answer is memoized per (soul, day). Also pins the wits speech-law: an
Imbecile's identity spells out HOW dull wits talk instead of trusting
the bare trait word.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 special_day_probe.py
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402
from db import religion, religion_calendar  # noqa: E402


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


CANNED_TURN = ('{"thought": "t", "action": "*Nods.*", '
               '"speech": "Aye.", "stated_facts": [], '
               '"change_clothing": null, "whisper": false, '
               '"transition_to_passive": false, "leave_room": false, '
               '"approve_join": null, "move_to": "none", "order": null}')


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


def prompt_for(npc, player, npcs):
    fake = _FakeClient()
    main.run_dialogue_generation(fake, npc, [], main.conn, [player] + npcs)
    msgs = fake.calls[-1]["messages"]
    sysm = next(m["content"] for m in msgs if m["role"] == "system")
    userm = next(m["content"] for m in msgs if m["role"] == "user")
    return sysm, userm


# ---- 0. The ordinal helper ---------------------------------------------
check("ordinals read as an English tongue would",
      [main._day_ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 31)]
      == ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th",
          "21st", "22nd", "31st"])

# ---- Stage: the player's keep, one servant in the room ------------------
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
           "RETURN c.id LIMIT 1")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
check("player has a fort", bool(fort_id))

from db import roster as _roster  # noqa: E402
members = _roster.fort_roster(main.conn, fort_id, exclude_player=True)
servant = next((m for m in members
                if "Household" in (m.get("roles") or [])
                and not m.get("is_noble")), None)
check("fort has a household servant", servant is not None)

keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room_id = rows(
    "MATCH (n:LocationNode {id: $n})-[:CONTAINS*0..2]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id LIMIT 1", {"n": keep_id})[0][0]

main.conn.execute(
    "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
    {"id": servant["id"]})
move_engine._write_both(pid, room_id)
move_engine._write_both(servant["id"], room_id)
player, npcs = main.fetch_characters(main.conn)
npc = next((n for n in npcs if n["id"] == servant["id"]), None)
check("servant enriched into the scene", npc is not None)

SID = servant["id"]
JAN1 = datetime.date(1066, 1, 1)

# ---- 1. New Year's Day is of note ---------------------------------------
line = main.special_day_line(main.conn, SID, JAN1)
check("jan 1: the day is of note", "THIS DAY IS OF NOTE" in line)
check("jan 1: New Year's Day named", "New Year's Day" in line)
check("jan 1: awareness, not an order",
      "pass unremarked" in line)

# ---- 2. A feast of the county's faith is known --------------------------
faith = religion.county_faith(main.conn, room_id)
from db import religion_catalog as _cat  # noqa: E402
fests = (_cat.get(faith).get("holy_days") or {}).get("festivals") or []
check("county faith carries festivals", bool(fests))
if fests:
    f0 = next((f for f in fests
               if not (f["month"] == 2 and f["day"] == 29)), fests[0])
    fday = datetime.date(1066, f0["month"], f0["day"])
    fline = main.special_day_line(main.conn, SID, fday)
    check("feast day: the feast is named by name", f0["name"] in fline)

# ---- 3. A loved one's birthday is never forgotten -----------------------
kin = next((r for r in rows(
    "MATCH (c:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
    "WHERE coalesce(k.is_dead, false) = false AND k.dob IS NOT NULL "
    "RETURN k.name, k.dob LIMIT 5", {"id": SID})
    + rows(
    "MATCH (k:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
    "WHERE coalesce(k.is_dead, false) = false AND k.dob IS NOT NULL "
    "RETURN k.name, k.dob LIMIT 5", {"id": SID})
    + rows(
    "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(k:Character) "
    "WHERE coalesce(k.is_dead, false) = false AND k.dob IS NOT NULL "
    "RETURN k.name, k.dob LIMIT 5", {"id": SID})
    if not (r[1].month == 2 and r[1].day == 29)), None)
if kin is None:
    # This servant keeps no kin — borrow any soul in the world who does.
    fam = next((r for r in rows(
        "MATCH (c:Character)-[:IS_PARENT_OF]->(k:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(k.is_dead, false) = false AND k.dob IS NOT NULL "
        "RETURN c.id, k.name, k.dob LIMIT 20")
        if not (r[2].month == 2 and r[2].day == 29)), None)
    check("someone in the world has a child with a birthday", fam is not None)
    if fam:
        bline = main.special_day_line(
            main.conn, fam[0], datetime.date(1066, fam[2].month, fam[2].day))
        check("kin birthday: the child is named",
              fam[1] in bline and "was born this day" in bline)
else:
    bline = main.special_day_line(
        main.conn, SID, datetime.date(1066, kin[1].month, kin[1].day))
    check("kin birthday: the loved one is named",
          kin[0] in bline and "was born this day" in bline)

# ---- 4. Your own birthday is yours --------------------------------------
own = rows("MATCH (c:Character {id: $id}) RETURN c.dob", {"id": SID})
own_dob = own[0][0] if own and own[0][0] else None
if own_dob and not (own_dob.month == 2 and own_dob.day == 29):
    oline = main.special_day_line(
        main.conn, SID, datetime.date(1066, own_dob.month, own_dob.day))
    check("own birthday: known and counted",
          "your OWN birthday" in oline and "you turn" in oline)

# ---- 5. A quiet day says nothing -----------------------------------------
own_days = {(own_dob.month, own_dob.day)} if own_dob else set()
for r in rows(
        "MATCH (c:Character {id: $id})-[:IS_PARENT_OF|:MARRIED_TO|:IS_LOVER"
        "|:IS_FRIEND|:BETROTHED_TO]-(k:Character) "
        "WHERE k.dob IS NOT NULL RETURN k.dob", {"id": SID}):
    own_days.add((r[0].month, r[0].day))
for r in rows(
        "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
        "(p)-[:IS_PARENT_OF]->(k:Character) WHERE k.dob IS NOT NULL "
        "RETURN k.dob", {"id": SID}):
    own_days.add((r[0].month, r[0].day))
quiet = None
for day in range(2, 28):
    d = datetime.date(1066, 3, day)
    if (3, day) in own_days:
        continue
    if religion_calendar.feasts_on(d):
        continue
    quiet = d
    break
check("found a quiet day to test", quiet is not None)
if quiet:
    check("quiet day: not a word", main.special_day_line(
        main.conn, SID, quiet) == "")

# ---- 6. Memoized per (soul, day) -----------------------------------------
check("memoized: the day's answer holds",
      (SID, JAN1.toordinal()) in main._SPECIAL_DAY_MEMO
      and main.special_day_line(main.conn, SID, JAN1) == line)

# ---- 6b. THE DAYS AHEAD: the soul's own coming week (2026-10-11) ---------
_wd = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
       "Sunday")
if fests:
    ahead_day = fday - datetime.timedelta(days=3)
    aline = main.days_ahead_line(main.conn, SID, ahead_day)
    check("days ahead: a feast three days on is named, with its weekday",
          "THE DAYS AHEAD" in aline and f0["name"] in aline
          and f"on {_wd[fday.weekday()]}" in aline)
    tline = main.days_ahead_line(main.conn, SID,
                                 fday - datetime.timedelta(days=1))
    check("days ahead: the eve of a feast says tomorrow",
          f"the feast of {f0['name']} falls tomorrow" in tline)
    check("days ahead: the feast day itself is not 'ahead'",
          f"the feast of {f0['name']} falls"
          not in main.days_ahead_line(main.conn, SID, fday))
_kin_ahead = kin if kin is not None else None
if _kin_ahead is not None:
    kday = datetime.date(1066, _kin_ahead[1].month, _kin_ahead[1].day)
    kline = main.days_ahead_line(main.conn, SID,
                                 kday - datetime.timedelta(days=2))
    check("days ahead: a loved one's birthday two days on is named",
          _kin_ahead[0] in kline and "turns" in kline)
check("days ahead: never more than DAYS_AHEAD_MAX notes",
      all(len(main.days_ahead_notes(main.conn, SID,
                                    JAN1 + datetime.timedelta(days=i)))
          <= main.DAYS_AHEAD_MAX for i in range(0, 60, 3)))
# The council only for a SWORN councillor; 1066-01-07 is a Sunday, so the
# Monday sitting is "tomorrow".
_sworn = rows("MATCH (c:Character) WHERE c.council_of IS NOT NULL AND "
              "c.council_of <> '' AND coalesce(c.is_dead, false) = false "
              "RETURN c.id ORDER BY c.id LIMIT 1")
check("someone in the world sits on a council", bool(_sworn))
if _sworn:
    _sun = datetime.date(1066, 1, 7)
    check("days ahead: a councillor knows the council sits tomorrow",
          "your lord's council sits tomorrow at nine"
          in main.days_ahead_line(main.conn, _sworn[0][0], _sun))
_sid_sworn = rows("MATCH (c:Character {id: $id}) RETURN c.council_of",
                  {"id": SID})
if not (_sid_sworn and _sid_sworn[0][0]):
    check("days ahead: a servant who does not sit hears no council date",
          "council" not in main.days_ahead_line(
              main.conn, SID, datetime.date(1066, 1, 7)))

# ---- 7. The prompt carries the calendar ----------------------------------
if npc:
    main.conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                      {"d": JAN1})
    _, userm = prompt_for(npc, player, npcs)
    check("prompt: the date rides beside the clock",
          "the 1st of January in the year 1066" in userm)
    check("prompt: the special day rides the volatile side",
          "THIS DAY IS OF NOTE" in userm and "New Year's Day" in userm)
    if fests:
        main.conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                          {"d": fday - datetime.timedelta(days=3)})
        _, userm_a = prompt_for(npc, player, npcs)
        check("prompt: the days ahead ride the volatile side",
              "THE DAYS AHEAD" in userm_a and f0["name"] in userm_a)

    if quiet:
        main.conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                          {"d": quiet})
        _, userm_q = prompt_for(npc, player, npcs)
        check("prompt: quiet day still tells the date",
              f"of March in the year 1066" in userm_q)
        check("prompt: quiet day claims no note",
              "THIS DAY IS OF NOTE" not in userm_q)

    # ---- 8. Dull wits get their speech spelled out -----------------------
    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $t",
        {"id": SID, "t": ["Imbecile"]})
    player2, npcs2 = main.fetch_characters(main.conn)
    npc2 = next((n for n in npcs2 if n["id"] == SID), None)
    sysm2, _ = prompt_for(npc2, player2, npcs2)
    check("imbecile: the wits law leads the voice",
          "YOUR WITS" in sysm2 and "you are an imbecile" in sysm2)

    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $t",
        {"id": SID, "t": ["Unintelligent"]})
    player3, npcs3 = main.fetch_characters(main.conn)
    npc3 = next((n for n in npcs3 if n["id"] == SID), None)
    sysm3, _ = prompt_for(npc3, player3, npcs3)
    check("unintelligent: the milder law", "slow-witted" in sysm3)

    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.visible_traits = $t",
        {"id": SID, "t": ["Intelligent"]})
    player4, npcs4 = main.fetch_characters(main.conn)
    npc4 = next((n for n in npcs4 if n["id"] == SID), None)
    sysm4, _ = prompt_for(npc4, player4, npcs4)
    check("bright wits: no law needed", "YOUR WITS" not in sysm4)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
