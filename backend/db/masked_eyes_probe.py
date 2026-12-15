"""
Masked-eyes probe — the people in the room a soul can actually SEE.

A castle room holds more bodies than it holds SHEETS: common staff live as
LOD placeholders until someone deals with them. `/api/room` has always shown
them (the player sees five figures about the solar and can right-click any
of them), but the dialogue prompt was built from `fetch_characters` and
`get_known_facts_about_others`, which both filter `is_placeholder = false`.
So the soul the player was talking to was told about the two or three
MATERIALIZED people present and nobody else — ask a lady-in-waiting who is
in the room with her and she would honestly answer "no one, my lord" with
five servants at her elbow.

Pins db/masked_presence (the one door both the room payload and the prompt
now read) and the station rule that goes with it: a handmaid whose roles
read ['Resident', 'Household', 'Handmaid'] must never be introduced as a
"Resident" — she was, and the lady she served told the lord to his face that
her handmaid was "a lady of this house".

Runs on a COPY of the world (never the live file):
    powershell -ExecutionPolicy Bypass -File backend\\db\\run_probe.ps1 masked_eyes_probe.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probe.ps1 "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import masked_presence as mp  # noqa: E402 — pure, safe before boot

PASSED, FAILED = [], []


def check(name, cond):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name)


# ---------------------------------------------------------------------------
# 1. The pure rules — no world needed.
# ---------------------------------------------------------------------------
check("station_role skips the container roles",
      mp.station_role(["Resident", "Household", "Handmaid"]) == "Handmaid")
check("station_role keeps a real station first",
      mp.station_role(["Lady-in-waiting", "Household"]) == "Lady-in-waiting")
check("station_role ignores Player/Liege brackets",
      mp.station_role(["Player", "Resident", "Steward"]) == "Steward")
check("station_role falls back when there is nothing else",
      mp.station_role(["Resident", "Household"], "servant") == "servant")
check("station_role tolerates None", mp.station_role(None) == "servant")
check("article_for consonant", mp.article_for("page") == "A")
check("article_for vowel", mp.article_for("usher") == "An")
check("prompt_lines carry the duty",
      mp.prompt_lines([{"label": "A page", "activity": "On watch"}])
      == ["  * A page, on watch"])
check("prompt_lines survive a soul with no duty",
      mp.prompt_lines([{"label": "A page", "activity": None}])
      == ["  * A page"])
check("body_phrases read lowercase mid-sentence",
      mp.body_phrases([{"label": "A page", "activity": None}])[0]
      .startswith("a page: "))

# ---------------------------------------------------------------------------
# 2. The world: a room with both kinds of body in it.
# ---------------------------------------------------------------------------
import main  # noqa: E402  — boots the world copy exactly as uvicorn would
import move_engine  # noqa: E402


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


class _FakeMsg:
    def __init__(self, c):
        self.content = c
        self.reasoning_content = ""


class _FakeChoice:
    def __init__(self, c):
        self.message = _FakeMsg(c)


class _FakeResp:
    def __init__(self, c):
        self.choices = [_FakeChoice(c)]


CANNED = ('{"thought": "…", "action": "*She nods.*", "speech": "Aye.", '
          '"stated_facts": [], "change_clothing": null, "whisper": false, '
          '"transition_to_passive": false, "leave_room": false, '
          '"approve_join": null, "move_to": "none"}')


class _FakeCompletions:
    def __init__(self, log):
        self.log = log

    def create(self, **kw):
        self.log.append(kw)
        return _FakeResp(CANNED)


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = _FakeCompletions(self.calls)


pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id")[0][0]
from db import noble_travel  # noqa: E402
fort_id = noble_travel._fort_of(pid)
check("player has a fort", bool(fort_id))

# Interiors are LAZY — stand in the keep so it has real rooms and a staffed
# household to draw from.
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name", {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
check("fort has a keep", keep_id is not None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))
room = main.character_locations.get(pid)
check("the player stands in a room", bool(room))

# The two kinds of body. Placeholders: household staff of this keep, still
# unminted. Named: any materialized soul, given a servant's role list so the
# station rule has something to get wrong.
staff = rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
    "WHERE coalesce(c.is_placeholder, false) = true "
    "AND coalesce(c.is_dead, false) = false RETURN c.id, c.roles LIMIT 60")
masked_ids = [s[0] for s in staff
              if mp.station_role(s[1] or [], None) is not None][:3]
check("the keep has unminted staff to stand about", len(masked_ids) >= 1)

named = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_placeholder, false) = false "
    "AND coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, c.name LIMIT 20")
speaker_id, speaker_name = named[0]
maid_id, maid_name = named[1]
main.conn.execute(
    "MATCH (c:Character {id: $id}) "
    "SET c.roles = ['Resident', 'Household', 'Handmaid']", {"id": maid_id})
# The speaker must KNOW her, or the fog masks her into a descriptor and the
# station line never gets a chance to be wrong (name_knowledge, not this).
main.ensure_has_met(main.conn, speaker_id, maid_id)
from db import name_knowledge as _nk  # noqa: E402
_nk.ensure_knows_name(main.conn, speaker_id, maid_id, "probe", 0)
_nk.ensure_knows_name(main.conn, maid_id, speaker_id, "probe", 0)

# The stage is empty but for the cast: masked_in_room caps at 8 bodies (sorted
# by cid), and a crowded keep room (northwatchmoor) already holds more than 8
# placeholders, which cut the cast off - a HARNESS assumption, not a defect.
_elsewhere = rows(
    "MATCH (r:LocationNode) WHERE r.type = 'Room' AND r.id <> $r "
    "RETURN r.id ORDER BY r.id", {"r": room})[0][0]
for cid, rm in list(main.character_locations.items()):
    if rm == room and cid != pid and cid not in masked_ids \
            and cid not in (speaker_id, maid_id):
        move_engine._write_both(cid, _elsewhere)

for cid in [speaker_id, maid_id] + masked_ids:
    move_engine._write_both(cid, room)

# --- the door itself ------------------------------------------------------
masked = mp.masked_in_room(main.conn, room, main.character_locations)
print("\nmasked_in_room says:")
for m in masked:
    print(f"   {m['label']:22} role={m['role']:18} activity={m['activity']}")
check("every unminted body in the room is seen",
      set(masked_ids) <= {m["cid"] for m in masked})
check("minted souls are NOT masked",
      not any(m["cid"] in (speaker_id, maid_id) for m in masked))
check("a masked body carries its station, never a container role",
      all(m["role"] not in mp.CONTAINER_ROLES for m in masked))
check("the limit is honoured",
      len(mp.masked_in_room(main.conn, room, main.character_locations,
                            limit=1)) == 1)
check("an empty room masks nobody",
      mp.masked_in_room(main.conn, "loc_nowhere_at_all",
                        main.character_locations) == [])
check("a sneaking body is vetoed",
      not any(m["cid"] == masked_ids[0] for m in mp.masked_in_room(
          main.conn, room, main.character_locations,
          sneak_hidden=lambda c: c == masked_ids[0])))

# --- the room payload the PLAYER is shown ---------------------------------
payload = main.get_room_details()
shown = {n["id"] for n in payload["npcs"]}
check("the player is shown the masked staff as wisps",
      set(masked_ids) <= shown)
check("a masked wisp wears a livery descriptor, not a name",
      all(n["name"].lower().startswith(("a ", "an "))
          for n in payload["npcs"] if n["id"] in masked_ids))

# --- the prompt the SPEAKER is given --------------------------------------
player, npcs = main.fetch_characters(main.conn)
all_chars = [player] + npcs
speaker = next((n for n in npcs if n["id"] == speaker_id), None)
maid = next((n for n in npcs if n["id"] == maid_id), None)
check("the speaker is in the scene", speaker is not None)
check("the handmaid's role_desc names her station, not 'Resident'",
      maid is not None and "Handmaid" in (maid.get("role_desc") or ""))

main.active_parley_members = {pid, speaker_id}
fake = _FakeClient()
main.run_dialogue_generation(fake, speaker, [], main.conn, all_chars)
msgs = fake.calls[-1]["messages"]
sysm = next(m["content"] for m in msgs if m["role"] == "system")
userm = next(m["content"] for m in msgs if m["role"] == "user")
sec2 = (userm.split("SECTION 2: CHARACTERS PRESENT IN THE ROOM", 1)[-1]
        .split("SECTION 0.95:", 1)[0].split("Those present,", 1)[0])
bodies = (userm.split("BODIES AROUND YOU", 1)[-1].split("\n", 1)[0]
          if "BODIES AROUND YOU" in userm else "")

print("\n--- the tail of SECTION 2 ---")
print(sec2[-700:])
print("\n--- BODIES AROUND YOU ---\nBODIES AROUND YOU" + bodies)

check("SECTION 2 names the livery folk",
      "known by livery" in sec2)  # header reworded 2026-11-10 (prompt shortening): "Household folk present (known by livery/work, not name):"
check("SECTION 2 lists each masked body",
      all(any(m["label"] in ln for ln in sec2.splitlines())
          for m in masked))
check("SECTION 2 says they have ears", "see and hear what passes" in sec2)
# Her line in SECTION 2 is a full dossier header when the talk cares about
# her ("- About X (Handmaid):") and a one-line roster entry when it does not
# ("  * X: Handmaid — Opinion: …"). Either way the STATION must be what the
# speaker is told; 'Resident' is the bug.
_maid_lines = [ln for ln in sec2.splitlines() if maid_name in ln]
print("\n--- how the speaker is told of her ---")
for ln in _maid_lines[:3]:
    print("   " + ln.strip()[:160])
check("SECTION 2 introduces the handmaid by her station",
      any("Handmaid" in ln for ln in _maid_lines))
check("SECTION 2 never introduces her as a 'Resident'",
      not any(f"{maid_name} (Resident)" in ln or f"{maid_name}: Resident" in ln
              for ln in _maid_lines))
check("BODIES AROUND YOU carries the masked bodies",
      all(m["label"][:1].lower() + m["label"][1:] + ":" in bodies
          for m in masked))
check("BODIES AROUND YOU still carries the named ones",
      # a bound attendant now carries whom she serves before the colon (11-22)
      f"{maid_name}:" in bodies or f"{maid_name} (" in bodies)
check("the masked bodies stand somewhere real",
      "standing" in bodies or "seated" in bodies or "lying" in bodies)

# --- Fix 7: an unmet non-placeholder soul in the room is masked in BODIES
#     AROUND YOU, PRESENT WITHIN EARSHOT, and Those present [cN] too ---------
import datetime as _dt  # noqa: E402
from db import placeholder_generator as _pg  # noqa: E402
stranger_id = "ch_probe_me_unmet"
stranger_name = "Gwerful Atwood"
if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": stranger_id}):
    _pg.insert_placeholder_char(
        main.conn, stranger_id, stranger_name, _dt.date(1042, 5, 10),
        "Female", is_noble=False, roles=["Resident"])
    main.conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
        {"id": stranger_id})
move_engine._write_both(stranger_id, room)
player2, npcs2 = main.fetch_characters(main.conn)
all_chars2 = [player2] + npcs2
speaker2 = next((n for n in npcs2 if n["id"] == speaker_id), None)
fake2 = _FakeClient()
main.run_dialogue_generation(fake2, speaker2, [], main.conn, all_chars2)
msgs2 = fake2.calls[-1]["messages"]
sysm2 = next(m["content"] for m in msgs2 if m["role"] == "system")
userm2 = next(m["content"] for m in msgs2 if m["role"] == "user")
sec2_2 = (userm2.split("SECTION 2: CHARACTERS PRESENT IN THE ROOM", 1)[-1]
          .split("SECTION 0.95:", 1)[0].split("Those present,", 1)[0])
bodies2 = (userm2.split("BODIES AROUND YOU", 1)[-1].split("\n", 1)[0]
           if "BODIES AROUND YOU" in userm2 else "")
earshot2 = (userm2.split("PRESENT WITHIN EARSHOT", 1)[-1].split("\n", 1)[0]
            if "PRESENT WITHIN EARSHOT" in userm2 else "")
deeds_ppl2 = (userm2.split("Those present, each with the id your deeds use:", 1)[-1]
              .split("\n", 1)[0]
              if "Those present, each with the id your deeds use:" in userm2 else "")

check("unmet bystander is masked in SECTION 2",
      stranger_name not in sec2_2 and "A woman" in sec2_2)
check("unmet bystander is masked in BODIES AROUND YOU",
      stranger_name not in bodies2 and "A woman:" in bodies2)
check("unmet bystander is masked in PRESENT WITHIN EARSHOT",
      stranger_name not in earshot2 and "A woman" in earshot2)
check("unmet bystander is masked in Those present [cN] while keeping an id",
      stranger_name not in deeds_ppl2 and "A woman [c" in deeds_ppl2)
check("met handmaid stays named in BODIES AROUND YOU and Those present [cN]",
      (f"{maid_name}:" in bodies2 or f"{maid_name} (" in bodies2)
      and f"{maid_name} [c" in deeds_ppl2)

print(f"\nprompt: system {len(sysm)} chars, user {len(userm)} chars")
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
