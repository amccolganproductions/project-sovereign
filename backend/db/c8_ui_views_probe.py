"""C8 client pass: the READ-ONLY views the client's new surfaces read (no engine rule is changed by them).
  A. betray_views.offer_letter_view - a traitor's offer to the player: the unpaid preview keeps the proof sealed, the
     status turns with the answer (open -> spurned), a dead seller cannot be paid, a short purse greys Pay.
  B. betray_views.sell_options - whom the lord could sell to a rival lord: a soul he holds a secret on and whose name he
     knows, never the buyer himself, nothing for a buyer who holds no land.
  C. blackmail.player_leverage_view - a favour owed carries what it could be called in for (plots, motions).
  D. plot_schemes.target_intrigue_view - holds_seat; matters' ultimatum chip labels.
SOVEREIGN_NO_LLM=1."""
from __future__ import annotations

import datetime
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


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def run_probe() -> None:
    from db import betray_views as bv, blackmail, deeds, matters, name_knowledge, plots, plot_betray as pb, plot_schemes, risings as r
    from db import post_engine as pe
    from db import placeholder_generator as pg
    from db import probe_harness as ph
    from db import war_engine as we

    work = tempfile.mkdtemp(prefix="c8_ui_views_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        db, conn = ph.open_world(ph.fresh_world(work, src, "c8_ui_views_probe"))
        plots.ensure_schema(conn)
        deeds.ensure_schema(conn)
        pe.ensure_schema(conn)
        gd = ph.rows(conn, "MATCH (g:GameState) RETURN g.current_date")[0][0]
        t0 = gd.toordinal() * 1440 + 600
        adult = datetime.date(gd.year - 30, 3, 3)
        P = str(ph.rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id ASC LIMIT 1")[0][0])

        rulers = []
        for cid, h in sorted(r._holdings(conn).items()):
            if h["player"] or not h["titles"]:
                continue
            top = r.top_of(h["titles"])
            if top[1] == "Count" and len(h["titles"]) == 1 and we._county_fort(conn, top[0]):
                rulers.append((cid, top[0]))
        check("two NPC Counts with forts", len(rulers) >= 2)
        if len(rulers) < 2:
            return
        (L, Lt), (B, _Bt) = rulers[0], rulers[1]
        fortL = we._county_fort(conn, Lt)

        # ============================================================ A. the offer, as the letter card reads it
        S, S2, X = "ch_c8ui_s", "ch_c8ui_s2", "ch_c8ui_x"
        pg.insert_placeholder_chars(conn, [{"char_id": c, "name": f"probe {c[-2:]}", "dob": adult, "gender": "Male",
                                            "roles": ["Courtier"]} for c in (S, S2, X)])
        for c in (S, S2, X):
            _place(conn, c, fortL)
        for c in (S, S2):
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $l", {"c": c, "l": L})
        d1 = deeds.record(conn, "intimacy", L, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        for c in (S, S2):
            deeds.learn(conn, c, d1, "told", t0 - 4000, queue=False)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": L, "b": P})

        def offer_to_player(seller, minute):
            pid = pb.begin_betray(conn, seller, L, aim="sell_secrets", buyer_cid=P, now_min=minute)
            if not pid:
                return None, None
            conn.execute("MATCH (p:PlotNode {id: $id}) SET p.state = 'ripe'", {"id": pid})
            pb.set_letter_body(conn, pid, "drafted by the model")
            res = pb.strike_betray(conn, pid, minute + 100)
            return pid, (pe.load_letter(conn, res.get("letter_id") or "") if res.get("ok") else None)

        pid1, lt1 = offer_to_player(S, t0)
        check("an offer letter reaches the player", bool(lt1 and lt1.get("betray_offer")), str(lt1)[:300])
        if lt1:
            v = bv.offer_letter_view(conn, lt1, P)
            check("the view is open and priced", v and v["status"] == "open" and v["price_d"] > 0, str(v))
            check("an unpaid preview keeps the proof sealed", v and "secret_deed_ids" not in v and "intel_snap" not in v, str(v))
            bal = pb._balance(conn, ("char", P))
            check("the privy purse's Pay is greyed exactly when it is short",
                  v and v["purses"]["privy"]["can"] == (bal >= v["price_d"])
                  and (v["purses"]["privy"]["can"] or v["purses"]["privy"]["why"]), f"bal={bal} v={v}")
            check("both purses are offered, each with its own answer",
                  v and set(v["purses"]) == {"privy", "treasury"}
                  and v["can_pay"] == any(p["can"] for p in v["purses"].values()), str(v))
            conn.execute("MATCH (i:ItemNode {id: $id}) SET i.blob = $b",
                         {"id": lt1["id"], "b": __import__("json").dumps({**{k: x for k, x in lt1.items() if k != "id"},
                                                                          "state": "read"})})
            check("an opened offer is among the book's cards", lt1["id"] in bv.offer_views(conn, P),
                  str(list(bv.offer_views(conn, P))))
            check("no card for anyone but the addressee", bv.offer_letter_view(conn, lt1, L) is None)
            check("spurned, the card says so", pb.answer_offer(conn, lt1, P, "spurn", t0 + 200).get("ok")
                  and bv.offer_letter_view(conn, lt1, P)["status"] == "spurned")
        pid2, lt2 = offer_to_player(S2, t0 + 300)
        if lt2:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": S2})
            v2 = bv.offer_letter_view(conn, lt2, P)
            check("a dead seller cannot be paid", v2 and v2["seller_gone"] and not v2["can_pay"]
                  and "no one left" in v2["why_cannot_pay"], str(v2))
        else:
            check("a second offer for the dead-seller case", False, "no letter")

        # ============================================================ B. what the lord could sell
        deeds.learn(conn, P, d1, "told", t0 - 3000, queue=False)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:IS_RIVAL]->(b)", {"a": B, "b": L})
        name_knowledge.ensure_knows_name(conn, P, L, "probe", t0)
        opts = bv.sell_options(conn, P, B)
        row = next((o for o in opts if o["target_cid"] == L), None)
        check("the buyer's rival he holds a secret on is offered", row is not None and row["secrets"] >= 1
              and row["price_d"] == pb.price_for(row["secrets"], row["intel"]), str(opts))
        check("never the buyer himself", all(o["target_cid"] not in (B, P) for o in opts), str(opts))
        check("nothing to sell to a soul with no land", bv.sell_options(conn, P, X) == [])

        # ============================================================ C. a favour owed, and what it could be called in for
        st = blackmail.load_state(conn)
        st["favours"][f"{X}|{P}"] = {"bm_id": "bm_c8ui", "debtor": X, "creditor": P, "deed_id": d1, "day": t0 // 1440}
        blackmail.save_state(conn, st)
        fav = next((f for f in blackmail.player_leverage_view(conn, P)["favours"] if f["debtor"] == X), None)
        check("a favour owed carries its uses", fav is not None and isinstance(fav.get("plots"), list)
              and isinstance(fav.get("motions"), list), str(fav))

        # ============================================================ D. small reads
        check("a lord holds a seat", plot_schemes.target_intrigue_view(conn, P, L).get("holds_seat") is True)
        check("a courtier holds none", plot_schemes.target_intrigue_view(conn, P, X).get("holds_seat") is False)
        check("the ultimatum's chips read as the seat and the table",
              matters.VERB_LABELS.get("yield_crown") == "Yield the seat" and matters.VERB_LABELS.get("defy_council") == "Defy the table",
              str({k: matters.VERB_LABELS.get(k) for k in ("yield_crown", "defy_council")}))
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
