"""Holy day shop-counter probe (db/holy_shop_probe.py — Living Towns WP-H H3).

HS1  Full-rest faith shop (Catholic / Orthodox / Jewish): on its weekly day at
     14:00, counter_view, buy, and sell refuse with
     "The shutters are up at {name}: the house keeps its holy day."; the next
     day at 14:00 counter_view reopens.
HS2  Office-rest faith shop (if the world has one, else SKIP note): shut inside
     the office window with "{name} is shut while its keeper is at the holy office.",
     open two hours after the window.
HS3  Shop with no living master: unchanged (open) on the holy day.
HS4  Keeper of a commonly_secret faith (rel_cathar): never shut.
HS5  Player-perspective edge cases on isolated copy fixtures: opening the counter
     one minute before the office window then buying/selling one minute inside it,
     wholesale buy_lot / sell_lot gating without double-gating, note_haggle
     returning None without burning the day's haggle while shut, repeated calls,
     current_time = 0 / NULL handling, and a shop whose keeper died.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe holy_shop_probe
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

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset — use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="holy_shop_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "holy_shop_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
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


def run(conn):
    from db import death_engine
    from db import econ
    from db import econ_catalog as ec
    from db import holy_day
    from db import manpower as mp
    from db import merchant_travel as mt
    from db.placeholder_generator import insert_placeholder_char
    from db import religion
    from db import religion_calendar
    from db import religion_catalog
    from db import trade_catalog as tc
    from db import trade_engine as te

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    def make_structure(sid, settlement, subcat, display_name=None):
        conn.execute(
            "CREATE (n:LocationNode {id: $id, name: $nm, type: 'Structure', "
            "polygon: '', footprint: '', blob: $b, visual_buildings: '', visual_roads: ''})",
            {
                "id": sid,
                "nm": display_name if display_name is not None else f"Probe {subcat} {sid}",
                "b": json.dumps({
                    "charter_subcategory": subcat,
                    "parent_settlement_id": settlement,
                }),
            },
        )
        conn.execute(
            "MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
            "CREATE (s)-[:CONTAINS]->(n)",
            {"s": settlement, "n": sid},
        )

    def shut_at(sid, kind_name):
        """What the shut sentence calls the shop: its title, else its kind as a common noun."""
        _t = one("MATCH (n:LocationNode {id: $id}) RETURN n.title", {"id": sid})
        title = str((_t or [""])[0] or "").strip()
        kind = (kind_name or "").strip()
        return title or (f"the {kind.lower()}" if kind else "the shop")

    def want_full_of(sid, kind_name):
        return f"The shutters are up at {shut_at(sid, kind_name)}: the house keeps its holy day."

    def want_off_of(sid, kind_name):
        at = shut_at(sid, kind_name)
        return f"{at[:1].upper()}{at[1:]} is shut while its keeper is at the holy office."

    def make_master(cid, name, role, structure_id):
        insert_placeholder_char(
            conn,
            cid,
            name,
            datetime.date(1030, 5, 1),
            "Male",
            is_noble=False,
            roles=["Resident", role],
            dynasty="",
        )
        conn.execute(
            "MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
            "CREATE (c)-[:LOCATED_IN]->(n)",
            {"c": cid, "n": structure_id},
        )

    def set_clock(d, minute):
        conn.execute(
            "MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
            {"d": d, "t": int(minute)},
        )

    def weekly_date_for(rid, base=datetime.date(1066, 1, 1)):
        slot = religion_calendar.service_slot(rid)
        if not slot:
            return None, None
        want_wd, hour = int(slot[0]), int(slot[1])
        delta = (want_wd - base.weekday()) % 7
        return base + datetime.timedelta(days=delta), hour

    def mint_sellable(item_id, good_key):
        val = max(1, int(tc.good_price(good_key)))
        conn.execute(
            "CREATE (i:ItemNode {id: $id, name: $n, value: $v, bonus: '', blob: $b})",
            {
                "id": item_id,
                "n": tc.good_name(good_key),
                "v": val,
                "b": json.dumps({"good_key": good_key}),
            },
        )
        conn.execute(
            "MATCH (c:Character {id: $p}), (i:ItemNode {id: $i}) "
            "CREATE (c)-[:OWNS_ITEM]->(i)",
            {"p": pid, "i": item_id},
        )
        return item_id

    def prime_shop(sid, good_key):
        ctxt = te.shop_of(conn, sid)
        county = ctxt.get("county")
        if county:
            est = econ.load(conn)
            crec = econ.county(est, county)
            for gk in ec.GOODS:
                crec["stock"][gk] = max(float(crec["stock"].get(gk, 0.0) or 0.0), 20.0)
            econ.reprice_county(est, county)
            econ.save(conn, est)
        ctxt = te.shop_of(conn, sid)
        stock = ctxt["shop"].setdefault("stock", {})
        stock[good_key] = max(int(stock.get(good_key, 0)), 4)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 2000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])
        return te.shop_of(conn, sid)

    def scan_world_shops():
        found = []
        # Only structures whose blob names a counter kind reach shop_of: a world has thousands of
        # structures and every parameterised execute leaks (AGENTS.md, Kuzu law). The always-open
        # counters (te.HOLY_OPEN_SUBCATS) are checked on their own below.
        for (sid, blob) in rows(
            "MATCH (n:LocationNode) WHERE n.type = 'Structure' RETURN n.id, n.blob ORDER BY n.id"
        ):
            try:
                _sub = (json.loads(blob) if blob else {}).get("charter_subcategory")
            except (TypeError, ValueError):
                _sub = None
            if _sub not in tc.SHOP_STOCK or _sub in te.HOLY_OPEN_SUBCATS:
                continue
            ctxt = te.shop_of(conn, sid)
            if not ctxt or ctxt.get("frozen"):
                continue
            master = ctxt.get("master")
            alive_master = None
            rid = None
            if master and master.get("cid"):
                drow = one(
                    "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)",
                    {"id": master["cid"]},
                )
                if not (drow and bool(drow[0])):
                    alive_master = master
                    rid = religion.religion_of(conn, master["cid"])[0]
            found.append({
                "sid": sid,
                "ctxt": ctxt,
                "master": alive_master,
                "rid": rid,
            })
        return found

    # ---- Ensure schemas & baseline economy/religion -------------------------
    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    econ.ensure_schema(conn)
    mp.ensure_schema(conn)
    mp_st = mp.load_state(conn)
    mp.ensure_all(conn, mp_st)
    mp.save_state(conn, mp_st)

    st = econ.load(conn)
    d_jan = datetime.date(1066, 1, 1)
    econ.ensure_seeded(conn, st, d_jan.toordinal(), d_jan)
    econ.save(conn, st)

    pid = one(
        "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1"
    )[0]
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})

    sett_rows = rows(
        "MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN c.id, s.id ORDER BY c.id, s.id"
    )
    check("HS0 world has at least one county settlement", len(sett_rows) >= 1)
    host_county, host_sett = sett_rows[0][0], sett_rows[0][1]

    # Snapshot the world's own shops BEFORE minting any probe fixture.
    world_shops = scan_world_shops()

    # ---- HS1: Full-rest faith shop (Catholic / Orthodox / Jewish) -----------
    full_entry = None
    for entry in world_shops:
        if not entry["master"] or not entry["rid"]:
            continue
        hd_date, _ = weekly_date_for(entry["rid"])
        if hd_date is None:
            continue
        hd_info = holy_day.day_of(entry["rid"], hd_date)
        if hd_info and hd_info["rest"] == "full" and not hd_info["secret"]:
            full_entry = entry
            break

    if full_entry is None:
        # Unmaterialized or non-Abrahamic world fallback: mint one Catholic bakery
        # on the copy and locate it via the same query.
        make_structure("probe_hs_full_bakery", host_sett, "Bakery")
        make_master("probe_hs_full_baker", "Master Aldric", "Baker", "probe_hs_full_bakery")
        religion.follow(conn, "probe_hs_full_baker", "rel_catholic")
        for entry in scan_world_shops():
            if not entry["master"] or not entry["rid"]:
                continue
            hd_date, _ = weekly_date_for(entry["rid"])
            hd_info = holy_day.day_of(entry["rid"], hd_date) if hd_date else None
            if hd_info and hd_info["rest"] == "full" and not hd_info["secret"]:
                full_entry = entry
                break

    check("HS1 found a shop whose living master keeps a full-rest faith", full_entry is not None)
    full_sid = full_entry["sid"]
    full_rid = full_entry["rid"]
    full_date, _ = weekly_date_for(full_rid)
    set_clock(full_date, 14 * 60)

    full_good = tc.SHOP_STOCK[full_entry["ctxt"]["subcat"]][0][0]
    full_ctxt = prime_shop(full_sid, full_good)
    want_full = want_full_of(full_sid, full_ctxt.get("name"))
    hs1_item = mint_sellable("item_hs1_ware", full_good)
    purse_before = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])

    v_full_shut = te.counter_view(conn, pid, full_sid)
    check(
        "HS1 counter_view shut at 14:00 on full holy day with exact sentence",
        v_full_shut == {"ok": False, "reason": want_full},
        str(v_full_shut),
    )
    b_full_shut = te.buy(conn, pid, full_sid, full_good)
    check(
        "HS1 buy refuses at 14:00 on full holy day with exact sentence",
        b_full_shut == {"ok": False, "reason": want_full},
        str(b_full_shut),
    )
    s_full_shut = te.sell(conn, pid, full_sid, hs1_item)
    check(
        "HS1 sell refuses at 14:00 on full holy day with exact sentence",
        s_full_shut == {"ok": False, "reason": want_full},
        str(s_full_shut),
    )
    purse_after = int(one("MATCH (c:Character {id: $p}) RETURN c.gold", {"p": pid})[0])
    still_held = one(
        "MATCH (c:Character {id: $p})-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN i.id",
        {"p": pid, "i": hs1_item},
    )
    check(
        "HS1 refused buy and sell move neither coin nor item",
        purse_after == purse_before and still_held is not None,
        f"purse {purse_before} -> {purse_after}, held={still_held}",
    )

    next_date = full_date + datetime.timedelta(days=1)
    set_clock(next_date, 14 * 60)
    prime_shop(full_sid, full_good)
    v_full_open = te.counter_view(conn, pid, full_sid)
    check(
        "HS1 next day at 14:00 counter_view reopens (ok True)",
        v_full_open.get("ok") is True,
        str(v_full_open),
    )

    # ---- HS2: Office-rest faith shop (if the world has one) -----------------
    office_candidates = []
    for entry in world_shops:
        if not entry["master"] or not entry["rid"]:
            continue
        od_date, od_hour = weekly_date_for(entry["rid"])
        if od_date is None:
            continue
        od_info = holy_day.day_of(entry["rid"], od_date)
        if od_info and od_info["rest"] == "office" and not od_info["secret"]:
            end_plus_2h = od_hour * 60 + holy_day.OFFICE_MIN + holy_day.AFTER_MIN + 120
            office_candidates.append((end_plus_2h >= 1440, entry, od_date, od_hour))
    office_candidates.sort(key=lambda t: (t[0], t[1]["sid"]))

    if office_candidates:
        _, off_entry, off_date, off_hour = office_candidates[0]
        off_sid = off_entry["sid"]
        set_clock(off_date, off_hour * 60 + 15)
        off_good = tc.SHOP_STOCK[off_entry["ctxt"]["subcat"]][0][0]
        off_ctxt = prime_shop(off_sid, off_good)
        want_off = want_off_of(off_sid, off_ctxt.get("name"))
        hs2_item = mint_sellable("item_hs2_ware", off_good)

        vo_shut = te.counter_view(conn, pid, off_sid)
        bo_shut = te.buy(conn, pid, off_sid, off_good)
        so_shut = te.sell(conn, pid, off_sid, hs2_item)
        check(
            "HS2 world office-faith shop shut inside office window with office sentence",
            vo_shut == {"ok": False, "reason": want_off}
            and bo_shut == {"ok": False, "reason": want_off}
            and so_shut == {"ok": False, "reason": want_off},
            f"view={vo_shut} buy={bo_shut} sell={so_shut}",
        )
        after_2h = off_hour * 60 + holy_day.OFFICE_MIN + holy_day.AFTER_MIN + 120
        if after_2h < 1440:
            set_clock(off_date, after_2h)
        else:
            set_clock(off_date + datetime.timedelta(days=1), after_2h - 1440)
        vo_open = te.counter_view(conn, pid, off_sid)
        check(
            "HS2 world office-faith shop open two hours after the office window",
            vo_open.get("ok") is True,
            str(vo_open),
        )
    else:
        print("NOTE: HS2 SKIP on world scan — this world has no shop master keeping an office-only faith.")

    # ---- HS3: A shop with no living master is unchanged on that day ---------
    nomaster_entry = next((e for e in world_shops if e["master"] is None), None)
    if nomaster_entry is not None:
        nomaster_sid = nomaster_entry["sid"]
    else:
        nomaster_sid = "probe_hs_nomaster_shop"
        make_structure(nomaster_sid, host_sett, "Bakery")

    set_clock(full_date, 14 * 60)
    vn_14 = te.counter_view(conn, pid, nomaster_sid)
    set_clock(full_date, 9 * 60)
    vn_09 = te.counter_view(conn, pid, nomaster_sid)
    check(
        "HS3 shop with no living master stays open on holy day (09:00 and 14:00)",
        vn_14.get("ok") is True and vn_09.get("ok") is True,
        f"14:00={vn_14} 09:00={vn_09}",
    )

    # ---- HS4: Keeper of a commonly_secret faith (rel_cathar) never shut -----
    cathar_entry = next(
        (
            e for e in world_shops
            if e["master"] and e["rid"]
            and "commonly_secret" in (religion_catalog.doctrine(e["rid"], "special", []) or ())
        ),
        None,
    )
    if cathar_entry is not None:
        cathar_sid = cathar_entry["sid"]
        cathar_rid = cathar_entry["rid"]
    else:
        print("NOTE: HS4 no existing rel_cathar shop keeper in world — verifying minted rel_cathar keeper on copy.")
        cathar_sid = "probe_hs_cathar_potter"
        cathar_rid = "rel_cathar"
        make_structure(cathar_sid, host_sett, "Potter")
        make_master("probe_hs_cathar_master", "Master Toma", "Potter", cathar_sid)
        religion.follow(conn, "probe_hs_cathar_master", cathar_rid)

    c_date, c_hour = weekly_date_for(cathar_rid)
    set_clock(c_date, c_hour * 60 + 15)
    vc_rite = te.counter_view(conn, pid, cathar_sid)
    set_clock(c_date, 14 * 60)
    vc_afternoon = te.counter_view(conn, pid, cathar_sid)
    check(
        "HS4 commonly_secret faith (rel_cathar) keeper is never shut (even at rite hour)",
        vc_rite.get("ok") is True and vc_afternoon.get("ok") is True,
        f"rite={vc_rite} afternoon={vc_afternoon}",
    )

    # ---- HS5: Edge cases (open->shut minute boundary, buy_lot/sell_lot, -----
    # ----      note_haggle, repeated calls, dead keeper, time=0/NULL, fallback)
    te.delete_lot_items(conn, pid, [x["item_id"] for x in te.carried_lots(conn, pid)])

    mkt_sid = "probe_hs_sunni_market"
    warden_cid = "probe_hs_sunni_warden"
    make_structure(mkt_sid, host_sett, "Market")
    make_master(warden_cid, "Master Tariq", "Market Warden", mkt_sid)
    religion.follow(conn, warden_cid, "rel_sunni")
    # A Sunni-kept counter that DOES shut for the office (the Market keeps its day).
    bak_sid = "probe_hs_sunni_bakery"
    baker_cid = "probe_hs_sunni_baker"
    make_structure(bak_sid, host_sett, "Bakery")
    make_master(baker_cid, "Master Yusuf", "Baker", bak_sid)
    religion.follow(conn, baker_cid, "rel_sunni")
    bak_good = tc.SHOP_STOCK["Bakery"][0][0]

    fri_date, fri_hour = weekly_date_for("rel_sunni")   # Friday, 12:00 (window 11:30..13:30)
    gather_start = fri_hour * 60 - holy_day.GATHER_MIN  # 690 = 11:30
    window_end = fri_hour * 60 + holy_day.OFFICE_MIN + holy_day.AFTER_MIN  # 810 = 13:30

    # Open 1 minute BEFORE gather window (11:29)
    set_clock(fri_date, gather_start - 1)
    prime_shop(mkt_sid, "loaf")
    prime_shop(bak_sid, bak_good)
    est = econ.load(conn)
    hrec = econ.county(est, host_county)
    hrec["stock"]["wool_sack"] = 35.0
    hrec["folk_d"] = econ.folk_reserve(est, host_county) + 100000
    econ.reprice_county(est, host_county)
    econ.save(conn, est)

    minted_lot = mt.mint_lot(conn, pid, "wool_sack", 1, "foreign_market")
    lot_iid = minted_lot["item_id"]

    v_before = te.counter_view(conn, pid, bak_sid)
    check(
        "HS5a a Sunni-kept bakery is open 1 min before the gather window (11:29)",
        v_before.get("ok") is True,
        str(v_before),
    )

    # The clock ticks into the gather window (11:31) while the panel is already open
    set_clock(fri_date, gather_start + 1)
    want_off = want_off_of(bak_sid, f"Probe Bakery {bak_sid}")
    r_buy = te.buy(conn, pid, bak_sid, bak_good)
    r_hag = te.note_haggle(conn, bak_sid, baker_cid, "success")
    set_clock(fri_date, fri_hour * 60 + 15)
    v_mid = te.counter_view(conn, pid, bak_sid)
    set_clock(fri_date, fri_hour * 60 + holy_day.OFFICE_MIN + 15)
    v_after_phase = te.counter_view(conn, pid, bak_sid)
    check(
        "HS5b buying at 11:31 after opening at 11:29 refuses, and the counter stays shut through the office and the talk after",
        r_buy == {"ok": False, "reason": want_off}
        and v_mid == {"ok": False, "reason": want_off}
        and v_after_phase == {"ok": False, "reason": want_off},
        f"buy={r_buy} mid={v_mid} after={v_after_phase}",
    )
    check(
        "HS5c note_haggle returns None while shut and does not burn the day's haggle",
        r_hag is None,
        str(r_hag),
    )

    # THE MARKET KEEPS ITS DAY: its Sunni warden's office does not shut it (inside the window)
    set_clock(fri_date, fri_hour * 60 + 15)
    wool_before = float(econ.load(conn)["counties"][host_county]["stock"]["wool_sack"])
    v_mkt = te.counter_view(conn, pid, mkt_sid)
    bl_mkt = te.buy_lot(conn, pid, mkt_sid, "wool_sack", n=1)
    sl_mkt = te.sell_lot(conn, pid, mkt_sid, lot_iid)
    check(
        "HS5d the market (and so its lot trades) stays open while its keeper is at the office",
        v_mkt.get("ok") is True and bl_mkt.get("ok") is True and sl_mkt.get("ok") is True,
        f"view={v_mkt.get('ok')} bl={bl_mkt} sl={sl_mkt} wool_before={wool_before}",
    )

    # Two hours after the office window (15:30): the bakery is open and the haggle counts
    set_clock(fri_date, window_end + 120)
    v_reopen = te.counter_view(conn, pid, bak_sid)
    hag_reopen = te.note_haggle(conn, bak_sid, baker_cid, "success")
    check(
        "HS5d2 two hours after the office window (15:30) the bakery reopens and the haggle counts",
        v_reopen.get("ok") is True and bool(hag_reopen) and "haggle success" in hag_reopen,
        f"view={v_reopen.get('ok')} hag={hag_reopen}",
    )

    # An inn and a tavern keep their doors on a full holy day
    sun_open, _ = weekly_date_for("rel_catholic")
    set_clock(sun_open, 14 * 60)
    from db.placeholder_generator import OCCUPATIONS as _OCC
    _open_ok = []
    for _sub in ("Inn", "Tavern", "Fish Market", "Market"):
        _key = _sub.lower().replace(" ", "_")
        _sid = f"probe_hs_open_{_key}"
        _cid = f"probe_hs_open_{_key}_keeper"
        make_structure(_sid, host_sett, _sub)
        make_master(_cid, f"Master {_key}", _OCC.get(_sub, ("Keeper", 1))[0], _sid)
        religion.follow(conn, _cid, "rel_catholic")
        prime_shop(_sid, tc.SHOP_STOCK[_sub][0][0])
        _ctx = te.shop_of(conn, _sid)
        _v = te.counter_view(conn, pid, _sid)
        _open_ok.append((_sub, bool(_ctx and _ctx.get("master")), _v.get("ok"), _v.get("reason")))
    _ctl_sid = "probe_hs_open_control_bakery"
    make_structure(_ctl_sid, host_sett, "Bakery")
    make_master("probe_hs_open_control_baker", "Master Control", "Baker", _ctl_sid)
    religion.follow(conn, "probe_hs_open_control_baker", "rel_catholic")
    _v_ctl = te.counter_view(conn, pid, _ctl_sid)
    check(
        "HS5g an inn, a tavern, a fish market and a market (each with its living Catholic master) are open on Sunday, while a Catholic bakery is shut the same minute",
        all(has_master and ok is True for _s, has_master, ok, _r in _open_ok)
        and _v_ctl.get("ok") is False,
        f"{_open_ok} control={_v_ctl}",
    )

    # master_facts: the keeper's talk while shut (no sale lines) and when met AWAY from his counter
    _ctl_room = one("MATCH (n:LocationNode {id: $s})-[:CONTAINS]->(r:LocationNode) RETURN r.id LIMIT 1",
                    {"s": _ctl_sid})
    _facts_in = te.master_facts(conn, "probe_hs_open_control_baker", (_ctl_room or [_ctl_sid])[0])
    _facts_street = te.master_facts(conn, "probe_hs_open_control_baker", host_sett)
    check(
        "HS5h a shut keeper's own talk has no FOR SALE line and says the shop is shut; met in the street he is still told it",
        not any(str(x).startswith("FOR SALE") for x in _facts_in)
        and any("shut" in str(x) for x in _facts_in)
        and any("shut" in str(x) for x in _facts_street),
        f"in={_facts_in} street={_facts_street}",
    )
    set_clock(sun_open + datetime.timedelta(days=1), 14 * 60)
    _facts_mon = te.master_facts(conn, "probe_hs_open_control_baker", host_sett)
    check("HS5h2 the next day nothing is said of a shut shop in the street",
          not any("shut" in str(x) for x in _facts_mon), str(_facts_mon))

    # Dead keeper, empty shop name fallback ("The shop"), and current_time = 0 / NULL
    dead_sid = "probe_hs_dead_bakery"
    dead_cid = "probe_hs_dead_baker"
    make_structure(dead_sid, host_sett, "Bakery", display_name="")
    make_master(dead_cid, "Master Edric", "Baker", dead_sid)
    religion.follow(conn, dead_cid, "rel_catholic")
    sun_date, _ = weekly_date_for("rel_catholic")

    # Midnight (current_time = 0) & NULL current_time (-> 480) + fallback name "The shop"
    set_clock(sun_date, 0)
    v_midnight = te.counter_view(conn, pid, dead_sid)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = NULL",
                 {"d": sun_date})
    v_null_full = te.counter_view(conn, pid, dead_sid)
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = NULL",
                 {"d": fri_date})
    v_null_office = te.counter_view(conn, pid, bak_sid)   # NULL -> 08:00: outside the 11:30 window
    check(
        "HS5e current_time=0 and NULL handled cleanly; blank name falls back to 'The shop'",
        v_midnight == {"ok": False, "reason": want_full_of(dead_sid, "")}
        and v_null_full == {"ok": False, "reason": want_full_of(dead_sid, "")}
        and v_null_office.get("ok") is True,
        f"mid={v_midnight} null_full={v_null_full} null_off={v_null_office.get('ok')}",
    )

    # Keeper dies: c.is_dead = true (even before LOCATED_IN is severed), then LOCATED_IN severed
    set_clock(sun_date, 10 * 60)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": dead_cid})
    v_dead_edge = te.counter_view(conn, pid, dead_sid)
    conn.execute(
        "MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
        {"c": dead_cid},
    )
    v_dead_severed = te.counter_view(conn, pid, dead_sid)
    check(
        "HS5f shop whose keeper died is not shut on his holy day",
        v_dead_edge.get("ok") is True and v_dead_severed.get("ok") is True,
        f"with_edge={v_dead_edge} severed={v_dead_severed}",
    )


if __name__ == "__main__":
    sys.exit(main())
