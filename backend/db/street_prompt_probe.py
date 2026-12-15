"""
Street prompt probe — outdoor town talk (user 12-02 reports 221700 + 221750).

Pins every fix for a soul speaking to a lord outdoors in a town street:
  1. Addressee by ID: the lord's masked line `(to A stranger)` reads `to you` in
     the addressee's own prompt (both THE CONVERSATION SO FAR and THE LAST
     EXCHANGES) and `to A stranger` in another soul's prompt.
  2. Station: a town commoner in the lord's held county reads DYN_STATION_STANDING_LORD_LAND
     (no "under this roof"); before a visiting noble outdoors, DYN_STATION_STANDING_TITLED_OPEN.
  3. Identity: a town soul names her occupation (e.g. "Dyer"), never "Household";
     a plain town resident (`["Resident"]`) reads "Commoner", never "Household".
  4. Outdoor scene, presence headers & time phase: no "Here in the room", no
     "Also present in the room", no "Household folk present", no "the household
     still up" (town -> "the town not yet abed", village -> "the village not yet abed",
     grounds -> "the household still up").
  5. Light: a Settlement node reads open sky (aperture 1.0, outdoor=True), never
     "pitch" at 4:53 PM on 1 Jan; no "in here" light line; silent by day; responds
     to the player's lit lantern at midnight.
  6. Doors outdoors: only doors of buildings within earshot (`earshot.HEARD_M`)
     of her live street position, never the whole town; none when unplaced.
  7. Masks: an unmet bystander is masked in SECTION 2, BODIES AROUND YOU,
     PRESENT WITHIN EARSHOT, and Those present [cN] (keeping her [cN] id),
     while a met soul stays named.
  8. Indoors regression: inside a Room, indoor wording stays intact.

Runs on a COPY of the world (never the live file):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe street_prompt_probe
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

import main  # noqa: E402
import move_engine  # noqa: E402
import scene_context  # noqa: E402
import tick_engine  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import earshot  # noqa: E402
from db import generate_on_demand as god  # noqa: E402
from db import light_kit as lk  # noqa: E402
from db import light_state as ls  # noqa: E402
from db import name_knowledge as nk  # noqa: E402
from db import placeholder_generator as pg  # noqa: E402
from db import when  # noqa: E402

tick_engine.run_day_passes = lambda *_a, **_k: None

conn = main.conn
PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def rows(q, p=None):
    res = conn.execute(q, p or {})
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


CANNED = ('{"thought": "…", "acts": [], "voice": "normal", "speech": "Aye.", '
          '"beat": "", "feelings": [], "mood": null, "leave_room": false, '
          '"new_purpose": false, "resolve": null, "order_response": null, '
          '"note_to_self": null}')


class _FakeClient:
    def __init__(self):
        self.calls = []
        self.chat = type("C", (), {})()
        self.chat.completions = type(
            "CC", (), {"create": lambda _s, **kw: (self.calls.append(kw), _FakeResp(CANNED))[1]}
        )()


def set_clock(d, minute):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": d, "t": int(minute)})
    ls.clear_caches()


def mint_loc(lid, name, ltype, blob=""):
    if rows("MATCH (l:LocationNode {id: $id}) RETURN l.id", {"id": lid}):
        return
    conn.execute(
        "CREATE (:LocationNode {id: $id, name: $nm, type: $tp, x: 0.0, y: 0.0, "
        "elevation: 0.0, local_x: 0.0, local_y: 0.0, width: 10.0, height: 10.0, "
        "z_level: 0, polygon: '', footprint: '', blob: $b, visual_buildings: '', "
        "visual_roads: ''})",
        {"id": lid, "nm": name, "tp": ltype, "b": blob})


def mint_soul(cid, name, gender, roles, loc_id, placeholder=False):
    if not rows("MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        pg.insert_placeholder_char(
            conn, cid, name, datetime.date(1044, 12, 27), gender,
            is_noble=False, roles=roles)
    conn.execute(
        "MATCH (c:Character {id: $id}) SET c.is_placeholder = $ph, "
        "c.roles = $r, c.home_id = $h",
        {"id": cid, "ph": bool(placeholder), "r": list(roles), "h": loc_id})
    move_engine._write_both(cid, loc_id)


# 1. Pick a Settlement in the player's held county (never assume a world name).
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
p_fem = str(rows("MATCH (c:Character {id: $p}) RETURN c.gender", {"p": pid})[0][0] or "").lower().startswith("f")
cty_rows = rows(
    "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->"
    "(c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1", {"p": pid})
county_id = cty_rows[0][0] if cty_rows else rows(
    "MATCH (c:LocationNode {type: 'County'}) RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
town_rows = rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type = 'Settlement' RETURN s.id, s.name ORDER BY s.id LIMIT 1",
    {"c": county_id})
if town_rows:
    town_id, town_name = town_rows[0]
else:
    town_id, town_name = "loc_probe_street_town", "Nether Leawick"
    mint_loc(town_id, town_name, "Settlement", json.dumps({"kind": "Town"}))
    conn.execute(
        "MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) "
        "CREATE (c)-[:CONTAINS]->(s)", {"c": county_id, "s": town_id})

# Attach two structures + rooms to town_id: one near (10, 10), one far (180, 180).
st_near, rm_near = "loc_probe_st_near", "loc_probe_rm_near"
st_far, rm_far = "loc_probe_st_far", "loc_probe_rm_far"
mint_loc(st_near, "Dyer's Shop", "Structure", json.dumps({"charter_subcategory": "Dyer"}))
mint_loc(rm_near, "Dye Shop", "Room", json.dumps({"room_role": "shop"}))
mint_loc(st_far, "Far Mill", "Structure", json.dumps({"charter_subcategory": "Mill"}))
mint_loc(rm_far, "Mill Hall", "Room", json.dumps({"room_role": "hall"}))
for parent_id, child_id in ((town_id, st_near), (st_near, rm_near),
                            (town_id, st_far), (st_far, rm_far)):
    if not rows("MATCH (a:LocationNode {id: $a})-[:CONTAINS]->(b:LocationNode {id: $b}) RETURN a.id",
                {"a": parent_id, "b": child_id}):
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                     "CREATE (a)-[:CONTAINS]->(b)", {"a": parent_id, "b": child_id})
for r_id in (rm_near, rm_far):
    if not rows("MATCH (a:LocationNode {id: $a})-[:CONNECTS_TO]->(b:LocationNode {id: $b}) RETURN a.id",
                {"a": town_id, "b": r_id}):
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) "
                     "CREATE (a)-[:CONNECTS_TO]->(b)", {"a": town_id, "b": r_id})

# Ensure the town's cached layout places st_near at (10, 10) and st_far at (180, 180).
layout = god.load_cached_layout(town_id) or {
    "version": 2, "kind": "town", "size": 240, "buildings": [], "roads": [], "greens": []}
blds = [b for b in (layout.get("buildings") or [])
        if b.get("structure_id") not in (st_near, st_far)]
blds.append({"structure_id": st_near, "name": "Dyer's Shop", "shape": "rect",
             "x": 10.0, "z": 10.0, "w": 8.0, "l": 8.0, "angle": 0.0,
             "door_x": 10.0, "door_z": 10.0})
blds.append({"structure_id": st_far, "name": "Far Mill", "shape": "rect",
             "x": 180.0, "z": 180.0, "w": 8.0, "l": 8.0, "angle": 0.0,
             "door_x": 180.0, "door_z": 180.0})
layout["buildings"] = blds
layout["version"] = 2
god.save_layout(town_id, layout)

# 2. Mint the street cast on town_id.
dyer_id = "ch_probe_sp_dyer"
plain_id = "ch_probe_sp_plain"
unmet_id = "ch_probe_sp_unmet"
met_id = "ch_probe_sp_met"
folk_id = "ch_probe_sp_folk"
mint_soul(dyer_id, "Sæthryth Dyer", "Female", ["Resident", "Dyer"], town_id, placeholder=False)
mint_soul(plain_id, "Edith Brook", "Female", ["Resident"], town_id, placeholder=False)
mint_soul(unmet_id, "Gwerful Atwood", "Female", ["Resident"], town_id, placeholder=False)
mint_soul(met_id, "Aldhelm Miller", "Male", ["Resident", "Miller"], town_id, placeholder=False)
mint_soul(folk_id, "Wat Carter", "Male", ["Resident", "Carter"], town_id, placeholder=True)
main.ensure_has_met(conn, dyer_id, met_id)
nk.ensure_knows_name(conn, dyer_id, met_id, "probe", 0)
# She knows her county's lord by sight/name (as in the 12-02 playtest), while
# he does not yet know hers.
main.ensure_has_met(conn, dyer_id, pid)
nk.ensure_knows_name(conn, dyer_id, pid, "probe", 0)
move_engine._write_both(pid, town_id)
main.active_parley_members = {pid, dyer_id}

# 3. 1066-01-01 4:53 PM — winter evening, after dark, before bedtime.
set_clock(datetime.date(1066, 1, 1), 16 * 60 + 53)
now_m = int(de.now_abs(conn))
earshot.clear()
earshot.note_spots(town_id, now_m, [
    {"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False},
    {"id": unmet_id, "x": 14.0, "z": 12.0, "bailey": False},
    {"id": met_id, "x": 15.0, "z": 12.0, "bailey": False},
])

player, npcs = main.fetch_characters(conn)
dyer = next(n for n in npcs if n["id"] == dyer_id)
plain = next(n for n in npcs if n["id"] == plain_id)
met_npc = next(n for n in npcs if n["id"] == met_id)
all_chars = [player, dyer, next(n for n in npcs if n["id"] == unmet_id), met_npc]
hist = [(player["name"], when.said("Say, what's your name?", now_m, to="A stranger", to_id=dyer_id))]

fake = _FakeClient()
main.run_dialogue_generation(fake, dyer, hist, conn, all_chars)
msgs = fake.calls[-1]["messages"]
sysm = next(m["content"] for m in msgs if m["role"] == "system")
userm = next(m["content"] for m in msgs if m["role"] == "user")

# --- Core outdoor assertions ---
check("identity names her occupation ('Dyer'), never 'Household'",
      "You are Sæthryth Dyer, Dyer." in sysm and "Sæthryth Dyer, Household" not in sysm)
check("plain town resident uses 'Commoner', never 'Household'",
      "(Commoner)" in (plain.get("role_desc") or "") and "Household" not in (plain.get("role_desc") or ""))
check("no 'under this roof' in station", "under this roof" not in sysm)
_lord_word = "lady" if p_fem else "lord"
_their_word = "her" if p_fem else "his"
check("station names player as lord of these lands",
      f"is the {_lord_word} of these lands, and you live under {_their_word} rule" in sysm)
check("no 'Here in the room' outdoors", "Here in the room" not in sysm)
check("uses outdoor scene objects wording", "Around you in the open" in sysm)
check("no 'Household folk present' or 'Also present in the room' outdoors",
      "Household folk present" not in (sysm + userm)
      and "Also present in the room" not in (sysm + userm))
check("uses outdoor folk header", "Others about (known by dress or work, not name):" in userm)
check("no 'the household still up' in town street",
      "the household still up" not in userm and "evening, after dark, the town not yet abed" in userm)
check("village and grounds time_phase branches match verbatim",
      scene_context.time_phase(16 * 60 + 53, datetime.date(1066, 1, 1), outdoor_kind="village")
      == "evening, after dark, the village not yet abed"
      and scene_context.time_phase(16 * 60 + 53, datetime.date(1066, 1, 1), outdoor_kind="grounds")
      == "evening, after dark, the household still up")

# --- Light assertions ---
rl_dusk = ls.room_light(conn, town_id)
check("Settlement reads open sky (aperture 1.0, outdoor=True, never pitch at 4:53 PM)",
      rl_dusk["outdoor"] is True and rl_dusk["aperture"] == 1.0 and rl_dusk["level"] != "pitch",
      str(rl_dusk))
check("no 'in here' light line outdoors; carries open-air night line",
      "in here" not in userm and "It is night in the open" in userm)

# --- Addressee by ID assertions ---
conv_blk = userm.split("THE CONVERSATION SO FAR", 1)[-1].split("THE MOMENT", 1)[0]
exch_blk = userm.split("THE LAST EXCHANGES", 1)[-1]
check("lord's masked line reads `to you` in CONVERSATION SO FAR and LAST EXCHANGES",
      "(to you," in conv_blk and "(to you," in exch_blk and "(to A stranger," not in conv_blk)
fake_other = _FakeClient()
main.run_dialogue_generation(fake_other, met_npc, hist, conn, all_chars)
userm_other = next(m["content"] for m in fake_other.calls[-1]["messages"] if m["role"] == "user")
check("lord's masked line stays `to A stranger` in another soul's prompt",
      "(to A stranger," in userm_other and "(to you," not in userm_other)

# --- Earshot doors assertions ---
doors_ln = next((ln for ln in userm.splitlines() if ln.startswith("The doors of this room")), "")
check("outdoors lists only the earshot door (Dye Shop), never the far door (Mill Hall)",
      "Dye Shop" in doors_ln and "Mill Hall" not in doors_ln, doors_ln)
earshot.note_spots(town_id, now_m, [])
fake_unplaced = _FakeClient()
main.run_dialogue_generation(fake_unplaced, dyer, hist, conn, all_chars)
userm_unpl = next(m["content"] for m in fake_unplaced.calls[-1]["messages"] if m["role"] == "user")
check("outdoors with no street position lists zero doors",
      "The doors of this room" not in userm_unpl)
earshot.note_spots(town_id, now_m, [
    {"id": dyer_id, "x": 12.0, "z": 12.0, "bailey": False},
    {"id": unmet_id, "x": 14.0, "z": 12.0, "bailey": False},
    {"id": met_id, "x": 15.0, "z": 12.0, "bailey": False},
])

# --- Foreign-county / unknown noble outdoors -> DYN_STATION_STANDING_TITLED_OPEN ---
from db import lieges as _lieges_sp  # noqa: E402
foreign_cty = None
for (_cid_f, _tid_f) in rows(
    "MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->(c:LocationNode {type: 'County'}) "
    "WHERE c.id <> $c RETURN c.id, t.id ORDER BY c.id", {"c": county_id}):
    _cur, _seen, _mine = _tid_f, set(), False
    for _ in range(6):
        if not _cur or _cur in _seen:
            break
        _seen.add(_cur)
        if _lieges_sp.holder_of(conn, _cur) == pid:
            _mine = True
            break
        _cur = _lieges_sp.title_liege(conn, _cur)
    if not _mine:
        foreign_cty = _cid_f
        break
if foreign_cty:
    foreign_town = "loc_probe_foreign_town"
    mint_loc(foreign_town, "Farwick", "Settlement", json.dumps({"kind": "Town"}))
    if not rows("MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode {id: $s}) RETURN s.id",
                {"c": foreign_cty, "s": foreign_town}):
        conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) "
                     "CREATE (c)-[:CONTAINS]->(s)", {"c": foreign_cty, "s": foreign_town})
    conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h",
                 {"id": plain_id, "h": foreign_town})
    main.ensure_has_met(conn, plain_id, pid)
    nk.ensure_knows_name(conn, plain_id, pid, "probe", 0)
    fake_for = _FakeClient()
    main.run_dialogue_generation(fake_for, plain, hist, conn, [player, plain])
    sysm_for = next(m["content"] for m in fake_for.calls[-1]["messages"] if m["role"] == "system")
    check("outdoors before a titled noble who does not hold her lands uses TITLED_OPEN",
          "under this roof" not in sysm_for
          and "rank commands courtesy wherever you meet" in sysm_for)

# --- Masks assertions ---
bodies_ln = next((ln for ln in userm.splitlines() if ln.startswith("BODIES AROUND YOU")), "")
ear_ln = next((ln for ln in userm.splitlines() if ln.startswith("PRESENT WITHIN EARSHOT")), "")
ppl_ln = next((ln for ln in userm.splitlines() if ln.startswith("Those present, each with the id")), "")
check("unmet bystander masked in BODIES AROUND YOU, EARSHOT, and Those present [cN]",
      "Gwerful Atwood" not in bodies_ln and "A woman:" in bodies_ln
      and "Gwerful Atwood" not in ear_ln and "A woman" in ear_ln
      and "Gwerful Atwood" not in ppl_ln and "A woman [c" in ppl_ln)
check("met soul stays named in BODIES AROUND YOU and Those present [cN]",
      "Aldhelm Miller:" in bodies_ln and "Aldhelm Miller [c" in ppl_ln)

# --- Day (no light line) & Midnight with player's lantern lit ---
set_clock(datetime.date(1066, 1, 1), 12 * 60)
fake_day = _FakeClient()
main.run_dialogue_generation(fake_day, dyer, hist, conn, all_chars)
userm_day = next(m["content"] for m in fake_day.calls[-1]["messages"] if m["role"] == "user")
check("outdoors by day has no THE LIGHT line", "THE LIGHT" not in userm_day)

set_clock(datetime.date(1066, 1, 1), 23 * 60 + 30)
lk.grant_kit(conn, pid)
lanterns = [r for r in lk._kit_rows(conn, pid) if r["blob"].get("light") == "lantern"]
if lanterns:
    lk.set_carried(conn, pid, lanterns[0]["id"], True, room_id=town_id)
    ls.clear_caches()
fake_mid = _FakeClient()
main.run_dialogue_generation(fake_mid, dyer, hist, conn, all_chars)
userm_mid = next(m["content"] for m in fake_mid.calls[-1]["messages"] if m["role"] == "user")
check("outdoors at midnight with player's lantern lit uses open-air lit/dim line",
      "It is night in the open, with a little light about" in userm_mid
      or "It is night, but there is light enough here in the open" in userm_mid,
      next((ln for ln in userm_mid.splitlines() if "THE LIGHT" in ln), ""))

# --- Indoors regression check (inside Dye Shop room at 4:53 PM on 1 Jan) ---
set_clock(datetime.date(1066, 1, 1), 16 * 60 + 53)
move_engine._write_both(pid, rm_near)
move_engine._write_both(dyer_id, rm_near)
fake_in = _FakeClient()
main.run_dialogue_generation(fake_in, dyer, hist, conn, [player, dyer])
sysm_in = next(m["content"] for m in fake_in.calls[-1]["messages"] if m["role"] == "system")
userm_in = next(m["content"] for m in fake_in.calls[-1]["messages"] if m["role"] == "user")
check("indoors keeps room scene line and household evening wording",
      "Here in the room" in sysm_in and "the household still up" in userm_in)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
