"""
offer_post_probe.py - C6b Part 8, 'Offer a post' end to end: a FILLED post offered to another soul goes
before the council and the docket; the chancellor's envoy suggestion and a finished envoy task are docket
cards; the spymaster's suggestion is a card.

  1. A filled post is offered: the handoff is staged, the holder stays, the docket shows the handoff card
     (a motion post_handoff, 'Let X keep the post' beside it).
  2. The table's FRAMING is the c6_opus_text section 4 text exactly; the outgoing holder who sits at the
     table "may speak for himself" (and only then).
  3. The table CARRIES it: the incumbent out, the offered soul in, office_handed_off minted, record settled,
     the card gone.
  4. The table REFUSES it: the record closes 'declined', the holder keeps the post, the card is gone.
  5. The lord WITHDRAWS it: closed 'withdrawn', the offered soul's regard of the lord falls 8, the holder stays.
  6. The chancellor's envoy suggestion is a card; 'Not this one' stamps the 15-day global and 30-day pair
     cooldowns; 'Offer the envoy post' asks the soul through the one Offer-a-post door.
  7. An envoy's finished task is a 'continue?' card ONLY once the report that says so was DELIVERED.
  8. The spymaster's suggestion is a card; 'Let it go' clears it.
  9. The auto-refill cutoff: the player's posts wait, his cook is refilled (constants of household_generator).

Run via:
  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe offer_post_probe
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
for p in (BACKEND, HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
import offers_api  # noqa: E402
import offers_probe as op  # noqa: E402  (its world copy and soul minter)
from db import (  # noqa: E402
    carriers,
    council_division as cdiv,
    diplomacy as dp,
    dungeon,
    finance_engine as fe,
    household_generator as hg,
    household_roles as hr,
    lieges,
    matters,
    name_knowledge,
    offer_eligibility as oe,
    offers,
    religion,
)

PASS = 0
FAIL = 0


def check(label, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}" + (f" ({detail})" if detail else ""))


def main():
    tmp, db_path = op._copy_world()
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        name_knowledge.ensure_schema(conn)
        religion.ensure_religions(conn)
        dp.configure(conn)
        dungeon.ensure_schema(conn)
        offers_api.configure(conn)

        today, today_ord = oe._norm_today(conn)
        pid = lieges.player_id(conn)
        p_fort = hr.fort_of(conn, pid)
        faith, _ = religion.religion_of(conn, pid)
        faith = faith or "rel_catholic"
        title = matters.lord_title(conn, pid)
        tid = title["id"] if title else ""
        n = [0]

        def mint(name, age=34, gender="Male", noble=True, roles=None):
            n[0] += 1
            return op._mint_char(conn, f"ch_opp_{n[0]:02d}", name, age, gender, today,
                                 is_noble=noble, roles=roles, loc_id=p_fort, faith_id=faith)

        def holder_of(key):
            return hr._staff_holder(conn, p_fort, key)[0]

        def cards():
            ms, _new, _ctx = matters.build(conn, pid, write=False)
            return {m["id"]: m for m in ms}

        def opinion(a, b):
            r = conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                             "RETURN o.score", {"a": a, "b": b})
            return int(r.get_next()[0]) if r.has_next() else 0

        def fill(key, who):
            """Seat `who` in the staff post `key` (vacating whoever held it)."""
            old = holder_of(key)
            if old and old != who:
                hr._strip_staff_titles(conn, old)
            r = hr.appoint_post(conn, pid, who, f"staff:{key}", today_ord)
            return r

        keys = ["physician", "jester", "tutor", "falconer", "huntsman", "advisor"]

        # ------------------------------------------------ 1. a filled post is offered
        print("\n--- 1. a filled post becomes a handoff card ---")
        a = mint("Aldred the Learned")
        r = fill(keys[0], a)
        check("the first holder is seated", r.get("ok") and holder_of(keys[0]) == a, str(r)[:200])
        b = mint("Berengar the Clerk")
        r = offers.make(conn, pid, b, "household_service", {"post": f"staff:{keys[0]}"}, "parley", today_ord)
        hos = hr.open_handoffs(conn, pid)
        check("the offer of a filled post stages a handoff and the holder stays",
              hos and holder_of(keys[0]) == a, str(r)[:300])
        hid = hos[0]["id"] if hos else ""
        cs = cards()
        card = cs.get(f"handoff:{hid}")
        check("the docket shows the handoff card (kind post_handoff, source household, motion post_handoff)",
              card and card["kind"] == "post_handoff" and card["source"] == "household"
              and (card["motion"] or {}).get("kind") == "post_handoff"
              and card["motion"]["args"]["handoff_id"] == hid, str(card)[:300])
        vids = [v["id"] for v in (card or {}).get("verbs", [])]
        check("its verbs: put to the council, and let the holder keep the post",
              "table" in vids and "withdraw_handoff" in vids, str(vids))
        wd = next((v for v in (card or {}).get("verbs", []) if v["id"] == "withdraw_handoff"), {})
        check("the withdraw verb is named for the incumbent",
              (card or {}).get("verbs") and "keep the post" in wd.get("label", "")
              and matters._label_of(conn, pid, a) in wd.get("label", ""), str(wd))
        check("the motion is the chancellor's seat's and is a known motion kind",
              cdiv.MOTION_SEAT.get("post_handoff") == "chancellor"
              and "post_handoff" in __import__("db.finance_sweep", fromlist=["x"]).MOTION_KINDS)

        # ------------------------------------------------ 2. the framing
        print("\n--- 2. the table's framing is the Opus text ---")
        spec = {"kind": "post_handoff", "args": dict(card["motion"]["args"])} if card else {}
        out_n = matters._label_of(conn, pid, a)
        in_n = matters._label_of(conn, pid, b)
        post_label = str(hos[0]["post_detail"].get("label") or "the post")
        post_words = "the " + post_label[:1].lower() + post_label[1:]
        base = (f"The lord would put {in_n} in {out_n}'s place as {post_words}. Weigh it at the table as "
                f"yourselves: {out_n}'s service, skill and friendships against {in_n}'s fitness, and the "
                f"lord's will.")
        got = cdiv.table_facts(conn, spec)
        check("the framing is the text exactly (outgoing not at the table: no defence sentence)",
              got == base, got + " || " + base)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": a, "p": pid})
        got = cdiv.table_facts(conn, spec)
        check("the outgoing holder who sits among the councillors 'may speak for himself'",
              got == base + f" {out_n} sits among you and may speak for himself.", got)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": a})

        # ------------------------------------------------ 3. the table carries it
        print("\n--- 3. the table carries it ---")
        witness = mint("Wystan the Councillor")
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $p", {"c": witness, "p": pid})
        res = cdiv.settle_fiscal_ex(conn, pid, tid, spec, True, "council", seated=[witness])
        hf = hr.get_handoff(conn, hid) or {}
        deeds = op.we._rows(conn, "MATCH (d:Deed) WHERE d.kind = 'office_handed_off' RETURN d.id")
        check("carried: the offered soul sits, the old holder is out, the record is settled",
              res.get("ok") and holder_of(keys[0]) == b and hf.get("state") == "settled"
              and not hr.open_handoffs(conn, pid), str(res) + str(hf)[:200])
        check("office_handed_off is minted", bool(deeds), str(deeds))
        check("the card is gone from the docket", f"handoff:{hid}" not in cards())

        # ------------------------------------------------ 4. the table refuses it
        print("\n--- 4. the table refuses it ---")
        c = mint("Cuthbert the Scribe")
        fill(keys[1], c)
        d = mint("Dunstan the Hopeful")
        offers.make(conn, pid, d, "household_service", {"post": f"staff:{keys[1]}"}, "parley", today_ord)
        h2 = next((h for h in hr.open_handoffs(conn, pid) if h["post_key"] == f"staff:{keys[1]}"), None)
        check("a second filled post is promised", h2 is not None)
        spec2 = {"kind": "post_handoff", "args": {"handoff_id": h2["id"]}} if h2 else {}
        res = cdiv.settle_fiscal_ex(conn, pid, tid, spec2, False, "council", seated=[witness])
        check("refused by the table: closed 'declined', the holder keeps the post, the card is gone",
              (hr.get_handoff(conn, h2["id"]) or {}).get("state") == "declined"
              and holder_of(keys[1]) == c and f"handoff:{h2['id']}" not in cards(), str(res))

        # ------------------------------------------------ 5. the lord withdraws it
        print("\n--- 5. the lord lets the holder keep the post ---")
        e = mint("Eadwig the Steward-in-waiting")
        fill(keys[2], e)
        f = mint("Fulk the Eager")
        offers.make(conn, pid, f, "household_service", {"post": f"staff:{keys[2]}"}, "parley", today_ord)
        h3 = next((h for h in hr.open_handoffs(conn, pid) if h["post_key"] == f"staff:{keys[2]}"), None)
        before = opinion(f, pid)
        r = matters.act(conn, pid, f"handoff:{h3['id']}", "withdraw_handoff", {}) if h3 else {}
        check("withdrawn: closed 'withdrawn', the holder stays, the offered soul thinks 8 the worse of the lord",
              r.get("ok") and (hr.get_handoff(conn, h3["id"]) or {}).get("state") == "withdrawn"
              and holder_of(keys[2]) == e and opinion(f, pid) == before - 8,
              f"{r} {before}->{opinion(f, pid)}")
        check("...and the card is gone, a second withdrawal is refused",
              f"handoff:{h3['id']}" not in cards()
              and not matters.act(conn, pid, f"handoff:{h3['id']}", "withdraw_handoff", {}).get("ok"))

        # ------------------------------------------------ 6. the chancellor's envoy suggestion
        print("\n--- 6. the chancellor's envoy suggestion ---")
        cand = mint("Godric the Envoy-to-be")
        envp = next((p for p in hr.eligible_posts_for(conn, pid, cand, today) if p["family"] == "envoy"), None)
        check("a noble soul is offered the envoy post with a court to go to", envp is not None
              and envp.get("target_tids"), str(envp))
        if envp:
            etid = envp["target_tids"][0]
            chan = mint("Cenwulf the Chancellor")

            def seed(sid):
                def fn(st):
                    ce = dp._ce(st)
                    ce["open"] = {"id": sid, "chancellor_cid": chan, "candidate_cid": cand,
                                  "target_tid": etid, "task": "improve_relations",
                                  "created_day": today_ord, "expires_day": today_ord + 21}
                dp.edit(conn, fn)
            seed("envsug_probe1")
            card = cards().get("envoy_suggest:envsug_probe1")
            vids = [v["id"] for v in (card or {}).get("verbs", [])]
            check("the suggestion is a card with 'Offer the envoy post' and 'Not this one'",
                  card and card["source"] == "envoys" and "envoy_offer" in vids and "envoy_decline" in vids
                  and [v["label"] for v in card["verbs"] if v["id"] == "envoy_offer"] == ["Offer the envoy post"]
                  and [v["label"] for v in card["verbs"] if v["id"] == "envoy_decline"] == ["Not this one"],
                  str(card)[:300])
            r = matters.act(conn, pid, "envoy_suggest:envsug_probe1", "envoy_decline", {})
            ce = dp._ce(dp.load_state(conn))
            check("'Not this one': closed, 15-day global and 30-day pair cooldowns",
                  r.get("ok") and not ce.get("open") and ce["global_until"] == today_ord + 15
                  and ce["cooldowns"].get(f"{cand}|{etid}") == today_ord + 30, f"{r} {ce}")
            seed("envsug_probe2")
            r = matters.act(conn, pid, "envoy_suggest:envsug_probe2", "envoy_offer", {})
            ce = dp._ce(dp.load_state(conn))
            check("'Offer the envoy post' asks the soul through the Offer-a-post door; the suggestion closes",
                  r.get("ok") and not ce.get("open") and ce["cooldowns"].get(f"{cand}|{etid}"), str(r)[:300])

        # ------------------------------------------------ 7. an envoy awaiting leave, news not yet arrived
        print("\n--- 7. a finished task is a card only once its report is delivered ---")
        envs = dp.envoys_of(conn, pid)
        if not envs:
            ec = mint("Hereward the Envoy")
            ep = next((p for p in hr.eligible_posts_for(conn, pid, ec, today) if p["family"] == "envoy"), None)
            if ep:
                hr.appoint_post(conn, pid, ec, ep, today_ord)
            envs = dp.envoys_of(conn, pid)
        if envs:
            ev = envs[0]
            eid = ev["id"]

            def mark(st):
                e_ = dp._envoys(st)[eid]
                e_["awaiting_continue"] = True
                e_["awaiting_since"] = today_ord
                e_["await_until"] = today_ord + 30
                e_["task"] = "improve_relations"
            dp.edit(conn, mark)
            check("an envoy awaiting leave whose report has not arrived has NO card (speed of word)",
                  f"envoy_continue:{eid}" not in cards())
            item = carriers.dispatch_report(
                conn, kind="envoy_task", source_kind="envoy", source_cid=ev["cid"], viewer_cid=pid,
                recipient_cid=pid, from_fort=ev.get("dest_fort") or p_fort, to_fort=p_fort,
                sent_day=today_ord, payload={"facts": ["a plain fact"], "task_result": {
                    "task": "improve_relations", "outcome": "success", "await_continue": True,
                    "envoy_id": eid}})
            check("a report still riding gives no card", f"envoy_continue:{eid}" not in cards(),
                  str(item)[:200])
            carriers.commit_carrier(conn, item["id"], pid, how="told", day_ord=today_ord)
            card = cards().get(f"envoy_continue:{eid}")
            vids = [v["id"] for v in (card or {}).get("verbs", [])]
            check("delivered (the lord has the news): the 'continue?' card appears",
                  card and "envoy_continue" in vids and "envoy_polite" in vids, str(card)[:300])
            r = matters.act(conn, pid, f"envoy_continue:{eid}", "envoy_continue", {})
            check("'Press on' answers the envoy through diplomacy.continue_envoy_task (the order rides)",
                  r.get("ok") and not dp._envoys(dp.load_state(conn))[eid].get("awaiting_continue"),
                  str(r)[:300])
        else:
            check("an envoy could be posted for the continue-card check", False, "no envoy post open")

        # ------------------------------------------------ 8. the spymaster's suggestion
        print("\n--- 8. the spymaster's suggestion ---")
        spy = mint("Ivo the Quiet")
        st = fe._load_state(conn)
        st.setdefault("spy_suggestions", {})[pid] = {"open_cid": spy, "raised_day": today_ord,
                                                      "cooldown_until": 0}
        fe._save_state(conn, st)
        card = cards().get(f"spy_suggest:{spy}")
        vids = [v["id"] for v in (card or {}).get("verbs", [])]
        check("the suggestion is a spies card with 'Take into the spy staff' and 'Let it go'",
              card and card["source"] == "spies" and "appoint_spy" in vids and "let_it_go" in vids,
              str(card)[:300])
        r = matters.act(conn, pid, f"spy_suggest:{spy}", "let_it_go", {})
        check("'Let it go' clears the suggestion",
              r.get("ok") and not (fe._load_state(conn).get("spy_suggestions", {}).get(pid) or {}).get("open_cid"),
              str(r))

        # ------------------------------------------------ 9. the auto-refill cutoff
        print("\n--- 9. the player's posts wait; his servants are refilled ---")
        check("the cook is refilled; physician, jester, herald and castellan wait",
              "cook" in hg.SERVANT_AUTO_REFILL_ROLES
              and not ({"physician", "jester", "herald", "castellan"} & set(hg.SERVANT_AUTO_REFILL_ROLES))
              and {"physician", "jester"} <= set(hg.PLAYER_WAIT_POST_ROLES),
              str(sorted(hg.SERVANT_AUTO_REFILL_ROLES)))
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print(f"\n{PASS} passed, {FAIL} failed")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
