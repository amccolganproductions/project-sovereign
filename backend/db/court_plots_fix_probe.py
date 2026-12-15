"""Offline probe for the C4 review blockers (court_plots / court_plot_outcomes), fixtures of its own.

  0. an off-screen blade strike names no room (the Fortification is not one room of sixty witnesses and guards);
  1. a spouse / councillor who lives elsewhere is no member of the court's tier; one who lives in a Structure or
     Room of the fort is; a plot whose leader has moved out is abandoned;
  2. a home_id that is a Structure or a Room resolves to its Fortification (world rulers, snapshot, poison care,
     the live-fort exclusion);
  3. catch-up equivalence: a poisoned off-screen lord with a physician ends the same after N one-day lifecycle
     passes as after ONE N-day jump (the cure is rolled day by day, before each day's doom).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe court_plots_fix_probe
"""
import datetime
import os
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import bodies, conditions, court_plots, death_engine, drama_engine as de  # noqa: E402
from db import lifecycle_engine as lc, plots, schema, skills  # noqa: E402
from db import temp_traits_engine as tte  # noqa: E402

PASS, FAIL = 0, 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {label}")
    else:
        FAIL += 1
        print(f"FAIL {label} -- {detail}")
    return bool(cond)


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def mk_loc(conn, lid, ltype, parent=""):
    conn.execute(
        "CREATE (:LocationNode {id: $id, name: $id, type: $t, x: 0.0, y: 0.0, elevation: 0.0, local_x: 0.0, "
        "local_y: 0.0, width: 10.0, height: 10.0, z_level: 0, polygon: '', footprint: '', blob: '', "
        "visual_buildings: '', visual_roads: ''})", {"id": lid, "t": ltype})
    if parent:
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                     {"a": parent, "b": lid})


def mk_soul(conn, cid, *, roles=("Courtier",), home="", loc="", noble=False, traits=(), council_of="",
            learning=None, dob=datetime.date(1038, 6, 15)):
    conn.execute(
        "CREATE (:Character {id: $id, name: $id, gender: 'Male', sexuality: 'Heterosexual', dob: $dob, "
        "is_noble: $nb, is_placeholder: false, is_dead: false, death_cause: '', health: 100, piety: 0, stress: 0, "
        "gold: 0, military_strength: 0, voice_profile: '', roles: $roles, goals: [], visible_traits: $vt, "
        "hidden_traits: [], physical_traits: [], physique: '', physical_description: '', "
        "personality_description: '', clothing: '', outfit: '', secret: '', values: [], soul: '', outlook: 0, "
        "dynasty: '', council_of: $co, serves_cid: '', temp_traits: '[]', sick_until_day: 0, sick_fate: '', "
        "pregnant_by: '', last_drink_min: 0, last_intimacy_min: 0})",
        {"id": cid, "dob": dob, "nb": bool(noble), "roles": list(roles), "vt": list(traits), "co": council_of})
    if home:
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": home})
    if learning is not None:
        conn.execute("MATCH (c:Character {id: $c}) SET c.learning = $l", {"c": cid, "l": int(learning)})
    if loc:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc})
    return cid


def census(conn, cids):
    out = {}
    for cid in cids:
        r = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.id, c.name, c.dob, c.gender, coalesce(c.health, 100), "
                       "coalesce(c.is_noble, false), coalesce(c.is_placeholder, false), c.roles, "
                       "coalesce(c.sick_until_day, 0), coalesce(c.sick_fate, ''), coalesce(c.visible_traits, []), "
                       "coalesce(c.hidden_traits, []), coalesce(c.temp_traits, '[]'), coalesce(c.is_dead, false)",
                 {"c": cid})
        if r and not r[13]:
            out[cid] = {"cid": r[0], "name": r[1], "dob": r[2], "gender": r[3] or "Male", "health": int(r[4]),
                        "noble": bool(r[5]), "placeholder": bool(r[6]), "roles": list(r[7] or []),
                        "sick_until": int(r[8]), "sick_fate": r[9] or "", "visible_traits": list(r[10] or []),
                        "hidden_traits": list(r[11] or []), "temp_traits": r[12] or "[]", "vampire": False}
    return out


def dead(conn, cid):
    r = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false), coalesce(c.death_cause, '')",
             {"c": cid})
    return (bool(r[0]), str(r[1] or "")) if r else (False, "")


def main() -> int:
    if not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
        print("REFUSING to run: SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py")
        return 2
    db = kuzu.Database(os.environ["SOVEREIGN_PROBE_SRC_DB"])
    conn = kuzu.Connection(db)
    schema.ensure_migrations(conn)
    lc.configure(conn)
    tte.ensure_temp_traits_schema(conn)
    conditions.configure(conn)
    skills.ensure_schema(conn)
    de.ensure_schema(conn)
    bodies.configure(conn)
    death_engine.ensure_schema(conn)
    court_plots.configure(conn)

    g = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    D0 = g[0].toordinal() if g and g[0] and hasattr(g[0], "toordinal") else datetime.date(1066, 1, 1).toordinal()

    # ---- fixture: two castles, each fort > structure > room (materialised interiors)
    for f in ("cpf_fort", "cpf_fort2", "cpf_elsewhere"):
        mk_loc(conn, f, "Fortification")
    mk_loc(conn, "cpf_s1", "Structure", "cpf_fort")
    mk_loc(conn, "cpf_r1", "Room", "cpf_s1")
    mk_loc(conn, "cpf_s2", "Structure", "cpf_fort2")
    mk_loc(conn, "cpf_r2", "Room", "cpf_s2")

    # ------------------------------------------------------------------ 2. home normalisation
    print("=== 2. a Structure/Room home resolves to its Fortification ===")
    hm = court_plots._home_to_fort(conn, ["cpf_fort", "cpf_s1", "cpf_r1", "cpf_r2", "cpf_nowhere"])
    check("fort, structure and room homes all map to the fort; an unknown home is left out",
          hm.get("cpf_fort") == "cpf_fort" and hm.get("cpf_s1") == "cpf_fort" and hm.get("cpf_r1") == "cpf_fort"
          and hm.get("cpf_r2") == "cpf_fort2" and "cpf_nowhere" not in hm, str(hm))
    nodes = court_plots._fort_nodes(conn, ["cpf_fort"])
    check("the fort's node tree holds the fort, its structure and its room",
          nodes == {"cpf_fort": "cpf_fort", "cpf_s1": "cpf_fort", "cpf_r1": "cpf_fort"}, str(nodes))

    # ------------------------------------------------------------------ 1. tier needs presence
    print("=== 1. the court's tier is who stands at the court ===")
    mk_soul(conn, "cpf_ruler", roles=("Noble",), home="cpf_s1", noble=True)
    mk_soul(conn, "cpf_council_here", roles=("Noble",), home="cpf_s1", noble=True, council_of="cpf_ruler")
    mk_soul(conn, "cpf_council_away", roles=("Noble",), home="cpf_elsewhere", noble=True, council_of="cpf_ruler")
    mk_soul(conn, "cpf_wife_here", roles=("Noble",), home="cpf_r1", noble=True)
    mk_soul(conn, "cpf_wife_away", roles=("Noble",), home="cpf_elsewhere", noble=True)
    mk_soul(conn, "cpf_servant", roles=("Servant",), home="cpf_r1")
    for w in ("cpf_wife_here", "cpf_wife_away"):
        conn.execute("MATCH (a:Character {id: 'cpf_ruler'}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                     {"b": w})
    world = {"rulers": {"cpf_ruler": {"tids": [], "caps": [], "home": "cpf_fort", "top_tid": "", "rank": 1,
                                      "gold": 0, "player": False, "court_id": "cpf_fort"}},
             "holder": {}, "liege_of": {}, "court_ruler": {"cpf_fort": "cpf_ruler"}}
    courts = {"cpf_fort": {"court_id": "cpf_fort", "ruler": "cpf_ruler", "liege": "", "top_tid": "", "gold": 0,
                           "county_id": ""}}
    snap = court_plots._load_snap(conn, world, courts, D0, [], {}, {})
    tier, staff = set(courts["cpf_fort"]["tier"]), set(courts["cpf_fort"]["staff"])
    check("a councillor and a wife living in the fort's Structure/Room are in the tier",
          {"cpf_council_here", "cpf_wife_here", "cpf_ruler"} <= tier, f"tier={sorted(tier)}")
    check("a councillor and a wife living in ANOTHER castle are in neither tier nor staff",
          not ({"cpf_council_away", "cpf_wife_away"} & (tier | staff)), f"tier={sorted(tier)} staff={sorted(staff)}")
    check("a servant housed in a Room is staff", "cpf_servant" in staff, f"staff={sorted(staff)}")
    check("a Room-homed soul's snapshot home is the fort", snap.chars["cpf_wife_here"]["home"] == "cpf_fort",
          str(snap.chars["cpf_wife_here"]["home"]))

    # ---- a plot whose leader has moved out of the court is abandoned (not stepped)
    mk_soul(conn, "cpf_plotter", roles=("Noble",), home="cpf_elsewhere", noble=True)   # moved away after genesis
    mk_soul(conn, "cpf_victim", roles=("Noble",), home="cpf_s1", noble=True, council_of="cpf_ruler")
    pid = plots.create_plot(conn, kind="undermine", aim="slander", leader_id="cpf_plotter", target_id="cpf_victim",
                            court_id="cpf_fort", started_min=D0 * 1440, detail={"c4_plot": True},
                            state="brewing", place_id="cpf_fort")
    plot = plots.get_plot(conn, pid)
    snap2 = court_plots._load_snap(conn, world, courts, D0, [plot], {pid: plots.members_of(conn, pid)}, {})
    snap2.courts = courts
    stats = court_plots._empty()
    court_plots._step_plot(conn, snap2, world, plot, plots.members_of(conn, pid), courts["cpf_fort"], D0,
                           D0 * 1440 + 780, D0 // 7, [], stats)
    check("a plot whose leader no longer stands at the court is abandoned",
          (plots.get_plot(conn, pid) or {}).get("state") == "abandoned" and stats["abandoned"] == 1,
          str(plots.get_plot(conn, pid)))

    # ------------------------------------------------------------------ 0. blade names no room
    print("=== 0. an off-screen blade strike seats no castle household ===")
    from db import court_plot_outcomes as cpo, fight
    mk_soul(conn, "cpf_blade", roles=("Knight",), home="cpf_s1", loc="cpf_fort", noble=True, traits=("Brave",))
    mk_soul(conn, "cpf_prey", roles=("Noble",), home="cpf_s1", loc="cpf_fort", noble=True)
    for i in range(8):
        mk_soul(conn, f"cpf_guard{i}", roles=("Guard",), home="cpf_fort", loc="cpf_fort")
    bp = plots.create_plot(conn, kind="kill", aim="blade", leader_id="cpf_blade", target_id="cpf_prey",
                           court_id="cpf_fort", started_min=D0 * 1440, detail={"c4_plot": True}, state="ripe",
                           place_id="cpf_fort")
    seen = {}
    real_quick = fight.quick

    def spy(conn_, a, b, **kw):
        seen["room_id"] = kw.get("room_id")
        res = real_quick(conn_, a, b, **kw)
        seen["fighters"] = sorted((res.get("fighters") or {}).keys())
        return res

    fight.quick = spy
    try:
        res = cpo.resolve_strike(conn, plots.get_plot(conn, bp), plots.members_of(conn, bp),
                                 {"court_id": "cpf_fort", "ruler_cid": "cpf_ruler", "watch": 10}, D0)
    finally:
        fight.quick = real_quick
    check("the strike ran (not deferred)", bool(res.get("ok")), str(res))
    check("fight.quick got NO room (not the Fortification)", seen.get("room_id") == "", str(seen))
    check("only the ambusher(s) and the target fought: no guard was pulled in",
          set(seen.get("fighters") or []) <= {"cpf_blade", "cpf_prey"}, str(seen))

    # ------------------------------------------------------------------ 3. catch-up equivalence
    print("=== 3. N one-day passes == one N-day jump for a poisoned off-screen lord ===")
    mk_soul(conn, "cpf_doc_a", roles=("Physician",), home="cpf_s2", loc="", learning=12)   # physician in a Structure
    L = int(skills.skill_of(conn, "cpf_doc_a", "learning"))
    N = 7
    conditions_doom = 5

    def cure_day(pat, doc, at, d0):
        doom = d0 + conditions_doom
        for d in range(d0 + 1, doom):
            u = random.Random(f"poison_cure:{pat}:{doc}:{at}:{d}").random()
            if u < conditions.poison_cure_prob(L, doom - d):
                return d
        return None

    def calm(pat, d0):   # no 'worsen' roll on the Ill entry on any day in the span
        return all(random.Random(f"{pat}:{d}:worsen:Ill").random() >= 0.20 for d in range(d0 + 1, d0 + N + 1))

    # day 0 anchors the lifecycle cursor
    lc.daily_pass(conn, D0, [])
    A0, B0 = D0, D0 + N
    at_a, at_b = A0 * 1440 + 21 * 60, B0 * 1440 + 21 * 60

    def pick(tag, d0, at, want):
        for i in range(4000):
            pat = f"cpf_{tag}_{i}"
            if cure_day(pat, "cpf_doc_a", at, d0) == want and calm(pat, d0):
                return pat
        raise RuntimeError("no id for " + tag)

    cureA, cureB = pick("cureA", A0, at_a, A0 + 3), pick("cureB", B0, at_b, B0 + 3)
    doomA = next(f"cpf_doomA_{i}" for i in range(4000)
                 if cure_day(f"cpf_doomA_{i}", "cpf_doc_a", at_a, A0) is None and calm(f"cpf_doomA_{i}", A0))
    doomB = next(f"cpf_doomB_{i}" for i in range(4000)
                 if cure_day(f"cpf_doomB_{i}", "cpf_doc_a", at_b, B0) is None and calm(f"cpf_doomB_{i}", B0))
    live_pat = f"cpf_live_{0}"
    for pat in (cureA, doomA, cureB, doomB, live_pat):
        mk_soul(conn, pat, roles=("Courtier",), home="cpf_r2")           # a Room of the castle the physician serves

    def poison(pat, d0, at):
        conditions.add(conn, pat, "poison", 4, at, source="sickness", detail="a sudden, violent sickness",
                       by="cpf_x", hp_cost=50, doom_day=d0 + conditions_doom)

    poison(cureA, A0, at_a)
    poison(doomA, A0, at_a)
    for k in range(1, N + 1):
        lc.daily_pass(conn, A0 + k, [])
    a_cure_dead, _ = dead(conn, cureA)
    a_doom_dead, a_doom_cause = dead(conn, doomA)
    a_cure_doom = int(conditions.conditions_of(conn, cureA)[0]["cond"].get("doom_day") or 0) if not a_cure_dead and conditions.conditions_of(conn, cureA) else -1

    poison(cureB, B0, at_b)
    poison(doomB, B0, at_b)
    lc.daily_pass(conn, B0 + N, [])           # ONE jump of N days
    b_cure_dead, _ = dead(conn, cureB)
    b_doom_dead, b_doom_cause = dead(conn, doomB)
    b_cure_doom = int(conditions.conditions_of(conn, cureB)[0]["cond"].get("doom_day") or 0) if not b_cure_dead and conditions.conditions_of(conn, cureB) else -1

    check("one-day passes: the physician's cure on day 3 lifts the doom and the lord lives",
          not a_cure_dead and a_cure_doom == 0, f"dead={a_cure_dead} doom_day={a_cure_doom}")
    check("one-day passes: a lord every cure roll fails dies of the poison on doom_day",
          a_doom_dead and a_doom_cause == "illness", f"{a_doom_dead} {a_doom_cause}")
    check("ONE N-day jump: the same cure lifts the doom (rolled day by day before doom resolves)",
          not b_cure_dead and b_cure_doom == 0, f"dead={b_cure_dead} doom_day={b_cure_doom}")
    check("ONE N-day jump: the lord whose cures all fail still dies on doom_day",
          b_doom_dead and b_doom_cause == "illness", f"{b_doom_dead} {b_doom_cause}")
    check("jump == one-day passes (both outcomes)",
          (a_cure_dead, a_doom_dead) == (b_cure_dead, b_doom_dead))

    # ---- the player's fort is excluded even when its people are homed in a Room
    print("=== 2b. the live fort is excluded though the patient lives in one of its Rooms ===")
    d = D0 + 2 * N + 3
    mk_soul(conn, "cpf_doc_live", roles=("Physician",), home="cpf_s1", learning=12)
    mk_soul(conn, "cpf_pat_live", roles=("Courtier",), home="cpf_r1")
    conditions.add(conn, "cpf_pat_live", "poison", 4, (d - 1) * 1440 + 21 * 60, source="sickness",
                   detail="a sudden, violent sickness", by="cpf_x", hp_cost=50, doom_day=d + 4)
    saved = de.BUBBLE_FORT.get("id")
    de.BUBBLE_FORT["id"] = "cpf_s1"       # the live bubble is named by a Structure id: the fort it sits in is live
    try:
        live = court_plots._live_forts(conn)
        n = court_plots.offscreen_poison_care(conn, d)
    finally:
        de.BUBBLE_FORT["id"] = saved
    roll = int((conditions.conditions_of(conn, "cpf_pat_live")[0]["cond"]).get("doom_roll_day") or 0)
    check("the live fort resolves to its Fortification and its patient is not physicked from here",
          "cpf_fort" in live and roll == 0 and n == 0, f"live={live} roll={roll} n={n}")

    print(f"\n{PASS} passed, {FAIL} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
