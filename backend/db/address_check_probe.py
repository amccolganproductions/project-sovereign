"""
Address-wish probe — the player's spoken wish must reach the prompt's tail.

Pins the address_pref -> _style_line -> ADDRESS CHECK wiring in
run_dialogue_generation: with no wish stored a servant's prompt tail carries
the gender-derived style line; with a wish stored it quotes the player's own
words instead (and the absolute NEVER-line is gone); cleared, the default
returns. Also pins that do='address' survives order validation.

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 address_check_probe.py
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


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402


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

# Materialize the keep so both bodies stand in a real room.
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

from db import address_pref as ap  # noqa: E402
from db import name_knowledge as _nk  # noqa: E402

# THE SERVANT MUST RECOGNISE THE PLAYER, or none of the wish assertions below
# can pass: a standing wish is only surfaced to someone who knows whose wish it
# is (main.run_dialogue_generation gates it on perceived_player). The probe
# used to drop an unacquainted household member in front of the lord and then
# assert that they honoured his request about his own name.
if npc:
    _nk.ensure_schema(main.conn)
    main.ensure_has_met(main.conn, npc["id"], pid)
    _nk.ensure_knows_name(main.conn, npc["id"], pid, "probe", 100)
    check("servant recognises the player",
          _nk.perceived_player(main.conn, npc["id"], player)["known"])

    pgender = str(player.get("gender") or "")
    default_bit = ("'my lord' / 'm'lord'" if pgender == "Male"
                   else "'my lady' / 'm'lady'")

    # ---- 1. No wish: the gender default rides the tail -----------------
    ap.clear_wish(main.conn, npc["id"])
    sysm, userm = prompt_for(npc, player, npcs)
    # THE ROUTINE HONORIFIC TAIL IS RETIRED. It restated rule 2c and the
    # station block a third time, in drilled-negative form ("NEVER 'm'lady',
    # not once"), which read as a tic at the table. The station block still
    # names the one right form; fix_misaddress still corrects a slip after the
    # fact. Only a STANDING WISH earns the tail now.
    check("no routine ADDRESS CHECK tail", "ADDRESS CHECK" not in userm)
    check("default: gender style line in the station block",
          default_bit in sysm)
    check("default: no drilled negative anywhere",
          "not once" not in sysm + userm)
    check("default: no standing wish spoken",
          "STANDING WISH ON ADDRESS" not in sysm + userm)

    # ---- 2. Wish stored: the player's words replace the absolute -------
    WISH = "Call me Aldous when we are alone, none of this m'lord."
    ap.set_wish(main.conn, npc["id"], WISH, player["id"], 100)
    sysm2, userm2 = prompt_for(npc, player, npcs)
    tail2 = userm2.split("HOW THEY WOULD BE ADDRESSED")[-1]
    check("wish: still earns a tail", "HOW THEY WOULD BE ADDRESSED" in userm2)
    check("wish: quoted at the tail", WISH in tail2)
    check("wish: no drilled negative", "not once" not in tail2)
    check("wish: judgment left to the servant", "judgment" in tail2)
    check("wish: third parties still addressed properly",
          "Address other nobles properly" in tail2)
    # 11-09: the wish is printed ONCE (the tail); the station block carries no
    # style line while it stands (neither the wish nor the contradicting
    # my-lord line).
    check("wish: printed once, not in the station block",
          (sysm2 + userm2).count(WISH) == 1 and WISH not in sysm2
          and "STANDING WISH ON ADDRESS" not in sysm2 + userm2)
    check("wish: the plain my-lord/my-lady style line is not printed",
          default_bit not in sysm2)

    # ---- 3. Cleared: the default returns --------------------------------
    ap.clear_wish(main.conn, npc["id"])
    _, userm3 = prompt_for(npc, player, npcs)
    _, userm3 = userm3, userm3  # (userm3 unused for the tail now)
    _sys3, userm3b = prompt_for(npc, player, npcs)
    check("cleared: the wish tail is gone",
          "HOW THEY WOULD BE ADDRESSED" not in userm3b
          and WISH not in _sys3 + userm3b)
    check("cleared: gender style line returns to the station block",
          default_bit in _sys3)

    # ---- 4. Rule text present on the cached side ------------------------
    # The deed channel (2026-09-27): a form-of-address wish is a COMMAND
    # chip the player arms; it reaches the soul as A WORD PUT TO YOU, and the
    # model's own `order` key stays null.
    check("rule 7c names a form of address as a word put to you",
          "to address them otherwise" in sysm2)
    check("the order key is gone: a command chip carries it",
          '"order": null' not in sysm2)
    check("4b say-it-do-it on the cached side",
          "agreeing in speech without the act" in sysm2)
    check("1d no-repeat on the cached side",
          "Never repeat a gesture, reaction" in sysm2)
    # The mature-fiction licence moved OFF the opening and into rule 12,
    # beside the no-time-skip law. What opens the prompt now is what the soul
    # is free to DO.
    check("mature framing carried at rule 12",
          "time-skip" in sysm2 and "Unsanitized" in sysm2)
    check("opening frames the life, not the licence",
          "lived-in" in sysm2.split("</role_and_tone>")[0])
    check("10b lord's word on the cached side",
          "Lord's Weight" in sysm2)
    check("old defer-line retired",
          "they wait to be addressed" not in sysm2)
    check("old anti-sycophancy shout retired",
          "NOT a passive chatbot" not in sysm2)
    # 65e6224 folded the STANCE / REALITY tail into the JSON 'thought' key's
    # description (the model wrote "STANCE: ... REALITY: ..." labelled
    # answers), so the nudge is pinned THERE and the labelled tail stays gone.
    whole2 = sysm2 + "\n" + userm2
    check("stance nudge rides the thought key",
          "meet what was just said (never speaking for them)" in whole2)
    check("old labelled STANCE / REALITY tail retired",
          "(1) STANCE" not in whole2 and "(2) REALITY" not in whole2)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print(f"  FAILED: {f}")
    sys.exit(1)
