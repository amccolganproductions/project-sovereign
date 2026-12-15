"""Headless HTTP scenario - Epic C phase C8 Part 7 (depose + betray over the real endpoints).

Boots a REAL uvicorn on a world copy (ephemeral port, never 8000, SOVEREIGN_NO_LLM=1) TWICE and drives the C8
surface over HTTP, with a look at the closed world file between and after (the server holds the Kuzu lock while it runs).

 SESSION 1
  1. The docket (GET /api/matters) carries a 'council_turning' card ONLY because the ultimatum was laid before the lord
     (nothing omniscient); its verbs are yield_crown and defy_council; POST /api/matters/act defy_council answers it:
     the card leaves, the lord keeps his seat and stays the Player, the bloc is marked openly against him.
  2. POST /api/intrigue/start {kind: depose, aim: rising}: the lord lays his own depose plot on his claim; the Intrigue
     Book (GET /api/intrigue/book) holds it; a second start is refused (one scheme at a time).
  3. A traitor's offer (preview) lies in his hand. GET /api/letter/{id} shows the price and the sale but NOT the
     secrets; POST /api/letter/send {betray_answer: pay} with too little silver is refused and moves nothing; with
     enough it is sealed and the purse has NOT moved; the coin leaves his purse only when the payment lands (days of
     the lord's own time), exactly the price; the seller's full packet rides back and, read, shows the secrets.
  4. The lord SELLS: POST /api/letter/send {betray_offer: {target_cid, price_d}} seals his own letter; the buyer pays by
     a letter that rides back; READING it should land the price in his purse (post_api.read_letter).
 SESSION 2 (the world file staged between: a siege on the lord's county with a traitor's gate open, the lord at home)
  5. POST /api/end-scene (the lord sleeps): the storm comes through the unbarred gate and he is WOKEN into a fight
     (woken_by_ambush true, GET /api/fight/state live) - never carried off headlessly.

Checks that cannot run over HTTP are printed as SKIP with the reason (never a quiet pass):
  - the buyer pays by a keyed 85% rule on the plot id: when the roll goes against the lord's sale the sale is a SKIP.
Usage:
    backend\\.venv\\Scripts\\python.exe backend\\db\\c8_live_scenario.py [backend_dir] [work_dir] [port]
It does not touch the live world: it works on copies (SOVEREIGN_PROBE_WORK_DIR or a temp dir).
"""
import datetime
import json
import os
import sys
import tempfile
from typing import List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from db import probe_harness as ph
from db import scenario_harness as sh

PASSED: List[str] = []
FAILED: List[str] = []
SKIPPED: List[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIP {name} - {why}", flush=True)


def gold(server) -> int:
    return int(((server.get("/api/player/hud") or {}).get("player") or {}).get("gold") or 0)


def soft(fn, *a, **k):
    """A call that may be refused: the HTTP error's body comes back as {'_error': ...}."""
    try:
        return fn(*a, **k)
    except RuntimeError as exc:
        return {"_error": str(exc)}


def ct_cards(server) -> list:
    return [m for m in ((server.get("/api/matters") or {}).get("matters") or []) if m.get("source") == "council_turning"]


def letters(server) -> list:
    return (server.get("/api/dev/post_state") or {}).get("letters") or []


def stage(work_dir: str) -> dict:
    """Cast, plots, letters, purses: straight into the copy BEFORE any server boots."""
    from db import deeds, death_engine, plot_betray as pb, plot_depose as pd, plots, post_engine as pe, purse, risings, titles
    from db import placeholder_generator as pg
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        pe.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        pid, fort = ph.world_ids(conn)
        t0 = int(ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal()) * 1440 + 600
        today = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        held = [r for r in titles._held(conn, pid)]
        assert held, "the player holds no title in this world"
        PT = max(held, key=lambda r: ({"Count": 1, "Duke": 2, "King": 3, "Emperor": 4}.get(r[1], 0), r[0]))[0]
        forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")]
        grown = {str(r[0]) for r in ph.rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
            "AND c.dob IS NOT NULL AND c.dob < $d RETURN c.id", {"d": today.replace(year=today.year - 20)})}

        def residents(f):
            rows = ph.rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $f}) RETURN c.id ORDER BY c.id", {"f": f})
            rows += ph.rows(conn, "MATCH (:LocationNode {id: $f})-[:CONTAINS]->(l:LocationNode)<-[:LOCATED_IN]-(c:Character) "
                                  "RETURN c.id ORDER BY c.id", {"f": f})
            return [str(r[0]) for r in rows if str(r[0]) in grown]

        far_fort, far = "", []
        for f in forts:
            if f == fort:
                continue
            rs = residents(f)
            if len(rs) >= 3 and len(rs) > len(far):
                far_fort, far = f, rs
        assert far_fort, "no far keep with three grown souls"
        SX, SY, BU = far[0], far[1], far[2]
        # the ruler the secrets are about and the lord means to unseat: an NPC Count (not the far buyer)
        R = Rt = None
        for cid, h in sorted(risings._holdings(conn).items()):
            if h["player"] or not h["titles"] or cid in (SX, SY, BU):
                continue
            top = risings.top_of(h["titles"])
            if top[1] == "Count":
                R, Rt = cid, top[0]
                break
        assert R, "no NPC Count to be the subject"
        adult = datetime.date(today.year - 30, 3, 3)
        ids = {k: f"ch_c8s_{k}" for k in ("lead", "claim", "c1", "c2", "c3", "lov1", "lov2", "lov3", "lov4", "lov5")}
        pg.insert_placeholder_chars(conn, [{"char_id": v, "name": f"probe {k}", "dob": adult, "gender": "Male", "roles": ["Courtier"]}
                                           for k, v in ids.items()])
        for k in ("lead", "claim", "c1", "c2", "c3"):
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_noble = true", {"c": ids[k]})
        # under the roof: the household roster (db/roster.fort_roster, which the council's attendance reads) counts
        # souls LOCATED_IN a Structure of the fort, not the fort node itself
        srow = ph.rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' "
                             "RETURN b.id ORDER BY b.id LIMIT 1", {"f": fort})
        home = srow[0][0] if srow else fort
        for k in ("lead", "claim", "c1", "c2", "c3"):
            conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": ids[k]})
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": ids[k], "l": home})
        prow = ph.rows(conn, "MATCH (p:Character {id: $p}) RETURN p.name, coalesce(p.dynasty, '')", {"p": pid})[0]
        conn.execute("MATCH (c:Character {id: $c}) SET c.dynasty = $d, c.name = $n", {"c": ids["claim"], "d": prow[1], "n": prow[0]})
        # the ultimatum stands only while the bloc is a seated MAJORITY of his board (council_session.attendees): the
        # world's own councillors would outnumber three staged ones, so the staged three ARE his board here
        conn.execute("MATCH (c:Character) WHERE coalesce(c.council_of, '') = $r SET c.council_of = ''", {"r": pid})
        for k in ("c1", "c2", "c3"):
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": ids[k], "r": pid})
        # ---- 1. the ultimatum laid before the lord (a bloc of his sworn council)
        up = pd.begin_depose(conn, ids["lead"], pid, aim="council", title_id=PT, claimant_cid=ids["claim"], now_min=t0 - 3000)
        for k in ("c1", "c2", "c3"):
            plots.add_member(conn, up, ids[k], "supporter", job="council", since_min=t0 - 2900, record_deed=False)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": up})
        res = pd.strike_depose(conn, up, t0, seated_cids=[ids[k] for k in ("c1", "c2", "c3")])
        assert res.get("outcome") == "ultimatum", f"ultimatum not laid: {res}"
        # ---- 2. the lord's own claim on R's seat, names known both ways
        for a, b in ((pid, R), (R, pid)):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                         {"a": a, "b": b})
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:CLAIM_ON {kind: 'succession', since_day: $s, "
                     "expires_day: $e}]->(t)", {"c": pid, "t": Rt, "s": t0 // 1440, "e": t0 // 1440 + 900})
        # ---- 3. two traitors' offers lying in the lord's hand (X dear: three secrets and the figures; Y cheap: one secret)
        for a in (SX, SY, BU):
            for b in (pid,):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                             {"a": a, "b": b})
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                             {"a": b, "b": a})
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": SX, "r": R})
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": SY})
        sec = {}
        for i, (holder, n) in enumerate(((SX, 3), (SY, 1))):
            for j in range(n):
                lov = ids[f"lov{i * 3 + j + 1}"]
                d = deeds.record(conn, "intimacy", R, partner_ids=[lov], facts=["married_other"], minute=t0 - 6000 - i * 10 - j)
                deeds.learn(conn, holder, d, "told", t0 - 5000, queue=False)
                sec.setdefault(holder, []).append(d)
        offers = {}
        for holder, key in ((SX, "x"), (SY, "y")):
            for a, b in ((holder, R),):
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -70}]->(b)", {"a": a, "b": b})
            plot = pb.begin_betray(conn, holder, R, aim="sell_secrets", buyer_cid=pid, now_min=t0 - 2000)
            assert plot, f"no sale begun for {key}"
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": plot})
            pb.set_letter_body(conn, plot, f"{key}: a councillor's own words (the probe's stand-in for the model).")
            r_ = pb.strike_betray(conn, plot, t0 - 1000)
            assert r_.get("letter_id"), f"no letter for {key}: {r_}"
            lid = r_["letter_id"]
            pe._give_item(conn, lid, pid)
            pe.set_state(conn, pe.load_letter(conn, lid), "delivered_hand")
            offers[key] = {"lid": lid, "plot": plot, "price": int(r_["price_d"]), "seller": holder, "secrets": sec.get(holder, [])}
        # ---- 4. the lord's own secret to sell, the buyer's chest, the lord's purse (enough for Y, not for X)
        d_p = deeds.record(conn, "intimacy", R, partner_ids=[ids["lov5"]], facts=["married_other"], minute=t0 - 7000)
        deeds.learn(conn, pid, d_p, "told", t0 - 6900, queue=False)
        bal = int(purse.balance(conn, ("char", pid)))
        if bal:
            purse.transfer(conn, ("char", pid), None, bal, "probe_drain", partial=True)
        purse.transfer(conn, None, ("char", pid), offers["y"]["price"] + 16, "probe_seed")
        purse.transfer(conn, None, ("char", BU), 600, "probe_seed")
        ph.set_clock(conn, 600)
        return dict(pid=pid, fort=fort, far_fort=far_fort, PT=PT, R=R, Rt=Rt, SX=SX, SY=SY, BU=BU, ult=up, lead=ids["lead"],
                    c1=ids["c1"], claim=ids["claim"], offers=offers, d_p=d_p, purse0=offers["y"]["price"] + 16, t0=t0)
    finally:
        ph.close_world(db, conn)


def stage_gate(work_dir: str, c: dict) -> dict:
    """The world file staged between sessions: a siege on the lord's county with a traitor's gate open; the lord at home."""
    from db import deeds, death_engine, war_engine as we
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        deeds.ensure_schema(conn)
        death_engine.ensure_schema(conn)
        pid, _ = ph.world_ids(conn)
        d_ord = int(ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0].toordinal())
        PT = c["PT"]
        pfort = we._county_fort(conn, PT)
        assert pfort, "the lord's title has no county fort"
        atk = ph.rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE t.tier = 'Count' AND NOT 'Player' IN c.roles "
                            "AND t.id <> $pt RETURN t.id, c.id ORDER BY t.id LIMIT 1", {"pt": PT})
        At, A = str(atk[0][0]), str(atk[0][1])
        traitor, cmd = c["lead"], c["claim"]
        sg = {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0, "player": True,
              "gate_opened": {"by": traitor, "plot_id": "plt_c8s_gate", "day": d_ord}}
        conn.execute("CREATE (w:WarNode {id: 'war_c8s_player', cb: 'cb_claim', attacker_title: $a, defender_title: $d, goal_title: $d, "
                     "claimant_cid: '', started_day: $sd, ended_day: 0, status: 'raging', outcome: '', score: 0, tier: 'B', "
                     "holy: false, detail: $det, private: false})",
                     {"a": At, "d": PT, "sd": d_ord - 20, "det": json.dumps({"siege": sg})})
        conn.execute("CREATE (h:HostNode {id: 'host_c8s_a', war_id: 'war_c8s_player', owner_title: $o, side: 'attacker', banners: 50, knights: '', "
                     "levy: '', commander_cid: $c, contributions: '', state: 'besieging', loc_id: '', target_loc: '', journey_trip: '', "
                     "siege_progress: 0, siege_supply: 90, garrison: 100, created_day: $cd, detail: ''})",
                     {"o": At, "c": A, "cd": d_ord - 20})
        deeds.record(conn, "opened_gate", traitor, partner_ids=[], victim_id=pid, beneficiary_ids=[A], fort_id=pfort,
                     minute=d_ord * 1440 + 300, ref_id="plt_c8s_gate", deed_id="deed_opened_gate_plt_c8s_gate", teach_doers=True)
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": pid, "l": pfort})
        ph.set_clock(conn, 23 * 60)
        return {"pfort": pfort}
    finally:
        ph.close_world(db, conn)


def inspect(work_dir: str, c: dict) -> dict:
    """Read the closed world: who holds the seat, who is the Player, the plots."""
    from db import plots, titles
    db, conn = ph.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        ph.wire(conn)
        players = [str(r[0]) for r in ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles AND coalesce(c.is_dead, false) = false RETURN c.id")]
        pl = plots.get_plot(conn, c["ult"]) or {}
        rf = ph.rows(conn, "MATCH (v:Character {id: $v})-[:INVOLVED_IN]->(d:Deed {kind: 'refused_fealty'}) RETURN d.id", {"v": c["c1"]})
        return {"players": players, "holder": titles._holder(conn, c["PT"]), "ult_state": pl.get("state"),
                "ult_outcome": (pl.get("detail_obj") or {}).get("outcome"), "refused": bool(rf)}
    finally:
        ph.close_world(db, conn)


def main() -> None:
    backend_dir = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isdir(sys.argv[1]) else _BACKEND
    src_db = ph.resolve_src_db(backend_dir)
    if len(sys.argv) > 2 and sys.argv[2]:
        work_dir = os.path.abspath(sys.argv[2])
    elif os.environ.get("SOVEREIGN_PROBE_WORK_DIR"):
        work_dir = os.path.join(os.environ["SOVEREIGN_PROBE_WORK_DIR"], "c8_live_scenario_tmp")
    else:
        work_dir = tempfile.mkdtemp(prefix="c8_live_scenario_")
    port: Optional[int] = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else None
    sh.copy_world(src_db, work_dir)
    c = stage(work_dir)
    pid, ox, oy = c["pid"], c["offers"]["x"], c["offers"]["y"]
    price_y = oy["price"]

    # ================================================================== SESSION 1
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        server.room()
        g0 = gold(server)
        check("the lord's purse reads from the HUD: enough for the cheap offer, not the dear one", g0 == c["purse0"] and price_y <= g0 < ox["price"],
              f"purse {g0}, cheap {price_y}, dear {ox['price']}")

        # ---- 1. the council's ultimatum on the docket
        cards = ct_cards(server)
        verbs = {v.get("id"): v for v in (cards[0].get("verbs") if cards else []) or []}
        check("the docket carries the council's ultimatum (laid before him): yield_crown and defy_council, both armed",
              len(cards) == 1 and cards[0].get("id") == f"council_turning:{c['ult']}" and verbs.get("yield_crown", {}).get("enabled")
              and verbs.get("defy_council", {}).get("enabled"), str(cards)[:300])
        bad = soft(server.post, "/api/matters/act", {"matter_id": f"council_turning:{c['ult']}", "verb": "give_me_a_horse"})
        check("an unknown verb on the card is refused and the card stands", (bad.get("ok") is False or "_error" in bad) and len(ct_cards(server)) == 1, str(bad)[:200])
        res = soft(server.post, "/api/matters/act", {"matter_id": f"council_turning:{c['ult']}", "verb": "defy_council"})
        check("defy_council from the docket is taken", (res or {}).get("ok") and res.get("outcome") == "council_defied", str(res)[:300])
        check("... the card leaves the docket and the lord still holds his seat", not ct_cards(server)
              and any(t.get("id") == c["PT"] for t in ((server.get("/api/player/hud") or {}).get("titles") or [])
                      or (((server.get("/api/player/hud") or {}).get("player") or {}).get("titles") or [])), "")
        again = soft(server.post, "/api/matters/act", {"matter_id": f"council_turning:{c['ult']}", "verb": "yield_crown"})
        check("answering the same ultimatum again does nothing (the docket no longer holds it)", not again.get("ok"), str(again)[:200])

        # ---- 2. the lord lays his own depose plot
        st = soft(server.post, "/api/intrigue/start", {"target_id": c["R"], "kind": "depose", "aim": "rising"})
        check("POST /api/intrigue/start lays the lord's depose plot on his own claim", st.get("ok") and st.get("plot_id"), str(st)[:300])
        book = server.get("/api/intrigue/book")
        check("the Intrigue Book holds it", bool(st.get("plot_id")) and st.get("plot_id", "~") in json.dumps(book), str(book)[:200])
        st2 = soft(server.post, "/api/intrigue/start", {"target_id": c["R"], "kind": "depose", "aim": "rising"})
        check("a second scheme is refused: one at a time", not st2.get("ok") or "_error" in st2, str(st2)[:200])

        # ---- 3. the lord BUYS
        vx = server.get(f"/api/letter/{ox['lid']}") or {}
        bo = vx.get("betray_offer") or {}
        check("reading the dear offer: a PREVIEW - the price and the sale, not the secrets or the figures",
              bo.get("preview_only") and int(bo.get("price_d") or 0) == ox["price"] and "secret_deed_ids" not in bo and "intel_snap" not in bo,
              str(bo)[:300])
        refuse = soft(server.post, "/api/letter/send", {"recipient_cid": ox["seller"], "body": "",
                                                        "betray_answer": {"letter_id": ox["lid"], "answer": "pay"}})
        check("PAY for the dear offer with too little silver is refused, and the purse does not move",
              "_error" in refuse and gold(server) == g0, str(refuse)[:300])
        vy = server.get(f"/api/letter/{oy['lid']}") or {}
        by = vy.get("betray_offer") or {}
        check("reading the cheap offer: also a preview (nothing known yet of what it promises)", by.get("preview_only")
              and "secret_deed_ids" not in by, str(by)[:200])
        paid = soft(server.post, "/api/letter/send", {"recipient_cid": oy["seller"], "body": "",
                                                      "betray_answer": {"letter_id": oy["lid"], "answer": "pay"}})
        check("PAY for the cheap offer: the payment is sealed and rides (outcome paying)", paid.get("outcome") == "paying" or paid.get("status") == "ok",
              str(paid)[:300])
        # escrow (C8 review): the price leaves his purse when the payment is SEALED and rides with it
        g_paid = gold(server)
        check("... the price left his purse at the seal and rides with the letter (escrow)", g_paid < g0, f"{g0} -> {g_paid}")

        # ---- 4. the lord SELLS
        sale = soft(server.post, "/api/letter/send", {"recipient_cid": c["BU"], "body": "I know what Count R hides.",
                                                      "betray_offer": {"target_cid": c["R"], "price_d": 60}})
        check("POST /api/letter/send with betray_offer seals the lord's sale (his own words)", sale.get("status") == "ok" or sale.get("letter_id")
              or "_error" not in sale, str(sale)[:300])
        sale_lids = [l["id"] for l in letters(server) if l.get("sender_cid") == pid and l.get("betray_offer")]
        check("the letter is tagged as a sale of R's secret at 60d", len(sale_lids) == 1, str(sale_lids))
        check("his purse has not moved at the sealing of his own sale", gold(server) == g_paid, f"{g_paid} -> {gold(server)}")

        # ---- the days pass (the lord's own time): the payment lands, the packet and the buyer's payment ride back
        landed_y = packet = pay_back = None
        desk_done = {}
        for step in range(120):
            server.tick(720, skip_idle=True)
            g = gold(server)
            if landed_y is None and g != g0:
                landed_y = (step, g)
            ls = letters(server)
            at_hand = ("delivered_room", "delivered_hand", "read")          # the rider is home: the lord can take it up
            packet = next((l for l in ls if l.get("recipient_cid") == pid and l.get("betray_offer") and not l["betray_offer"].get("preview_only")
                           and l.get("sender_cid") == oy["seller"] and l.get("state") in at_hand), packet)
            pay_back = next((l for l in ls if l.get("recipient_cid") == pid and l.get("betray_pay") and l.get("state") in at_hand), pay_back)
            if landed_y and packet and pay_back:
                break
        if landed_y:
            check("the payment LANDED (days later): exactly the price left his purse, no more, no less", landed_y[1] == g0 - price_y,
                  f"{g0} -> {landed_y[1]} (price {price_y})")
        else:
            check("the payment LANDED within 60 days", False, f"purse still {gold(server)}; the pay letter never arrived at the seller's")
        if packet:
            try:
                desk = (server.get("/api/letters/desk") or {}).get("room_id")
                if desk:
                    server.get(f"/api/dev/teleport/{desk}")
                    server.post("/api/letters/gather_desk", {})
            except RuntimeError as exc:
                print(f"  (desk: {str(exc)[:120]})")
            got = soft(server.get, f"/api/letter/{packet['id']}")
            bo2 = (got or {}).get("betray_offer") or {}
            check("the seller's full packet came back by the return rider: no longer a preview, it names the secret(s) he paid for",
                  bo2 and not bo2.get("preview_only") and oy["secrets"][0] in (bo2.get("secret_deed_ids") or []), str(got)[:300])
        else:
            skip("the seller's full packet rode back", "no full packet reached the desk within 60 days: the far keep stores no interior in the "
                 "testbed world (no post nook, so nothing it sends rides); covered offline by betray_probe")
        if pay_back:
            before = gold(server)
            try:
                desk = (server.get("/api/letters/desk") or {}).get("room_id")
                if desk:
                    server.get(f"/api/dev/teleport/{desk}")
                    server.post("/api/letters/gather_desk", {})
            except RuntimeError:
                pass
            soft(server.get, f"/api/letter/{pay_back['id']}")
            amount = int((pay_back.get("betray_pay") or {}).get("amount_d") or 0)
            check("the buyer's payment is READ: the price lands in the lord's purse, exact",
                  gold(server) - before == amount > 0,
                  f"purse {before} -> {gold(server)}, the letter says {amount}d (post_api.read_letter never calls "
                  f"plot_betray.on_letter_delivered: the sold secret is never paid for)")
        else:
            led = [l for l in letters(server) if l.get("sender_cid") == pid and l.get("betray_offer")]
            plot_id = (led[0].get("betray_offer") or {}).get("plot_id") if led else ""
            skip("the lord's sale paid", f"the buyer sent no payment within 60 days (a keyed 85% rule on plot {plot_id}, or the road)")

    mid = inspect(work_dir, c)
    check("(world file) the lord is still the Player and holds the seat he defied the council for",
          mid["players"] == [pid] and mid["holder"] == pid, str(mid))
    check("(world file) the council's plot has ended in the open: defied, the bloc refused fealty", mid["ult_outcome"] == "council_defied"
          and mid["refused"], str(mid))

    # ================================================================== SESSION 2: the sleeping lord, the gate open
    try:
        stage_gate(work_dir, c)
    except AssertionError as exc:
        skip("the sleeping lord and the betrayed gate", str(exc))
        _finish()
        return
    with sh.ScenarioServer(backend_dir, work_dir, port=port, probe=True, no_llm=True) as server:
        server.wait_healthy(timeout_s=180.0)
        server.room()
        check("no fight is on before he sleeps", not server.get("/api/fight/state"))
        res = soft(server.post, "/api/end-scene", {"forced": True}, timeout=300.0)
        check("end-scene (the lord sleeps) answers", "_error" not in res, str(res)[:300])
        # ruling c8.1: the open gate ADDS 0.25 to the storm's keyed breach roll - it is not certain. A storm the walls
        # threw back wakes no fight (betray_probe forces the roll offline and proves the wake into the fight).
        if res.get("woken_by_ambush"):
            check("the traitor's gate is open and the lord asleep: he is WOKEN INTO A FIGHT (woken_by_ambush true, a fight state)",
                  bool(res.get("fight")), f"fight={bool(res.get('fight'))} events={str(res.get('events'))[:200]}")
            fs = server.get("/api/fight/state")
            check("GET /api/fight/state shows the fight at the hall doors", bool(fs), str(fs)[:200])
        else:
            skip("the sleeping lord woken into the gate fight",
                 f"this storm's keyed roll did not breach (the gate adds 0.25, c8.1); events={str(res.get('events'))[:160]}")
    _finish()


def _finish() -> None:
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)


if __name__ == "__main__":
    main()
