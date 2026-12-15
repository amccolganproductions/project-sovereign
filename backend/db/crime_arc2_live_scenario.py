"""LIVE scenario #2 - Crimes & Punishment, what the first live test never
touched (C2a/C2b, C4, C6, C7, C8, C9), the REAL local LLM speaking
(llama-server must be up on :8080).

crime_arc_live_scenario.py (the first test) ran before milestones C4-C9
existed. This one boots real uvicorn on a COPY of a world (never the live
one), drives the game over HTTP, no browser, and records every model line.
The story is one long week, so the arcs share a world and a clock:

  Wed 21 Mar 1066   ARC D  the NPC crime lane. A thief, a striker, a lock-
                           picker and a noble thief are NUDGED into
                           steal / strike / pick_lock through the real
                           /api/idle/pulse (the probe lever); the production
                           _execute -> _execute_crime -> crime_actions lane
                           does the rest. The witness lane runs.
                    ARC F  the arm of the law. A hue is raised on the
                           commoner thief (guards walk, seize, escort to the
                           cell) and on the noble (released on pledges,
                           bound over to the shire); a fugitive stands in the
                           chapel (sanctuary).
                    ARC E  the church court. A church-forum wrong (adultery
                           under a strict county faith) and fornication are
                           pressed, plus a case against the PLAYER; the
                           Sunday sitting dooms them.
                    ARC B  the player's own pickpocket, seen and pressed:
                           the shire's summons and the word by mouth.
  Fri 23 Mar        ARC F  the lord's moot: stocks, the lash, the rope, and
                           the pardon exercised on the condemned. A second
                           rope is left to fall at dawn.
  Sun 25 Mar (Lady Day, a quarter day)
                    ARC E  the church sitting (midnight pass).
                    ARC G  the shire: kin summoned away at dawn, the lord at
                           the Town Hall, the sheriff in the chair, the
                           doomsmen vote, a doom lands, the kin come home.
  SAFETY            the player is never hanged / gaoled / flogged / stocked
                    by a court he did not attend.

THE SHIM. As in the first test, the server is `main:app` plus a handful of
/api/test/* routes registered by THIS file (--serve): read-only queries,
state dumps, and thin doors onto PRODUCTION functions (raise_hue, deeds.press,
record_intimacy, mint_case, death_engine.kill, apply_doom). Nothing is
re-implemented; no production file is touched.

Usage (from the worktree):
    "<main>/backend/.venv/Scripts/python.exe" backend/db/crime_arc2_live_scenario.py [--keep]

The source world is SOVEREIGN_PROBE_SRC_DB, else the newest BOOTED world in
the main checkout's backend/db/.probe_cache (a `_boot_*` dir is a boot in
progress and is skipped). A scenario cannot judge prose: the transcript is
printed for a human (the editor) to judge.
"""
import datetime
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time as time
from typing import Any, Dict, List, Optional

_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PORT = 8771


# ===========================================================================
# THE SERVER SHIM (--serve): main:app + /api/test/*
# ===========================================================================

def serve(port: int) -> None:
    os.chdir(_BACKEND)
    here = os.path.dirname(os.path.abspath(__file__))
    sys.path = [p for p in sys.path if os.path.abspath(p) != here]
    sys.path.insert(0, _BACKEND)
    import main  # noqa: E402  (the real game; its lifespan boots the world)
    import uvicorn
    from fastapi import Body

    app = main.app

    def _jsonable(v):
        return json.loads(json.dumps(v, default=str))

    def _now():
        from db import drama_engine as de
        return int(de.now_abs(main.conn))

    # --- instrumentation only (behaviour unchanged): who calls what, so the
    # log can say WHY a hue did or did not bite
    try:
        from db import crime_actions as _ca_i
        _orig_answer = _ca_i._answer_npc_hue
        _orig_seize = _ca_i.seize

        def _answer_logged(conn, fort_id, quarry_cid, room, rec, locations,
                           roster, player_id, events_out, now_min):
            res = _orig_answer(conn, fort_id, quarry_cid, room, rec,
                               locations, roster, player_id, events_out,
                               now_min)
            print(f"[arc2] answer_npc_hue q={quarry_cid[:8]} room="
                  f"{str(room)[-8:]} sacred={_ca_i.is_sacred(conn, room)} "
                  f"since={_ca_i.sanctuary_since(conn, quarry_cid)} -> "
                  f"{str(res)[:120]}", flush=True)
            return res

        def _seize_logged(conn, quarry_cid, fort_id, event_id, now_min,
                          events_out, **kw):
            print(f"[arc2] SEIZE q={quarry_cid[:8]} in "
                  f"{str((kw.get('locations') or {}).get(quarry_cid))[-8:]}"
                  f" guard={str(kw.get('guard_cid'))[:8]}", flush=True)
            return _orig_seize(conn, quarry_cid, fort_id, event_id, now_min,
                               events_out, **kw)
        _ca_i._answer_npc_hue = _answer_logged
        _ca_i.seize = _seize_logged
    except Exception as exc:
        print(f"[arc2] instrumentation skipped: {exc}")

    @app.post("/api/test/query")
    def t_query(body: dict = Body(...)):
        q = (body.get("q") or "").strip()
        if not re.match(r"^(MATCH|RETURN|OPTIONAL MATCH)\b", q, re.I) \
                or re.search(r"\b(CREATE|SET|DELETE|MERGE|REMOVE|DROP)\b",
                             q, re.I):
            return {"error": "read-only queries only"}
        res = main.conn.execute(q, body.get("params") or {})
        out = []
        while res.has_next():
            out.append(res.get_next())
        return {"rows": _jsonable(out)}

    @app.post("/api/test/wipe_docket")
    def t_wipe(body: dict = Body(...)):
        """Clear the county's open cases (the first tick of a jumped-ahead
        world replays the overnight roll; this keeps the docket to the
        scenario's own matters)."""
        keep = body.get("keep") or []
        res = main.conn.execute(
            "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
            "['grievance','accused','bound_over','lapsed'] AND NOT k.id IN $k "
            "RETURN k.id, k.crime, k.state ORDER BY k.id",
            {"c": body["county"], "k": keep})
        gone = []
        while res.has_next():
            gone.append(res.get_next())
        main.conn.execute(
            "MATCH (k:CaseNode) WHERE k.county_id = $c AND k.state IN "
            "['grievance','accused','bound_over','lapsed'] AND NOT k.id IN $k "
            "DELETE k", {"c": body["county"], "k": keep})
        return {"wiped": _jsonable(gone)}

    @app.post("/api/test/close_scene")
    def t_close_scene():
        from db import npc_scene
        sc = npc_scene.live()
        if sc:
            npc_scene.close("scenario: closed by the test lever")
        return {"was_live": bool(sc)}

    @app.get("/api/test/state/{cid}")
    def t_state(cid: str):
        """One soul's body and standing, read off the graph and the live
        mirror."""
        conn = main.conn
        r = conn.execute(
            "MATCH (c:Character {id: $c}) RETURN c.name, "
            "coalesce(c.is_dead,false), coalesce(c.gold,0), "
            "coalesce(c.health,100), coalesce(c.gaoled_until_day,0), "
            "coalesce(c.outlawed,false), coalesce(c.sanctuary_since_day,0), "
            "coalesce(c.stocks_until_min,0), coalesce(c.visible_traits,[]), "
            "coalesce(c.excommunicated,false), coalesce(c.is_noble,false)",
            {"c": cid})
        if not r.has_next():
            return {"missing": True}
        (name, dead, gold, health, gaol, outl, sanct, stocks, vis, exc,
         noble) = r.get_next()
        loc = conn.execute("MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                           "(l:LocationNode) RETURN l.id, l.name, l.type "
                           "ORDER BY l.id", {"c": cid})
        graph_loc = loc.get_next() if loc.has_next() else None
        return _jsonable({
            "name": name, "dead": dead, "gold": gold, "health": health,
            "gaoled_until_day": gaol, "outlawed": outl,
            "sanctuary_since_day": sanct, "stocks_until_min": stocks,
            "visible_traits": list(vis), "excommunicated": exc,
            "noble": noble, "graph_loc": graph_loc,
            "live_room": main.character_locations.get(cid)})

    @app.post("/api/test/enrich")
    def t_enrich(body: dict = Body(...)):
        """Flesh out a thin soul NOW - the game's own on-demand lane
        (generate_placeholder_character_on_demand: what a parley's first
        word triggers), the REAL model writing the sheet."""
        t0 = time.time()
        cid = body["cid"]
        r = main.conn.execute("MATCH (c:Character {id: $c}) RETURN "
                              "coalesce(c.is_placeholder,false), c.name",
                              {"c": cid})
        thin, name = r.get_next() if r.has_next() else (False, "")
        if thin:
            main.generate_placeholder_character_on_demand(main.conn, cid)
        r = main.conn.execute("MATCH (c:Character {id: $c}) RETURN "
                              "coalesce(c.is_placeholder,false)", {"c": cid})
        still = r.get_next()[0] if r.has_next() else True
        return {"name": name, "was_thin": bool(thin),
                "now_thin": bool(still), "secs": round(time.time() - t0, 1)}

    @app.post("/api/test/stage")
    def t_stage(body: dict = Body(...)):
        """Test-only staging writes (traits / purse), after enrichment."""
        conn = main.conn
        for op in body.get("ops") or []:
            if op["op"] == "traits":
                conn.execute("MATCH (c:Character {id: $c}) SET "
                             "c.hidden_traits = $h, c.visible_traits = $v",
                             {"c": op["cid"], "h": list(op["hidden"]),
                              "v": list(op["visible"])})
            elif op["op"] == "gold":
                conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                             {"c": op["cid"], "g": int(op["gold"])})
        return {"ok": True, "n": len(body.get("ops") or [])}

    @app.post("/api/test/pursuit")
    def t_pursuit(body: dict = Body(...)):
        """ONE call of crime_actions.hue_pursuit_check for the quarry where
        he stands - what the arm of the law asks of every live hue."""
        from db import crime_actions as ca
        q = body["quarry"]
        room = main.character_locations.get(q)
        ev = []
        hit = ca.hue_pursuit_check(main.conn, q, room,
                                   main.character_locations, _now(), ev)
        return _jsonable({"room": room, "hit": hit, "events": ev,
                          "since": ca.sanctuary_since(main.conn, q)})

    @app.post("/api/test/sacred")
    def t_sacred(body: dict = Body(...)):
        """Is the room under the church's roof (crime_actions.is_sacred)?"""
        from db import crime_actions as ca
        from db import sneak_state
        room = body["room"]
        return _jsonable({"room": room,
                          "facts": sneak_state._room_facts(main.conn, room),
                          "is_sacred": ca.is_sacred(main.conn, room),
                          "hue_keys": sorted(ca._hue),
                          "now": _now()})

    @app.post("/api/test/hue_rolls")
    def t_hue_rolls(body: dict = Body(...)):
        """The keyed seize rolls (crime_actions.hue_pursuit_check: seized
        when h01('hue|<quarry>|<bucket>') < 0.7) over a span of minutes -
        evidence for 'was it the dice, or the lane?'"""
        from db import crime_actions as ca
        out = []
        for m in range(int(body["from"]), int(body["to"]) + 1, 15):
            out.append((ca._bucket(m), round(
                ca.h01(f"hue|{body['quarry']}|{ca._bucket(m)}"), 3)))
        return {"rolls": out}

    @app.post("/api/test/clear_orders")
    def t_clear_orders(body: dict = Body(...)):
        """Drop the staging pins (dev/place's goto orders) so the cast
        answers the moot's summons instead of the test's hold."""
        from db import order_engine as oe
        for cid in body.get("cids") or []:
            oe.clear(main.conn, cid)
        return {"ok": True}

    @app.get("/api/test/hues")
    def t_hues():
        from db import crime_actions as ca
        return _jsonable({"hue": ca._hue, "chasers": ca._chasers})

    @app.post("/api/test/hue")
    def t_hue(body: dict = Body(...)):
        """The cry goes up - crime_actions.raise_hue, the production door.
        (No NPC lane raises a hue on its own for a thief: the witness's
        raise_hue choice is the player-bubble reaction pass.)"""
        from db import crime_actions as ca
        rec = ca.raise_hue(main.conn, body["quarry"], body.get("fort") or "",
                           body.get("event_id") or "",
                           body.get("raised_by") or "", _now())
        return _jsonable(rec)

    @app.post("/api/test/clear_hue")
    def t_clear_hue(body: dict = Body(...)):
        from db import crime_actions as ca
        ca.clear_hue(body["quarry"])
        return {"ok": True}

    @app.post("/api/test/press")
    def t_press(body: dict = Body(...)):
        """A witness brings the deed before the court - deeds.press, the
        production door (the same one deed_witness.resolve calls)."""
        from db import deeds
        from db import justice_engine as je
        cid = deeds.press(main.conn, body["knower"], body["deed_id"],
                          body.get("minute") or _now())
        case = je.case_of(main.conn, cid) if cid else None
        return _jsonable({"case_id": cid, "case": case})

    @app.post("/api/test/intimacy")
    def t_intimacy(body: dict = Body(...)):
        """An intimacy between two souls at a place - deeds.record_intimacy,
        the production door every consummation lane uses. The law (county
        faith) decides whether it is a wrong."""
        from db import deeds
        did = deeds.record_intimacy(
            main.conn, body["a"], body["b"], place_id=body["place"],
            minute=body.get("minute") or _now(),
            witnesses=tuple(body.get("witnesses") or ()))
        d = deeds.get(main.conn, did) if did else None
        return _jsonable({"deed_id": did, "deed": d})

    @app.post("/api/test/mint")
    def t_mint(body: dict = Body(...)):
        from db import justice_engine as je
        cid = je.mint_case(
            main.conn, body["event_id"], body["crime"],
            accused_id=body["accused"], accuser_id=body.get("accuser") or "",
            victim_id=body.get("victim") or "", fort_id=body.get("fort") or "",
            county_id=body.get("county") or "",
            minted_minute=int(body.get("minute") or _now()),
            state=body.get("state") or "accused", court=body.get("court"),
            detail=body.get("detail") or {})
        return _jsonable({"case_id": cid, "case": je.case_of(main.conn, cid)})

    @app.post("/api/test/slay")
    def t_slay(body: dict = Body(...)):
        """A killing through the production kill gate (death_engine.kill,
        cause 'slain') and the murder case (justice_engine.mint_murder_case)
        if the gate did not already mint one."""
        from db import death_engine
        from db import deeds
        from db import justice_engine as je
        conn = main.conn
        res = death_engine.kill(conn, body["victim"], "slain",
                                locations=main.character_locations,
                                killer_cid=body["killer"])
        have = conn.execute("MATCH (k:CaseNode) WHERE k.victim_id = $v AND "
                            "k.crime = 'murder' RETURN k.id ORDER BY k.id",
                            {"v": body["victim"]})
        cases = []
        while have.has_next():
            cases.append(have.get_next()[0])
        if not cases:
            cid = je.mint_murder_case(
                conn, f"ev_arc2_slay_{body['victim']}", body["killer"],
                body["victim"], body.get("fort") or "", _now(),
                accuser=body.get("accuser") or "",
                deed_id=deeds.death_id(body["victim"]))
            cases = [cid]
        return _jsonable({"kill": bool(res), "cases": cases,
                          "case": je.case_of(conn, cases[0])})

    @app.post("/api/test/apply_doom")
    def t_apply_doom(body: dict = Body(...)):
        """justice_engine.apply_doom - the ONE choke point the lord's chip
        also goes through (used where a second sitting would be needed)."""
        from db import justice_engine as je
        res = je.apply_doom(main.conn, body["case_id"], body["key"],
                            by=body.get("by") or "lord",
                            at_abs=int(body.get("at_abs") or _now()))
        return _jsonable({"res": res,
                          "case": je.case_of(main.conn, body["case_id"])})

    @app.get("/api/test/kin")
    def t_kin():
        from db import shire_session as ss
        return _jsonable({"away": sorted(ss.away_cids(main.conn)),
                          "state": (__import__("db.justice_engine",
                                               fromlist=["x"])
                                    ._load_state(main.conn)
                                    .get(ss.KIN_AWAY_KEY))})

    @app.get("/api/test/world_kin_summoned")
    def t_kin_summoned():
        from db import shire_session as ss
        return _jsonable(ss.kin_summoned(main.conn, _now() // 1440))

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


# ===========================================================================
# THE DRIVER
# ===========================================================================

def _first():
    """The first scenario's helpers (check / note / lines / hygiene / tick
    helpers), shared so both tests print one shape."""
    if _BACKEND not in sys.path:
        sys.path.insert(0, _BACKEND)
    from db import crime_arc_live_scenario as c1
    return c1


def _src_world(backend_dir: str) -> str:
    from db import scenario_harness as sh
    from db import probe_harness as ph
    env = os.environ.get("SOVEREIGN_PROBE_SRC_DB")
    if env and os.path.exists(env):
        return env
    main = sh.find_main_checkout(backend_dir)
    cached = sorted(
        [p for p in glob.glob(os.path.join(
            main, "backend", "db", ".probe_cache", "*", "world.kuzu"))
         if "_boot" not in p],
        key=os.path.getmtime, reverse=True)
    if cached:
        return cached[0]
    legacy = ph.resolve_src_db(backend_dir)
    if os.path.exists(legacy):
        return legacy
    raise SystemExit("no source world found (set SOVEREIGN_PROBE_SRC_DB)")


# the week: Lady Day 1066 is a Sunday (quarter day AND a church day)
WED = datetime.date(1066, 3, 21)
FRI = datetime.date(1066, 3, 23)
SUN = datetime.date(1066, 3, 25)
GUARDISH = re.compile(r"guard|captain|marshal|chancellor|steward|chaplain|"
                      r"spymaster|castellan|gaoler|sergeant", re.I)


def main() -> None:
    args = sys.argv[1:]
    if "--serve" in args:
        serve(int(args[args.index("--serve") + 1]))
        return
    c1 = _first()
    sys.path.insert(0, _BACKEND)
    from db import follow_probe as fp  # noqa: E402
    from db import probe_harness as ph  # noqa: E402
    from db import scenario_harness as sh  # noqa: E402

    backend_dir = _BACKEND
    src_db = _src_world(backend_dir)
    print(f"[scenario] source world db: {src_db}", flush=True)
    work_dir = tempfile.mkdtemp(prefix="crime_arc2_")
    sh.copy_world(src_db, work_dir)
    print(f"[scenario] world copy: {work_dir}", flush=True)

    # ------------------------------------------------------------------
    # Phase 0 - stage the world copy PRE-BOOT (Kuzu is single-writer)
    # ------------------------------------------------------------------
    from db import justice_engine as je
    from db import justice_model as jm
    from db import moot_probe as mp
    from db import moot_session as ms
    from db import shire_session as ss
    from db import church_court as cc
    from db import deeds

    assert jm.is_shire_day(SUN.toordinal()), "Lady Day must be a shire day"
    assert cc.is_church_day(SUN.toordinal()), "Lady Day 1066 must be a Sunday"
    assert jm.is_moot_day(FRI.toordinal()), "Friday must be the moot day"

    db, conn = fp.open_world(os.path.join(work_dir, "world.kuzu"))
    try:
        from db import schema as _schema
        _schema.ensure_migrations(conn)
        ph.wire(conn)
        pid, county, fort = mp._player_seat(conn)
        assert pid and county and fort, "the player holds no county seat"
        chair = ms.chair_of(conn, fort) or {}
        chair_id = chair.get("cid") or ""
        HALL = ms.moot_room(conn, fort)[0]

        def rows(q, p=None):
            return fp.rows(conn, q, p or {})

        residents = rows("""
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)
                  <-[:LOCATED_IN]-(c:Character)
            WHERE b.type = 'Structure'
              AND coalesce(c.is_dead, false) = false
              AND NOT 'Player' IN c.roles
              AND c.dob IS NOT NULL
            RETURN DISTINCT c.id, c.name, coalesce(c.is_noble, false),
                   c.roles ORDER BY c.id""", {"fid": fort})
        # a fresh world is mostly THIN souls (placeholders): the speaking
        # cast is fleshed out after boot through the production on-demand
        # lane (generate_placeholder_character_on_demand), and its traits
        # and purses set afterwards (the enrichment write replaces them)
        adults = [r for r in residents if r[0] != chair_id
                  and 22 <= (deeds.age_now(conn, r[0]) or 0) <= 55
                  and not GUARDISH.search(" ".join(r[3] or []))]
        commoners = [r for r in adults if not r[2]]
        nobles = [r for r in residents if r[2] and r[0] != chair_id
                  and (deeds.age_now(conn, r[0]) or 0) >= 22]
        married = {r[0] for r in rows(
            "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
            "RETURN DISTINCT a.id")}
        print(f"[scenario] {len(commoners)} commoners, {len(nobles)} nobles "
              f"in the keep: {[(n[1], n[3]) for n in nobles]}", flush=True)
        assert len(commoners) >= 9, "too few adult commoners in the keep"
        unwed = [r for r in commoners if r[0] not in married]
        cm = list(commoners)
        T, V1, W, S, Q, V2, M1, M2, Z = (cm.pop(0) for _ in range(9))
        # fornication pairs from unmarried souls not already cast
        used = {x[0] for x in (T, V1, W, S, Q, V2, M1, M2, Z)}
        free_unwed = [r for r in unwed if r[0] not in used]
        pairs = [(free_unwed[i], free_unwed[i + 1])
                 for i in range(0, len(free_unwed) - 1, 2)][:2]
        # the noble thief: the household knight if there is one
        NT = next((n for n in nobles if "Knight" in " ".join(n[3] or [])),
                  None) or next((n for n in nobles
                                 if "Volkhv" not in " ".join(n[3] or [])),
                                None)
        assert NT, "no noble in the keep to be the noble thief"
        # the dead of the two murders: anybody grown, not of the keep
        outsiders = [r[0] for r in rows("""
            MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false
              AND NOT 'Player' IN c.roles AND c.dob IS NOT NULL
              AND coalesce(c.is_noble, false) = false
              AND coalesce(c.is_placeholder, false) = true
            RETURN c.id ORDER BY c.id LIMIT 400""")
            if r[0] not in {x[0] for x in residents}][:6]
        assert len(outsiders) >= 2, "no outsiders to be the dead"
        MV1, MV2 = outsiders[0], outsiders[1]
        names = {r[0]: r[1] for r in residents}
        names[chair_id] = chair.get("name") or "the Chancellor"

        def nm(cid):
            if cid not in names:
                r = rows("MATCH (c:Character {id: $c}) RETURN c.name",
                         {"c": cid})
                names[cid] = r[0][0] if r else cid
            return names[cid]

        # --- traits, purses, opinions, acquaintance -------------------------
        def set_traits(cid, hid=(), vis=None):
            conn.execute("MATCH (c:Character {id: $c}) SET c.hidden_traits = "
                         "$h", {"c": cid, "h": list(hid)})
            if vis is not None:
                conn.execute("MATCH (c:Character {id: $c}) SET "
                             "c.visible_traits = $v", {"c": cid, "v": vis})

        def set_gold(cid, g):
            conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g",
                         {"c": cid, "g": int(g)})

        def set_opinion(a, b, score):
            conn.execute("MATCH (x:Character {id: $a})-[r:OPINION_OF]->"
                         "(y:Character {id: $b}) DELETE r", {"a": a, "b": b})
            conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b})"
                         " CREATE (x)-[:OPINION_OF {score: $s}]->(y)",
                         {"a": a, "b": b, "s": int(score)})

        def acquaint(a, b):
            for x, y in ((a, b), (b, a)):
                if not rows("MATCH (p:Character {id: $a})-[r:KNOWS_NAME]->"
                            "(q:Character {id: $b}) RETURN r.via",
                            {"a": x, "b": y}):
                    conn.execute(
                        "MATCH (p:Character {id: $a}), (q:Character {id: $b}) "
                        "CREATE (p)-[:KNOWS_NAME {via: 'scenario', "
                        "learned_minute: 0}]->(q)", {"a": x, "b": y})
                if not rows("MATCH (p:Character {id: $a})-[r:HAS_MET]->"
                            "(q:Character {id: $b}) RETURN p.id",
                            {"a": x, "b": y}):
                    conn.execute(
                        "MATCH (p:Character {id: $a}), (q:Character {id: $b}) "
                        "CREATE (p)-[:HAS_MET]->(q)", {"a": x, "b": y})

        STAGE_OPS = [
            {"op": "traits", "cid": T[0], "hidden": ["Thief"], "visible": []},
            {"op": "traits", "cid": NT[0], "hidden": ["Thief"],
             "visible": []},
            {"op": "traits", "cid": S[0], "hidden": ["Wrathful"],
             "visible": []},
            {"op": "gold", "cid": V1[0], "gold": 5000},
            {"op": "gold", "cid": V2[0], "gold": 5000},
            {"op": "gold", "cid": T[0], "gold": 40},
            {"op": "gold", "cid": NT[0], "gold": 40},
        ]
        set_opinion(S[0], Q[0], -60)
        for obs in (V1, W, V2):
            acquaint(obs[0], T[0])
            acquaint(obs[0], NT[0])
        acquaint(Q[0], S[0])
        acquaint(W[0], S[0])
        # the player pickpockets V1/V2 and Q/W look on (first test's shape)
        for a in (V1, V2, Q, W):
            for b in (V1, V2, Q, W):
                if a[0] != b[0]:
                    acquaint(a[0], b[0])

        # --- a locked door the thief holds no key to, inside the keep -------
        lock_pair = None
        try:
            from db import door_locks as dl
            for ra, rb in rows(
                    "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                    "(:LocationNode)-[:CONTAINS]->(a:LocationNode)"
                    "-[r:CONNECTS_TO]->(b:LocationNode) "
                    "WHERE r.locked = true AND a.type = 'Room' "
                    "AND b.type = 'Room' RETURN a.id, b.id ORDER BY a.id, "
                    "b.id", {"f": fort}):
                if dl.lock_engaged(conn, ra, rb):
                    holders = dl.key_holders(conn, ra, rb)
                    if T[0] not in holders:
                        lock_pair = (ra, rb)
                        break
        except Exception as exc:
            print(f"[scenario] no lock search: {exc}")

        # --- rooms: the crime rooms, the chapel, the hall ------------------
        room_rows = rows("""
            MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)
                  -[:CONTAINS]->(r:LocationNode)
            WHERE r.type = 'Room' AND r.id <> $hall
              AND NOT r.name =~ '.*[Gg]reat [Hh]all.*'
              AND NOT r.name =~ '.*[Cc]ell.*' AND NOT r.name =~ '.*[Gg]aol.*'
              AND NOT r.name =~ '.*[Dd]ungeon.*'
            RETURN r.id, r.name ORDER BY r.id""", {"fid": fort, "hall": HALL})
        prefer = [r for r in room_rows if re.search(
            r"solar|chamber|parlou?r|library|study|gallery|antechamber|lodging",
            r[1] or "", re.I)]
        pool = prefer + [r for r in room_rows if r not in prefer]
        ROOM_A, ROOM_B, ROOM_C = pool[0], pool[1], pool[2]
        CHAPEL = next((r for r in room_rows if re.search(
            r"chapel", r[1] or "", re.I)), None)
        GAOL = next((r for r in rows(
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
            "AND r.name =~ '.*[Gg]aol.*' RETURN r.id, r.name ORDER BY r.id",
            {"fid": fort})), None)

        # --- the church county (a strict faith with a head) ----------------
        church = None
        for ccid, cname in rows("MATCH (c:LocationNode) WHERE c.type = "
                                "'County' RETURN c.id, c.name ORDER BY c.id"):
            if ccid == county:
                continue
            seat = cc.seat_of(conn, ccid)
            if not seat or not seat.get("settlement_id"):
                continue
            from db import religion
            fa = religion.county_faith(conn, ccid) or ""
            if fa != "rel_catholic":
                continue
            # a married noble of the county, wed to a living spouse
            mar = rows("""
                MATCH (cty:LocationNode {id:$c})-[:CONTAINS*1..4]->
                      (l:LocationNode)<-[:LOCATED_IN]-(x:Character)
                      -[:MARRIED_TO]-(y:Character)
                WHERE coalesce(x.is_dead,false)=false
                  AND coalesce(y.is_dead,false)=false
                RETURN DISTINCT x.id, x.name, y.id, y.name
                ORDER BY x.id""", {"c": ccid})
            if mar:
                church = {"county": ccid, "name": cname, "seat": seat,
                          "faith": fa, "adulterer": mar[0][0],
                          "adulterer_name": mar[0][1], "betrayed": mar[0][2],
                          "betrayed_name": mar[0][3]}
                break
        assert church, "no strict-faith county with a head and a wed couple"
        # the adulterer's partner: any unmarried grown soul of the keep
        lover = next((r for r in free_unwed
                      if r[0] not in {x[0] for p in pairs for x in p}), None) \
            or W
        nm(church["adulterer"])
        nm(church["betrayed"])

        shire_hall = ss.hall_of(conn, county)
        assert shire_hall and shire_hall.get("structure_id"), \
            "the county town has no built Town Hall"
        hall_rooms = rows("MATCH (s:LocationNode {id: $s})-[:CONTAINS]->"
                          "(r:LocationNode) WHERE r.type = 'Room' RETURN "
                          "r.id, r.name ORDER BY r.id",
                          {"s": shire_hall["structure_id"]})
        SHIRE_ROOM = next((r for r in hall_rooms if re.search(
            r"hall|court|registry", r[1] or "", re.I)), hall_rooms[0])
        mp._clear_docket(conn, county)
        # Wednesday, eight in the morning
        conn.execute("MATCH (g:GameState) SET g.current_date = $d, "
                     "g.current_time = 480",
                     {"d": WED})
        ms.seed_day(conn, fort, FRI.toordinal())
        SC = {
            "pid": pid, "county": county, "fort": fort, "hall": HALL,
            "chair": chair_id, "names": names,
            "T": T[0], "V1": V1[0], "W": W[0], "S": S[0], "Q": Q[0],
            "V2": V2[0], "M1": M1[0], "M2": M2[0], "Z": Z[0],
            "NT": NT[0], "MV1": MV1, "MV2": MV2,
            "roomA": ROOM_A[0], "roomB": ROOM_B[0], "roomC": ROOM_C[0],
            "roomA_name": ROOM_A[1], "roomB_name": ROOM_B[1],
            "chapel": CHAPEL[0] if CHAPEL else None,
            "gaol": GAOL[0] if GAOL else None,
            "stage_ops": STAGE_OPS,
            "enrich": [T[0], V1[0], W[0], S[0], Q[0], V2[0], M1[0], NT[0]],
            "lock": list(lock_pair) if lock_pair else None,
            "shire_room": SHIRE_ROOM[0], "shire_room_name": SHIRE_ROOM[1],
            "church": church,
            "pairs": [[p[0][0], p[1][0]] for p in pairs],
            "lover": lover[0],
        }
        print(f"[scenario] player {pid[:8]}, county {county}, fort {fort}\n"
              f"  week: Wed {WED} -> Fri {FRI} (moot) -> Sun {SUN} (church + shire)\n"
              f"  hall {HALL}, Chancellor {names[chair_id]}\n"
              f"  THIEF {T[1]}  VICTIM {V1[1]}  WITNESS {W[1]}\n"
              f"  STRIKER {S[1]} -> QUARRY {Q[1]}\n"
              f"  NOBLE THIEF {NT[1]} -> VICTIM {V2[1]} (household)\n"
              f"  MURDERERS {M1[1]}, {M2[1]}; FUGITIVE {Z[1]}\n"
              f"  rooms A {ROOM_A[1]}, B {ROOM_B[1]}, C {ROOM_C[1]}; "
              f"chapel {CHAPEL}; gaol {GAOL}; lock {lock_pair}\n"
              f"  church county {church['name']} ({church['faith']}), "
              f"head {church['seat']['head_id']}; adulterer "
              f"{church['adulterer_name']} (wed to {church['betrayed_name']})"
              f"; fornicators {len(pairs)} pair(s)", flush=True)
    finally:
        fp.close_world(db, conn)

    class ShimServer(sh.ScenarioServer):
        """ScenarioServer, but the process is THIS file in --serve mode."""
        def __enter__(self):
            os.makedirs(self.world_dir, exist_ok=True)
            self._log_file = open(self.log_path, "w", encoding="utf-8",
                                  errors="replace")
            cmd = [self.python_exe, os.path.abspath(__file__), "--serve",
                   str(self.port)]
            self.proc = subprocess.Popen(
                cmd, cwd=self.backend_dir, env=self.build_env(),
                stdout=self._log_file, stderr=subprocess.STDOUT)
            try:
                self.wait_healthy()
            except Exception:
                self.shutdown()
                raise
            return self

    server = ShimServer(backend_dir, work_dir, port=PORT, probe=True,
                        no_llm=False)
    rc = 1
    try:
        with server:
            run_week(c1, server, SC, work_dir)
        rc = 0 if not c1.FAILED else 1
    except Exception as exc:
        import traceback
        traceback.print_exc()
        c1.FAILED.append(f"scenario crashed: {exc}")
        rc = 1
    finally:
        try:
            c1.kill_port_owner(server.port)
        except Exception as exc:
            print(f"[scenario] port cleanup: {exc}")
        with open(os.path.join(work_dir, "transcript.json"), "w",
                  encoding="utf-8") as f:
            json.dump({"lines": c1.LINES, "timings": c1.TIMINGS,
                       "notes": c1.NOTES, "passed": c1.PASSED,
                       "failed": c1.FAILED}, f, indent=1, ensure_ascii=False)
    c1.print_report()
    print(f"[scenario] work dir kept at {work_dir}", flush=True)
    sys.exit(rc)


# ---------------------------------------------------------------------------
# helpers on a running server
# ---------------------------------------------------------------------------

def _abs_now(c1, server) -> int:
    r = c1.q(server, "MATCH (g:GameState) RETURN g.current_date, "
                     "g.current_time")
    d = datetime.date.fromisoformat(str(r[0][0])[:10])
    return d.toordinal() * 1440 + int(r[0][1])


def _clock(c1, server):
    r = c1.q(server, "MATCH (g:GameState) RETURN g.current_date, "
                     "g.current_time")
    return str(r[0][0])[:10], int(r[0][1])


def _state(server, cid):
    return server.get(f"/api/test/state/{cid}")


def _tick(server, minutes):
    return server.post("/api/tick", {"minutes": int(minutes),
                                     "skip_idle": True}, timeout=300)


def _tick_until(c1, server, date_s, hhmm, step=10):
    """Advance with /api/tick (skip_idle) to `date_s` `hh:mm`, in strides."""
    target = datetime.date.fromisoformat(date_s).toordinal() * 1440 \
        + c1.mins(hhmm)
    for _ in range(600):
        now = _abs_now(c1, server)
        if now >= target:
            return now
        _tick(server, min(step, target - now))
    return _abs_now(c1, server)


def _deed_rows(c1, server, kind, actor):
    return c1.q(server,
                "MATCH (a:Character {id: $a})-[r:INVOLVED_IN]->(d:Deed) "
                "WHERE r.role = 'actor' AND d.kind = $k "
                "RETURN d.id, d.victim_id, d.minute, d.place_id, d.crime_key "
                "ORDER BY d.minute, d.id", {"a": actor, "k": kind})


def _seers(c1, server, deed_id, exclude):
    return [r[0] for r in c1.q(
        server, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                "WHERE k.via STARTS WITH 'saw' RETURN c.id ORDER BY c.id",
        {"d": deed_id}) if r[0] != exclude]


def _case_of_deed(c1, server, deed_id):
    r = c1.q(server, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id, "
                     "k.state, k.court, k.accuser_id, k.accused_id, k.crime, "
                     "k.event_id, k.county_id ORDER BY k.id", {"d": deed_id})
    return r[0] if r else None


def _log_lines(server, mark, pat):
    return [l for l in server.log_text()[mark:].splitlines()
            if re.search(pat, l)]


def _witness_pulses(c1, server, mark, want, max_pulses=12):
    """Pulse (the real lane) until `want` [witness] lines are seen."""
    choices = {}
    for _ in range(max_pulses):
        server.post("/api/idle/pulse", {}, timeout=240)
        lt = server.log_text()[mark:]
        for m in re.finditer(r"\[witness\] (.+?) saw (\S+): (\w+)"
                             r"(?: \(case (\S+)\))?( \(burst in\))?", lt):
            choices[m.group(1)] = (m.group(3), m.group(4), bool(m.group(5)))
        if len(choices) >= want:
            break
        time.sleep(5.2)
    return choices


def _nudge(server, cid, intent):
    r = server.nudge(cid, intent)
    time.sleep(5.2)          # above the server's pulse throttle
    return r


# ---------------------------------------------------------------------------
# THE WEEK
# ---------------------------------------------------------------------------

def run_week(c1, server, S, work_dir):
    check, note = c1.check, c1.note
    N = S["names"]
    PID, FORT, COUNTY, HALL = S["pid"], S["fort"], S["county"], S["hall"]
    T, V1, W, SS, Q = S["T"], S["V1"], S["W"], S["S"], S["Q"]
    V2, NT, M1, M2, Z = S["V2"], S["NT"], S["M1"], S["M2"], S["Z"]
    server.wait_healthy(timeout_s=240)
    server.wait_llama(timeout_s=300)
    check("the realm answers on a world copy, the model is up", True)

    # ---- the first tick of a jumped-ahead world: the daily passes replay
    mark = len(server.log_text())
    t0 = time.time()
    r = server.post("/api/tick", {"minutes": 1, "skip_idle": True},
                    timeout=900)
    print(f"[scenario] first tick: date {r.get('date')} time {r.get('time')} "
          f"({time.time() - t0:.0f}s of replay)", flush=True)
    c1.TIMINGS.append({"step": "first tick (replay of the jump)",
                       "secs": round(time.time() - t0, 1)})
    wiped = server.post("/api/test/wipe_docket", {"county": COUNTY})
    note(f"first tick replayed the missed days; docket noise wiped: "
         f"{wiped['wiped']}")
    for k in (S["church"]["county"],):
        server.post("/api/test/wipe_docket", {"county": k})
    # ---- flesh out the speaking cast (the real model writes their sheets)
    t0 = time.time()
    for cid in S["enrich"]:
        try:
            er = server.post("/api/test/enrich", {"cid": cid}, timeout=240)
        except Exception as exc:
            er = {"error": repr(exc)}
        print(f"  enrich {N.get(cid, cid)}: {er}", flush=True)
        check(f"stage: {N.get(cid, cid)} is fleshed out (not thin)",
              er.get("now_thin") is False, str(er))
    c1.TIMINGS.append({"step": "enrich the cast",
                       "secs": round(time.time() - t0, 1)})
    server.post("/api/test/stage", {"ops": S["stage_ops"]})
    gold0_player = _state(server, PID)

    safe = {"hp0": gold0_player["health"]}
    arc_guard(c1, "D", arc_d, server, S)
    arc_guard(c1, "F1", arc_f_hue, server, S)
    arc_guard(c1, "E-stage", arc_e_stage, server, S)
    arc_guard(c1, "B", arc_b_player, server, S)
    arc_guard(c1, "F2", arc_f_moot, server, S)
    arc_guard(c1, "E+G", arc_sunday, server, S)
    arc_guard(c1, "SAFE", arc_safety, server, S, safe)

    lt = server.log_text()
    for bad in ("[moot] convene failed", "[moot] proceed failed",
                "[moot] doom failed", "[moot] the rising failed",
                "[shire] convene failed", "[shire] doom failed",
                "[witness] deed lane failed", "Traceback"):
        check(f"the server log never shows '{bad}'", bad not in lt,
              next((l for l in lt.splitlines() if bad in l), ""))
    S["server_log_path"] = server.log_path


def arc_guard(c1, name, fn, *a):
    """One arc: an exception in it is a FAIL, never the end of the week."""
    print(f"\n=== ARC {name} ===", flush=True)
    try:
        fn(c1, *a)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        c1.FAILED.append(f"ARC {name} crashed: {exc!r}")
        print(f"FAIL ARC {name} crashed: {exc!r}", flush=True)


# ---------------------------------------------------------------------------
# ARC D - the NPC crime lane (C2a / C2b), through the real pulse
# ---------------------------------------------------------------------------

def arc_d(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    T, V1, W, SS, Q = S["T"], S["V1"], S["W"], S["S"], S["Q"]
    V2, NT = S["V2"], S["NT"]
    PID = S["pid"]
    ROOM = S["roomA"]
    server.get(f"/api/dev/teleport/{ROOM}")
    c1.place_all(server, [T, V1, W], ROOM, pin=90)

    # --- D1: the thief steals (nudge steal -> _execute -> _execute_crime)
    seen_deed, taken_deed = None, None
    attempts = []
    for k in range(1, 13):
        mark = len(server.log_text())
        g_t0 = _state(server, T)["gold"]
        g_v0 = _state(server, V1)["gold"]
        before = {r[0] for r in _deed_rows(c1, server, "theft", T)}
        _nudge(server, T, "steal")
        after = _deed_rows(c1, server, "theft", T)
        new = [r for r in after if r[0] not in before]
        gl = _log_lines(server, mark, r"\[crime\]|\[nudge\]|brood by demotion")
        st_t, st_v = _state(server, T), _state(server, V1)
        attempts.append({"k": k, "new_deeds": len(new),
                         "thief_gold": (g_t0, st_t["gold"]),
                         "victim_gold": (g_v0, st_v["gold"]), "log": gl[:3]})
        print(f"  steal attempt {k}: new deeds {len(new)}, thief gold "
              f"{g_t0}->{st_t['gold']}, victim {g_v0}->{st_v['gold']} {gl[:2]}",
              flush=True)
        if new:
            did = new[-1][0]
            seers = _seers(c1, server, did, T)
            if seers and seen_deed is None:
                seen_deed = (did, mark, seers)
                break
            if not seers and taken_deed is None:
                taken_deed = did
        _tick(server, 16)             # a new keyed 15-minute bucket
        c1.place_all(server, [T, V1, W], ROOM, pin=90)
    note("ARC D steal attempts: " + json.dumps(attempts, default=str))
    check("D1: a nudged steal ran through the REAL pulse: coin moved and a "
          "THEFT deed is on the book (the thief the actor, the mark the "
          "victim)",
          any(a["new_deeds"] for a in attempts)
          and any(a["victim_gold"][1] < a["victim_gold"][0] for a in attempts),
          json.dumps(attempts, default=str)[:600])
    if taken_deed:
        kd = c1.q(server, "MATCH (c:Character {id: $t})-[k:KNOWS_DEED]->"
                          "(d:Deed {id: $d}) RETURN k.via",
                  {"t": T, "d": taken_deed})
        check("D1b: an UNSEEN taking is still a deed the doer knows ('did')",
              bool(kd) and kd[0][0] == "did", str(kd))
    check("D1c: a SEEN taking was reached (a witness 'saw' it)",
          seen_deed is not None, json.dumps(attempts, default=str)[:600])
    if seen_deed:
        did, mark, seers = seen_deed
        S["d_theft_deed"] = did
        case = _case_of_deed(c1, server, did)
        print(f"  seen theft deed {did}; seers {[N.get(s, s) for s in seers]};"
              f" case {case}", flush=True)
        check("D1d: the catch minted a CASE for the deed "
              "(sneak_state.catch_sneaker -> mint_from_caught)",
              case is not None, str(case))
        S["d_theft_case"] = case[0] if case else None
        # the witness lane runs on the real pulse
        choices = _witness_pulses(c1, server, mark, want=len(seers),
                                  max_pulses=14)
        print(f"  witness dice -> {choices}", flush=True)
        note(f"ARC D witness choices: {json.dumps(choices)}")
        check("D1e: the witnesses took their urgent turn "
              "(deed_witness.resolve on the pulse)", bool(choices),
              str(choices))
        case = _case_of_deed(c1, server, did)
        S["d_theft_case"] = case[0] if case else S.get("d_theft_case")
        print(f"  case after the witnesses: {case}", flush=True)
        if any(c[0] == "confront" for c in choices.values()):
            c1.drain_scene(server, "D1", N)
        # press by the victim if the dice did not (the production door); the
        # pressed case is Friday's moot matter
        if case and case[1] not in ("accused", "bound_over"):
            res = server.post("/api/test/press",
                              {"knower": V1, "deed_id": did})
            note(f"ARC D: the witnesses did not press; {N.get(V1)} pressed "
                 f"via deeds.press -> {res.get('case_id')}")
            case = _case_of_deed(c1, server, did)
        check("D1f: the theft case stands 'accused' for the lord's moot "
              "(court hall - a commoner)",
              bool(case) and case[1] == "accused" and case[2] == "hall",
              str(case))
        S["d_theft_case"] = case[0] if case else None

    # --- D2: the striker strikes the quarry
    c1.place_all(server, [SS, Q, W], ROOM, pin=90)
    strike_deed = None
    for k in range(1, 6):
        mark = len(server.log_text())
        before = {r[0] for r in _deed_rows(c1, server, "assault", SS)}
        _nudge(server, SS, "strike")
        new = [r for r in _deed_rows(c1, server, "assault", SS)
               if r[0] not in before]
        gl = _log_lines(server, mark, r"\[crime\]|\[nudge\]|demotion")
        print(f"  strike attempt {k}: new assault deeds {len(new)} {gl[:2]}",
              flush=True)
        if new:
            strike_deed = new[-1][0]
            break
        _tick(server, 16)
        c1.place_all(server, [SS, Q, W], ROOM, pin=90)
    check("D2: a nudged strike ran the real lane: an ASSAULT deed, the "
          "striker the actor, the quarry the victim",
          strike_deed is not None, "")
    if strike_deed:
        dv = c1.q(server, "MATCH (d:Deed {id: $d}) RETURN d.victim_id, "
                          "d.crime_key", {"d": strike_deed})
        check("D2b: ...victim is the quarry, crime key 'assault'",
              bool(dv) and dv[0][0] == Q and dv[0][1] == "assault", str(dv))
        knowers = [r[0] for r in c1.q(
            server, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                    "RETURN c.id", {"d": strike_deed})]
        check("D2c: the quarry knows it (saw), as do the room's eyes",
              Q in knowers, str(knowers))
        check("D2d: NO case until somebody presses (record_assault's law)",
              _case_of_deed(c1, server, strike_deed) is None)
        res = server.post("/api/test/press", {"knower": Q,
                                              "deed_id": strike_deed})
        case = res.get("case") or {}
        print(f"  the quarry presses: {case.get('state')}/{case.get('court')}",
              flush=True)
        check("D2e: pressed, the assault case stands 'accused' at the hall "
              "moot", case.get("state") == "accused"
              and case.get("court") == "hall", str(case)[:300])
        S["d_assault_case"] = res.get("case_id")

    # --- D3: the thief picks a lock
    if S["lock"]:
        ra, rb = S["lock"]
        c1.place_all(server, [T], ra, pin=60)
        got = None
        for k in range(1, 8):
            before = {r[0] for r in _deed_rows(c1, server, "housebreak", T)}
            mark = len(server.log_text())
            _nudge(server, T, "pick_lock")
            new = [r for r in _deed_rows(c1, server, "housebreak", T)
                   if r[0] not in before]
            gl = _log_lines(server, mark, r"\[crime\]|demotion")
            print(f"  pick_lock attempt {k}: housebreak deeds {len(new)} "
                  f"{gl[:2]}", flush=True)
            if new:
                got = new[-1]
                break
            _tick(server, 16)
            c1.place_all(server, [T], ra, pin=60)
        check("D3: a nudged pick_lock opened the door and recorded a "
              "HOUSEBREAK deed (or the rattle drew a watcher)",
              got is not None, "no housebreak in 7 attempts (the dice, or "
              "the lock held)")
    else:
        note("ARC D3 SKIPPED: no keyed lock inside the keep for the thief to "
             "pick (scenario limitation of this world)")

    # --- D4: the NOBLE thief steals from the household
    c1.place_all(server, [NT, V2, W], S["roomB"], pin=90)
    server.get(f"/api/dev/teleport/{S['roomB']}")
    noble_deed = None
    for k in range(1, 13):
        mark = len(server.log_text())
        before = {r[0] for r in _deed_rows(c1, server, "theft", NT)}
        _nudge(server, NT, "steal")
        new = [r for r in _deed_rows(c1, server, "theft", NT)
               if r[0] not in before]
        gl = _log_lines(server, mark, r"\[crime\]|demotion")
        print(f"  noble steal attempt {k}: new theft deeds {len(new)} "
              f"{gl[:2]}", flush=True)
        if new:
            did = new[-1][0]
            if _seers(c1, server, did, NT):
                noble_deed = (did, mark)
                break
        _tick(server, 16)
        c1.place_all(server, [NT, V2, W], S["roomB"], pin=90)
    check("D4: the noble thief stole through the same lane, and was SEEN",
          noble_deed is not None, "")
    if noble_deed:
        did, mark = noble_deed
        S["d_noble_deed"] = did
        case = _case_of_deed(c1, server, did)
        print(f"  noble theft case: {case}", flush=True)
        choices = _witness_pulses(c1, server, mark,
                                  want=len(_seers(c1, server, did, NT)),
                                  max_pulses=14)
        print(f"  witness dice -> {choices}", flush=True)
        note(f"ARC D noble witness choices: {json.dumps(choices)}")
        if any(c[0] == "confront" for c in choices.values()):
            c1.drain_scene(server, "D4", N)
        case = _case_of_deed(c1, server, did)
        print(f"  noble case after the witnesses: {case}", flush=True)
        S["d_noble_case"] = case[0] if case else None
        check("D4b: the noble's case routes to the SHIRE (court_for)",
              bool(case) and case[2] == "shire", str(case))


# ---------------------------------------------------------------------------
# ARC F1 - the arm of the law: hue, guards, the cell, mainprise, sanctuary
# ---------------------------------------------------------------------------

def _case_row(c1, server, case_id):
    r = c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.state, k.court, "
                     "k.accuser_id, k.accused_id, k.crime, k.event_id, "
                     "k.deed_id", {"k": case_id})
    return r[0] if r else None


def arc_f_hue(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    FORT = S["fort"]
    T, NT, Z = S["T"], S["NT"], S["Z"]
    # ---- the commoner: the cry, the guards, the cell
    case_id = S.get("d_theft_case")
    if not case_id:
        check("F1: a commoner case exists to hue", False,
              "ARC D reached no seen theft")
    else:
        row = _case_row(c1, server, case_id)
        ev = row[5]
        print(f"  hue on {N[T]} for case {case_id} ({row[0]}), event {ev}",
              flush=True)
        c1.place_all(server, [T], S["roomA"], pin=0)
        server.get(f"/api/dev/teleport/{S['roomA']}")
        hue = server.post("/api/test/hue", {
            "quarry": T, "fort": FORT, "event_id": ev, "raised_by": S["V1"]})
        check("F1: the cry goes up on the thief (raise_hue)", bool(hue), str(hue))
        mark = len(server.log_text())
        seized = None
        for i in range(40):
            server.post("/api/idle/pulse", {}, timeout=240)
            _tick(server, 2)
            st = _state(server, T)
            if st["gaoled_until_day"]:
                seized = st
                break
            time.sleep(1.0)
        hl = _log_lines(server, mark, r"\[justice\]|hue|escort|\[crime\]")
        print("  hue log:\n   " + "\n   ".join(l[:180] for l in hl[:12]),
              flush=True)
        check("F1b: a guard answered the cry, seized the commoner and the "
              "cell holds him (gaoled_until_day set)", seized is not None,
              str(_state(server, T)))
        # the walk to the cell: let the escort finish
        for i in range(25):
            st = _state(server, T)
            gl = (st.get("graph_loc") or [None, "", ""])[1] or ""
            live = st.get("live_room")
            if re.search(r"cell|gaol", gl, re.I) or (
                    live and live == S["gaol"]):
                break
            _tick(server, 2)
            server.post("/api/idle/pulse", {}, timeout=240)
        st = _state(server, T)
        print(f"  T after the escort: {st['graph_loc']} live {st['live_room']}"
              f" gaoled {st['gaoled_until_day']}", flush=True)
        check("F1c: ...escorted to a real cell (walk-only law: the Gaol / "
              "cell room is where he stands or is anchored)",
              bool(re.search(r"cell|gaol", str((st.get("graph_loc") or ["", ""])[1]),
                             re.I)) or st.get("live_room") == S["gaol"],
              f"{st['graph_loc']} / {st['live_room']} (gaol {S['gaol']})")
        row = _case_row(c1, server, case_id)
        check("F1d: his case stands 'accused' in the lord's moot (court "
              "hall), not the shire", row[0] == "accused" and row[1] == "hall",
              str(row))

    # ---- the noble: released on pledges, bound over to the shire
    ncase = S.get("d_noble_case")
    if not ncase:
        check("F2: a noble case exists to hue", False,
              "ARC D reached no seen noble theft")
    else:
        row = _case_row(c1, server, ncase)
        ev = row[5]
        def chase(label):
            """Raise the cry on the noble and give the guards 84 game
            minutes of the real pulse. Returns (seized, alive): seized when
            the cry ended before it ran out."""
            c1.place_all(server, [NT], S["roomB"], pin=100)  # hold the quarry
            server.get(f"/api/dev/teleport/{S['roomB']}")
            server.post("/api/test/hue", {"quarry": NT, "fort": FORT,
                                          "event_id": ev,
                                          "raised_by": S["V2"]})
            t_raise = _abs_now(c1, server)
            for i in range(42):
                server.post("/api/idle/pulse", {}, timeout=240)
                _tick(server, 2)
                hues = server.get("/api/test/hues")
                ch = (hues.get("chasers") or {}).get(NT)
                if i % 6 == 0:
                    g = _state(server, ch["guard"]) if ch else None
                    print(f"  [{label}] iter {i}: chaser {ch}; guard at "
                          f"{(g or {}).get('live_room')} (quarry in "
                          f"{_state(server, NT).get('live_room')})",
                          flush=True)
                if NT not in (hues.get("hue") or {}):
                    break
                time.sleep(1.0)
            t_end = _abs_now(c1, server)
            hues = server.get("/api/test/hues")
            alive = NT in (hues.get("hue") or {})
            rolls = server.post("/api/test/hue_rolls", {
                "quarry": NT, "from": t_raise, "to": t_end})
            print(f"  [{label}] keyed seize rolls over {t_end - t_raise} min "
                  f"(a guard in the room seizes when < 0.7): "
                  f"{rolls.get('rolls')}; cry still alive: {alive}; chaser "
                  f"entry: {(hues.get('chasers') or {}).get(NT)}",
                  flush=True)
            note(f"noble hue [{label}]: rolls {rolls.get('rolls')}; alive "
                 f"after {t_end - t_raise} min: {alive}")
            return (not alive), alive

        seized, alive = chase("natural dice")
        st = _state(server, NT)
        check("F2a: the cry on the noble ENDS in a seizure: a guard comes "
              "and takes him, or keeps coming until the cry runs out",
              seized, f"cry alive={alive}, gaoled {st['gaoled_until_day']}; "
              f"a guard stood in his room, rolled >= 0.7, his 20-minute hold "
              f"lapsed, he went off, and _chasers still says 'already on the "
              f"way'")
        if not seized:
            # the lane stalled: stand the cry down BEFORE it runs out (a
            # run-out marks the case 'absconded' and outlaws a man who never
            # left his room - see the report), then wait for dice that fall
            # kindly and raise it again
            server.post("/api/test/clear_hue", {"quarry": NT})
            for _ in range(24):
                now = _abs_now(c1, server)
                rl = server.post("/api/test/hue_rolls", {
                    "quarry": NT, "from": now, "to": now + 45}).get("rolls")
                if all(r[1] < 0.7 for r in rl[:3]):
                    break
                _tick(server, 15)
            seized, alive = chase("kind dice")
        st = _state(server, NT)
        row = _case_row(c1, server, ncase)
        check("F2: the noble was seized and RELEASED ON PLEDGES (mainprise): "
              "no cell, no pre-trial term", seized
              and not st["gaoled_until_day"], f"{st}")
        check("F2b: ...and his case is BOUND OVER to the shire",
              row[0] == "bound_over" and row[1] == "shire", str(row))
        # the pressing: the victim presses the noble's deed too, so the
        # shire's docket is the bound case with an accuser
        if not row[2]:
            server.post("/api/test/press", {"knower": S["V2"],
                                            "deed_id": row[6]})
        S["d_noble_case"] = ncase

    # ---- sanctuary: a fugitive stands in the chapel
    if S["chapel"]:
        c1.place_all(server, [Z], S["chapel"], pin=100)   # hold him there
        server.post("/api/test/hue", {"quarry": Z, "fort": FORT,
                                      "event_id": "", "raised_by": S["W"]})
        mark = len(server.log_text())
        print(f"  sacred probe: {server.post('/api/test/sacred', {'room': S['chapel']})}",
              flush=True)
        pr = server.post("/api/test/pursuit", {"quarry": Z})
        print(f"  ONE direct hue_pursuit_check on Z in the chapel: {pr}",
              flush=True)
        note(f"direct pursuit check on the fugitive in the chapel: {pr}")
        for i in range(8):
            server.post("/api/idle/pulse", {}, timeout=240)
            _tick(server, 2)
            time.sleep(1.0)
            zs = _state(server, Z)
            raw = c1.q(server, "MATCH (c:Character {id: $c}) RETURN "
                               "c.sanctuary_since_day", {"c": Z})
            print(f"  Z iter {i}: live {zs.get('live_room')} (chapel "
                  f"{S['chapel']}), since(state) {zs['sanctuary_since_day']}"
                  f" since(raw query) {raw}, hue "
                  f"{Z in (server.get('/api/test/hues').get('hue') or {})}",
                  flush=True)
        st = _state(server, Z)
        print(f"  Z in the chapel: since {st['sanctuary_since_day']}, "
              f"gaoled {st['gaoled_until_day']}, loc {st['graph_loc']}",
              flush=True)
        raw = c1.q(server, "MATCH (c:Character {id: $c}) RETURN "
                           "c.sanctuary_since_day", {"c": Z})
        since = int((raw[0][0] if raw and raw[0][0] is not None else 0) or 0)
        check("F3: SANCTUARY - the hue halts at the chapel door: the "
              "fugitive is not seized (he stood there through the cry) and "
              "the clock of forty days started (sanctuary_since_day)",
              not st["gaoled_until_day"]
              and st["live_room"] == S["chapel"] and since > 0,
              f"raw since {raw}; {st}")
        server.post("/api/test/clear_hue", {"quarry": Z})
    else:
        note("ARC F3 SKIPPED: the keep has no Chapel room")


# ---------------------------------------------------------------------------
# ARC E (staging) - the church court's wrongs
# ---------------------------------------------------------------------------

def arc_e_stage(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    ch = S["church"]
    place = ch["seat"]["settlement_id"]
    cases = {}
    # E1: adultery - a wed lord and a soul not his wife, seen by his wife
    r = server.post("/api/test/intimacy", {
        "a": ch["adulterer"], "b": S["lover"], "place": place,
        "witnesses": [ch["betrayed"]]})
    deed = r.get("deed") or {}
    print(f"  adultery deed: {r.get('deed_id')} crime "
          f"{deed.get('crime_key')} forum {deed.get('forum')} county "
          f"{deed.get('county_id')}", flush=True)
    check("E1: an intimacy of a wed man under a strict county faith is the "
          "wrong ADULTERY, forum 'church' (deeds.law_of)",
          deed.get("crime_key") == "adultery"
          and deed.get("forum") == "church", str(deed))
    if r.get("deed_id") and deed.get("crime_key"):
        p = server.post("/api/test/press", {"knower": ch["betrayed"],
                                            "deed_id": r["deed_id"]})
        case = p.get("case") or {}
        print(f"  adultery case: {case.get('id')} {case.get('state')}/"
              f"{case.get('court')}", flush=True)
        check("E1b: the wife presses it: the case is court 'church', "
              "'accused'", case.get("court") == "church"
              and case.get("state") == "accused", str(case)[:300])
        cases["adultery"] = case.get("id")
    # E2: fornication - two unwed souls, each pair its own deed
    for i, pair in enumerate(S["pairs"]):
        r = server.post("/api/test/intimacy", {
            "a": pair[0], "b": pair[1], "place": place,
            "witnesses": [ch["betrayed"]]})
        deed = r.get("deed") or {}
        if i == 0:
            check("E2: an unwed full intimacy is FORNICATION (AGAINST NATURE "
                  "for a pair of one sex), forum 'church'",
                  deed.get("crime_key") in ("fornication", "against_nature")
                  and deed.get("forum") == "church", str(deed))
        if r.get("deed_id") and deed.get("crime_key"):
            p = server.post("/api/test/press", {"knower": ch["betrayed"],
                                                "deed_id": r["deed_id"]})
            case = p.get("case") or {}
            cases[f"fornication{i}"] = case.get("id")
    # E3: the PLAYER stands accused before the church
    mint = server.post("/api/test/mint", {
        "event_id": "arc2_player_adultery", "crime": "adultery",
        "accused": S["pid"], "accuser": ch["betrayed"], "fort": "",
        "county": ch["county"], "state": "accused", "court": "church"})
    print(f"  player church case: {mint.get('case')}", flush=True)
    check("E3: a church case against the PLAYER is minted (court church)",
          bool(mint.get("case")) and mint["case"]["court"] == "church",
          str(mint)[:300])
    cases["player"] = mint.get("case_id")
    S["church_cases"] = cases
    note(f"church docket staged: {cases}")
    row = c1.q(server, "MATCH (k:CaseNode) WHERE k.court = 'church' "
                       "RETURN k.id, k.crime, k.state, k.county_id "
                       "ORDER BY k.id")
    print(f"  church cases on the books: {row}", flush=True)
    S["church_open_before"] = {r[0] for r in row}


# ---------------------------------------------------------------------------
# ARC B - the player's own crime (the shire's summons)
# ---------------------------------------------------------------------------

def arc_b_player(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    PID = S["pid"]
    V1, V2, W, Q = S["V1"], S["V2"], S["W"], S["Q"]
    room = S["roomC"]
    server.get(f"/api/dev/teleport/{room}")
    c1.place_all(server, [V2, V1, W, Q], room, pin=400)
    res_seen = None
    tries = []
    for i in range(12):
        mark_c = V2 if i % 2 == 0 else V1
        r, secs = c1.timed_post(server, "/api/crime/pickpocket",
                                {"target_id": mark_c})
        tries.append({"i": i, "mark": N[mark_c], "ok": r.get("ok"),
                      "seen": r.get("seen"), "felt": r.get("felt"),
                      "reason": r.get("reason")})
        print(f"  pickpocket try {i}: {tries[-1]}", flush=True)
        if r.get("seen"):
            mine_now = c1.q(server, "MATCH (k:CaseNode) WHERE k.accused_id = "
                                    "$p AND k.crime = 'theft' RETURN k.id",
                            {"p": PID})
            if mine_now:
                res_seen = r
                break
            print("  (seen, but not by one who knew the lord's face: a "
                  "case against nobody - try again)", flush=True)
        _tick(server, 16)
        c1.place_all(server, [V2, V1, W, Q], room, pin=400)
        server.get(f"/api/dev/teleport/{room}")
    note("ARC B pickpocket tries: " + json.dumps(tries))
    check("B: the lord's own pickpocket was SEEN", res_seen is not None,
          json.dumps(tries))
    if not res_seen:
        return
    caught = res_seen.get("caught")
    if isinstance(caught, dict):
        txt = ""
        for k in ("line", "speech", "text", "narration", "message"):
            if caught.get(k):
                txt = str(caught[k])
                break
        c1.record_line("B", "witness-reaction", str(
            caught.get("who") or caught.get("npc_name") or "witness"),
            txt or json.dumps(caught), 0.0)
    rows = c1.q(server, "MATCH (k:CaseNode) WHERE k.accused_id = $p "
                        "AND k.crime = 'theft' RETURN k.id, k.state, k.court, "
                        "k.deed_id, k.accuser_id ORDER BY k.minted_minute "
                        "DESC", {"p": PID})
    print(f"  cases against the lord: {rows}", flush=True)
    check("B1: a theft case against the lord, court 'shire' (he is noble)",
          bool(rows) and rows[0][2] == "shire", str(rows))
    if not rows:
        return
    case_id, state, court, deed_id, accuser = rows[0]
    S["b_case"], S["b_deed"] = case_id, deed_id
    seers = _seers(c1, server, deed_id, PID)
    print(f"  seers: {[N.get(s, s) for s in seers]}", flush=True)
    # the witness presses (the production door); a witness of his household
    presser = seers[0] if seers else V2
    p = server.post("/api/test/press", {"knower": presser,
                                        "deed_id": deed_id})
    if not p.get("case_id"):
        note("ARC B: the witness's own inline reaction (the pickpocket "
             "route's `caught` turn) had ALREADY pressed it - deeds.press "
             "has nothing left to do")
    row = c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.state, k.court, "
                       "k.detail", {"k": case_id})
    case = {"state": row[0][0], "court": row[0][1],
            "detail_obj": json.loads(row[0][2] or "{}")} if row else {}
    print(f"  the case after the witness: {case.get('state')}/"
          f"{case.get('court')} detail {case.get('detail_obj')}", flush=True)
    check("B2: pressed, the lord's case is BOUND OVER to the shire (the "
          "shire's docket is bound cases)", case.get("state") == "bound_over"
          and case.get("court") == "shire", str(case)[:300])
    det = case.get("detail_obj") or {}
    check("B3: the law TOLD him: a sealed summons to the next quarter day "
          "(on_pressed: summons_sent, summons_for Lady Day)",
          bool(det.get("summons_sent"))
          and int(det.get("summons_for") or 0) == SUN_ORD(), str(det))
    letters = c1.q(server, "MATCH (i:ItemNode) WHERE i.blob CONTAINS "
                           "'court_summons' RETURN i.id, i.blob ORDER BY i.id")
    print(f"  summons letters: {[(l[0], json.loads(l[1]).get('recipient_cid'), json.loads(l[1]).get('body')) for l in letters]}",
          flush=True)
    check("B3b: ...the sealed SUMMONS letter exists, addressed to the lord, "
          "in the law's fixed form", any(
              json.loads(l[1]).get("recipient_cid") == PID
              and "By order of the shire" in (json.loads(l[1]).get("body")
                                              or "") for l in letters),
          str(letters)[:300])
    S["b_presser"] = presser
    roll = server.get("/api/justice/cases")
    note(f"ARC B Moot Roll 'mine': {json.dumps(roll.get('mine'))}")
    check("B4: the Moot Roll answers and shows the lord his own matter",
          "mine" in roll, str(list(roll)))


def SUN_ORD():
    return SUN.toordinal()


# ---------------------------------------------------------------------------
# ARC F2 - the lord's moot: stocks, the lash, the rope, the pardon
# ---------------------------------------------------------------------------

def arc_f_moot(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    PID, FORT, HALL = S["pid"], S["fort"], S["hall"]
    T, SS, M1, M2 = S["T"], S["S"], S["M1"], S["M2"]
    # ---- the murder of the docket: a commoner slays; the case is the moot's
    sl = server.post("/api/test/slay", {"killer": M1, "victim": S["MV1"],
                                        "accuser": S["V1"], "fort": FORT})
    case = sl.get("case") or {}
    print(f"  murder case: {case.get('id')} {case.get('state')}/"
          f"{case.get('court')}", flush=True)
    check("F2m: a commoner's murder is the lord's MOOT matter (court hall, "
          "'accused' - the right of the gallows)",
          case.get("court") == "hall" and case.get("state") == "accused",
          str(case)[:300])
    S["m1_case"] = case.get("id")
    # ---- to Friday morning
    server.post("/api/test/clear_orders", {"cids": [
        S["V1"], S["W"], S["S"], S["Q"], S["V2"], S["NT"], S["Z"],
        S["M1"], S["M2"]]})
    # the lord's own accuser stands in the hall already: the lodging he was
    # staged in is a private room whose door the staging, not the castle,
    # keeps shut (a scenario artifact, not the call under test)
    c1.place_all(server, [S["V1"]], S["hall"], pin=0)
    date_s, tm = _clock(c1, server)
    print(f"  the clock: {date_s} {tm}", flush=True)
    _tick_until(c1, server, str(FRI), "08:30", step=60)
    server.get(f"/api/dev/teleport/{S['roomA']}")
    docket = c1.q(server, "MATCH (k:CaseNode) WHERE k.county_id = $c AND "
                          "k.state = 'accused' AND k.court = 'hall' RETURN "
                          "k.id, k.crime, k.accused_id ORDER BY k.id",
                  {"c": S["county"]})
    print(f"  Friday's docket: {[(d[1], N.get(d[2], d[2])) for d in docket]}",
          flush=True)
    mark = len(server.log_text())
    r = c1.tick_to(server, "09:00", step=5)
    lt = c1.log_since(server, mark)
    for ln in lt.splitlines():
        if ln.startswith("[moot]"):
            print("   ", ln[:200])
    check("F2a: the calendar's own call went out", "[moot] the court is "
          "called" in lt, lt[-500:])
    server.get(f"/api/dev/teleport/{HALL}")
    for _ in range(25):
        mo = (server.room() or {}).get("moot") or {}
        if mo and mo.get("at_board", 0) >= mo.get("expected", 99):
            break
        _tick(server, 2)
    mo = (server.room() or {}).get("moot") or {}
    print(f"  room.moot = {mo}", flush=True)
    check("F2a2: the cast, ACCUSED PRISONER AND ALL, walked to the hall "
          "(at_board == expected)", bool(mo)
          and mo.get("at_board") == mo.get("expected"),
          f"{mo.get('at_board')}/{mo.get('expected')}")
    if mo and mo.get("at_board") != mo.get("expected"):
        ev = c1.q(server, "MATCH (e:EventNode {id: $e}) RETURN e.detail",
                  {"e": mo.get("ev_id")})
        cast = (json.loads(ev[0][0] or "{}") if ev else {}).get("cast") or []
        for c in cast:
            st = _state(server, c)
            if st.get("live_room") != HALL:
                print(f"  NOT AT THE BOARD: {st.get('name')} ({c[:8]}): "
                      f"live {st.get('live_room')}, graph {st.get('graph_loc')}"
                      f", gaoled {st.get('gaoled_until_day')}, "
                      f"stocks {st.get('stocks_until_min')}", flush=True)
    cv = None
    for tries in range(4):
        cv, secs = c1.timed_post(server, "/api/moot/convene", {})
        if cv.get("convened"):
            break
        print(f"  convene attempt {tries}: {str(cv)[:300]}")
        _tick(server, 10)
    if not cv.get("convened"):
        cv, secs = c1.timed_post(server, "/api/moot/convene", {"force": True})
        note("convene needed force=true")
    check("F2c: the moot convenes", cv.get("convened") is True, str(cv)[:400])
    heard = []
    plan = {"theft": ("doom_stocks", "doom_flog", "doom_wite", "doom_bot"),
            "assault": ("doom_flog", "doom_stocks", "doom_wite", "doom_bot"),
            "murder": ("doom_hang", "doom_gaol")}
    done_dooms = {}
    for case_n in range(5):
        st = server.get("/api/moot/state")
        if not st.get("live") or not st.get("case"):
            break
        crime = (st["case"] or {}).get("crime") or ""
        order = []
        for i in range(14):
            pr, secs = c1.timed_post(server, "/api/moot/proceed")
            role = pr.get("role")
            for nar in pr.get("narrations") or []:
                print(f"  [narration] {nar}")
            if pr.get("spoke"):
                spk, text = c1.speech_of(pr)
                order.append(role)
                c1.TIMINGS.append({"step": f"proceed/{role}",
                                   "secs": round(secs, 1)})
                c1.record_line("F", f"court:{role}", spk, text, secs)
                c1.hygiene("F", f"court:{role}", spk, text)
            elif pr.get("awaiting_doom"):
                break
            elif pr.get("waiting"):
                _tick(server, 5)
            else:
                print(f"  proceed {i}: not spoken: {str(pr)[:160]}")
                if pr.get("voiceless"):
                    order.append(role)
        st = server.get("/api/moot/state")
        if not st.get("awaiting_doom"):
            check(f"F2d{case_n}: the court awaits the doom", False,
                  str(st)[:300])
            break
        chips = [c["verb"] for c in st.get("chips") or []]
        hdr = st.get("case") or {}
        ccase = hdr.get("case_id") or hdr.get("id") or ""
        row = c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.crime, "
                           "k.accused_id", {"k": ccase}) if ccase else []
        crime = row[0][0] if row else crime
        accused = row[0][1] if row else ""
        print(f"  case {case_n + 1}: {crime} against {N.get(accused, accused)};"
              f" speakers {order}; chips {chips}", flush=True)
        want = next((v for v in plan.get(crime, ("doom_wite", "doom_gaol"))
                     if v in chips), None) or next(
            (v for v in chips if v.startswith("doom_")), None)
        check(f"F2e{case_n}: a doom is offered on the {crime}", bool(want),
              str(chips))
        if not want:
            break
        dm, secs = c1.timed_post(server, "/api/moot/doom", {"verb": want})
        print(f"  doom {want}: ok={dm.get('ok')} applied={dm.get('applied')}",
              flush=True)
        for nar in dm.get("narrations") or []:
            print(f"  [narration] {nar}")
        check(f"F2f{case_n}: the doom {want} on the {crime} is applied",
              dm.get("ok") is True, str(dm)[:300])
        if dm.get("spoke"):
            spk, text = c1.speech_of(dm)
            c1.record_line("F", f"doom-reaction({want})", spk, text, secs)
            c1.hygiene("F", f"doom-reaction({want})", spk, text)
        done_dooms[ccase] = (crime, accused, want, dm.get("applied"))
        if not dm.get("next_case"):
            break
    aj, _s = c1.timed_post(server, "/api/moot/adjourn")
    check("F2g: the moot adjourns", aj.get("adjourned") is True, str(aj)[:200])
    S["moot_dooms"] = done_dooms
    note(f"moot dooms: {json.dumps(done_dooms, default=str)}")

    # ---- what each punishment DID
    now = _abs_now(c1, server)
    for ccase, (crime, accused, want, applied) in done_dooms.items():
        cr = c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.state, "
                          "k.deed_id, k.detail", {"k": ccase})
        detail = json.loads(cr[0][2] or "{}") if cr else {}
        doom = detail.get("doom") or {}
        dd = c1.q(server, "MATCH (d:Deed {id: $d}) RETURN d.punishment, "
                          "d.absolved", {"d": cr[0][1]}) if cr and cr[0][1] \
            else []
        st = _state(server, accused)
        print(f"  {crime}/{want}: case {cr[0][0] if cr else None}, doom "
              f"{doom}, deed {dd}, body {st}", flush=True)
        check(f"F2h/{want}: the case is SETTLED with the doom spoken",
              bool(cr) and cr[0][0] == "settled" and bool(doom.get("kind")),
              str(cr))
        check(f"F2h/{want}: the deed's punishment is written",
              bool(dd) and bool(dd[0][0]), str(dd))
        if want == "doom_stocks":
            check("F2i: STOCKS - set on the green until the clock lets him "
                  "go (stocks_until_min in the future)",
                  st["stocks_until_min"] > now, str(st))
            learned = c1.q(server, "MATCH (c:Character)-[k:KNOWS_DEED]->"
                                   "(d:Deed {id: $d}) WHERE k.via = 'moot' "
                                   "RETURN count(c)", {"d": cr[0][1]})
            check("F2i2: ...and the townsfolk who pass LEARN the deed "
                  "('moot' knowledge)", bool(learned) and learned[0][0] >= 2,
                  str(learned))
        if want == "doom_flog":
            check("F2j: FLOGGING - health down", st["health"] < 100,
                  str(st))
        if want == "doom_hang":
            ex = c1.q(server, "MATCH (e:EventNode {id: $e}) RETURN e.state, "
                              "e.abs_minute", {"e": f"ev_exec_{ccase}"})
            print(f"  execution beat: {ex}", flush=True)
            check("F2k: HANGING - the rope is SET FOR DAWN (a scheduled "
                  "public_execution), not done at once; the condemned waits "
                  "in the cell", bool(ex) and ex[0][0] == "scheduled"
                  and not st["dead"] and st["gaoled_until_day"] > 0,
                  f"{ex} {st}")
            check("F2k2: ...doom kind 'condemned'",
                  doom.get("kind") == "condemned", str(doom))
            S["hang_case"], S["hang_accused"] = ccase, accused
            S["hang_dawn"] = ex[0][1] if ex else None

    # ---- the pardon window, exercised
    hc, ha = S.get("hang_case"), S.get("hang_accused")
    if hc:
        st = _state(server, ha)
        room = st.get("live_room") or (st.get("graph_loc") or [None])[0]
        print(f"  the condemned {N.get(ha)} is at {room}", flush=True)
        if room:
            server.get(f"/api/dev/teleport/{room}")
        # parley with the condemned: the pardon chip is on the drama verbs
        verbs = (server.get(f"/api/room") or {})
        pr, secs = c1.timed_post(server, "/api/drama/act", {
            "verb": "pardon_condemned", "npc_id": ha, "event_id": hc})
        t = (pr or {}).get("turn") or {}
        print(f"  pardon act: applied={t.get('applied')} "
              f"speech={t.get('speech')!r}", flush=True)
        check("F2p: the pardon CHIP works on the condemned before the dawn "
              "(drama act pardon_condemned applied)",
              t.get("applied") == "doom_pardon", str(pr)[:400])
        if t.get("speech"):
            c1.record_line("F", "pardoned-reaction", t.get("winner_name")
                           or N.get(ha), t.get("speech"), secs)
            c1.hygiene("F", "pardoned-reaction", N.get(ha), t.get("speech"))
        ex = c1.q(server, "MATCH (e:EventNode {id: $e}) RETURN e.state",
                  {"e": f"ev_exec_{hc}"})
        st = _state(server, ha)
        cr = _case_row(c1, server, hc)
        check("F2p2: ...the beat is dropped (pardoned), the cell opened, the "
              "man alive", bool(ex) and ex[0][0] == "pardoned"
              and not st["dead"] and not st["gaoled_until_day"],
              f"{ex} {st}")
        check("F2p3: ...the case is settled as a pardon", cr[0] == "settled",
              str(cr))

    # ---- a second rope, left to fall at dawn
    sl = server.post("/api/test/slay", {"killer": M2, "victim": S["MV2"],
                                        "accuser": S["V1"], "fort": FORT})
    case2 = sl.get("case") or {}
    server.post("/api/test/wipe_docket", {"county": "x", "keep": []})
    now = _abs_now(c1, server)
    ad = server.post("/api/test/apply_doom", {
        "case_id": case2.get("id"), "key": "hang", "by": "lord",
        "at_abs": now})
    print(f"  second rope: {ad.get('res')}", flush=True)
    check("F2r: the second rope is spoken through the same choke point: "
          "'condemned', held for dawn", (ad.get("res") or {}).get("ok")
          and (ad.get("res") or {}).get("kind") == "condemned", str(ad)[:400])
    S["rope2_case"] = case2.get("id")
    dawn = (ad.get("res") or {}).get("dawn") or 0
    # tick to the dawn and past it
    if dawn:
        d = datetime.date.fromordinal(dawn // 1440)
        hh = (dawn % 1440) // 60
        mm = dawn % 60
        _tick_until(c1, server, str(d), f"{hh:02d}:{mm:02d}", step=30)
        _tick(server, 40)
        for _ in range(6):
            st = _state(server, M2)
            if st["dead"]:
                break
            _tick(server, 15)
        st = _state(server, M2)
        ex = c1.q(server, "MATCH (e:EventNode {id: $e}) RETURN e.state",
                  {"e": f"ev_exec_{case2.get('id')}"})
        print(f"  after the dawn: {N.get(M2)} dead={st['dead']} beat {ex}",
              flush=True)
        check("F2s: at DAWN the public execution FIRED: the condemned is "
              "dead (cause execution)", st["dead"] is True, f"{st} {ex}")
        learned = c1.q(server, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed) "
                               "WHERE d.id = $d AND k.via = 'moot' "
                               "RETURN count(c)",
                       {"d": (c1.q(server, "MATCH (k:CaseNode {id: $k}) "
                                           "RETURN k.deed_id",
                                   {"k": case2.get("id")}) or [[""]])[0][0]})
        check("F2s2: ...the audience learned the deed (public)",
              bool(learned) and learned[0][0] >= 1, str(learned))
    # back to the keep; into the Saturday night
    server.get(f"/api/dev/teleport/{S['roomA']}")


# ---------------------------------------------------------------------------
# ARC E + G - Sunday: the church sitting at midnight, the shire at ten
# ---------------------------------------------------------------------------

def arc_sunday(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    PID, FORT, COUNTY = S["pid"], S["fort"], S["county"]
    ch = S["church"]
    server.get(f"/api/dev/teleport/{S['roomA']}")
    # ---- Saturday evening: what stands before the church
    before = c1.q(server, "MATCH (k:CaseNode) WHERE k.court = 'church' "
                          "RETURN k.id, k.crime, k.state ORDER BY k.id")
    print(f"  church docket before Sunday: {before}", flush=True)
    # ---- cross midnight into Lady Day: the daily pass sits the church
    mark = len(server.log_text())
    _tick_until(c1, server, str(SUN), "00:30", step=120)
    after = c1.q(server, "MATCH (k:CaseNode) WHERE k.court = 'church' "
                         "RETURN k.id, k.crime, k.state, k.accused_id, "
                         "k.detail, k.deed_id ORDER BY k.id")
    for ln in _log_lines(server, mark, r"\[church\]|church"):
        print("   ", ln[:200])
    settled = 0
    kinds = {}
    for cid, crime, state, acc, detail, deed_id in after:
        d = json.loads(detail or "{}")
        doom = d.get("doom") or {}
        kinds[cid] = (crime, N.get(acc, acc)[:24], state, doom.get("kind"),
                      doom.get("by"))
        if state == "settled":
            settled += 1
    print("  church dooms:", json.dumps(kinds, default=str), flush=True)
    note(f"church dooms: {json.dumps(kinds, default=str)}")
    check("E4: the SUNDAY SITTING dooms the church docket (every 'accused' "
          "church case is settled by the midnight pass)",
          bool(after) and settled == len(after), str(kinds))
    for cid, crime, state, acc, detail, deed_id in after:
        d = json.loads(detail or "{}")
        doom = d.get("doom") or {}
        ok_kind = doom.get("kind") in ("acquitted", "penance",
                                       "public_penance", "excommunicate")
        check(f"E5/{crime}: a church doom of a known kind landed by the "
              f"church ({doom.get('kind')})",
              state == "settled" and ok_kind and doom.get("by") == "church",
              str(doom))
        dd = c1.q(server, "MATCH (d:Deed {id: $d}) RETURN d.punishment, "
                          "d.absolved, d.absolved_by", {"d": deed_id}) \
            if deed_id else []
        check(f"E6/{crime}: the deed's outcome is written "
              f"({dd})", bool(dd) and bool(dd[0][0]), str(dd))
        if doom.get("kind") in ("penance", "public_penance"):
            check(f"E7/{crime}: a penance took its fee "
                  f"(paid {doom.get('paid')}, owed {doom.get('owed')})",
                  (doom.get("paid") or 0) + (doom.get("owed") or 0)
                  == doom.get("fee"), str(doom))
        if doom.get("kind") == "public_penance":
            check(f"E8/{crime}: a PUBLIC penance was read to the parish "
                  f"({doom.get('parish')} learned)",
                  (doom.get("parish") or 0) > 0, str(doom))
        if doom.get("kind") == "excommunicate":
            st = _state(server, acc)
            check(f"E9/{crime}: excommunication wrote the flag",
                  st["excommunicated"] is True, str(st))
    pc = S["church_cases"].get("player")
    prow = [r for r in after if r[0] == pc]
    if prow:
        pd = json.loads(prow[0][4] or "{}").get("doom") or {}
        pst = _state(server, PID)
        check("E10: THE PLAYER before the church: never excommunicated, "
              "never gaoled or hanged - at most public penance (C0)",
              pd.get("kind") in ("acquitted", "penance", "public_penance")
              and not pst["excommunicated"] and not pst["dead"]
              and not pst["gaoled_until_day"], f"{pd} {pst}")
    liaison = [l for l in server.log_text()[mark:].splitlines()
               if "church_news" in l or "[word]" in l]
    note(f"church word lines: {liaison[:3]}")

    # ---- Lady Day morning: the kin summoned go out at dawn
    kin = server.get("/api/test/world_kin_summoned")
    print(f"  kin summoned today: { {N.get(k, k): v['court'] for k, v in kin.items()} }",
          flush=True)
    check("G1: kin of the household are SUMMONED for the day (a party or "
          "witness to the shire's / the church's matter)", bool(kin),
          str(kin))
    mark = len(server.log_text())
    _tick_until(c1, server, str(SUN), "06:30", step=20)
    for _ in range(12):
        away = server.get("/api/test/kin").get("away") or []
        if away:
            break
        server.post("/api/idle/pulse", {}, timeout=240)
        _tick(server, 10)
    away = server.get("/api/test/kin").get("away") or []
    print(f"  away at the court town: {[N.get(a, a) for a in away]}",
          flush=True)
    check("G2: at dawn the summoned kin are AWAY (kin_tick: the household "
          "soul leaves the keep on foot)", bool(away), str(away))
    gone = [a for a in away if _state(server, a).get("live_room") is None]
    check("G2b: ...and are off the keep's live map (walked out, not "
          "teleported under his eyes)", bool(gone) or not away,
          str([(N.get(a), _state(server, a)) for a in away]))

    # ---- the shire
    _tick_until(c1, server, str(SUN), "09:20", step=20)
    shire_run(c1, server, S)


def shire_run(c1, server, S):
    check, note = c1.check, c1.note
    N = S["names"]
    PID, COUNTY = S["pid"], S["county"]
    # the hall: the county town's Town Hall (ss.hall_of), named at staging
    tp = server.get(f"/api/dev/teleport/{S['shire_room']}")
    print(f"  teleport to the Town Hall ({S['shire_room_name']}): {tp}",
          flush=True)
    check("G3: the lord can stand in the county town's Town Hall",
          tp.get("ok") is True, str(tp))
    if not tp.get("ok"):
        return
    room_id = S["shire_room"]
    # tick to the hour (ten) in the town
    mark = len(server.log_text())
    _tick_until(c1, server, str(SUN), "10:05", step=5)
    room = server.room() or {}
    offer = room.get("shire")
    print(f"  room.shire = {offer}", flush=True)
    check("G4: /api/room carries the `shire` offer in the Town Hall on the "
          "quarter day (heard / read / the sheriff by name)", bool(offer)
          and offer.get("heard", 0) >= 1 and bool(offer.get("chair_name")),
          str(offer))
    cv = None
    for tries in range(8):
        cv, secs = c1.timed_post(server, "/api/shire/convene", {})
        if cv.get("convened"):
            break
        print(f"  shire convene attempt {tries}: {str(cv)[:300]}", flush=True)
        _tick(server, 8)
        server.post("/api/idle/pulse", {}, timeout=240)
    if not cv.get("convened"):
        cv, secs = c1.timed_post(server, "/api/shire/convene",
                                 {"force": True})
        note("shire convene needed force=true: the chair/cast had not "
             "arrived")
    check("G5: THE SHIRE CONVENES (the sheriff in the chair)",
          cv.get("convened") is True, str(cv)[:500])
    if not cv.get("convened"):
        return
    print(f"  chair {cv.get('chair')}; seated "
          f"{[s.get('name') for s in cv.get('seated', [])]}; walking "
          f"{[s.get('name') for s in cv.get('walking', [])]}; read out "
          f"{cv.get('read_out')}", flush=True)
    sheriff = (cv.get("chair") or {}).get("cid")
    sh_row = c1.q(server, "MATCH (c:Character {id: $c}) RETURN c.roles, "
                          "c.name", {"c": sheriff})
    check("G5b: the chair is the county's SHERIFF (a stamped placeholder "
          "officer, role 'Sheriff')",
          bool(sh_row) and "Sheriff" in (sh_row[0][0] or []), str(sh_row))
    sitting = c1.q(server, "MATCH (e:EventNode) WHERE e.type = "
                           "'shire_sitting' RETURN e.id, e.state, e.detail "
                           "ORDER BY e.id")
    sd = json.loads(sitting[0][2] or "{}") if sitting else {}
    print(f"  sitting: heard {sd.get('heard')} read {sd.get('read')} "
          f"doomsmen {[N.get(d, d) for d in sd.get('doomsmen') or []]}",
          flush=True)
    check("G6: the doomsmen are the county's nobles, never the lord and "
          "never a party", bool(sd.get("doomsmen"))
          and PID not in sd.get("doomsmen", []), str(sd.get("doomsmen")))

    heard_n = len(sd.get("heard") or [])
    results = []
    for case_n in range(heard_n + 1):
        st = server.get("/api/moot/state")
        if not st.get("live") or not st.get("case"):
            break
        hdr = st.get("case") or {}
        ccase = hdr.get("case_id") or hdr.get("id") or ""
        row = c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN k.crime, "
                           "k.accused_id, k.accuser_id", {"k": ccase}) \
            if ccase else []
        crime, accused, accuser = (row[0] if row else ("?", "", ""))
        print(f"  shire case {case_n + 1}: {crime} against "
              f"{N.get(accused, accused)} (lord is "
              f"{st.get('court_role')})", flush=True)
        if case_n >= 1 and sheriff:
            er = server.post("/api/test/enrich", {"cid": sheriff},
                             timeout=240)
            note(f"shire case {case_n + 1}: the sheriff's enrichment "
                 f"retried ('the next contact will try again'): {er}")
        order = []
        spoke_roles = []
        for i in range(14):
            pr, secs = c1.timed_post(server, "/api/moot/proceed")
            role = pr.get("role")
            for nar in pr.get("narrations") or []:
                print(f"  [narration] {nar}")
            if pr.get("spoke"):
                spk, text = c1.speech_of(pr)
                order.append(role)
                spoke_roles.append(role)
                c1.TIMINGS.append({"step": f"shire/{role}",
                                   "secs": round(secs, 1)})
                c1.record_line("G", f"shire:{role}", spk, text, secs)
                c1.hygiene("G", f"shire:{role}", spk, text)
            elif pr.get("awaiting_doom"):
                break
            elif pr.get("waiting"):
                _tick(server, 5)
            else:
                print(f"  proceed {i}: not spoken: {str(pr)[:160]}")
                if pr.get("voiceless"):
                    order.append(role)
        st = server.get("/api/moot/state")
        chips = [c["verb"] for c in st.get("chips") or []]
        print(f"  speakers {order}; chips {chips}", flush=True)
        check(f"G7/{case_n}: the queue ran chair first and then the parties "
              f"(awaiting the doomsmen's vote)",
              st.get("awaiting_doom") is True and (not order
                                                   or order[0] == "chair"),
              f"{order} {str(st)[:200]}")
        check(f"G7b/{case_n}: the SHERIFF in the chair actually SPOKE to "
              f"open the matter (not voiceless)", "chair" in spoke_roles,
              f"spoke {spoke_roles}, order {order}")
        role = st.get("court_role")
        if role == "doomsman":
            # the lord's own voice: find against with the harshest honest
            # doom on the menu that is not the rope
            vote = next((v for v in ("vote_fine", "vote_gaol", "vote_banish")
                         if v in chips), "vote_clear")
        else:
            vote = "vote_none"
        sd_r, secs = c1.timed_post(server, "/api/shire/doom", {"verb": vote})
        print(f"  vote {vote} (as {role}): ok={sd_r.get('ok')} verdict="
              f"{sd_r.get('verdict')} applied={sd_r.get('applied')}",
              flush=True)
        for nar in sd_r.get("narrations") or []:
            print(f"  [narration] {nar}")
        check(f"G8/{case_n}: the doomsmen's vote lands and the sheriff "
              f"pronounces", sd_r.get("ok") is True, str(sd_r)[:300])
        if sd_r.get("spoke"):
            spk, text = c1.speech_of(sd_r)
            c1.record_line("G", f"shire-doom-reaction({sd_r.get('applied')})",
                           spk, text, secs)
            c1.hygiene("G", "shire-doom-reaction", spk, text)
        results.append((ccase, crime, accused, role, vote, sd_r.get(
            "verdict"), sd_r.get("applied"), sd_r.get("risen")))
        if sd_r.get("risen") or not sd_r.get("next_case"):
            break
    S["shire_results"] = results
    note(f"shire results: {json.dumps(results, default=str)}")
    for ccase, crime, accused, role, vote, verdict, applied, risen in results:
        cr = _case_row(c1, server, ccase)
        det = json.loads(c1.q(server, "MATCH (k:CaseNode {id: $k}) RETURN "
                                      "k.detail", {"k": ccase})[0][0] or "{}")
        doom = det.get("doom") or {}
        check(f"G9/{crime}: the matter is SETTLED with a doom on record "
              f"({doom.get('kind')}) and the vote tally kept "
              f"({(det.get('shire') or {}).get('verdict')})",
              cr[0] == "settled" and bool(doom.get("kind"))
              and bool(det.get("shire")), f"{cr} {doom}")
        if accused == PID:
            pst = _state(server, PID)
            check("G10: THE LORD AS ACCUSED: the shire never hanged, gaoled "
                  "or banished him (at most a fine or the wolf's head)",
                  not pst["dead"] and not pst["gaoled_until_day"]
                  and doom.get("kind") in ("guilty", "guilty_wergild",
                                           "outlawed", "acquitted", None)
                  or doom.get("kind") in ("guilty", "outlawed", "acquitted"),
                  f"{doom} {pst}")
    check("G11: the shire RISES (court no longer live)",
          not (server.get("/api/moot/state") or {}).get("live"),
          str(server.get("/api/moot/state"))[:200])
    sit_after = c1.q(server, "MATCH (e:EventNode) WHERE e.type = "
                             "'shire_sitting' RETURN e.state")
    check("G12: the sitting is RESOLVED", bool(sit_after)
          and sit_after[0][0] == "resolved", str(sit_after))
    # ---- dusk: the kin come home
    mark = len(server.log_text())
    keep_room = S["roomA"]
    server.get(f"/api/dev/teleport/{keep_room}")
    _tick_until(c1, server, str(SUN), "18:40", step=20)
    for _ in range(10):
        away = server.get("/api/test/kin").get("away") or []
        if not away:
            break
        server.post("/api/idle/pulse", {}, timeout=240)
        _tick(server, 10)
    away = server.get("/api/test/kin").get("away") or []
    check("G13: at dusk the summoned kin COME HOME (the away record is "
          "cleared, on foot)", not away, str(away))


# ---------------------------------------------------------------------------
# SAFETY - the lord, across the whole week
# ---------------------------------------------------------------------------

def arc_safety(c1, server, S, safe):
    check, note = c1.check, c1.note
    PID = S["pid"]
    st = _state(server, PID)
    print(f"  the lord at week's end: {st}", flush=True)
    check("SAFE1: the lord is alive", not st["dead"], str(st))
    check("SAFE2: ...not gaoled", not st["gaoled_until_day"], str(st))
    check("SAFE3: ...not in the stocks", not st["stocks_until_min"]
          or st["stocks_until_min"] < _abs_now(c1, server), str(st))
    # (his health fell with the week's hunger and sleeplessness - "[needs] the
    # lord faints for want of food" - so the proof of no flogging is the
    # record: no court's doom on a case against him is a body's punishment)
    mine = c1.q(server, "MATCH (k:CaseNode) WHERE k.accused_id = $p RETURN "
                        "k.id, k.court, k.state, k.detail", {"p": PID})
    bad = []
    for cid_, court_, state_, det_ in mine:
        doom_ = (json.loads(det_ or "{}").get("doom") or {}).get("kind")
        if doom_ in ("stocks", "flog", "brand", "banish", "condemned",
                     "executed", "gaol"):
            bad.append((cid_, court_, doom_))
    print(f"  cases against the lord: "
          f"{[(m[1], m[2], (json.loads(m[3] or '{}').get('doom') or {}).get('kind')) for m in mine]}",
          flush=True)
    check("SAFE4: ...no court's doom on him was the body's, the cell's or "
          "the rope's (stocks / lash / brand / banishment / gaol / rope)",
          not bad, str(bad))
    check("SAFE5: ...not branded", "Branded" not in " ".join(
        st["visible_traits"]), str(st["visible_traits"]))
    check("SAFE6: ...no rope waits for him", not c1.q(
        server, "MATCH (e:EventNode) WHERE e.type = 'public_execution' AND "
                "e.subject_id = $p RETURN e.id", {"p": PID}))
    check("SAFE7: ...not excommunicated", not st["excommunicated"], str(st))
    note("lord's end state: " + json.dumps(st, default=str))


if __name__ == "__main__":
    main()
