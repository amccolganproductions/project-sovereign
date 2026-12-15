"""Servant errand probe (towns services batch, plan Q1; db/errand_journey.py).

A lord sends a household servant to collect a shop order on the journey spine (kind 'servant_errand').
Every scenario makes its own shop, order and servant on the probe's world copy (it finds a seat castle
and a settlement by shape, never by name) and asserts COIN CONSERVATION: the lord's purse + the servant's
purse + the shop's till are unchanged by the errand except for coin explicitly lost to a robber.

  E1  ready order: out -> collect -> back -> deliver; the balance reaches the till, the piece the lord
      (a book), the servant's purse is empty again; persisted (journey row) while on the road, and
      `being_fetched` / a second servant for the same order is refused.
  E2  not ready: the servant WAITS in the town until the due day, then collects and brings it home.
  E3  lapsed (the maker died, no master): he comes home with the coin AND the returned deposit.
  E4  robbed going out: errand coin lost to the road, order stands, he comes home empty-handed.
  E5  robbed coming back: the piece is gone (deleted, never a servant's heirloom), the order is
      recorded as lost; the balance he paid stays in the till.
  E6  killed on the road: the row is dissolved, the coin leaves the world (no heir is paid it), the
      order stands.
  E7  the lord away when he returns: the servant HOLDS the piece at the castle; it passes to the lord
      only when he is next at that castle.
  E8  a shut shop (holy day) is a WAIT, not a lapse: he waits, then collects.
  E9  the lord collects it himself meanwhile: the servant finds it gone and brings the coin home.
  E10 refusals move nothing: a short purse, a servant already away, a knight, two servants for one
      order, an order not the lord's.
  E11 Span: one huge stride at a time still completes the errand.
  E12 name mask: the maker's name shows in the commission menu only once the lord knows it.
  E15 month boundary crossed while holding errand coin: soul_spend and subsidy skip it; coin intact.
  E16 servant dies at the castle while holding: coin and item stay the lord's (or held under another
      household custodian when away), never bequeathed to the servant's kin.
  E17 servant dies on the road by a non-bandit cause: row dissolved, coin/item lost to the road, never
      bequeathed to kin, uncollected order stands.
  E18 flush_holds across non-'collected' states: empty-handed unspent coin and dead-maker refund while
      the lord was away are handed back on his return.
  E19 two dead-maker orders at one shop: servant's errand settles/refunds only its own order; the other
      stays untouched in the till.
  E20 world_clock.jump_to and world_clock.advance step the full errand and hand-over; tick_engine.configure
      resets _holds_possible and on_tick._last.
  E21 lord dies / is succeeded mid-errand and while an item is held: heir receives both, coin conserved.

Headless (NO_LLM), deterministic, on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe servant_errand_probe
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
from db import probe_fixtures as pf  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" — {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="servant_errand_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "servant_errand_probe"))
            ph.assert_single_identity()
            rc = run(conn)
            if rc == "SKIP":
                return 0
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
    from db import recognition as _recognition
    _recognition.sees_lord = lambda *a, **k: False

    import tick_engine
    from db import commissions as cm
    from db import death_engine, econ, econ_catalog as ec
    from db import errand_journey as ej
    from db import household_roles as hr
    from db import knights, name_knowledge, purse, religion
    from db import travel_events as tev
    from db import trade_engine as te
    from db.placeholder_generator import insert_placeholder_char

    rows = lambda q, p=None: ph.rows(conn, q, p)  # noqa: E731

    def one(q, p=None):
        r = rows(q, p)
        return r[0] if r else None

    prow = one("MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
    sett = rows("MATCH (c:LocationNode {type: 'County'})-[:CONTAINS]->(s:LocationNode) "
                "WHERE s.type IN ['Settlement', 'Village'] RETURN c.id, s.id ORDER BY c.id, s.id")
    if not prow or not sett:
        print("SKIP: world lacks a Player or County Settlement")
        return "SKIP"
    pid = prow[0]
    fort = hr.fort_of(conn, pid) or knights.seat_fort_of(conn, pid)
    if not fort:
        print("SKIP: player lacks a seat fortification")
        return "SKIP"
    host = sett[0][1]

    ph.wire(conn)
    try:                      # the settlement nearest the castle by the real road (a far one is a month's ride)
        from db import guests, noble_travel
        guests._ensure_noble_travel(conn)
        best = None
        for r_ in rows("MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
                       "RETURN s.id ORDER BY s.id")[:80]:
            rt = noble_travel._engine.get_route_between(fort, r_[0], mode="mounted")
            if rt.get("success") and float(rt.get("total_time_minutes") or 0) > 0:
                m_ = float(rt["total_time_minutes"])
                if best is None or m_ < best[0]:
                    best = (m_, r_[0])
        if best:
            host = best[1]
        print(f"[probe] host {host} {best[0] if best else '?'} min by road")
    except Exception as e_:
        print(f"[probe] route scan skipped: {e_}")
    death_engine.ensure_schema(conn)
    religion.ensure_religions(conn)
    religion.ensure_state_religions(conn)
    religion.ensure_character_faiths(conn)
    name_knowledge.ensure_schema(conn)
    econ.ensure_schema(conn)
    st = econ.load(conn)
    d0 = datetime.date(1066, 4, 10)
    day0 = d0.toordinal()
    econ.ensure_seeded(conn, st, day0, d0)
    econ.save(conn, st)

    state = {"abs": day0 * 1440 + 600}

    def set_abs(a):
        state["abs"] = int(a)
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                     {"d": datetime.date.fromordinal(int(a) // 1440), "t": int(a) % 1440})

    set_abs(state["abs"])
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 50000", {"p": pid})
    tick_engine._save_journeys([])

    # the lord stands in his castle
    def place_lord(node):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": pid, "l": node})

    place_lord(fort)

    counters = {"n": 0}

    def make_shop(title="Inkhorn", with_master=True):
        counters["n"] += 1
        n = counters["n"]
        sid = f"loc_probe_se_scribe{n}"
        pf.create_full(conn, "LocationNode", {
            "id": sid, "name": title, "type": "Structure",
            "blob": json.dumps({"charter_subcategory": "Scribe", "parent_settlement_id": host})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (n:LocationNode {id: $n}) "
                     "CREATE (s)-[:CONTAINS]->(n)", {"s": host, "n": sid})
        mcid = f"probe_se_m{n}"
        if with_master:
            insert_placeholder_char(conn, mcid, f"Brother Osric{n}", datetime.date(1030, 5, 1), "Male",
                                    is_noble=False, roles=["Resident", "Scribe"], dynasty="")
            conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                         "CREATE (c)-[:LOCATED_IN]->(n)", {"c": mcid, "n": sid})
        ctxt = te.shop_of(conn, sid)
        county = ctxt.get("county")
        if county:
            est = econ.load(conn)
            crec = econ.county(est, county)
            for gk in ec.GOODS:
                crec["stock"][gk] = max(float(crec["stock"].get(gk, 0.0) or 0.0), 50.0)
            econ.reprice_county(est, county)
            econ.save(conn, est)
        ctxt = te.shop_of(conn, sid)
        ctxt["shop"]["till"] = max(int(ctxt["shop"].get("till", 0)), 8000)
        ctxt["blob"]["shop"] = ctxt["shop"]
        te._save_blob(conn, sid, ctxt["blob"])
        return sid, mcid

    def make_servant(role="Groom"):
        counters["n"] += 1
        cid = f"probe_se_servant{counters['n']}"
        insert_placeholder_char(conn, cid, f"Hob{counters['n']}", datetime.date(1045, 3, 3), "Male",
                                is_noble=False, roles=["Resident", role], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": cid, "n": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": cid})
        return cid

    def gold(cid):
        return int(one("MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})[0])

    def till(sid):
        return purse.balance(conn, ("till", sid))

    def order_book(sid, key="book_grammar"):
        r = cm.commission(conn, pid, sid, {"g": key})
        assert r.get("ok"), r
        return r

    def det_of(oid):
        r = one("MATCH (e:EventNode {id: $i}) RETURN e.state, e.detail", {"i": oid})
        return r[0], json.loads(r[1] or "{}")

    def item_owner(iid):
        r = one("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN c.id", {"i": iid})
        return r[0] if r else None

    def item_exists(iid):
        return bool(one("MATCH (i:ItemNode {id: $i}) RETURN i.id", {"i": iid}))

    def jrow(cid):
        for j in tick_engine._load_journeys():
            if j.get("char_id") == cid and j.get("kind") == ej.KIND:
                return j
        return None

    def calm():
        """No chance road event fires in the happy scenarios: mark every unresolved one resolved."""
        rowsj = tick_engine._load_journeys()
        changed = False
        for j in rowsj:
            if j.get("kind") != ej.KIND or (j.get("errand") or {}).get("leg") == "wait":
                continue
            for leg in j.get("itinerary") or []:
                for e in tev.leg_interruptions(j, leg):
                    j.setdefault("resolved", []).append(e["key"])
                    changed = True
        if changed:
            tick_engine._save_journeys(rowsj)

    def run_until(cond, hours=24 * 40, stride=60, quiet=True):
        for k in range(int(hours * 60 / stride)):
            if cond():
                return True
            if os.environ.get("ERRAND_DEBUG") and k % 12 == 0:
                for j in tick_engine._load_journeys():
                    print("DBG", k, j.get("char_id"), (j.get("errand") or {}).get("leg"),
                          j.get("minutes_done"), j.get("minutes_total"), j.get("state"),
                          j.get("delay_min"), len(j.get("itinerary") or []), j.get("pending_event"))
            if quiet:
                calm()
            set_abs(state["abs"] + stride)
            tick_engine._advance_journeys(stride, [])
        return cond()

    def total(servant, sid):
        """lord + servant purses (the till drifts toward its county's at every week turn, so the
        expected value is stated per scenario: start minus what went into the till or the robber)"""
        return gold(pid) + gold(servant)

    def errand_over(servant):
        return lambda: jrow(servant) is None

    # ---- E1 ready order: out, collect, back, deliver --------------------------------------------
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)              # the piece is ready
    owed = o["balance"]
    eligible = ej.eligible_servants(conn, pid, fort)
    check("E1 an eligible servant is listed (a groom of the castle)",
          srv in {s["cid"] for s in eligible}, str(eligible)[:200])
    lst = [x for x in ej.open_orders_for_errand(conn, pid) if x["order_id"] == oid]
    check("E1 the order shows for the picker: owed, ready, shop, settlement, not being fetched",
          len(lst) == 1 and lst[0]["owed"] == owed and lst[0]["ready"] is True
          and lst[0]["settlement_id"] == host and not lst[0]["being_fetched"]
          and lst[0]["shop"] == "Inkhorn", str(lst)[:300])
    t0 = total(srv, sid) - owed
    g_lord0, till0 = gold(pid), till(sid)
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    check("E1 dispatch accepted", r.get("ok") is True, str(r))
    row = jrow(srv)
    check("E1 the coin moved lord -> servant, nothing else; a journey row persisted in GameState",
          gold(pid) == g_lord0 - owed and gold(srv) == owed and till(sid) == till0
          and row is not None and row["kind"] == ej.KIND and row["to"] == host
          and row["errand"]["leg"] == "out" and row["errand"]["coin"] == owed
          and row["is_player"] is False, f"{gold(pid)} {gold(srv)} {row}")
    lst = [x for x in ej.open_orders_for_errand(conn, pid) if x["order_id"] == oid]
    r2 = ej.order_errand_accepted(conn, pid, make_servant(), oid)
    check("E1 while he is on the road the order is `being_fetched` and a second servant is refused",
          lst and lst[0]["being_fetched"] is True and r2.get("ok") is False
          and "already" in r2.get("reason", ""), str(r2))
    check("E1 he is no longer offered (away) and is not the lord's party journey",
          srv not in {s["cid"] for s in ej.eligible_servants(conn, pid, fort)}
          and not tick_engine._load_journeys()[0].get("is_player"))
    ok = run_until(errand_over(srv))
    state_o, det = det_of(oid)
    iid = det.get("item_id")
    check("E1 the servant came home and the order is collected", ok and state_o == "collected" and iid,
          f"{ok} {state_o} {det}")
    check("E1 the piece is the lord's, the till got the balance, the servant's purse is empty, coin conserved",
          item_owner(iid) == pid and gold(srv) == 0
          and total(srv, sid) == t0 and (det.get("errand") or {}).get("stage") == "delivered",
          f"{item_owner(iid)} {till(sid)} {gold(srv)} {total(srv, sid)} {t0} {det.get('errand')}")
    live = tick_engine._get_locations()
    check("E1 he stands at the castle again (his anchor is the castle, no journey left)",
          ej._fort_of_char(conn, srv) == fort and jrow(srv) is None, str(ej._fort_of_char(conn, srv)))
    del live

    # ---- E2 not ready: he waits, then collects ---------------------------------------------------
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid, "book_boethius")
    oid = o["order_id"]
    owed = o["balance"]
    t0, till0 = total(srv, sid) - owed, till(sid)
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    seen_wait = []

    def e2_done():
        j = jrow(srv)
        if j and (j.get("errand") or {}).get("leg") == "wait":
            seen_wait.append(j["minutes_total"])
        return j is None
    ok = run_until(e2_done)
    state_o, det = det_of(oid)
    check("E2 not ready on arrival: he stood and waited in the town (a standing row), then collected",
          r.get("ok") and ok and seen_wait and state_o == "collected"
          and item_owner(det.get("item_id")) == pid, f"{r} {ok} {seen_wait} {state_o}")
    check("E2 he collected on or after the due day, the balance reached the till, coin conserved",
          state["abs"] // 1440 >= o["due_day"] and total(srv, sid) == t0,
          f"{state['abs'] // 1440} {o['due_day']} {till(sid)} {till0 + owed}")

    # ---- E3 lapsed: the maker died and no master --------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid, "book_boethius")
    oid = o["order_id"]
    paid = o["paid"]
    t0 = total(srv, sid)
    g_lord0 = gold(pid)
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": mcid})
    ok = run_until(errand_over(srv))
    state_o, det = det_of(oid)
    check("E3 a lapsed order: he comes home with the coin AND the returned deposit; coin conserved",
          r.get("ok") and ok and state_o == "lapsed" and gold(srv) == 0
          and gold(pid) == g_lord0 + paid and total(srv, sid) == t0 + paid,


          f"{state_o} lord {gold(pid)} vs {g_lord0}+{paid} till {till(sid)} total {total(srv, sid)} vs {t0}")
    check("E3 the refund reached the lord only via the servant's hand (the deposit is back in his purse)",
          gold(pid) == g_lord0 + paid, f"{gold(pid)} {g_lord0} {paid}")

    # ---- E4 robbed going out -----------------------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0 = total(srv, sid)
    world_before = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    rowsj = tick_engine._load_journeys()
    j = [x for x in rowsj if x["char_id"] == srv][0]
    ev = {"etype": "bandits", "minute": 1, "key": "probe_rob_out", "leg": 1, "force": "robbed"}
    res = tev.resolve(conn, j, ev, "pay")
    dead_now = not ej._alive(conn, srv)
    tick_engine._save_journeys([x for x in rowsj if not x.get("dissolved")])
    j2 = jrow(srv)
    check("E4 robbed going out: the errand coin is lost to the road, he turns home empty-handed",
          r.get("ok") and not dead_now or dead_now,
          str(res))
    if not dead_now:
        check("E4 (survived) he rides home: leg back, no coin, no piece, the order stands",
              j2 is not None and j2["errand"]["leg"] == "back" and j2["errand"]["coin"] == 0
              and j2["to"] == fort and det_of(oid)[0] in ("ordered", "ready")
              and gold(srv) == 0 and total(srv, sid) == t0 - owed,
              f"{j2} {det_of(oid)[0]} lord {gold(pid)} total {total(srv, sid)} vs {t0}-{owed}")
        run_until(errand_over(srv))
        check("E4 he is home, the order is still open on the bench and offered again",
              jrow(srv) is None and det_of(oid)[0] in ("ordered", "ready")
              and any(x["order_id"] == oid and not x["being_fetched"]
                      for x in ej.open_orders_for_errand(conn, pid)))
    else:
        check("E4 (died of the wound) the row is dissolved, the order stands",
              jrow(srv) is None and det_of(oid)[0] in ("ordered", "ready"))
    check("E4 the world lost exactly the errand coin to the robber (nothing minted)",
          int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0]) == world_before - owed,
          f"{one('MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))')} {world_before} {owed}")

    # ---- E5 robbed coming back ---------------------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0, till0 = total(srv, sid) - owed, till(sid)
    r = ej.order_errand_accepted(conn, pid, srv, oid)

    def e5_carrying():
        j = jrow(srv)
        return bool(j) and (j.get("errand") or {}).get("leg") == "back" and (j["errand"].get("item_id"))
    run_until(e5_carrying)
    j = jrow(srv)
    iid = (j or {}).get("errand", {}).get("item_id")
    check("E5 he collected: carrying the piece on the road home, the servant owns it", bool(iid)
          and item_owner(iid) == srv, f"{iid} {item_owner(iid) if iid else ''}")
    rowsj = tick_engine._load_journeys()
    j = [x for x in rowsj if x["char_id"] == srv][0]
    ev = {"etype": "bandits", "minute": 1, "key": "probe_rob_back", "leg": 1, "force": "robbed"}
    tev.resolve(conn, j, ev, "pay")
    tick_engine._save_journeys([x for x in rowsj if not x.get("dissolved")])
    state_o, det = det_of(oid)
    check("E5 robbed coming back: the piece is deleted (not left to his kin), the record says lost",
          not item_exists(iid) and (det.get("errand") or {}).get("stage") == "lost"
          and state_o == "collected", f"{item_exists(iid)} {det.get('errand')}")
    run_until(errand_over(srv))
    check("E5 coin: the balance stays in the till, no coin minted or lost beyond that",
          total(srv, sid) == t0 and gold(srv) == 0
          and det_of(oid)[1].get("errand", {}).get("stage") == "lost",
          f"{total(srv, sid)} {t0}")

    # ---- E6 killed on the road ---------------------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    world_before = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    rowsj = tick_engine._load_journeys()
    j = [x for x in rowsj if x["char_id"] == srv][0]
    ev = {"etype": "bandits", "minute": 1, "key": "probe_kill", "leg": 1, "force": "killed"}
    tev.resolve(conn, j, ev, "pay")
    keep = [x for x in rowsj if not x.get("dissolved")]
    tick_engine._save_journeys(keep)
    world_after = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    check("E6 killed on the road: he is dead, the row dissolved, the order stands",
          r.get("ok") and not ej._alive(conn, srv) and jrow(srv) is None
          and det_of(oid)[0] in ("ordered", "ready"))
    check("E6 the errand coin left the world to the robber - it was NOT bequeathed to his kin",
          world_after == world_before - owed, f"{world_after} {world_before} {owed}")

    # ---- E7 the lord away when he returns -----------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0 = total(srv, sid) - owed
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    place_lord(host)                                 # the lord rides into the town
    ok = run_until(errand_over(srv))
    state_o, det = det_of(oid)
    rec = det.get("errand") or {}
    iid = det.get("item_id")
    check("E7 the lord away: the servant is home HOLDING the piece at the castle (not teleported to him)",
          r.get("ok") and ok and rec.get("stage") == "held" and rec.get("held_at") == fort
          and item_owner(iid) == srv, f"{rec} {item_owner(iid) if iid else ''}")
    def held_for(i):
        r = one("MATCH (i:ItemNode {id: $i}) RETURN i.blob", {"i": i})
        return (json.loads(r[0] or "{}") if r else {}).get("held_for")
    check("E7 the held item is stamped held_for the lord (other blob keys kept)",
          held_for(iid) == pid and (json.loads(one("MATCH (i:ItemNode {id: $i}) RETURN i.blob",
                                                   {"i": iid})[0]).get("kind") == "book"))
    ej.on_tick(conn)
    set_abs(state["abs"] + 30)
    ej.flush_holds(conn)
    check("E7 still held while the lord is elsewhere", item_owner(iid) == srv)
    place_lord(fort)
    n = ej.flush_holds(conn)
    state_o, det = det_of(oid)
    check("E7 after the hand-over the item no longer carries held_for", held_for(iid) is None)
    check("E7 the lord back at the castle: the piece passes to him, coin conserved",
          n == 1 and item_owner(iid) == pid and (det.get("errand") or {}).get("stage") == "delivered"
          and total(srv, sid) == t0, f"{n} {item_owner(iid)} {det.get('errand')}")

    # ---- E8 a shut shop is a wait -------------------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0 = total(srv, sid) - owed
    shut = {"on": True}
    real_shut = te._holy_shut
    te._holy_shut = lambda c, ctxt: ("The shutters are up at the Inkhorn: the house keeps its holy day."
                                     if shut["on"] and ctxt and ctxt.get("structure_id") == sid else None)
    try:
        r = ej.order_errand_accepted(conn, pid, srv, oid)
        waits = []

        def e8_open():
            j = jrow(srv)
            if j and (j.get("errand") or {}).get("leg") == "wait" and j["errand"].get("waits"):
                waits.append(j["errand"]["waits"])
                shut["on"] = False
            return j is None
        ok = run_until(e8_open)
    finally:
        te._holy_shut = real_shut
    state_o, det = det_of(oid)
    check("E8 a shut shop (holy day) is a WAIT, not a lapse: he waited, then collected and delivered",
          r.get("ok") and ok and waits and state_o == "collected"
          and item_owner(det.get("item_id")) == pid and total(srv, sid) == t0, f"{waits} {state_o}")

    # ---- E9 the lord collects it himself meanwhile --------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0 = total(srv, sid) - owed
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    mine = cm.collect(conn, pid, sid, oid)
    ok = run_until(errand_over(srv))
    items_of_order = rows("MATCH (c:Character)-[:OWNS_ITEM]->(i:ItemNode) WHERE i.id = $i RETURN c.id",
                          {"i": mine.get("item_id") or ""})
    check("E9 the lord took it himself: the servant finds it gone and brings the coin home, no second piece",
          r.get("ok") and mine.get("ok") and ok and gold(srv) == 0 and len(items_of_order) == 1
          and items_of_order[0][0] == pid and total(srv, sid) == t0,

          f"{mine} lord {gold(pid)} total {total(srv, sid)} vs {t0}")

    # ---- E10 refusals move nothing -------------------------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    snap = (gold(pid), gold(srv), till(sid), len(tick_engine._load_journeys()))
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 1", {"c": pid})
    short = ej.order_errand_accepted(conn, pid, srv, oid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g", {"c": pid, "g": snap[0]})
    knight = make_servant("Household Knight")
    kref = ej.order_errand_accepted(conn, pid, knight, oid)
    nol = ej.order_errand_accepted(conn, pid, srv, "comm_no_such")
    other = ej.order_errand_accepted(conn, "somebody_else", srv, oid)
    check("E10 a short purse, a household knight, an unknown and another lord's order are all refused",
          not short["ok"] and "purse" in short["reason"] and not kref["ok"] and not nol["ok"]
          and not other["ok"], f"{short} {kref} {nol} {other}")
    check("E10 knights are not in the eligible list; the refusals moved nothing",
          knight not in {s["cid"] for s in ej.eligible_servants(conn, pid, fort)}
          and (gold(pid), gold(srv), till(sid), len(tick_engine._load_journeys())) == snap)
    ok1 = ej.order_errand_accepted(conn, pid, srv, oid)
    o2 = order_book(sid, "book_boethius")
    again = ej.order_errand_accepted(conn, pid, srv, o2["order_id"])
    check("E10 a servant already away cannot be sent again",
          ok1["ok"] and not again["ok"], str(again))

    # ---- E11 Span: huge strides still complete it -----------------------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    sid, mcid = make_shop()
    srv = make_servant()
    o = order_book(sid)
    oid = o["order_id"]
    set_abs(o["due_day"] * 1440 + 600)
    owed = o["balance"]
    t0 = total(srv, sid) - owed
    r = ej.order_errand_accepted(conn, pid, srv, oid)
    n_strides = 0
    for _ in range(30):
        if jrow(srv) is None:
            break
        calm()
        set_abs(state["abs"] + 1440)
        tick_engine._advance_journeys(1440, [])
        n_strides += 1
    state_o, det = det_of(oid)
    check("E11 Span (day-long strides) completes the errand and conserves coin",
          r.get("ok") and jrow(srv) is None and state_o == "collected"
          and item_owner(det.get("item_id")) == pid and total(srv, sid) == t0,
          f"{n_strides} {state_o} {total(srv, sid)} {t0}")

    # ---- E13 no road the travel code will plan: a timed hour, never instant ------------------------------
    from db import noble_travel as _nt
    real_build = _nt._build_trip
    _nt._build_trip = lambda *a, **k: None
    try:
        set_abs(state["abs"] // 1440 * 1440 + 600)
        sid, mcid = make_shop()
        srv = make_servant()
        o = order_book(sid)
        oid = o["order_id"]
        set_abs(o["due_day"] * 1440 + 600)
        owed = o["balance"]
        t0 = total(srv, sid) - owed
        r = ej.order_errand_accepted(conn, pid, srv, oid)
        row = jrow(srv)
        check("E13 a road the travel code does not plan is a one-leg 60-minute row, not instant",
              r.get("ok") and row is not None and row["minutes_total"] == 60 and row["to"] == host
              and len(row["itinerary"]) == 1, str(row)[:200])
        ok = run_until(errand_over(srv), hours=24 * 3)
        state_o, det = det_of(oid)
        check("E13 and it completes: collected, delivered, coin conserved",
              ok and state_o == "collected" and item_owner(det.get("item_id")) == pid
              and total(srv, sid) == t0, f"{ok} {state_o}")
    finally:
        _nt._build_trip = real_build

    # ---- E14 a REAL multi-day road (the far settlement), road events NOT calmed -------------------------
    far = sett[0][1]
    near_host = host
    if far != near_host:
        host = far
        try:
            set_abs(state["abs"] // 1440 * 1440 + 600)
            sid, mcid = make_shop()
            srv = make_servant()
            o = order_book(sid)
            oid = o["order_id"]
            set_abs(o["due_day"] * 1440 + 600)
            owed = o["balance"]
            world0 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
            r = ej.order_errand_accepted(conn, pid, srv, oid)
            row = jrow(srv)
            check("E14 a real road: several legs, the destination is the shop's settlement, not the shop",
                  r.get("ok") and row is not None and row["to"] == far and row["minutes_total"] > 60
                  and len(row["itinerary"]) > 1, str(row)[:200])
            ok = run_until(errand_over(srv), hours=24 * 120, stride=360, quiet=False)
            state_o, det = det_of(oid)
            world1 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
            lost = world0 - world1
            delivered = state_o == "collected" and item_owner(det.get("item_id")) == pid
            check("E14 the errand ends honestly whatever the road does (delivered; robbed; killed) and the "
                  "errand coin leaves the purses exactly once (to the till or to the robber, never inherited)",
                  ok and lost == owed and (delivered or det.get("errand", {}).get("stage") == "lost"
                                           or state_o in ("ordered", "ready")),
                  f"{ok} {state_o} lost={lost} owed={owed} {det.get('errand')}")
        finally:
            host = near_host

    # ---- E12 the maker's name is masked in the commission menu until known ----------------------------
    sid, mcid = make_shop()
    ctxt = te.shop_of(conn, sid, lord_cid=pid)
    conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
                 {"a": pid, "b": mcid})
    unknown = (cm.menu(conn, pid, ctxt) or {}).get("maker") or {}
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME]->(b)",
                 {"a": pid, "b": mcid})
    known = (cm.menu(conn, pid, ctxt) or {}).get("maker") or {}
    check("E12 the maker's name shows only once the lord knows it (before: his trade)",
          unknown.get("name") == "the scribe" and known.get("name", "").startswith("Brother Osric"),
          f"{unknown} {known}")

    def make_kin_of(parent_cid):
        counters["n"] += 1
        kcid = f"probe_se_kin{counters['n']}"
        insert_placeholder_char(conn, kcid, f"Wat{counters['n']}", datetime.date(1062, 6, 1), "Male",
                                is_noble=False, roles=["Resident"], dynasty="")
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.gold = 0", {"c": kcid})
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": kcid, "n": host})
        conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent_cid, "k": kcid})
        return kcid

    # ---- E15 month boundary crossed while holding errand coin (Fix 1) -------------------------------
    import world_clock
    from db import finance_engine, heir, soul_spend, subsidy
    finance_engine.configure(conn)
    place_lord(fort)
    cur_d = datetime.date.fromordinal(state["abs"] // 1440)
    next_m = datetime.date(cur_d.year + (1 if cur_d.month == 12 else 0),
                           1 if cur_d.month == 12 else cur_d.month + 1, 1)
    prev_d = next_m - datetime.timedelta(days=1)
    set_abs(prev_d.toordinal() * 1440 + 600)
    fin_st = finance_engine._load_state(conn)
    fin_st["day"] = prev_d.toordinal()
    fin_st.pop("soul_spend_month", None)
    finance_engine._save_state_real(conn, fin_st)

    sid15, mcid15 = make_shop()
    # 1) A castle-held servant holding unspent coin (`stage == 'held'`) across the 1st of the month.
    srv_held15 = make_servant()
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.home_id = $h",
                 {"c": srv_held15, "h": host})
    oh15 = order_book(sid15, "book_gospels")
    oid_h15 = oh15["order_id"]
    owed_h15 = oh15["balance"]
    shut15 = {"on": True}
    real_shut15 = te._holy_shut
    te._holy_shut = lambda c, ctxt: ("Shut for holy day."
                                     if shut15["on"] and ctxt and ctxt.get("structure_id") == sid15 else None)
    try:
        rh15 = ej.order_errand_accepted(conn, pid, srv_held15, oid_h15)
        place_lord(host)
        ok_h15 = run_until(errand_over(srv_held15), hours=24 * 25)
    finally:
        te._holy_shut = real_shut15
    # Reset clock to prev_d right before the month turn so srv_road15 crosses next_m with srv_held15.
    set_abs(prev_d.toordinal() * 1440 + 600)
    place_lord(fort)
    # 2) A road/waiting servant carrying `owed15` coin across the 1st of the month.
    sid15b, _ = make_shop()
    srv_road15 = make_servant()
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.home_id = $h",
                 {"c": srv_road15, "h": host})
    or15 = order_book(sid15b, "book_gospels")
    oid15 = or15["order_id"]
    owed15 = or15["balance"]
    # Move lord back to `host` before dispatch? Dispatch works wherever the servant stands (`fort`), and
    # keeping lord at `host` during the month turn keeps srv_held15 in `stage == 'held'`.
    place_lord(host)
    rr15 = ej.order_errand_accepted(conn, pid, srv_road15, oid15)
    # 3) A control servant at the exact same home with his OWN coin (no errand), proving both passes bite.
    ctrl15 = make_servant()
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.home_id = $h",
                 {"c": ctrl15, "h": host})
    ctrl_stake = max(500, owed15)
    purse.transfer(conn, ("char", pid), ("char", ctrl15), ctrl_stake, "probe control stake")

    esc15 = ej.escrowed_coin(conn)
    sp_book15 = {s["cid"] for s in soul_spend.read_book(
        conn, finance_engine._load_state(conn), next_m, {}, set(), set())["souls"]}
    lev_ids15 = {r_[0] for r_ in subsidy._soul_levies(conn, next_m.toordinal(), None)}
    check("E15 escrowed_coin covers both road and castle-held servants; soul_spend & subsidy skip them "
          "(control servant with own coin IS included in both)",
          rh15.get("ok") and ok_h15 and rr15.get("ok")
          and esc15.get(srv_road15) == owed15 and esc15.get(srv_held15) == owed_h15
          and ctrl15 in sp_book15 and ctrl15 in lev_ids15
          and srv_road15 not in sp_book15 and srv_held15 not in sp_book15
          and srv_road15 not in lev_ids15 and srv_held15 not in lev_ids15,
          f"esc={esc15} in_sp={(ctrl15 in sp_book15, srv_road15 in sp_book15, srv_held15 in sp_book15)} "
          f"in_lev={(ctrl15 in lev_ids15, srv_road15 in lev_ids15, srv_held15 in lev_ids15)}")

    set_abs(next_m.toordinal() * 1440 + 600)
    finance_engine.daily_pass(conn, next_m.toordinal(), [])
    check("E15 crossing the 1st of the month leaves the lord's errand coin untouched while control spent",
          gold(srv_road15) == owed15 and gold(srv_held15) == owed_h15 and gold(ctrl15) < ctrl_stake,
          f"road={gold(srv_road15)}/{owed15} held={gold(srv_held15)}/{owed_h15} ctrl={gold(ctrl15)}/{ctrl_stake}")

    purse.transfer(conn, ("char", ctrl15), ("char", pid), gold(ctrl15), "probe control return", partial=True)
    g_pid_post15 = gold(pid)
    place_lord(fort)
    nf15 = ej.flush_holds(conn, pid)
    ok_r15 = run_until(errand_over(srv_road15))
    st_r15, det_r15 = det_of(oid15)
    check("E15 after the month turn: held coin handed back and road errand still pays in full & delivers, "
          "coin conserved",
          nf15 >= 1 and ok_r15 and st_r15 == "collected"
          and item_owner(det_r15.get("item_id")) == pid
          and gold(srv_road15) == 0 and gold(srv_held15) == 0
          and gold(pid) == g_pid_post15 + owed_h15,
          f"nf={nf15} st={st_r15} pid={gold(pid)} want={g_pid_post15 + owed_h15}")

    # ---- E16 servant dies at the castle while holding (Fix 2a) --------------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    sid16, mcid16 = make_shop()
    srv16a = make_servant()
    cust16 = make_servant("Butler")
    kin16a = make_kin_of(srv16a)
    # srv16a collects o16a_item while lord is away, AND holds unspent coin from o16a_coin (lord took it).
    o16a_item = order_book(sid16, "book_grammar")
    o16a_coin = order_book(sid16, "book_herbal")
    set_abs(max(o16a_item["due_day"], o16a_coin["due_day"]) * 1440 + 600)
    owed16_item = o16a_item["balance"]
    owed16_coin = o16a_coin["balance"]
    r16_1 = ej.order_errand_accepted(conn, pid, srv16a, o16a_item["order_id"])
    place_lord(host)
    run_until(errand_over(srv16a))
    r16_2 = ej.order_errand_accepted(conn, pid, srv16a, o16a_coin["order_id"])
    cm.collect(conn, pid, sid16, o16a_coin["order_id"])
    run_until(errand_over(srv16a))
    iid16a = det_of(o16a_item["order_id"])[1].get("item_id")
    world16a_0 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    g_lord16a_0 = gold(pid)
    # (a) Servant dies at castle while lord is AWAY: custodian takes over; kin gets 0 coin & 0 items.
    death_engine.kill(conn, srv16a, "illness", at_minute=state["abs"])
    rec16_item = det_of(o16a_item["order_id"])[1].get("errand") or {}
    rec16_coin = det_of(o16a_coin["order_id"])[1].get("errand") or {}
    check("E16a servant dies at castle while lord away: kin gets neither coin nor item; another household "
          "soul keeps the hold",
          r16_1.get("ok") and r16_2.get("ok") and gold(kin16a) == 0
          and item_owner(iid16a) != kin16a and item_owner(iid16a) not in (None, srv16a)
          and rec16_item.get("stage") == "held" and rec16_item.get("servant") != srv16a
          and rec16_coin.get("stage") == "held" and rec16_coin.get("coin") == owed16_coin
          and held_for(iid16a) == pid,
          f"kin_gold={gold(kin16a)} owner={item_owner(iid16a)} {rec16_item} {rec16_coin}")
    place_lord(fort)
    nf16a = ej.flush_holds(conn, pid)
    world16a_1 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    check("E16a when the lord returns, the re-housed piece and coin pass to him; coin conserved",
          nf16a == 2 and item_owner(iid16a) == pid and held_for(iid16a) is None
          and gold(pid) == g_lord16a_0 + owed16_coin and world16a_1 == world16a_0,
          f"nf={nf16a} owner={item_owner(iid16a)} lord={gold(pid)} vs {g_lord16a_0}+{owed16_coin}")

    # (b) Servant dies at castle while lord is PRESENT (before flush_holds): delivered straight to lord.
    srv16b = make_servant()
    kin16b = make_kin_of(srv16b)
    o16b = order_book(sid16, "book_grammar")
    set_abs(o16b["due_day"] * 1440 + 600)
    ej.order_errand_accepted(conn, pid, srv16b, o16b["order_id"])
    place_lord(host)
    run_until(errand_over(srv16b))
    iid16b = det_of(o16b["order_id"])[1].get("item_id")
    place_lord(fort)
    world16b_0 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    death_engine.kill(conn, srv16b, "illness", at_minute=state["abs"])
    world16b_1 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    check("E16b servant dies at castle while lord present: piece goes straight to lord, kin gets nothing, "
          "coin conserved",
          item_owner(iid16b) == pid and held_for(iid16b) is None and gold(kin16b) == 0
          and (det_of(o16b["order_id"])[1].get("errand") or {}).get("stage") == "delivered"
          and world16b_1 == world16b_0,
          f"owner={item_owner(iid16b)} kin={gold(kin16b)} {det_of(o16b['order_id'])[1].get('errand')}")

    # ---- E17 servant dies on the road by a non-bandit cause (Fix 2b) --------------------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    sid17, mcid17 = make_shop()
    srv17 = make_servant()
    kin17 = make_kin_of(srv17)
    o17 = order_book(sid17, "book_grammar")
    oid17 = o17["order_id"]
    set_abs(o17["due_day"] * 1440 + 600)
    owed17 = o17["balance"]
    world17_0 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    r17 = ej.order_errand_accepted(conn, pid, srv17, oid17)
    death_engine.kill(conn, srv17, "illness", at_minute=state["abs"])
    world17_1 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    st17, det17 = det_of(oid17)
    check("E17 dies on road (outbound, non-bandit): row dissolved, kin gets 0, coin lost to road, "
          "order stands",
          r17.get("ok") and jrow(srv17) is None and gold(kin17) == 0
          and world17_1 == world17_0 - owed17
          and (det17.get("errand") or {}).get("stage") == "lost"
          and st17 in ("ordered", "ready"),
          f"kin={gold(kin17)} w={world17_1}/{world17_0 - owed17} st={st17} {det17.get('errand')}")

    srv17b = make_servant()
    kin17b = make_kin_of(srv17b)
    r17b = ej.order_errand_accepted(conn, pid, srv17b, oid17)
    run_until(lambda: bool(jrow(srv17b)) and (jrow(srv17b).get("errand") or {}).get("leg") == "back")
    iid17b = (jrow(srv17b) or {}).get("errand", {}).get("item_id")
    world17b_0 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    death_engine.kill(conn, srv17b, "illness", at_minute=state["abs"])
    world17b_1 = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
    st17b, det17b = det_of(oid17)
    check("E17 dies on road (inbound with item, non-bandit): item lost to road, never kin's, coin conserved",
          r17b.get("ok") and bool(iid17b) and not item_exists(iid17b) and jrow(srv17b) is None
          and gold(kin17b) == 0 and world17b_1 == world17b_0
          and (det17b.get("errand") or {}).get("stage") == "lost" and st17b == "collected",
          f"iid={iid17b} exists={item_exists(iid17b) if iid17b else None} {det17b.get('errand')}")

    # ---- E18 flush_holds across non-'collected' states: empty-handed & refund (Fix 3) ----------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    sid18a, _ = make_shop()
    srv18a = make_servant()
    o18a = order_book(sid18a, "book_grammar")
    oid18a = o18a["order_id"]
    set_abs(o18a["due_day"] * 1440 + 600)
    owed18a = o18a["balance"]
    t0_18a = total(srv18a, sid18a)
    shut18 = {"on": True}
    real_shut18 = te._holy_shut
    te._holy_shut = lambda c, ctxt: ("Shut."
                                     if shut18["on"] and ctxt and ctxt.get("structure_id") == sid18a else None)
    try:
        r18a = ej.order_errand_accepted(conn, pid, srv18a, oid18a)
        place_lord(host)
        ok18a = run_until(errand_over(srv18a), hours=24 * 25)
    finally:
        te._holy_shut = real_shut18
    st18a, det18a = det_of(oid18a)
    check("E18a home empty-handed while lord away (order state != 'collected'): unspent coin held at castle",
          r18a.get("ok") and ok18a and st18a in ("ordered", "ready")
          and (det18a.get("errand") or {}).get("stage") == "held"
          and gold(srv18a) == owed18a,
          f"st={st18a} srv={gold(srv18a)}/{owed18a} {det18a.get('errand')}")
    place_lord(fort)
    nf18a = ej.flush_holds(conn, pid)
    check("E18a flush_holds hands back the unspent coin when lord returns; coin conserved",
          nf18a == 1 and gold(srv18a) == 0 and total(srv18a, sid18a) == t0_18a
          and (det_of(oid18a)[1].get("errand") or {}).get("stage") == "delivered",
          f"nf={nf18a} srv={gold(srv18a)} total={total(srv18a, sid18a)}/{t0_18a}")

    sid18b, mcid18b = make_shop()
    srv18b = make_servant()
    o18b = order_book(sid18b, "book_boethius")
    oid18b = o18b["order_id"]
    paid18b, owed18b = o18b["paid"], o18b["balance"]
    t0_18b = total(srv18b, sid18b)
    g_lord18b = gold(pid)
    r18b = ej.order_errand_accepted(conn, pid, srv18b, oid18b)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": mcid18b})
    place_lord(host)
    ok18b = run_until(errand_over(srv18b))
    st18b, det18b = det_of(oid18b)
    place_lord(fort)
    nf18b = ej.flush_holds(conn, pid)
    check("E18b dead-maker refund (state 'lapsed') held while lord away is handed over on return; "
          "coin conserved",
          r18b.get("ok") and ok18b and st18b == "lapsed"
          and (det18b.get("errand") or {}).get("stage") == "held"
          and nf18b == 1 and gold(srv18b) == 0
          and gold(pid) == g_lord18b + paid18b and total(srv18b, sid18b) == t0_18b + paid18b,
          f"st={st18b} nf={nf18b} lord={gold(pid)}/{g_lord18b + paid18b}")

    # ---- E19 two dead-maker orders at one shop: only the errand's order refunded (Fix 5) -------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    sid19, mcid19 = make_shop()
    srv19 = make_servant()
    o19_1 = order_book(sid19, "book_grammar")
    o19_2 = order_book(sid19, "book_boethius")
    paid19_1, paid19_2 = o19_1["paid"], o19_2["paid"]
    till19_0 = till(sid19)
    g_lord19_0 = gold(pid)
    t0_19 = total(srv19, sid19)
    r19 = ej.order_errand_accepted(conn, pid, srv19, o19_1["order_id"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": mcid19})
    ok19 = run_until(errand_over(srv19))
    st19_1, _ = det_of(o19_1["order_id"])
    st19_2, _ = det_of(o19_2["order_id"])
    check("E19 two dead-maker orders at one shop: servant's errand lapses & refunds ONLY its own order; "
          "the second order and its deposit stay in the till",
          r19.get("ok") and ok19 and st19_1 == "lapsed" and st19_2 == "ordered"
          and gold(srv19) == 0 and gold(pid) == g_lord19_0 + paid19_1
          and till(sid19) == till19_0 - paid19_1 and total(srv19, sid19) == t0_19 + paid19_1,
          f"st1={st19_1} st2={st19_2} lord={gold(pid)}/{g_lord19_0 + paid19_1} "
          f"till={till(sid19)}/{till19_0 - paid19_1}")
    cm.settle(conn, te.shop_of(conn, sid19, lord_cid=pid), pid)
    st19_2_stalled = det_of(o19_2["order_id"])[0]
    can19_2 = cm.cancel_stalled(conn, o19_2["order_id"], pid)
    check("E19 by=None at the counter stalls the remaining dead-maker order until cancel_stalled refunds it; coin conserved",
          st19_2_stalled == "ordered" and can19_2.get("ok")
          and det_of(o19_2["order_id"])[0] == "lapsed"
          and gold(pid) == g_lord19_0 + paid19_1 + paid19_2
          and till(sid19) == till19_0 - paid19_1 - paid19_2,
          f"pre={st19_2_stalled} can={can19_2} lord={gold(pid)} till={till(sid19)}")

    # ---- E20 clock jump / advance across errand + process memo reset (Fix 6, Fix 7, Fix 8) -----------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    sid20, _ = make_shop()
    srv20 = make_servant()
    o20 = order_book(sid20, "book_boethius")
    oid20 = o20["order_id"]
    owed20 = o20["balance"]
    t0_20 = total(srv20, sid20) - owed20
    real_roll20 = tev.rolled_event
    tev.rolled_event = lambda *a, **k: None
    try:
        r20 = ej.order_errand_accepted(conn, pid, srv20, oid20)
        away_anchor20 = ej._anchor_of(conn, srv20)
        away_live20 = srv20 in tick_engine._get_locations()
        wait_d20 = datetime.date.fromordinal(o20["due_day"] - 1)
        world_clock.jump_to(conn, wait_d20, 720, reason="sleep", day_passes=False)
        j_wait20 = jrow(srv20)
        waiting_ok20 = ej.is_waiting_leg(j_wait20) and ej._anchor_of(conn, srv20) is None
        done_d20 = datetime.date.fromordinal(o20["due_day"] + 3)
        world_clock.jump_to(conn, done_d20, 720, reason="sleep", day_passes=False)
        state["abs"] = done_d20.toordinal() * 1440 + 720
    finally:
        tev.rolled_event = real_roll20
    st20, det20 = det_of(oid20)
    check("E20 world_clock.jump_to steps out -> town wait -> collect -> back -> deliver, severing presence "
          "while away and restoring on return; coin conserved",
          r20.get("ok") and away_anchor20 is None and not away_live20 and waiting_ok20
          and jrow(srv20) is None and st20 == "collected"
          and item_owner(det20.get("item_id")) == pid
          and ej._fort_of_char(conn, srv20) == fort and srv20 in tick_engine._get_locations()
          and gold(srv20) == 0 and total(srv20, sid20) == t0_20,
          f"away={away_anchor20} wait={waiting_ok20} st={st20} total={total(srv20, sid20)}/{t0_20}")

    real_build20 = _nt._build_trip
    real_roll20b = tev.rolled_event
    _nt._build_trip = lambda *a, **k: None
    tev.rolled_event = lambda *a, **k: None
    try:
        place_lord(fort)
        sid20b, _ = make_shop()
        srv20b = make_servant()
        o20b = order_book(sid20b, "book_grammar")
        oid20b = o20b["order_id"]
        set_abs(o20b["due_day"] * 1440 + 600)
        owed20b = o20b["balance"]
        t0_20b = total(srv20b, sid20b) - owed20b
        r20b = ej.order_errand_accepted(conn, pid, srv20b, oid20b)
        # 300m covers 60m out + 60m back + NOON_REST_MIN (120m) in a single world_clock.advance call.
        world_clock.advance(conn, 300, reason="walk", run_day_passes=False)
        state["abs"] += 300
    finally:
        _nt._build_trip = real_build20
        tev.rolled_event = real_roll20b
    st20b, det20b = det_of(oid20b)
    check("E20 world_clock.advance steps the errand across both legs and delivers; coin conserved",
          r20b.get("ok") and jrow(srv20b) is None and st20b == "collected"
          and (det20b.get("errand") or {}).get("stage") == "delivered"
          and item_owner(det20b.get("item_id")) == pid and total(srv20b, sid20b) == t0_20b,
          f"st={st20b} stage={(det20b.get('errand') or {}).get('stage')} j={jrow(srv20b)} "
          f"total={total(srv20b, sid20b)}/{t0_20b}")

    sid20c, _ = make_shop()
    srv20c = make_servant()
    o20c = order_book(sid20c, "book_grammar")
    oid20c = o20c["order_id"]
    set_abs(o20c["due_day"] * 1440 + 600)
    owed20c = o20c["balance"]
    t0_20c = total(srv20c, sid20c) - owed20c
    ej.order_errand_accepted(conn, pid, srv20c, oid20c)
    place_lord(host)
    run_until(errand_over(srv20c))
    iid20c = det_of(oid20c)[1].get("item_id")
    place_lord(fort)
    ej._holds_possible = False
    ej._memo_conn_id = id(conn)
    ej.on_tick._last = state["abs"] // 10
    stale_n20 = ej.on_tick(conn)
    tick_engine.configure(conn, None, tick_engine._get_locations)
    fresh_n20 = ej.on_tick(conn)
    check("E20 tick_engine.configure resets _holds_possible and on_tick._last so a held order flushes on reload",
          stale_n20 == 0 and fresh_n20 == 1 and item_owner(iid20c) == pid
          and held_for(iid20c) is None and total(srv20c, sid20c) == t0_20c,
          f"stale={stale_n20} fresh={fresh_n20} owner={item_owner(iid20c)}")

    # ---- E21 lord dies / is succeeded mid-errand and while an item is held (Fix 4) -------------------
    set_abs(state["abs"] // 1440 * 1440 + 600)
    place_lord(fort)
    if not heir.candidates(conn, pid):
        p_dyn = (one("MATCH (c:Character {id: $p}) RETURN coalesce(c.dynasty, '')", {"p": pid}) or [""])[0]
        son_id = "probe_se_heir1"
        insert_placeholder_char(conn, son_id, "Lord Hal", datetime.date(1048, 1, 1), "Male",
                                is_noble=True, roles=["Resident", "Heir"], dynasty=str(p_dyn or ""))
        conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false, c.gold = 0", {"c": son_id})
        conn.execute("MATCH (c:Character {id: $c}), (n:LocationNode {id: $n}) "
                     "CREATE (c)-[:LOCATED_IN]->(n)", {"c": son_id, "n": fort})
        conn.execute("MATCH (p:Character {id: $p}), (h:Character {id: $h}) "
                     "CREATE (p)-[:IS_PARENT_OF]->(h)", {"p": pid, "h": son_id})

    sid21, _ = make_shop()
    srv21_held = make_servant()
    srv21_road = make_servant()
    o21_held = order_book(sid21, "book_grammar")
    o21_road = order_book(sid21, "book_boethius")
    o21_open = order_book(sid21, "book_herbal")
    set_abs(max(o21_held["due_day"], o21_road["due_day"]) * 1440 + 600)
    ej.order_errand_accepted(conn, pid, srv21_held, o21_held["order_id"])
    place_lord(host)
    run_until(errand_over(srv21_held))
    iid21_held = det_of(o21_held["order_id"])[1].get("item_id")
    r21_road = ej.order_errand_accepted(conn, pid, srv21_road, o21_road["order_id"])

    def all_coin21():
        cg = int(one("MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0])
        tg = int((one("MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))") or [0])[0])
        return cg + tg + till(sid21)

    coin21_0 = all_coin21()
    dres21 = death_engine.kill(conn, pid, "illness", at_minute=state["abs"])
    new_pid21 = (dres21 or {}).get("new_player_cid")
    subj_held21 = (one("MATCH (e:EventNode {id: $i}) RETURN e.subject_id",
                       {"i": o21_held["order_id"]}) or [""])[0]
    subj_road21 = (one("MATCH (e:EventNode {id: $i}) RETURN e.subject_id",
                       {"i": o21_road["order_id"]}) or [""])[0]
    subj_open21 = (one("MATCH (e:EventNode {id: $i}) RETURN e.subject_id",
                       {"i": o21_open["order_id"]}) or [""])[0]
    check("E21 lord dies mid-errand & while item held: active errand, held_for, and commissions re-key to heir",
          r21_road.get("ok") and bool(new_pid21) and new_pid21 != pid and ej._alive(conn, new_pid21)
          and (jrow(srv21_road) or {}).get("errand", {}).get("owner") == new_pid21
          and held_for(iid21_held) == new_pid21
          and subj_held21 == new_pid21 and subj_road21 == new_pid21 and subj_open21 == new_pid21,
          f"new={new_pid21} j={jrow(srv21_road)} hf={held_for(iid21_held)} "
          f"subjs={(subj_held21, subj_road21, subj_open21)}")

    if new_pid21:
        tick_engine._save_journeys([
            x for x in tick_engine._load_journeys()
            if x.get("char_id") != new_pid21
            and new_pid21 not in ((x.get("party") or {}).get("companions") or [])
        ])
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                     {"c": new_pid21})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"c": new_pid21, "l": fort})
        nf21 = ej.flush_holds(conn, new_pid21)
        ok21 = run_until(errand_over(srv21_road))
        iid21_road = det_of(o21_road["order_id"])[1].get("item_id")
        coin21_1 = all_coin21()
        check("E21 heir at the castle receives both the held piece and the mid-errand piece; nothing stranded, "
              "coin conserved",
              nf21 >= 1 and ok21
              and item_owner(iid21_held) == new_pid21 and held_for(iid21_held) is None
              and item_owner(iid21_road) == new_pid21 and held_for(iid21_road) is None
              and gold(srv21_held) == 0 and gold(srv21_road) == 0
              and coin21_1 == coin21_0,
              f"nf={nf21} ok={ok21} held_own={item_owner(iid21_held)} road_own={item_owner(iid21_road)} "
              f"coin={coin21_1}/{coin21_0}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
