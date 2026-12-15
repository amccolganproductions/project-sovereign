"""Self-check for Epic C phase C7 Part 1: the one-store blackmail engine (db/blackmail.py).
Not the final probe (Part 6 writes blackmail_probe): this guards the core contract on a pristine world copy.
A secret deed a soul KNOWS is leverage; a demand stays open until answered; comply pays through purse.transfer and
leaves KNOWS_DEED untouched; a repeat demand is allowed; a refusal exposes the deed by word to the one it hurts;
a letter demand moves no coin before the reply lands; death purges the ledger. SOVEREIGN_NO_LLM=1."""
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
    if cond:
        PASSED.append(name)
        print(f"PASS {name}")
    else:
        FAILED.append(name)
        print(f"FAIL {name}" + (f" - {detail}" if detail else ""))


def _place(conn, cid, loc):
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc})


def run_probe() -> None:
    from db import blackmail, deeds, drama_engine, plots, post_engine as pe, purse
    from db import placeholder_generator as pg
    from db import probe_harness as ph

    work = tempfile.mkdtemp(prefix="blackmail_core_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db(_BACKEND)
        if not os.path.exists(src):
            check("source world exists", False, f"missing {src}")
            return
        db, conn = ph.open_world(ph.fresh_world(work, src, "blackmail_core_probe"))
        deeds.ensure_schema(conn)
        plots.ensure_schema(conn)
        pe.ensure_schema(conn)
        blackmail.ensure_schema(conn)
        ph.assert_single_identity()

        forts = [str(r[0]) for r in ph.rows(conn, "MATCH (f:LocationNode) WHERE f.type = 'Fortification' "
                                                  "RETURN f.id ORDER BY f.id ASC LIMIT 3")]
        if len(forts) < 2:
            check("world has two forts", False, str(forts))
            return
        A, B = forts[0], forts[1]
        g_date, _ = drama_engine.game_clock(conn)
        yr = int((g_date or datetime.date(1066, 9, 15)).year)
        adult = datetime.date(yr - 30, 3, 3)
        t0 = drama_engine.now_abs(conn) or 561_000_000
        names = {"k": "Holder", "t": "Pressed", "x": "Lover", "sp": "Spouse", "far": "Faraway"}
        ids = {k: f"ch_bmc_{k}" for k in names}
        pg.insert_placeholder_chars(conn, [{"char_id": ids[k], "name": f"probe {n}", "dob": adult,
                                            "gender": "Female" if k in ("x", "sp") else "Male",
                                            "roles": ["Courtier"]} for k, n in names.items()])
        for k in ids:
            _place(conn, ids[k], B if k == "far" else A)
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                     {"a": ids["t"], "b": ids["sp"]})
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO]->(b)",
                     {"a": ids["sp"], "b": ids["t"]})
        K, T, X, SP, FAR = ids["k"], ids["t"], ids["x"], ids["sp"], ids["far"]
        purse.transfer(conn, None, ("char", T), 400, "probe_seed")
        purse.transfer(conn, None, ("char", FAR), 400, "probe_seed")

        # ---- leverage is KNOWS_DEED
        did = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 5000)
        check("the affair was recorded", bool(did))
        check("a soul who knows nothing holds nothing", blackmail.blackmailable_deeds(conn, K) == [])
        deeds.learn(conn, K, did, "told", t0 - 4000, queue=False)
        held = blackmail.blackmailable_deeds(conn, K)
        check("a secret he KNOWS is leverage over its doers, not over the lover's... both doers",
              {h["target_cid"] for h in held} == {T, X} and all(h["deed_id"] == did for h in held), str(held))
        check("a doer holds no leverage over his own deed", blackmail.blackmailable_deeds(conn, T) == [])

        # ---- FIX-A: a tale exposed names its target; an NPC stakes nothing on a doubt
        tale = "deed_bmc_tale"
        conn.execute(
            "CREATE (:Deed {id: $id, kind: 'theft', place_id: '', fort_id: $f, county_id: '', "
            "minute: $m, since_year: 0, ongoing: false, crime_key: 'theft', forum: 'secular', "
            "victim_id: $v, severity: 3, facts: '', ref_id: '', punishment: '', absolved: false, "
            "absolved_by: '', origin: 'slander', text: '', since_text: '', end_minute: 0, "
            "part_of: '', rumour: true, rumour_of: '', rumour_origin: 'invented', rumour_by: ''})",
            {"id": tale, "f": A, "m": t0 - 4500, "v": FAR})
        conn.execute("MATCH (c:Character {id: $c}), (d:Deed {id: $d}) "
                     "CREATE (c)-[:ALLEGED_IN {role: 'actor', text: ''}]->(d)", {"c": T, "d": tale})
        plain_t = blackmail.deed_witness_plain(conn, deeds.get(conn, tale))
        check("a tale exposed names its alleged doer, as a true deed does (no 'someone')",
              "probe pressed" in plain_t.lower() and "someone" not in plain_t.lower(), plain_t)
        deeds.learn(conn, K, tale, "told", t0 - 4400, queue=False, belief="heard")
        doubt = [h for h in blackmail.blackmailable_deeds(conn, K) if h["deed_id"] == tale]
        deeds.set_belief(conn, K, tale, "believed", minute=t0 - 4390)
        sure = [h for h in blackmail.blackmailable_deeds(conn, K) if h["deed_id"] == tale]
        check("an NPC presses no tale he only half-believes ('heard'); believed, he may",
              doubt == [] and bool(sure), f"doubt={doubt}, sure={sure}")
        conn.execute("MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) DELETE r",
                     {"c": K, "d": tale})
        opts = blackmail.demand_options(conn, K, T, did)
        check("demand_options gives the four-kind shape", all(k in opts for k in ("coin", "silence", "vote", "favour"))
              and opts["coin"]["tiers"][1] == opts["coin"]["recommended"] and opts["favour"]["options"], str(opts)[:300])

        # ---- an open demand stays open; comply pays through the purse and leaves the secret
        res = blackmail.open_demand(conn, K, T, did, "coin", via="in_person", now_min=t0, amount=60)
        check("a coin demand opens", res.get("ok") and res["demand"]["status"] == "open", str(res))
        bm = res["demand"]["id"]
        check("a second demand to the same soul is refused while one stands",
              not blackmail.open_demand(conn, K, T, did, "coin", via="in_person", now_min=t0 + 1, amount=5).get("ok"))
        check("the demand has reached the pressed one", [v["id"] for v in blackmail.open_demands_on(conn, T)] == [bm])
        tk, kk = int(purse.balance(conn, ("char", T))), int(purse.balance(conn, ("char", K)))
        op0 = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": T, "b": K})
        out = blackmail.settle_response(conn, bm, "comply", t0 + 10)
        check("comply settles", out.get("ok") and out["status"] == "complied", str(out))
        check("the coin moved exactly through the purse",
              int(purse.balance(conn, ("char", T))) == tk - 60 and int(purse.balance(conn, ("char", K))) == kk + 60)
        check("paying does NOT erase the secret", any(h["deed_id"] == did for h in blackmail.blackmailable_deeds(conn, K, T)))
        op1 = ph.rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score", {"a": T, "b": K})
        check("the payment bred bitterness", op1 and (not op0 or int(op1[0][0]) < int(op0[0][0])), f"{op0} {op1}")
        check("an answered demand is not settled twice", not blackmail.settle_response(conn, bm, "refuse", t0 + 11).get("ok"))

        # ---- a repeat demand is allowed (no cap), and a refusal exposes by word to the one it hurts
        res2 = blackmail.open_demand(conn, K, T, did, "coin", via="in_person", now_min=t0 + 100, amount=60)
        check("a repeat demand is allowed and counted", res2.get("ok") and res2["demand"]["extort_n"] == 2, str(res2))
        check("the spouse does not yet know", not ph.rows(conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id",
                                                          {"c": SP, "d": did}))
        out2 = blackmail.settle_response(conn, res2["demand"]["id"], "refuse", t0 + 110)
        check("a refusal settles and exposes the betrayed spouse (here, by word)",
              out2.get("ok") and out2["status"] == "refused" and ph.rows(
                  conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": SP, "d": did}), str(out2))
        check("the refusal made them rivals", ph.rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN a.id",
                                                      {"a": T, "b": K}))

        # ---- a demand by LETTER moves no coin before the reply lands
        did2 = deeds.record(conn, "intimacy", T, partner_ids=[X], facts=["married_other"], minute=t0 - 3000)
        deeds.learn(conn, FAR, did2, "told", t0 + 200, queue=False)
        res3 = blackmail.open_demand(conn, FAR, T, did2, "coin", via="letter", now_min=t0 + 200, amount=50, status="in_flight")
        check("a letter demand is in flight, not on the docket", res3.get("ok") and not blackmail.open_demands_on(conn, T), str(res3) + str(did2) + str(blackmail.blackmailable_deeds(conn, FAR)))
        lid = blackmail.send_demand_letter(conn, res3["demand"], t0 + 200)
        lt = pe.load_letter(conn, lid) if lid else None
        check("the demand letter is minted signed, tagged, carrying no knowledge of the secret to the road",
              lt and lt["signed"] and lt["blackmail_demand"] == res3["demand"]["id"] and "deed_ids" not in lt, str(lt)[:200])
        fb, tb = int(purse.balance(conn, ("char", FAR))), int(purse.balance(conn, ("char", T)))
        real_rule = blackmail.npc_decide_response
        blackmail.npc_decide_response = lambda c, r: "comply"      # pin the keyed rule: this section tests the road
        try:
            out_l = blackmail.on_letter(conn, lt, T, t0 + 3000)
        finally:
            blackmail.npc_decide_response = real_rule
        d3 = blackmail.get_demand(conn, res3["demand"]["id"])
        check("the letter reaching an NPC addressee opens the demand and he answers: the reply rides, NO coin yet",
              out_l and out_l["event"] == "opened" and d3["status"] == "reply_in_flight" and d3["reply_letter_id"]
              and int(purse.balance(conn, ("char", FAR))) == fb and int(purse.balance(conn, ("char", T))) == tb, str(d3))
        rl = pe.load_letter(conn, d3["reply_letter_id"])
        check("the reply letter is signed and tagged", rl["signed"] and rl["blackmail_reply"] == d3["id"])
        blackmail.on_letter(conn, rl, FAR, t0 + 6000)
        check("the coin lands only when the reply is delivered",
              blackmail.get_demand(conn, d3["id"])["status"] == "complied"
              and int(purse.balance(conn, ("char", FAR))) == fb + 50)

        # ---- the overheard / found demand is itself a deed
        eid = blackmail.record_extorted(conn, blackmail.get_demand(conn, d3["id"]), learners=[SP], now_min=t0 + 6100)
        e = deeds.get(conn, eid) if eid else None
        check("an overheard demand is the 'extorted' deed (crime extortion)", e and e["kind"] == "extorted"
              and e["crime_key"] == "extortion" and e["victim_id"] == T, str(e))

        # ---- the daily pass is cursor-guarded and idempotent
        day = (t0 // 1440) + 5
        blackmail.daily_pass(conn, day, [])
        s1 = blackmail.load_state(conn)
        blackmail.daily_pass(conn, day, [])
        check("daily_pass is cursor-guarded", s1["cursor_day"] == day and blackmail.load_state(conn) == s1)

        # ---- catch-up equivalence: a jump replays EVERY missed day from the cursor (review blocker)
        seen_days: list[int] = []
        _orig_a = blackmail._step_a

        def _spy_a(c_, st_, today_, now_min_):
            seen_days.append(int(today_))
            return _orig_a(c_, st_, today_, now_min_)
        blackmail._step_a = _spy_a
        try:
            blackmail.daily_pass(conn, day + 4, [])
        finally:
            blackmail._step_a = _orig_a
        check("daily_pass replays every missed day from its cursor",
              seen_days == [day + 1, day + 2, day + 3, day + 4]
              and blackmail.load_state(conn)["cursor_day"] == day + 4 and blackmail._REPLAY["day"] == 0,
              str(seen_days))

        # ---- favours are redeemable (ruling c7.2 A): a supporter for the creditor's plot, no second toll
        pl = plots.create_plot(conn, kind="undermine", aim="slander", leader_id=K, target_id=FAR, court_id=A,
                               started_min=t0, ripe_min=t0 + 99999, detail={"c2_plot": True, "refused": [], "leaks": 0},
                               record_deed=True)
        check("a plot for the favour test is led by the creditor", bool(pl))
        st_f = blackmail.load_state(conn)
        st_f["favours"][f"{T}|{K}"] = {"bm_id": "bm_probe_f", "debtor": T, "creditor": K, "deed_id": "", "day": day}
        st_f["favours"][f"{SP}|{K}"] = {"bm_id": "bm_probe_f2", "debtor": SP, "creditor": K, "deed_id": "", "day": day}
        blackmail.save_state(conn, st_f)
        bal_k = purse.balance(conn, ("char", K))
        op_before = blackmail._score(conn, "OPINION_OF", T, K)
        r1 = blackmail.redeem_favour(conn, K, T, now_min=t0 + 8000, plot_id=pl)
        check("redeem_favour makes the debtor a supporter and spends the favour",
              r1.get("ok") and r1.get("what") == "plot"
              and any(m["cid"] == T for m in plots.members_of(conn, pl))
              and f"{T}|{K}" not in blackmail.load_state(conn)["favours"], str(r1))
        check("redeeming a favour charges no second toll",
              blackmail._score(conn, "OPINION_OF", T, K) == op_before and purse.balance(conn, ("char", K)) == bal_k)
        check("a spent favour cannot be called twice",
              not blackmail.redeem_favour(conn, K, T, now_min=t0 + 8100, plot_id=pl).get("ok"))
        check("a vote favour for a motion not on any council agenda is refused",
              not blackmail.redeem_favour(conn, K, SP, now_min=t0 + 8100, title_id="t_none", motion_key="nope").get("ok"))
        # the NPC creditor calls it in by a keyed rule (NPC parity), within a season of days
        for d_ in range(day + 5, day + 400):
            blackmail._step_favours(conn, d_, d_ * 1440 + 480)
            if f"{SP}|{K}" not in blackmail.load_state(conn)["favours"]:
                break
        check("an NPC creditor calls an owed favour in for his plot (keyed)",
              any(m["cid"] == SP for m in plots.members_of(conn, pl))
              and f"{SP}|{K}" not in blackmail.load_state(conn)["favours"])

        # ---- death purges the ledger
        did3 = deeds.record(conn, "intimacy", X, partner_ids=[T], facts=["married_other"], minute=t0 - 2000)
        deeds.learn(conn, K, did3, "told", t0 + 6900, queue=False)
        dd = blackmail.open_demand(conn, K, X, did3, "favour", via="in_person", now_min=t0 + 7000)
        check("a favour demand opens", dd.get("ok"), str(dd))
        blackmail.on_character_death(conn, K)
        s2 = blackmail.load_state(conn)
        check("a dead blackmailer's demands lapse and his holds die with him",
              all(r["status"] not in blackmail.UNRESOLVED for r in s2["demands"].values() if K in (r["from_cid"], r["to_cid"]))
              and not any(K in (h["knower"], h["target"]) for h in s2["holds"].values()), str(s2)[:600])
    finally:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        try:
            if db is not None:
                db.close()
        except Exception:
            pass
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    run_probe()
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:", FAILED)
        sys.exit(1)
    sys.exit(0)
