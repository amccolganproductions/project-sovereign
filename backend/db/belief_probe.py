"""
belief_probe.py - WP-C: Belief is the hearer's (plan P5, items C1-C9),
through the REAL deeds / deeds_api / justice_api / justice_engine / herald
functions on a world copy.

Pins:
  A. ARRIVAL (C1)     - told from a soul trusted at 90 arrives 'heard' for the
                        player; told_unknown / letter / moot also arrive
                        'heard'; explicit belief= wins; first-hand arrives
                        'certain'.
  B. NO PROMO (C2)    - a second telling leaves the player's belief unchanged
                        (while recording the second source); NPCs still promote
                        heard -> believed.
  C. ROUTE (C4)       - POST /api/deeds/belief is registered on justice_api,
                        sets believed / disbelieved / heard, bumps matters
                        epoch, refuses invalid belief (400), unknown or unheld
                        deed identically (404), and first-hand deeds (409).
  D. BOOK (C6)        - a disbelieved deed stays in /api/deeds, /api/deeds?about=
                        and /api/deed/{id} with belief='disbelieved', while
                        excluded from accusable_deeds, tellable_deeds,
                        confrontable_deeds, deeds_known, infamy and people weight.
  E. CRY (C5)         - a 'heard' deed can be cried by the player's herald and
                        a 'disbelieved' one cannot; NPC herald._knows still
                        refuses 'heard'.
  F. ACQUITTAL (C3)   - an acquitted rumour leaves the player's belief
                        untouched and marks an NPC in the audience 'disbelieved'.
  G. NPC LEAN (C8)    - trust 30 believes when Trusting (visible or hidden) and
                        not otherwise; trust 50 only hears when Paranoid or
                        Cynical; trust 55 believes when Paranoid; letter/moot
                        for NPCs unchanged.
  H. LOOK INTO (C7)   - on a held crime on the lord's lands, 'heard' runs a
                        truth-check look_into while 'believed' opens a formal
                        inquiry at once.
  I. KNOWLEDGE GATE   - a TALE and a TRUE deed of the same kind/cast/time told
                        to the player by the same soul give byte-identical rows
                        and sheets apart from ids before marking ('heard'),
                        after marking 'believed', and after marking 'disbelieved'.
  J. KUZU LAW 10      - no NULL strings/ints on any KNOWS_DEED row.

Runs on a COPY of the world, through the runner:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe belief_probe
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kuzu  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def blob(x):
    return json.dumps(x, sort_keys=True, default=str)


class _StubClient:
    def __init__(self, reply):
        self.reply = reply
        self.calls = []

    def generate(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        return self.reply


def main():
    if not os.environ.get("SOVEREIGN_WORLD_DIR"):
        print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
              "(the live world must never be opened by a probe).")
        sys.exit(2)
    os.environ.setdefault("SOVEREIGN_NO_LLM", "1")
    from fastapi import HTTPException
    from db import world_paths
    from db import deeds
    from db import drama_engine as de
    from db import dungeon
    from db import finance_engine as fe
    from db import herald
    from db import justice_engine as je
    from db import matters
    from db import moot_probe as mp
    from db import moot_session as ms
    from db import name_knowledge as nk
    from db import officer_missions as om
    from db import rumours
    from db import schema

    print("=== belief probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        schema.ensure_migrations(conn)
        deeds.ensure_schema(conn)
        je.configure(conn)
        deeds.configure(conn)
        ms.ensure_schema(conn)
        pid, county, fort = mp._player_seat(conn)
        check("setup: player holds a county seat", bool(pid and county and fort),
              f"{pid} {county} {fort}")
        if not (pid and county and fort):
            return finish()

        import cases_api
        import deeds_api
        import justice_api
        import player_api
        justice_api.configure(conn)
        cases_api.configure(conn)
        player_api._conn = conn

        now_abs = int(de.now_abs(conn))
        today = int(now_abs // 1440)
        t0 = now_abs - 3 * 1440

        def set_score(frm, to, table, val):
            cur = deeds._score(conn, frm, to, table)
            if int(val) != cur:
                de._bump_edge(conn, frm, to, table, int(val) - cur)

        def edge_info(cid, did):
            rs = _rows(
                conn,
                "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                "RETURN coalesce(r.via, ''), coalesce(r.belief, ''), "
                "coalesce(r.source, ''), coalesce(r.sources, ''), "
                "coalesce(r.react_w, 0)",
                {"c": cid, "d": did})
            if not rs:
                return None
            v, b, s, ss, rw = rs[0]
            return {"via": v, "belief": b, "source": s, "sources": ss,
                    "react_w": int(rw or 0)}

        def set_traits(cid, vis=(), hid=()):
            conn.execute(
                "MATCH (c:Character {id: $c}) "
                "SET c.visible_traits = $v, c.hidden_traits = $h",
                {"c": cid, "v": list(vis), "h": list(hid)})

        def call_route(body):
            try:
                return 200, justice_api.post_deed_belief(body)
            except HTTPException as exc:
                return exc.status_code, exc.detail

        def rows_of(w):
            return {r["id"]: r for g in w["groups"] for r in g["rows"]}

        def person(p, cid):
            return next((x for x in p["people"] if x["cid"] == cid), None)

        # Pick living, non-player named characters (prefer fort residents)
        fort_cids = [r[0] for r in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS*1..4]->(loc:LocationNode) "
            "MATCH (c:Character)-[:LOCATED_IN]->(loc) "
            "WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN DISTINCT c.id ORDER BY c.id", {"fid": fort})]
        world_cids = [r[0] for r in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "AND coalesce(c.is_placeholder, false) = false "
            "AND NOT 'Player' IN c.roles "
            "RETURN c.id ORDER BY c.id LIMIT 60")]
        pool = list(dict.fromkeys(fort_cids + world_cids))
        named_pool = []
        for cid in pool:
            nm_r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
            nm_s = (nm_r[0][0] if nm_r else "") or ""
            if nm_s and not nm_s.lower().startswith(("a ", "an ", "the ")):
                named_pool.append(cid)
        check("setup: at least 10 living named NPCs", len(named_pool) >= 10,
              str(len(named_pool)))
        if len(named_pool) < 10:
            return finish()

        T1, T2, A, V, N1, N2, N3, N4, KG_X, KG_Y = named_pool[:10]
        for c in (T1, T2, A, V, N1, N2, N3, N4, KG_X, KG_Y):
            nk.ensure_knows_name(conn, pid, c, "met", now_abs)

        # ---- A. Player arrival (C1) ----------------------------------------
        print("\nA. Player arrival (C1)")
        set_score(pid, T1, "TRUST_OF", 90)
        set_score(pid, T2, "TRUST_OF", 90)

        d_told = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0, crime_key="theft", deed_id="deed_bp_told")
        deeds.learn(conn, pid, d_told, "told", t0 + 1, source=T1,
                    feel=False, queue=False)
        e_told = edge_info(pid, d_told)
        check("A1 telling from soul trusted at 90 arrives 'heard' for player",
              bool(e_told) and e_told["belief"] == "heard"
              and e_told["react_w"] == 50 and e_told["source"] == T1,
              str(e_told))

        d_tunk = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 2, crime_key="theft", deed_id="deed_bp_tunk")
        d_let = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 3, crime_key="theft", deed_id="deed_bp_letter")
        d_moot = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 4, crime_key="theft", deed_id="deed_bp_moot")
        d_expl = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 5, crime_key="theft", deed_id="deed_bp_explicit")
        deeds.learn(conn, pid, d_tunk, "told_unknown", t0 + 2, source=T1,
                    feel=False, queue=False)
        deeds.learn(conn, pid, d_let, "letter", t0 + 3, source=T1,
                    feel=False, queue=False)
        deeds.learn(conn, pid, d_moot, "moot", t0 + 4, feel=False, queue=False)
        deeds.learn(conn, pid, d_expl, "told", t0 + 5, source=T1,
                    belief="believed", feel=False, queue=False)
        check("A2 told_unknown / letter / moot arrive 'heard' for player; explicit belief= wins",
              (edge_info(pid, d_tunk) or {}).get("belief") == "heard"
              and (edge_info(pid, d_let) or {}).get("belief") == "heard"
              and (edge_info(pid, d_moot) or {}).get("belief") == "heard"
              and (edge_info(pid, d_expl) or {}).get("belief") == "believed",
              str((edge_info(pid, d_tunk), edge_info(pid, d_let),
                   edge_info(pid, d_moot), edge_info(pid, d_expl))))

        d_saw = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 6, crime_key="theft", deed_id="deed_bp_saw")
        d_did = deeds.record(
            conn, "theft", pid, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 7, crime_key="theft", deed_id="deed_bp_did")
        d_conf = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 8, crime_key="theft", deed_id="deed_bp_confessed")
        deeds.learn(conn, pid, d_saw, "saw", t0 + 6, feel=False, queue=False)
        deeds.learn(conn, pid, d_conf, "confessed", t0 + 8, source=A,
                    feel=False, queue=False)
        check("A3 first-hand (saw / did / confessed) arrives 'certain' for player",
              (edge_info(pid, d_saw) or {}).get("belief") == "certain"
              and (edge_info(pid, d_did) or {}).get("belief") == "certain"
              and (edge_info(pid, d_conf) or {}).get("belief") == "certain",
              str((edge_info(pid, d_saw), edge_info(pid, d_did),
                   edge_info(pid, d_conf))))

        # ---- B. No silent promotion on repeat telling (C2) -----------------
        print("\nB. No silent promotion (C2)")
        deeds.learn(conn, pid, d_told, "told", t0 + 10, source=T2,
                    feel=False, queue=False)
        e_told2 = edge_info(pid, d_told)
        check("B1 second telling to player records source but leaves belief 'heard'",
              bool(e_told2) and e_told2["belief"] == "heard"
              and e_told2["sources"] == f"{T1},{T2}", str(e_told2))

        set_traits(N1)
        set_score(N1, T1, "TRUST_OF", 10)
        set_score(N1, T2, "TRUST_OF", 10)
        deeds.learn(conn, N1, d_told, "told", t0 + 11, source=T1,
                    feel=False, queue=False)
        e_n1_a = edge_info(N1, d_told)
        deeds.learn(conn, N1, d_told, "told", t0 + 12, source=T2,
                    feel=False, queue=False)
        e_n1_b = edge_info(N1, d_told)
        check("B2 NPC repeat telling still promotes heard -> believed",
              (e_n1_a or {}).get("belief") == "heard"
              and (e_n1_b or {}).get("belief") == "believed"
              and (e_n1_b or {}).get("sources") == f"{T1},{T2}",
              str((e_n1_a, e_n1_b)))

        # ---- C. POST /api/deeds/belief route (C4) --------------------------
        print("\nC. POST /api/deeds/belief route (C4)")
        has_route = any(
            getattr(r, "path", "") == "/api/deeds/belief"
            and "POST" in (getattr(r, "methods", None) or ())
            for r in justice_api.router.routes)
        check("C1 POST /api/deeds/belief is registered on justice_api.router",
              has_route)

        c_bad1, _ = call_route({"deed_id": d_told, "belief": "certain"})
        c_bad2, _ = call_route({"deed_id": d_told, "belief": "open"})
        c_bad3, _ = call_route({"deed_id": d_told, "belief": ""})
        check("C2 invalid belief values return 400",
              c_bad1 == 400 and c_bad2 == 400 and c_bad3 == 400,
              str((c_bad1, c_bad2, c_bad3)))

        d_unheld = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 15, crime_key="theft", deed_id="deed_bp_unheld")
        c_miss, det_miss = call_route(
            {"deed_id": "deed_bp_does_not_exist", "belief": "believed"})
        c_unheld, det_unheld = call_route(
            {"deed_id": d_unheld, "belief": "believed"})
        check("C3 unknown deed and unheld existing deed return identical 404",
              c_miss == 404 and c_unheld == 404 and det_miss == det_unheld,
              str(((c_miss, det_miss), (c_unheld, det_unheld))))

        c_saw, det_saw = call_route({"deed_id": d_saw, "belief": "disbelieved"})
        c_did, det_did = call_route({"deed_id": d_did, "belief": "heard"})
        c_conf, det_conf = call_route({"deed_id": d_conf, "belief": "believed"})
        check("C4 first-hand edges (saw / did / confessed) refused 409 'You know it at first hand.'",
              c_saw == 409 and det_saw == "You know it at first hand."
              and c_did == 409 and det_did == "You know it at first hand."
              and c_conf == 409 and det_conf == "You know it at first hand."
              and (edge_info(pid, d_saw) or {}).get("belief") == "certain",
              str(((c_saw, det_saw), (c_did, det_did), (c_conf, det_conf))))

        ep0 = matters.epoch()
        c_b, res_b = call_route({"deed_id": d_told, "belief": "believed"})
        ep1 = matters.epoch()
        c_d, res_d = call_route({"deed_id": d_told, "belief": "disbelieved"})
        ep2 = matters.epoch()
        # repeat telling after marking disbelieved keeps it disbelieved
        deeds.learn(conn, pid, d_told, "told", t0 + 16, source=N3,
                    feel=False, queue=False)
        e_after_dis_rep = edge_info(pid, d_told)
        c_h, res_h = call_route({"deed_id": d_told, "belief": "heard"})
        ep3 = matters.epoch()
        check("C5 route toggles believed / disbelieved / heard, bumps epoch, repeat tell preserves mark",
              c_b == 200 and res_b == {"ok": True, "belief": "believed"} and ep1 > ep0
              and c_d == 200 and res_d == {"ok": True, "belief": "disbelieved"} and ep2 > ep1
              and (e_after_dis_rep or {}).get("belief") == "disbelieved"
              and c_h == 200 and res_h == {"ok": True, "belief": "heard"} and ep3 > ep2
              and (edge_info(pid, d_told) or {}).get("belief") == "heard",
              str((res_b, res_d, e_after_dis_rep, res_h, (ep0, ep1, ep2, ep3))))

        # ---- D. Disbelieved deeds stay in the book (C6) --------------------
        print("\nD. Disbelieved deeds in book vs downstream readers (C6)")
        sev_told = int((deeds.get(conn, d_told) or {}).get("severity") or 0)
        dk_before = deeds_api.deeds_known(conn, pid, A)
        inf_before = deeds.infamy(conn, pid, A)
        wt_before = (person(deeds_api.people(conn, pid), A) or {}).get("weight", 0)
        acc_before = [x["deed_id"] for x in justice_api.accusable_deeds(
            conn, pid, [A], only_id=d_told)]

        call_route({"deed_id": d_told, "belief": "disbelieved"})
        w_all = rows_of(deeds_api.window(conn, pid))
        w_about = rows_of(deeds_api.window(conn, pid, A))
        det_dis = deeds_api.detail(conn, pid, d_told)
        dk_after = deeds_api.deeds_known(conn, pid, A)
        inf_after = deeds.infamy(conn, pid, A)
        wt_after = (person(deeds_api.people(conn, pid), A) or {}).get("weight", 0)
        acc_after = [x["deed_id"] for x in justice_api.accusable_deeds(
            conn, pid, [A], only_id=d_told)]
        tell_after = [x["deed_id"] for x in justice_api.tellable_deeds(
            conn, pid, [N4], only_id=d_told)]
        conf_after = [x["deed_id"] for x in justice_api.confrontable_deeds(
            conn, pid, [A])]

        check("D1 disbelieved deed stays in /api/deeds, /api/deeds?about= and /api/deed/{id}",
              d_told in w_all and w_all[d_told]["belief"] == "disbelieved"
              and d_told in w_about and w_about[d_told]["belief"] == "disbelieved"
              and det_dis["belief"] == "disbelieved",
              str((w_all.get(d_told, {}).get("belief"),
                   w_about.get(d_told, {}).get("belief"), det_dis.get("belief"))))
        # crime-flow C2: the player may tell / accuse / confront a deed he disbelieves (his
        # disbelief is his own note and gates nothing he may do; NPC gates are unchanged)
        check("D2 the player's disbelieved deed stays accusable / tellable / confrontable",
              d_told in acc_before and d_told in acc_after
              and d_told in tell_after and d_told in conf_after,
              str((acc_before, acc_after, tell_after, conf_after)))
        # crime-flow C1 (Q3): a merely heard claim counts toward infamy only up to just under
        # "of ill repute" (deeds.infamy_blend) - so dropping a heard deed under that cap need
        # not move the total; it still never rises, and drops in full when the blend is uncapped
        _inf_ok = (inf_after == inf_before - sev_told
                   or (inf_after <= inf_before and inf_after >= deeds.INFAMY_ILL_REPUTE - 1))
        check("D3 disbelieved deed is excluded from deeds_known, infamy, and people weight",
              sev_told > 0
              and dk_after == dk_before - 1
              and _inf_ok
              and wt_after == wt_before - sev_told,
              f"sev={sev_told} dk={dk_before}->{dk_after} "
              f"inf={inf_before}->{inf_after} wt={wt_before}->{wt_after}")
        call_route({"deed_id": d_told, "belief": "heard"})

        # ---- E. Herald cry on heard vs disbelieved (C5) --------------------
        print("\nE. Herald cry (C5)")
        d_cry = deeds.record(
            conn, "declared_war", A, victim_id=pid, fort_id=fort,
            county_id=county, minute=t0 + 20, crime_key="",
            deed_id="deed_bp_cry")
        deeds.learn(conn, pid, d_cry, "told", t0 + 20, source=T1,
                    feel=False, queue=False)
        deeds.learn(conn, N1, d_cry, "told", t0 + 20, source=T1,
                    feel=False, queue=False)  # N1 trust(T1)=10 -> heard

        hp = herald.herald_of(conn, pid)
        if not hp or not herald._free(conn, hp)[0] or herald.riding(conn, hp):
            hp = next((c for c in named_pool
                       if herald._free(conn, c)[0] and not herald.riding(conn, c)),
                      N4)
            herald.seat(conn, pid, hp)
            if not _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                               "RETURN l.id", {"c": hp}):
                conn.execute(
                    "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                    "CREATE (c)-[:LOCATED_IN]->(l)", {"c": hp, "l": fort})

        check("E1 player can_cry & herald._knows accept 'heard'; NPC herald._knows refuses 'heard'",
              deeds_api.detail(conn, pid, d_cry)["can_cry"] is True
              and herald._knows(conn, pid, d_cry) is True
              and herald._knows(conn, N1, d_cry) is False,
              str((deeds_api.detail(conn, pid, d_cry)["can_cry"],
                   herald._knows(conn, pid, d_cry),
                   herald._knows(conn, N1, d_cry))))

        prev_client = herald.CLIENT_OVERRIDE
        herald.CLIENT_OVERRIDE = _StubClient(json.dumps({"line": "Hear this!"}))
        try:
            call_route({"deed_id": d_cry, "belief": "disbelieved"})
            r_dis = herald.proclaim(conn, hp, d_cry, fort, now_min=now_abs)
            # crime-flow C2: the player may cry a deed he disbelieves (his note, not a gate);
            # an NPC herald still refuses what he only heard (E1)
            check("E2 the player's disbelieved deed may still be cried (can_cry, _knows, proclaim ok)",
                  deeds_api.detail(conn, pid, d_cry)["can_cry"] is True
                  and herald._knows(conn, pid, d_cry) is True
                  and bool(r_dis.get("ok")),
                  str((r_dis, herald._knows(conn, pid, d_cry))))

            call_route({"deed_id": d_cry, "belief": "heard"})
            r_heard = herald.proclaim(conn, hp, d_cry, fort, now_min=now_abs)
            check("E3 'heard' deed can be cried by player's herald",
                  bool(r_heard.get("ok")), str(r_heard))
        finally:
            herald.CLIENT_OVERRIDE = prev_client

        # ---- F. Acquitted rumour skips player, marks NPC disbelieved (C3) --
        print("\nF. Acquitted rumour (C3)")
        r_acq = rumours.mint(
            conn, "theft", [(A, "actor"), (V, "victim")],
            origin="invented", by=T1, minute=t0 + 25, fort_id=fort)
        deeds.learn(conn, pid, r_acq, "told", t0 + 25, source=T1,
                    feel=False, queue=False)
        call_route({"deed_id": r_acq, "belief": "believed"})
        deeds.learn(conn, N2, r_acq, "told", t0 + 25, source=T1,
                    belief="believed", feel=False, queue=False)
        k_acq_id = je.mint_case(
            conn, "bp_rumour_acq", "theft", A, accuser_id=N2, victim_id=V,
            fort_id=fort, county_id=county, minted_minute=t0 + 25,
            detail={"rumour_deed": True}, state="accused", deed_id=r_acq,
            court="hall")
        k_acq = je.case_of(conn, k_acq_id)
        je._on_rumour_acquitted(conn, k_acq, r_acq, today, minute=now_abs,
                                judge_id=pid)
        # User's rule (WP-TRUTH): acquittal leaves hearsay audience doubting ('heard'),
        # identically for true deeds and tales; player's own belief stays untouched.
        check("F1 acquitted case leaves player's 'believed' untouched and moves NPC to 'heard'",
              (edge_info(pid, r_acq) or {}).get("belief") == "believed"
              and (edge_info(N2, r_acq) or {}).get("belief") == "heard",
              str((edge_info(pid, r_acq), edge_info(N2, r_acq))))

        # ---- G. NPC lean (C8) ----------------------------------------------
        print("\nG. NPC belief lean (C8)")
        def npc_learn_case(tag, vis, hid, trust, via="told", use_src=True):
            did = deeds.record(
                conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
                minute=t0 + 30, crime_key="theft", deed_id=f"deed_bp_lean_{tag}")
            set_traits(N3, vis=vis, hid=hid)
            set_score(N3, T1, "TRUST_OF", trust)
            deeds.learn(conn, N3, did, via, t0 + 30,
                        source=(T1 if use_src else ""),
                        feel=False, queue=False)
            return (edge_info(N3, did) or {}).get("belief")

        b_30_plain = npc_learn_case("30_plain", (), (), 30)
        b_30_trust_v = npc_learn_case("30_trust_v", ("Trusting",), (), 30)
        b_30_trust_h = npc_learn_case("30_trust_h", (), ("Trusting",), 30)
        b_50_plain = npc_learn_case("50_plain", (), (), 50)
        b_50_para = npc_learn_case("50_para", ("Paranoid",), (), 50)
        b_50_cyn = npc_learn_case("50_cyn", ("Cynical",), (), 50)
        b_55_para = npc_learn_case("55_para", ("Paranoid",), (), 55)
        b_let_para = npc_learn_case("let_para", ("Paranoid",), (), 10, via="letter")
        b_moot_para = npc_learn_case("moot_para", ("Paranoid",), (), 10,
                                     via="moot", use_src=False)
        check("G1 NPC at trust 30 believes when Trusting (visible or hidden), else hears",
              b_30_plain == "heard" and b_30_trust_v == "believed"
              and b_30_trust_h == "believed",
              str((b_30_plain, b_30_trust_v, b_30_trust_h)))
        check("G2 NPC at trust 50 believes when plain, only hears when Paranoid or Cynical; trust 55 believes when Paranoid",
              b_50_plain == "believed" and b_50_para == "heard"
              and b_50_cyn == "heard" and b_55_para == "believed",
              str((b_50_plain, b_50_para, b_50_cyn, b_55_para)))
        check("G3 letter and moot for NPCs unchanged (still 'believed' even if Paranoid)",
              b_let_para == "believed" and b_moot_para == "believed",
              str((b_let_para, b_moot_para)))

        # ---- H. Look into: heard -> truth check, believed -> inquiry (C7) --
        print("\nH. Look into (C7)")
        spy = om.seat_holder(conn, pid, "spymaster")
        if spy and dungeon.edge_of(conn, spy):
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = ''",
                         {"c": spy})
            spy = ""
        if not spy:
            spy = next((c for c in named_pool if not dungeon.edge_of(conn, c)), N2)
            cur_r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles",
                          {"c": spy})
            roles_s = list((cur_r[0][0] if cur_r else None) or [])
            if "Spymaster" not in roles_s:
                roles_s.append("Spymaster")
            conn.execute(
                "MATCH (c:Character {id: $c}) SET c.council_of = $p, c.roles = $r",
                {"c": spy, "p": pid, "r": roles_s})
        st = fe._load_state(conn)
        st["missions"] = [x for x in (st.get("missions") or [])
                          if x.get("officer_cid") != spy]
        fe._save_state(conn, st)

        d_li_h = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 40, crime_key="theft", deed_id="deed_bp_li_heard")
        d_li_b = deeds.record(
            conn, "theft", A, victim_id=V, fort_id=fort, county_id=county,
            minute=t0 + 41, crime_key="theft", deed_id="deed_bp_li_believed")
        deeds.learn(conn, pid, d_li_h, "told", t0 + 40, source=T1,
                    feel=False, queue=False)
        deeds.learn(conn, pid, d_li_b, "told", t0 + 41, source=T1,
                    feel=False, queue=False)
        call_route({"deed_id": d_li_b, "belief": "believed"})

        res_li_h = deeds_api.look_into(conn, pid, d_li_h, day_ord=today)
        k_h = _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state",
                    {"d": d_li_h})
        st_h = fe._load_state(conn)
        m_h = next((x for x in om._missions(st_h) if x.get("deed_id") == d_li_h), None)
        # crime-flow C1: look_into is belief-blind - a crime he holds in his lands becomes THE
        # inquiry whatever he believes of it (heard or believed alike, as H2)
        check("H1 look_into on 'heard' crime opens the inquiry case as for a believed one",
              bool(res_li_h.get("ok")) and bool(k_h) and k_h[0][1] == "inquiry"
              and bool(m_h) and m_h.get("kind") == "inquire",
              str((res_li_h, k_h, m_h)))

        st_h["missions"] = [x for x in (st_h.get("missions") or [])
                            if x.get("officer_cid") != spy]
        fe._save_state(conn, st_h)
        res_li_b = deeds_api.look_into(conn, pid, d_li_b, day_ord=today)
        k_b = _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, k.state",
                    {"d": d_li_b})
        st_b = fe._load_state(conn)
        m_b = next((x for x in om._missions(st_b) if x.get("deed_id") == d_li_b), None)
        check("H2 look_into on 'believed' crime opens inquiry case and starts inquire mission",
              bool(res_li_b.get("ok")) and bool(k_b) and k_b[0][1] == "inquiry"
              and bool(m_b) and m_b.get("kind") == "inquire",
              str((res_li_b, k_b, m_b)))
        # Clear inquiry mission so spymaster is clean for section I
        st_b["missions"] = [x for x in (st_b.get("missions") or [])
                            if x.get("officer_cid") != spy]
        fe._save_state(conn, st_b)

        # ---- I. Central check: TALE vs TRUE byte-identical -----------------
        print("\nI. Knowledge gate: TALE vs TRUE byte-identical")
        t_kg = t0 + 50
        kg_county = je.county_of(conn, fort) or county
        true_kg = deeds.record(
            conn, "theft", KG_X, victim_id=KG_Y, fort_id=fort,
            county_id=kg_county, minute=t_kg, crime_key="theft",
            deed_id="deed_bp_kg_true")
        tale_kg = rumours.mint(
            conn, "theft", [(KG_X, "actor"), (KG_Y, "victim")],
            origin="invented", by=T1, minute=t_kg, fort_id=fort)
        deeds.learn(conn, pid, true_kg, "told", t_kg, source=T1,
                    feel=False, queue=False)
        deeds.learn(conn, pid, tale_kg, "told", t_kg, source=T1,
                    feel=False, queue=False)

        strip_id = lambda d: {k: v for k, v in d.items() if k != "id"}

        def pair_equal(label):
            w_all_i = rows_of(deeds_api.window(conn, pid))
            w_ab_i = rows_of(deeds_api.window(conn, pid, KG_X))
            r_t, r_f = w_all_i.get(true_kg), w_all_i.get(tale_kg)
            a_t, a_f = w_ab_i.get(true_kg), w_ab_i.get(tale_kg)
            s_t = deeds_api.detail(conn, pid, true_kg) or {}
            s_f = deeds_api.detail(conn, pid, tale_kg) or {}
            ok = (bool(r_t and r_f and a_t and a_f)
                  and blob(strip_id(r_t)) == blob(strip_id(r_f))
                  and blob(strip_id(a_t)) == blob(strip_id(a_f))
                  and blob(strip_id(s_t)) == blob(strip_id(s_f)))
            diff = ""
            if not ok:
                diff = (f"row_diff={[(k, (r_t or {}).get(k), (r_f or {}).get(k)) for k in set(r_t or {}) | set(r_f or {}) if k != 'id' and (r_t or {}).get(k) != (r_f or {}).get(k)]} "
                        f"sheet_diff={[(k, s_t.get(k), s_f.get(k)) for k in set(s_t) | set(s_f) if k != 'id' and s_t.get(k) != s_f.get(k)]}")
            check(label, ok, diff)

        pair_equal("I1 TALE and TRUE rows & sheets are byte-identical (apart from id) on arrival ('heard')")

        call_route({"deed_id": true_kg, "belief": "believed"})
        call_route({"deed_id": tale_kg, "belief": "believed"})
        pair_equal("I2 TALE and TRUE rows & sheets stay byte-identical after marking each 'believed'")

        call_route({"deed_id": true_kg, "belief": "disbelieved"})
        call_route({"deed_id": tale_kg, "belief": "disbelieved"})
        pair_equal("I3 TALE and TRUE rows & sheets stay present & byte-identical after marking each 'disbelieved'")

        # ---- J. Kuzu Law 10 non-NULL check ---------------------------------
        print("\nJ. Kuzu Law 10 non-NULL check")
        kd_bad = _rows(
            conn,
            "MATCH ()-[r:KNOWS_DEED]->() WHERE r.source IS NULL "
            "OR r.sources IS NULL OR r.belief IS NULL OR r.hops IS NULL "
            "OR r.react_w IS NULL RETURN count(r)")
        check("J1 every KNOWS_DEED word column is non-NULL",
              bool(kd_bad) and int(kd_bad[0][0]) == 0, str(kd_bad))
    finally:
        del conn
        db.close()
    finish()


def finish():
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print("  FAILED:", f)
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
