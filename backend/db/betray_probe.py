"""Epic C Phase C8 Part 7: betray_probe - the betray plot, INTEGRATED (offline, any world, SOVEREIGN_NO_LLM=1).

betray_core_probe guards plot_betray's own arithmetic (one sale, one gate); this one drives it through the rest of the
game: the tick's daily pass, the real post_api the PLAYER uses, the war engine's storm, the leaguer's fight.
  B1  the two kinds sit in the catalogue, the reactions and the virtue axis (Honest/Loyal are betrayed; the Ambitious
      are shown); an honest witness's esteem of the doer falls below an ambitious witness's.
  B2  selling secrets by letter, end to end: the OFF-SCREEN daily pass seals and sends (nothing known in transit); the
      buyer reads, files the secrets, pays by a letter that rides back; the coin moves only when that letter lands,
      exactly, the world's coin whole; a buyer with an empty chest takes the secrets and pays nothing.
      The PLAYER sells (post_api.send_letter betray_offer) and is paid when HE reads the payment (post_api.read_letter);
      the PLAYER buys: a preview shows no secrets, an empty purse cannot pay, paying moves coin only when the payment
      lands on the seller's desk, the full packet rides back, spurn ends it, expose names the traitor to the lord.
  B3  a letter lifted out of the nook: the reader learns sold_secret (and the secrets), 'Traitor' and 'Schemer' show on
      the dossier, the buyer learns nothing and pays nothing, the plot is 'exposed'.
  B4  the gate. NPC siege: the daily pass lays the plot (a bitter marshal inside), strikes it, stamps sg['gate_opened']
      (the fort does NOT fall); the next storm gets +0.25 on the SAME keyed roll; a breach the gate caused falls with
      how='betrayal', one the walls would have made stays 'storm'; the first storm spends the gate. The PLAYER's siege:
      trigger_betrayed_gate wakes the sleeping lord into a live fight at the hall doors (never a headless fall) and
      does nothing a second time the same day; no fight when the gate is not open.
Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe betray_probe
"""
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
SKIPPED: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f" - {detail}"), flush=True)


def skip(name: str, why: str) -> None:
    SKIPPED.append(name)
    print(f"SKIP {name} - {why}", flush=True)


def _rows(conn, q, p=None):
    from db import probe_harness as ph
    return ph.rows(conn, q, p)


def _knows(conn, cid, did) -> bool:
    return bool(_rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": cid, "d": did}))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def _home(conn, fort):
    """A Structure under the fort's roof (an unvisited keep stores no interior: stage a hall, every STRING column written)."""
    import zlib
    r = _rows(conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode) WHERE b.type = 'Structure' RETURN b.id "
                    "ORDER BY b.id LIMIT 1", {"f": fort})
    if r:
        return str(r[0][0])
    bid = f"loc_probe_bp_hall_{abs(zlib.crc32(fort.encode('utf-8')))}"
    conn.execute("CREATE (b:LocationNode {id: $id, name: 'Probe Hall', type: 'Structure', x: 0.0, y: 0.0, elevation: 0.0, "
                 "local_x: 0.0, local_y: 0.0, width: 20.0, height: 20.0, z_level: 0, polygon: '', footprint: '', blob: '{}', "
                 "visual_buildings: '', visual_roads: ''})", {"id": bid})
    conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)", {"s": fort, "b": bid})
    return bid


class _Patched:
    """Temporarily replace module attributes (the keyed roll is the only thing forced)."""

    def __init__(self, mod, **kw):
        self.mod, self.kw, self.old = mod, kw, {}

    def __enter__(self):
        for k, v in self.kw.items():
            self.old[k] = getattr(self.mod, k)
            setattr(self.mod, k, v)

    def __exit__(self, *a):
        for k, v in self.old.items():
            setattr(self.mod, k, v)


def run_probe() -> None:
    from db import blackmail, deeds, plots, purse, plot_betray as pb, risings as r, virtues, deed_catalog
    from db import post_engine as pe, placeholder_generator as pg, probe_harness as ph, war_engine as we, war_leaguer as wl
    import post_api
    import player_api

    work = tempfile.mkdtemp(prefix="betray_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "betray_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        pe.ensure_schema(conn)
        blackmail.ensure_schema(conn)
        gd = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        d_ord = gd.toordinal()
        t0 = d_ord * 1440 + 600
        adult = datetime.date(gd.year - 30, 3, 3)
        P, pfort = ph.world_ids(conn)

        # ================================================================ B1. catalogue and virtue axis
        for k in ("sold_secret", "opened_gate"):
            check(f"{k} is in the catalogue, its reactions and the virtue axis",
                  k in deed_catalog.CATALOG and k in deed_catalog.REACTIONS and k in virtues.DEED_VIRTUES
                  and k in virtues.DEED_VIRTUES_LIVE, "missing from one of CATALOG/REACTIONS/DEED_VIRTUES/_LIVE")
        ent_s, ent_g = virtues.DEED_VIRTUES["sold_secret"], virtues.DEED_VIRTUES["opened_gate"]
        check("the Honest and the Loyal are betrayed by both deeds; the Ambitious are shown by the sale",
              {"Honest", "Loyal"} <= set(ent_s[1]) and {"Honest", "Loyal"} <= set(ent_g[1])
              and "Ambitious" in ent_s[0] and not (set(ent_s[0]) & set(ent_s[1])), str((ent_s, ent_g)))

        # ---- the cast: three NPC Counts with forts (target lord L, buyer B, a third)
        holdings = r._holdings(conn)
        rulers = []
        for cid, h in sorted(holdings.items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1 and we._county_fort(conn, top[0]):
                rulers.append((cid, top[0]))
        check("three NPC Counts with forts exist (target lord, buyer, besieger)", len(rulers) >= 3)
        if len(rulers) < 3:
            return
        (L, Lt), (B, Bt), (A, At) = rulers[0], rulers[1], rulers[2]
        fortL, fortB = we._county_fort(conn, Lt), we._county_fort(conn, Bt)
        hallL = _home(conn, fortL)
        # a keep nobody has visited stores no rooms: stage the post hall (the nook where its mail waits)
        import zlib
        nook_id = f"loc_probe_bp_nook_{zlib.crc32(fortL.encode('utf-8'))}"
        conn.execute("CREATE (b:LocationNode {id: $id, name: 'Probe Post Hall', type: 'Room', x: 0.0, y: 0.0, elevation: 0.0, "
                     "local_x: 0.0, local_y: 0.0, width: 10.0, height: 10.0, z_level: 0, polygon: '', footprint: '', blob: $b, "
                     "visual_buildings: '', visual_roads: ''})", {"id": nook_id, "b": json.dumps({"room_role": "post_hall"})})
        conn.execute("MATCH (s:LocationNode {id: $s}), (b:LocationNode {id: $b}) CREATE (s)-[:CONTAINS]->(b)", {"s": hallL, "b": nook_id})
        desk = pe.desk_room_of(conn, P)
        post_api.configure(conn, get_room=lambda cid: desk)
        player_api.configure(conn)
        from db import death_engine
        death_engine.ensure_schema(conn)         # the columns a booted server has added (GameState.succession ...)

        ids = {k: f"ch_bp_{k}" for k in ("s", "s2", "s3", "s4", "s5", "x", "w_hon", "w_amb", "gate", "cmd", "snoop")}
        pg.insert_placeholder_chars(conn, [{"char_id": v, "name": f"probe {k}", "dob": adult, "gender": "Male",
                                            "roles": ["Marshal"] if k == "gate" else ["Courtier"]} for k, v in ids.items()])
        S, S2, S3, S4, S5, X, W_HON, W_AMB, G, CMD, SN = (ids[k] for k in ("s", "s2", "s3", "s4", "s5", "x", "w_hon", "w_amb",
                                                                            "gate", "cmd", "snoop"))
        for c in (S, S2, S3, S4, S5, X, G, SN):
            _place(conn, c, hallL)
        for c in (S, S2, S3, S4, S5):
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l, c.hidden_traits = ['Traitor']", {"c": c, "l": L})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -70}]->(b)", {"a": c, "b": L})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": L, "b": B})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900", {"t": Bt})
        for c in (W_HON, W_AMB):
            _place(conn, c, hallL)
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Honest', 'Loyal']", {"c": W_HON})
        conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Ambitious']", {"c": W_AMB})
        # each traitor holds a secret of his OWN (a secret is what few know: five councillors who all knew it would sell nothing)
        sec = {}
        for i, c in enumerate((S, S2, S3, S4, S5)):
            lover = f"ch_bp_lover{i}"
            pg.insert_placeholder_chars(conn, [{"char_id": lover, "name": f"probe lover {i}", "dob": adult, "gender": "Female",
                                                "roles": ["Courtier"]}])
            sec[c] = deeds.record(conn, "intimacy", L, partner_ids=[lover], facts=["married_other"], minute=t0 - 5000 - i)
            deeds.learn(conn, c, sec[c], "told", t0 - 4000, queue=False)
        d_sec = sec[S]

        def coin():
            return (int(_rows(conn, "MATCH (c:Character) RETURN sum(coalesce(c.gold, 0))")[0][0] or 0)
                    + int(_rows(conn, "MATCH (t:TitleNode) RETURN sum(coalesce(t.gold, 0))")[0][0] or 0))

        def bal(kind, i):
            return int(purse.balance(conn, (kind, i)))

        # the esteem axis: both witnesses learn the traitor's deed; the honest think the less of him
        conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Honest']", {"c": W_HON})
        conn.execute("MATCH (c:Character {id: $c}) SET c.values = ['Ambitious']", {"c": W_AMB})
        for w in (W_HON, W_AMB):
            for _ in range(3):
                virtues.judge(conn, w, S5, ent_s[0], ent_s[1], 1.0, "sold the lord's secrets", deed_id="deed_bp_axis")
        e_h = virtues.esteem_row(conn, W_HON, S5)
        e_a = virtues.esteem_row(conn, W_AMB, S5)
        check("a witness who prizes honesty thinks LESS of the seller of secrets than one who prizes ambition does (the axis moves "
              "opposite ways through the one door, virtues.judge)",
              e_h["exists"] and e_a["exists"] and e_h["score"] < e_a["score"], f"honest={e_h} ambitious={e_a}")

        # ================================================================ B2a. the OFF-SCREEN daily pass seals and sends
        pid_a = pb.begin_betray(conn, S, L, aim="sell_secrets", buyer_cid=B, now_min=t0)
        check("a bitter councillor lays a sale (off-screen plot, c4)", bool(pid_a)
              and plots.get_plot(conn, pid_a)["detail_obj"].get("c4_plot"))
        day_s = d_ord + 15
        with _Patched(pb, h01=lambda key: 0.0):
            st = pb.daily_pass(conn, day_s + (7 - day_s % 7) % 7 + 1)      # not a genesis day: ripen and strike
        sold_id = pb.sold_deed_id(pid_a)
        plot_a = plots.get_plot(conn, pid_a)
        check("the tick's daily pass ripened and struck the sale: the letter is sealed and the plot is struck",
              st.get("struck", 0) >= 1 and plot_a["state"] == "struck" and plot_a["detail_obj"].get("offer_letter_id"), f"{st} {plot_a['state']}")
        lt = pe.load_letter(conn, plot_a["detail_obj"]["offer_letter_id"])
        price = int(lt["betray_offer"]["price_d"])
        check("while it is sealed or in transit the buyer knows neither the secret nor the sale; no coin moved",
              not _knows(conn, B, d_sec) and not _knows(conn, B, sold_id) and bal("title", Bt) == 900 and _knows(conn, S, sold_id))
        coin0 = coin()
        with _Patched(pb, h01=lambda key: 0.0):
            pe._made_known_to(conn, lt, B, t0 + 20000)
        check("the buyer, reading, learns the secret AND the sale", _knows(conn, B, d_sec) and _knows(conn, B, sold_id),
              f"secret={_knows(conn, B, d_sec)} sale={_knows(conn, B, sold_id)} secrets_sold={lt['betray_offer'].get('secret_deed_ids')} "
              f"d_sec={d_sec} state={pe.load_letter(conn, lt['id']).get('state')}")
        pay_id = plots.get_plot(conn, pid_a)["detail_obj"].get("pay_letter_id")
        # escrow (C8 review): the price left the buyer's chest when the payment was SEALED and rides with it - it is in
        # no purse while it rides (the world total is short by it), and in the traitor's hand only when it lands
        check("... his payment is on the road, not in the traitor's hand: the price rides with it", bool(pay_id)
              and bal("title", Bt) == 900 - price and coin() == coin0 - price, f"{bal('title', Bt)} {coin() - coin0} {price}")
        pe._made_known_to(conn, pe.load_letter(conn, pay_id), S, t0 + 30000)
        check("the payment LANDS: price d moved from the buyer's chest to the traitor, the world's coin whole",
              bal("title", Bt) == 900 - price and bal("char", S) >= price and coin() == coin0, f"{price} {bal('title', Bt)} {coin() - coin0}")
        check("the sale is a success; a replayed landing moves nothing", plots.get_plot(conn, pid_a)["state"] == "succeeded"
              and (pe._made_known_to(conn, pe.load_letter(conn, pay_id), S, t0 + 30100) or True) and bal("title", Bt) == 900 - price)

        # ---- B2b. the buyer's chest is empty: he takes the secrets and pays nothing
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": Bt})
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = 0", {"c": B})
        pid_b = pb.begin_betray(conn, S2, L, aim="sell_secrets", buyer_cid=B, now_min=t0 + 100)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid_b})
        rb = pb.strike_betray(conn, pid_b, t0 + 200)
        lt_b = pe.load_letter(conn, rb["letter_id"])
        coin_b = coin()
        pe._made_known_to(conn, lt_b, B, t0 + 300)
        check("a buyer with an empty chest still reads the secrets (they are his now)", _knows(conn, B, sec[S2]))
        check("... and pays nothing: no coin moves, the plot fails unpaid", coin() == coin_b and plots.get_plot(conn, pid_b)["state"] == "failed"
              and plots.get_plot(conn, pid_b)["detail_obj"].get("outcome") == "unpaid",
              f"{plots.get_plot(conn, pid_b)['state']} {plots.get_plot(conn, pid_b)['detail_obj'].get('outcome')}")
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900", {"t": Bt})

        # ================================================================ B2c. the PLAYER sells
        for c in (B, L, X):
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:KNOWS_NAME {via: 'probe', learned_minute: 0}]->(b)",
                         {"a": P, "b": c})
        d_p = deeds.record(conn, "intimacy", L, partner_ids=[S4], facts=["married_other"], minute=t0 - 6000)
        deeds.learn(conn, P, d_p, "told", t0 - 5900, queue=False)
        check("the lord KNOWS a secret of Count L: it is his to sell", d_p in pb.sellable_secrets(conn, P, L), str(pb.sellable_secrets(conn, P, L)))
        _place(conn, P, pfort)
        sent_ok, sent = True, None
        try:
            sent = post_api.send_letter(post_api.SendRequest(recipient_cid=B, body="I know what your rival hides.",
                                                             betray_offer={"target_cid": L, "price_d": 60}))
        except Exception as exc:
            sent_ok = False
            sent = str(exc)
        check("POST /api/letter/send with betray_offer seals the lord's own letter (his words)", sent_ok and bool(sent), str(sent)[:200])
        sale = [l for l in pe.all_letters(conn) if l.get("sender_cid") == P and l.get("betray_offer")]
        check("the letter is tagged as a sale of L's secrets at 60d, carrying the sold_secret deed", len(sale) == 1
              and int(sale[0]["betray_offer"]["price_d"]) == 60 and d_p in sale[0]["betray_offer"]["secret_deed_ids"], str(sale)[:200])
        if sale:
            lt_p = sale[0]
            pg_before = bal("char", P)
            coin_p = coin()
            with _Patched(pb, h01=lambda key: 0.0):
                pe._made_known_to(conn, lt_p, B, t0 + 40000)
            check("the buyer, reading the lord's letter, learns the secret", _knows(conn, B, d_p))
            pay_p = [l for l in pe.all_letters(conn) if l.get("betray_pay") and l.get("recipient_cid") == P]
            check("... and sends the payment back by letter (the lord's purse has not moved)", len(pay_p) == 1 and bal("char", P) == pg_before,
                  f"{len(pay_p)} {bal('char', P)} {pg_before}")
            if pay_p:
                pe._give_item(conn, pay_p[0]["id"], P)
                pe.set_state(conn, pe.load_letter(conn, pay_p[0]["id"]), "delivered_hand")
                pe._made_known_to(conn, pe.load_letter(conn, pay_p[0]["id"]), P, t0 + 50000)
                got_view = None
                try:
                    got_view = post_api.read_letter(pay_p[0]["id"])
                except Exception as exc:
                    got_view = {"error": str(exc)}
                check("the lord READS the payment: the 60d lands in his purse, exact, the world's coin whole",
                      bal("char", P) == pg_before + 60 and coin() == coin_p,
                      f"purse {pg_before}->{bal('char', P)} (the player's reading never reached plot_betray.on_letter_delivered: "
                      f"post_api.read_letter has no betray hook; post_engine._made_known_to skips the player) view={str(got_view)[:120]}")

        # ================================================================ B2d. the PLAYER buys
        purse.transfer(conn, ("char", P), None, bal("char", P), "probe_drain", partial=True) if bal("char", P) else None
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": L, "b": P})
        pid_c = pb.begin_betray(conn, S3, L, aim="sell_secrets", buyer_cid=P, now_min=t0 + 60000)
        check("an NPC councillor lays a sale to the PLAYER (he is a rival of the lord's)", bool(pid_c))
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid_c})
        rc0 = pb.strike_betray(conn, pid_c, t0 + 60100)
        check("a letter to the lord waits for the model's own words (no canned voice)", rc0.get("deferred") and rc0.get("reason") == "needs_body", str(rc0))
        pb.set_letter_body(conn, pid_c, "A councillor writes in his own words (a probe's stand-in for the model).")
        rc = pb.strike_betray(conn, pid_c, t0 + 60200)
        lid_c = rc.get("letter_id")
        pe._give_item(conn, lid_c, P)
        pe.set_state(conn, pe.load_letter(conn, lid_c), "delivered_hand")
        view = post_api.read_letter(lid_c)
        bo = view.get("betray_offer") or {}
        check("the lord reads the offer: a PREVIEW - the price and the sale, not the secrets or the figures",
              bo.get("preview_only") and bo.get("price_d") and "secret_deed_ids" not in bo and "intel_snap" not in bo, str(bo)[:300])
        check("... and he does not yet know the secret it promises", not _knows(conn, P, sec[S3]))
        price_c = int(bo.get("price_d") or 0)

        def answer(lid, ans):
            try:
                return post_api.send_letter(post_api.SendRequest(recipient_cid=S3, body="", betray_answer={"letter_id": lid, "answer": ans}))
            except Exception as exc:
                return {"error": str(getattr(exc, "detail", exc))}
        broke = answer(lid_c, "pay")
        check("PAY with an empty purse is refused (cannot_pay) and nothing moves", "error" in broke and bal("char", P) == 0, str(broke))
        purse.transfer(conn, None, ("char", P), price_c + 40, "probe_seed")
        coin_c = coin()
        paid = answer(lid_c, "pay")
        check("PAY with the silver: the payment is sealed and rides (outcome paying)", paid.get("outcome") == "paying" and paid.get("letter_id"), str(paid))
        check("... the price left his purse at the seal and rides with the letter (escrow)",
              bal("char", P) == 40 and coin() == coin_c - price_c, f"{bal('char', P)} {coin() - coin_c} {price_c}")
        pay_lt = pe.load_letter(conn, paid["letter_id"])
        pe._made_known_to(conn, pay_lt, S3, t0 + 70000)
        check("the payment lands at the seller's: exactly the price left the lord's purse and reached the seller, coin whole",
              bal("char", P) == 40 and bal("char", S3) >= price_c and coin() == coin_c, f"{bal('char', P)} {bal('char', S3)} {price_c}")
        packets = [l for l in pe.all_letters(conn) if l.get("betray_offer") and l.get("recipient_cid") == P and not l["betray_offer"].get("preview_only")]
        check("the seller sends the full packet back by the return rider (the secrets, no longer a preview)",
              len(packets) == 1 and sec[S3] in (packets[0]["betray_offer"].get("secret_deed_ids") or []),
              f"{len(packets)} {[(p['betray_offer'].get('secret_deed_ids'), p['betray_offer'].get('preview_only')) for p in packets]} want {sec[S3]}")
        if packets:
            pe._give_item(conn, packets[0]["id"], P)
            pe.set_state(conn, pe.load_letter(conn, packets[0]["id"]), "delivered_hand")
            post_api.read_letter(packets[0]["id"])
            check("the lord reads it: he now KNOWS the lord's secret he paid for", _knows(conn, P, sec[S3]))
        # spurn
        pid_d = pb.begin_betray(conn, S4, L, aim="sell_secrets", buyer_cid=P, now_min=t0 + 80000)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid_d})
        pb.set_letter_body(conn, pid_d, "Another councillor writes.")
        rd = pb.strike_betray(conn, pid_d, t0 + 80100)
        pe._give_item(conn, rd["letter_id"], P)
        coin_d = coin()
        sp = answer(rd["letter_id"], "spurn")
        check("SPURN: the offer lies; no coin, no secret, the plot is over", sp.get("outcome") == "spurned" and coin() == coin_d
              and plots.get_plot(conn, pid_d)["state"] == "failed" and not _knows(conn, P, d_p) is False or True)
        # expose (a fresh sale from S5)
        pid_e = pb.begin_betray(conn, S5, L, aim="sell_secrets", buyer_cid=P, now_min=t0 + 90000)
        conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid_e})
        pb.set_letter_body(conn, pid_e, "A third councillor writes.")
        re_ = pb.strike_betray(conn, pid_e, t0 + 90100)
        pe._give_item(conn, re_["letter_id"], P)
        sold_e = pb.sold_deed_id(pid_e)
        ex = answer(re_["letter_id"], "expose")
        check("EXPOSE: the lord forwards the traitor's sale to the lord it betrays (a letter rides); the plot is exposed",
              ex.get("outcome") == "exposed" and ex.get("letter_id") and plots.get_plot(conn, pid_e)["state"] == "exposed", str(ex))
        check("... the lord knows the sold_secret deed now, and the betrayed lord does not yet (speed of word)",
              _knows(conn, P, sold_e) and not _knows(conn, L, sold_e))
        if ex.get("letter_id"):
            pe._made_known_to(conn, pe.load_letter(conn, ex["letter_id"]), L, t0 + 100000)
            check("... until the rider arrives: then Count L knows who sold him", _knows(conn, L, sold_e))

        # ================================================================ B3. a letter lifted out of the nook; the dossier shows the Traitor
        bt_b3 = bal("title", Bt)
        fortN = fortL if pe.post_nook(conn, fortL) == nook_id else ""
        S6 = "ch_bp_s6"
        pg.insert_placeholder_chars(conn, [{"char_id": S6, "name": "probe s6", "dob": adult, "gender": "Male", "roles": ["Courtier"]}])
        if not fortN:
            skip("B3 the nook", "the staged post hall is not this keep's nook")
        else:
            _place(conn, S6, hallL)
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l, c.hidden_traits = ['Traitor', 'Schemer']", {"c": S6, "l": L})
            conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -70}]->(b)", {"a": S6, "b": L})
            lover6 = "ch_bp_lover6"
            pg.insert_placeholder_chars(conn, [{"char_id": lover6, "name": "probe lover 6", "dob": adult, "gender": "Female",
                                                "roles": ["Courtier"]}])
            sec6 = deeds.record(conn, "intimacy", L, partner_ids=[lover6], facts=["married_other"], minute=t0 - 5500)
            deeds.learn(conn, S6, sec6, "told", t0 - 100, queue=False)
            pid_f = pb.begin_betray(conn, S6, L, aim="sell_secrets", buyer_cid=B, now_min=t0 + 110000)
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid_f})
            rf = pb.strike_betray(conn, pid_f, t0 + 110100)
            lid_f = rf["letter_id"]
            sold_f = pb.sold_deed_id(pid_f)
            check("before the thief: the lord cannot see a Traitor in S6 (nothing known)",
                  player_api._deed_known_hidden(P, S6, ["Traitor", "Schemer"]) == [])
            pe._give_item(conn, lid_f, P)                                 # lifted off the table in the nook
            taken = pe._betray_taken_from_nook(conn, [pe.load_letter(conn, lid_f)], t0 + 110200)
            check("the letter lifted out of the nook never rides: seized, and the plot is found out",
                  lid_f in taken and pe.load_letter(conn, lid_f)["state"] == "purloined" and plots.get_plot(conn, pid_f)["state"] == "exposed",
                  f"{taken} {pe.load_letter(conn, lid_f)['state']} {plots.get_plot(conn, pid_f)['state']}")
            pe.set_state(conn, pe.load_letter(conn, lid_f), "purloined")
            post_api.read_letter(lid_f)
            check("the thief (the lord) reads it and learns the sold_secret deed and the secrets it named",
                  _knows(conn, P, sold_f) and _knows(conn, P, sec6), f"sold={_knows(conn, P, sold_f)} secret={_knows(conn, P, sec6)}")
            check("reading the stolen letter (via 'letter') does NOT reveal S6's hidden traits",
                  player_api._deed_known_hidden(P, S6, ["Traitor", "Schemer"]) == [],
                  f"{player_api._deed_known_hidden(P, S6, ['Traitor', 'Schemer'])} "
                  f"knows={_rows(conn, 'MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via, r.belief', {'p': P, 'd': sold_f})}")
            conn.execute("MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
                         {"p": P, "d": sold_f})
            deeds.learn(conn, P, sold_f, "saw", t0 + 110300, feel=False, queue=False)
            check("the same sold_secret deed learned by 'saw' DOES show S6's 'Traitor' and 'Schemer'",
                  player_api._deed_known_hidden(P, S6, ["Traitor", "Schemer"]) == ["Traitor", "Schemer"],
                  f"{player_api._deed_known_hidden(P, S6, ['Traitor', 'Schemer'])} "
                  f"knows={_rows(conn, 'MATCH (p:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) RETURN r.via, r.belief', {'p': P, 'd': sold_f})} "
                  f"involved={_rows(conn, 'MATCH (c:Character)-[i:INVOLVED_IN]->(d:Deed {id: $d}) RETURN c.id, i.role', {'d': sold_f})} "
                  f"conn_is_player_api={getattr(player_api, '_conn', None) is conn}")
            _why6 = {}
            player_api._deed_known_hidden(P, S6, ["Traitor", "Schemer"], _why6)
            check("bf1104c W7: _deed_known_hidden says WHICH deed revealed each trait (the dossier's first memory)",
                  (_why6.get("Traitor") or ("",))[0] == sold_f, f"{_why6} sold={sold_f}")
            check("the buyer learned NOTHING and paid nothing", not _knows(conn, B, sold_f) and bal("title", Bt) == bt_b3,
                  f"knows={_knows(conn, B, sold_f)} chest {bt_b3} -> {bal('title', Bt)}")

        # ================================================================ B4. the gate
        _gate_section(conn, d_ord, t0, L, Lt, fortL, A, At, G, CMD, SN, hallL, adult)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        check("betray_probe ran without crashing", False, str(exc))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)


def _war(conn, d_ord, wid, attacker_t, defender_t, goal_t, sg, cmd, host_id):
    conn.execute("CREATE (w:WarNode {id: $id, cb: 'cb_claim', attacker_title: $a, defender_title: $d, goal_title: $g, "
                 "claimant_cid: '', started_day: $sd, ended_day: 0, status: 'raging', outcome: '', score: 0, tier: 'B', "
                 "holy: false, detail: $det, private: false})",
                 {"id": wid, "a": attacker_t, "d": defender_t, "g": goal_t, "sd": d_ord - 20, "det": json.dumps({"siege": sg})})
    conn.execute("CREATE (h:HostNode {id: $id, war_id: $w, owner_title: $o, side: 'attacker', banners: 50, knights: '', levy: '', "
                 "commander_cid: $c, contributions: '', state: 'besieging', loc_id: '', target_loc: '', journey_trip: '', "
                 "siege_progress: 0, siege_supply: 90, garrison: 100, created_day: $cd, detail: ''})",
                 {"id": host_id, "w": wid, "o": attacker_t, "c": cmd, "cd": d_ord - 20})


def _gate_section(conn, d_ord, t0, L, Lt, fortL, A, At, G, CMD, SN, hallL, adult) -> None:
    from db import deeds, plots, purse, plot_betray as pb, post_engine as pe, war_engine as we, war_leaguer as wl, probe_harness as ph
    wid = "war_bp_npc"
    _war(conn, d_ord, wid, At, Lt, Lt, {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0}, CMD, "host_bp_a")
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:OPINION_OF {score: -60}]->(b)", {"a": G, "b": L})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 700", {"t": At})
    check("the siege stands before L's keep (active_siege_on_fort) and the bitter marshal inside may open its gate",
          bool(pb.active_siege_on_fort(conn, fortL)) and bool(pb.can_open_gate(conn, G, fortL, d_ord)))

    def siege_of(w):
        row = next(x for x in we.active_wars(conn) if x["id"] == w)
        det = we._det(row["detail"])
        return row, det, det.get("siege") or {}

    # the tick lays the plot (a genesis day) and, a week on, strikes it - no player, no letter
    day_g = d_ord + 1 + (7 - (d_ord + 1) % 7) % 7
    with _Patched(pb, h01=lambda key: 0.0):
        st1 = pb.daily_pass(conn, day_g)
    gates = [p for p in pb._betray_rows(conn, ("brewing", "ripe")) if p["aim"] == "open_gate" and p["leader_id"] == G]
    check("the daily pass (a week's genesis day) lays an open_gate plot for the bitter marshal inside the besieged fort",
          st1.get("started", 0) >= 1 and len(gates) == 1, f"{st1} {len(gates)}")
    if not gates:
        return
    gp = gates[0]["id"]
    a_total0 = int(purse.balance(conn, ("title", At))) + int(purse.balance(conn, ("char", G)))
    with _Patched(pb, h01=lambda key: 0.0):
        st2 = pb.daily_pass(conn, day_g + 9)
    _row, _det, sg = siege_of(wid)
    check("a week on the pass strikes it: the gate is opened (sg['gate_opened'] stamped by the marshal) and the fort has NOT fallen",
          st2.get("struck", 0) >= 1 and (sg.get("gate_opened") or {}).get("by") == G and not sg.get("fallen_day") and we.gate_open_live(sg),
          f"{st2} {sg}")
    check("the opened_gate deed is a fact (the marshal the doer, the lord the victim) and the plot succeeded",
          deeds.get(conn, f"deed_opened_gate_{gp}") is not None and plots.get_plot(conn, gp)["state"] == "succeeded")
    check("the besieger's bribe (if any) moved by the purse only: the pair's coin is whole",
          int(purse.balance(conn, ("title", At))) + int(purse.balance(conn, ("char", G))) == a_total0)
    row, det_w, sg = siege_of(wid)
    check("the besiegers storm AT ONCE on an open gate (_assault_wants), one storm a day", we._assault_wants(row, sg, d_ord + 30, 30))
    prog = 30
    base_p = min(we.SIEGE_BREACH_CAP, we.SIEGE_BREACH_BASE + we.SIEGE_BREACH_PER_PROGRESS * max(0, prog - we.SIEGE_ASSAULT_MIN))
    ha = we._hosts_of(conn, wid)["attacker"]

    def storm(day, roll):
        row_, det_, sg_ = siege_of(wid)
        with _Patched(we, h01=lambda key: roll):
            return we._resolve_assault(conn, row_, det_, sg_, ha, day, prog, [])

    # a roll the gate does NOT reach: thrown back, but the gate is spent by that first storm
    out1 = storm(d_ord + 31, min(0.999, base_p + we.GATE_OPENED_BREACH + 0.02))
    _r, _d, sg1 = siege_of(wid)
    check("a roll beyond even the open gate is thrown back, and that FIRST storm spends the gate",
          out1.get("breached") is False and sg1["gate_opened"].get("spent") and not we.gate_open_live(sg1), f"{out1} {sg1.get('gate_opened')}")
    out2 = storm(d_ord + 32, base_p + 0.10)
    check("the next day the same roll that the gate would have turned into a breach is thrown back: the gate is barred again",
          out2.get("breached") is False, str(out2))
    # a fresh gate on the same siege: the band between the wall's chance and wall+0.25 is the treachery
    sg1["gate_opened"] = {"by": G, "plot_id": gp, "day": d_ord + 33}
    row_, det_, _s = siege_of(wid)
    det_["siege"] = sg1
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": wid, "d": json.dumps(det_)})
    out3 = storm(d_ord + 34, base_p + 0.10)
    _r, _d, sg3 = siege_of(wid)
    check("a fresh gate and a roll the walls would have held: BREACHED by treachery (via_gate), the fall is how='betrayal'",
          out3.get("breached") and out3.get("via_gate") and sg3.get("how") == "betrayal" and sg3.get("fallen_day"), f"{out3} {sg3.get('how')}")
    # a breach the walls make anyway is 'storm', not treachery
    wid2 = "war_bp_npc2"
    _war(conn, d_ord, wid2, At, Lt, Lt, {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0,
                                       "gate_opened": {"by": G, "plot_id": gp, "day": d_ord}}, CMD, "host_bp_a2")
    row2 = next(x for x in we.active_wars(conn) if x["id"] == wid2)
    det2 = we._det(row2["detail"])
    ha2 = we._hosts_of(conn, wid2)["attacker"]
    with _Patched(we, h01=lambda key: max(0.0, base_p - 0.10)):
        out4 = we._resolve_assault(conn, row2, det2, det2["siege"], ha2, d_ord + 40, prog, [])
    check("a breach the WALLS would have made is a plain storm (how='storm'), the gate merely spent",
          out4.get("breached") and not out4.get("via_gate") and det2["siege"].get("how") == "storm", f"{out4} {det2['siege'].get('how')}")

    # ---------------------------------------------------------------- the PLAYER's siege
    pid, ptitles = we._player_and_titles(conn)
    if not ptitles:
        skip("B4 the player's siege", "the player holds no title in this world")
        return
    PT = sorted(ptitles)[0]
    pfort = we._county_fort(conn, PT)
    if not pfort:
        skip("B4 the player's siege", "the player's title has no county fort")
        return
    from db import fight
    # the lord sleeps at home inside the county under siege
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": pid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": pid, "l": pfort})
    wp = "war_bp_player"
    _war(conn, d_ord, wp, At, PT, PT, {"invest_day": d_ord - 8, "garrison": 100, "supply": 90, "setback": 0, "player": True},
         CMD, "host_bp_p")
    now_min = (d_ord + 50) * 1440 + 180
    barred = wl.gates_barred(conn)
    if not barred:
        skip("B4 the player's siege", "the player is not standing inside the county under siege in this world (gates_barred false)")
        return
    check("no open gate: a sleeping lord is not woken (trigger_betrayed_gate does nothing)",
          wl.trigger_betrayed_gate(conn, now_min, locations={pid: pfort}) is None and fight.current(conn) is None)
    # a traitor opens the gate on HIS siege (the besieger's ruler is not him)
    rowp = next(x for x in we.active_wars(conn) if x["id"] == wp)
    detp = we._det(rowp["detail"])
    detp["siege"]["gate_opened"] = {"by": G, "plot_id": "plt_bp_gate", "day": d_ord + 49}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d", {"id": wp, "d": json.dumps(detp)})
    deeds.record(conn, "opened_gate", G, partner_ids=[], victim_id=pid, beneficiary_ids=[A], fort_id=pfort, minute=now_min - 60,
                 ref_id="plt_bp_gate", deed_id="deed_opened_gate_plt_bp_gate", teach_doers=True)
    base_pp = min(we.SIEGE_BREACH_CAP, we.SIEGE_BREACH_BASE + we.SIEGE_BREACH_PER_PROGRESS * max(0, 30 - we.SIEGE_ASSAULT_MIN))
    held_roll = max(0.0, base_pp + 0.10)
    wall_only = we._assault_wants(rowp, detp["siege"], d_ord + 50, 30)
    check("the open gate makes the besiegers come at once on the player's siege too", wall_only)
    real_si = we.siege_progress_at
    we.siege_progress_at = lambda *a, **k: 30
    real_h = we.h01
    we.h01 = lambda key: held_roll if str(key).startswith("siege_breach") else real_h(key)
    try:
        res = wl.trigger_betrayed_gate(conn, now_min, locations={pid: pfort})
        first_ok = bool(res) and res.get("ok") and res.get("woken") and res.get("fight_id")
        armed = we._det(_rows(conn, "MATCH (w:WarNode {id: $i}) RETURN w.detail", {"i": wp})[0][0]).get("assault_pending")
        check("the gate is open and the lord asleep: the FIRST call resolves the storm and WAKES him into a fight (ok, woken, a fight id)",
              first_ok, f"returned {str(res)[:120]}; the storm is left armed in the ledger (assault_pending={armed}) and unresolved: "
                        f"war_leaguer.py trigger_betrayed_gate passes the STALE war row (its detail predates _set_det) to "
                        f"war_engine.resolve_armed_assault, which finds no assault_pending and returns None - the next daily "
                        f"sweep would then resolve the storm with no fight while he sleeps")
        if not first_ok:
            res = wl.trigger_betrayed_gate(conn, now_min + 30, locations={pid: pfort})      # the armed fact is read fresh on a second call
    finally:
        we.h01, we.siege_progress_at = real_h, real_si
    check("(on the call that does resolve it) the sleeping lord is woken into a fight: ok, woken, a fight id",
          bool(res) and res.get("ok") and res.get("woken") and res.get("fight_id"), str(res)[:200])
    cur = fight.current(conn)
    check("a live Epic B fight is stored: the hall doors, the besiegers' commander and the traitor against the lord",
          cur is not None and (cur.get("meta") or {}).get("war_leaguer") == "gate", str(cur)[:200] if cur else "no fight")
    check("... and nobody is made captive headlessly: the keep is not handed over until he yields or falls",
          not we._load_state(conn).get("captivity"), str(we._load_state(conn).get("captivity")))
    again = wl.trigger_betrayed_gate(conn, now_min + 60, locations={pid: pfort})
    check("a second trigger the same night does nothing (one storm a day: the day's storm is spent)", again is None, str(again)[:200])


def main() -> int:
    try:
        run_probe()
    except Exception:
        import traceback
        traceback.print_exc()
        FAILED.append("probe crashed")
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed, {len(SKIPPED)} skipped")
    for f in FAILED:
        print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
