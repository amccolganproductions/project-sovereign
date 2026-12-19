"""living_council_probe.py - Epic 1 Wave 1C (Living Council Rhythm, Briefings & Strategic Motions).

Runs offline on a COPY of the world via run_probes.py:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe living_council_probe
"""
import contextlib
import datetime
import inspect
import io
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import main  # noqa: E402
from db import council_briefing as cb  # noqa: E402
from db import council_division as cdiv  # noqa: E402
from db import council_engine as ce  # noqa: E402
from db import council_session as cs  # noqa: E402
from db import drama_engine as de  # noqa: E402
from db import finance_engine as fe  # noqa: E402
from db import finance_facts as ff  # noqa: E402
from db import idle_engine as ie  # noqa: E402
from db import matters  # noqa: E402
from db import post_engine as pe  # noqa: E402
from db import probe_harness  # noqa: E402
from db import realm_knowledge as rk  # noqa: E402
from db import town_growth as tg  # noqa: E402
from db import word  # noqa: E402
from db.world_start import START_DATE  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = main.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def set_abs(m):
    main.conn.execute(
        "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
        {"d": datetime.date.fromordinal(int(m) // 1440), "t": int(m) % 1440},
    )


probe_harness.assert_single_identity()
conn = main.conn
pid = rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0]
try:
    if main.player_journey(conn):
        conn.execute("MATCH (g:GameState) SET g.journeys = ''")
        main.seat_lord_indoors(conn)
except Exception:
    pass
if not main.character_locations.get(pid):
    lrow = rows("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid})
    if lrow:
        main.character_locations[pid] = lrow[0][0]
fort = ie.fort_of_room(conn, main.character_locations.get(pid))
ce.ensure_council(conn, pid)
HALL_ID, HALL_NAME = cs.council_room(conn, fort)
OTHER = next(
    (r[0] for r in rows(
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
        "WHERE r.type = 'Room' AND r.id <> $h RETURN r.id ORDER BY r.id LIMIT 1",
        {"f": fort, "h": HALL_ID},
    )),
    HALL_ID,
)
TID = matters.council_title_id(conn, pid, fort) or ff._top_title(ff._player_titles(conn, pid))[0]

# Clear any existing agenda / office_actions / patrol_debriefs so empty-agenda tests start clean
st0 = fe._load_state(conn)
st0["agenda"] = {}
st0["office_actions"] = []
st0["patrol_debriefs"] = []
fe._save_state(conn, st0)

# ===========================================================================
print("\n--- L1: Master of Works precedence & formal council trims ---")
# ===========================================================================
check("L1 Master of Works sits at precedence 2 (ahead of kin 3 / default 5)",
      cs.precedence(["Master of Works"]) == 2 and cs.precedence(["Foreman"]) == 2
      and cs.precedence(["Master of Works"]) < cs.KIN_PRECEDENCE)
ff_src = inspect.getsource(ff.chest_facts)
check("L1 Marshal/Spymaster formal_council role-fact trim raised 4 -> 5",
      ff_src.count("_trim_lines(lines, 5)") >= 2 and 'office == "chaplain"' in ff_src)

# ===========================================================================
print("\n--- L2: Fortnightly report sitting cadence ---")
# ===========================================================================
s0 = START_DATE.toordinal()
check("L2 1st Monday of each fortnight is report sitting (every 14 days)",
      cb.is_report_sitting(s0) is True
      and cb.is_report_sitting(s0 + 14) is True
      and cb.is_report_sitting(s0 + 28) is True)
check("L2 Wednesday & off-week Mondays are NOT report sittings",
      cb.is_report_sitting(s0 + 2) is False
      and cb.is_report_sitting(s0 + 7) is False
      and cb.is_report_sitting(s0 + 9) is False
      and cb.is_report_sitting(s0 + 1) is False)

# ===========================================================================
print("\n--- L3: Empty-agenda check ignores standing_matter; fires on non-report empty sitting ---")
# ===========================================================================
non_rep_days = [
    datetime.date.fromordinal(s0 + i) for i in range(15, 60)
    if cs.is_council_day(datetime.date.fromordinal(s0 + i))
    and not cb.is_report_sitting(s0 + i)
]
rep_day = datetime.date.fromordinal(s0 + 28)
D1, D2 = non_rep_days[0], non_rep_days[1]

# Mint standing_matter only (no matter_spec) on D1
set_abs(D1.toordinal() * 1440 - 6 * 60)
standing_ev = cs.matter_id(fort)
if not rows("MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": standing_ev}):
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: 'Standing trouble', type: 'drama_beat', "
        "fort_id: $f, room_id: '', room_name: '', subject_id: '', target_id: '', thread_id: '', "
        "template_key: $tk, state: 'occurred', juiciness: 6, is_public: true, abs_minute: $abs, "
        "duration_min: 60, created_date: $day, rumor_t0: $abs, detail: $det})",
        {"id": standing_ev, "f": fort, "tk": cs.MATTER_KEY, "abs": D1.toordinal() * 1440,
         "day": D1, "det": json.dumps({"matter_line": "Old worldgen trouble", "flags": {"standing_matter": True}})},
    )
EV1 = quiet(cs.mint_sitting, conn, fort, pid, D1, matter_ev=standing_ev)
ABS1 = cs.sitting_abs(D1)
ha_empty = cs.has_actionable_agenda(conn, fort, ruler_cid=pid, day=D1, ev_id=EV1)
check("L3 stale standing_matter alone is NOT actionable",
      ha_empty["actionable"] is False and ha_empty["is_report"] is False, str(ha_empty))
ha_rep = cs.has_actionable_agenda(conn, fort, ruler_cid=pid, day=rep_day)
check("L3 fortnightly report day IS actionable",
      ha_rep["actionable"] is True and ha_rep["is_report"] is True, str(ha_rep))

# Check empty-agenda triggers Chancellor letter when lord is away (no duplicate walk-up) + docket card council_check:<EV1>
chk1 = quiet(cs.check_empty_agenda, conn, fort, ev_id=EV1, ruler_cid=pid,
             now_min=ABS1 - 12 * 60, locations={pid: "loc_away_road"})
check("L3 check_empty_agenda fires letter route when lord is away (no duplicate walk-up)",
      bool(chk1) and chk1.get("card_id") == f"council_check:{EV1}"
      and chk1.get("route") == "letter" and bool(chk1.get("letter_id")) and not chk1.get("word_ev_id"),
      str(chk1))
ltr1 = pe.load_letter(conn, chk1["letter_id"]) if chk1 and chk1.get("letter_id") else None
check("L3 Chancellor letter uses council_check purpose and carries stamped card id",
      bool(ltr1) and (ltr1.get("draft") or {}).get("purpose") in ("council_check", None)
      and f"council_check:{EV1}" in (ltr1.get("matter_ids") or []),
      str(ltr1)[:250])
main.character_locations[pid] = OTHER
dock1 = matters.docket(conn, pid)
card1 = next((m for m in dock1 if m["id"] == f"council_check:{EV1}"), None)
check("L3 docket exposes council_check:<ev_id> with cancel_sitting and hold_sitting",
      bool(card1) and {"cancel_sitting", "hold_sitting"} <= {v["id"] for v in card1.get("verbs") or []},
      str(card1)[:250])

# ===========================================================================
print("\n--- L4: cancel_sitting sets state='cancelled', lapses word, suppresses summons & _tell_absent ---")
# ===========================================================================
# Seed a pending council word on EV1 so we verify cancel_sitting lapses it too
word.send_word(conn, facts=["The council gathers."], subjects=[], origin_id=fort,
               scope=word.HERE, kind="council", ev_id=EV1, bearer="", urgent=True, until=ABS1 + 120)
res_cn = quiet(matters.act, conn, pid, f"council_check:{EV1}", "cancel_sitting")
st_ev1, det_ev1_raw = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": EV1})[0]
det_ev1 = json.loads(det_ev1_raw or "{}")
check("L4 cancel_sitting via docket flips EventNode.state to 'cancelled'",
      res_cn.get("ok") is True and st_ev1 == "cancelled", str(res_cn))
check("L4 cancel_sitting lapses council word on sitting",
      (det_ev1.get("word") or {}).get("state") == "lapsed", str(det_ev1.get("word")))
set_abs(ABS1 - cs.CALL_LEAD_MIN + 1)
check("L4 cancelled sitting suppresses call_the_table, gathering, keep_the_hall_clear",
      cs.call_the_table(conn, fort, ABS1 - cs.CALL_LEAD_MIN + 1, locations=main.character_locations) is None
      and cs.gathering(conn, fort, ABS1 - 5) is None
      and cs.keep_the_hall_clear(conn, fort, ABS1 - 5, locations=main.character_locations) is None)
held_before = len(rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' RETURN e.id"))
set_abs(ABS1 + cs.COUNCIL_DURATION_MIN + 20)
closed_cn = quiet(cs.sit_without_lord, conn, fort, ABS1 + cs.COUNCIL_DURATION_MIN + 20,
                  locations=main.character_locations)
held_after = len(rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' RETURN e.id"))
check("L4 cancelled sitting is ignored by sit_without_lord and never fires _tell_absent",
      EV1 not in (closed_cn or []) and held_after == held_before)

# ===========================================================================
print("\n--- L5: hold_sitting keeps sitting scheduled; empty sit_without_lord skips coin-flip & _tell_absent ---")
# ===========================================================================
set_abs(D2.toordinal() * 1440 - 6 * 60)
EV2 = quiet(cs.mint_sitting, conn, fort, pid, D2, matter_ev=standing_ev)
ABS2 = cs.sitting_abs(D2)
chk2 = quiet(cs.check_empty_agenda, conn, fort, ev_id=EV2, ruler_cid=pid,
             now_min=ABS2 - 12 * 60, locations=main.character_locations)
res_hl = quiet(matters.act, conn, pid, f"council_check:{EV2}", "hold_sitting")
st_ev2, det_ev2_raw = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": EV2})[0]
det_ev2 = json.loads(det_ev2_raw or "{}")
check("L5 hold_sitting keeps sitting scheduled with held_by_lord=True & at-home route sends walk-up only (no duplicate letter)",
      bool(chk2) and chk2.get("route") == "walk" and bool(chk2.get("word_ev_id")) and not chk2.get("letter_id")
      and res_hl.get("ok") is True and st_ev2 == "scheduled" and det_ev2.get("held_by_lord") is True,
      str(chk2))
held_before2 = len(rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' RETURN e.id"))
set_abs(ABS2 + cs.COUNCIL_DURATION_MIN + 20)
closed2 = quiet(cs.sit_without_lord, conn, fort, ABS2 + cs.COUNCIL_DURATION_MIN + 20,
                locations=main.character_locations)
st_ev2b, det_ev2b_raw = rows("MATCH (e:EventNode {id: $id}) RETURN e.state, e.detail", {"id": EV2})[0]
res_ev2 = (json.loads(det_ev2b_raw or "{}") or {}).get("resolution") or {}
held_after2 = len(rows("MATCH (e:EventNode) WHERE e.template_key = 'word_council_held' RETURN e.id"))
check("L5 empty sit_without_lord skips coin-flip dooms_without_you & skips _tell_absent",
      EV2 in (closed2 or []) and st_ev2b == "resolved"
      and res_ev2.get("empty_sitting") is True and res_ev2.get("verdict") == "no_business"
      and "votes" not in res_ev2 and held_after2 == held_before2,
      str(res_ev2))

# ===========================================================================
print("\n--- L6: Fortnightly Reports of the Table, Chaplain zero-oracle & Marshal war briefing ---")
# ===========================================================================
today_ord = D2.toordinal()
# Find seated officers + a chaplain candidate in the keep
seated_rows = rows("MATCH (c:Character) WHERE c.council_of = $p AND coalesce(c.is_dead, false) = false "
                   "RETURN c.id, c.roles ORDER BY c.id", {"p": pid})
by_off = {}
for cid_s, rlist in seated_rows:
    off = ff._resolve_office({str(r).strip().lower().replace(" ", "_") for r in (rlist or [])})
    if off in ("marshal", "steward", "chancellor", "spymaster", "chaplain") and off not in by_off:
        by_off[off] = cid_s
if "chaplain" not in by_off:
    chap_row = rows(
        "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND c.id <> $p "
        "RETURN c.id, c.roles ORDER BY c.id LIMIT 1", {"p": pid})
    if chap_row:
        chap_cid, chap_roles = chap_row[0]
        new_roles = list(chap_roles or []) + ["Castle Chaplain"]
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $r, c.council_of = $p",
                     {"id": chap_cid, "r": new_roles, "p": pid})
        by_off["chaplain"] = chap_cid

# Seed a rival war threat in realm_knowledge so Marshal/Spymaster briefings AND war_counsel/order_inspection fire cleanly
rival_row = rows(
    "MATCH (t:TitleNode) WHERE t.id <> $tid AND t.tier IN ['Count', 'Duke', 'King'] "
    "RETURN t.id, t.name ORDER BY t.id LIMIT 1", {"tid": TID})
RIVAL_TOP = rival_row[0][0] if rival_row else "title_rival_probe"
rk_st = rk._load(conn)
rk_st.setdefault("p", {}).setdefault(pid, {}).setdefault("i", {})[RIVAL_TOP] = {
    "level": "sure", "target_top": TID, "seen_day": today_ord - 1,
    "until_day": today_ord + 20, "signs": ["chest", "drill"], "cause_word": "a disputed claim",
}
rk._save(conn, rk_st)

# Seed patrol debrief + discretionary office_actions
st_b = fe._load_state(conn)
st_b["patrol_debriefs"] = [{"day": today_ord - 1, "county_id": ff._held_counties(conn, pid)[0][1], "summary": "Roads north clear of outlaws"}]
st_b["office_actions"] = [
    {"day": today_ord - 2, "office": "steward", "cid": by_off.get("steward", ""), "county_id": "", "kind": "urgent_repair", "pence": 24, "summary": "mended mill sluice"},
    {"day": today_ord - 1, "office": "chaplain", "cid": by_off.get("chaplain", ""), "county_id": "", "kind": "alms", "pence": 12, "summary": "distributed parish alms"},
]
fe._save_state(conn, st_b)

# Fresh trip reports now make non-report day actionable!
ha_fresh = cs.has_actionable_agenda(conn, fort, ruler_cid=pid, day=D2)
check("L6 fresh trip reports/office_actions mark sitting actionable",
      ha_fresh["actionable"] is True and ha_fresh["fresh_reports"] >= 1, str(ha_fresh))

brief = cb.build_table_briefing(conn, pid, fort, rep_day.toordinal(), by_off)
check("L6 build_table_briefing marks report sitting & caps EVERY office to <= 2 sentences",
      brief["is_report_sitting"] is True and bool(brief["by_office"])
      and all(1 <= len(v) <= 2 for v in brief["by_office"].values()),
      str(brief["by_office"]))
check("L6 Marshal briefing covers war threat, levy readiness & patrol debrief",
      "marshal" in brief["by_office"]
      and any("War threat" in s or "Active war" in s for s in brief["by_office"]["marshal"])
      and any("levy readiness" in s and "Roads north clear" in s for s in brief["by_office"]["marshal"]),
      str(brief["by_office"].get("marshal")))
check("L6 Chaplain briefing & chest_facts cover public county faith & alms with ZERO hidden-trait/SECRETLY_FOLLOWS oracle",
      "chaplain" in brief["by_office"]
      and "SECRETLY_FOLLOWS" not in inspect.getsource(cb)
      and "hidden_traits" not in inspect.getsource(cb)
      and any("Faith in" in s for s in brief["by_office"]["chaplain"])
      and bool(ff.chest_facts(conn, by_off["chaplain"], formal_council=True)),
      str(brief["by_office"].get("chaplain")))
check("L6 Steward, Chancellor & Spymaster briefings bounded <= 2 sentences",
      all(off in brief["by_office"] and len(brief["by_office"][off]) <= 2
          for off in ("steward", "chancellor", "spymaster") if off in by_off),
      str({k: len(v) for k, v in brief["by_office"].items()}))

# ===========================================================================
print("\n--- L7: Tableable strategic motions (war_counsel, town_relief, order_inspection) ---")
# ===========================================================================
check("L7 strategic motions wired in MOTION_SEAT, proposal_line & table_facts",
      cdiv.MOTION_SEAT.get("war_counsel") == "marshal"
      and cdiv.MOTION_SEAT.get("town_relief") == "steward"
      and cdiv.MOTION_SEAT.get("order_inspection") == "chancellor"
      and all(bool(matters.strategic_proposal_line({"kind": k, "args": {}})) for k in matters.STRATEGIC_MOTION_KINDS)
      and all(bool(cdiv.table_facts(conn, {"kind": k, "args": {}})) for k in matters.STRATEGIC_MOTION_KINDS))

# Stamp a seat-county settlement as FORTUNE_FAILING + burnt_quarter so town_relief surfaces
seat_cid = ff._held_counties(conn, pid)[0][1]
sett_row = rows(
    "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) "
    "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.blob ORDER BY s.id LIMIT 1",
    {"c": seat_cid})
SETT_ID, SETT_NAME, SETT_BLOB_RAW = sett_row[0]
sblob = json.loads(SETT_BLOB_RAW or "{}") if SETT_BLOB_RAW else {}
sblob[tg.BLOB_FORTUNE] = {"state": tg.FORTUNE_FAILING, "reasons": ["burnt_quarter"], "day": today_ord}
conn.execute("MATCH (s:LocationNode {id: $id}) SET s.blob = $b", {"id": SETT_ID, "b": json.dumps(sblob)})
matters.bump_epoch()

dock_sm = matters.docket(conn, pid)
wc_card = next((m for m in dock_sm if m["kind"] == "war_counsel"), None)
tr_card = next((m for m in dock_sm if m["kind"] == "town_relief"), None)
oi_card = next((m for m in dock_sm if m["kind"] == "order_inspection"), None)
check("L7 all 3 strategic motions appear on docket",
      bool(wc_card) and bool(tr_card) and bool(oi_card),
      f"wc={bool(wc_card)} tr={bool(tr_card)} oi={bool(oi_card)}")

for label, card in (("war_counsel", wc_card), ("town_relief", tr_card), ("order_inspection", oi_card)):
    rt = quiet(matters.act, conn, pid, card["id"], "table")
    ag_ids = {it["matter_id"] for it in matters.agenda(conn, TID)}
    rs = quiet(cdiv.settle_fiscal_ex, conn, pid, TID, card["motion"], True, "council")
    ag_after = {it["matter_id"] for it in matters.agenda(conn, TID)}
    check(f"L7 {label} tables cleanly and settles off agenda via settle_fiscal_ex",
          rt.get("ok") is True and card["id"] in ag_ids and rs.get("ok") is True and card["id"] not in ag_after,
          f"table={rt} settle={rs}")

# L8 cross-slice regression: order_inspection persists mission in finance_state & build_table_briefing maps Bishop seat
oi_missions = [m for m in ((fe._load_state(conn).get("missions")) or ()) if m.get("kind") in ("border_recon", "circuit_eyre", "inspect_county", "pastoral_visitation")]
bishop_brief = cb.build_table_briefing(conn, pid, fort, rep_day.toordinal(), [{"cid": by_off["chaplain"], "seat": "Bishop", "roles": ["Bishop"]}])
check("L8 order_inspection persists inspection mission (no stale finance_state clobber) & Bishop maps to chaplain briefing",
      bool(oi_missions) and "chaplain" in bishop_brief["by_office"],
      f"missions={len(oi_missions)} bishop_brief={list(bishop_brief['by_office'])}")

# L9 (Blockers #4, #5 & NIT #1): Outlying county sorting alphabetically before seat NEVER leaks into briefings or town_relief;
# Spymaster surfaces top_tid Marshal culprit; unavailable order_inspection returns ok=False without setting cooldown
from db import poi_reports as pr_l9, probe_fixtures as pf_l9
out_tid_9, out_cid_9, out_sid_9 = "title_000_aaa_out9", "loc_000_aaa_out9", "sett_000_aaa_out9"
pf_l9.create_full(conn, "LocationNode", {"id": out_cid_9, "name": "Aaa Outlying", "type": "County", "blob": "{}"})
pf_l9.create_full(conn, "LocationNode", {"id": out_sid_9, "name": "Aaa Burntford", "type": "Settlement",
                                         "blob": json.dumps({tg.BLOB_FORTUNE: {"state": tg.FORTUNE_FAILING, "reasons": ["burnt_quarter"], "day": today_ord}})})
pf_l9.create_full(conn, "TitleNode", {"id": out_tid_9, "name": "County of Aaa Outlying", "tier": "Count", "gold": 100})
conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) CREATE (c)-[:CONTAINS]->(s)", {"c": out_cid_9, "s": out_sid_9})
conn.execute("MATCH (t:TitleNode {id: $t}), (c:LocationNode {id: $c}) CREATE (t)-[:CAPITAL_LOCATION]->(c)", {"t": out_tid_9, "c": out_cid_9})
conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": out_tid_9})
try:
    pr_l9.save_reports(conn, {})
    matters.bump_epoch()
    brief_9 = cb.build_table_briefing(conn, pid, fort, rep_day.toordinal(), by_off)
    dock_9 = matters.docket(conn, pid)
    # Also test softened=True outlying report still does not unlock town_relief
    pr_l9.save_reports(conn, {pid: {out_sid_9: {"day": today_ord, "source": "steward", "softened": True, "summary": "All in order"}}})
    matters.bump_epoch()
    dock_9s = matters.docket(conn, pid)
    check("L9 alphabetical outlying county never leaks into seat briefings or unvisited/softened town_relief",
          "Aaa Outlying" not in " ".join(brief_9["by_office"].get("chaplain", []) + brief_9["by_office"].get("marshal", []))
          and "Aaa Burntford" not in " ".join(brief_9["by_office"].get("steward", []))
          and not any(m["id"] == f"strategic:town_relief:{out_sid_9}" for m in dock_9)
          and not any(m["id"] == f"strategic:town_relief:{out_sid_9}" for m in dock_9s),
          f"brief={brief_9['by_office']} tr={[m['id'] for m in dock_9 if m['kind']=='town_relief']}")
    # Spymaster top_tid Marshal culprit check (Blocker #5)
    if by_off.get("spymaster") and by_off.get("marshal"):
        st_m9 = fe._load_state(conn)
        st_m9.setdefault("intel", {}).setdefault("culprit_marshal", {})[TID] = {"cid": by_off["marshal"], "mk": "1066-02"}
        st_m9["intel"]["culprit"] = {}
        st_m9["intel"]["leaks"] = {}
        fe._save_state(conn, st_m9)
        conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 14", {"c": by_off["spymaster"]})
        brief_m9 = cb.build_table_briefing(conn, pid, fort, rep_day.toordinal(), {"spymaster": by_off["spymaster"]})
        check("L9 Spymaster briefing surfaces Marshal culprit keyed on top_tid",
              any("skimming garrison wages" in s for s in brief_m9["by_office"].get("spymaster", [])),
              str(brief_m9["by_office"].get("spymaster")))
    # NIT #1: order_inspection fails cleanly without setting cooldown when officer unavailable
    ms_pre = dict((matters.load_matters_state(conn).get("strategic_resolved") or {}))
    bad_oi = matters.apply_strategic_motion(conn, pid, TID, "order_inspection",
                                            {"county_id": "loc_nonexistent_9", "county_name": "Nowhere", "office": "chancellor"})
    ms_post = dict((matters.load_matters_state(conn).get("strategic_resolved") or {}))
    check("L9 failed order_inspection returns ok=False without setting strategic cooldown",
          bad_oi.get("ok") is False and "strategic:order_inspection:loc_nonexistent_9" not in ms_post
          and len(ms_post) == len(ms_pre),
          f"res={bad_oi}")
finally:
    conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": out_tid_9})
    conn.execute("MATCH (l:LocationNode {id: $l}) DETACH DELETE l", {"l": out_sid_9})
    conn.execute("MATCH (l:LocationNode {id: $l}) DETACH DELETE l", {"l": out_cid_9})

# L10 (Wave 3 regression): Fortnightly council_convene populates Reports of the Table even when councillors are still walking in
main.character_locations[pid] = HALL_ID
for cid_w in by_off.values():
    main.character_locations[cid_w] = OTHER
set_abs(rep_day.toordinal() * 1440 + 545)
quiet(cs.mint_sitting, conn, fort, pid, rep_day)
conv_10 = quiet(main.council_convene, main.CouncilConvene(force=True))
br_10 = (conv_10 or {}).get("briefing") or {}
quiet(main.council_adjourn)
check("L10 fortnightly council_convene populates Reports of the Table digest even while councillors are walking in",
      conv_10.get("convened") is True and len(conv_10.get("walking") or []) > 0
      and br_10.get("is_report_sitting") is True and bool((br_10.get("digest") or "").strip()),
      f"seated={len(conv_10.get('seated') or [])} walking={len(conv_10.get('walking') or [])} br={br_10}")

print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
for f in FAILED:
    print("  FAILED: " + f)
sys.exit(1 if FAILED else 0)
