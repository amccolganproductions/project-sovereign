"""active_councillors_probe.py — Epic 1 Wave 1 `active-councillors` verification probe.

Verifies:
  1. All 4 domestic inspection kinds (`inspect_county`, `inspect_garrison`/`border_recon`,
     `circuit_eyre`, `pastoral_visitation`) + covert Spymaster `covert_outing` (`public=False`),
     cross-county + seat-county timed-hop travel (`away_cids` excludes officer while out),
     skill-gating, and Six Truth Oracles (Chaplain reads public FOLLOWS_RELIGION only).
  2. Autonomous routine rotation (`maybe_autonomous_rotation`): Diligent/competent officers
     rotate stale outlying counties while Lazy / Craven officers neglect them.
  3. True outlying-county non-omniscience (`poi_reports`): seat county refreshes via in-keep
     officers while outlying county does NOT; stale >60d returns "no word from <County> since <date>";
     dishonest Steward marks softened=True until Chancellor `circuit_eyre` or `record_self_visit`.
  4. `knight_patrol` arrival debrief (`knights.py:3051`): burnt/camped town, works, bandit clashes,
     and border hostile war host logged into `poi_reports` and `finance_state["patrol_debriefs"]`.
  5. Coin-conserving discretionary office purses: strict world coin invariance across all offices,
     fortnightly cap enforcement + reset, refusal of lord-seal actions, and `office_actions` schema.
  6. `statecraft_api.build_council_book` `away_status` (`Inspecting <County> (~Nd)` vs `Out on business`).

Run through the runner (never directly on a live world):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe active_councillors_probe
"""
import datetime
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

import statecraft_api as sa  # noqa: E402
from db import (  # noqa: E402
    council_engine as ce,
    council_inspections as ci,
    econ,
    finance_engine as fe,
    finance_works as fw,
    knights,
    noble_travel as nt,
    officer_missions as om,
    poi_reports as pr,
    probe_fixtures as pf,
    probe_harness as ph,
    purse,
    war_engine as we,
    world_doctors as wd,
)

PASSED, FAILED = [], []
DAY0 = datetime.date(1066, 9, 10)
DAY_ORD = DAY0.toordinal()
DOB_ADULT = datetime.date(1036, 4, 5)


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" — {detail}" if detail and not cond else ""), flush=True)


def _one(conn, q, p=None):
    r = ph.rows(conn, q, p)
    return r[0] if r else None


def _loc(conn, lid, name, ltype, blob=None, parent=None, x=150.0, y=150.0):
    conn.execute("MATCH (l:LocationNode {id: $i}) DETACH DELETE l", {"i": lid})
    pf.create_full(conn, "LocationNode", {
        "id": lid, "name": name, "type": ltype, "x": float(x), "y": float(y),
        "blob": json.dumps(blob) if isinstance(blob, dict) else str(blob or ""),
    })
    if parent:
        conn.execute("MATCH (p:LocationNode {id: $p}), (c:LocationNode {id: $c}) CREATE (p)-[:CONTAINS]->(c)",
                     {"p": parent, "c": lid})


def _soul(conn, cid, name, *, roles, loc_id, council_of="", traits=(), hidden=(),
          stewardship=12, martial=12, diplomacy=12, learning=12, intrigue=12, gold=100):
    conn.execute("MATCH (c:Character {id: $i}) DETACH DELETE c", {"i": cid})
    pf.create_full(conn, "Character", {
        "id": cid, "name": name, "gender": "Male", "dob": DOB_ADULT, "is_noble": True,
        "roles": list(roles), "gold": int(gold), "visible_traits": list(traits),
        "hidden_traits": list(hidden), "physical_traits": [], "council_of": str(council_of or ""),
        "stewardship": int(stewardship), "martial": int(martial), "diplomacy": int(diplomacy),
        "learning": int(learning), "intrigue": int(intrigue), "home_id": str(loc_id or ""),
    })
    if loc_id:
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": loc_id})


def _world_coin(conn):
    from db import marriage_end, strongbox
    c_sum = int((_one(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))") or [0])[0] or 0)
    t_sum = int((_one(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))") or [0])[0] or 0)
    b_sum = sum(purse.balance(conn, (purse.BOX, cid)) for cid in strongbox.box_owners(conn))
    est = econ.load(conn)
    fc_sum = sum(int(c.get("folk_d") or 0) + int(c.get("church_d") or 0) for c in (est.get("counties") or {}).values() if isinstance(c, dict))
    return c_sum + t_sum + b_sum + fc_sum + marriage_end.escrow_in_flight(conn)


def _setup_fixture(conn):
    fe.ensure_schema(conn)
    pr.configure(conn)
    ce.ensure_schema(conn)
    nt.configure(conn, None)
    if not econ.load(conn).get("counties"):
        wd._mig_econ_seed(conn)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = 600", {"d": DAY0})
    pid = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles RETURN p.id ORDER BY p.id LIMIT 1")[0]
    ce.ensure_player_council(conn)

    # Identify player's seat county & top title
    seat_cid = pr.seat_county_of(conn, pid)
    seat_fort = om._seat_fort(conn, pid) or (_one(
        conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(f:LocationNode {type: 'Fortification'}) RETURN f.id ORDER BY f.id LIMIT 1",
        {"c": seat_cid}) or [""])[0]
    top_tid = om._top_title_of(om._graph(conn), pid)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 5000", {"t": top_tid})

    # Place player in seat fort so seat_county is clear
    if seat_fort:
        conn.execute("MATCH (c:Character {id: $p})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"p": pid, "l": seat_fort})

    # Mint an outlying held county ("Wychhope") + bordering foreign county ("Ashford")
    out_cid, out_tid, out_fort, out_town = "ac_c_wych", "ac_t_wych", "ac_f_wych", "ac_s_wych"
    nb_cid, nb_tid, nb_fort, nb_lord = "ac_c_ash", "ac_t_ash", "ac_f_ash", "ac_lord_ash"
    _loc(conn, out_cid, "Wychhope", "County", {
        "wealth_mult": 1.0, "corruption": 45, "banditry": 42, "unrest": 28,
        "works": {
            "active": {"key": "granary", "weeks": 4, "weeks_done": 1, "stalled": 1, "site_id": out_town},
            "built": {"mill": {"condition": 30, "day_done": DAY_ORD - 90, "site_id": out_town}},
            "abandoned": [],
        },
    }, x=210.0, y=210.0)
    _loc(conn, out_fort, "Wychhope Keep", "Fortification", {"kind": "Castle"}, parent=out_cid, x=210.0, y=210.0)
    _loc(conn, out_town, "Wychstead", "Settlement", {"kind": "Town", "burnt_quarter": True, "unhoused": ["ac_ref1", "ac_ref2"]}, parent=out_cid, x=211.0, y=210.0)
    _loc(conn, nb_cid, "Ashford", "County", {"wealth_mult": 1.0, "banditry": 15}, x=220.0, y=210.0)
    _loc(conn, nb_fort, "Ashford Castle", "Fortification", {"kind": "Castle"}, parent=nb_cid, x=220.0, y=210.0)
    conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:BORDERS]->(b), (b)-[:BORDERS]->(a)",
                 {"a": out_cid, "b": nb_cid})
    _soul(conn, nb_lord, "Baron Godwin", roles=["Count", "Noble"], loc_id=nb_fort)
    for t_id, t_nm, c_id, h_cid in ((out_tid, "County of Wychhope", out_cid, pid), (nb_tid, "County of Ashford", nb_cid, nb_lord)):
        conn.execute("MATCH (t:TitleNode {id: $i}) DETACH DELETE t", {"i": t_id})
        pf.create_full(conn, "TitleNode", {"id": t_id, "name": t_nm, "tier": "Count", "gold": 2000, "military_strength": 3})
        conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)", {"t": t_id, "l": c_id})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": h_cid, "t": t_id})

    # Also put an active work in seat county so we can contrast seat vs outlying refresh
    seat_town = (_one(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id LIMIT 1", {"c": seat_cid}) or [""])[0]
    if seat_cid and seat_town:
        sblob = fw._county_blob(conn, seat_cid)
        sblob["works"] = {"active": {"key": "granary", "weeks": 4, "weeks_done": 1, "stalled": 1, "site_id": seat_town}, "built": {}, "abandoned": []}
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b", {"i": seat_cid, "b": json.dumps(sblob)})

    # Seed econ_state for outlying & seat counties
    est = econ.load(conn)
    for cid_s in (seat_cid, out_cid):
        if cid_s:
            c_rec = econ.county(est, cid_s)
            c_rec["folk_d"] = max(500, int(c_rec.get("folk_d") or 0))
            c_rec["church_d"] = max(200, int(c_rec.get("church_d") or 0))
    econ.save(conn, est)

    # Seed a parishioner in Wychhope with PUBLIC religion AND a hidden secret trait (Six Truth Oracles test!)
    rel_row = _one(conn, "MATCH (r:ReligionNode) RETURN r.id, r.name ORDER BY r.id LIMIT 1")
    rel_id = rel_row[0] if rel_row else ""
    _soul(conn, "ac_parish1", "Brother Edmund", roles=["Resident"], loc_id=out_town,
          traits=["Pious"], hidden=["Secret Heretic", "Witch"])
    if rel_id:
        conn.execute("MATCH (c:Character {id: 'ac_parish1'}), (r:ReligionNode {id: $r}) CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"r": rel_id})

    # Ensure player has all 5 seated councillors located at seat_fort
    seats = {}
    for role in ("steward", "marshal", "chancellor", "chaplain", "spymaster"):
        cid_o = om.seat_holder(conn, pid, role)
        if not cid_o:
            cid_o = f"ac_off_{role}"
            _soul(conn, cid_o, f"Master {role.capitalize()}", roles=[role.capitalize()], loc_id=seat_fort, council_of=pid)
        else:
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid_o})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid_o, "l": seat_fort})
        seats[role] = cid_o
    # Set baseline skills/traits
    conn.execute("MATCH (c:Character {id: $c}) SET c.stewardship = 14, c.visible_traits = ['Deceitful'], c.hidden_traits = []", {"c": seats["steward"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.martial = 14, c.visible_traits = ['Diligent'], c.hidden_traits = []", {"c": seats["marshal"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.diplomacy = 15, c.visible_traits = ['Honest', 'Just'], c.hidden_traits = []", {"c": seats["chancellor"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.learning = 14, c.visible_traits = ['Diligent'], c.hidden_traits = []", {"c": seats["chaplain"]})
    conn.execute("MATCH (c:Character {id: $c}) SET c.intrigue = 14, c.visible_traits = ['Diligent'], c.hidden_traits = []", {"c": seats["spymaster"]})

    # Mark steward dishonest in finance_state
    st = fe._load_state(conn)
    st["missions"] = []
    st["office_actions"] = []
    st["patrol_debriefs"] = []
    st.pop("insp_rot_day", None)
    st.pop("insp_last", None)
    st.setdefault("steward", {})[out_tid] = {"cid": seats["steward"], "honest": False}
    st.setdefault("steward", {})[top_tid] = {"cid": seats["steward"], "honest": False}
    fe._save_state(conn, st)
    pr.save_reports(conn, {})

    return {
        "pid": pid, "top_tid": top_tid, "seat_cid": seat_cid, "seat_fort": seat_fort, "seat_town": seat_town,
        "out_cid": out_cid, "out_tid": out_tid, "out_fort": out_fort, "out_town": out_town,
        "nb_cid": nb_cid, "nb_tid": nb_tid, "nb_fort": nb_fort, "nb_lord": nb_lord,
        "seats": seats,
    }


def run(conn):
    fx = _setup_fixture(conn)
    pid, seats = fx["pid"], fx["seats"]
    seat_cid, out_cid, out_tid, out_town = fx["seat_cid"], fx["out_cid"], fx["out_tid"], fx["out_town"]
    nb_cid, nb_tid, nb_fort = fx["nb_cid"], fx["nb_tid"], fx["nb_fort"]

    # ------------------------------------------------------------------
    # 1. Outlying-County Non-Omniscience & Stale "no word since" status
    # ------------------------------------------------------------------
    print("\n[1] Outlying non-omniscience & stale status")
    pr.refresh_from_officer(conn, pid, seats["chancellor"], "chancellor", day_ord=DAY_ORD)
    seat_bdg = pr.badges_for_county(conn, pid, seat_cid, today_ord=DAY_ORD)
    out_bdg0 = pr.badges_for_county(conn, pid, out_cid, today_ord=DAY_ORD)
    check("1a in-keep officer refreshes seat county but NOT outlying county",
          bool(seat_bdg) and out_bdg0 == {}, f"seat={len(seat_bdg)} out={out_bdg0}")

    pr.record_county_word(conn, pid, out_cid, "courier", "Old report from Wychhope.", day_ord=DAY_ORD - 70)
    st_old = pr.county_word_status(conn, pid, out_cid, today_ord=DAY_ORD)
    check("1b outlying county >60d unvisited returns crisp 'no word from <County> since <date>'",
          st_old["stale"] is True and st_old["status"].startswith("no word from Wychhope since "), str(st_old))

    # 1c (Blocker #3): Honest Steward sitting ALONE in council_briefing NEVER falsely softens seat reports
    st_hon = fe._load_state(conn)
    orig_stw_snap = dict((st_hon.get("steward") or {}))
    for k_t in list(orig_stw_snap):
        st_hon["steward"][k_t] = {"cid": seats["steward"], "honest": True, "honest_cid": seats["steward"]}
    fe._save_state(conn, st_hon)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Diligent', 'Honest']", {"c": seats["steward"]})
    pr.save_reports(conn, {})
    br_hon = pr.council_briefing(conn, pid, [seats["steward"]], day_ord=DAY_ORD)
    hon_reps = {k: v for k, v in (pr.load_reports(conn).get(pid) or {}).items() if not k.startswith("_") and isinstance(v, dict)}
    check("1c honest Steward sitting alone in council_briefing reports truthfully (softened=False)",
          bool(hon_reps) and all(v.get("softened") is False for v in hon_reps.values()),
          f"br={br_hon} reps={hon_reps}")
    # Restore dishonest steward snapshot + fixture state for section 2
    st_hon["steward"] = orig_stw_snap
    fe._save_state(conn, st_hon)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Deceitful', 'Diligent']", {"c": seats["steward"]})
    pr.save_reports(conn, {})
    pr.record_county_word(conn, pid, out_cid, "courier", "Old report from Wychhope.", day_ord=DAY_ORD - 70)

    # ------------------------------------------------------------------
    # 2. Dishonest Steward `inspect_county` -> softened=True, away_status,
    #    then Chancellor `circuit_eyre` catches & un-softens it!
    # ------------------------------------------------------------------
    print("\n[2] Domestic inspections: Steward softening vs Chancellor circuit_eyre catch & away_status")
    r_stw = ci.start_inspection(conn, pid, "inspect_county", out_tid, day_ord=DAY_ORD)
    check("2a Steward inspect_county starts & puts officer in away_cids",
          r_stw.get("ok") and seats["steward"] in nt.away_cids(conn), str(r_stw))

    book_out = sa.build_council_book(conn)
    stw_seat = next(s for s in book_out["seats"] if s["seat"] == "steward")
    check("2b statecraft_api council_book exposes official away_status 'Inspecting Wychhope (~Nd)'",
          stw_seat.get("away_status", "").startswith("Inspecting Wychhope (~") and stw_seat.get("away_status", "").endswith("d)"),
          str(stw_seat.get("away_status")))

    st = fe._load_state(conn)
    om.daily_step(conn, st, int(r_stw["due_day"]))
    fe._save_state(conn, st)
    stw_bdg = (pr.load_reports(conn).get(pid) or {}).get(out_town) or {}
    stw_cw = pr.county_word_status(conn, pid, out_cid, today_ord=int(r_stw["due_day"]))
    check("2c dishonest Steward inspect_county marks softened=True & hides stall",
          stw_bdg.get("softened") is True and stw_bdg.get("summary") == pr.SOFTENED_SUMMARY and stw_cw.get("softened") is True,
          f"bdg={stw_bdg} cw={stw_cw}")

    r_chn = ci.start_inspection(conn, pid, "circuit_eyre", out_tid, day_ord=int(r_stw["due_day"]) + 1)
    st = fe._load_state(conn)
    om.daily_step(conn, st, int(r_chn["due_day"]))
    fe._save_state(conn, st)
    chn_m = next(m for m in st["missions"] if m["id"] == r_chn["id"])
    chn_bdg = (pr.load_reports(conn).get(pid) or {}).get(out_town) or {}
    chn_cw = pr.county_word_status(conn, pid, out_cid, today_ord=int(r_chn["due_day"]))
    check("2d Chancellor circuit_eyre catches & un-softens Steward's softened report",
          chn_m.get("report", {}).get("caught_softening") is True
          and chn_bdg.get("softened") is False and chn_bdg.get("stalled") != ""
          and chn_cw.get("softened") is False,
          f"rep={chn_m.get('report')} bdg={chn_bdg}")

    # Also verify lord record_self_visit refreshes cleanly
    pr.record_county_word(conn, pid, out_cid, "steward", pr.SOFTENED_SUMMARY, day_ord=int(r_chn["due_day"]) + 1, soften=True)
    pr.record_self_visit(conn, pid, out_town, day_ord=int(r_chn["due_day"]) + 1)
    self_cw = pr.county_word_status(conn, pid, out_cid, today_ord=int(r_chn["due_day"]) + 1)
    check("2e lord record_self_visit overwrites softened outlying status truthfully",
          self_cw.get("source") == "self" and self_cw.get("softened") is False, str(self_cw))

    # ------------------------------------------------------------------
    # 3. Marshal `inspect_garrison` / `border_recon`, Chaplain `pastoral_visitation`
    #    (Six Truth Oracles!), Spymaster covert outing (`public=False` -> "Out on business"),
    #    and seat-county timed-hop fallback!
    # ------------------------------------------------------------------
    print("\n[3] Marshal border_recon, Chaplain Six Truth Oracles, Spymaster veiled away_status & seat-county hop")
    # Seed a hostile war + HostNode in bordering Ashford
    war_id, host_id = "ac_war_border", "ac_host_ash"
    det_w = {"atk_name": "Baron Godwin", "def_name": "Your House", "goal_name": "County of Wychhope"}
    conn.execute("MATCH (h:HostNode {id: $h}) DETACH DELETE h", {"h": host_id})
    conn.execute("MATCH (w:WarNode {id: $w}) DETACH DELETE w", {"w": war_id})
    pf.create_full(conn, "WarNode", {
        "id": war_id, "cb": "conquest", "attacker_title": nb_tid, "defender_title": fx["top_tid"],
        "goal_title": out_tid, "claimant_cid": "", "started_day": DAY_ORD - 5, "ended_day": 0,
        "status": "raging", "outcome": "", "score": 0, "tier": "Count", "holy": False,
        "detail": json.dumps(det_w), "private": False,
    })
    pf.create_full(conn, "HostNode", {
        "id": host_id, "war_id": war_id, "owner_title": nb_tid, "side": "attacker",
        "banners": 3, "knights": "[]", "levy": "{}", "commander_cid": fx["nb_lord"],
        "contributions": "{}", "state": "camped", "loc_id": nb_fort,
        "target_loc": "", "journey_trip": "", "siege_progress": 0,
    })

    d_cur = int(r_chn["due_day"]) + 2
    r_mar = ci.start_inspection(conn, pid, "border_recon", out_tid, day_ord=d_cur)
    r_chp = ci.start_inspection(conn, pid, "pastoral_visitation", out_tid, day_ord=d_cur)
    r_spy = ci.start_inspection(conn, pid, "covert_outing", out_tid, day_ord=d_cur)
    check("3a Marshal border_recon, Chaplain pastoral_visitation & Spymaster covert_outing all start",
          r_mar.get("ok") and r_chp.get("ok") and r_spy.get("ok"), f"{r_mar} {r_chp} {r_spy}")

    book_spy = sa.build_council_book(conn)
    spy_seat = next(s for s in book_spy["seats"] if s["seat"] == "spymaster")
    check("3b covert Spymaster outing exposes veiled away_status 'Out on business'",
          spy_seat.get("away_status") == "Out on business", str(spy_seat.get("away_status")))

    due_max = max(int(r_mar["due_day"]), int(r_chp["due_day"]), int(r_spy["due_day"]))
    st = fe._load_state(conn)
    om.daily_step(conn, st, due_max)
    fe._save_state(conn, st)
    mar_m = next(m for m in st["missions"] if m["id"] == r_mar["id"])
    chp_m = next(m for m in st["missions"] if m["id"] == r_chp["id"])
    war_sight = (pr.load_reports(conn).get(pid) or {}).get("_war", {}).get("sightings") or {}
    chp_sum = chp_m.get("report", {}).get("summary") or ""
    check("3c Marshal border_recon logs bordering hostile war host sighting into poi_reports",
          any(v.get("county_id") == nb_cid and v.get("kind") == "host" for v in war_sight.values())
          and "Ashford" in (mar_m.get("report", {}).get("summary") or ""),
          f"rep={mar_m.get('report')} war_sight={war_sight}")
    check("3d Chaplain pastoral_visitation reports public parishes/backlog & NEVER leaks hidden traits",
          "Public parishes" in chp_sum and "backlog" in chp_sum
          and "Secret Heretic" not in chp_sum and "Witch" not in chp_sum,
          str(chp_sum))

    # Seat-county timed-hop fallback check (home_fort in seat_cid -> dest is seat_town)
    seat_tid = next((t for t, c in om._graph(conn)["loc"].items() if c == seat_cid), "")
    r_seat = ci.start_inspection(conn, pid, "inspect_county", seat_tid, day_ord=due_max + 10)
    check("3e seat-county inspection uses timed-hop fallback and marks officer away_cids",
          r_seat.get("ok") and seats["steward"] in nt.away_cids(conn), str(r_seat))
    st = fe._load_state(conn)
    om.daily_step(conn, st, int(r_seat["due_day"]))
    fe._save_state(conn, st)

    # 3f (Blocker #5): Multi-county circuit_eyre checks county tid AND passes econ_st (real Carter memory NOT falsely cracked)
    from db import finance_audit as _fa_ac, render_ride as _rr_ac
    d_eyre = due_max + 20
    mk_eyre = f"{datetime.date.fromordinal(d_eyre).year:04d}-{datetime.date.fromordinal(d_eyre).month:02d}"
    est_e = econ.load(conn)
    carter_id = "ac_carter_robbed"
    _soul(conn, carter_id, "Tom Carter", roles=["Resident", "Carter"], loc_id=out_town)
    est_e.setdefault("carts", {})["ac_cart_1"] = {"carter": carter_id, "home_cid": out_cid}
    econ.save(conn, est_e)
    _rr_ac._write_bandit_memory(conn, carter_id, f"mem_rob_cart_{out_cid}_{mk_eyre}",
                                "Outlaws robbed my grain cart on the Wychhope road.", d_eyre - 1, (d_eyre - 1) * 1440 + 600)
    st_e = fe._load_state(conn)
    st_e["missions"] = [m for m in (st_e.get("missions") or []) if m.get("officer_cid") != seats["chancellor"]]
    st_e.setdefault("town_receipts", {}).setdefault(out_cid, {})[out_town] = [
        {"mkey": mk_eyre, "day": d_eyre - 2, "by": "ac_reeve_1", "name": "Reeve", "delivered_d": 120, "robbed_d": 0, "said_due_d": 120}]
    _fa_ac.record_skim_deed(conn, st_e, out_tid, {"cid": seats["steward"], "pence": 30, "month_key": mk_eyre,
                                                  "alibi": "bandits", "alibi_text": "Bandits struck.", "office": "steward",
                                                  "kind": "render_skim", "deed_id": f"deed_emb_ac_band_{mk_eyre}"},
                            d_eyre - 2, pid, fx["seat_fort"], out_cid, is_player=True)
    _fa_ac.record_skim_deed(conn, st_e, out_tid, {"cid": seats["steward"], "pence": 25, "month_key": mk_eyre,
                                                  "alibi": "reeve_short", "alibi_text": "Reeve came short.", "office": "steward",
                                                  "kind": "commodity_skim", "deed_id": f"deed_emb_ac_reeve_{mk_eyre}"},
                            d_eyre - 1, pid, fx["seat_fort"], out_cid, is_player=True)
    fe._save_state(conn, st_e)
    r_eyre2 = ci.start_inspection(conn, pid, "circuit_eyre", out_tid, day_ord=d_eyre)
    st_e2 = fe._load_state(conn)
    om.daily_step(conn, st_e2, int(r_eyre2["due_day"]))
    fe._save_state(conn, st_e2)
    out_alibis = (st_e2.get("shortfall_alibis") or {}).get(out_tid) or []
    band_al = next((a for a in out_alibis if a.get("alibi") == "bandits" and a.get("mkey") == mk_eyre), {})
    reeve_al = next((a for a in out_alibis if a.get("alibi") == "reeve_short" and a.get("mkey") == mk_eyre), {})
    check("3f circuit_eyre checks county out_tid (cracks fake reeve_short) & passes econ_st (preserves genuine Carter bandit alibi)",
          bool(reeve_al.get("cracked")) and not bool(band_al.get("cracked")),
          f"band={band_al} reeve={reeve_al}")

    # ------------------------------------------------------------------
    # 4. Autonomous Routine Rotation (Diligent vs Lazy / Craven)
    # ------------------------------------------------------------------
    print("\n[4] Autonomous routine rotation (Diligent vs Lazy/Craven)")
    d_rot = due_max + 80
    # Clear active/home_day & make all seats Lazy (and Marshal Craven)
    st = fe._load_state(conn)
    st["missions"] = []
    st.pop("insp_rot_day", None)
    st.pop("insp_last", None)
    fe._save_state(conn, st)
    pr.save_reports(conn, {})
    for role, ocid in seats.items():
        tr = ["Lazy", "Craven"] if role == "marshal" else ["Lazy"]
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = $t, c.stewardship = 5, c.martial = 5, c.diplomacy = 5, c.learning = 5, c.intrigue = 5",
                     {"c": ocid, "t": tr})
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": ocid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": ocid, "l": fx["seat_fort"]})
    rot_lazy = ci.maybe_autonomous_rotation(conn, pid, d_rot)
    check("4a Lazy/Craven officers skip autonomous rotation", rot_lazy == [], str(rot_lazy))

    # Make Marshal Diligent & skilled -> autonomously rotates stale outlying county!
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Diligent'], c.martial = 14", {"c": seats["marshal"]})
    rot_dil = ci.maybe_autonomous_rotation(conn, pid, d_rot + 1)
    check("4b Diligent officer autonomously dispatches to stale outlying county",
          len(rot_dil) == 1 and rot_dil[0]["office"] == "marshal" and rot_dil[0]["county_id"] == out_cid,
          str(rot_dil))
    # Wave 3 regression: concurrent autonomous rotations stay capped (never empty the whole council table!)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Diligent'], c.stewardship = 14", {"c": seats["steward"]})
    rot_cap = ci.maybe_autonomous_rotation(conn, pid, d_rot + 2)
    check("4c concurrent autonomous rotation cap prevents emptying council while one autonomous ride is active",
          rot_cap == [], str(rot_cap))

    # 4d & 4e (Wave 4 knock_probe regressions): seat-county 45d grace period & _busy_near_player guard
    import types
    from db import door_locks as _dl_ac
    from db.world_start import START_DATE as _SD_AC
    orig_j_4 = (_one(conn, "MATCH (g:GameState) RETURN g.journeys") or [""])[0] or ""
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Lazy'], c.martial = 5", {"c": seats["marshal"]})
    st_4d = fe._load_state(conn)
    st_4d["missions"] = []; st_4d.pop("insp_rot_day", None); st_4d.pop("insp_last", None)
    fe._save_state(conn, st_4d)
    conn.execute("MATCH (g:GameState) SET g.journeys = ''")
    d_early = _SD_AC.toordinal() + 20
    d_due = _SD_AC.toordinal() + ci.ROTATION_STALE_DAYS
    pr.save_reports(conn, {})
    pr.record_county_word(conn, pid, out_cid, "courier", "All quiet.", day_ord=d_early)
    rot_early = ci.maybe_autonomous_rotation(conn, pid, d_early)
    pr.record_county_word(conn, pid, out_cid, "courier", "All quiet.", day_ord=d_due)
    rot_due = ci.maybe_autonomous_rotation(conn, pid, d_due)
    check("4d seat-county autonomous rotation honors 45d grace period from START_DATE before firing",
          rot_early == [] and len(rot_due) == 1 and rot_due[0]["county_id"] == seat_cid,
          f"early={rot_early} due={rot_due}")

    # 4e: never vanish an officer standing in player's room, adjacent behind a door, in active parley, or in door_parley
    fort_rooms = [r[0] for r in pr._rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)-[:CONTAINS]->(r:LocationNode) "
              "WHERE r.type = 'Room' RETURN r.id ORDER BY r.id", {"f": fx["seat_fort"]})]
    rm_a, rm_b, rm_far = "", "", ""
    for cand_a in fort_rooms:
        nbrs_a = [n for n in ((_dl_ac._geo(conn, cand_a) or {}).get("nbrs") or {}) if n in fort_rooms]
        far_a = [r for r in fort_rooms if r != cand_a and r not in nbrs_a]
        if nbrs_a and far_a:
            rm_a, rm_b, rm_far = cand_a, nbrs_a[0], far_a[0]
            break
    prev_main = sys.modules.get("main")
    fake_main = types.SimpleNamespace(active_parley_members=set(), door_parley={}, character_locations={})
    sys.modules["main"] = fake_main
    try:
        def _try_rot(day_k, locs_k, ap_k=(), dp_k=None):
            st_k = fe._load_state(conn)
            st_k["missions"] = []; st_k.pop("insp_rot_day", None); st_k.pop("insp_last", None)
            fe._save_state(conn, st_k)
            conn.execute("MATCH (g:GameState) SET g.journeys = ''")
            pr.save_reports(conn, {})
            fake_main.character_locations = dict(locs_k)
            fake_main.active_parley_members = set(ap_k)
            fake_main.door_parley = dict(dp_k or {})
            return ci.maybe_autonomous_rotation(conn, pid, day_k)
        r_same = _try_rot(d_due + 1, {pid: rm_a, seats["steward"]: rm_a})
        r_adj = _try_rot(d_due + 2, {pid: rm_a, seats["steward"]: rm_b})
        r_par = _try_rot(d_due + 3, {pid: rm_a, seats["steward"]: rm_far}, ap_k={seats["steward"]})
        r_dp = _try_rot(d_due + 4, {pid: rm_a, seats["steward"]: rm_far}, dp_k={"cid": seats["steward"]})
        r_free = _try_rot(d_due + 5, {pid: rm_a, seats["steward"]: rm_far})
        check("4e autonomous rotation skips officer in player room, adjacent room, active parley, or door parley; dispatches when free",
              bool(rm_a and rm_b and rm_far) and r_same == [] and r_adj == [] and r_par == [] and r_dp == []
              and len(r_free) == 1 and r_free[0]["office"] == "steward",
              f"rooms={(rm_a, rm_b, rm_far)} same={r_same} adj={r_adj} par={r_par} dp={r_dp} free={r_free}")
    finally:
        if prev_main is None:
            sys.modules.pop("main", None)
        else:
            sys.modules["main"] = prev_main
        st_rst = fe._load_state(conn)
        st_rst["missions"] = []; st_rst.pop("insp_rot_day", None); st_rst.pop("insp_last", None)
        fe._save_state(conn, st_rst)
        conn.execute("MATCH (g:GameState) SET g.journeys = $j", {"j": orig_j_4})

    # ------------------------------------------------------------------
    # 5. `knight_patrol` Arrival Debrief (`knights.py:3051`)
    # ------------------------------------------------------------------
    print("\n[5] knight_patrol arrival debrief")
    k_cid = "ac_knight_1"
    _soul(conn, k_cid, "Sir Leofric", roles=["Household", "Household Knight"], loc_id=fx["seat_fort"])
    pr.save_reports(conn, {})
    j_pat = {
        "char_id": k_cid, "char_name": "Sir Leofric", "kind": "knight_patrol",
        "home_fort": fx["seat_fort"], "home_keep": fx["seat_fort"], "to": fx["seat_fort"],
        "county_id": out_cid, "trip_id": "ac_trip_patrol_1",
        "party": {"leader": k_cid, "companions": [], "knights": [k_cid], "guards": [], "wounded": []},
        "bandit_fights": [{"day": d_rot + 2, "outcome": "won"}],
    }
    knights.on_patrol_arrival(conn, j_pat, day_ord=d_rot + 3)
    pat_cw = pr.county_word_status(conn, pid, out_cid, today_ord=d_rot + 3)
    pat_debs = pr.county_debriefs(conn, pid, county_id=out_cid, max_age_days=14, today_ord=d_rot + 3)
    fin_debs = (fe._load_state(conn).get("patrol_debriefs") or [])
    pat_sum = pat_debs[0]["summary"] if pat_debs else ""
    check("5a returning knight_patrol records town damage, works, bandit clash & border host into poi_reports & patrol_debriefs",
          pat_cw.get("source") == "patrol" and not pat_cw.get("stale")
          and bool(pat_debs) and bool(fin_debs)
          and "bandit clash" in pat_sum and "Wychstead" in pat_sum and "Ashford" in pat_sum,
          f"cw={pat_cw} sum={pat_sum} fin={len(fin_debs)}")

    # ------------------------------------------------------------------
    # 6. Modest Discretionary Office Purses (100% Coin-Conserving + Cap!)
    # ------------------------------------------------------------------
    print("\n[6] Coin-conserving discretionary office purses & cap enforcement")
    d_act = d_rot + 5
    coin0 = _world_coin(conn)
    est0 = econ.load(conn)
    grain0 = float(econ.county(est0, out_cid).get("stock", {}).get("grain_sack") or 0.0)
    mill_c0 = int(fw.works_of(fw._county_blob(conn, out_cid))["built"]["mill"]["condition"])

    a1 = ci.execute_discretionary_action(conn, pid, "steward", "urgent_repair", out_cid, 60, day_ord=d_act)
    a2 = ci.execute_discretionary_action(conn, pid, "steward", "bargain_stores", out_cid, 48, day_ord=d_act)
    a_over = ci.execute_discretionary_action(conn, pid, "steward", "scout_clerk", out_cid, 24, day_ord=d_act)
    a_big = ci.execute_discretionary_action(conn, pid, "steward", "declare_war", out_cid, 24, day_ord=d_act)
    a_mar = ci.execute_discretionary_action(conn, pid, "marshal", "watch_supplies", out_cid, 48, day_ord=d_act)
    a_chp = ci.execute_discretionary_action(conn, pid, "chaplain", "emergency_alms", out_cid, 36, day_ord=d_act)
    a_spy = ci.execute_discretionary_action(conn, pid, "spymaster", "informant_coin", out_cid, 36, day_ord=d_act)
    a_chn = ci.execute_discretionary_action(conn, pid, "chancellor", "scout_envoy", out_cid, 36, day_ord=d_act)
    a_next = ci.execute_discretionary_action(conn, pid, "steward", "scout_clerk", out_cid, 24, day_ord=d_act + 14)

    coin1 = _world_coin(conn)
    mill_c1 = int(fw.works_of(fw._county_blob(conn, out_cid))["built"]["mill"]["condition"])
    grain1 = float(econ.county(econ.load(conn), out_cid).get("stock", {}).get("grain_sack") or 0.0)
    logged = ci.recent_office_actions(fe._load_state(conn), since_day=d_act)

    check("6a all 5 offices execute modest outlays with 100% EXACT coin conservation",
          all(x.get("ok") for x in (a1, a2, a_mar, a_chp, a_spy, a_chn, a_next))
          and coin1 == coin0,
          f"coin {coin0} -> {coin1}")
    check("6b fortnightly cap blocks overspend & next fortnight resets cleanly",
          not a_over.get("ok") and "allowance" in str(a_over.get("reason") or "")
          and a_next.get("ok"),
          f"over={a_over} next={a_next}")
    check("6c big lord-seal actions refused cleanly",
          not a_big.get("ok") and "seal" in str(a_big.get("reason") or ""), str(a_big))
    check("6d concrete modest effects applied (repair +12, grain +2) & office_actions schema matches contract",
          mill_c1 == mill_c0 + 12 and grain1 >= grain0 + 2.0
          and len(logged) == 7
          and all({"day", "office", "cid", "kind", "pence", "summary"} <= set(e) for e in logged),
          f"mill {mill_c0}->{mill_c1} grain {grain0}->{grain1} logged={len(logged)}")

    # 6e cross-slice regression: dishonest steward discretionary purse skim transfers ONCE (no double debit!)
    d_skim = d_act + 28
    top_tid = fx["top_tid"]
    st_sk = fe._load_state(conn)
    st_sk.setdefault("steward", {})[top_tid] = {"cid": seats["steward"], "honest": False, "honest_cid": seats["steward"]}
    fe._save_state(conn, st_sk)
    t_bal0 = purse.balance(conn, (purse.TITLE, top_tid))
    s_bal0 = purse.balance(conn, (purse.CHAR, seats["steward"]))
    c_tot0 = _world_coin(conn)
    a_sk = ci.execute_discretionary_action(conn, pid, "steward", "scout_clerk", out_cid, 50, day_ord=d_skim)
    t_bal1 = purse.balance(conn, (purse.TITLE, top_tid))
    s_bal1 = purse.balance(conn, (purse.CHAR, seats["steward"]))
    c_tot1 = _world_coin(conn)
    skim_deed = pr._one(conn, "MATCH (d:Deed {kind: 'embezzlement'}) WHERE d.id CONTAINS '_purse' AND d.victim_id = $p RETURN d.id ORDER BY d.id DESC LIMIT 1", {"p": pid})
    check("6e dishonest discretionary outlay debits treasury EXACTLY once (no double transfer), conserves coin & records victim",
          a_sk.get("ok") and (t_bal0 - t_bal1) == 50 and (s_bal1 - s_bal0) > 0
          and (s_bal1 - s_bal0) < 50 and c_tot1 == c_tot0 and bool(skim_deed),
          f"res={a_sk} t_delta={t_bal0 - t_bal1} s_delta={s_bal1 - s_bal0} coin={c_tot0}->{c_tot1} deed={skim_deed}")

    # 6f (Blocker #2): Refused transfer writes ZERO phantom deeds; two same-day dishonest outlays write distinct deeds & tally rows
    deeds_pre_ref = pr._one(conn, "MATCH (d:Deed {kind: 'embezzlement'}) WHERE d.id CONTAINS '_purse' RETURN count(d)")[0]
    orig_tr_ref = purse.transfer
    purse.transfer = lambda *a, **kw: 0
    try:
        a_ref = ci.execute_discretionary_action(conn, pid, "steward", "scout_clerk", out_cid, 30, day_ord=d_skim)
    finally:
        purse.transfer = orig_tr_ref
    deeds_post_ref = pr._one(conn, "MATCH (d:Deed {kind: 'embezzlement'}) WHERE d.id CONTAINS '_purse' RETURN count(d)")[0]
    a_sk2 = ci.execute_discretionary_action(conn, pid, "steward", "scout_clerk", out_cid, 40, day_ord=d_skim)
    deeds_post_2 = pr._one(conn, "MATCH (d:Deed {kind: 'embezzlement'}) WHERE d.id CONTAINS '_purse' RETURN count(d)")[0]
    from db import cooked_books as _cb_ac
    sk_mk = f"{datetime.date.fromordinal(d_skim).year:04d}-{datetime.date.fromordinal(d_skim).month:02d}"
    t_rows_sk = [r for r in ((_cb_ac.compare_tally(conn, _cb_ac.tally_id(top_tid, seats["steward"])) or {}).get("rows") or [])
                 if r.get("month") == sk_mk and r.get("kind") == "purse_skim"]
    check("6f refused transfer writes zero phantom embezzlement deed; two same-day dishonest outlays create 2 distinct deeds & tally rows",
          not a_ref.get("ok") and deeds_post_ref == deeds_pre_ref
          and a_sk2.get("ok") and deeds_post_2 == deeds_pre_ref + 1 and len(t_rows_sk) >= 2,
          f"ref={a_ref} deeds={deeds_pre_ref}->{deeds_post_ref}->{deeds_post_2} tally_n={len(t_rows_sk)}")

    # Cleanup WarNode & HostNode so world stays clean
    conn.execute("MATCH (h:HostNode {id: $h}) DETACH DELETE h", {"h": host_id})
    conn.execute("MATCH (w:WarNode {id: $w}) DETACH DELETE w", {"w": war_id})


def main():
    work = tempfile.mkdtemp(prefix="active_councillors_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "active_councillors_probe"))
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
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
