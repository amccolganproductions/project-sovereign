"""New Year's Day feast probe (CALM-TIDE section F): 1 January is a secular
feast for every faith and none.

Checks:
  1. holy_day.is_new_year / any_day_on / day_of: 1 Jan returns the secular
     shape (rest 'full', secret False, feast.secular True, no 'hour') when no
     faith feast or weekly office falls (including rid=None / rel_atheism),
     while preserving Sunday Mass on 1066-01-01 with new_year: True.
  2. No office phase on the secular shape: office_window -> None,
     office_phase -> None, clip_span unchanged, office_on_now and
     boundary_between skip secular entries; schedule_model, venue_life,
     town_fair, calendar_view, trade_engine and village_life handle it cleanly.
  3. Day 1 revel seeded before first pulse via lord_day.strike_opening
     (idempotent background strike fallback).
  4. Atheist keep (no faith, no clergy): religion_ceremonies.seed_holy_day on
     1 Jan mints ONLY feast_revel at 17:30 in the great hall with a secular
     host, detail.secular True, and congregation off bound posts at 17:30.
  5. Resolution & daily religion pass on 1 Jan: attendees' stress relieved,
     no piety bump, no fervor bump, no "faithful keep the day" journal.

Runs on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe new_year_feast_probe
"""
import datetime
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
import player_api  # noqa: E402
from db import calendar_view  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import holy_day  # noqa: E402
from db import lord_day  # noqa: E402
from db import moot_session  # noqa: E402
from db import probe_harness as ph  # noqa: E402
from db import religion  # noqa: E402
from db import religion_catalog as catalog  # noqa: E402
from db import religion_ceremonies as rc  # noqa: E402
from db import religion_engine as re_mod  # noqa: E402
from db import schedule_model as sm  # noqa: E402
from db import snapshot_facts as sf  # noqa: E402
from db import town_fair  # noqa: E402
from db import trade_engine as te  # noqa: E402
from db import venue_life  # noqa: E402
from db import village_life  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


conn = main.conn
rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

# The game's calendar is Python's proleptic Gregorian: 1 Jan 1066 is a MONDAY
# (opening_pace.py). JAN1_SUN keeps its name as "the game's first day" for the
# seeding checks below; the true-Sunday case uses JAN1_TRUE_SUN.
JAN1_SUN = datetime.date(1066, 1, 1)   # the game's first day (a Monday)
JAN1_TRUE_SUN = datetime.date(1071, 1, 1)   # a Sunday 1 January
JAN1_MON = datetime.date(1072, 1, 1)   # Monday
JAN1_TUE = datetime.date(1067, 1, 1)   # Tuesday (no faith holds a weekly office)
JAN2 = datetime.date(1066, 1, 2)

# ---- 1. Secular day shape & preserved weekly office --------------------------
check("is_new_year true on 1 Jan and false otherwise",
      holy_day.is_new_year(JAN1_SUN) and holy_day.is_new_year(JAN1_TUE)
      and not holy_day.is_new_year(JAN2) and not holy_day.is_new_year(None))
check("any_day_on true on a Tuesday 1 Jan", holy_day.any_day_on(JAN1_TUE))

for label, rid, dt in (
    ("rid=None on 1 Jan", None, JAN1_SUN),
    ("atheism on 1 Jan", "rel_atheism", JAN1_SUN),
    ("Tengri on 1 Jan", "rel_tengri", JAN1_SUN),
    ("Sunni on Sunday 1 Jan", "rel_sunni", JAN1_SUN),
    ("Catholic on Monday 1 Jan", "rel_catholic", JAN1_MON),
):
    d = holy_day.day_of(rid, dt)
    check(f"day_of({label}) returns secular full-rest shape without 'hour'",
          bool(d) and d.get("rest") == "full" and d.get("secret") is False
          and "hour" not in d and d.get("new_year") is True
          and (d.get("feast") or {}).get("key") == "new_year"
          and (d.get("feast") or {}).get("secular") is True,
          str(d))

cath_sun = holy_day.day_of("rel_catholic", JAN1_TRUE_SUN)
check("Catholic on a Sunday 1 January (1071) keeps Sunday Mass with new_year: True",
      bool(cath_sun) and cath_sun.get("rest") == "full"
      and cath_sun.get("hour") == 9 and cath_sun.get("feast") is None
      and cath_sun.get("new_year") is True, str(cath_sun))
check("rid=None on 2 Jan returns None", holy_day.day_of(None, JAN2) is None)

# ---- 2. No office phase on secular shape; consumers read safely --------------
sec = holy_day.day_of(None, JAN1_SUN)
check("office_window is None on secular day", holy_day.office_window(sec) is None)
check("office_phase is None at every minute on secular day",
      all(holy_day.office_phase(sec, m) is None for m in range(0, 1440, 15)))
check("clip_span leaves tavern habit untouched on secular day",
      holy_day.clip_span(sec, 17 * 60, 20 * 60, 30) == (17 * 60, 20 * 60))
check("office_on_now and boundary_between are false on Tuesday 1 Jan",
      not any(holy_day.office_on_now(JAN1_TUE, m) for m in range(0, 1440, 30))
      and not holy_day.boundary_between(JAN1_TUE, 0, 1439))

hab = {"arrive": 17 * 60, "leave": 20 * 60, "p": 0.2}
check("venue_life._feast_today true on New Year for any faith or None",
      venue_life._feast_today(None, JAN1_SUN)
      and venue_life._feast_today("rel_sunni", JAN1_SUN)
      and venue_life._clip_to_office({"id": "x", "faith": None}, hab, JAN1_SUN) is hab)

pid = rows("MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id")[0][0]
town_row = rows("MATCH (s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id ORDER BY s.id LIMIT 1")
if town_row:
    tsid = town_row[0][0]
    holy_day.reset_memo()
    dk = town_fair.day_kind(conn, tsid, JAN1_SUN)
    check("town_fair.day_kind marks 1 Jan as secular New Year feast with green + boost",
          bool(dk["feast"]) and (dk["feast"].get("feast") or {}).get("secular") is True
          and town_fair.procession_span(dk["feast"]) is None
          and town_fair.green_p(conn, tsid, JAN1_SUN) == town_fair.GREEN_P_FEAST
          and town_fair.budget_boost(conn, tsid, JAN1_SUN)[0] == town_fair.FEAST_BOOST,
          str(dk))

cal_day = calendar_view.day_view(conn, pid, JAN1_SUN)
cal_month = calendar_view.month_view(conn, pid, JAN1_SUN, days=1)
m_entries = (cal_month.get("days") or [{}])[0].get("entries") or []
check("calendar_view renders New Year's Day without procession text",
      any(e.get("kind") == "feast" and e.get("title") == "New Year's Day" for e in m_entries)
      and not any("procession" in (r.get("title") or "") for r in (cal_day.get("rows") or [])),
      str(m_entries[:4]))

vil_row = rows("MATCH (v:LocationNode) WHERE v.type = 'Village' RETURN v.id ORDER BY v.id LIMIT 1")
if vil_row:
    vid = vil_row[0][0]
    village_life.reset_memo()
    cdate = village_life.court_date(conn, vid, 1066, 1)
    check("village hallmote never sits on 1 Jan", cdate != JAN1_SUN, str(cdate))

# Commoner schedule on 1 Jan: faithless soul gets full rest, never office/prayer/procession/labour.
orig_dt = rows("MATCH (g:GameState) RETURN g.current_date, g.current_time")[0]
commoner = rows(
    "MATCH (s:LocationNode {type: 'Settlement'})-[:CONTAINS]->(b:LocationNode {type: 'Structure'})"
    "<-[:LOCATED_IN]-(c:Character) WHERE coalesce(c.is_dead, false) = false "
    "AND coalesce(c.is_noble, false) = false AND NOT 'Player' IN c.roles "
    "RETURN c.id, b.id ORDER BY c.id LIMIT 20")
test_comm = next(
    (c for c, b in commoner
     if not holy_day.manned_home(conn, tsid, b)
     and not (set(rows("MATCH (x:Character {id: $c}) RETURN x.roles", {"c": c})[0][0] or ())
              & (sm.RULER_ROLES | sm.COUNCIL_ROLES | sm.CLERGY_ROLES | {sm.SHERIFF_ROLE_NAME}
                 | set(sm.REEVE_ROLE_NAMES)))),
    None) if town_row else None
if test_comm:
    saved_rel = rows("MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id",
                     {"c": test_comm})
    conn.execute("MATCH (c:Character {id: $c})-[r:FOLLOWS_RELIGION]->(:ReligionNode) DELETE r",
                 {"c": test_comm})
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Craftsman']", {"c": test_comm})
    try:
        acts = []
        for h in range(6, 18):
            conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                         {"d": JAN1_SUN, "t": h * 60 + 15})
            acts.append((sm.resolve_schedule(conn, test_comm) or {}).get("activity"))
        office_acts = {holy_day.ACT_GATHER, holy_day.ACT_OFFICE, holy_day.ACT_AFTER,
                       holy_day.ACT_PRAYER, holy_day.ACT_PROCESSION}
        check("faithless commoner on 1 Jan keeps rest day with no office/prayer/procession and no labour",
              not (set(acts) & office_acts)
              and not (set(acts) & {"At their labours", "In the fields"}),
              str(acts))
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 840",
                     {"d": JAN1_SUN})
        shut = te._holy_shut(conn, {"subcat": "Bakery", "name": "Bakery",
                                    "structure_id": "", "master": {"cid": test_comm}})
        check("trade_engine._holy_shut shuts a faithless keeper's shop on 1 Jan",
              bool(shut) and "New Year's Day" in shut, str(shut))
    finally:
        if saved_rel:
            religion.follow(conn, test_comm, saved_rel[0][0])

# ---- 3. Revel seeded before first pulse via lord_day.strike_opening ----------
pfort = moot_session.seat_fort_of_county(conn, player_api.primary_seat(conn, pid)[1])
check("player seat fort resolved", bool(pfort), str(pfort))
p_revel_id = f"evh_{pfort}_{JAN1_SUN.toordinal()}_feast_revel"
conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e", {"id": p_revel_id})
saved_fin = fe._load_state(conn)
real_dp = fe.daily_pass


def _fast_daily_pass(c_, day_, evs_):
    st = fe._load_state(c_)
    st["day"] = int(day_)
    fe._save_state_real(c_, st)


try:
    st0 = dict(saved_fin)
    st0["day"] = 0
    fe._save_state_real(conn, st0)
    fe.daily_pass = _fast_daily_pass
    struck = lord_day.strike_opening(
        conn, [], now_min=JAN1_SUN.toordinal() * 1440 + 480,
        day_ord=JAN1_SUN.toordinal(), reason="probe")
    lord_day.take_opening_done()
    prow = rows("MATCH (e:EventNode {id: $id}) RETURN e.abs_minute, e.detail",
                {"id": p_revel_id})
    check("strike_opening seeds Day 1 New Year revel before first pulse",
          bool(struck) and bool(prow)
          and int(prow[0][0]) == JAN1_SUN.toordinal() * 1440 + 17 * 60 + 30
          and json.loads(prow[0][1] or "{}").get("secular") is True,
          str(prow))
finally:
    fe.daily_pass = real_dp
    fe._save_state_real(conn, saved_fin)

# ---- 4. Atheist keep (no faith, no clergy): secular host & congregation ------
pools = sm.build_castle_pools(conn, pfort)
roster = de._load_roster(conn, pfort)
# Strip clergy from the in-memory roster and patch fort_faith -> None (atheist keep).
atheist_roster = [dict(m, role_key=(None if m.get("role_key") == "chaplain" else m.get("role_key")),
                       roles=[r for r in (m.get("roles") or ()) if r not in sm.CLERGY_ROLES])
                  for m in roster if m.get("role_key") != "chaplain"]
for rk in ("holy_service", "feast_rite", "blot_ceremony", "feast_revel"):
    conn.execute("MATCH (e:EventNode {id: $id}) DETACH DELETE e",
                 {"id": f"evh_{pfort}_{JAN1_SUN.toordinal()}_{rk}"})

real_ff = religion.fort_faith
religion.fort_faith = lambda c_, f_: None
try:
    made = rc.seed_holy_day(conn, pfort, JAN1_SUN, atheist_roster, pools)
    made_again = rc.seed_holy_day(conn, pfort, JAN1_SUN, atheist_roster, pools)
finally:
    religion.fort_faith = real_ff

check("atheist keep on 1 Jan mints exactly 1 beat (idempotent on re-run)",
      made == 1 and made_again == 0, f"made={made}, again={made_again}")
other_rites = [rk for rk in ("holy_service", "feast_rite", "blot_ceremony")
               if rows("MATCH (e:EventNode {id: $id}) RETURN e.id",
                       {"id": f"evh_{pfort}_{JAN1_SUN.toordinal()}_{rk}"})]
check("no holy_service, feast_rite or blot_ceremony minted in atheist keep",
      not other_rites, str(other_rites))

ev_rows = rows(
    "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key, e.subject_id, "
    "e.target_id, e.state, e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, "
    "e.is_public, e.room_id, e.room_name, e.detail, e.created_date, e.type",
    {"id": p_revel_id})
check("feast_revel exists in great_hall at 17:30",
      bool(ev_rows)
      and ev_rows[0][1] == "feast_revel"
      and int(ev_rows[0][6]) == JAN1_SUN.toordinal() * 1440 + 17 * 60 + 30
      and ev_rows[0][10] in (pools[0].get("great_hall") or ()),
      str(ev_rows[0][:11] if ev_rows else None))

ev = de._row_to_ev(ev_rows[0])
det = ev["detail_obj"]
by_cid = {m["cid"]: m for m in atheist_roster}
host_cid = ev["subject_id"]
cong = det.get("congregation") or []
check("revel has secular host (not player, not clergy) and detail.secular True",
      bool(host_cid) and host_cid != pid and host_cid in by_cid
      and det.get("secular") is True
      and det.get("feast_key") == "new_year"
      and det.get("feast_name") == "New Year's Day",
      f"host={host_cid}, det={det}")
check("congregation (1..10) excludes player, host, and souls on a bound post at 17:30",
      0 < len(cong) <= rc.CONGREGATION_CAP
      and pid not in cong and host_cid not in cong
      and all(sf.shift_end(by_cid[c].get("role_key"), c, 17) is None for c in cong if c in by_cid),
      str([(c, by_cid.get(c, {}).get("role_key")) for c in cong]))

# ---- 5. Attendees relieved; no piety bump, no fervor bump, no faith journal --
for cid in cong:
    conn.execute("MATCH (c:Character {id: $c}) SET c.stress = 60, c.piety = 40", {"c": cid})
conn.execute("MATCH (c:Character {id: $c}) SET c.piety = 40", {"c": pid})
ev["detail_obj"].setdefault("flags", {})["player_attended"] = True
de._save_detail(conn, ev)

for rid_k, ent in catalog.CATALOG.items():
    conn.execute("MATCH (r:ReligionNode {id: $id}) SET r.fervor = $f",
                 {"id": rid_k, "f": int(ent["fervor"])})
fervor_before = dict(rows("MATCH (r:ReligionNode) RETURN r.id, r.fervor"))
mem_before = {r[0] for r in rows(
    "MATCH (c:Character {id: $p})-[:HAS_MEMORY]->(m:MemoryNode) RETURN m.id", {"p": pid})}

conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
             {"d": JAN1_SUN, "t": 19 * 60})
de._resolve_ceremony(conn, ev)
re_mod._run_day(conn, JAN1_SUN.toordinal(), True, [], {})

stresses = [rows("MATCH (c:Character {id: $c}) RETURN c.stress", {"c": c})[0][0] for c in cong]
pieties = [rows("MATCH (c:Character {id: $c}) RETURN c.piety", {"c": c})[0][0] for c in cong]
p_piety = rows("MATCH (c:Character {id: $c}) RETURN c.piety", {"c": pid})[0][0]
fervor_after = dict(rows("MATCH (r:ReligionNode) RETURN r.id, r.fervor"))
new_mems = [r[0] for r in rows(
    "MATCH (c:Character {id: $p})-[:HAS_MEMORY]->(m:MemoryNode) "
    "WHERE NOT m.id IN $old RETURN m.subjective_summary",
    {"p": pid, "old": list(mem_before) or [""]})]

check("attendees' stress is relieved at revel resolution",
      all(int(s) < 60 for s in stresses), str(stresses))
check("secular revel grants no piety to congregation or attending player",
      all(int(p) == 40 for p in pieties) and int(p_piety) == 40,
      f"cong={pieties}, player={p_piety}")
check("no ReligionNode fervor bump on 1 Jan",
      fervor_after == fervor_before, f"{fervor_before} -> {fervor_after}")
check("no 'faithful keep the day' religious journal written on 1 Jan",
      not any("faithful" in (m or "").lower() for m in new_mems),
      str(new_mems))

conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
             {"d": orig_dt[0], "t": int(orig_dt[1] or 480)})

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
