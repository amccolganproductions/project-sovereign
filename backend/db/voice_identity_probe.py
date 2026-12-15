"""
Voice identity probe — WHO the player knows in the dark (doors epic WP4).

The user's decision (2026-09-28): "In a pitch black room, it hides who the
other person you are speaking to is until they say their name. I think this
should change to a similar rule: you don't know who it is until they say
something, then you either recognise their voice and can open their dossier
as normal. But things like appearance and clothing remain foggy."

So one mask became two (main.sight_masked / main.identity_masked). Pins, on
the REAL paths (main.get_room_details, main.masked_turn_name, the dossier
endpoint player_api.character_dossier, name_knowledge's turn scan and its
line-hook, name_knowledge.perceived_player):

  V1  by day, in a lit room, both masks are false;
  V2  in a pitch room a soul he knows and has met is sight- AND identity-
      masked; the roster ships silhouette/unidentified true; the dossier
      asked for by NAME (no `via`: the house panel) opens from memory with
      nothing of today's sight (a refusal there would name the shape), and
      asked for FROM THE SHAPE (`via=scene`: the figure, the rail card, the
      NPC menu) is refused 409 TOO_DARK_TO_MAKE_OUT (doors review
      2026-09-28) — until he identifies her (V4, V5);
  V3  a line voiced by someone else, or heard by no ear of his, or all stage
      direction, identifies nobody;
  V4  after she speaks one line he hears: identity unmasked (turn name,
      roster name, unidentified false), sight still masked (silhouette true,
      no dress, no bearing); the dossier answers — her name, with today's
      clothing and bearing blank and no live read of her face;
  V5  an UNMET soul who speaks stays unidentified (her voice is a stranger's)
      until her name is heard — then she is identified;
  V6  leaving the room forgets the voices heard in it (voice_heard), and she
      is a nameless shape again on return;
  V7  mark_unseen masks SIGHT for a soul in a lit adjacent room (and through
      an open door she is a shape); a voice he knows identifies her; the
      mark released, she is seen again;
  V8  player_heard_by gates the NPC-side mask for an UNSEEN soul only: until
      she hears the player speak she perceives him as nobody she can place;
      once she has, the ordinary gate decides; a soul who is not unseen is
      never touched by it.

Deterministic, NO_LLM, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe voice_identity_probe
"""
import datetime
import os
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
import player_api  # noqa: E402
import world_clock  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import bulk_reads  # noqa: E402
from db import door_locks  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import noble_travel  # noqa: E402
from db import physique  # noqa: E402
from db import placeholder_generator  # noqa: E402
from db import sneak_state  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402
from db import unseen  # noqa: E402

conn = main.conn
LABEL = main.DARK_FIGURE_LABEL


def rows(q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def set_clock(d, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                 "g.current_time = $t", {"d": d, "t": int(minute)})
    ls.clear_caches()
    main._DARK_VIEW["key"] = None


def entry_of(payload, cid):
    return next((n for n in payload.get("npcs") or [] if n["id"] == cid), None)


def dossier(cid, via=None):
    """(status, payload-or-detail) from the real endpoint function. `via`
    as the client passes it: "scene" from a body or a speaker, None from a
    name (the house panel)."""
    try:
        return 200, player_api.character_dossier(cid, via=via)
    except HTTPException as exc:
        return exc.status_code, exc.detail


def tick():
    return world_clock.tick_index(conn)


def speak(cid, words, listeners):
    """A line VOICED by `cid` through the one choke point the turn uses."""
    nk.scan_text_for_names(conn, nk.strip_narration(words), [], listeners,
                           tick(), voiced=[(cid, words)])


# ---------------------------------------------------------------------------
# The stage: the player's keep, one of its chambers (no kept fire, a window),
# a soul he knows and has met, and a soul he has never met nor heard named.
# ---------------------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
player = {"id": pid, "name": pname, "role_desc": "a noble"}
fort_id = noble_travel._fort_of(pid)
check("setup: the player has a fort", bool(fort_id))
keep_rows = rows(
    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
    {"f": fort_id})
keep_id = next((k[0] for k in keep_rows if "Keep" in (k[1] or "")),
               keep_rows[0][0] if keep_rows else None)
check("setup: the fort has a keep", keep_id is not None)
main.travel_to_room(main.TravelRequest(room_id=keep_id))

_d = datetime.date(1066, 12, 1)
NIGHT_DATE = min((_d + datetime.timedelta(days=i) for i in range(30)),
                 key=world_clock.moon_illum)
NIGHT_MIN = 23 * 60 + 30
DAY_DATE, DAY_MIN = datetime.date(1066, 6, 21), 12 * 60

keep_rooms = [r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"s": keep_id})]
room, room_fittings = None, []
for rid in keep_rooms:
    role, kind, z, nm, bed = ls._room_meta(conn, rid)
    cls = ls.schedule_class(role, kind, nm, bedroom=bed)
    aperture, outdoor = ls.room_aperture(role, kind, z)
    if outdoor or aperture <= 0 or cls not in ("chamber", "common", "sacred"):
        continue
    fl = ls.room_lights(conn, rid)
    if any(ls.is_kept_fire(f[1]) for f in fl):
        continue
    lamps = [f for f in fl if ls.is_lightable(f[1])]
    if room is None or (lamps and not room_fittings):
        room, room_fittings = rid, lamps
    if room_fittings:
        break
check("setup: a keep room with no kept fire", room is not None)
elsewhere = next((r for r in keep_rooms if r != room), None)

known_rows = rows(
    "MATCH (p:Character {id: $p})-[:KNOWS_NAME]->(c:Character) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id, c.name, c.roles "
    "ORDER BY c.id", {"p": pid})
named_ids = {r[0] for r in known_rows}
met = {r[0] for r in rows(
    "MATCH (p:Character {id: $p})-[:HAS_MET]-(c:Character) RETURN c.id",
    {"p": pid})}
known = [r for r in known_rows if r[0] in met
         and "Guard" not in " ".join(r[2] or [])
         and nk._name_pattern(r[1]) is not None]
all_live = rows(
    "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id, c.name, c.roles ORDER BY c.id")
_fam = bulk_reads.family_set(conn, pid, [r[0] for r in all_live])
strangers = [r for r in all_live if r[0] not in named_ids and r[0] not in met
             and r[0] not in _fam
             and "Guard" not in " ".join(r[2] or [])
             and nk._name_pattern(r[1]) is not None]
if not strangers:
    # Pristine unplayed worlds hold no enriched commoners outside the lord's
    # named household (nobles are seeded via heraldry; townsfolk remain
    # placeholders until met in play). Mint one adult non-guard stranger on the
    # copy, anchored outside the keep so presence_seed never re-homes him.
    _taken_names = {r[1] for r in all_live if r[1]}
    _str_name = next(
        (n for n in ("Oswin Thatcher", "Cerdic Wainscot",
                     "Leofric Haystack", "Dunstan Cooper")
         if n not in _taken_names and nk._name_pattern(n) is not None),
        "Oswin Thatcher",
    )
    _str_cid = "ch_probe_voice_stranger"
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": _str_cid}):
        placeholder_generator.insert_placeholder_char(
            conn, _str_cid, _str_name, datetime.date(1038, 5, 14), "Male",
            is_noble=False, roles=["Resident", "Miller"],
            religion_id=physique.SECULAR)
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.is_placeholder = false",
            {"id": _str_cid})
        _vloc = rows(
            "MATCH (l:LocationNode) WHERE l.type IN ['Village', 'Settlement'] "
            "RETURN l.id ORDER BY l.id LIMIT 1")
        if _vloc:
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:LOCATED_IN]->(l)",
                {"c": _str_cid, "l": _vloc[0][0]})
    all_live = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.is_placeholder, false) = false "
        "AND NOT 'Player' IN c.roles RETURN c.id, c.name, c.roles ORDER BY c.id")
    _fam = bulk_reads.family_set(conn, pid, [r[0] for r in all_live])
    strangers = [r for r in all_live if r[0] not in named_ids and r[0] not in met
                 and r[0] not in _fam
                 and "Guard" not in " ".join(r[2] or [])
                 and nk._name_pattern(r[1]) is not None]
check("setup: a soul he knows and has met", bool(known))
check("setup: a soul he has never met nor heard named", bool(strangers))

# Night, every fitting out, everyone else sent next door.
set_clock(NIGHT_DATE, NIGHT_MIN)
for aid, _nm, _b in room_fittings:
    ls.set_asset_lit(conn, aid, False, by="player")


# Souls the keep owns who stand OUTSIDE its rooms (a placeholder never
# seeded, a named soul on the grounds): presence_seed reads them as "unplaced"
# and re-runs the castle pass on EVERY roster call, which walks the staged pair
# out of the room by the schedule. A fort whose household is wholly seated
# never does; a bigger newer keep is not, so the harness seats them next door.
_strays = [r[0] for r in rows(
    "MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
    "WHERE c.id <> $p RETURN c.id", {"s": keep_id, "p": pid})]


def stage(*cids):
    for c in _strays:
        if main.character_locations.get(c) not in keep_rooms:
            main.character_locations[c] = elsewhere
    for c, r in list(main.character_locations.items()):
        if r == room and c != pid and c not in cids:
            main.character_locations[c] = elsewhere
    main.character_locations[pid] = room
    for c in cids:
        main.character_locations[c] = room
    main._DARK_VIEW["key"] = None
    return main.player_dark_view(pid)


# A pair nobody carries a light in beside (no one on watch after dark).
npc = stranger = None
for k in known[:12]:
    for s in strangers[:12]:
        if stage(k[0], s[0]).get("dark"):
            npc, stranger = k, s
            break
    if npc:
        break
check("setup: the pair stands in a room that stays dark", npc is not None)
if npc is None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    sys.exit(1)
npc_id, npc_name = npc[0], npc[1]
str_id, str_name = stranger[0], stranger[1]
with main._DARK_LOCK:
    main.dark_identified.clear()
    main.voice_heard.clear()

# A bearing to hide: she is tipsy tonight.
try:
    tte.add_temp_trait(conn, npc_id, "Tipsy", 600, tick(), source="probe")
except Exception as exc:
    print(f"NOTE the bearing could not be set: {exc}")

# ---------------------------------------------------------------------------
# V1 — a lit room: both masks false.
# ---------------------------------------------------------------------------
set_clock(DAY_DATE, DAY_MIN)
stage(npc_id, str_id)
_lvl = (main.player_dark_view(pid).get("light") or {}).get("level")
if ls.at_least(_lvl, "dim"):
    check("V1 by day she is not sight-masked", not main.sight_masked(pid, npc_id))
    check("V1 by day she is not identity-masked",
          not main.identity_masked(pid, npc_id))
    p = main.get_room_details()
    e = entry_of(p, npc_id) or {}
    check("V1 the roster ships both flags false",
          e.get("silhouette") is False and e.get("unidentified") is False
          and e.get("name") == npc_name, f"entry={e}")
    st, d = dossier(npc_id)
    check("V1 the dossier opens by day", st == 200, f"{st} {d!r:.200}")
else:
    print(f"NOTE V1 the chosen room reads {_lvl} at noon; lit-room control "
          "skipped")

# ---------------------------------------------------------------------------
# V2 — pitch: sight AND identity masked; the dossier refuses.
# ---------------------------------------------------------------------------
set_clock(NIGHT_DATE, NIGHT_MIN)
view = stage(npc_id, str_id)
check("V2 the room is dark", view.get("dark") is True,
      f"light={view.get('light')}")
check("V2 he knows her name and has met her",
      nk.knows_name(conn, pid, npc_id) and npc_id in met)
check("V2 she is sight-masked", main.sight_masked(pid, npc_id))
check("V2 she is identity-masked", main.identity_masked(pid, npc_id))
check("V2 her turn name is the label",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
p = main.get_room_details()
e = entry_of(p, npc_id) or {}
check("V2 the roster ships silhouette and unidentified",
      e.get("silhouette") is True and e.get("unidentified") is True
      and e.get("name") == LABEL, f"entry={e}")
st, d = dossier(npc_id)
# The page is memory and opens by name from the house panel too — refusing it
# would tell him she is the shape beside him (orchestrator, 09-28). It
# answers, but with nothing the eye would take in now.
check("V2 the dossier opens without today's sight",
      st == 200 and d.get("clothing") is None and d.get("bearing") == []
      and (d.get("mood") or {}).get("when") != "now", f"{st} {d!r:.200}")
# ...but asked for FROM THE SHAPE (via=scene: a click on the figure, the rail
# card, the NPC menu) it is refused — that path starts from the body, and
# opening her page would name her (doors review 2026-09-28).
st_s, d_s = dossier(npc_id, via="scene")
check("V2 from the shape (via=scene) the dossier is refused",
      st_s == 409 and d_s == main.TOO_DARK_TO_MAKE_OUT, f"{st_s} {d_s!r:.200}")

# ---------------------------------------------------------------------------
# V3 — lines that identify nobody.
# ---------------------------------------------------------------------------
speak(npc_id, "*She draws her shawl close.*", [pid, npc_id])
check("V3 a line of pure stage direction identifies no one",
      main.identity_masked(pid, npc_id))
speak(npc_id, "Is anyone there?", [npc_id, str_id])
check("V3 a line he did not hear identifies no one",
      main.identity_masked(pid, npc_id))
speak(str_id, "Is anyone there?", [pid, npc_id, str_id])
check("V3 another's voice does not identify her",
      main.identity_masked(pid, npc_id))

# ---------------------------------------------------------------------------
# V4 — she speaks one line he hears: known by voice, still unseen.
# ---------------------------------------------------------------------------
speak(npc_id, "Mind the step, it is dark in here.", [pid, npc_id, str_id])
check("V4 her voice is noted in this darkness",
      npc_id in main.voice_heard.get(room, set()))
check("V4 identity unmasked", not main.identity_masked(pid, npc_id))
check("V4 sight still masked", main.sight_masked(pid, npc_id))
check("V4 her turn name is hers",
      main.masked_turn_name(pid, npc_id, npc_name) == npc_name)
p = main.get_room_details()
e = entry_of(p, npc_id) or {}
check("V4 the roster ships silhouette=True unidentified=False",
      e.get("silhouette") is True and e.get("unidentified") is False,
      f"entry={e}")
check("V4 ...wearing her name and her met/named flags",
      e.get("name") == npc_name and e.get("met") is True
      and e.get("named") is True, f"entry={e}")
check("V4 ...and nothing the eye would give",
      e.get("appearance") == "" and e.get("station") is None
      and e.get("bearing") == [] and e.get("posture_line") is None
      and e.get("carries_light") is None, f"entry={e}")
st, d = dossier(npc_id)
check("V4 the dossier answers", st == 200, f"{st} {d!r:.200}")
st_s, _d_s = dossier(npc_id, via="scene")
check("V4 ...from the shape too, now he knows her voice (via=scene)",
      st_s == 200, f"{st_s} {_d_s!r:.200}")
if st == 200:
    check("V4 the dossier names her", d.get("name") == npc_name,
          d.get("name"))
    check("V4 today's clothing is blank", d.get("clothing") is None,
          d.get("clothing"))
    check("V4 her bearing is blank", d.get("bearing") == [],
          d.get("bearing"))
    check("V4 no live read of her face",
          (d.get("mood") or {}).get("when") != "now", str(d.get("mood")))
check("V4 the stranger's voice made no stranger known",
      main.identity_masked(pid, str_id))

# ---------------------------------------------------------------------------
# V5 — an unmet voice stays a stranger's until the name is heard.
# ---------------------------------------------------------------------------
check("V5 his voice was heard", str_id in main.voice_heard.get(room, set()))
check("V5 an unmet voice does not identify him",
      main.identity_masked(pid, str_id))
p = main.get_room_details()
e = entry_of(p, str_id) or {}
check("V5 the roster keeps him unidentified",
      e.get("silhouette") is True and e.get("unidentified") is True,
      f"entry={e}")
st, d = dossier(str_id)
check("V5 his dossier opens without today's sight",
      st == 200 and d.get("clothing") is None, f"{st} {d!r:.200}")
st_s, d_s = dossier(str_id, via="scene")
check("V5 ...but from the shape (via=scene) it is refused",
      st_s == 409 and d_s == main.TOO_DARK_TO_MAKE_OUT, f"{st_s} {d_s!r:.200}")
nk.scan_text_for_names(conn, f"They call me {str_name}.",
                       [(str_id, str_name)], [pid, npc_id, str_id], tick(),
                       voiced=[(str_id, f"They call me {str_name}.")])
check("V5 his name heard identifies him",
      not main.identity_masked(pid, str_id)
      and str_id in main.dark_identified.get(room, set()))
check("V5 ...though he is still unseen", main.sight_masked(pid, str_id))
st_s, _d_s = dossier(str_id, via="scene")
check("V5 ...and named, his page opens from the shape (via=scene)",
      st_s == 200, f"{st_s} {_d_s!r:.200}")
check("V5 his turn name is his own",
      main.masked_turn_name(pid, str_id, str_name) == str_name)

# ---------------------------------------------------------------------------
# V6 — leaving forgets the voices.
# ---------------------------------------------------------------------------
main.character_locations[pid] = elsewhere
main.player_dark_view(pid)
check("V6 leaving the room forgets the voices heard in it",
      room not in main.voice_heard)
main.character_locations[pid] = room
main._DARK_VIEW["key"] = None
check("V6 back in the dark she is a nameless shape again",
      main.identity_masked(pid, npc_id)
      and main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
p = main.get_room_details()
e = entry_of(p, npc_id) or {}
check("V6 ...and the roster says so",
      e.get("silhouette") is True and e.get("unidentified") is True,
      f"entry={e}")

# ---------------------------------------------------------------------------
# V7 — mark_unseen: sight masked wherever she stands, even in a lit room.
# ---------------------------------------------------------------------------
set_clock(DAY_DATE, DAY_MIN)
_day_rooms = ls.building_lights(conn, keep_id).get("rooms") or {}
lit_pair = next(((r, a) for r in sorted(_day_rooms)
                 for a in sorted(sneak_state._adjacent_rooms(conn, r))
                 if ls.at_least((_day_rooms.get(a) or {}).get("level"), "dim")
                 and ls.at_least((_day_rooms.get(r) or {}).get("level"), "dim")),
                None)
if lit_pair:
    p_room, n_room = lit_pair
    main.character_locations[pid] = p_room
    main.character_locations[npc_id] = n_room
    main._DARK_VIEW["key"] = None
    check("V7 (control) seen in a lit room next door",
          not main.sight_masked(pid, npc_id))
    unseen.mark_unseen(npc_id, True)
    try:
        check("V7 marked unseen she is sight-masked in a lit room",
              main.sight_masked(pid, npc_id))
        check("V7 ...and nameless until she speaks",
              main.identity_masked(pid, npc_id)
              and main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
        # The soul behind the door, from her rail card (via=scene): refused
        # while he cannot say who she is; by name (no via) it opens.
        st_s, d_s = dossier(npc_id, via="scene")
        check("V7 behind the door, from her card (via=scene): refused",
              st_s == 409 and d_s == main.TOO_DARK_TO_MAKE_OUT,
              f"{st_s} {d_s!r:.200}")
        st_n, _d_n = dossier(npc_id)
        check("V7 ...by name (no via) her page opens from memory",
              st_n == 200, f"{st_n} {_d_n!r:.200}")
        _status = door_locks.door_status
        door_locks.door_status = lambda *a, **k: "open"
        try:
            pl = main.get_room_details()
        finally:
            door_locks.door_status = _status
        row = next((r for r in pl.get("adjacent_presence") or []
                    if r.get("room_id") == n_room), None)
        occ = [o for o in (row or {}).get("occupants") or []
               if o.get("id") == npc_id]
        check("V7 through an open door she is a shape",
              bool(occ) and occ[0]["name"] == LABEL
              and occ[0].get("activity") is None, str(occ))
        speak(npc_id, "Is that you, my lord?", [pid, npc_id])
        check("V7 her voice, heard through the door, identifies her",
              not main.identity_masked(pid, npc_id)
              and unseen.heard_state(npc_id).get("voice") is True)
        check("V7 ...and she is still unseen",
              main.sight_masked(pid, npc_id))
        unseen.mark_unseen(str_id, True)
        main.character_locations[str_id] = n_room
        speak(str_id, "Who asks?", [pid, str_id])
        # (his name was learned in V5 and he has not been met: a voice alone
        # still does not put a face to it)
        check("V7 an unseen soul he has not met is not known by voice",
              main.identity_masked(pid, str_id))
        nk.scan_text_for_names(conn, f"It is {str_name}.",
                               [(str_id, str_name)], [pid, str_id], tick())
        check("V7 ...until his name is heard",
              not main.identity_masked(pid, str_id)
              and unseen.heard_state(str_id).get("named") is True)
    finally:
        unseen.mark_unseen(npc_id, False)
        unseen.mark_unseen(str_id, False)
    check("V7 the mark released, she is seen again",
          not main.sight_masked(pid, npc_id)
          and unseen.heard_state(npc_id) == {})
else:
    print("NOTE V7 no pair of sunlit neighbouring keep rooms; mark_unseen "
          "was checked in place")
    unseen.mark_unseen(npc_id, True)
    check("V7 marked unseen she is sight-masked", main.sight_masked(pid, npc_id))
    unseen.mark_unseen(npc_id, False)

# ---------------------------------------------------------------------------
# V8 — player_heard_by: the NPC-side mask, for unseen souls only.
# ---------------------------------------------------------------------------
base_npc = nk.perceived_player(conn, npc_id, player)
base_str = nk.perceived_player(conn, str_id, player)
check("V8 (control) nobody unseen: no unseen mask",
      "unseen" not in base_npc and "unseen" not in base_str)
unseen.mark_unseen(npc_id, True)
try:
    pp = nk.perceived_player(conn, npc_id, player)
    check("V8 an unseen soul who has not heard him cannot place him",
          pp.get("unseen") is True and pp.get("known") is False
          and pp.get("name") == unseen.UNSEEN_PLAYER_NAME, str(pp))
    check("V8 a soul who is not unseen is untouched",
          nk.perceived_player(conn, str_id, player) == base_str)
    speak(pid, "Who is there?", [pid, str_id])
    check("V8 his words to another do not reach her",
          not unseen.player_heard_by(npc_id)
          and nk.perceived_player(conn, npc_id, player).get("unseen") is True)
    speak(pid, "Who is there?", [pid, npc_id])
    check("V8 once she has heard him speak, the record says so",
          unseen.player_heard_by(npc_id))
    check("V8 ...and the ordinary gate decides again",
          nk.perceived_player(conn, npc_id, player) == base_npc,
          str(nk.perceived_player(conn, npc_id, player)))
    check("V8 the record is kept only for unseen souls",
          not unseen.player_heard_by(str_id))
finally:
    unseen.mark_unseen(npc_id, False)
check("V8 released, the record is forgotten",
      not unseen.player_heard_by(npc_id)
      and nk.perceived_player(conn, npc_id, player) == base_npc)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
