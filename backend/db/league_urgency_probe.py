"""
Offline probe for priority_queue urgency & stale-term fixes (package B12).

Checks on a copy of a world (never the live file):
  L1  a soul with only a mem_state_ errand note gets no "a plan in motion"
  L2  a fresh mem_plan_ aim DOES get "a plan in motion" (and stale/empty does not)
  L3  a ripe plot's leader outranks an idle met servant, and gets +8 not +5
      (brewing plot gets +5)
  L4  an accused soul in an open case outranks an idle servant (+5)
  L5  a soul with an untreated wound outranks an idle servant (+4; poison +6)
  L6  a staying guest scores more on her last day (+4) than her first (+3)
  L7  a soul told of a fresh serious wrong to her kin gets "a wrong to answer"
      and the ("wrong", <deed_id>) urgent marker
  L8  the 1.3 non-placeholder multiplier is gone (idle met written soul = 1.0)
  L9  a stranger (no SPOKE_WITH, not kin/council/guest) holds no place
      whatever her urgency
  L11 no house physician -> the untreated ailment earns NO bump (B12, second
      review); a physician call already pending -> none either
  L12 _souls_with_plans(ids=...) reads only the league's own candidates
  L10 a soul carrying fresh serious news concerning the lord that he does not
      yet know gets +2.5 "news for the lord"

Run via run_probes.py or on a copy:
    backend\\.venv\\Scripts\\python.exe backend\\db\\league_urgency_probe.py
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
from db import (  # noqa: E402
    conditions,
    deeds,
    drama_engine as de,
    idle_engine as ie,
    justice_engine,
    justice_model,
    plots,
    probe_fixtures,
    schema as _schema,
    visits,
    world_paths,
)
from db.drama_probe import pick_fort  # noqa: E402

SRC_DB = (
    os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
        if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
    or world_paths.db_file()
)
_OWN_TMP = None
if os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
    WORK_DIR = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "league_urgency_probe_work")
else:
    _OWN_TMP = tempfile.mkdtemp(prefix="league_urgency_probe_")
    WORK_DIR = _OWN_TMP

PASSED = []
FAILED = []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def fresh_world(tag):
    os.makedirs(WORK_DIR, exist_ok=True)
    dst = os.path.join(WORK_DIR, f"{tag}.kuzu")
    for suffix in ("", ".wal"):
        if os.path.exists(dst + suffix):
            os.remove(dst + suffix)
        if os.path.exists(SRC_DB + suffix):
            shutil.copyfile(SRC_DB + suffix, dst + suffix)
    return dst


def open_world(path):
    db = kuzu.Database(path)
    conn = kuzu.Connection(db)
    _schema.ensure_migrations(conn)
    return db, conn


def close_world(db, conn):
    try:
        conn.close()
    except Exception:
        pass
    try:
        db.close()
    except Exception:
        pass


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def mint_char(conn, cid, name, fort_id, age=28):
    probe_fixtures.create_full(conn, "Character", {
        "id": cid,
        "name": name,
        "dob": datetime.date(max(1000, 1066 - int(age)), 1, 1),
        "gender": "Female",
        "roles": ["Servant"],
        "visible_traits": [],
        "hidden_traits": [],
        "physical_traits": [],
        "temp_traits": "[]",
        "is_placeholder": False,
        "starred": False,
        "star_seeded": False,
        "needs_live": False,
        "council_of": "",
        "home_id": fort_id,
    })
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $f}) "
        "CREATE (c)-[:LOCATED_IN]->(l)",
        {"c": cid, "f": fort_id},
    )
    return {
        "cid": cid,
        "name": name,
        "is_placeholder": False,
        "age": age,
        "traits": set(),
        "role_key": "",
    }


def make_met(conn, cid, player_id):
    conn.execute(
        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (a)-[:SPOKE_WITH {minutes: 5}]->(b)",
        {"a": cid, "b": player_id},
    )


def score_map(queue):
    return {m["cid"]: (score, why) for score, m, why in queue}


db, conn = None, None
try:
    db_path = fresh_world("world")
    db, conn = open_world(db_path)
    conditions.configure(conn)
    visits.ensure_schema(conn)

    fort, _staff = pick_fort(conn)
    assert fort, "no staffed fort found"
    prow = rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")
    assert prow, "no player character found"
    player_id = prow[0][0]

    today = int(de.now_abs(conn) // 1440)
    now_min = today * 1440 + 12 * 60  # midday: everyone awake

    # Clean slate for in-memory league state on this testbed copy
    ie._notes.clear()
    ie._PHYSICIAN_TREATED.clear()
    visits._STAY_IDX.update(conn=None, at=-10**9, by_guest={})

    # Mint controlled written souls so no unrelated world state pollutes scores.
    c_idle = "ch_probe_lu_idle"
    c_state = "ch_probe_lu_state"
    c_aim = "ch_probe_lu_aim"
    c_stale_aim = "ch_probe_lu_stale_aim"
    c_ripe = "ch_probe_lu_ripe"
    c_brew = "ch_probe_lu_brew"
    c_accused = "ch_probe_lu_accused"
    c_wound = "ch_probe_lu_wound"
    c_poison = "ch_probe_lu_poison"
    c_guest = "ch_probe_lu_guest"
    c_wrong = "ch_probe_lu_wrong"
    c_news = "ch_probe_lu_news"
    c_stranger = "ch_probe_lu_stranger"

    # Non-roster helper characters (victim, parent, culprit, lord's child)
    c_parent = "ch_probe_lu_parent"
    c_kin_victim = "ch_probe_lu_kin_victim"
    c_culprit = "ch_probe_lu_culprit"
    c_lord_kin = "ch_probe_lu_lord_kin"

    roster = []
    for cid, nm in (
        (c_idle, "Probe Idle"),
        (c_state, "Probe Errand"),
        (c_aim, "Probe Aim"),
        (c_stale_aim, "Probe StaleAim"),
        (c_ripe, "Probe RipePlot"),
        (c_brew, "Probe BrewPlot"),
        (c_accused, "Probe Accused"),
        (c_wound, "Probe Wound"),
        (c_poison, "Probe Poison"),
        (c_guest, "Probe Guest"),
        (c_wrong, "Probe Wronged"),
        (c_news, "Probe News"),
        (c_stranger, "Probe Stranger"),
    ):
        roster.append(mint_char(conn, cid, nm, fort))
        if cid not in (c_guest, c_stranger):
            make_met(conn, cid, player_id)

    # The house physician: a roster member with the role, placed in the keep.
    c_doc = "ch_probe_lu_doc"
    _doc = mint_char(conn, c_doc, "Probe Physician", fort)
    _doc["role_key"] = "physician"
    make_met(conn, c_doc, player_id)
    roster_nodoc = list(roster)
    roster.append(_doc)
    locs = {c_doc: fort}

    mint_char(conn, c_parent, "Probe Parent", fort, age=50)
    mint_char(conn, c_kin_victim, "Probe KinVictim", fort, age=24)
    mint_char(conn, c_culprit, "Probe Culprit", fort, age=30)
    mint_char(conn, c_lord_kin, "Probe LordKin", fort, age=22)

    # Kin links: c_parent -> (c_wrong, c_kin_victim) siblings; player -> c_lord_kin
    conn.execute(
        "MATCH (p:Character {id: $p}), (a:Character {id: $a}), (b:Character {id: $b}) "
        "CREATE (p)-[:IS_PARENT_OF]->(a), (p)-[:IS_PARENT_OF]->(b)",
        {"p": c_parent, "a": c_wrong, "b": c_kin_victim},
    )
    conn.execute(
        "MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
        "CREATE (p)-[:IS_PARENT_OF]->(k)",
        {"p": player_id, "k": c_lord_kin},
    )

    # L1 / L2: errand mem_state_ note vs fresh/stale mem_plan_ aim notes
    ie._write_plan_note(conn, c_state, "I looked for him and came back.", now_min, kind="status")
    ie._write_plan_note(conn, c_aim, "Slip out before vespers.", now_min, kind="aim")
    ie._write_plan_note(
        conn, c_stale_aim, "Yesterday's forgotten thought.",
        now_min - ie.AIM_MAX_AGE_MIN - 60, kind="aim",
    )

    # L3: ripe plot (+8) vs brewing plot (+5)
    plots.create_plot(
        conn, kind="murder", aim="remove rival", leader_id=c_ripe,
        target_id=c_culprit, court_id=fort, started_min=now_min - 200,
        state="ripe", plot_id="plot_probe_lu_ripe", record_deed=False,
    )
    plots.create_plot(
        conn, kind="slander", aim="stain name", leader_id=c_brew,
        target_id=c_culprit, court_id=fort, started_min=now_min - 100,
        state="brewing", plot_id="plot_probe_lu_brew", record_deed=False,
    )

    # L4: accused in open case (+5) — use petty 'theft' (sev 3) so no serious deed noise
    justice_engine.mint_case(
        conn, "ev_probe_lu_case", "theft", c_accused,
        accuser_id=c_culprit, fort_id=fort, minted_minute=now_min - 50,
        state="accused",
    )

    # L5: untreated wound (+4) and poison (+6)
    conditions.add(conn, c_wound, "wound", sev=1, now_min=now_min - 30, source="probe")
    conditions.add(
        conn, c_poison, "poison", sev=2, now_min=now_min - 30,
        source="probe", doom_day=today + 5,
    )

    # L6: staying guest admitted by receiver fact (stay_days=3, depart_day=today+3)
    visit_id = "ev_probe_lu_visit"
    visit_det = {
        "guest": c_guest,
        "host": player_id,
        "host_fort": fort,
        "guest_home": fort,
        "proposer": "guest",
        "purpose": "courtesy",
        "arrive_day": today,
        "stay_days": 3,
        "depart_day": today + 3,
        "state": "staying",
        "answers": {},
        "lord": player_id,
    }
    probe_fixtures.create_full(conn, "EventNode", {
        "id": visit_id,
        "description": "A courtesy visit.",
        "type": "visit",
        "fort_id": fort,
        "subject_id": c_guest,
        "target_id": player_id,
        "template_key": "visit",
        "state": "staying",
        "juiciness": 0,
        "is_public": False,
        "abs_minute": today * 1440,
        "duration_min": 3 * 1440,
        "created_date": de.date_of_abs(now_min),
        "rumor_t0": -1,
        "detail": json.dumps(visit_det, separators=(",", ":")),
    })
    visits.facts_add(conn, visit_id, "receiver", player_id)
    visits._STAY_IDX.update(conn=None, at=-10**9, by_guest={})

    # L7: fresh serious wrong (assault, sev >= CHANCELLOR_FORWARD_SEVERITY) to kin, told to c_wrong
    assert justice_model.classify("assault")["severity"] >= justice_model.CHANCELLOR_FORWARD_SEVERITY
    wrong_deed_id = deeds.record(
        conn, "assault", c_culprit, victim_id=c_kin_victim,
        fort_id=fort, minute=now_min - 90, teach_doers=False,
    )
    deeds.learn(conn, c_wrong, wrong_deed_id, "told", minute=now_min - 45, feel=False, queue=False)

    # L10 (news for lord): fresh <=2d serious deed against lord's kin, told to c_news, unknown to player
    news_deed_id = deeds.record(
        conn, "assault", c_culprit, victim_id=c_lord_kin,
        fort_id=fort, minute=now_min - 60, teach_doers=False,
    )
    deeds.learn(conn, c_news, news_deed_id, "told", minute=now_min - 20, feel=False, queue=False)

    # L9: give stranger every urgency, but NO SPOKE_WITH / kin / council / guest
    plots.create_plot(
        conn, kind="murder", aim="stranger plot", leader_id=c_stranger,
        target_id=c_culprit, court_id=fort, started_min=now_min - 200,
        state="ripe", plot_id="plot_probe_lu_stranger", record_deed=False,
    )
    conditions.add(conn, c_stranger, "wound", sev=2, now_min=now_min - 30, source="probe")
    justice_engine.mint_case(
        conn, "ev_probe_lu_stranger_case", "theft", c_stranger,
        accuser_id=c_culprit, fort_id=fort, minted_minute=now_min - 40,
        state="accused",
    )
    ie._write_plan_note(conn, c_stranger, "Stranger aim.", now_min, kind="aim")

    # Run priority_queue on day 0 (guest's first day)
    q_day0 = ie.priority_queue(conn, fort, roster, player_id, locs, now_min)
    urg_day0 = dict(ie._league_urgent)
    s0 = score_map(q_day0)

    check(
        "L1 mem_state_ errand note gets no 'a plan in motion'",
        c_state in s0 and "a plan in motion" not in s0[c_state][1] and abs(s0[c_state][0] - 1.0) < 1e-6,
        f"got={s0.get(c_state)}",
    )
    check(
        "L2 fresh mem_plan_ aim gets 'a plan in motion' (+3 -> 4.0) and stale aim does not",
        c_aim in s0 and "a plan in motion" in s0[c_aim][1] and abs(s0[c_aim][0] - 4.0) < 1e-6
        and c_stale_aim in s0 and "a plan in motion" not in s0[c_stale_aim][1],
        f"aim={s0.get(c_aim)} stale={s0.get(c_stale_aim)}",
    )
    check(
        "L3 ripe plot leader outranks idle and gets +8 (9.0) not +5 (brewing gets +5 -> 6.0)",
        c_ripe in s0 and c_idle in s0 and s0[c_ripe][0] > s0[c_idle][0]
        and "a plot afoot" in s0[c_ripe][1] and abs(s0[c_ripe][0] - 9.0) < 1e-6
        and c_brew in s0 and "a plot afoot" in s0[c_brew][1] and abs(s0[c_brew][0] - 6.0) < 1e-6,
        f"ripe={s0.get(c_ripe)} brew={s0.get(c_brew)} idle={s0.get(c_idle)}",
    )
    check(
        "L4 accused soul outranks idle (+5 -> 6.0)",
        c_accused in s0 and s0[c_accused][0] > s0[c_idle][0]
        and "a case against her" in s0[c_accused][1] and abs(s0[c_accused][0] - 6.0) < 1e-6,
        f"accused={s0.get(c_accused)}",
    )
    check(
        "L5 untreated wound outranks idle (+4 -> 5.0) and poison gets +6 (7.0)",
        c_wound in s0 and s0[c_wound][0] > s0[c_idle][0]
        and "an ailment untreated" in s0[c_wound][1] and abs(s0[c_wound][0] - 5.0) < 1e-6
        and c_poison in s0 and "an ailment untreated" in s0[c_poison][1] and abs(s0[c_poison][0] - 7.0) < 1e-6,
        f"wound={s0.get(c_wound)} poison={s0.get(c_poison)}",
    )
    check(
        "L7 fresh serious wrong to kin gets 'a wrong to answer' (+4 -> 5.0) and urgent marker",
        c_wrong in s0 and "a wrong to answer" in s0[c_wrong][1]
        and abs(s0[c_wrong][0] - 5.0) < 1e-6
        and ("wrong", wrong_deed_id) in urg_day0.get(c_wrong, frozenset()),
        f"wrong={s0.get(c_wrong)} urgent={urg_day0.get(c_wrong)}",
    )
    check(
        "L8 1.3 non-placeholder multiplier gone (idle met written soul scores 1.0)",
        c_idle in s0 and abs(s0[c_idle][0] - 1.0) < 1e-6,
        f"idle={s0.get(c_idle)}",
    )
    check(
        "L9 stranger with high urgency still holds no league place",
        c_stranger not in s0,
        f"stranger={s0.get(c_stranger)}",
    )
    check(
        "L10 fresh serious news concerning lord unknown to lord gets +2.5 'news for the lord'",
        c_news in s0 and "news for the lord" in s0[c_news][1] and abs(s0[c_news][0] - 3.5) < 1e-6,
        f"news={s0.get(c_news)}",
    )

    # L11: no physician in the house (a town's case) -> no bump; a call pending -> none
    q_nodoc = ie.priority_queue(conn, fort, roster_nodoc, player_id, {}, now_min)
    s_nd = score_map(q_nodoc)
    check(
        "L11a no house physician: wound and poison earn no ailment bump (1.0 each)",
        c_wound in s_nd and c_poison in s_nd
        and "an ailment untreated" not in s_nd[c_wound][1]
        and "an ailment untreated" not in s_nd[c_poison][1]
        and abs(s_nd[c_wound][0] - 1.0) < 1e-6 and abs(s_nd[c_poison][0] - 1.0) < 1e-6,
        f"wound={s_nd.get(c_wound)} poison={s_nd.get(c_poison)}",
    )
    ie._notes.setdefault(c_wound, {})["physician_call"] = {"since": now_min - 5}
    q_pend = ie.priority_queue(conn, fort, roster, player_id, locs, now_min)
    s_pd = score_map(q_pend)
    ie._notes[c_wound].pop("physician_call", None)
    check(
        "L11b a physician call already pending: no bump for her, the poisoned still has hers",
        c_wound in s_pd and "an ailment untreated" not in s_pd[c_wound][1]
        and abs(s_pd[c_wound][0] - 1.0) < 1e-6
        and abs(s_pd[c_poison][0] - 7.0) < 1e-6,
        f"wound={s_pd.get(c_wound)} poison={s_pd.get(c_poison)}",
    )

    # L12: the plan read is scoped to the ids it is given
    _all_pl = ie._souls_with_plans(conn, now_min)
    _only = ie._souls_with_plans(conn, now_min, [c_aim, c_idle])
    _none = ie._souls_with_plans(conn, now_min, [])
    check(
        "L12 _souls_with_plans(ids) returns only the asked souls' plans",
        c_aim in _all_pl and c_stranger in _all_pl
        and _only == {c_aim} and _none == set(),
        f"all={sorted(_all_pl)} only={_only} none={_none}",
    )

    # L6: guest's first day (+3 -> 4.0) vs last staying day (depart_day - 1 -> +4 -> 5.0)
    last_day_min = (today + 2) * 1440 + 12 * 60
    visits._STAY_IDX.update(conn=None, at=-10**9, by_guest={})
    q_last = ie.priority_queue(conn, fort, roster, player_id, locs, last_day_min)
    s_last = score_map(q_last)
    check(
        "L6 staying guest scores more on her last day (+4 -> 5.0) than her first (+3 -> 4.0)",
        c_guest in s0 and c_guest in s_last
        and "a guest's stay" in s0[c_guest][1] and "a guest's stay" in s_last[c_guest][1]
        and abs(s0[c_guest][0] - 4.0) < 1e-6 and abs(s_last[c_guest][0] - 5.0) < 1e-6
        and s_last[c_guest][0] > s0[c_guest][0],
        f"day0={s0.get(c_guest)} last={s_last.get(c_guest)}",
    )
finally:
    close_world(db, conn)
    if _OWN_TMP and os.path.exists(_OWN_TMP):
        shutil.rmtree(_OWN_TMP, ignore_errors=True)

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
sys.exit(1 if FAILED else 0)
