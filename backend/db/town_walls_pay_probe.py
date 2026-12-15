"""TOWN WALLS PAID THREE WAYS probe (town-layout package P10 phases 4+5, 2026-11-16; logs/townlay/p45/P10_45_brief.md).

A town wall may be ordered paid by the lord (every other work's way), SHARED (the lord half, the town half) or by
the BURGESSES (the town all). The town's part is gathered ONCE at the start (town_liberties.gather_for_wall: its
people's purses, the shortfall the town's debt to a named lender); the lord's instalments run on his own part.
Opens ONLY a private world copy (run_probes.py):
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe town_walls_pay_probe

The moneylender is a fixture (finance_loans.moneylenders is stubbed), as in town_debt_probe: on the testbed the
townsfolk purses are nearly all empty and one soul in the world can lend 300d.

  P1  bad payers: a mill paid by the burgesses, an unknown payer -> bad_payer; nothing moves
  P2  lord: the whole first instalment from the chest, the town untouched; coin conserved
  P3  shared: the lord's first instalment is a quarter of HIS half; the town's half gathered from rich purses;
      coin conserved to the penny across lord, folk, townsfolk and lender; the chest's view shows his part
  P4  burgesses, poor town: the lord pays nothing; what the pool cannot spare is borrowed from the named lender,
      the town's debt on its blob; coin conserved
  P5  no lender: refused no_lender, NOTHING moved (the lord's instalment given back on a shared order), no work
  P6  the instalments: a new month bills the lord his own quarter (shared) and nothing at all (burgesses)
  P7  abandon: the folk keep the town's coin, the town's debt stands, nothing comes back to the chest
  P8  a second order the same day after an abandon gathers afresh (not a replay of the first)
  P9  project loans: capped at the lord's part (shared), refused for a burgess wall, the whole cost for his own
  P10 a tabled and decreed matter keeps the town and the payer; its proposal line names both
"""
import datetime, json, os, shutil, sys, tempfile, traceback  # noqa: E401

_BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR / SOVEREIGN_PROBE_SRC_DB unset - use run_probes.py.")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_fixtures, probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)
    return bool(cond)


def main():
    work = tempfile.mkdtemp(prefix="town_walls_pay_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("F0_source_world_exists", False, f"no world at {src}")
        else:
            dst = ph.fresh_world(work, src, "town_walls_pay_probe")
            os.environ["SOVEREIGN_WORLD_DIR"] = work
            db, conn = ph.open_world(dst)
            ph.assert_single_identity()
            run(conn)
    except Exception as exc:
        traceback.print_exc()
        check("probe_ran_without_crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import clergy_gen, econ, finance_engine as fe, finance_loans, finance_works as fw, purse
    from db.placeholder_generator import generate_dob, insert_placeholder_char

    fe.ensure_schema(conn)
    state = fe._load_state(conn)
    state["steward"], state["steward_top"] = {}, {}
    fe._save_state(conn, state)
    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731
    pid = str(rows("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")[0][0])
    D0 = fw._today_ord(conn)
    today = datetime.date.fromordinal(D0)

    # ---- fixtures: a county of the lord's own, kept by the econ state (the folk purse lives there) -------
    county, tid = "twpay_c", "twpay_t"
    probe_fixtures.create_full(conn, "LocationNode", {"id": county, "name": "Payshire", "type": "County",
                                                      "blob": json.dumps({"wealth_mult": 1.0})})
    probe_fixtures.create_full(conn, "TitleNode", {"id": tid, "name": "County of Payshire", "tier": "Count",
                                                   "gold": 40000, "military_strength": 1})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                 {"c": pid, "t": tid})
    conn.execute("MATCH (t:TitleNode {id: $t}), (l:LocationNode {id: $l}) CREATE (t)-[:CAPITAL_LOCATION]->(l)",
                 {"t": tid, "l": county})
    est = econ.load(conn)
    econ.county(est, county)
    econ.save(conn, est)
    souls = []

    def mk_town(tag, golds):
        sid = f"twpay_{tag}"
        probe_fixtures.create_full(conn, "LocationNode", {"id": sid, "name": f"Ash{tag}", "type": "Settlement",
                                                          "blob": json.dumps({"kind": "Town", "wall_level": 0})})
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                     {"a": county, "b": sid})
        probe_fixtures.create_full(conn, "LocationNode", {"id": f"{sid}_h", "name": "House", "type": "Structure",
                                                          "width": 30.0, "height": 30.0,
                                                          "blob": json.dumps({"charter_category": "Residential"})})
        conn.execute("MATCH (a:LocationNode {id: $a}), (b:LocationNode {id: $b}) CREATE (a)-[:CONTAINS]->(b)",
                     {"a": sid, "b": f"{sid}_h"})
        for i, g in enumerate(golds):
            cid = f"twpay_{tag}_{i}"
            insert_placeholder_char(conn, cid, f"Burgess {i} of {tag}", generate_dob(35, today), "Male",
                                    is_noble=False, roles=["Resident"])
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = true, c.gold = $g",
                         {"c": cid, "g": int(g)})
            clergy_gen._locate(conn, cid, f"{sid}_h")
            souls.append(cid)
        return sid

    rich, poor, bare = mk_town("rich", [2000] * 5), mk_town("poor", [500] * 5), mk_town("bare", [])
    lender = "twpay_lender"
    insert_placeholder_char(conn, lender, "Gerold the Usurer", generate_dob(50, today), "Male",
                            is_noble=False, roles=["Resident"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 20000", {"c": lender})
    offered = [True]

    def gold(cid):
        return int(rows("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0][0])

    def fake_lenders(conn_, need=0, near="", exclude=(), not_council_of=""):
        if not offered[0] or gold(lender) < need:
            return []
        return [{"cid": lender, "name": "Gerold the Usurer", "gold": gold(lender), "county": county,
                 "council_of": ""}]
    finance_loans.moneylenders = fake_lenders
    my_titles = [r[0] for r in rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id",
                                    {"p": pid})]

    def lord():
        return sum(fw._gold_of(conn, t) for t in my_titles)

    def folk():
        return purse.balance(conn, (purse.FOLK, county))

    def snap():
        return {"lord": lord(), "folk": folk(), "town": sum(gold(c) for c in souls), "lender": gold(lender)}

    def total(s):
        return sum(s.values())

    def blob_of(lid):
        r = rows("MATCH (n:LocationNode {id: $id}) RETURN n.blob", {"id": lid})
        return json.loads(r[0][0]) if r and r[0][0] else {}

    def active():
        return fw.works_of(blob_of(county))["active"]

    def start(place, paid_by):
        return fw.start_work(conn, pid, tid, county, "town_walls", place_id=place, paid_by=paid_by)

    def abandon():
        return fw.abandon_work(conn, pid, tid, county)

    spec = fw.WORKS["town_walls"]
    months = spec["months"]
    title = {"id": tid, "tier": "Count", "gold": fw._gold_of(conn, tid), "holder_cid": pid}
    check("F0_fixture_county_in_the_econ_state", fw._folk_ep(conn, county) == (purse.FOLK, county))

    # ---- P1 -----------------------------------------------------------------------------------------------
    s0 = snap()
    r_mill = fw.start_work(conn, pid, tid, county, "mill", paid_by="burgesses")
    check("P1_bad_payers_refused",
          fw.can_start(conn, state, title, county, "town_walls", lord_cid=pid, paid_by="the_abbot") == (False, "bad_payer")
          and fw.can_start(conn, state, title, county, "mill", lord_cid=pid, paid_by="shared") == (False, "bad_payer")
          and r_mill.get("reason") == "bad_payer" and snap() == s0 and active() is None, str(r_mill.get("reason")))
    check("P1_cost_split", fw.cost_split("town_walls", "lord") == (6500, 0)
          and fw.cost_split("town_walls", "shared") == (3250, 3250)
          and fw.cost_split("town_walls", "burgesses") == (0, 6500) and fw.cost_split("mill", "lord") == (2800, 0))

    # ---- P2: the lord's own ---------------------------------------------------------------------------------
    s0 = snap()
    r = start(rich, "lord")
    s1 = snap()
    act = active() or {}
    check("P2_lord_pays_the_first_instalment", r.get("ok") and s0["lord"] - s1["lord"] == spec["inst_d"]
          and s1["folk"] - s0["folk"] == spec["inst_d"] and s1["town"] == s0["town"] and s1["lender"] == s0["lender"],
          f"{r.get('reason')} {s0} {s1}")
    check("P2_record", act.get("paid_by") == "lord" and act.get("lord_cost_d") == 6500
          and act.get("burgess_cost_d") == 0 and act.get("lord_inst_d") == spec["inst_d"]
          and act.get("place_id") == rich, str(act))
    check("P2_conserved", total(s0) == total(s1))
    abandon()

    # ---- P3: shared, a rich town ----------------------------------------------------------------------------
    s0 = snap()
    r = start(rich, "shared")
    s1 = snap()
    act = active() or {}
    li = 3250 // months
    check("P3_shared_opens", r.get("ok") and r.get("paid_by") == "shared", str(r.get("reason")))
    check("P3_lord_pays_a_quarter_of_his_half", s0["lord"] - s1["lord"] == li, f"{s0} {s1}")
    check("P3_town_half_gathered_from_its_purses", s0["town"] - s1["town"] == 3250 and s1["lender"] == s0["lender"]
          and act.get("town_gathered_d") == 3250 and act.get("town_borrowed_d") == 0 and not blob_of(rich).get("town_debt"),
          f"{s0} {s1} {act}")
    check("P3_folk_get_both", s1["folk"] - s0["folk"] == li + 3250)
    check("P3_conserved_to_the_penny", total(s0) == total(s1), f"{total(s0)} {total(s1)}")
    va = None
    for c in (fw.view(conn, state, dict(title, county_ids=[county])) or {}).get("counties") or []:
        if c.get("county_id") == county or c.get("id") == county:
            va = c.get("active")
    check("P3_chest_view_shows_his_part", va is not None and va.get("paid_by") == "shared"
          and va.get("remaining_d") == 3250 - li and va.get("inst_d") == li and va.get("burgess_cost_d") == 3250, str(va))

    # ---- P6a: a new month bills the lord his own quarter -----------------------------------------------------
    def ctx_next_month():
        d = today.replace(day=1) + datetime.timedelta(days=40)
        return {"day_ord": d.toordinal(), "date": d, "year": d.year, "month": d.month, "week": 0, "is_player": True,
                "fort_id": None, "county_ids": [county], "county_blobs": {county: blob_of(county)},
                "coin_render": {county: 0}, "treasury_start": lord(), "expenses_est": 0, "steward": None,
                "marshal": None, "h01": fe.h01}
    s0 = snap()
    fw.week_step(conn, state, dict(title, gold=fw._gold_of(conn, tid)), ctx_next_month())
    s1 = snap()
    act = active() or {}
    check("P6_shared_month_bills_his_quarter", s0["lord"] - s1["lord"] == li and act.get("inst_n") == 2
          and int(act.get("stalled") or 0) == 0 and total(s0) == total(s1), f"{s0} {s1} {act.get('inst_n')}")
    abandon()

    # ---- P4: burgesses, a poor town ---------------------------------------------------------------------------
    s0 = snap()
    r = start(poor, "burgesses")
    s1 = snap()
    act = active() or {}
    debt = (blob_of(poor).get("town_debt") or [{}])[-1]
    check("P4_burgess_order_opens", r.get("ok"), str(r.get("reason")))
    check("P4_lord_pays_nothing", s1["lord"] == s0["lord"] and act.get("lord_cost_d") == 0
          and act.get("lord_inst_d") == 0, f"{s0} {s1}")
    check("P4_pool_spares_what_it_can_and_the_lender_the_rest",
          s0["town"] - s1["town"] == 1500 and s0["lender"] - s1["lender"] == 5000
          and act.get("town_borrowed_d") == 5000 and act.get("town_creditor_cid") == lender, f"{s0} {s1} {act}")
    check("P4_the_towns_debt_names_its_lender", debt.get("creditor_name") == "Gerold the Usurer"
          and debt.get("principal_d") == 5000 and debt.get("owed_d") == 5500, str(debt))
    check("P4_conserved_to_the_penny", total(s0) == total(s1) and s1["folk"] - s0["folk"] == 6500)

    # ---- P6b: a burgess wall never bills or stalls the lord ----------------------------------------------------
    s0 = snap()
    fw.week_step(conn, state, dict(title, gold=fw._gold_of(conn, tid)), ctx_next_month())
    s1 = snap()
    act = active() or {}
    check("P6_burgess_month_bills_the_lord_nothing", s1 == s0 and act and int(act.get("stalled") or 0) == 0
          and not act.get("due_d"), f"{s0} {s1} {act}")

    # ---- P7: abandon keeps the folk's coin ---------------------------------------------------------------------
    s0 = snap()
    ra = abandon()
    s1 = snap()
    check("P7_abandon_keeps_the_folks_coin", ra.get("ok") and s1 == s0 and active() is None
          and len(blob_of(poor).get("town_debt") or []) == 1, f"{s0} {s1}")

    # ---- P8: a second order the same day gathers afresh ---------------------------------------------------------
    s0 = snap()
    r = start(poor, "burgesses")
    s1 = snap()
    check("P8_second_order_is_not_a_replay", r.get("ok") and s1["folk"] - s0["folk"] == 6500
          and total(s0) == total(s1) and len(blob_of(poor).get("town_debt") or []) == 2, f"{s0} {s1}")
    abandon()

    # ---- P5: no lender moves nothing ----------------------------------------------------------------------------
    offered[0] = False
    s0 = snap()
    r_b = start(bare, "burgesses")
    s1 = snap()
    r_s = start(bare, "shared")
    s2 = snap()
    check("P5_no_lender_burgesses", r_b.get("reason") == "no_lender" and s1 == s0 and active() is None, f"{r_b.get('reason')} {s0} {s1}")
    check("P5_no_lender_shared_gives_the_lord_back", r_s.get("reason") == "no_lender" and s2 == s0
          and active() is None and not blob_of(bare).get("town_debt"), f"{r_s.get('reason')} {s0} {s2}")
    offered[0] = True

    # ---- P9: project loans ---------------------------------------------------------------------------------------
    def offers(pb):
        return finance_loans.creditors_for(conn, fe._load_state(conn), dict(title, gold=fw._gold_of(conn, tid)),
                                           mint=False, for_work={"key": "town_walls", "county": county, "paid_by": pb})
    o_l, o_s, o_b = offers("lord"), offers("shared"), offers("burgesses")
    check("P9_offers_exist", bool(o_l) and bool(o_s) and bool(o_b), f"{len(o_l)} {len(o_s)} {len(o_b)}")
    check("P9_lord_loan_on_the_whole_cost", all(o["work_cost_d"] == 6500 and not o["work_error"] for o in o_l),
          str([(o["kind"], o["work_cost_d"], o["work_error"]) for o in o_l]))
    check("P9_shared_loan_capped_at_his_half",
          all(o["work_cost_d"] == 3250 and o["ceiling_d"] <= 3250 and not o["work_error"] for o in o_s),
          str([(o["kind"], o["work_cost_d"], o["ceiling_d"]) for o in o_s]))
    check("P9_burgess_wall_has_no_lord_loan", all(o["work_error"] == "no_lord_share" and not o["for_work_key"]
                                                   for o in o_b), str([o["work_error"] for o in o_b]))
    kind = next((o["kind"] for o in o_s if o["ceiling_d"] > 0), "abbey")
    t_over = finance_loans.take(conn, pid, tid, kind, 3251, for_work_key="town_walls", work_county=county,
                                work_paid_by="shared")
    t_bur = finance_loans.take(conn, pid, tid, kind, 100, for_work_key="town_walls", work_county=county,
                               work_paid_by="burgesses")
    check("P9_take_refuses_past_his_part", not t_over.get("ok"), str(t_over))
    check("P9_take_refuses_a_burgess_wall", not t_bur.get("ok") and "no_lord_share" in str(t_bur.get("reason")),
          str(t_bur))

    # ---- P10: tabled and decreed --------------------------------------------------------------------------------
    run_matters(conn, pid, tid, county, rich, snap, total, active, abandon)


def run_matters(conn, pid, tid, county, rich, snap, total, active, abandon):
    from db import finance_engine as fe, finance_matters as fmat, finance_sweep, matters
    args = {"title_id": tid, "county_id": county, "key": "town_walls", "place_id": rich, "paid_by": "shared"}
    council_tid = matters.council_title_id(conn, pid) or tid
    r = matters.table(conn, council_tid, "", "start_work", args)
    item = next((it for it in matters.agenda(conn, council_tid)
                 if it.get("kind") == "start_work" and (it.get("args") or {}).get("county_id") == county), None)
    ia = (item or {}).get("args") or {}
    check("P10_tabled_keeps_place_and_payer", r.get("ok") and ia.get("place_id") == rich
          and ia.get("paid_by") == "shared" and ia.get("place_name") == "Ashrich", f"{r} {ia}")
    line = fmat.proposal_line(matters.motion_of(item or {}), {county: {"name": "Payshire"}})
    check("P10_proposal_line_names_town_and_payer", "Ashrich" in line and "burgesses" in line, line)
    s0 = snap()
    res = finance_sweep.apply_decision(conn, fe, pid, tid, matters.motion_of(item or {}), by="decree")
    act = active() or {}
    check("P10_decree_keeps_place_and_payer", res.get("ok") and act.get("place_id") == rich
          and act.get("paid_by") == "shared" and total(s0) == total(snap()), f"{res.get('reason')} {act}")
    check("P10_decree_line_names_town_and_payer", any("Ashrich" in s and "burgesses" in s
                                                       for s in (res.get("lines") or [])), str(res.get("lines")))
    abandon()


if __name__ == "__main__":
    sys.exit(main())
