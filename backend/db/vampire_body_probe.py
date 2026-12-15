"""
Vampire body probe (vampires epic, builder A, 2026-09-29).

What this pins:

  * AGELESS (R4): a vampire aged 70 turned at 25 is DESCRIBED and PAINTED as
    25 (physique.describe_physique / figure_of, portrait.compose's painted
    age and "N-year-old" subject) while the spec's true age stays 70; a mortal
    sheet's words are byte-identical to HEAD's physique.py.
  * OLD AGE (R5): the lifecycle census never kills or ages-ill a vampire, and
    the daily pass calls vampire.daily_pass once per crossed day.
  * THE FORGE (V1, R14): a soul dealt Vampire is Strong (Frail struck), its
    sheet is the roll at its turned age with `turned_age` stamped, turned_age
    = min(age, 18 + 0..17) on vampire:turned:{cid}; the global random stream
    is left exactly where HEAD leaves it; every MORTAL soul comes out
    byte-identical to HEAD's generator (pinned digest printed). A vampire
    sibling stays Strong through the blood's inherited Frail; a vampire and a
    mortal twin are never locked into one body.
  * THE SCHEDULE (R13): castle_room_target sends a vampire indoors from an
    outdoor post by day — never a mortal, never a vampire by night.
  * THE SUN (V1): vampire_sun.sun_check makes a vampire Sun-sick outdoors by
    day only — not indoors, not at night, not a mortal; the player too; a
    soul on the road counts as outdoors.

Run through the runner (pristine world copy):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe vampire_body_probe
"""
import datetime
import hashlib
import json
import os
import random
import subprocess
import sys
import types
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)

import kuzu  # noqa: E402

from db import physique as P  # noqa: E402
from db import world_paths  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  [{detail}]" if detail and not cond else ""))


_DB_DIR = os.path.dirname(os.path.abspath(__file__))


def head_module(name, relpath):
    """HEAD's copy of a module, loaded from git under its real path (so its
    own data files resolve). None when git cannot give it."""
    try:
        src = subprocess.run(
            ["git", "show", f"HEAD:backend/db/{relpath}"], cwd=_DB_DIR,
            capture_output=True, check=True).stdout.decode("utf-8")
    except Exception as exc:
        print(f"(HEAD {relpath} unavailable: {exc})")
        return None
    mod = types.ModuleType(name)
    mod.__file__ = os.path.join(_DB_DIR, relpath)
    exec(compile(src, mod.__file__, "exec"), mod.__dict__)
    return mod


# ---------------------------------------------------------------------------
# 1. ageless: describe_physique and figure_of
# ---------------------------------------------------------------------------
print("\n--- ageless: the words ---")
from db import vampire as V  # noqa: E402

young = P.roll_physique("vprobe-body-1", "Male", 25, ["Strong"])
vamp_sheet = dict(young, turned_age=25)
check("apparent_age reads turned_age", V.apparent_age(vamp_sheet, 70) == 25)
check("shown_age: vampire 70 shows 25", P.shown_age(vamp_sheet, 70) == 25)
check("shown_age: mortal unchanged", P.shown_age(young, 70) == 70)
check("describe: vampire 70 reads as 25",
      P.describe_physique(vamp_sheet, "Male", 70, cid="vprobe-body-1",
                          physical_traits=["Strong"])
      == P.describe_physique(young, "Male", 25, cid="vprobe-body-1",
                             physical_traits=["Strong"]))
check("figure_of: vampire bucket is the apparent age's",
      P.figure_of(vamp_sheet, "Male", 70)["age_bucket"] == P.age_bucket(25))

# A grey sheet at 50: the greying words go with the apparent age.
grey = dict(young, hair_colour="grey")
check("describe: a greying 50 turned at 25 is not 'greying'",
      "greying" not in P.describe_physique(dict(grey, turned_age=25), "Male", 50,
                                           cid="vprobe-body-1")
      and "greying" in P.describe_physique(grey, "Male", 50, cid="vprobe-body-1"))

# Mortal words byte-identical to HEAD's physique.py.
P_HEAD = head_module("physique_head", "physique.py")
if P_HEAD is not None:
    same, n, h = True, 0, hashlib.sha1()
    rng = random.Random(11)
    for i in range(400):
        cid = f"vprobe-mortal-{i}"
        sex = "Female" if i % 2 else "Male"
        age = rng.randint(1, 85)
        traits = rng.choice([[], ["Strong"], ["Frail"], ["Homely"], ["Albino"]])
        sheet = P.roll_physique(cid, sex, age, traits)
        for a in (age, age + 20):
            now = P.describe_physique(sheet, sex, a, cid=cid, physical_traits=traits)
            was = P_HEAD.describe_physique(sheet, sex, a, cid=cid,
                                           physical_traits=traits)
            fig = P.figure_of(sheet, sex, a, traits) == P_HEAD.figure_of(
                sheet, sex, a, traits)
            same = same and now == was and fig
            h.update(now.encode())
            n += 1
    check(f"mortal describe/figure identical to HEAD ({n} lines)", same)
    print(f"   mortal describe digest {h.hexdigest()[:16]}")

# ---------------------------------------------------------------------------
# 2. ageless: the painter
# ---------------------------------------------------------------------------
print("\n--- ageless: the painter ---")
from db import portrait as PT  # noqa: E402


def _rec(cid, sheet):
    return {"id": cid, "name": "Probe Soul", "gender": "Male",
            "physique": json.dumps(sheet), "physical_traits": ["Strong"],
            "visible_traits": [], "roles": ["Resident"], "is_noble": False,
            "clothing": "", "physical_description": "", "gold": 10}


spec_v = PT.compose(_rec("vprobe-body-1", vamp_sheet), 70, [])
spec_m = PT.compose(_rec("vprobe-body-1", young), 70, [])
spec_y = PT.compose(_rec("vprobe-body-1", young), 25, [])
check("compose: vampire painted at the apparent age",
      spec_v.paint_age == PT.painted_age(25), f"{spec_v.paint_age}")
check("compose: vampire spec keeps the TRUE age", spec_v.age == 70)
check("compose: the subject's number is the apparent one",
      f"a {PT.painted_age(25)}-year-old" in spec_v.subject, spec_v.subject[:60])
check("compose: vampire 70 paints as the same soul at 25",
      spec_v.subject == spec_y.subject and spec_v.skin == spec_y.skin
      and spec_v.head_desc == spec_y.head_desc)
check("compose: a mortal 70 paints as 70",
      spec_m.paint_age == PT.painted_age(70) and spec_m.age == 70)

# ---------------------------------------------------------------------------
# 3. the forge
# ---------------------------------------------------------------------------
print("\n--- the forge ---")
from db import generator as G  # noqa: E402
G_HEAD = head_module("generator_head", "generator.py")
start = datetime.date(1066, 1, 1)

_CONDITIONS = set(G.load_traits().get("hidden_personality_conditions", {}))
if G_HEAD is not None:
    same, n_mortal, n_vamp, h = True, 0, 0, hashlib.sha1()
    state_same = True
    for k in range(700):
        random.seed(90000 + k)
        a = G.generate_character(f"S{k}", 16 + k % 60, "Male" if k % 2 else "Female",
                                 current_date=start)
        st_a = random.getstate()
        random.seed(90000 + k)
        b = G_HEAD.generate_character(f"S{k}", 16 + k % 60,
                                      "Male" if k % 2 else "Female",
                                      current_date=start)
        st_b = random.getstate()
        state_same = state_same and st_a == st_b
        if V.is_vampire(b.hidden_traits) or V.is_vampire(a.hidden_traits):
            n_vamp += 1
            continue
        n_mortal += 1
        # AGAINST NATURE HAS ITS OWN ROLL (drama arcs round 6): a Homosexual
        # or Bisexual soul's scandal draw is now made over a pool without it,
        # and the trait comes from its own stream, so for those souls only the
        # hidden CONDITION is compared; every other soul's hidden traits must
        # be HEAD's exactly. The draw COUNT is pinned by the stream check below.
        def _hid(c):
            if c.sexuality in ("Homosexual", "Bisexual"):
                return [t for t in c.hidden_traits if t in _CONDITIONS]
            return list(c.hidden_traits)
        fa = (a.visible_traits, a.physical_traits, _hid(a), a.physique,
              a.health, a.piety, a.stress, a.sexuality, str(a.dob))
        fb = (b.visible_traits, b.physical_traits, _hid(b), b.physique,
              b.health, b.piety, b.stress, b.sexuality, str(b.dob))
        # ids are uuid4 (not seeded) — the sheets are keyed on them, so the
        # body is compared through a re-roll on a shared id below instead.
        fa = fa[:3] + fa[4:]
        fb = fb[:3] + fb[4:]
        same = same and fa == fb
        h.update(json.dumps(fa, default=str).encode())
    check(f"mortal forge souls identical to HEAD ({n_mortal} souls, "
          f"{n_vamp} natural vampires skipped)", same)
    check("the global random stream ends where HEAD's does", state_same)
    print(f"   mortal forge digest {h.hexdigest()[:16]}")

# Forced vampires: every draw the same as HEAD's, the body the vampire's.
_orig_draw = G._draw_scandalous
G._draw_scandalous = lambda w, c: "Vampire"
if G_HEAD is not None:
    G_HEAD._draw_scandalous = lambda w, c: "Vampire"
G.set_scandal_rates(scandal=1.0)
if G_HEAD is not None:
    G_HEAD.set_scandal_rates(scandal=1.0)
ok_body = ok_turn = ok_sheet = ok_stream = ok_frail = True
saw_frail = 0
for k in range(300):
    age = 16 + k % 70
    random.seed(50000 + k)
    c = G.generate_character(f"V{k}", age, "Male" if k % 2 else "Female",
                             current_date=start)
    st_a = random.getstate()
    if G_HEAD is not None:
        random.seed(50000 + k)
        hc = G_HEAD.generate_character(f"V{k}", age, "Male" if k % 2 else "Female",
                                       current_date=start)
        ok_stream = ok_stream and random.getstate() == st_a
        if "Frail" in hc.physical_traits:
            saw_frail += 1
    if not V.is_vampire(c.hidden_traits):
        ok_body = False
        continue
    ok_frail = ok_frail and "Frail" not in c.physical_traits
    ok_body = ok_body and "Strong" in c.physical_traits
    sheet = json.loads(c.physique)
    t = sheet.get("turned_age")
    want = G.vampire_turned_age(c.id, age)
    ok_turn = ok_turn and t == want and 16 <= t <= min(age, 35)
    rolled = P.roll_physique(c.id, c.gender, t, c.physical_traits,
                             visible_traits=c.visible_traits)
    ok_sheet = ok_sheet and dict(rolled, turned_age=t) == sheet
check("forge vampire: Strong in, Frail out", ok_body and ok_frail,
      f"frail seen at HEAD {saw_frail}")
check("forge vampire: turned_age = min(age, 18+0..17) on its own stream", ok_turn)
check("forge vampire: the sheet is the roll at the turned age", ok_sheet)
check("forge vampire: no draw added or moved in the global stream", ok_stream)
check("forge vampire: an old one is painted young",
      P.shown_age(json.loads(c.physique), 85) <= 35)

# A vampire sibling keeps Strong through an inherited Frail.
from db import population_engine as PE  # noqa: E402
random.seed(4242)
sib = G.generate_character("Sib", 40, "Male", current_date=start)


class _Always:
    def random(self):
        return 0.0


PE._sibling_inherit(sib, "Male", 40, ["Frail"], _Always())
sheet = json.loads(sib.physique)
check("vampire sibling: inherited Frail cannot unmake Strong",
      "Strong" in sib.physical_traits and "Frail" not in sib.physical_traits)
check("vampire sibling: the re-roll keeps turned_age",
      sheet.get("turned_age") == G.vampire_turned_age(sib.id, 40))

G._draw_scandalous = _orig_draw
G.set_scandal_rates(scandal=0.15)

# A vampire and a mortal twin are never one body.
realm = PE.Realm()
twins = []
for i in range(2000):
    ids = sorted([f"vtw{i}a", f"vtw{i}b"])
    if P.identical_twin_plan([ids], {ids[0]: "Male", ids[1]: "Male"}, None):
        twins = ids
        break
if twins:
    ca = G.generate_character("TwinA", 30, "Male", current_date=start)
    cb = G.generate_character("TwinB", 30, "Male", current_date=start)
    ca.id, cb.id = twins
    ca.physique = json.dumps(P.roll_physique(ca.id, "Male", 30, ca.physical_traits))
    cb.physique = json.dumps(P.roll_physique(cb.id, "Male", 30, cb.physical_traits))
    cb.hidden_traits = ["Vampire"]
    ca.hidden_traits = []
    ca.twin_ids, cb.twin_ids = [cb.id], [ca.id]
    realm.characters = [{"char": ca, "role": None, "relation": None,
                         "relative_to": None},
                        {"char": cb, "role": None, "relation": None,
                         "relative_to": None}]
    plan = PE.mark_identical_twins(realm)
    check("mixed twins: a vampire and a mortal are not locked",
          not plan and "twin_anchor" not in json.loads(cb.physique)
          and "twin_anchor" not in json.loads(ca.physique))
    # twin_anchor law: a follower keeps its own turned_age through a re-lock.
    fp = dict(json.loads(cb.physique), turned_age=22)
    ap = dict(json.loads(ca.physique), turned_age=30)
    P.lock_to_anchor(fp, ap, ca.id)
    check("lock_to_anchor: the follower keeps its own turned_age",
          fp.get("turned_age") == 22)
    fp2 = json.loads(cb.physique)
    P.lock_to_anchor(fp2, ap, ca.id)
    check("lock_to_anchor: a mortal follower never takes the anchor's",
          "turned_age" not in fp2)
else:
    check("mixed twins: an identical pair was found to test", False)

# ---------------------------------------------------------------------------
# 4. the schedule
# ---------------------------------------------------------------------------
print("\n--- the schedule ---")
from db import schedule_model as S  # noqa: E402
from db import vampire_sun as VS  # noqa: E402

by_role = {r: [f"room_{r}"] for r in S.WATCH_POSTS}
by_role.update({"great_hall": ["room_hall"], "stables": ["room_stables"],
                "__fort__": ["fort_x"]})
summer = "1066-06-21"
knight_v = S.castle_room_target("vk1", "household_knight", 12, summer, by_role,
                                [], "bed_vk1", is_vampire=True)
knight_m = S.castle_room_target("vk1", "household_knight", 12, summer, by_role,
                                [], "bed_vk1")
check("schedule: a mortal knight drills in the yard at noon",
      knight_m == "room_courtyard", knight_m)
check("schedule: a vampire knight keeps to the hall at noon",
      knight_v == "room_hall", knight_v)
groom_v = S.castle_room_target("vg1", "groom", 10, summer, by_role, [], "bed_vg1",
                               is_vampire=True)
check("schedule: a vampire groom is out of the stables by day",
      groom_v == "room_hall", groom_v)
nohall = {k: v for k, v in by_role.items() if k != "great_hall"}
check("schedule: no hall -> the vampire's own chamber",
      S.castle_room_target("vk1", "household_knight", 12, summer, nohall, [],
                           "bed_vk1", is_vampire=True) == "bed_vk1")
night_guard = next(f"vn{i}" for i in range(500) if S._watch_shift(f"vn{i}") == 2)
g_night = S.castle_room_target(night_guard, "guard", 1, summer, by_role, [],
                               "bed_g", is_vampire=True)
check("schedule: the sun is down at 01:00 midsummer", not VS.sun_in_hour(summer, 1))
check("schedule: a vampire stands the night watch outdoors",
      g_night in {f"room_{r}" for r in S.WATCH_POSTS}, g_night)
check("schedule: a mortal answers exactly as without the flag",
      all(S.castle_room_target(f"vm{i}", key, h, summer, by_role, [], "b")
          == S.castle_room_target(f"vm{i}", key, h, summer, by_role, [], "b",
                                  is_vampire=False)
          for i in range(20) for key in ("guard", "groom", None)
          for h in range(24)))

# ---------------------------------------------------------------------------
# 5. the graph: the census, the daily pass, the sun
# ---------------------------------------------------------------------------
print("\n--- the graph ---")
db = kuzu.Database(world_paths.db_file())
conn = kuzu.Connection(db)
from db import lifecycle_engine as LC  # noqa: E402
from db import temp_traits_engine as TT  # noqa: E402

TT.ensure_temp_traits_schema(conn)


def rows(q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


souls = rows("MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
             "AND c.dob IS NOT NULL AND NOT 'Player' IN c.roles "
             "RETURN c.id, c.hidden_traits ORDER BY c.id LIMIT 3")
player = rows("MATCH (c:Character) WHERE 'Player' IN c.roles "
              "RETURN c.id ORDER BY c.id LIMIT 1")
if len(souls) < 3 or not player:
    check("world has souls and a player", False)
else:
    vamp_id, mort_id, spare_id = souls[0][0], souls[1][0], souls[2][0]
    player_id = player[0][0]
    old_dob = datetime.date(990, 3, 1)
    for cid in (vamp_id, mort_id):
        conn.execute("MATCH (c:Character {id: $id}) SET c.dob = $d, "
                     "c.sick_until_day = 0, c.health = 80", {"id": cid, "d": old_dob})
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": vamp_id, "h": ["Vampire"]})
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": mort_id, "h": []})

    # -- the census: every old soul's die comes up death
    killed, ill = [], []
    saved = {k: getattr(LC, k) for k in (
        "h01", "_safe_kill", "take_ill", "_birthday_pass", "_levelup_catchup",
        "_sickbed_end", "_conception_pass", "_lovers_month_pass", "_give_birth",
        "_foreshadow")}
    LC.h01 = lambda key: 0.0
    LC._safe_kill = lambda conn_, cid, cause, at, ev: killed.append(cid)
    LC.take_ill = lambda conn_, cid, *a, **k: ill.append(cid)
    for k in ("_birthday_pass", "_levelup_catchup", "_sickbed_end",
              "_conception_pass", "_lovers_month_pass", "_give_birth",
              "_foreshadow"):
        setattr(LC, k, lambda *a, **kw: None)
    import db.matchmaking as _mm
    _mm_daily = _mm.daily
    _mm.daily = lambda *a, **k: None
    day = datetime.date(1066, 3, 1).toordinal()
    try:
        LC._run_day(conn, day, [], {})
    finally:
        for k, v in saved.items():
            setattr(LC, k, v)
        _mm.daily = _mm_daily
    check("census: an old mortal dies on a death die", mort_id in killed)
    check("census: an old vampire never does", vamp_id not in killed
          and vamp_id not in ill)

    # -- the daily pass calls vampire.daily_pass once per crossed stretch
    calls = []
    _vd = V.daily_pass
    _ls, _ss, _rd = LC._load_state, LC._save_state, LC._run_day
    V.daily_pass = lambda conn_, now: calls.append(now) or 0
    LC._load_state = lambda conn_: {"day": day - 3, "first_day": day - 100}
    LC._save_state = lambda conn_, st: None
    LC._run_day = lambda *a, **k: None
    try:
        n = LC.daily_pass(conn, day, [])
    finally:
        V.daily_pass, LC._load_state, LC._save_state, LC._run_day = _vd, _ls, _ss, _rd
    check("daily pass: vampire.daily_pass called once, at today's midnight",
          n == 3 and calls == [day * 1440], f"{n} {calls}")

    # -- the sun
    def node_where(q):
        r = rows(q)
        return r[0][0] if r else None
    outdoor = node_where("MATCH (l:LocationNode) WHERE l.type = 'Settlement' "
                         "RETURN l.id ORDER BY l.id LIMIT 1") \
        or node_where("MATCH (l:LocationNode) WHERE l.type = 'Fortification' "
                      "RETURN l.id ORDER BY l.id LIMIT 1")
    indoor = node_where("MATCH (l:LocationNode) WHERE l.type = 'Structure' "
                        "RETURN l.id ORDER BY l.id LIMIT 1")
    check("sun: the world has open ground and a roof", bool(outdoor and indoor))
    check("sun: open_sky tells them apart",
          VS.open_sky(conn, outdoor) and not VS.open_sky(conn, indoor))
    noon = datetime.date(1066, 6, 21).toordinal() * 1440 + 12 * 60
    midnight = datetime.date(1066, 6, 21).toordinal() * 1440 + 60

    def sick(cid, now):
        return any(t["trait"] == VS.SUN_SICK
                   for t in TT.get_active_temp_traits(conn, cid, now))

    def clear(cid):
        TT.remove_temp_trait(conn, cid, VS.SUN_SICK)

    # Clear seeded weather_state so the clear-sky noon checks below do not
    # depend on whichever weather front a booted world happened to seed.
    from db import weather as W
    W.ensure_schema(conn)
    conn.execute("MATCH (g:GameState) SET g.weather_state = ''")

    got = VS.sun_check(conn, midnight, locations={vamp_id: outdoor}, force=True)
    check("sun: nobody is sun-sick at night", not got and not sick(vamp_id, midnight))
    got = VS.sun_check(conn, noon, locations={vamp_id: indoor}, force=True)
    check("sun: a vampire under a roof at noon is well",
          not got and not sick(vamp_id, noon))
    got = VS.sun_check(conn, noon, locations={vamp_id: outdoor, mort_id: outdoor},
                       force=True)
    check("sun: a vampire outdoors at noon is Sun-sick",
          vamp_id in got and sick(vamp_id, noon))
    check("sun: a mortal outdoors at noon is not", mort_id not in got
          and not sick(mort_id, noon))
    check("sun: it wears off a few hours later",
          sick(vamp_id, noon + VS.SUN_SICK_MIN - 1)
          and not sick(vamp_id, noon + VS.SUN_SICK_MIN + 1))
    VS.sun_check(conn, noon + 60, locations={vamp_id: outdoor}, force=True)
    check("sun: refreshed while the exposure lasts",
          sick(vamp_id, noon + 60 + VS.SUN_SICK_MIN - 1))
    clear(vamp_id)
    check("sun: once an hour without force",
          VS.sun_check(conn, noon + 120, locations={vamp_id: outdoor}) == [vamp_id]
          and VS.sun_check(conn, noon + 130, locations={vamp_id: outdoor}) == [])
    clear(vamp_id)
    got = VS.sun_check(conn, noon, locations={}, travelling={vamp_id}, force=True)
    check("sun: a vampire on the road is outdoors", vamp_id in got)
    clear(vamp_id)
    got = VS.sun_check(conn, noon, locations={}, force=True)
    check("sun: an unobserved NPC is not simulated", vamp_id not in got)

    # THE PULSE (live run 2026-09-29: out 15:00-15:45, missed by the hourly
    # check that looked only at 15:00, when she was indoors).
    VS._STRUCK_AT.clear()
    VS._PULSE_ROWS["rows"] = None
    got = VS.sun_check(conn, noon + 180, locations={vamp_id: indoor},
                       force=True)
    check("sun pulse: the hour's check found her indoors", vamp_id not in got)
    got = VS.pulse_check(conn, noon + 200,
                         locations={vamp_id: outdoor, mort_id: outdoor},
                         travelling=set())
    check("sun pulse: a pulse inside the hour catches her in the yard",
          vamp_id in got and sick(vamp_id, noon + 200), str(got))
    check("sun pulse: ...never a mortal", mort_id not in got)
    check("sun pulse: re-struck at most every PULSE_GAP_MIN",
          VS.pulse_check(conn, noon + 205, locations={vamp_id: outdoor},
                         travelling=set()) == []
          and VS.pulse_check(conn, noon + 200 + VS.PULSE_GAP_MIN,
                             locations={vamp_id: outdoor},
                             travelling=set()) == [vamp_id])
    clear(vamp_id)
    VS._STRUCK_AT.clear()
    check("sun pulse: nothing at night, nothing under a roof",
          VS.pulse_check(conn, midnight, locations={vamp_id: outdoor},
                         travelling=set()) == []
          and VS.pulse_check(conn, noon + 240, locations={vamp_id: indoor},
                             travelling=set()) == [])
    VS._STRUCK_AT.clear()

    ph = rows("MATCH (c:Character {id: $id}) RETURN c.hidden_traits",
              {"id": player_id})[0][0]
    conn.execute("MATCH (c:Character {id: $id}) SET c.hidden_traits = $h",
                 {"id": player_id, "h": list(ph or []) + ["Vampire"]})
    got = VS.sun_check(conn, noon, locations={player_id: outdoor}, force=True)
    check("sun: the vampire player outdoors at noon is Sun-sick",
          player_id in got and sick(player_id, noon))
    TT.remove_temp_trait(conn, player_id, VS.SUN_SICK)
    got = VS.sun_check(conn, noon, locations={player_id: indoor}, force=True)
    check("sun: the vampire player indoors is well", player_id not in got)
    got = VS.sun_check(conn, noon, locations={}, force=True)
    ploc = VS._located_in(conn, player_id)
    want = VS.open_sky(conn, ploc) and not VS.sky_sheltered(conn, ploc, noon)
    check("sun: the player off the live map is judged by LOCATED_IN",
          (player_id in got) == want)

    # Weather shield: overcast / snow fronts shield vampires under open sky
    clim = W.climate_table(conn)
    w_node = outdoor
    w_cid = W._resolve_county(conn, clim, node_id=w_node)
    if not w_cid or not (clim["counties"].get(w_cid) or {}).get("neighbours"):
        for cand_row in rows("MATCH (l:LocationNode) WHERE l.type IN ['Settlement', 'Fortification'] "
                             "RETURN l.id ORDER BY l.id"):
            cc = W._resolve_county(conn, clim, node_id=cand_row[0])
            if cc and (clim["counties"].get(cc) or {}).get("neighbours"):
                w_node, w_cid = cand_row[0], cc
                break
    w_county = clim["counties"].get(w_cid) if w_cid else None
    check("sun weather: resolved county for open-sky weather test", w_county is not None)
    if w_county is not None:
        rad = max(120.0, float(clim.get("mean_dist") or 60.0) * 2.0)
        june_day = datetime.date(1066, 6, 21).toordinal()
        overcast_st = {
            "cursor": june_day,
            "fronts": [{
                "id": "probe_ov", "kind": "overcast",
                "x": w_county["x"], "y": w_county["y"], "r": rad,
                "strength": 0.85, "vx": 0.0, "vy": 0.0,
                "born": june_day, "life": 3,
            }],
            "snow": {},
        }
        conn.execute("MATCH (g:GameState) SET g.weather_state = $s",
                     {"s": json.dumps(overcast_st)})
        clear(vamp_id)
        clear(player_id)
        VS._STRUCK_AT.clear()
        ov_w = W.weather_at(conn, node_id=w_node, minute=12 * 60)
        check("sun weather: overcast front shields outdoor sky",
              ov_w.get("sky") == "overcast" and VS.sky_sheltered(conn, w_node, noon),
              str(ov_w))
        got_ov = VS.sun_check(conn, noon, locations={vamp_id: w_node, player_id: w_node},
                              force=True)
        got_ov_p = VS.pulse_check(conn, noon + 20,
                                  locations={vamp_id: w_node, player_id: w_node},
                                  travelling=set())
        check("sun weather: nobody is Sun-sick outdoors under overcast skies",
              not got_ov and not got_ov_p and not sick(vamp_id, noon) and not sick(player_id, noon),
              f"sun={got_ov} pulse={got_ov_p}")

        jan_day = datetime.date(1066, 1, 15).toordinal()
        jan_noon = jan_day * 1440 + 12 * 60
        snow_st = {
            "cursor": jan_day,
            "fronts": [{
                "id": "probe_sn", "kind": "snow",
                "x": w_county["x"], "y": w_county["y"], "r": rad,
                "strength": 0.80, "vx": 0.0, "vy": 0.0,
                "born": jan_day, "life": 3,
            }],
            "snow": {},
        }
        conn.execute("MATCH (g:GameState) SET g.weather_state = $s",
                     {"s": json.dumps(snow_st)})
        clear(vamp_id)
        clear(player_id)
        VS._STRUCK_AT.clear()
        sn_w = W.weather_at(conn, node_id=w_node, minute=12 * 60)
        check("sun weather: snow/precip front shields outdoor sky",
              VS.sun_up(datetime.date(1066, 1, 15), 12 * 60)
              and sn_w.get("sky") in ("snow", "rain")
              and VS.sky_sheltered(conn, w_node, jan_noon),
              str(sn_w))
        got_sn = VS.sun_check(conn, jan_noon, locations={vamp_id: w_node, player_id: w_node},
                              force=True)
        check("sun weather: nobody is Sun-sick outdoors during snow/precip",
              not got_sn and not sick(vamp_id, jan_noon) and not sick(player_id, jan_noon),
              str(got_sn))

        # Restoring clear weather lets the sun strike again
        conn.execute("MATCH (g:GameState) SET g.weather_state = ''")
        clear(vamp_id)
        VS._STRUCK_AT.clear()
        got_clr = VS.sun_check(conn, noon, locations={vamp_id: w_node}, force=True)
        check("sun weather: clear sky strikes again once weather_state is cleared",
              not VS.sky_sheltered(conn, w_node, noon) and vamp_id in got_clr,
              str(got_clr))

    conn.close()
    db.close()

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
if FAILED:
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1)
