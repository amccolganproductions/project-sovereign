"""Quick self-check for Epic C Phase C8 Part 4: backend/db/plot_betray.py + its post_engine / war_engine / war_leaguer hooks.
(Part 7 writes the full betray_probe; this guards the core.)
  A. selling secrets by LETTER: the plot, the sold_secret deed (only the seller knows it at the seal), a real letter tagged
     betray_offer whose deed_ids carry the sale; the buyer learns NOTHING in transit and the secrets + REAL figures only on
     reading; his payment rides back as a second letter and the coin moves ONLY when it lands (exact, replay-safe); a snoop
     learns the sold_secret deed and the plot is exposed; a letter taken out of the nook never rides.
  B. the traitor's gate: only during an active siege on that very fort; the contest; a failed attempt is found out; success
     stamps sg['gate_opened'], records opened_gate, pays the bribe exactly; war_engine adds the 0.25 breach on the existing
     _resolve_assault flow (spent by the first storm); the hall-door fight starts for a lord at home (war_leaguer).
  C. the hooks: refuses_muster is read by _complete_muster, the closed-border smuggler's keyed catch.
SOVEREIGN_NO_LLM=1."""
from __future__ import annotations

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

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

PASSED: list[str] = []
FAILED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" - {detail}"))


def _knows(conn, cid, did) -> bool:
    from db import probe_harness as ph
    return bool(ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def run_probe() -> None:
    from db import deeds, plots, purse, plot_betray as pb, plot_depose as pd, risings as r, titles
    from db import post_engine as pe
    from db import placeholder_generator as pg
    from db import probe_harness as ph
    from db import war_engine as we
    from db import war_leaguer as wl

    work = tempfile.mkdtemp(prefix="betray_core_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "betray_core_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        pe.ensure_schema(conn)
        row = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")
        gd = row[0][0]
        d_ord = gd.toordinal()
        t0 = d_ord * 1440 + 600
        adult = datetime.date(gd.year - 30, 3, 3)

        holdings = r._holdings(conn)
        rulers = []
        for cid, h in sorted(holdings.items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1 and we._county_fort(conn, top[0]):
                rulers.append((cid, top[0]))
        check("two NPC Counts with forts (target lord, buyer)", len(rulers) >= 3)
        if len(rulers) < 3:
            return
        (L, Lt), (B, Bt), (A, At) = rulers[0], rulers[1], rulers[2]
        fortL = we._county_fort(conn, Lt)
        fortB = we._county_fort(conn, Bt)

        ids = {k: f"ch_bcp_{k}" for k in ("s", "x", "snoop", "gate", "cmd")}
        pg.insert_placeholder_chars(conn, [{"char_id": v, "name": f"probe {k}", "dob": adult, "gender": "Male",
                                            "roles": ["Courtier"] if k != "gate" else ["Marshal"]} for k, v in ids.items()])
        S, X, SN, G, CMD = ids["s"], ids["x"], ids["snoop"], ids["gate"], ids["cmd"]
        _place(conn, S, fortL)
        _place(conn, SN, fortL)
        _place(conn, G, fortL)
        _place(conn, X, fortL)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l", {"c": S, "l": L})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -50}]->(b)", {"a": S, "b": L})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": L, "b": B})
        check("the rival buyer is found", pb.rival_buyers_of(conn, L) == [B], str(pb.rival_buyers_of(conn, L)))
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900", {"t": Bt})

        # ================================================================ A. selling secrets by letter
        d1 = deeds.record(conn, "intimacy", L, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        deeds.learn(conn, S, d1, "told", t0 - 4000, queue=False)
        secrets = pb.sellable_secrets(conn, S, L)
        check("the seller's sellable secrets are the deeds he KNOWS (truthful)", d1 in secrets, str(secrets))
        check("a councillor of the target has intel access", pb.has_intel_access(conn, S, L))
        pid = pb.begin_betray(conn, S, L, aim="sell_secrets", buyer_cid=B, now_min=t0)
        check("begin_betray makes a betray/sell_secrets PlotNode", bool(pid))
        plot = plots.get_plot(conn, pid)
        det = plot["detail_obj"]
        check("the plot carries the buyer, secrets, price (24/secret + 48 intel)",
              plot["kind"] == "betray" and plot["aim"] == "sell_secrets" and det["buyer_cid"] == B
              and det["price_d"] == pb.price_for(len(det["secret_deed_ids"]), True) and det["sell_intel"] is True, str(det))
        check("a bare strike before ripening defers", pb.strike_betray(conn, pid, t0).get("deferred") is True)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid})
        sold_id = pb.sold_deed_id(pid)
        res = pb.strike_betray(conn, pid, t0 + 60)
        check("strike_betray(sell) seals and sends: outcome sold, state struck", res.get("ok") and res.get("outcome") == "sold"
              and plots.get_plot(conn, pid)["state"] == "struck", str(res))
        lid = res.get("letter_id")
        lt = pe.load_letter(conn, lid)
        check("a real letter is minted, sealed and tagged betray_offer; sold_secret rides in deed_ids",
              lt and pe.is_betray_mail(lt) and lt["betray_offer"]["plot_id"] == pid and sold_id in lt["deed_ids"]
              and lt["sender_cid"] == S and lt["recipient_cid"] == B, str(lt)[:240])
        check("only the seller knows the sold_secret deed at the seal", _knows(conn, S, sold_id) and not _knows(conn, B, sold_id)
              and not _knows(conn, SN, sold_id))
        check("the buyer knows NOTHING of the secrets while it is in transit", not _knows(conn, B, d1))
        check("no coin moves at the seal", int(purse.balance(conn, ("title", Bt))) == 900)

        # a snoop reads it on the way
        pe._made_known_to(conn, lt, SN, t0 + 120)
        check("a snoop learns the sold_secret deed (the traitor is read red-handed)", _knows(conn, SN, sold_id))
        check("... and the plot is exposed", plots.get_plot(conn, pid)["state"] == "exposed")

        # a fresh sale, delivered
        S2 = "ch_bcp_s2"
        pg.insert_placeholder_chars(conn, [{"char_id": S2, "name": "probe s2", "dob": adult, "gender": "Male", "roles": ["Courtier"]}])
        _place(conn, S2, fortL)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l", {"c": S2, "l": L})
        deeds.learn(conn, S2, d1, "told", t0 - 3000, queue=False)
        pid2 = pb.begin_betray(conn, S2, L, aim="sell_secrets", buyer_cid=B, now_min=t0 + 200)
        check("a second sale begins (the first plot is over)", bool(pid2))
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid2})
        res2 = pb.strike_betray(conn, pid2, t0 + 300)
        lid2 = res2.get("letter_id")
        lt2 = pe.load_letter(conn, lid2)
        price = lt2["betray_offer"]["price_d"]
        total0 = int(purse.balance(conn, ("title", Bt))) + int(purse.balance(conn, ("char", S2))) + int(purse.balance(conn, ("char", B)))
        real_h = pb.h01
        pb.h01 = lambda key: 0.0                  # the buyer is willing
        try:
            pe._made_known_to(conn, lt2, B, t0 + 400)
        finally:
            pb.h01 = real_h
        check("the buyer, reading, learns the secret deed and the sale", _knows(conn, B, d1) and _knows(conn, B, pb.sold_deed_id(pid2)))
        try:
            from db import realm_knowledge
            rk = realm_knowledge._load(conn)
            slot = realm_knowledge._viewer_slot(rk, B)
            check("... and files the figures (a REAL report) and the secret in realm knowledge",
                  bool(slot["r"].get(det["target_tid"])) and bool(slot["x"].get(det["target_tid"])), str(slot)[:200])
        except Exception as exc:
            check("realm knowledge filed", False, str(exc))
        check("the price is ESCROWED at the seal: it left the chest and rides with the letter",
              int(purse.balance(conn, ("title", Bt))) == 900 - price and int(purse.balance(conn, ("char", S2))) < price)
        pay_id = plots.get_plot(conn, pid2)["detail_obj"].get("pay_letter_id")
        plt = pe.load_letter(conn, pay_id) if pay_id else None
        check("the buyer sends the payment back as a betray_pay letter", plt and plt["betray_pay"]["amount_d"] == price
              and plt["recipient_cid"] == S2, str(plt)[:200])
        check("the offer is read (not left to the generic reply lane)", pe.load_letter(conn, lid2)["state"] == "read")
        pe._made_known_to(conn, plt, S2, t0 + 900)
        total1 = int(purse.balance(conn, ("title", Bt))) + int(purse.balance(conn, ("char", S2))) + int(purse.balance(conn, ("char", B)))
        check("on arrival the coin moves EXACTLY price: buyer's chest -> seller's pocket",
              int(purse.balance(conn, ("title", Bt))) == 900 - price and int(purse.balance(conn, ("char", S2))) >= price
              and total1 == total0, f"{price} {total0} {total1}")
        check("the plot succeeded and is paid", plots.get_plot(conn, pid2)["state"] == "succeeded"
              and plots.get_plot(conn, pid2)["detail_obj"]["paid"] is True)
        bal = int(purse.balance(conn, ("title", Bt)))
        pe._made_known_to(conn, plt, S2, t0 + 950)
        check("a replayed payment letter moves nothing twice", int(purse.balance(conn, ("title", Bt))) == bal)
        # an escrowed payment whose letter is RETURNED (the seller died on the road) comes home, once
        blob_r = {"plot_id": "plot_probe_esc", "price_d": 40, "seller_cid": S2, "offer_letter_id": ""}
        esc_id = pb._send_pay_letter(conn, blob_r, B, ("title", Bt), t0 + 1000)
        check("the escrow leaves the chest at the seal", bool(esc_id) and int(purse.balance(conn, ("title", Bt))) == bal - 40)
        esc = pe.load_letter(conn, esc_id)
        esc["returned"] = True
        pb.on_letter_delivered(conn, esc, B, t0 + 1100)
        check("a returned payment letter refunds the escrow exactly", int(purse.balance(conn, ("title", Bt))) == bal)
        pb.on_letter_delivered(conn, esc, B, t0 + 1200)
        check("... and only once", int(purse.balance(conn, ("title", Bt))) == bal)

        # a letter taken out of the nook before the rider leaves never rides
        S3 = "ch_bcp_s3"
        pg.insert_placeholder_chars(conn, [{"char_id": S3, "name": "probe s3", "dob": adult, "gender": "Male", "roles": ["Courtier"]}])
        fortN = next((str(f[0]) for f in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' RETURN f.id ORDER BY f.id")
                      if pe.post_nook(conn, str(f[0]))), fortL)
        _place(conn, S3, fortN)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l", {"c": S3, "l": L})
        deeds.learn(conn, S3, d1, "told", t0 - 2000, queue=False)
        pid3 = pb.begin_betray(conn, S3, L, aim="sell_secrets", buyer_cid=B, now_min=t0 + 1000)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid3})
        res3 = pb.strike_betray(conn, pid3, t0 + 1100)
        lt3 = pe.load_letter(conn, res3["letter_id"])
        pe._give_item(conn, lt3["id"], SN)               # a thief lifts it off the table
        nook = pe.post_nook(conn, fortN)
        taken = pe._betray_taken_from_nook(conn, [pe.load_letter(conn, lt3["id"])], t0 + 1200)
        check("a betray letter lifted out of the nook is seized, not dispatched", lt3["id"] in taken
              and pe.load_letter(conn, lt3["id"])["state"] == "purloined"
              and plots.get_plot(conn, pid3)["state"] == "exposed",
              f"nook={nook} taken={taken} state={pe.load_letter(conn, lt3['id']).get('state')} from={lt3.get('from_place')}")
        check("... and the buyer learned nothing", not _knows(conn, B, pb.sold_deed_id(pid3)))

        # a player buyer needs the model's words
        P = str(ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")[0][0])
        S4 = "ch_bcp_s4"
        pg.insert_placeholder_chars(conn, [{"char_id": S4, "name": "probe s4", "dob": adult, "gender": "Male", "roles": ["Courtier"]}])
        _place(conn, S4, fortL)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l", {"c": S4, "l": L})
        deeds.learn(conn, S4, d1, "told", t0 - 1000, queue=False)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": L, "b": P})
        pid4 = pb.begin_betray(conn, S4, L, aim="sell_secrets", buyer_cid=P, now_min=t0 + 1300)
        if pid4:
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid4})
            r4 = pb.strike_betray(conn, pid4, t0 + 1400)
            check("a letter TO THE PLAYER waits for the model's words (no canned voice)", r4.get("deferred") is True
                  and r4.get("reason") == "needs_body", str(r4))
            check("a model-drafted body is kept and the letter then goes, as a preview", pb.set_letter_body(conn, pid4, "drafted by the model")
                  and pb.strike_betray(conn, pid4, t0 + 1500).get("outcome") == "sold")

        # ---- the in-keep brain's doors
        offers = pb.betray_offers_for(conn, fortL, S, None, t0 + 3000)
        check("betray_offers_for offers the bitter councillor a sale, with the rival buyer as target",
              "sell_secret_letter" in offers["choices"]
              and B in [t["cid"] for t in offers["targets"]["sell_secret_letter"]]
              and offers["targets"]["sell_secret_letter"][0]["victim_cid"] == L, str(offers))
        check("... and no gate where no siege stands", "open_siege_gate" not in offers["choices"])
        r_nb = pb.act_in_keep(conn, fortL, S, "sell_secret_letter", B, t0 + 3000, body="")
        check("act_in_keep refuses a sale with no letter written (no canned body)", r_nb.get("ok") is False
              and r_nb.get("reason") == "no_letter_written", str(r_nb))
        r_ok = pb.act_in_keep(conn, fortL, S, "sell_secret_letter", B, t0 + 3000, body="written by the model", place_id=fortL)
        check("act_in_keep seals the sale with the soul's own words", r_ok.get("ok") and r_ok.get("outcome") == "sold"
              and pe.load_letter(conn, r_ok["letter_id"])["body"] == "written by the model", str(r_ok))
        check("answer_betray_offer on a non-offer is refused", pb.answer_betray_offer(conn, "x", "ltr_none", "pay").get("ok") is False)

        # ================================================================ B. the traitor's gate
        # a siege on L's county, crafted straight into the ledger
        wid = "war_bcp_1"
        sgd = {"siege": {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0}}
        conn.execute("CREATE (w:WarNode {id: $id, cb: 'cb_claim', attacker_title: $a, defender_title: $d, goal_title: $g, "
                     "claimant_cid: '', started_day: $sd, ended_day: 0, status: 'raging', outcome: '', score: 0, tier: 'B', "
                     "holy: false, detail: $det, private: false})",
                     {"id": wid, "a": At, "d": Lt, "g": Lt, "sd": d_ord - 20, "det": json.dumps(sgd)})
        conn.execute("CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $o, side: 'attacker', banners: 50, knights: '', levy: '', "
                     "commander_cid: $c, contributions: '', state: 'besieging', loc_id: '', target_loc: '', journey_trip: '', "
                     "siege_progress: 0, siege_supply: 90, garrison: 100, created_day: $cd, detail: ''})",
                     {"id": "host_bcp_a", "w": wid, "o": At, "c": CMD, "cd": d_ord - 20})
        siege = pb.active_siege_on_fort(conn, fortL)
        check("active_siege_on_fort finds the siege by the fort the siege sits before", siege and siege["war_id"] == wid
              and siege["defender_cid"] == L and siege["attacker_cid"] == A, str(siege))
        check("no siege on a quiet fort", pb.active_siege_on_fort(conn, fortB) is None)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -60}]->(b)", {"a": G, "b": L})
        m = pb.can_open_gate(conn, G, fortL, d_ord)
        check("a bitter marshal inside the besieged fort may open the gate", m and m["why"] == "bitter", str(m))
        check("a soul with no hand on the gate may not", pb.can_open_gate(conn, SN, fortL, d_ord) is None)
        check("nobody may open a gate where no siege stands", pb.can_open_gate(conn, G, fortB, d_ord) is None)
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 700", {"t": At})
        gp = pb.begin_betray(conn, G, L, aim="open_gate", war_id=wid, bribe_d=60, now_min=t0 + 2000)
        check("begin_betray(open_gate) makes the plot with the war and the bribe", bool(gp)
              and plots.get_plot(conn, gp)["detail_obj"]["war_id"] == wid and plots.get_plot(conn, gp)["detail_obj"]["bribe_d"] == 60)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": gp})
        pb.h01 = lambda key: 0.999                 # caught at the postern
        try:
            bad = pb.strike_betray(conn, gp, t0 + 2100)
        finally:
            pb.h01 = real_h
        check("a failed gate attempt is found out: exposed, no gate stamped", bad.get("outcome") == "gate_caught"
              and plots.get_plot(conn, gp)["state"] == "exposed"
              and not (we._det(ph.rows(conn, "MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wid})[0][0]).get("siege") or {}).get("gate_opened"), str(bad))
        # a new plot succeeds
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'abandoned'", {"id": gp})
        gp2 = pb.begin_betray(conn, G, L, aim="open_gate", war_id=wid, bribe_d=60, now_min=t0 + 2200)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": gp2})
        a_total0 = int(purse.balance(conn, ("title", At))) + int(purse.balance(conn, ("char", G)))
        pb.h01 = lambda key: 0.0
        try:
            good = pb.strike_betray(conn, gp2, t0 + 2300)
        finally:
            pb.h01 = real_h
        check("the gate opens: outcome gate_opened, plot succeeded", good.get("outcome") == "gate_opened"
              and plots.get_plot(conn, gp2)["state"] == "succeeded", str(good))
        wdet = we._det(ph.rows(conn, "MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wid})[0][0])
        sg = wdet.get("siege") or {}
        check("sg['gate_opened'] is stamped (by, plot, day) and the fort has NOT fallen", (sg.get("gate_opened") or {}).get("by") == G
              and not sg.get("fallen_day") and we.gate_open_live(sg), str(sg))
        check("the opened_gate deed is recorded (traitor the doer, the defender the victim)",
              deeds.get(conn, f"deed_opened_gate_{gp2}") is not None and _knows(conn, G, f"deed_opened_gate_{gp2}"))
        check("the bribe moved exactly 60d, besieger's chest -> the traitor, conserved",
              int(purse.balance(conn, ("title", At))) == 640
              and int(purse.balance(conn, ("title", At))) + int(purse.balance(conn, ("char", G))) == a_total0)

        # war_engine: +0.25 on the existing storm, spent by it
        hosts = we._hosts_of(conn, wid)
        ha = hosts["attacker"]
        war = next(w for w in we.active_wars(conn) if w["id"] == wid)
        det_w = we._det(war["detail"])
        sg = det_w["siege"]
        check("the besiegers storm at once on an open gate (_assault_wants)", we._assault_wants(war, sg, d_ord, 30))
        prog = 30
        base_p = min(we.SIEGE_BREACH_CAP, we.SIEGE_BREACH_BASE + we.SIEGE_BREACH_PER_PROGRESS * max(0, prog - we.SIEGE_ASSAULT_MIN))
        real_we_h = we.h01
        we.h01 = lambda key: base_p + 0.10         # a roll the walls alone would hold, the gate does not
        try:
            out = we._resolve_assault(conn, war, det_w, sg, ha, d_ord, prog, [])
        finally:
            we.h01 = real_we_h
        check("the opened gate turns a held wall into a breach (+0.25), by treachery", out.get("breached") and out.get("via_gate")
              and (sg.get("how") == "betrayal"), str(out))
        wdet2 = we._det(ph.rows(conn, "MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wid})[0][0])
        sg2 = wdet2["siege"]
        check("the gate is spent and the fort fell by betrayal", sg2["gate_opened"].get("spent") and sg2.get("fallen_day")
              and sg2.get("how") == "betrayal" and not we.gate_open_live(sg2), str(sg2))
        # without a gate the same roll holds the wall
        sgn = {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0}
        we.h01 = lambda key: base_p + 0.10
        try:
            out_n = we._resolve_assault(conn, dict(war, id="war_none"), {"siege": sgn}, sgn, ha, d_ord + 1, prog, [])
        finally:
            we.h01 = real_we_h
        check("the same roll with no open gate is thrown back", out_n.get("breached") is False, str(out_n))

        # war_leaguer: the lord at home fights at the hall doors
        P_room = fortL
        _place(conn, P, fortL)
        wl_war = wl._war_row(conn, wid)
        try:
            res_f = wl.start_gate_fight(conn, wl_war, d_ord, woken=True, locations={P: P_room})
        except Exception as exc:
            res_f = None
            print("start_gate_fight raised", exc)
        check("the lord at home is dealt an interactive fight at the hall doors (woken into it if asleep)",
              bool(res_f and res_f.get("ok") and res_f.get("interactive")), str(res_f)[:200])
        if res_f:
            from db import fight
            check("the fight is the player's stored interactive fight", fight.current(conn) is not None
                  and (fight.current(conn).get("meta") or {}).get("war_leaguer") == "gate")
            wl._settle_gate_fight(conn, wid, {P: {"dead": False, "yielded": True}}, d_ord)
            check("a lord who yields at the doors is taken with his castle (captivity)", bool(we._load_state(conn).get("captivity")))

        # ================================================================ C. the hooks
        src_we = open(os.path.join(_HERE, "war_engine.py"), encoding="utf-8").read()
        check("_complete_muster reads plot_depose.refuses_muster before the vassal's roll",
              "refuses_muster(conn, t, top_ruler)" in src_we and src_we.index("refuses_muster(conn, t, top_ruler)") < src_we.index("respond_p = (MUSTER_BASE_P"))
        caught = 0
        lt_b = {"id": "ltr_probe_border", "betray_offer": {"plot_id": "none"}, "state": "queued"}
        keys = [f"ltr_probe_b{i}" for i in range(400)]
        for k in keys:
            if pe._crc(f"border|{k}|{d_ord}") % 100 < int(pe.BORDER_INTERCEPT_P * 100):
                caught += 1
        check("the closed-border catch is a keyed ~12%", 20 <= caught <= 80, str(caught))
    finally:
        try:
            ph.close_world(db, conn)
        except Exception:
            pass
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    try:
        run_probe()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("probe crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
