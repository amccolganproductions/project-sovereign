"""
Dark probe — what the PLAYER sees in the dark (room lighting epic, WP-SEE).

The user's decision (verbatim): "In very dark, silhouettes, can't see
someone's name or face icon, can't open silhouette's dossier until you hear
their name. I think you should be able to roughly see object though and be
able to interact unless truly pitch black. You can start a parley though."

Pins, on the REAL paths (main.get_room_details, main.masked_turn_name,
act_engine.post_act, main.take_item, post_api):
  D1  by day nothing changes — the room is lit, nobody is a shape;
  D2  at night with every fitting out, the /api/room entry of a soul in the
      player's room is a silhouette: the label, met/named/is_noble false,
      role/relations/appearance/station masked, the FIGURE kept;
  D3  masked_turn_name masks a soul whose name the player KNOWS (checked
      before knows_name), and the bid strip and the narrator's stage
      directions with it — until she SPEAKS (doors WP4, the user
      2026-09-28: a voice he knows identifies her) or her name is spoken;
      a line of pure stage direction says nothing aloud and identifies no
      one; identified by voice she is named but still a shape to the eye;
  D4  hearing the name spoken (name_knowledge's own scan — a soul saying her
      own name) identifies her: the next payload and the turn name unmask
      (her name, role and ledger — the face and dress stay dark, WP4);
  D5  leaving the room forgets it; coming back she is a shape again;
  D6  `dim` unmasks (a fitting lit by hand; the player's carried light);
  D7  pitch black refuses object acts in the world's words, but not a light,
      a door or a bed; taking an item refuses the same way;
  D8  a letter needs `dim`: "It is too dark to read." / "...write."

Deterministic, NO_LLM, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe dark_probe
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
import act_engine  # noqa: E402
import post_api  # noqa: E402
import world_clock  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import noble_travel  # noqa: E402
import tick_engine  # noqa: E402

# This probe sets the clock to a midwinter night and a midsummer noon of 1066,
# months ahead of a freshly forged world's day-pass cursors; the one act it
# bills (D7) would then replay every missed day of every daily engine (war,
# lifecycle, post ... minutes on a world with a war running), and the probe
# tests the dark, not the day passes. They are switched off for its run.
tick_engine.run_day_passes = lambda *_a, **_k: None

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
    if "_seat_strays" in globals():
        _seat_strays()


def room_payload():
    return main.get_room_details()


def entry_of(payload, cid):
    return next((n for n in payload.get("npcs") or [] if n["id"] == cid), None)


# ---------------------------------------------------------------------------
# The stage: the player's keep, one of its chambers, one soul he knows.
# ---------------------------------------------------------------------------
pid, pname = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
                  "RETURN c.id, c.name ORDER BY c.id LIMIT 1")[0]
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

# A new-moon midwinter night: the moon through a window is too faint to see
# by, and a chamber's candles are out by the household's own schedule.
_d = datetime.date(1066, 12, 1)
NIGHT_DATE = min((_d + datetime.timedelta(days=i) for i in range(30)),
                 key=world_clock.moon_illum)
NIGHT_MIN = 23 * 60 + 30
DAY_DATE, DAY_MIN = datetime.date(1066, 6, 21), 12 * 60

# A room nobody carries a light into (chamber / common / sacred class), with
# no kept fire, a window, and — best — a fitting a hand can light.
room, room_fittings = None, []
for rid, in rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                 "(r:LocationNode) WHERE r.type = 'Room' RETURN r.id "
                 "ORDER BY r.id", {"s": keep_id}):
    role, kind, z, nm, bed = ls._room_meta(conn, rid)
    cls = ls.schedule_class(role, kind, nm, bedroom=bed)
    aperture, outdoor = ls.room_aperture(role, kind, z)
    if outdoor or aperture <= 0 or cls not in ("chamber", "common", "sacred"):
        continue
    fl = ls.room_lights(conn, rid)
    if any(ls.is_kept_fire(f[1]) for f in fl):
        continue
    lamps = [f for f in fl if ls.is_lightable(f[1])
             and not ls._LAMP_RE.search(f[1] or "")]
    if room is None or (lamps and not room_fittings):
        room, room_fittings = rid, lamps
    if room_fittings:
        break
check("setup: a keep room with no kept fire", room is not None)

# One soul he knows by name AND has met — the dark must hide even her.
known = [r for r in rows(
    "MATCH (p:Character {id: $p})-[:KNOWS_NAME]->(c:Character) "
    "WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_placeholder, false) = false "
    "AND NOT 'Player' IN c.roles RETURN c.id, c.name, c.roles "
    "ORDER BY c.id", {"p": pid})]
met = {r[0] for r in rows(
    "MATCH (p:Character {id: $p})-[:HAS_MET]-(c:Character) RETURN c.id",
    {"p": pid})}
npc = next((r for r in known if r[0] in met
            and "Guard" not in " ".join(r[2] or [])
            and nk._name_pattern(r[1]) is not None), None)
check("setup: a soul the player knows and has met", npc is not None)
npc_id, npc_name = (npc[0], npc[1]) if npc else (None, None)

# Stand them together, alone: everyone else in that room is sent next door.
others = [c for c, r in list(main.character_locations.items())
          if r == room and c not in (pid, npc_id)]
elsewhere = next((r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "WHERE r.type = 'Room' AND r.id <> $room RETURN r.id ORDER BY r.id",
    {"s": keep_id, "room": room})), None)
for c in others:
    main.character_locations[c] = elsewhere
main.character_locations[pid] = room
main.character_locations[npc_id] = room
# Souls the keep owns who stand OUTSIDE its rooms (a placeholder never seeded, a
# named soul on the grounds) read to presence_seed as "unplaced" and re-run the
# castle pass on EVERY roster call, walking the staged pair out by the schedule.
# A wholly seated household never does; a bigger newer keep is not, so the
# harness seats them next door once.
_keep_rooms = {r[0] for r in rows(
    "MATCH (s:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) "
    "RETURN r.id", {"s": keep_id})}


def _seat_strays():
    """Seat every keep-owned soul who stands outside the keep's rooms next door.
    Run again at EVERY clock change: a servant on her half-day (db/outings.py)
    is off the map by day and is back, unseated, by night, which reads to
    presence_seed as an unseeded placeholder and re-runs the castle pass,
    walking the staged soul to her bed (living-towns, ebc95766)."""
    for (_c,) in rows("MATCH (c:Character)-[:LOCATED_IN]->(s:LocationNode {id: $s}) "
                      "WHERE c.id <> $p RETURN c.id", {"s": keep_id, "p": pid}):
        if _c != npc_id and main.character_locations.get(_c) not in _keep_rooms:
            main.character_locations[_c] = elsewhere


_seat_strays()

# ---------------------------------------------------------------------------
# D1 — by day nothing changes.
# ---------------------------------------------------------------------------
set_clock(DAY_DATE, DAY_MIN)
p = room_payload()
e = entry_of(p, npc_id)
check("D1 the soul stands in the player's roster by day", e is not None)
check("D1 the room payload carries the player's light",
      isinstance(p.get("light"), dict)
      and set(p["light"]) >= {"level", "score", "cls", "carried"},
      f"light={p.get('light')}")
check("D1 by day the room is lit", ls.at_least(
    (p.get("light") or {}).get("level"), "dim"), f"light={p.get('light')}")
check("D1 the building's lights ride along (this room included)",
      room in ((p.get("lights") or {}).get("rooms") or {}),
      f"lights keys={list((p.get('lights') or {}).keys())}")
check("D1 by day nobody is a silhouette",
      not any(n.get("silhouette") for n in p.get("npcs") or []))
day_name = (e or {}).get("name")
day_figure = (e or {}).get("figure")
check("D1 by day she wears her own name", day_name == npc_name,
      f"got {day_name!r}")
check("D1 masked_turn_name by day is her name",
      main.masked_turn_name(pid, npc_id, npc_name) == npc_name)

# ---------------------------------------------------------------------------
# D2 — night, every fitting out: a shape.
# ---------------------------------------------------------------------------
set_clock(NIGHT_DATE, NIGHT_MIN)
for aid, _nm, _b in room_fittings:
    ls.set_asset_lit(conn, aid, False, by="player")
p = room_payload()
lvl = (p.get("light") or {}).get("level")
check("D2 the room is dark at night with its fittings out",
      lvl in ("dark", "pitch"), f"light={p.get('light')}")
check("D2 she is still standing there", main.character_locations.get(npc_id)
      == room)
e = entry_of(p, npc_id) or {}
check("D2 silhouette: true", e.get("silhouette") is True, f"entry={e}")
check("D2 unidentified: true (WP4)", e.get("unidentified") is True,
      f"entry={e}")
check("D2 the name is the label", e.get("name") == LABEL, e.get("name"))
check("D2 met / named / is_noble all false",
      e.get("met") is False and e.get("named") is False
      and e.get("is_noble") is False)
check("D2 role, relations, appearance, station masked",
      e.get("role") == LABEL and e.get("relations_to_player") is None
      and e.get("appearance") == "" and e.get("station") is None
      and e.get("traits") == [], f"entry={e}")
check("D2 the figure STAYS (the body must render)",
      e.get("figure") == day_figure)
check("D2 no entry in the roster wears her name",
      not any(n.get("name") == npc_name for n in p.get("npcs") or []))

# ---------------------------------------------------------------------------
# D3 — masked_turn_name: a KNOWN soul in the dark is a shape.
# ---------------------------------------------------------------------------
check("D3 the player knows her name", nk.knows_name(conn, pid, npc_id))
check("D3 masked_turn_name masks her anyway",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
bids = main.masked_bids(pid, {npc_id: {"score": 1}},
                        {npc_id: {"name": npc_name, "roles": npc[2]}})
check("D3 the bid strip masks her too", bids[npc_id]["name"] == LABEL)
check("D3 the player is never a shape to himself",
      main.masked_turn_name(pid, pid, pname) == pname)
STAGE = f"*{npc_name} draws her shawl close.*"
_cast = [{"id": npc_id, "name": npc_name, "roles": npc[2]}]
_shown = nk.mask_names_in_text(conn, pid, STAGE, _cast)
check("D3 the narrator does not name her in the dark either",
      npc_name not in _shown and "figure in the dark" in _shown.lower(),
      f"shown={_shown!r}")

# D3 (doors WP4) — "until she speaks": a line with no name in it, in a voice
# he knows, identifies her; a line that is all stage direction does not.
_tick = world_clock.tick_index(conn)
_beat = "*She shifts on the bench.*"
nk.scan_text_for_names(conn, nk.strip_narration(_beat), [(npc_id, npc_name)],
                       [pid, npc_id], _tick, voiced=[(npc_id, _beat)])
check("D3 a line of pure stage direction identifies no one",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
_said = "Mind the step, it is dark."
nk.scan_text_for_names(conn, _said, [(npc_id, npc_name)], [pid, npc_id],
                       _tick, voiced=[(npc_id, _said)])
check("D3 her voice is heard in this darkness",
      npc_id in main.voice_heard.get(room, set()))
check("D3 ...which is not her name heard",
      npc_id not in main.dark_identified.get(room, set()))
check("D3 a voice he knows unmasks the turn name",
      main.masked_turn_name(pid, npc_id, npc_name) == npc_name)
check("D3 ...and the bid strip",
      main.masked_bids(pid, {npc_id: {"score": 1}},
                       {npc_id: {"name": npc_name, "roles": npc[2]}})
      [npc_id]["name"] == npc_name)
check("D3 ...and the narrator names her",
      nk.mask_names_in_text(conn, pid, STAGE, _cast) == STAGE)
check("D3 known by voice she is still unseen",
      main.sight_masked(pid, npc_id) and not main.identity_masked(pid, npc_id))
p = room_payload()
e = entry_of(p, npc_id) or {}
check("D3 the roster names her and keeps her a shape",
      e.get("silhouette") is True and e.get("unidentified") is False
      and e.get("name") == npc_name and e.get("appearance") == ""
      and e.get("posture_line") is None and e.get("bearing") == []
      and e.get("carries_light") is None, f"entry={e}")
# Forget the voice (as leaving would) so D4 tests the name alone.
with main._DARK_LOCK:
    main.voice_heard.pop(room, None)
check("D3 without the voice she is a shape again",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)

# ---------------------------------------------------------------------------
# D4 — she says her own name: identified.
# ---------------------------------------------------------------------------
given = npc_name  # her own name, as she would say it
nk.scan_text_for_names(conn, f"It is only me, {given}.",
                       [(npc_id, npc_name)], [pid, npc_id],
                       world_clock.tick_index(conn))
check("D4 hearing the name identifies her",
      npc_id in main.dark_identified.get(room, set()))
check("D4 the turn name unmasks at once",
      main.masked_turn_name(pid, npc_id, npc_name) == npc_name)
check("D4 ...and the narrator names her again",
      nk.mask_names_in_text(conn, pid, STAGE, _cast) == STAGE)
p = room_payload()
e = entry_of(p, npc_id) or {}
check("D4 the next /api/room names her (a shape to the eye still, WP4)",
      e.get("unidentified") is False and e.get("silhouette") is True
      and e.get("name") == npc_name, f"entry={e}")
check("D4 ...while the room is still dark",
      (p.get("light") or {}).get("level") in ("dark", "pitch"))

# A name spoken of someone NOT in the room identifies nobody here.
stranger = next((r for r in known if r[0] not in (npc_id,)
                 and main.character_locations.get(r[0]) != room), None)
if stranger:
    nk.scan_text_for_names(conn, f"Where is {stranger[1]}?",
                           [(stranger[0], stranger[1])], [pid],
                           world_clock.tick_index(conn))
    check("D4 a name heard of someone elsewhere marks no one here",
          stranger[0] not in main.dark_identified.get(room, set()))

# ---------------------------------------------------------------------------
# D5 — leaving forgets.
# ---------------------------------------------------------------------------
main.character_locations[pid] = elsewhere
main.player_dark_view(pid)
check("D5 leaving the room forgets who was named in it",
      room not in main.dark_identified)
check("D5 ...and whose voice was heard in it",
      room not in main.voice_heard)
main.character_locations[pid] = room
check("D5 back in the dark she is a shape again",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
p = room_payload()
check("D5 ...and the payload says so",
      (entry_of(p, npc_id) or {}).get("silhouette") is True
      and (entry_of(p, npc_id) or {}).get("unidentified") is True)

# ---------------------------------------------------------------------------
# D7 — pitch black: object acts refuse, lights/doors/beds do not.
# ---------------------------------------------------------------------------
view = main.player_dark_view(pid)
lvl = (view.get("light") or {}).get("level")
check("D7 the room reads pitch black at new moon", lvl == "pitch",
      f"light={view.get('light')}")
aff = act_engine.affordances_for(conn, room)
seat = next((a for a in aff["assets"]
             if a["kind"] not in ("rest", "light")
             and not ls.is_lightable(a["name"])), None)
if seat is not None:
    res = act_engine.post_act(act_engine.ActRequest(
        act="sit" if seat["kind"] == "seat" else "stand",
        target_id=seat["id"]))
    check("D7 an object act refuses in the world's words",
          res.get("refused") is True
          and res.get("narration") == "It is pitch black; you cannot find it.",
          f"res={res}")
check("D7 the gate blocks a seat",
      act_engine._pitch_blocks(main, pid, room, "sit",
                               {"id": "x", "kind": "seat"}))
check("D7 ...but never a light, a door or a bed, or rising to your feet",
      not act_engine._pitch_blocks(main, pid, room, "light", {"id": "x"})
      and not act_engine._pitch_blocks(main, pid, room, "snuff", {"id": "x"})
      and not act_engine._pitch_blocks(main, pid, room, "open_door", None)
      and not act_engine._pitch_blocks(main, pid, room, "lie",
                                       {"id": "x", "kind": "rest"})
      and not act_engine._pitch_blocks(main, pid, room, "stand", None))
if room_fittings:
    res = act_engine.post_act(act_engine.ActRequest(
        act="light", target_id=room_fittings[0][0]))
    check("D7 setting a flame to a candle is not refused by the dark",
          res.get("narration") != "It is pitch black; you cannot find it.",
          f"res={res}")
    ls.set_asset_lit(conn, room_fittings[0][0], False, by="player")
    # An act bills the clock (a solo tick may walk souls to their posts):
    # stand the pair back where the probe put them.
    main.character_locations[pid] = room
    main.character_locations[npc_id] = room

ITEM = "dark_probe_pebble"
try:
    conn.execute("CREATE (i:ItemNode {id: $id, name: 'A smooth pebble', "
                 "value: 0, bonus: ''})", {"id": ITEM})
    conn.execute("MATCH (i:ItemNode {id: $i}), (r:LocationNode {id: $r}) "
                 "CREATE (i)-[:ITEM_AT]->(r)", {"i": ITEM, "r": room})
    res = main.take_item(main.TakeItemRequest(item_id=ITEM))
    check("D7 taking an item in pitch black refuses",
          res.get("refused") is True
          and res.get("narration") == "It is pitch black; you cannot find it.",
          f"res={res}")
    check("D7 ...and the item stays where it lay",
          bool(rows("MATCH (i:ItemNode {id: $i})-[:ITEM_AT]->"
                    "(r:LocationNode {id: $r}) RETURN r.id",
                    {"i": ITEM, "r": room})))
except Exception as exc:
    check("D7 the take gate ran", False, str(exc))

# ---------------------------------------------------------------------------
# D8 — letters need light.
# ---------------------------------------------------------------------------
check("D8 the letter gate reads the dark", post_api._too_dark(pid))
try:
    post_api.send_letter(post_api.SendRequest(recipient_cid=npc_id,
                                              body="A line in the dark."))
    check("D8 writing in the dark refuses", False, "the letter sealed")
except HTTPException as exc:
    check("D8 writing in the dark refuses",
          exc.status_code == 409 and exc.detail == "It is too dark to write.",
          f"{exc.status_code} {exc.detail}")
from db import post_engine as pe  # noqa: E402
lid = pe.create_letter(conn, npc_id, pid, "Burn this when read.")
if lid:
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)", {"c": pid, "i": lid})
    res = post_api.read_letter(lid)
    check("D8 reading in the dark refuses",
          res.get("refused") is True
          and res.get("narration") == "It is too dark to read.", f"res={res}")
    check("D8 ...and the letter is not marked read",
          (pe.load_letter(conn, lid) or {}).get("state") != "read")
else:
    print("NOTE D8 no letter could be minted in this world; the gate alone "
          "was checked")

# ---------------------------------------------------------------------------
# D6 — `dim` unmasks: a candle lit by hand, and a light in the player's hand.
# ---------------------------------------------------------------------------
nk.scan_text_for_names(conn, f"It is only me, {given}.",
                       [(npc_id, npc_name)], [pid, npc_id],
                       world_clock.tick_index(conn))
check("D6 (she is identified again before the light comes)",
      npc_id in main.dark_identified.get(room, set()))
_orig_carried = main._player_carried_weight
main._player_carried_weight = lambda _c, _p: 1.5   # a candle in his hand
try:
    view = main.player_dark_view(pid)
    check("D6 a candle in the player's hand lifts the room to dim",
          ls.at_least((view.get("light") or {}).get("level"), "dim")
          and (view.get("light") or {}).get("carried") == 1.5,
          f"light={view.get('light')}")
    check("D6 dim forgets the darkness's names",
          room not in main.dark_identified)
    p = room_payload()
    e = entry_of(p, npc_id) or {}
    check("D6 in dim light she is herself again",
          not e.get("silhouette") and e.get("name") == npc_name, f"entry={e}")
    check("D6 the payload's carried light is the player's",
          (p.get("light") or {}).get("carried") == 1.5)
    check("D6 dim light lets a letter be read", not post_api._too_dark(pid))
    if lid:
        res = post_api.read_letter(lid)
        check("D6 ...and the letter reads",
              not res.get("refused") and res.get("body") == "Burn this when read.")
finally:
    main._player_carried_weight = _orig_carried
check("D6 with the candle gone she is a shape once more",
      main.masked_turn_name(pid, npc_id, npc_name) == LABEL)
if room_fittings:
    ls.set_asset_lit(conn, room_fittings[0][0], True, by="player")
    view = main.player_dark_view(pid)
    check("D6 a fitting lit by hand lifts the room to dim or better",
          ls.at_least((view.get("light") or {}).get("level"), "dim"),
          f"light={view.get('light')}")
    check("D6 ...and unmasks her",
          main.masked_turn_name(pid, npc_id, npc_name) == npc_name)
else:
    print("NOTE D6 the chosen room holds no lightable fitting; the carried "
          "light alone was checked")

# ---------------------------------------------------------------------------
# D9 — lights in hands (WP-WIRE): the roster says who carries a light, by the
# rule the level was scored with, and the player's own light by its kind.
# ---------------------------------------------------------------------------
if room_fittings:
    ls.set_asset_lit(conn, room_fittings[0][0], False, by="player")
main.character_locations[pid] = room
main.character_locations[npc_id] = room
p = room_payload()
e = entry_of(p, npc_id) or {}
check("D9 every roster entry says what it carries (none in a dark chamber)",
      "carries_light" in e and e.get("carries_light") is None, f"entry={e}")
check("D9b the player's own light rides the payload (none burning)",
      "held" in (p.get("light") or {}) and p["light"]["held"] is None,
      f"light={p.get('light')}")
check("D9c a shape carries no light", e.get("silhouette") is True
      and e.get("carries_light") is None, f"entry={e}")
_orig_occ = main._dark_occupants
# She is on watch: a torch, anywhere, after dark — and a soul with a light is
# no shape (her torch lifts the room out of the dark).
main._dark_occupants = lambda cids, *_a: [
    {"cid": c, "awake": True, "sneaking": False, "on_watch": c == npc_id}
    for c in cids]
main._DARK_VIEW["key"] = None          # the census is cached per minute
try:
    view = main.player_dark_view(pid)
    check("D9d the census names her a torch-bearer",
          (view.get("carriers") or {}).get(npc_id) == "torch",
          f"carriers={view.get('carriers')}")
    check("D9e ...and her torch lifts the room out of the dark",
          not view.get("dark") and (view.get("light") or {}).get("carried") == 3.0,
          f"light={view.get('light')}")
    p = room_payload()
    e = entry_of(p, npc_id) or {}
    check("D9f the roster puts the torch in her hand, and she is no shape",
          e.get("carries_light") == "torch" and not e.get("silhouette"),
          f"entry={e}")
finally:
    main._dark_occupants = _orig_occ
    main._DARK_VIEW["key"] = None
_orig_carried = main._player_carried_weight
for _w, _kind in ((1.0, "candle"), (2.0, "lantern"), (3.0, "torch")):
    main._player_carried_weight = lambda _c, _p, _w=_w: _w
    try:
        p = room_payload()
        check(f"D9g a carried weight of {_w} is a {_kind} in his hand",
              (p.get("light") or {}).get("held") == _kind,
              f"light={p.get('light')}")
    finally:
        main._player_carried_weight = _orig_carried
check("D9h chat's act payload carries the act's own event lines",
      act_engine.act_payload({"ok": True, "act": "light", "narration": "x",
                              "events": ["Your tinderbox is spent."]})
      .get("events") == ["Your tinderbox is spent."])
if room_fittings:
    ls.set_asset_lit(conn, room_fittings[0][0], True, by="player")

# ---------------------------------------------------------------------------
# D1b — by day again, after all of it: nothing masked.
# ---------------------------------------------------------------------------
set_clock(DAY_DATE, DAY_MIN)
p = room_payload()
check("D1b by day again nobody is a shape",
      not any(n.get("silhouette") for n in p.get("npcs") or [])
      and main.masked_turn_name(pid, npc_id, npc_name) == npc_name)

# ---------------------------------------------------------------------------
# D9 — the code review's leaks: every other door a name walked out of in the
# dark (B1 through an open door, B2 page flags, B5 a contact beat, B6 the
# door line's speaker, B7 a taken seat, B8 a stale player id, B12 a purse).
# ---------------------------------------------------------------------------
from db import contact_engine as ce  # noqa: E402
from db import crime_actions as ca  # noqa: E402
from db import door_engine  # noqa: E402
from db import door_locks  # noqa: E402
from db import sneak_state  # noqa: E402

_first = (npc_name or "").split()[0] if npc_name else ""
# B1 needs a neighbouring room a hand can leave dark, and a soul to stand in
# it with the door between them open.
adj_soul = next((r for r in known if r[0] != npc_id), None)
adj_rooms = sorted(sneak_state._adjacent_rooms(conn, room))
_door_status = door_locks.door_status


def _through_open_door(adj):
    door_locks.door_status = lambda *a, **k: "open"
    try:
        pl = room_payload()
    finally:
        door_locks.door_status = _door_status
    row = next((r for r in pl.get("adjacent_presence") or []
                if r.get("room_id") == adj), None)
    return [o for o in (row or {}).get("occupants") or []
            if o.get("id") == adj_soul[0]]


# By day first: the same open door shows the same soul by name (the mask is
# the dark's, nothing else's), and a taken seat names whoever took it.
set_clock(DAY_DATE, DAY_MIN)
main.character_locations[pid] = room
main.character_locations[npc_id] = room
ref_day = act_engine._seat_refusal(conn, {"ok": False, "occupant": npc_id},
                                   "Oak Bench", pid)
check("D9 B7 by day a taken seat names who has it",
      ref_day != "Someone has it already.", ref_day)
# (a windowless neighbour with no fitting — a garderobe — is pitch even at
# noon, correctly: the day check wants a pair of keep rooms whose far side
# the sun reaches, wherever in the keep that is)
_day_rooms = ls.building_lights(conn, keep_id).get("rooms") or {}
lit_pair = next(((r, a) for r in sorted(_day_rooms)
                 for a in sorted(sneak_state._adjacent_rooms(conn, r))
                 if ls.at_least((_day_rooms.get(a) or {}).get("level"),
                                "dim")), None)
if adj_soul and lit_pair:
    main.character_locations[pid] = lit_pair[0]
    main.character_locations[adj_soul[0]] = lit_pair[1]
    occ_day = _through_open_door(lit_pair[1])
    check("D9 B1 by day an open door shows a known soul by name",
          bool(occ_day) and occ_day[0]["name"] != LABEL, str(occ_day))
    main.character_locations[adj_soul[0]] = elsewhere
    main.character_locations[pid] = room
else:
    print("NOTE D9 B1 no pair of keep rooms with a sunlit far side; the "
          "by-day control was not run")

# Night again: the room dark, her identification forgotten.
set_clock(NIGHT_DATE, NIGHT_MIN)
for aid, _nm, _b in room_fittings:
    ls.set_asset_lit(conn, aid, False, by="player")
main.character_locations[pid] = room
main.character_locations[npc_id] = room
with main._DARK_LOCK:
    main.dark_identified.clear()
    main.voice_heard.clear()
check("D9 (dark again, and she is a shape)", main.is_silhouette(pid, npc_id))

# B1 — through an open door into a DARK room: shapes, no names, no deeds.
dark_adj = None
for a in adj_rooms:
    for aid, nm, _b in ls.room_lights(conn, a):
        if ls.is_lightable(nm):
            ls.set_asset_lit(conn, aid, False, by="player")
    _lv = ((ls.building_lights(conn, keep_id).get("rooms") or {}).get(a)
           or {}).get("level") or ls.room_light(conn, a)["level"]
    if _lv in ("dark", "pitch"):
        dark_adj = a
        break
if adj_soul and dark_adj:
    main.character_locations[adj_soul[0]] = dark_adj
    occ = _through_open_door(dark_adj)
    check("D9 B1 through an open door into a dark room: a shape",
          bool(occ) and occ[0]["name"] == LABEL
          and occ[0].get("activity") is None, str(occ))
    check("D9 B1 ...and no occupant through that door wears a name",
          all(o.get("name") == LABEL for o in occ))
    main.character_locations[adj_soul[0]] = elsewhere
else:
    print("NOTE D9 B1 no neighbouring room could be left dark here; the "
          "through-door mask was not exercised")

# B2 — a shape carries no page flags.
_pg = main._mask_silhouette({"id": "x", "serves_you": True,
                             "page_state": "attending",
                             "in_attendance": True})
check("D9 B2 a shape carries no page flags",
      _pg["serves_you"] is False and _pg["page_state"] is None
      and _pg["in_attendance"] is False, str(_pg))

# B7 — the taken seat in the dark.
ref = act_engine._seat_refusal(conn, {"ok": False, "occupant": npc_id},
                               "Oak Bench", pid)
check("D9 B7 a taken seat in the dark names nobody",
      ref == "Someone has it already.", ref)

# B5 — the contact beat he reads.
_pl = {"id": pid, "name": pname}
_ct = ce.perform(conn, main, _pl, _pl, {"id": npc_id, "name": npc_name},
                 "hug", consented=True)
check("D9 B5 the beat he reads names a shape, not her",
      _first not in _ct["narration"]
      and "figure in the dark" in _ct["narration"].lower(),
      _ct["narration"])
main.character_locations[pid] = room
main.character_locations[npc_id] = room

# B12 — an empty purse in the dark.
_gold = rows("MATCH (c:Character {id: $c}) RETURN c.gold", {"c": npc_id})
conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": npc_id})
try:
    _pp = ca.pickpocket(conn, pid, npc_id, room, main.character_locations,
                        world_clock.tick_index(conn), [])
    check("D9 B12 an empty purse in the dark names nobody",
          _pp.get("ok") is False and _first not in (_pp.get("reason") or "")
          and (_pp.get("reason") or "").startswith("Their purse"), str(_pp))
finally:
    if _gold:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                     {"c": npc_id, "g": _gold[0][0]})

# B6 — the door line's speaker, masked in the payload (the history keeps
# her true name for the souls who know her voice).
_mode = rows("MATCH (g:GameState) RETURN g.current_mode")
conn.execute("MATCH (g:GameState) SET g.current_mode = 'parley'")
main.session_history.append((pname, "Who is there?"))
door_engine.queue_directed_line(npc_id, npc_name, "Only a word, my lord.",
                                "probe-d9", join_cid=npc_id, room=room,
                                kind="knock")
try:
    _ij = main.post_parley_interject()
    _turn = _ij.get("turn") or {}
    # Identity by voice (doors WP4): her door line is a voice he hears, so a
    # soul he knows is named by it; one he does not stays a shape.
    from db import name_knowledge as _nk_b6
    _want_b6 = npc_name if _nk_b6.recognises(conn, pid, npc_id) else LABEL
    check("D9 B6 the door line's speaker: known by her voice, else a shape",
          _ij.get("spoke") is True and _turn.get("winner_name") == _want_b6
          and all(ev.get("name") == _want_b6
                  for ev in _ij.get("roster_events") or []), str(_ij)[:400])
finally:
    main._clear_parley_state()
    if _mode:
        conn.execute("MATCH (g:GameState) SET g.current_mode = $m",
                     {"m": _mode[0][0]})

# B8 — a stale cached player id is never trusted.
main._DARK_PLAYER.update({"id": "probe-stale-player", "conn": main.conn})
check("D9 B8 a cached id that stands nowhere is read afresh",
      main._dark_player_id() == pid)
main._DARK_PLAYER.update({"id": npc_id, "conn": object()})
check("D9 B8 ...and a new connection reads afresh",
      main._dark_player_id() == pid and main._DARK_PLAYER["conn"] is main.conn)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
