"""Offline probe for the STAY (visits epic, phase 4): backend/db/visits.py.

Pins, on a copy of a world, with the model STUBBED (never a live one):

  * reception writes the conversation edge (SPOKE_WITH) a received guest needs
    to take idle turns, and the ledger notes who received him and when;
  * the stay ledger: audiences, feasts, gifts, slights, shortfall days;
  * the table (D3, R11): the first day is charged ON ARRIVAL, each night after
    through the feast mechanic's own coin and food, replay-safe, and a day the
    host cannot pay is a shortfall; expected_cost warns from the larder/purse;
  * extend / shorten: the guest's model answers (stubbed), the server clamps
    regard to -10..+10 and a false excuse to -10..-3, the empty constant / no
    model falls back to the server's rules with NO line, the new day moves
    everywhere (node, noble_visits, court_arrivals);
  * a guest's ask (idle intents) stands in the ledger and is answered by chip;
  * the farewell -> verdict: bounded regard both ways, a memory each side, a
    deed for insulted / a delighted courtship, nothing good under two full
    days, a repeat guest inside 30 days gives half the good, no farewell (or
    an NPC<->NPC visit) -> the server's verdict and no model call;
  * the unbidden guest: a refused guest comes anyway (stubbed model), is held at
    the GATE (no table, no chamber), is let in (lodged, charged) or barred
    (broken, -10, a slight deed, the party rides home);
  * the canned ride-home line is gone from noble_travel.
"""
import datetime
import inspect
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND_DIR = os.path.dirname(HERE)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

try:
    import kuzu_stmt_cache
    kuzu_stmt_cache.install()
except Exception:
    pass

import kuzu  # noqa: E402
import tick_engine  # noqa: E402
from db import (arrivals, drama_engine, familiarity, feasts, guests,  # noqa: E402
                idle_engine, knights, noble_travel, purse, visits, war_engine,
                world_paths)

PASSED = 0
FAILED = 0


def check(label, cond, detail=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS: {label}")
    else:
        FAILED += 1
        msg = f"  FAIL: {label}"
        if detail:
            msg += f" ({detail})"
        print(msg)


def _open_copy():
    src = (
        os.environ.get("SOVEREIGN_PROBE_SRC_DB")
        or os.environ.get("SOVEREIGN_PROBE_WORLD")
        or (os.path.join(os.environ["SOVEREIGN_WORLD_DIR"], "world.kuzu")
            if os.environ.get("SOVEREIGN_WORLD_DIR") else "")
        or world_paths.db_file()
    )
    work_root = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="visit_stay_probe_")
    os.makedirs(work_root, exist_ok=True)
    dst_dir = os.path.join(work_root, "world_copy")
    if os.path.exists(dst_dir):
        shutil.rmtree(dst_dir)
    os.makedirs(dst_dir, exist_ok=True)
    if os.path.isdir(src):
        shutil.copytree(src, dst_dir, dirs_exist_ok=True)
        db_path = os.path.join(dst_dir, "world.kuzu")
    else:
        db_path = os.path.join(dst_dir, "world.kuzu")
        shutil.copy2(src, db_path)
        if os.path.exists(src + ".wal"):
            shutil.copy2(src + ".wal", db_path + ".wal")
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    return db, conn, work_root


def _one(conn, q, params=None):
    res = conn.execute(q, params or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, params=None):
    res = conn.execute(q, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _set_day(conn, d, minute=480):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d, g.current_time = $t",
                 {"d": datetime.date.fromordinal(int(d)), "t": int(minute)})


def _journey(vid):
    for j in tick_engine._load_journeys():
        if j.get("visit_id") == vid:
            return j
    return None


def _row(vid):
    for r in noble_travel._load_visits():
        if r.get("visit_id") == vid:
            return r
    return None


# --- the model, stubbed ------------------------------------------------------
MODEL = {"fn": None, "calls": 0}
_REAL_CALL = visits._call_model


def fake_model(system, payload, **kw):
    MODEL["calls"] += 1
    fn = MODEL["fn"]
    return fn(system, payload) if fn else None


visits._call_model = fake_model


def main():
    db, conn, _work = _open_copy()
    try:
        locations = {}
        tick_engine.configure(conn, None, lambda: locations)
        knights._ensure_home_col(conn)
        guests._ensure_noble_travel(conn)
        war_engine.ensure_schema(conn)
        visits.ensure_schema(conn)

        prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                          "RETURN p.id ORDER BY p.id LIMIT 1")
        check("player exists", prow is not None)
        host = prow[0]
        host_fort = visits.host_fort_of(conn, host)
        today0 = guests._today_ord(conn)

        ctx = war_engine.WarContext(conn, today0)
        away0 = noble_travel.away_cids(conn)
        cands = []
        for cid, tid in _rows(
                conn,
                "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                "WHERE c.id <> $pid AND coalesce(c.is_dead, false) = false "
                "AND t.tier IN ['Count', 'Duke', 'King'] "
                "RETURN DISTINCT c.id, t.id ORDER BY c.id, t.id", {"pid": host}):
            if cid in away0:
                continue
            g_fort = visits.home_place(conn, cid)
            if not g_fort or g_fort == host_fort:
                continue
            if guests._is_captive(conn, cid) or guests._in_field(conn, cid):
                continue
            if guests._at_war_with(conn, host, cid):
                continue
            rd = visits._road(conn, cid, host_fort)
            if rd < 1 or any(x[0] == cid for x in cands):
                continue
            cands.append((cid, tid, g_fort, rd))
        check("found at least 4 distant rulers", len(cands) >= 4, f"n={len(cands)}")
        # a staffed train for the first (a table feeds a retinue too)
        from db import household_generator as hg
        for c in cands[:5]:
            try:
                hg.ensure_castle_household(conn, c[2])
            except Exception as exc:
                print(f"  (note: could not staff {c[2]}: {exc})")
        gA, gB, gC, gD = cands[0][0], cands[1][0], cands[2][0], cands[3][0]
        gE = cands[4][0] if len(cands) > 4 else cands[0][0]

        cnt = {"n": 0}

        def day_clear():
            """A far-off day nobody's visit touches yet."""
            vday = int(noble_travel._load_state().get("visits_day") or 0)
            cnt["n"] += 1
            while today0 + 40 * cnt["n"] <= vday + 1:
                cnt["n"] += 1
            return today0 + 40 * cnt["n"]

        def to_staying(guest, hostc, stay=3, purpose="friendship"):
            """Drive one visit from create to 'staying' by the day passes."""
            day = day_clear()
            _set_day(conn, day)
            rd = visits._road(conn, guest, visits.host_fort_of(conn, hostc))
            arrive = day + rd + 3
            vid = visits.create(conn, guest, hostc, purpose, arrive, stay, "guest")
            visits.agree(conn, vid)
            v0 = visits.get(conn, vid)
            d = int(v0["arrive_day"]) - int(v0.get("road") or 0)
            _set_day(conn, d)
            visits.daily_step(conn, d)
            j = _journey(vid)
            v = visits.get(conn, vid)
            if v["state"] == "riding" and j is not None:
                legs = max(1, len(j.get("itinerary") or []))
                d = d + legs + visits.ARRIVE_GRACE_DAYS
                _set_day(conn, d)
                visits.daily_step(conn, d)
            return vid, d

        def go_home(vid):
            j = _journey(vid)
            if j is not None and j.get("kind") == "npc_return":
                noble_travel.on_return_arrival(conn, j, [])
                noble_travel._drop_visit_journey(vid)

        def drain(cid):
            n = 0
            h = feasts.house_of(conn, cid)
            for ep in h["pool"]:
                bal = purse.balance(conn, ep)
                if bal > 0:
                    cnt["n"] += 1
                    purse.transfer(conn, ep, None, bal, "probe drain", partial=True,
                                   key=f"probe_drain|{cid}|{ep}|{cnt['n']}")
                    n += bal
            return n

        def fund(cid, pence):
            h = feasts.house_of(conn, cid)
            cnt["n"] += 1
            purse.transfer(conn, None, h["pool"][0], pence, "probe fund", partial=True,
                           key=f"probe_fund|{cid}|{cnt['n']}")

        def chest(cid):
            return int(feasts.chest_of(conn, feasts.house_of(conn, cid)))

        def op(a, b):
            return visits._opinion(conn, a, b)

        def set_op(a, b, n):
            cur = op(a, b)
            if n != cur:
                drama_engine._bump_edge(conn, a, b, "OPINION_OF", n - cur)

        # ------------------------------------------------------------------
        # 0. wiring: the hooks stand where the stay's facts happen
        # ------------------------------------------------------------------
        import supports
        src_main = open(os.path.join(BACKEND_DIR, "main.py"), encoding="utf-8").read()
        check("feasts.hold records the feast in the stay's ledger",
              "visits" in inspect.getsource(feasts.hold))
        check("supports.note_gift records the gift", "on_gift" in inspect.getsource(supports.note_gift))
        check("receive_visitor and delegate_visitor record the reception",
              "on_received" in inspect.getsource(arrivals.receive_visitor)
              and "on_received" in inspect.getsource(arrivals.delegate_visitor))
        check("the parley's close (fire_reckoning) records the audience and the goodbye",
              "on_parley_closed" in src_main and "settle_farewells" in src_main)
        check("the drama tick runs the farewell approach",
              "farewell_tick" in inspect.getsource(drama_engine.on_tick))
        check("the canned ride-home line is gone from noble_travel",
              "will you ride with me" not in inspect.getsource(noble_travel))
        check("the idle intents exist",
              "ask_to_stay_longer" in idle_engine.INTENTS and "ask_leave_early" in idle_engine.INTENTS)
        import visits_api
        paths = {getattr(r, "path", "") for r in visits_api.router.routes}
        for p in ("/api/visits/cost", "/api/visits/stays", "/api/visits/{visit_id}/extend",
                  "/api/visits/{visit_id}/shorten", "/api/visits/{visit_id}/guest_ask_answer",
                  "/api/visits/{visit_id}/farewell", "/api/visits/{visit_id}/ride_with",
                  "/api/visits/gate", "/api/visits/{visit_id}/let_in", "/api/visits/{visit_id}/bar"):
            check(f"endpoint {p} is mounted", p in paths)
        # written by the orchestrator 11-05; the probe's model is stubbed either way
        check("the three prompt constants are written",
              bool(visits.STAY_ANSWER_SYS) and bool(visits.FAREWELL_VERDICT_SYS)
              and bool(visits.COME_ANYWAY_SYS))
        check("an empty constant (or no model) means no model call at all",
              _REAL_CALL("", {"a": 1}) is None and _REAL_CALL("a prompt", {"a": 1}) is None)

        # ------------------------------------------------------------------
        # 1. arrival: the first day's table is charged ON ARRIVAL
        # ------------------------------------------------------------------
        fund(host, 5000)
        before = chest(host)
        vidA, dA = to_staying(gA, host, stay=4, purpose="courtship")
        vA = visits.get(conn, vidA)
        fA = visits.facts_of(conn, vidA)
        check("the guest is staying", vA["state"] == "staying", vA["state"])
        check("the ledger knows the day he arrived", fA.get("arrived_day") == dA, f"{fA}")
        check("the first day's table was charged on arrival (paid_through = arrival day)",
              fA.get("paid_through") == dA, f"{fA}")
        spent1 = before - chest(host)
        check("...from the host's chest, exactly what the ledger says",
              spent1 == int(fA.get("hosted_coin") or 0) and spent1 >= 0,
              f"spent={spent1} ledger={fA.get('hosted_coin')}")
        tier, heads, gds = visits._party_of(conn, vA)
        per = visits.day_cost(tier, heads, gds)
        check("a day's table is per head scaled by the guest's tier",
              per["coin"] > 0 and per["pd"] > 0
              and per == visits.day_cost(tier, heads, gds), f"{per} tier={tier} heads={heads}+{gds}")
        check("(a bigger tier costs more a head)",
              visits.day_cost(5, 1, 0)["coin"] > visits.day_cost(2, 1, 0)["coin"])
        check("the visit is unbidden-free and not at the gate", not vA.get("gate") and not vA.get("unbidden"))

        # a day passes: charged once, replay-safe
        _set_day(conn, dA + 1)
        visits.daily_step(conn, dA + 1)
        fA2 = visits.facts_of(conn, vidA)
        c1 = chest(host)
        check("the next night is charged (paid_through moves)", fA2.get("paid_through") == dA + 1,
              f"{fA2}")
        visits.charge_due(conn, visits.get(conn, vidA), dA + 1)
        check("charging the same day twice charges nothing (replay-safe)",
              chest(host) == c1 and visits.facts_of(conn, vidA).get("paid_through") == dA + 1)

        # ------------------------------------------------------------------
        # 2. reception -> idle turns; the ledger
        # ------------------------------------------------------------------
        now_abs = (dA + 1) * 1440 + 600
        met_q = ("MATCH (a:Character)-[:SPOKE_WITH]-(b:Character {id: $b}) RETURN a.id")

        def spoke_before_B(c):
            return c in {r[0] for r in _rows(conn, met_q, {"b": host})}
        spoke_before = gA in {r[0] for r in _rows(conn, met_q, {"b": host})}
        visits.on_received(conn, host, gA, "lord", now_abs)
        spoke_after = gA in {r[0] for r in _rows(conn, met_q, {"b": host})}
        check("received by the lord, the pair has SPOKEN (the edge idle_engine admits)",
              spoke_after, f"before={spoke_before}")
        check("...with minutes on it", familiarity.minutes_together(conn, gA, host) > 0)
        fR = visits.facts_of(conn, vidA)
        check("the ledger: received_at and who received him",
              fR.get("received_at") == now_abs and fR.get("receiver") == "lord", f"{fR}")
        # the league (priority_queue) sees him: make him a written soul on the copy
        # (the copy's keep may have no built interior, so the guests are put on the
        # roster by hand: what is under test is the league's gate, the edge)
        for c in (gA, gB):
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": c})

        def _member(c):
            return {"cid": c, "name": visits._name(conn, c), "roles": [], "role_key": None,
                    "rank": "family", "gender": "Male", "traits": set(), "is_placeholder": False,
                    "age": 40, "dob": None, "bed": None, "secret_faith": None}
        try:
            roster = [m for m in drama_engine._load_roster(conn, host_fort)
                      if m["cid"] not in (gA, gB)] + [_member(gA), _member(gB)]
            league = idle_engine.priority_queue(conn, host_fort, roster, host, {}, (dA + 1) * 1440 + 600)
            ids = {m["cid"] for _s, m, _w in league}
            check("the received guest takes a league place (idle turns)", gA in ids, f"{sorted(ids)[:6]}")
            if not spoke_before_B(gB):
                check("...while a guest nobody has spoken with does not", gB not in ids)
        except Exception as exc:
            check("the received guest takes a league place (idle turns)", False, f"raised {exc}")

        v2 = visits.get(conn, visits.create(conn, gB, host, "kin", today0 + 3000, 2, "host"))
        visits.on_received(conn, host, gB, "steward", now_abs)
        check("a visit that is not staying is not ledgered", "receiver" not in visits.facts_of(conn, v2["id"]))
        visits.cancel(conn, v2["id"])

        visits.on_parley_closed(conn, host, {host, gA}, 25, now_abs)
        visits.on_parley_closed(conn, host, {host, gA}, 10, now_abs + 100)
        fP = visits.facts_of(conn, vidA)
        check("each parley the lord holds with the guest is an audience (count + minutes)",
              fP.get("audiences") == 2 and fP.get("audience_min") == 35, f"{fP}")
        visits.on_feast(conn, host, host_fort, dA + 1, "grand", "feast")
        visits.on_gift(conn, host, gA, 200, "")
        visits.on_slight(conn, gA, host, "ignored", -5, now_abs)
        fL = visits.facts_of(conn, vidA)
        check("a feast at his fort, a gift to him and a counted slight are in the ledger",
              len(fL.get("feasts") or []) == 1 and len(fL.get("gifts") or []) == 1
              and len(fL.get("slights") or []) == 1, f"{fL}")
        check("the lord leaving early as a guest is the ledger's `left_early` (exists)",
              "left_early" not in fL)

        # ------------------------------------------------------------------
        # 3. a shortfall: the host cannot pay
        # ------------------------------------------------------------------
        drained = drain(host)
        _set_day(conn, dA + 2)
        visits.daily_step(conn, dA + 2)
        fS = visits.facts_of(conn, vidA)
        check("a night the host cannot pay is a shortfall day in the ledger",
              int(fS.get("shortfall_days") or 0) >= 1 and fS.get("paid_through") == dA + 2,
              f"drained={drained} {fS}")
        cost = visits.expected_cost(conn, gB, host, 5)
        check("expected_cost warns that the purse cannot bear it",
              cost["warn"] in ("purse", "both") and not cost["can_bear"]
              and cost["total"]["coin"] == cost["per_day"]["coin"] * 5 and cost["heads"] >= 1, f"{cost}")
        fund(host, 100000)
        cost2 = visits.expected_cost(conn, gB, host, 3)
        check("...and not when the chest is full (the larder may still warn)",
              cost2["warn"] in ("", "larder") and cost2["purse"] >= cost2["total"]["coin"], f"{cost2}")

        # ------------------------------------------------------------------
        # 4. extend / shorten: the guest's answer
        # ------------------------------------------------------------------
        dep0 = visits.get(conn, vidA)["depart_day"]
        base_op = op(gA, host)
        set_op(gA, host, 0)
        MODEL["fn"] = lambda s, p: {"accept": True, "regard_delta": 99, "line": "so be it"}
        res = visits.extend_stay(conn, vidA, 2)
        vA = visits.get(conn, vidA)
        check("extend: the model's yes moves the day (+2) through set_departure",
              res["ok"] and res["accept"] and res["new_depart_day"] == dep0 + 2
              and vA["depart_day"] == dep0 + 2, f"{res}")
        rA = _row(vidA)
        recsA = [rec for rec in (guests.load_state(conn).get("court_arrivals") or {}).values()
                 if isinstance(rec, dict) and rec.get("visitor_cid") == gA
                 and rec.get("state") != "departed"]
        check("...everywhere: node, noble_visits and court_arrivals agree",
              rA is not None and rA.get("depart_day") == dep0 + 2
              and all(r.get("depart_day") == dep0 + 2 for r in recsA), f"{rA and rA.get('depart_day')}")
        check("...his regard is clamped to +10 (the model said 99)", op(gA, host) == 10,
              f"op={op(gA, host)}")
        check("...and the model's line rides back", res["line"] == "so be it")
        MODEL["fn"] = lambda s, p: {"accept": False, "regard_delta": -50, "line": "no"}
        res = visits.extend_stay(conn, vidA, 1)
        check("extend: the model's no leaves the day and costs at most -10",
              res["ok"] and not res["accept"] and visits.get(conn, vidA)["depart_day"] == dep0 + 2
              and op(gA, host) == 0, f"{res} op={op(gA, host)}")

        # the clamp on a lie, and what the model is told
        seen = {}

        def _sniff(s, p):
            seen["p"] = p
            return {"accept": True, "regard_delta": 7, "line": ""}
        MODEL["fn"] = _sniff
        vA = visits.get(conn, vidA)
        r_lie = visits.stay_answer(conn, vidA, {"kind": "shorten", "days": 1, "reason": "war", "by": "lord"},
                                   facts={"war": False, "plague": False, "famine": False,
                                          "household_death": False})
        check("a shorten whose reason is FALSE in the facts is clamped to -10..-3 (model said +7)",
              -10 <= r_lie["regard_delta"] <= -3 and r_lie["reason_true"] is False, f"{r_lie['regard_delta']}")
        r_true = visits.stay_answer(conn, vidA, {"kind": "shorten", "days": 1, "reason": "war", "by": "lord"},
                                    facts={"war": True, "plague": False, "famine": False,
                                           "household_death": False})
        check("a TRUE reason is not clamped to a penalty", r_true["regard_delta"] == 7 and r_true["reason_true"] is True)
        p = seen.get("p") or {}
        for k in ("ask", "guest", "host", "purpose", "stay", "regard", "duties_at_home", "world",
                  "reason_is_true", "ledger"):
            check(f"the stay_answer payload carries `{k}`", k in p)
        MODEL["fn"] = lambda s, p: {"accept": True, "regard_delta": -99}
        r_low = visits.stay_answer(conn, vidA, {"kind": "shorten", "days": 1, "reason": "plague", "by": "lord"},
                                   facts={"war": False, "plague": False, "famine": False,
                                          "household_death": False})
        check("...a lie never goes below -10", r_low["regard_delta"] == -10)

        # the lie, enacted: he is caught and thinks the less of the host
        set_op(gA, host, 0)
        real_wf = visits.world_facts
        visits.world_facts = lambda c, h: {"war": False, "plague": False, "famine": False,
                                           "household_death": False}
        MODEL["fn"] = lambda s, p: {"accept": True, "regard_delta": 4}
        dep_before = visits.get(conn, vidA)["depart_day"]
        sh = visits.shorten_stay(conn, vidA, 1, "famine")
        visits.world_facts = real_wf
        check("shorten with a false reason: accepted, the day moves up, and he is caught (regard <= -3)",
              sh["ok"] and sh["accept"] and sh["new_depart_day"] == dep_before - 1 and op(gA, host) <= -3
              and sh["reason_true"] is False, f"{sh} op={op(gA, host)}")

        # no model: the SERVER decides, no canned voice
        MODEL["fn"] = None
        set_op(gA, host, 100)
        outs = []
        for dd in range(1, 15):
            r = visits.stay_answer(conn, vidA, {"kind": "extend", "days": dd, "by": "lord"})
            outs.append((r["accept"], r["line"], r["source"]))
        check("with no model the server answers and says NOTHING",
              all(o[1] == "" and o[2] == "server" for o in outs), f"{outs}")
        set_op(gA, host, -100)
        outs2 = []
        for dd in range(1, 15):
            r = visits.stay_answer(conn, vidA, {"kind": "extend", "days": dd, "by": "lord"})
            outs2.append(r["accept"])
        check("a guest who loves the host stays on more readily than one who loathes him",
              sum(1 for o in outs if o[0]) > outs2.count(True), f"{outs} vs {outs2}")
        check("(and the loathing guest mostly will not)", outs2.count(False) >= 8, f"{outs2}")
        refused = next((dd for dd, a in zip(range(1, 15), outs2) if not a), 1)
        depx = visits.get(conn, vidA)["depart_day"]
        rr = visits.extend_stay(conn, vidA, refused)
        check("server refusal: the day does not move",
              rr["ok"] and not rr["accept"] and visits.get(conn, vidA)["depart_day"] == depx and rr["line"] == "",
              f"{rr}")
        set_op(gA, host, 100)
        ok_dd = next((dd for dd in range(1, 15)
                      if visits.stay_answer(conn, vidA, {"kind": "extend", "days": dd, "by": "lord"})["accept"]), 0)
        if ok_dd:
            ra = visits.extend_stay(conn, vidA, ok_dd)
            check("server acceptance: the day moves everywhere",
                  ra["accept"] and visits.get(conn, vidA)["depart_day"] == depx + ok_dd
                  and _row(vidA).get("depart_day") == depx + ok_dd, f"{ra}")
        check("a bad ask is refused plainly",
              visits.extend_stay(conn, vidA, 0).get("code") == "bad_days"
              and visits.shorten_stay(conn, vidA, 999, "none").get("code") == "bad_days")

        # ------------------------------------------------------------------
        # 5. the guest asks (idle intents)
        # ------------------------------------------------------------------
        now_ask = (dA + 2) * 1440 + 700
        _set_day(conn, dA + 2, 700)
        offers = visits.ask_offers(conn, gA, now_ask)
        names = {o["intent"] for o in offers}
        check("a staying guest of the lord's is offered both asks (DATA only)",
              {"ask_to_stay_longer", "ask_leave_early"} <= names
              and all(o["listener_cid"] == host and o["visit_id"] == vidA for o in offers), f"{offers}")
        check("a soul who is nobody's guest is offered nothing", visits.ask_offers(conn, gB, now_ask + 40) == [])
        ask = visits.make_guest_ask(conn, vidA, "ask_to_stay_longer")
        check("the ask stands in the ledger until the lord answers",
              ask and visits.pending_ask(conn, vidA) == ask and ask["kind"] == "stay", f"{ask}")
        check("...and no second ask is offered while it stands",
              visits.ask_offers(conn, gA, now_ask + 80) == [])
        depa = visits.get(conn, vidA)["depart_day"]
        set_op(gA, host, 0)
        ra = visits.answer_guest_ask(conn, vidA, True)
        check("a yes to 'stay longer' moves the day through set_departure and warms him",
              ra["ok"] and visits.get(conn, vidA)["depart_day"] == depa + ask["days"] and op(gA, host) == 2,
              f"{ra} op={op(gA, host)}")
        check("...and the ask is cleared", visits.pending_ask(conn, vidA) is None)
        visits.facts_add(conn, vidA, "ask_day", 0)
        ask2 = visits.make_guest_ask(conn, vidA, "ask_leave_early")
        set_op(gA, host, 0)
        rn = visits.answer_guest_ask(conn, vidA, False)
        check("keeping a guest who asked to go costs the lord his regard (-3)",
              ask2 and rn["ok"] and op(gA, host) == -3, f"{rn} op={op(gA, host)}")

        # ------------------------------------------------------------------
        # 6. the farewell -> verdict (V1: a delighted courtship stay)
        # ------------------------------------------------------------------
        set_op(gA, host, 0)
        set_op(host, gA, 0)
        dep = visits.get(conn, vidA)["depart_day"]
        _set_day(conn, dep)
        visits.daily_step(conn, dep)
        check("on his day he is 'leaving'", visits.get(conn, vidA)["state"] == "leaving")
        MODEL["fn"] = lambda s, p: {"verdict": "delighted", "gist": "a good stay"}
        mem_before = _one(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                                "WHERE m.id STARTS WITH 'mem_will_' RETURN count(m)", {"c": gA})[0]
        check("farewell sends him on", visits.farewell(conn, vidA))
        vA = visits.get(conn, vidA)
        check("the visit is done and carries a small verdict",
              vA["state"] == "done" and (vA.get("verdict") or {}).get("v") == "delighted"
              and (vA["verdict"].get("src") == "model"), f"{vA.get('verdict')}")
        check("guest -> host regard +6 (>= 2 full days hosted)", op(gA, host) == 6, f"{op(gA, host)}")
        check("the player's own feeling is not engine-written (host = the lord: unchanged)",
              op(host, gA) == 0, f"{op(host, gA)}")
        mem_after = _one(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                               "WHERE m.id STARTS WITH 'mem_will_' RETURN count(m)", {"c": gA})[0]
        check("the guest keeps a memory of the stay", mem_after == mem_before + 1, f"{mem_before}->{mem_after}")
        check("a delighted COURTSHIP stay is a deed",
              _one(conn, "MATCH (d:Deed) WHERE d.id STARTS WITH 'deed_visit_' RETURN d.id") is not None)
        check("the ledger is dropped with the stay", visits.facts_of(conn, vidA) == {})
        go_home(vidA)

        # ------------------------------------------------------------------
        # 7. every verdict's figure, and the model's reply checked
        # ------------------------------------------------------------------
        nh = gB if gB != gE else gC     # an NPC host: both sides of the verdict feel it
        base = {"id": "visit_probe_x", "guest": gE, "host": nh, "state": "leaving",
                "arrive_day": today0 - 3, "depart_day": today0, "stay_days": 3,
                "purpose": "friendship", "host_fort": host_fort}
        figs = {}
        mem_h0 = _one(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                            "WHERE m.id STARTS WITH 'mem_will_' RETURN count(m)", {"c": nh})[0]
        for verdict in visits.VERDICTS:
            set_op(gE, nh, 0)
            set_op(nh, gE, 0)
            vv = dict(base)
            visits.facts_add(conn, "visit_probe_x", "arrived_day", today0 - 3)
            _set_day(conn, today0)
            delta = visits.apply_verdict(conn, vv, verdict, "", "model")
            figs[verdict] = (delta, op(gE, nh), op(nh, gE))
        mem_h1 = _one(conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                            "WHERE m.id STARTS WITH 'mem_will_' RETURN count(m)", {"c": nh})[0]
        check("the host keeps a memory of the stay too (both sides)", mem_h1 > mem_h0, f"{mem_h0}->{mem_h1}")
        # leftover 4: the server's own memories are FACTS in the third person, never a soul's voice
        mem_texts = [r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HAS_MEMORY]->(m:MemoryNode) "
                  "WHERE m.id STARTS WITH 'mem_will_' RETURN m.subjective_summary", {"c": nh})]
        host_txt = visits.stay_memory_text(conn, base, "host", "content", 3)
        guest_txt = visits.stay_memory_text(conn, base, "guest", "content", 1)
        gn_, hn_ = visits._name(conn, gE), visits._name(conn, nh)
        check("(leftover 4) the host's server-written memory is in the stay's facts: who, days, verdict",
              host_txt in mem_texts or any(t.startswith(f"{hn_} hosted {gn_} for 3 days") for t in mem_texts),
              f"{host_txt!r} in {mem_texts[-3:]}")
        check("(leftover 4) the guest's fallback line carries who, host, 1 day, verdict",
              guest_txt.startswith(f"{gn_} stayed 1 day as a guest of {hn_}") and "content" in guest_txt,
              guest_txt)
        import re as _re
        check("(leftover 4) neither line is in a soul's first person",
              not _re.search(r"\b(I|me|my|mine|we|our)\b", host_txt + " " + guest_txt), host_txt + " | " + guest_txt)
        check("delighted +6 / content +3 / indifferent 0 / disappointed -4 / insulted -8, bounded",
              [figs[v][1] for v in visits.VERDICTS] == [6, 3, 0, -4, -8], f"{figs}")
        check("the host feels half of it (3, 1, 0, -2, -4)",
              [figs[v][2] for v in visits.VERDICTS] == [3, 1, 0, -2, -4], f"{figs}")
        check("an INSULTED guest leaves a slight deed known to him",
              _one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'slight' "
                         "RETURN d.id", {"c": gE}) is not None)
        # fewer than two full days: nothing good
        short_v = dict(base, arrive_day=today0 - 1, id="visit_probe_y")
        visits.facts_add(conn, "visit_probe_y", "arrived_day", today0 - 1)
        set_op(gE, nh, 0)
        d_short = visits.apply_verdict(conn, short_v, "delighted", "", "model")
        check("fewer than 2 full days hosted: a delighted guest gives NO positive regard",
              d_short == 0 and op(gE, nh) == 0, f"{d_short}/{op(gE, nh)}")
        short_bad = visits.apply_verdict(conn, short_v, "insulted", "", "model")
        check("...but an insult is never softened", short_bad == -8, f"{short_bad}")
        # the model's verdict is read, a bad one falls back to the server
        MODEL["fn"] = lambda s, p: {"verdict": "Content", "gist": "fine"}
        vtmp = visits.create(conn, gE, host, "friendship", today0 + 5000, 3, "guest")
        check("verdict_of reads the model's word", visits.verdict_of(conn, vtmp)[0] == "content")
        MODEL["fn"] = lambda s, p: {"verdict": "ecstatic"}
        r_bad = visits.verdict_of(conn, vtmp)
        check("a verdict outside the five falls back to the server's", r_bad[2] == "server" and r_bad[0] in visits.VERDICTS)
        seen2 = {}

        def _sniff2(s, p):
            seen2["p"] = p
            return None
        MODEL["fn"] = _sniff2
        visits.verdict_of(conn, vtmp)
        for k in ("purpose", "guest", "host", "regard", "days_hosted", "stay_days", "ledger", "verdicts"):
            check(f"the verdict payload carries `{k}`", k in (seen2.get("p") or {}))
        visits.cancel(conn, vtmp)

        # ------------------------------------------------------------------
        # 8. V2 insulted; V3 a one-day stay; V4 a repeat guest inside 30 days
        # ------------------------------------------------------------------
        MODEL["fn"] = lambda s, p: {"verdict": "insulted", "gist": "ill used"}
        vidB, dB = to_staying(gB, host, stay=2)
        set_op(gB, host, 0)
        _set_day(conn, dB + 1)
        visits.daily_step(conn, dB + 1)
        _set_day(conn, dB + 2)
        visits.daily_step(conn, dB + 2)
        visits.farewell(conn, vidB)
        check("an insulted guest: -8 to the host, a slight deed in the world",
              op(gB, host) == -8
              and _one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'slight' "
                             "RETURN d.id", {"c": gB}) is not None, f"op={op(gB, host)}")
        go_home(vidB)

        MODEL["fn"] = lambda s, p: {"verdict": "delighted", "gist": "very good"}
        vidC, dC = to_staying(gC, host, stay=1)
        set_op(gC, host, 0)
        _set_day(conn, dC + 1)
        visits.daily_step(conn, dC + 1)
        visits.farewell(conn, vidC)
        check("a one-day stay gives no positive regard however delighted", op(gC, host) == 0, f"{op(gC, host)}")
        go_home(vidC)

        # gA again, within 30 days: the good is halved
        vidA2, dA2 = to_staying(gA, host, stay=3)
        # (the first stay's `left_day` is the day it ended; put this one inside the window)
        vprev = visits.get(conn, vidA)
        vprev["left_day"] = dA2 - 5
        visits._write(conn, vprev)
        set_op(gA, host, 0)
        for dd in (dA2 + 1, dA2 + 2, dA2 + 3):
            _set_day(conn, dd)
            visits.daily_step(conn, dd)
        visits.farewell(conn, vidA2)
        check("the same guest again within 30 days gives half the good (+3, not +6)",
              op(gA, host) == 3, f"{op(gA, host)}")
        go_home(vidA2)

        # ------------------------------------------------------------------
        # 9. no farewell: the evening bell and the SERVER's verdict, no model
        # ------------------------------------------------------------------
        MODEL["fn"] = lambda s, p: {"verdict": "delighted"}
        calls0 = MODEL["calls"]
        vidD, dD = to_staying(gD, host, stay=3)
        for dd in (dD + 1, dD + 2, dD + 3):
            _set_day(conn, dd)
            visits.daily_step(conn, dd)
        check("on his day he is leaving", visits.get(conn, vidD)["state"] == "leaving")
        visits.tick(conn, (dD + 3) * 1440 + 18 * 60)
        vD = visits.get(conn, vidD)
        check("the evening bell sends him with the SERVER's verdict, and no model was asked",
              vD["state"] == "done" and (vD.get("verdict") or {}).get("src") == "server"
              and MODEL["calls"] == calls0, f"{vD.get('verdict')} calls={MODEL['calls'] - calls0}")
        go_home(vidD)

        # ------------------------------------------------------------------
        # 9b. the farewell approach: on his day, from the morning, with the lord
        #     here and free; once; and a goodbye spoken in parley settles him
        # ------------------------------------------------------------------
        MODEL["fn"] = lambda s, p: {"verdict": "content", "gist": "well enough"}
        vidF, dF = to_staying(gC, host, stay=2)
        for dd in (dF + 1, dF + 2):
            _set_day(conn, dd)
            visits.daily_step(conn, dd)
        check("(farewell) he is 'leaving' on his day", visits.get(conn, vidF)["state"] == "leaving")
        seeks = []
        real_seek, real_here = visits._seek_lord, visits._lord_in_host_fort
        visits._seek_lord = lambda c, v_, fort, now, ev: (seeks.append(now) or "seek:begin")
        try:
            visits._lord_in_host_fort = lambda c, v_, p_: True
            visits.farewell_tick(conn, host_fort, (dF + 2) * 1440 + 8 * 60)
            check("(farewell) he does not come at dawn", not seeks)
            visits._lord_in_host_fort = lambda c, v_, p_: False
            visits.farewell_tick(conn, host_fort, (dF + 2) * 1440 + 10 * 60)
            check("(farewell) he does not seek a lord who is away", not seeks)
            visits._lord_in_host_fort = lambda c, v_, p_: True
            visits.farewell_tick(conn, host_fort, (dF + 2) * 1440 + 10 * 60 + 31)
            check("(farewell) the lord under his roof, awake: the guest seeks him",
                  len(seeks) == 1 and visits.facts_of(conn, vidF).get("farewell_sought") is True, f"{seeks}")
            visits.farewell_tick(conn, host_fort, (dF + 2) * 1440 + 13 * 60)
            check("(farewell) ...once", len(seeks) == 1)
        finally:
            visits._seek_lord, visits._lord_in_host_fort = real_seek, real_here
        owed = visits.on_parley_closed(conn, host, {host, gC}, 5, (dF + 2) * 1440 + 700)
        check("(farewell) a parley closing with a leaving guest owes his goodbye", owed == [vidF], f"{owed}")
        visits.settle_farewells(conn, owed)
        vF = visits.get(conn, vidF)
        check("(farewell) settled: he rides, the verdict is the model's",
              vF["state"] == "done" and (vF.get("verdict") or {}).get("v") == "content"
              and vF["verdict"].get("src") == "model", f"{vF.get('verdict')}")
        go_home(vidF)

        # ------------------------------------------------------------------
        # 10. NPC <-> NPC: the table and the server's verdict, no model
        # ------------------------------------------------------------------
        npc_host = None
        for c in cands:
            if c[0] not in (gA, gB, gC, gD, gE):
                npc_host = c[0]
                break
        if npc_host is None:
            npc_host = gC
        calls0 = MODEL["calls"]
        if npc_host != gB:
            vidN, dN = to_staying(gB, npc_host, stay=2)
            vN = visits.get(conn, vidN)
            if vN["state"] == "staying":
                fN = visits.facts_of(conn, vidN)
                check("an NPC<->NPC visit pays its table too (first day on arrival)",
                      fN.get("paid_through") == dN, f"{fN}")
                for dd in (dN + 1, dN + 2):
                    _set_day(conn, dd)
                    visits.daily_step(conn, dd)
                visits.tick(conn, (dN + 2) * 1440 + 18 * 60)
                vN = visits.get(conn, vidN)
                check("...and ends on the server's verdict with no model call",
                      vN["state"] == "done" and (vN.get("verdict") or {}).get("src") == "server"
                      and MODEL["calls"] == calls0, f"{vN.get('verdict')}")
                go_home(vidN)
            else:
                print(f"  (note: NPC<->NPC visit did not reach 'staying' here: {vN['state']})")

        # ------------------------------------------------------------------
        # 11. the unbidden guest
        # ------------------------------------------------------------------
        # (a) a calm, fond guest refused stays refused (the server's roll is rare)
        MODEL["fn"] = None
        dU = day_clear()
        _set_day(conn, dU)
        rdU = guests.road_days(conn, gC, host_fort)
        vcalm = visits.create(conn, gC, host, "friendship", dU + rdU + 4, 3, "guest")
        set_op(gC, host, 100)
        visits.decline(conn, vcalm)
        check("a refused guest who loves the host does not come anyway (no model: the rare server roll)",
              visits.get(conn, vcalm)["state"] == "declined")

        # (b) his model says come: agreed + unbidden, off the lord's calendar
        MODEL["fn"] = lambda s, p: {"come": True, "reasoning": "x"}
        seenU = {}

        def _sniffU(s, p):
            seenU["p"] = p
            return {"come": True, "reasoning": "x"}
        MODEL["fn"] = _sniffU
        dU = day_clear()
        _set_day(conn, dU)
        rdU = guests.road_days(conn, gD, host_fort)
        vU = visits.create(conn, gD, host, "friendship", dU + rdU + 4, 3, "guest")
        check("decline() lets the refused guest's model choose",
              visits.decline(conn, vU) and visits.get(conn, vU)["state"] == "agreed"
              and visits.get(conn, vU).get("unbidden") is True, f"{visits.get(conn, vU)}")
        for k in ("traits", "regard", "purpose", "refusal_words", "rank", "road_days"):
            check(f"the come_anyway payload carries `{k}`", k in (seenU.get("p") or {}))
        check("an unbidden visit is not on the lord's calendar",
              all(m["id"] != vU for m in visits.mine(conn, host)))
        vv = visits.get(conn, vU)
        _set_day(conn, vv["arrive_day"] - vv["road"])
        visits.daily_step(conn, vv["arrive_day"] - vv["road"])
        d = vv["arrive_day"] - vv["road"]
        j = _journey(vU)
        if visits.get(conn, vU)["state"] == "riding" and j is not None:
            d = d + max(1, len(j.get("itinerary") or [])) + visits.ARRIVE_GRACE_DAYS
            _set_day(conn, d)
            visits.daily_step(conn, d)
        vv = visits.get(conn, vU)
        check("he arrives and is held at the GATE: staying, gate flag, no table laid",
              vv["state"] == "staying" and vv.get("gate") is True
              and "paid_through" not in visits.facts_of(conn, vU), f"{vv['state']} {vv.get('gate')}")
        gate_room = visits.gate_room(conn, host_fort)
        at = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id "
                        "ORDER BY l.id LIMIT 1", {"c": gD})
        check("...stood in the gatehouse (or the keep's entrance), not in the keep",
              gate_room is None or (at is not None and at[0] == gate_room), f"{at} vs {gate_room}")
        check("...in nobody's guest chamber (no guest bed assigned)",
              (_row(vU) or {}).get("beds", {}).get(gD) == (_row(vU) or {}).get("prev_sleep_room"))
        real_here = visits._lord_in_host_fort
        visits._lord_in_host_fort = lambda c, v_, p: True
        try:
            gate_list = visits.at_gate(conn, host)
        finally:
            visits._lord_in_host_fort = real_here
        check("the lord, under his roof, is shown the party at his gate",
              any(g["id"] == vU for g in gate_list), f"{gate_list}")
        check("the herald's cry carries the unbidden flag (DATA)",
              "unbidden" in inspect.signature(arrivals._cry_arrival_safe).parameters
              and "unbidden" in inspect.getsource(__import__("db.herald", fromlist=["x"])._arrival_facts) + inspect.getsource(
                  __import__("db.herald", fromlist=["x"])._queue_arrival_line))

        # let in: lodged, received as any guest, the table laid from today
        res = visits.let_in(conn, vU)
        vv = visits.get(conn, vU)
        fU = visits.facts_of(conn, vU)
        check("let_in: no longer at the gate, staying a normal stay from today",
              res["ok"] and not vv.get("gate") and vv["state"] == "staying" and vv["arrive_day"] == d
              and vv["depart_day"] == d + 3, f"{vv}")
        check("...the first day's table charged now", fU.get("paid_through") == d, f"{fU}")
        check("...lodged in the keep (a pending arrival for the lord to receive)",
              any(rec.get("visitor_cid") == gD and rec.get("state") == "pending"
                  for rec in (guests.load_state(conn).get("court_arrivals") or {}).values()
                  if isinstance(rec, dict)) or gD in guests.lodged_at(conn, host_fort))
        MODEL["fn"] = None
        visits.break_(conn, vU, "probe")
        go_home(vU)

        # (c) barred: broken, -10, a slight deed, the party rides home
        MODEL["fn"] = lambda s, p: {"come": True}
        dU = day_clear()
        _set_day(conn, dU)
        rdU = guests.road_days(conn, gB, host_fort)
        vBar = visits.create(conn, gB, host, "friendship", dU + rdU + 4, 3, "guest")
        visits.decline(conn, vBar)
        vv = visits.get(conn, vBar)
        d = vv["arrive_day"] - vv["road"]
        _set_day(conn, d)
        visits.daily_step(conn, d)
        j = _journey(vBar)
        if visits.get(conn, vBar)["state"] == "riding" and j is not None:
            d = d + max(1, len(j.get("itinerary") or [])) + visits.ARRIVE_GRACE_DAYS
            _set_day(conn, d)
            visits.daily_step(conn, d)
        set_op(gB, host, 0)
        rb = visits.bar(conn, vBar)
        vv = visits.get(conn, vBar)
        check("bar: the visit is broken (barred)", rb["ok"] and vv["state"] == "broken" and vv.get("why") == "barred",
              f"{vv['state']}/{vv.get('why')}")
        check("...his regard for the host falls by 10", op(gB, host) == -10, f"{op(gB, host)}")
        check("...a slight deed is in the world, known to him",
              _one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'slight' "
                         "RETURN d.id", {"c": gB}) is not None)
        jb = _journey(vBar)
        check("...and the party rides home at once (a real return trip)",
              jb is not None and jb.get("kind") == "npc_return", f"{jb and jb.get('kind')}")
        go_home(vBar)

        # (d) the gate unanswered: they turn for home, a little cooler
        MODEL["fn"] = lambda s, p: {"come": True}
        dU = day_clear()
        _set_day(conn, dU)
        rdU = guests.road_days(conn, gA, host_fort)
        vWait = visits.create(conn, gA, host, "friendship", dU + rdU + 4, 3, "guest")
        visits.decline(conn, vWait)
        vv = visits.get(conn, vWait)
        d = vv["arrive_day"] - vv["road"]
        _set_day(conn, d)
        visits.daily_step(conn, d)
        j = _journey(vWait)
        if visits.get(conn, vWait)["state"] == "riding" and j is not None:
            d = d + max(1, len(j.get("itinerary") or [])) + visits.ARRIVE_GRACE_DAYS
            _set_day(conn, d)
            visits.daily_step(conn, d)
        set_op(gA, host, 0)
        if visits.get(conn, vWait).get("gate"):
            for dd in range(d + 1, d + visits.GATE_WAIT_DAYS + 2):
                _set_day(conn, dd)
                visits.daily_step(conn, dd)
            vv = visits.get(conn, vWait)
            check("an unbidden party the lord never answered turns home (broken), regard -3",
                  vv["state"] == "broken" and vv.get("why") == "gate_unanswered"
                  and op(gA, host) == visits.GATE_UNANSWERED_REGARD, f"{vv['state']}/{vv.get('why')}/{op(gA, host)}")
            go_home(vWait)
        else:
            print("  (note: the second unbidden party was not at the gate in this world)")
        # ------------------------------------------------------------------
        # 12. fix list (11-05): the verdict's model call holds no writer and its
        #     answer never lands on a visit that moved on
        # ------------------------------------------------------------------
        import contextlib
        depth = {"n": 0}

        @contextlib.contextmanager
        def _wr():
            depth["n"] += 1
            try:
                yield True
            finally:
                depth["n"] -= 1

        applied = []
        real_apply = visits.apply_verdict

        def counting_apply(c, v_, *a, **k):
            applied.append(v_["id"])
            return real_apply(c, v_, *a, **k)

        seen_depth = []
        MODEL["fn"] = lambda s, p: (seen_depth.append(depth["n"]) or {"verdict": "content", "gist": "ok"})
        vidW, dW = to_staying(gC, host, stay=2)
        for dd in (dW + 1, dW + 2):
            _set_day(conn, dd)
            visits.daily_step(conn, dd)
        check("(fix 1) he is 'leaving' on his day", visits.get(conn, vidW)["state"] == "leaving")
        visits.apply_verdict = counting_apply
        try:
            visits.farewell(conn, vidW, write=lambda: _wr())
        finally:
            visits.apply_verdict = real_apply
        vW = visits.get(conn, vidW)
        check("(fix 1) the guest's model is asked with NO writer held (the write section is short)",
              seen_depth == [0] and depth["n"] == 0, f"{seen_depth}")
        check("(fix 1) ...and the verdict is the model's, applied once, he is done",
              vW["state"] == "done" and (vW.get("verdict") or {}).get("src") == "model"
              and applied == [vidW], f"{vW['state']} {vW.get('verdict')} {applied}")
        go_home(vidW)

        # the bell rings while the model is still speaking: the stale answer must
        # not resurrect the node from done to leaving, nor judge the stay twice
        vidX, dX = to_staying(gC, host, stay=2)
        for dd in (dX + 1, dX + 2):
            _set_day(conn, dd)
            visits.daily_step(conn, dd)
        set_op(gC, host, 0)

        def _bell_during_model(s, p):
            visits.release(conn, vidX, why="evening_bell")
            return {"verdict": "insulted", "gist": "late"}
        MODEL["fn"] = _bell_during_model
        del applied[:]
        visits.apply_verdict = counting_apply
        try:
            visits.farewell(conn, vidX)
        finally:
            visits.apply_verdict = real_apply
        vX = visits.get(conn, vidX)
        check("(fix 1) a model answer that returns after the release does not raise the dead",
              vX["state"] == "done", f"{vX['state']}")
        check("(fix 1) ...the stay is judged ONCE (the release's server verdict), not the late insult",
              applied == [vidX] and (vX.get("verdict") or {}).get("src") == "server"
              and op(gC, host) > -8, f"{applied} {vX.get('verdict')} op={op(gC, host)}")
        go_home(vidX)

        # ------------------------------------------------------------------
        # 13. fix 2: two tables in one day pass cost exactly two tables
        # ------------------------------------------------------------------
        from db import econ as econ_mod

        def folk_total():
            return sum(int(c.get("folk_d") or 0)
                       for c in (econ_mod.load(conn).get("counties") or {}).values())

        MODEL["fn"] = None
        fund(host, 400000)
        vidP, dP = to_staying(gA, host, stay=10)
        _set_day(conn, dP + 1)
        rdQ = guests.road_days(conn, gD, host_fort)
        arriveQ = dP + 1 + rdQ + 3
        vidQ = visits.create(conn, gD, host, "friendship", arriveQ, 3, "guest")
        visits.agree(conn, vidQ)
        dQ = arriveQ - rdQ
        _set_day(conn, dQ)
        visits.daily_step(conn, dQ)
        jQ = _journey(vidQ)
        if visits.get(conn, vidQ)["state"] == "riding" and jQ is not None:
            d2 = dQ + max(1, len(jQ.get("itinerary") or [])) + visits.ARRIVE_GRACE_DAYS
            chest0, folk0 = chest(host), folk_total()
            hc0 = int(visits.facts_of(conn, vidP).get("hosted_coin") or 0)
            _set_day(conn, d2)
            visits.daily_step(conn, d2)
            vQ = visits.get(conn, vidQ)
            chest1, folk1 = chest(host), folk_total()
            hcP = int(visits.facts_of(conn, vidP).get("hosted_coin") or 0) - hc0
            hcQ = int(visits.facts_of(conn, vidQ).get("hosted_coin") or 0)
            check("(fix 2) the second guest stepped off the road in the same pass as the first one's night",
                  vQ["state"] == "staying" and hcP > 0 and hcQ > 0, f"{vQ['state']} P+{hcP} Q={hcQ}")
            check("(fix 2) the chest paid exactly the two ledgers' sum",
                  chest0 - chest1 == hcP + hcQ, f"chest -{chest0 - chest1} ledgers {hcP}+{hcQ}")
            check("(fix 2) ...and the county folk received it all (coin conserved, none lost to a stale save)",
                  folk1 - folk0 == chest0 - chest1, f"folk +{folk1 - folk0} chest -{chest0 - chest1}")
        else:
            print(f"  (note: the second guest was not riding in this world: {visits.get(conn, vidQ)['state']})")
        # no county to pay: nobody is paid and the coin stays in the chest
        real_pc = feasts.pay_county
        feasts.pay_county = lambda *a, **k: None
        try:
            ch_a = chest(host)
            rr = visits._charge_day(conn, visits._Hosting(conn), visits.get(conn, vidP),
                                    dP + 3, 3, 4, 0)
            check("(fix 2) with no county to pay, the table's coin is not burned off the map",
                  rr["paid"] == 0 and chest(host) == ch_a, f"{rr} chest {ch_a}->{chest(host)}")
        finally:
            feasts.pay_county = real_pc
        for vv_ in (vidP, vidQ):
            if visits.get(conn, vv_) and visits.get(conn, vv_)["state"] in ("staying", "leaving"):
                visits.break_(conn, vv_, "probe")
                go_home(vv_)

        # ------------------------------------------------------------------
        # 14. fix 4: the lord, a GUEST, rides out of the host's fort early
        # ------------------------------------------------------------------
        npc = gB
        dL = day_clear()
        while dL <= int(noble_travel._load_state().get("visits_day") or 0):
            dL = day_clear()        # the day pass runs once a day: stay ahead of its cursor
        _set_day(conn, dL)
        vidL = visits.create(conn, host, npc, "friendship", dL, 8, "guest")
        vL = visits.get(conn, vidL)
        vL["arrive_day"], vL["depart_day"] = dL, dL + 8
        visits._write(conn, vL, "staying")
        visits.facts_add(conn, vidL, "arrived_day", dL)
        set_op(npc, host, 0)
        _set_day(conn, dL + 1)
        visits.daily_step(conn, dL + 1)
        vL = visits.get(conn, vidL)
        check("(fix 4) the lord left the host's fort on day 2 of 8: the stay is done, not 'staying'",
              vL["state"] == "done", f"{vL['state']}")
        check("(fix 4) ...with the host's verdict of him counted against (left early)",
              (vL.get("verdict") or {}).get("v") in ("disappointed", "insulted")
              and op(npc, host) < 0, f"{vL.get('verdict')} op={op(npc, host)}")
        chest_n1 = chest(npc)
        _set_day(conn, dL + 2)
        visits.daily_step(conn, dL + 2)
        check("(fix 4) ...and the NPC host pays nothing more for a guest who is gone",
              chest(npc) == chest_n1 and visits.get(conn, vidL)["state"] == "done"
              and not any(m["id"] == vidL for m in visits.mine(conn, host)),
              f"{chest_n1}->{chest(npc)}")

        # ------------------------------------------------------------------
        # 15. fix 5: a guest who arrives while the lord is away / in a Span is
        #     received by the hall, and no snub runs for a lord who was not there
        # ------------------------------------------------------------------
        def court_rec(c):
            for r in (guests.load_state(conn).get("court_arrivals") or {}).values():
                if isinstance(r, dict) and r.get("visitor_cid") == c and r.get("fort_id") == host_fort:
                    return r
            return None

        real_here, real_span = visits._lord_in_host_fort, arrivals.lord_span_open
        # (a) the lord is away from the host fort
        vidR, dR = to_staying(gB, host, stay=5)
        set_op(gB, host, 0)
        visits._lord_in_host_fort = lambda c, v_, p_: False
        try:
            _set_day(conn, dR + 1)
            visits.daily_step(conn, dR + 1)
        finally:
            visits._lord_in_host_fort = real_here
        fR2 = visits.facts_of(conn, vidR)
        check("(fix 5) the lord away: the hall receiver received the guest (ledger: steward)",
              fR2.get("receiver") == "steward" and fR2.get("received_at"), f"{fR2}")
        rec = court_rec(gB)
        check("(fix 5) ...his court arrival is closed at no cost to the lord's regard",
              rec is None or (rec.get("state") != "pending" and not rec.get("snubbed")
                              and int(rec.get("opinion_delta") or 0) == 0), f"{rec}")
        check("(fix 5) ...and nothing is charged as 'ignored' or 'no one received him'",
              not [s_ for s_ in (fR2.get("slights") or []) if s_[1] in ("ignored", "unreceived")]
              and op(gB, host) == 0, f"{fR2.get('slights')} op={op(gB, host)}")
        visits.break_(conn, vidR, "probe")
        go_home(vidR)

        # (b) the lord shut in a Span (at his fort, but not in the hall)
        vidS, dS = to_staying(gC, host, stay=5)
        arrivals.lord_span_open = lambda c: True
        try:
            _set_day(conn, dS + 1)
            visits.daily_step(conn, dS + 1)
        finally:
            arrivals.lord_span_open = real_span
        check("(fix 5) the lord in a Span: the steward receives the guest",
              visits.facts_of(conn, vidS).get("receiver") == "steward", f"{visits.facts_of(conn, vidS)}")
        visits.break_(conn, vidS, "probe")
        go_home(vidS)

        # (c) the lord at home with no Span who simply ignores a guest: nothing changes
        vidT, dT = to_staying(gD, host, stay=5)
        visits._lord_in_host_fort = lambda c, v_, p_: True
        arrivals.lord_span_open = lambda c: False
        try:
            _set_day(conn, dT + 1)
            visits.daily_step(conn, dT + 1)
        finally:
            visits._lord_in_host_fort, arrivals.lord_span_open = real_here, real_span
        check("(fix 5) the lord at home with no Span: no one receives for him (the snub stays his to earn)",
              "receiver" not in visits.facts_of(conn, vidT), f"{visits.facts_of(conn, vidT)}")
        visits.break_(conn, vidT, "probe")
        go_home(vidT)

        # (d) the snub clock does not run while a Span is open
        def snub_after(guest_cid, span):
            vidZ, dZ = to_staying(guest_cid, host, stay=9)
            arrivals.save_arrivals_state(conn, lambda s_: s_.__setitem__("arrivals_cursor_day", dZ))
            arrivals.lord_span_open = lambda c: span
            try:
                arrivals.daily_sweep(conn, dZ + 5)
            finally:
                arrivals.lord_span_open = real_span
            r_ = court_rec(guest_cid)
            out = bool(r_ and r_.get("snubbed"))
            visits.break_(conn, vidZ, "probe")
            go_home(vidZ)
            return out, r_
        sn_span, r_span = snub_after(gB, True)
        check("(fix 5) days of waiting through a Span earn no 'ignored' snub", not sn_span, f"{r_span}")
        sn_open, r_open = snub_after(gC, False)
        check("(fix 5) ...while a lord at home who ignores a guest still earns it (control)",
              sn_open, f"{r_open}")

        # ------------------------------------------------------------------
        # 12. a steward-received guest takes idle turns (visits leftover 2)
        # ------------------------------------------------------------------
        # The SPOKE_WITH gate stays for everyone else; a lodged guest the household
        # RECEIVED (the ledger's 'receiver', the steward included) is admitted without
        # an edge being forged.
        def _league_of(guest_cid, received):
            """A fresh staying visit for `guest_cid` with no SPOKE_WITH edge to the lord,
            marked received by the steward (or by nobody): is he in the league?"""
            conn.execute("MATCH (a:Character {id: $a})-[r:SPOKE_WITH]->(b:Character {id: $b}) DELETE r",
                         {"a": guest_cid, "b": host})
            conn.execute("MATCH (a:Character {id: $a})-[r:SPOKE_WITH]->(b:Character {id: $b}) DELETE r",
                         {"a": host, "b": guest_cid})
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": guest_cid})
            vid_, d_ = to_staying(guest_cid, host, stay=4)
            _set_day(conn, d_)
            # (to_staying may already have had the hall receive for an absent lord: pin the case)
            visits.facts_add(conn, vid_, "receiver", "steward" if received else "")
            visits._STAY_IDX["conn"] = None
            spoke_ = guest_cid in {r[0] for r in _rows(conn, met_q, {"b": host})}
            state_ = visits.get(conn, vid_)["state"]
            roster_ = [m for m in drama_engine._load_roster(conn, host_fort)
                       if m["cid"] != guest_cid] + [_member(guest_cid)]
            now_ = d_ * 1440 + 600
            ids_ = {m["cid"] for _s, m, _w in idle_engine.priority_queue(conn, host_fort, roster_, host, {}, now_)}
            forged_ = guest_cid in {r[0] for r in _rows(conn, met_q, {"b": host})}
            visits.break_(conn, vid_, "probe")
            go_home(vid_)
            visits._STAY_IDX["conn"] = None
            ids_after = {m["cid"] for _s, m, _w in
                         idle_engine.priority_queue(conn, host_fort, roster_, host, {}, now_ + 60)}
            return dict(spoke=spoke_, state=state_, in_league=guest_cid in ids_, forged=forged_,
                        after=guest_cid in ids_after)
        r_st = _league_of(gD, True)
        check("(leftover 2) the steward-received guest, with no SPOKE_WITH, takes a league place",
              r_st["state"] == "staying" and not r_st["spoke"] and r_st["in_league"], str(r_st))
        check("(leftover 2) ...and no SPOKE_WITH edge was forged for him", not r_st["forged"], str(r_st))
        check("(leftover 2) once the visit ends the admission ends with it", not r_st["after"], str(r_st))
        r_no = _league_of(gC, False)
        check("(leftover 2) a lodged guest nobody received stays out (the gate holds for him)",
              r_no["state"] == "staying" and not r_no["in_league"], str(r_no))
    finally:
        visits._call_model = _REAL_CALL
        try:
            conn.close()
        except Exception:
            pass
        try:
            db.close()
        except Exception:
            pass

    print(f"\nvisit_stay_probe: {PASSED} passed, {FAILED} failed")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
