"""
matter_fixes_probe.py - bf1104-b: the docket's officer cards and petitions, as the player met them.

Checks (each skips with a message only when the world truly lacks the case):
  1  an attendant (service title) named envoy is a reassignment: offer eligibility lets
     detail.post == 'envoy' through (and still refuses the plain household_service);
     every envoy_candidates soul passes the very check 'Offer' makes.
  2  a spy suggestion whose soul became a councillor shows no card, the tick retires it, and
     'appoint_spy' from the DOCKET-shaped matter (field only in ref) never says 'cannot be taken'
     for a soul who can be taken; for one who cannot, the card is withdrawn, not stuck.
  3  petitions.eligible(kind='advancement') refuses a soul with a household post / a council seat
     (bf1104c: NOT a bare courtier who merely lives at the keep) and leaves the plain petition
     kinds alone; still_valid lapses an advancement petition once its soul is of the household
     and an officer petition once he no longer holds the seat it was about; span_choice.menu_for
     does not offer seek_advancement to such a soul; span_pursuits._queue_petition writes no
     Chronicle line for a petition the store refused; word._petition_letter_void cancels a
     petition letter whose petition no longer stands.
  4  no hall_case card in group 'heard' on the docket.
  5  the spy card names its soul (true name), never 'a name unknown to you'; the raise teaches
     nothing; the lord's learning of the card (hold released) teaches KNOWS_NAME and never HAS_MET; the Known circle lists a KNOWS_NAME-only soul as unmet.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe matter_fixes_probe
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
os.environ.setdefault("SOVEREIGN_ACCOST_P", "0")
os.environ.setdefault("SOVEREIGN_INTRO_DONE", "1")

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def skip(name, why):
    print(f"SKIP {name} - {why}", flush=True)


def main_():
    import main as m
    from db import (diplomacy, household_roles, matters, name_knowledge, offer_eligibility, petitions,
                    spy_staff)
    from db import finance_engine as fe

    conn = m.conn
    pid = diplomacy.player_id(conn)
    day = diplomacy._today(conn)
    ctx = {"today": day, "title_id": ""}

    def rows(q, p=None):
        r = conn.execute(q, p or {})
        out = []
        while r.has_next():
            out.append(r.get_next())
        return out

    def has_met(a, b):
        return bool(rows("MATCH (a:Character {id: $a})-[:HAS_MET]-(b:Character {id: $b}) RETURN a.id",
                         {"a": a, "b": b}))

    def drop_knows(a, b):
        conn.execute("MATCH (a:Character {id: $a})-[r:KNOWS_NAME]->(b:Character {id: $b}) DELETE r",
                     {"a": a, "b": b})

    # ---------------------------------------------------------------- 1 envoy
    pool = diplomacy.envoy_candidates(conn, pid, check_offers=False)
    if not pool:
        skip("1.x envoy", "no hall soul in the envoy pools on this world")
    else:
        cid = pool[0]["cid"]
        post_any = diplomacy.envoy_post_for(conn, pid, cid)
        roles = rows("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})[0][0] or []
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": cid, "r": list(roles) + ["Companion"]})
        plain = offer_eligibility.one(conn, pid, cid, "household_service")
        envoy = offer_eligibility.one(conn, pid, cid, "household_service", detail={"post": "envoy"})
        if "service" in str(plain.get("reason") or "").lower() and post_any is not None:
            check("1.1 an attendant named envoy is allowed (a reassignment)", envoy.get("ok") is True,
                  str(envoy))
            check("1.2 the plain household_service ask still refuses him", plain.get("ok") is False)
            check("1.3 the envoy post rides the eligibility detail",
                  any(p.get("family") == "envoy" for p in (envoy.get("detail") or {}).get("posts") or []),
                  str(envoy))
        else:
            skip("1.1-1.3", f"premise not met on this world: plain={plain.get('reason')!r}, "
                            f"court open={post_any is not None}")
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": cid, "r": list(roles)})
        bad = []
        for c in diplomacy.envoy_candidates(conn, pid, check_offers=True):
            el = offer_eligibility.one(conn, pid, c["cid"], "household_service", detail={"post": "envoy"})
            if not el.get("ok"):
                bad.append((c["cid"], el.get("reason")))
        check("1.4 envoy_candidates suggests no one 'Offer' would refuse", not bad, str(bad))

        # 1.5 the envoy card names the soul, and its verb is disabled when the door would refuse
        tid_row = rows("MATCH (t:TitleNode) RETURN t.id ORDER BY t.id")
        if tid_row:
            stt = diplomacy.load_state(conn)
            stt.setdefault("chancellor_envoy", {})["open"] = {
                "id": "envsug_probe", "chancellor_cid": "", "candidate_cid": cid,
                "target_tid": tid_row[0][0], "task": "improve_relations", "created_day": day,
                "expires_day": day + 21}
            diplomacy.save_state(conn, stt)
            em = next((x for x in matters._adapt_envoys(conn, pid, ctx) if x["kind"] == "envoy_suggest"), None)
            nm = rows("MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})[0][0]
            check("1.5 the envoy card names the soul and what for",
                  em is not None and nm in em["line"] and "unknown to you" not in em["line"]
                  and "court of" in em["line"], str(em and em["line"]))
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = 'probe_council'", {"c": cid})
            em2 = next((x for x in matters._adapt_envoys(conn, pid, ctx) if x["kind"] == "envoy_suggest"), None)
            offer = next((v for v in (em2 or {}).get("_extra", []) if v[0] == "envoy_offer"), None)
            check("1.6 a candidate who became a councillor: 'Offer' is disabled with the door's reason",
                  offer is not None and offer[1] is False and bool(offer[2]), str(offer))
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''", {"c": cid})

    # ------------------------------------------------------------------ 2 spy
    state = spy_staff._ensure(fe._load_state(conn))
    cands = [c for c in spy_staff.agent_candidates(conn, pid, state) if not c["on_roster"]]
    if len(cands) < 2:
        skip("2.x spy card", "fewer than two spy candidates in the lord's seat")
    else:
        a, b = cands[0], cands[1]
        sug = state["spy_suggestions"].setdefault(pid, {"open_cid": "", "raised_day": 0, "cooldown_until": 0})
        sug.update({"open_cid": a["cid"], "raised_day": day, "cooldown_until": 0})
        fe._save_state(conn, state)
        cards = spy_staff.matter_cards(conn, pid, day)
        card = next((c for c in cards if c["kind"] == "spy_suggest"), None)
        check("2.0 a standing suggestion shows its card", card is not None)
        adapted = matters._adapt_spies(conn, pid, ctx)
        mat = next((x for x in adapted if x["kind"] == "spy_suggest"), None)
        if mat is not None:
            check("5.1 the spy card names its soul by his true name",
                  bool(a["name"]) and a["name"] in mat["line"] and "unknown to you" not in mat["line"],
                  mat["line"])
            check("5.2 the docket matter carries subject_cid in ref only (the shape act_matter gets)",
                  "subject_cid" not in mat and mat["ref"].get("subject_cid") == a["cid"], str(mat["ref"]))
        # council seat -> no card, and the tick retires it
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = 'probe_council'", {"c": a["cid"]})
        check("2.1 a soul who can no longer be taken shows no card",
              not [c for c in spy_staff.matter_cards(conn, pid, day) if c["kind"] == "spy_suggest"])
        state = spy_staff._ensure(fe._load_state(conn))
        state["spy_suggestions"][pid]["cooldown_until"] = day + 999      # retire only, raise nothing
        spy_staff._tick_suggestions(conn, state, day, pid)
        check("2.2 the tick retires the stale suggestion",
              (state["spy_suggestions"][pid].get("open_cid") or "") == "")
        # act on a stale docket card: withdrawn, not stuck
        state["spy_suggestions"][pid].update({"open_cid": a["cid"], "cooldown_until": 0})
        fe._save_state(conn, state)
        docket_shape = {"kind": "spy_suggest", "ref": {"subject_cid": a["cid"]}}
        res = spy_staff.act_matter(conn, pid, docket_shape, "appoint_spy", {}, day)
        st2 = spy_staff._ensure(fe._load_state(conn))
        check("2.3 appointing a soul who cannot be taken fails plainly and clears the card",
              res.get("ok") is False and (st2["spy_suggestions"][pid].get("open_cid") or "") == "",
              str(res))
        # a soul who can be taken, answered from the docket shape: never 'cannot be taken'
        st2["spy_suggestions"][pid].update({"open_cid": b["cid"], "cooldown_until": 0})
        fe._save_state(conn, st2)
        res2 = spy_staff.act_matter(conn, pid, {"kind": "spy_suggest", "ref": {"subject_cid": b["cid"]}},
                                    "appoint_spy", {}, day)
        check("2.4 the docket-shaped matter reaches the candidate (no 'cannot be taken')",
              "cannot be taken" not in str(res2.get("reason") or ""), str(res2))
        # answered twice / from an old card
        res3 = spy_staff.act_matter(conn, pid, {"kind": "spy_suggest", "ref": {"subject_cid": a["cid"]}},
                                    "appoint_spy", {}, day)
        check("2.5 a card for an earlier name does nothing the second time",
              res3.get("ok") is False and "passed" in str(res3.get("reason") or ""), str(res3))

        # 5.3 the raise teaches the name, never the meeting
        st3 = spy_staff._ensure(fe._load_state(conn))
        st3["spy_suggestions"][pid] = {"open_cid": "", "raised_day": 0, "cooldown_until": 0}
        for c in spy_staff.agent_candidates(conn, pid, st3):
            drop_knows(pid, c["cid"])
        spy_staff._tick_suggestions(conn, st3, day, pid)
        raised = (st3["spy_suggestions"][pid].get("open_cid") or "")
        if raised:
            from db import bearer
            was_met = has_met(pid, raised)
            check("5.3 raising the card does NOT yet teach the name (the officer has not spoken)",
                  not name_knowledge.knows_name(conn, pid, raised))
            # the card is held on the officer's letter; the lord opens it (hold released)
            bearer.hold(conn, f"spy_suggest:{raised}", "letter", "", "ltr_probe_f", day)
            bearer.release_letter(conn, "ltr_probe_f")
            check("5.4 opening the letter (its hold released) teaches the name",
                  name_knowledge.knows_name(conn, pid, raised))
            if not was_met:
                check("5.4b ... and does not make them met", not has_met(pid, raised))
        else:
            skip("5.3-5.4", "no spymaster at home / no candidate of intrigue 10 to raise on this world")

    # ------------------------------------------------------------ 5.6 envoy name at release
    try:
        from db import bearer
        stg = diplomacy.load_state(conn)
        pool_e = diplomacy.envoy_candidates(conn, pid, check_offers=False)
        cand_e = (pool_e[0]["cid"] if pool_e and isinstance(pool_e[0], dict) else "") if pool_e else ""
        if not cand_e:
            skip("5.6", "no envoy candidate on this world")
        else:
            drop_knows(pid, cand_e)
            stg.setdefault("chancellor_envoy", {})["open"] = {
                "id": "envsug_probe", "chancellor_cid": "", "candidate_cid": cand_e,
                "target_tid": "", "task": "improve_relations", "created_day": day,
                "expires_day": day + 10}
            diplomacy.save_state(conn, stg)
            met0 = has_met(pid, cand_e)
            check("5.6 a minted envoy suggestion has taught no name", not name_knowledge.knows_name(conn, pid, cand_e))
            bearer.hold(conn, "envoy_suggest:envsug_probe", "letter", "", "ltr_probe_g", day)
            bearer.release_letter(conn, "ltr_probe_g")
            check("5.7 the chancellor's letter opened: the name is told, not the meeting",
                  name_knowledge.knows_name(conn, pid, cand_e) and (met0 or not has_met(pid, cand_e)),
                  f"met0={met0} knows={name_knowledge.knows_name(conn, pid, cand_e)} "
                  f"open={(diplomacy.load_state(conn).get('chancellor_envoy') or {}).get('open')}")
            stg["chancellor_envoy"]["open"] = None
            diplomacy.save_state(conn, stg)
    except Exception as exc:
        check("5.6 envoy name at release", False, f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------ 5.5 circle
    try:
        import player_api
        unmet = [r[0] for r in rows("MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) "
                                    "AND c.id <> $p RETURN c.id ORDER BY c.id", {"p": pid})
                 if not has_met(pid, r[0]) and not name_knowledge.knows_name(conn, pid, r[0])]
        if not unmet:
            skip("5.5", "no unmet soul")
        else:
            target = unmet[0]
            name_knowledge.ensure_knows_name(conn, pid, target, "told", day * 1440)
            payload = player_api.player_circle("known")
            row = next((r for r in payload["rows"] if r["id"] == target), None)
            check("5.5 the Known circle lists a soul known only by name, as not met",
                  row is not None and row.get("met") is False, str(row))
    except Exception as exc:
        check("5.5 the Known circle answers", False, f"{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------ 3 petition
    seat = household_roles.fort_of(conn, pid)
    res_ids = sorted(household_roles._fort_resident_ids(conn, seat)) if seat else []
    spouses = petitions._spouses(conn, pid)
    adult_res = [c for c in res_ids if c != pid and c not in spouses
                 and petitions.eligible(conn, pid, c, day, spouses)]
    from db.household_generator import role_key_of

    def _roles_of(c):
        r_ = rows("MATCH (x:Character {id: $c}) RETURN x.roles", {"c": c})
        return list(r_[0][0] or []) if r_ else []
    posted = [c for c in adult_res if (role_key_of(_roles_of(c)) not in (None, "courtier"))
              or any(r in household_roles.SERVICE_TITLES for r in _roles_of(c))]
    bare = [c for c in adult_res if c not in posted]
    if not adult_res:
        skip("3.x petition", "no petition-eligible resident of the lord's seat")
    else:
        c = posted[0] if posted else adult_res[0]
        if posted:
            check("3.1 a resident with a household post cannot ask for 'a place in your household'",
                  petitions.eligible(conn, pid, c, day, spouses, kind="advancement") is False)
        else:
            skip("3.1", "no posted resident on this world")
        check("3.2 ... but the other petition kinds are unchanged",
              petitions.eligible(conn, pid, c, day, spouses, kind="redress") is True)
        if bare:
            check("3.1b bf1104c: a bare courtier living at the keep MAY still ask for a post",
                  petitions.eligible(conn, pid, bare[0], day, spouses, kind="advancement") is True)
        else:
            skip("3.1b", "no bare courtier at the keep on this world")
        d = next((x for x in adult_res if x != c), c)
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = 'probe_council'", {"c": d})
        check("3.3 a councillor cannot either",
              petitions.eligible(conn, pid, d, day, spouses, kind="advancement") is False)
        # bf1104c W4: the three other doors
        check("3.5 still_valid lapses an advancement petition once its soul holds a council seat",
              petitions.still_valid(conn, pid, {"id": "petition:probe:1", "kind": "advancement",
                                                "cid": d})[0] is False)
        check("3.6 an officer petition lapses when its petitioner no longer holds the seat it was about",
              petitions.still_valid(conn, pid, {"id": "petition:probe:2", "kind": "officer",
                                                "cid": d, "seat_role": "probe_no_such_seat"})[0] is False)
        try:
            from db import span_pursuits
            span_ = {}
            span_pursuits._queue_petition(conn, span_, d, "seek_advancement", pid, day)
            check("3.7 a petition the store refuses writes no Chronicle line",
                  not span_.get("petitions"), str(span_))
        except Exception as exc:
            check("3.7 _queue_petition answers", False, f"{type(exc).__name__}: {exc}")
        try:
            from db import span_choice
            menu = span_choice.menu_for(conn, d, lord_id=pid)
            check("3.8 menu_for does not offer seek_advancement to a councillor",
                  not any(i.get("id") == "seek_advancement" for i in menu))
        except Exception as exc:
            check("3.8 menu_for answers", False, f"{type(exc).__name__}: {exc}")
        try:
            from db import word
            ms_ = matters.load_matters_state(conn)
            pet_ = {"id": f"petition:{d}:{day}", "kind": "advancement", "cid": d, "name": "x",
                    "asked_day": day}
            ms_["petitions"] = list(ms_.get("petitions") or []) + [pet_]
            matters.save_matters_state(conn, ms_)
            gone = word._petition_letter_void(conn, pid, {"id": "ltr_probe_void", "matter_ids": [pet_["id"]]})
            ms_ = matters.load_matters_state(conn)
            ms_["petitions"] = [p for p in ms_.get("petitions") or [] if p.get("id") != pet_["id"]]
            matters.save_matters_state(conn, ms_)
            check("3.9 a petition letter whose petition no longer stands is cancelled", gone is True)
        except Exception as exc:
            check("3.9 word._petition_letter_void answers", False, f"{type(exc).__name__}: {exc}")
    free = None
    for (c,) in rows(
            "MATCH (c:Character) WHERE NOT coalesce(c.is_dead, false) AND NOT 'Player' IN c.roles "
            "AND coalesce(c.council_of, '') = '' AND coalesce(c.serves_cid, '') = '' "
            "RETURN c.id ORDER BY c.id"):
        if c in res_ids or c in spouses or household_roles.fort_of(conn, c) == seat:
            continue
        rl = rows("MATCH (x:Character {id: $c}) RETURN x.roles", {"c": c})[0][0] or []
        if role_key_of(list(rl)) is None and not any(r in household_roles.SERVICE_TITLES for r in rl) \
                and petitions.eligible(conn, pid, c, day, spouses):
            free = c
            break
    if free is None:
        skip("3.4", "no petition-eligible outsider")
    else:
        check("3.4 a soul outside the household may still ask for a place in it",
              petitions.eligible(conn, pid, free, day, spouses, kind="advancement") is True)

    # --------------------------------------------------------- 4 heard cases
    heard = None
    try:
        import justice_api
        heard = [r["id"] for r in (justice_api.get_cases().get("heard") or [])]
    except Exception as exc:
        check("4.0 justice_api.get_cases answers", False, f"{type(exc).__name__}: {exc}")
    if heard is not None:
        matters.bump_epoch()
        docket = matters.build(conn, pid, False)[0]
        cards = [x for x in docket if x["kind"] == "hall_case"]
        check("4.1 no hall_case card for a case already on the next moot's list",
              not [x for x in cards if x["ref"].get("group") == "heard"
                   or x["ref"].get("case_id") in heard], str([x["id"] for x in cards]))
        if not heard:
            skip("4.2", "no case on the next moot's list on this world (4.1 is vacuous here)")

    return _end()


def _end():
    try:
        import main as m
        m.conn.close()
        m.db.close()
    except Exception:
        pass
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
        sys.exit(1)


if __name__ == "__main__":
    main_()
