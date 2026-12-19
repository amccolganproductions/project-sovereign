"""officer_portfolios_probe.py — Epic 3 Wave 1B (`officer-levers`) verification probe.

Verifies:
  1. Steward portfolio (<= 8 lines): duplicate coffers fix, Year-1 closing date +
     deterministic Dec 1065 baseline, standing-order knobs, buildable works from
     finance_works.WORKS + built condition, recent carried/rejected council motions,
     and player-POV 'your summons..' fix in Lately:.
  2. Chaplain portfolio (<= 6 lines) under SECTION 0.77: THE FAITH & PARISHES
     (never THE CHEST): public faith/fervour/policy/levers, 4 real missions +
     eligible targets, own-county parish priests (true Priest vs Bishop rank),
     church-court backlog + 72d purse, day-of-week + liturgical schedule + Bishop,
     and Six Truth Oracles (zero secret faith or hidden-trait leaks).
  3. Compact role briefs for Spymaster, Marshal, Chancellor, Physician (showing-only
     pregnancy & safe poison symptoms), Guard Captain (watch shift + gaol count),
     and Town Mayor (causal dear bread/ale drivers, charter pressure, lord levers;
     no foreign leak).
  4. Prose-to-Governance conduits (`matters.queue_spoken_council_item` and
     `petitions.lodge_town_petition`): explicit structured/chip gate (prose refused),
     agenda & docket integration, and grant->agenda handoff.

Run via runner (never on live world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe officer_portfolios_probe
"""
import datetime
import inspect
import json
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import (  # noqa: E402
    captain,
    council_briefing as cb,
    council_engine as ce,
    council_session as cs,
    econ,
    faith_policy as fp,
    finance_engine as fe,
    finance_facts as ff,
    matters,
    officer_missions as om,
    petitions,
    poi_reports as pr,
    probe_fixtures as pf,
    probe_harness as ph,
    town_liberties as tl,
)

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 1, 5)  # Friday, 5 January 1066
DAY_ORD = DAY0.toordinal()
DOB_ADULT = datetime.date(1036, 4, 5)


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""), flush=True)


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def _loc(conn, lid, name, ltype, blob=None, parent=None):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype,
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                     {"p": parent, "c": lid})


def _soul(conn, cid, name, *, roles, loc_id, gender="Male", council_of="", serves_cid="",
          hidden=(), temp_traits="[]", preg_since=None, preg_due=None, preg_by="", sleep_id=""):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": gender, "dob": DOB_ADULT, "is_noble": False,
        "roles": list(roles), "gold": 120, "visible_traits": ["Diligent"],
        "hidden_traits": list(hidden), "physical_traits": [],
        "council_of": str(council_of or ""), "serves_cid": str(serves_cid or ""),
        "stewardship": 12, "martial": 12, "diplomacy": 12, "learning": 12, "intrigue": 12,
        "home_id": str(loc_id or ""),
    })
    conn.execute("MATCH (c:Character {id: $c}) SET c.temp_traits = $tt", {"c": cid, "tt": temp_traits})
    if preg_due is not None:
        conn.execute("MATCH (c:Character {id: $c}) SET c.pregnant_since = $s, c.pregnant_due = $d, c.pregnant_by = $b",
                     {"c": cid, "s": preg_since, "d": preg_due, "b": preg_by})
    if loc_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc_id})
    if sleep_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:SLEEPS_AT]->(l)",
                     {"c": cid, "l": sleep_id})


def run(conn):
    fe.ensure_schema(conn)
    ce.ensure_schema(conn)
    pr.configure(conn)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": DAY0})
    pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
    ce.ensure_player_council(conn)

    # Clear existing LedgerNodes so we test exact Year-1/Month-1 phrasing cleanly
    conn.execute("MATCH (l:LedgerNode) DETACH DELETE l")
    titles = ff._player_titles(conn, pid)
    top_tid = ff._top_title(titles)[0]
    counties = ff._held_counties(conn, pid)
    sc = cb._seat_county(conn, pid, counties) or counties[0]
    seat_tid, seat_cid, seat_cname, seat_blob = sc
    seat_fort = om._seat_fort(conn, pid) or (_one(
        conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 1",
        {"c": seat_cid}) or [""])[0]
    room_r = _one(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' RETURN r.id ORDER BY r.id LIMIT 1", {"f": seat_fort})
    keep_room = room_r[0] if room_r else seat_fort

    # Create duplicate-short-name Duchy + County pair if player holds only 1 title, so coffers dedupe is always proven
    extra_tid = "op_t_duchy_dup"
    conn.execute("MATCH (t:TitleNode {id: $t}) DETACH DELETE t", {"t": extra_tid})
    pf.create_full(conn, "TitleNode", {"id": extra_tid, "name": f"Duchy of {seat_cname}", "tier": "Duke", "gold": 50850, "military_strength": 5})
    conn.execute("MATCH (p:Character {id: $p}), (t:TitleNode {id: $t}) CREATE (p)-[:HOLDS_TITLE]->(t)", {"p": pid, "t": extra_tid})
    for t_id, _tn, _ti, _g in titles:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": t_id})
    # Ensure seat county has built mill (75%) and dear bread/ale in econ
    seat_blob["works"] = {"active": None, "built": {"mill": {"condition": 75, "day_done": DAY_ORD - 40}}, "corvee_month": None, "corvee_months": []}
    conn.execute("MATCH (l:LocationNode {id: $c}) SET l.blob = $b", {"c": seat_cid, "b": json.dumps(seat_blob)})

    est = econ.load(conn)
    cty_e = econ.county(est, seat_cid)
    cty_e["band"] = "lean"
    cty_e.setdefault("price", {})["bread_batch"] = 2.1
    cty_e["price"]["ale_cask"] = 1.9
    cty_e.setdefault("stock", {})["grain_sack"] = 2.0
    cty_e["stock"]["flour_sack"] = 1.0
    cty_e["industries"] = [i for i in (cty_e.get("industries") or []) if i.get("kind") not in ("bakery", "brewery")]
    econ.save(conn, est)

    # Seed resolved council sitting with rejected mill vote + player-POV tidings + patrol debrief
    ev_rej = "op_ev_council_rej_mill"
    conn.execute("MATCH (e:EventNode {id: $i}) DETACH DELETE e", {"i": ev_rej})
    pf.create_full(conn, "EventNode", {
        "id": ev_rej, "description": "Council sitting", "type": "council_sitting",
        "fort_id": seat_fort, "room_id": keep_room, "room_name": "Great Hall",
        "subject_id": pid, "target_id": "", "thread_id": "", "template_key": "council_sitting",
        "state": "resolved", "juiciness": 5, "is_public": True,
        "abs_minute": (DAY_ORD - 3) * 1440 + 600, "duration_min": 60, "created_date": DAY0 - datetime.timedelta(days=3),
        "rumor_t0": (DAY_ORD - 3) * 1440,
        "detail": json.dumps({"resolution": {"motion": "Build a new mill in Wychhope", "verdict": "rejected", "closed_abs": (DAY_ORD - 3) * 1440 + 660}}),
    })
    st = fe._load_state(conn)
    st["tidings"] = ["Oswald never answered your summons.", "Your summons to Wulfric went unanswered."]
    st["patrol_debriefs"] = [{"day": DAY_ORD - 1, "county_id": seat_cid, "summary": "East road clear of brigands"}]
    st["office_actions"] = []
    st["agenda"] = {}
    st.setdefault("expenses_est", {})[extra_tid] = 0
    fe._save_state(conn, st)

    # Seat officers cleanly
    seats = {}
    for role in ("steward", "chancellor", "marshal", "spymaster", "chaplain"):
        oc = om.seat_holder(conn, pid, role)
        if not oc:
            oc = f"op_off_{role}"
            _soul(conn, oc, f"Officer {role.title()}", roles=[role.title()], loc_id=keep_room, council_of=pid, sleep_id=keep_room)
        seats[role] = oc

    # ------------------------------------------------------------------
    # 1. STEWARD PORTFOLIO
    # ------------------------------------------------------------------
    print("\n[1] Steward portfolio: works, Dec 1065 baseline, coffers dedupe, motions, POV fix")
    s_hdr, s_lines = ff.officer_portfolio(conn, seats["steward"], player_id=pid)
    s_hdr2, s_lines2 = ff.officer_portfolio(conn, seats["steward"], player_id=pid)
    s_txt = "\n".join(s_lines)
    check("1a Steward header is THE CHEST & line count <= 8 with CLOSED_WORLD_LINE tail",
          s_hdr == ff.CHEST_HEADER and 4 <= len(s_lines) <= 8 and s_lines[-1] == ff.CLOSED_WORLD_LINE, f"n={len(s_lines)} hdr={s_hdr}")
    check("1b Duplicate coffers fixed (no '(X 0d, X £...)' repetition)",
          "0d," not in s_lines[0] and "£211 17s 6d" in s_lines[0], s_lines[0])
    check("1c Replaces misleading 'No monthly account' with Year-1 closing date + deterministic Dec 1065 baseline",
          "No monthly account has been struck" not in s_txt
          and "First monthly account closes 31 January" in s_txt
          and "Dec 1065 baseline estimate:" in s_txt
          and s_lines == s_lines2, s_txt)
    check("1d Standing orders include real adjustable knob options",
          "[light/customary/harsh]" in s_txt and "[lean/customary/lordly]" in s_txt and "[accounts/trade/stores]" in s_txt, s_txt)
    check("1e Works line shows built Mill (75%) + real buildable works from WORKS with cost & weeks",
          "Mill (75%)" in s_txt and "buildable:" in s_txt and "w," in s_txt, s_txt)
    check("1f Surfaces recent rejected mill council vote",
          "Build a new mill in Wychhope (rejected)" in s_txt, s_txt)
    # Test POV fix directly and via Steward tidings (ensure no 'your summons' or '..')
    st_t = fe._load_state(conn)
    st_t["tidings"] = ["Oswald never answered your summons."]
    fe._save_state(conn, st_t)
    pov_clean = ff._lord_pov("Oswald never answered your summons.")
    check("1g Player-POV 'your summons..' sanitized to 3rd person without double period",
          "your summons" not in s_txt.lower() and ".." not in s_txt
          and pov_clean == "Oswald never answered the lord's summons", f"pov={pov_clean!r}")

    # ------------------------------------------------------------------
    # 2. CHAPLAIN PORTFOLIO (THE FAITH & PARISHES + ZERO ORACLE)
    # ------------------------------------------------------------------
    print("\n[2] Chaplain portfolio: THE FAITH & PARISHES, 4 missions, Priest vs Bishop, Six Truth Oracles")
    sett_r = _one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type = 'Settlement' RETURN s.id, s.name ORDER BY s.id LIMIT 1", {"c": seat_cid})
    seat_sett, seat_sett_nm = (sett_r[0], sett_r[1]) if sett_r else ("op_sett_seat", "Wychhope")
    if not sett_r:
        _loc(conn, seat_sett, seat_sett_nm, "Settlement", {"kind": "Town"}, parent=seat_cid)
    ch_struct, ch_nave = "op_struct_church", "op_room_nave"
    _loc(conn, ch_struct, f"{seat_sett_nm} Parish Church", "Structure", {"charter_category": "Religious", "charter_subcategory": "Church"}, parent=seat_sett)
    _loc(conn, ch_nave, "Nave", "Room", {"room_role": "nave"}, parent=ch_struct)
    _soul(conn, "op_priest_1", "Father Aldwin", roles=["Priest"], loc_id=ch_nave)
    # Seed a parishioner with hidden heresy trait AND secret faith edge (Six Truth Oracles!)
    _soul(conn, "op_secret_her", "Maud Secret", roles=["Resident"], loc_id=seat_sett, hidden=["Secret Heretic", "Witch"])
    rels = ph.rows(conn, "MATCH (r:ReligionNode) RETURN r.id ORDER BY r.id")
    if len(rels) >= 2:
        try:
            conn.execute("MATCH (c:Character {id: 'op_secret_her'}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"r": rels[0][0]})
            conn.execute("MATCH (c:Character {id: 'op_secret_her'}), (r:ReligionNode {id: $r}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)", {"r": rels[1][0]})
        except Exception:
            pass

    c_hdr, c_lines = ff.officer_portfolio(conn, seats["chaplain"], player_id=pid, formal_council=False)
    c_hdr_fc, _c_fc = ff.officer_portfolio(conn, seats["chaplain"], player_id=pid, formal_council=True)
    c_txt = "\n".join(c_lines)
    check("2a Chaplain renders under SECTION 0.77: THE FAITH & PARISHES (never THE CHEST) and <= 6 lines",
          c_hdr == ff.FAITH_PARISHES_HEADER and c_hdr_fc == ff.FAITH_PARISHES_HEADER
          and "THE CHEST" not in c_hdr and 3 <= len(c_lines) <= 6, f"hdr={c_hdr} n={len(c_lines)}")
    check("2b Chaplain shows public faith %, fervour, current policy & available policy levers",
          f"Faith in {seat_cname}:" in c_txt and "policy " in c_txt and "levers:" in c_txt, c_txt)
    check("2c Chaplain lists all 4 real missions (convert_county, convert_court, sanctify_cause, pastoral_visitation)",
          all(k in c_txt for k in ("convert_county", "convert_court", "sanctify_cause", "pastoral_visitation")), c_txt)
    check("2d Chaplain names own-county parish priest with true Priest rank (not Bishop), backlog & 72d purse",
          "Father Aldwin (Priest" in c_txt and "church court" in c_txt
          and "72d" in c_txt and "emergency_alms" in c_txt and "scout_clergy" in c_txt, c_txt)
    check("2e Chaplain shows day-of-week (Friday, 5 January 1066) + liturgical schedule",
          "Friday, 5 January 1066" in c_txt and "weekly office" in c_txt, c_txt)
    check("2f Six Truth Oracles: zero hidden traits or secret faith leak in Chaplain portfolio or council_briefing source",
          "Secret Heretic" not in c_txt and "Witch" not in c_txt and "Maud Secret" not in c_txt
          and "SECRETLY_FOLLOWS" not in inspect.getsource(cb) and "hidden_traits" not in inspect.getsource(cb), c_txt)

    # ------------------------------------------------------------------
    # 3. SPYMASTER, MARSHAL, CHANCELLOR, PHYSICIAN, GUARD CAPTAIN, TOWN MAYOR
    # ------------------------------------------------------------------
    print("\n[3] Spymaster, Marshal, Chancellor, Physician, Guard Captain & Town Mayor briefs")
    # Seed an unsolved inquiry with a secret culprit name that MUST NOT leak!
    conn.execute("MATCH (k:CaseNode {id: 'op_inq_1'}) DETACH DELETE k")
    pf.create_full(conn, "CaseNode", {
        "id": "op_inq_1", "state": "inquiry", "court": "hall", "county_id": seat_cid,
        "crime": "theft", "deed_id": "op_deed_secret", "accused_id": "", "accuser_id": pid,
        "detail": json.dumps({"inquiry": {"of": "theft", "by": pid, "investigator": seats["spymaster"]}, "secret_culprit": "SecretCulpritBob"}),
    })
    spy_hdr, spy_lines = ff.officer_portfolio(conn, seats["spymaster"], player_id=pid)
    mar_hdr, mar_lines = ff.officer_portfolio(conn, seats["marshal"], player_id=pid)
    chn_hdr, chn_lines = ff.officer_portfolio(conn, seats["chancellor"], player_id=pid)
    check("3a Spymaster brief <= 6 lines with open inquiry & purse, ZERO secret culprit leak",
          len(spy_lines) <= ff.BUDGET_SPYMASTER and any("open inquiry" in l and "informant_coin" in l for l in spy_lines)
          and "SecretCulpritBob" not in "\n".join(spy_lines), str(spy_lines))
    check("3b Marshal brief <= 6 lines with levies, patrol debrief & 96d purse",
          len(mar_lines) <= ff.BUDGET_MARSHAL and any("levy pool" in l and "East road clear" in l and "watch_supplies" in l for l in mar_lines), str(mar_lines))
    check("3c Chancellor brief <= 8 lines with statecraft/heir & 84d purse",
          len(chn_lines) <= ff.BUDGET_CHANCELLOR_AUDIT and any("Statecraft:" in l and "scout_envoy" in l for l in chn_lines), str(chn_lines))

    # Physician + patients (sick, wounded, poisoned-no-culprit, showing preg, early unshowing preg)
    _soul(conn, "op_phys", "Master Galen", roles=["Physician"], loc_id=keep_room, serves_cid=pid, sleep_id=keep_room)
    _soul(conn, "op_pat_sick", "Sick Edgar", roles=["Courtier"], loc_id=keep_room, sleep_id=keep_room,
          temp_traits=json.dumps([{"trait": "Ill", "until_min": 10**15, "cond": {"kind": "poison", "sev": 4, "abed": True, "by": "SecretPoisonerEve"}}]))
    _soul(conn, "op_pat_wnd", "Wounded Hugh", roles=["Guard"], loc_id=keep_room, sleep_id=keep_room,
          temp_traits=json.dumps([{"trait": "Wounded", "until_min": 10**15, "cond": {"kind": "wound", "sev": 3, "abed": False}}]))
    _soul(conn, "op_preg_show", "Lady Showing", roles=["Courtier"], gender="Female", loc_id=keep_room, sleep_id=keep_room,
          preg_since=DAY0 - datetime.timedelta(days=185), preg_due=DAY0 + datetime.timedelta(days=85), preg_by="SecretFatherJack")
    _soul(conn, "op_preg_early", "Lady Early", roles=["Courtier"], gender="Female", loc_id=keep_room, sleep_id=keep_room,
          preg_since=DAY0 - datetime.timedelta(days=45), preg_due=DAY0 + datetime.timedelta(days=225), preg_by="SecretFatherJack")
    ph_hdr, ph_lines = ff.officer_portfolio(conn, "op_phys", player_id=pid)
    ph_txt = "\n".join(ph_lines)
    check("3d Physician brief <= 5 lines lists sick/wounded/showing pregnancy & blocks early pregnancy + poisoner/father oracles",
          ph_hdr == ff.PORTFOLIO_HEADERS["physician"] and 2 <= len(ph_lines) <= 5
          and "Sick Edgar (gravely ill, abed)" in ph_txt and "Wounded Hugh (badly wounded)" in ph_txt
          and "Lady Showing (~6 mo)" in ph_txt and "Lady Early" not in ph_txt
          and "SecretPoisonerEve" not in ph_txt and "SecretFatherJack" not in ph_txt, ph_txt)

    # Guard Captain + watch posture + gaol
    _soul(conn, "op_capt", "Sergeant Ranulf", roles=["Captain of the Guard"], loc_id=keep_room, serves_cid=pid, sleep_id=keep_room)
    captain.set_watch(conn, extra_tid, "hard")
    gc_hdr, gc_lines = ff.officer_portfolio(conn, "op_capt", player_id=pid)
    gc_txt = "\n".join(gc_lines)
    check("3e Guard Captain brief <= 5 lines shows watch posture, shift count & gaol cell count",
          gc_hdr == ff.PORTFOLIO_HEADERS["guard_captain"] and 2 <= len(gc_lines) <= 5
          and "Watch posture: hard" in gc_txt and "dawn (06-14)" in gc_txt and "Gaol & cells:" in gc_txt, gc_txt)

    # Town Mayor (via HEADS edge) + foreign Mayor isolation
    _soul(conn, "op_mayor", "Mayor Godwin", roles=["Mayor"], loc_id=seat_sett)
    conn.execute("MATCH (c:Character {id: 'op_mayor'}), (s:LocationNode {id: $s}) CREATE (c)-[:HEADS {kind: 'reeve', since_day: $d}]->(s)",
                 {"s": seat_sett, "d": DAY_ORD - 30})
    held_k = set(tl.held_keys(conn, seat_sett) or ())
    ref_key = next((k for k in ("farm", "reeve", "fair", "market") if k not in held_k), "farm")
    tl.note_refusal(conn, seat_sett, ref_key, DAY_ORD - 10)
    tm_hdr, tm_lines = ff.officer_portfolio(conn, "op_mayor", player_id=pid)
    tm_txt = "\n".join(tm_lines)
    check("3f Town Mayor brief <= 5 lines gives real causal dear bread/ale drivers, charter pressure & lord levers",
          tm_hdr == ff.PORTFOLIO_HEADERS["town_mayor"] and 3 <= len(tm_lines) <= 5
          and "bread dear" in tm_txt and "no active bakery" in tm_txt
          and "ale dear" in tm_txt and "no active brewery" in tm_txt
          and f"refused: {ref_key}" in tm_txt and "Lord's levers:" in tm_txt, tm_txt)

    # Foreign county Mayor gets []
    _loc(conn, "op_for_county", "Foreignshire", "County", {})
    _loc(conn, "op_for_town", "Foreignburgh", "Settlement", {"kind": "Town"}, parent="op_for_county")
    _soul(conn, "op_for_mayor", "Foreign Mayor", roles=["Mayor"], loc_id="op_for_town")
    conn.execute("MATCH (c:Character {id: 'op_for_mayor'}), (s:LocationNode {id: 'op_for_town'}) CREATE (c)-[:HEADS {kind: 'reeve', since_day: 1}]->(s)")
    check("3g Foreign Town Mayor receives empty portfolio (no player leak)",
          ff.officer_portfolio(conn, "op_for_mayor", player_id=pid) == ("", []))

    # ------------------------------------------------------------------
    # 4. PROSE-TO-GOVERNANCE CONDUIT (matters & petitions)
    # ------------------------------------------------------------------
    print("\n[4] Prose-to-Governance conduits: queue_spoken_council_item & lodge_town_petition")
    bad_q = matters.queue_spoken_council_item(conn, "Lower bread prices", source="prose", pid=pid, title_id=extra_tid)
    ok_q = matters.queue_spoken_council_item(conn, "Inspect Wychhope mill and grain tally", office="steward", officer_cid=seats["steward"], source="chip", pid=pid, title_id=extra_tid, day=DAY_ORD)
    dup_q = matters.queue_spoken_council_item(conn, "Inspect Wychhope mill and grain tally", office="steward", officer_cid=seats["steward"], source="chip", pid=pid, title_id=extra_tid, day=DAY_ORD)
    ok_fisc = matters.queue_spoken_council_item(conn, kind="set_tax", args={"rate": "light"}, source="act", pid=pid, title_id=extra_tid, day=DAY_ORD)
    ag_lines = matters.agenda_lines(conn, extra_tid)
    dock_q = matters.docket(conn, pid)
    check("4a queue_spoken_council_item rejects prose, queues spoken_order & fiscal motions cleanly, blocks dupes",
          bad_q["ok"] is False and ok_q["ok"] is True and dup_q["ok"] is False and ok_fisc["ok"] is True
          and any("Inspect Wychhope mill and grain tally" in a["line"] for a in ag_lines)
          and any(m["id"] == ok_q["matter_id"] for m in dock_q), f"ok={ok_q} ag={ag_lines}")

    bad_p = petitions.lodge_town_petition(conn, "op_mayor", "Lower market tolls", source="prose", pid=pid, day=DAY_ORD)
    ok_p = petitions.lodge_town_petition(conn, "op_mayor", "Bakehouse relief for dear bread", county_id=seat_cid,
                                         motion={"kind": "set_policy", "args": {"alms": "open"}}, source="chip", pid=pid, day=DAY_ORD)
    dock_p = matters.docket(conn, pid)
    ans_p = petitions.answer(conn, pid, ok_p["matter_id"], "grant") if ok_p.get("ok") else {}
    ag_after = matters.agenda(conn, matters.council_title_id(conn, pid))
    check("4b lodge_town_petition rejects prose, lodges staged Matters petition, and grant queues attached motion",
          bad_p["ok"] is False and ok_p["ok"] is True and ok_p["petition"]["staged"] is True
          and any(m["id"] == ok_p["matter_id"] for m in dock_p)
          and ans_p.get("ok") is True
          and any(it.get("kind") == "set_policy" and (it.get("args") or {}).get("alms") == "open" for it in ag_after),
          f"ok_p={ok_p} ans={ans_p} ag={ag_after}")


def main():
    work = tempfile.mkdtemp(prefix="officer_portfolios_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "officer_portfolios_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
