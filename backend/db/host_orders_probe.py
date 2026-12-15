"""
host_orders_probe.py - host orders, contact, the relief march, orders by
courier (Realm Statecraft 1.4; db/host_orders.py and war_engine's contact
gate). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe host_orders_probe

  A  defaults: the attacker advances on the goal seeking battle, the defender
     holds; an order is read only from its written effective_day
  B  courier vs presence: at the host's side (a journey fixture puts the lord
     in its county) the word is law today; on the road elsewhere (his
     LOCATED_IN unchanged) the order rides `courier_days` and takes effect on
     the rider's arrival day, to the day; the rider's arrival writes it in;
     a countermanded rider arrives void
  C  contact gating: Tier A before contact is a skirmish only in the default
     posture, nothing under hold; Tier B contact is investment, unchanged
  D  the always-run weekly step: a battle-less week charges upkeep, records
     the week, and ages the war into its fatigue white peace
  E  hold pays upkeep and never invests
  F  withdraw lifts the leaguer (invest_day gone), the host goes home, no fort
     falls afterwards, the war goes on
  G  the relief march: an AI defender chooses by boldness and the perceived
     ratio (keyed); the relief arrives, is in contact, and fights with the
     relief edge
  H  advance on a fort that is not the goal: validated; its fall occupies it
     without the goal's +30
  I  take command: the claim (a fact) names the lord at the muster, and is
     refused once the host has mustered
  J  replay determinism: the same orders on two copies of the world, one
     marched a day at a time and one in two jumps, end byte-identical
"""
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

if not os.environ.get("SOVEREIGN_WORLD_DIR"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import kuzu  # noqa: E402
from db import world_paths  # noqa: E402

PASS = 0
FAIL = 0


def check(label, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok    {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}  {detail}")


def rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def set_today(conn, day_ord):
    conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                 {"d": datetime.date.fromordinal(day_ord)})


def gold(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                   {"t": tid})[0])


# --------------------------------------------------------------- the fixture

class World:
    """The fixture on one connection: the lord ruling one title alone, a foe
    realm with at least two forted counties, two AI realms for Tier B."""

    def __init__(self, conn):
        from db import diplomacy as dp, war_engine as we
        self.conn = conn
        self.we = we
        self.dp = dp
        dp.ensure_schema(conn)
        we._configured["done"] = False
        we.configure(conn)
        # The probe owns its wars: no AI declarations underfoot.
        we._evaluate_realm = lambda *a, **k: None
        self.d0 = dp._today(conn)
        self.pid = dp.player_id(conn)
        self.cur = self.d0
        st = we._load_state(conn)
        st["cursor"] = self.d0
        we._save_state(conn, st)
        self.ok = self._pick()

    def _pick(self):
        conn, we = self.conn, self.we
        pr = rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                        "RETURN t.id ORDER BY t.id", {"c": self.pid})
        if not self.pid or not pr:
            return False
        # the crown he rules (not the alphabetical first of several titles)
        self.mine = we._player_war_title(conn)[1] or pr[0][0]
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                     "(:TitleNode) DELETE r", {"t": self.mine})
        we._EVAL_CACHE.clear()

        def realm_tops():
            ctx = we.WarContext(conn, self.d0)
            tops = sorted({ctx.realm_top(e) for e in we._evaluators(conn)
                           if ctx.ruler_of(ctx.realm_top(e))
                           and ctx.strength(ctx.realm_top(e)) > 0})
            return ctx, [t for t in tops
                         if t != self.mine and t != ctx.realm_top(self.mine)]
        ctx, tops = realm_tops()
        # A world need not hold three free realms (northwatchmoor: every duke
        # sits under one of two kings). The fixture needs a foe and two AI
        # realms for Tier B, so it frees dukes from their king on its own copy.
        if len(tops) < 3:
            for duke in sorted(r[0] for r in rows(
                    conn, "MATCH (t:TitleNode) WHERE t.tier = 'Duke' "
                          "RETURN t.id")):
                if len(tops) >= 3:
                    break
                if duke in tops or duke == self.mine:
                    continue
                conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]"
                             "->(:TitleNode) DELETE r", {"t": duke})
                we._EVAL_CACHE.clear()
                ctx, tops = realm_tops()

        def counts(top):
            return [t for t in ctx.members(top)
                    if ctx._title.get(t, ("",))[0] == "Count"
                    and we._county_fort(conn, t)]
        foe = next((t for t in tops if len(counts(t)) >= 2), None)
        if not foe:
            return False
        self.foe = foe
        seat_fort = we._county_fort(conn, foe)
        cs = counts(foe)
        self.goals = [t for t in cs if we._county_fort(conn, t) != seat_fort] or cs
        others = [t for t in tops if t != foe]
        if len(others) < 2:
            return False
        self.tb = (others[0], others[1])
        strength = max(500, ctx.strength(foe))
        self.strength = strength
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999, "
                     "t.military_strength = $s", {"t": self.mine, "s": strength})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999",
                     {"t": foe})
        for t in self.tb:
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999",
                         {"t": t})
        return True

    # ------------------------------------------------------------- the clock
    def run_to(self, day, step=False):
        if step:
            for d in range(self.cur + 1, day + 1):
                self.we.daily_pass(self.conn, d, [])
        elif day > self.cur:
            self.we.daily_pass(self.conn, day, [])
        self.cur = max(self.cur, day)
        set_today(self.conn, self.cur)

    # -------------------------------------------------------------- the wars
    def war(self, atk, dfd, goal, cb="cb_border_raid", day=None):
        we, conn = self.we, self.conn
        day = self.cur if day is None else day
        ctx = we.WarContext(conn, day)
        wid = we._declare_war(conn, ctx, cb, atk, dfd,
                              {"goal_title": goal, "claimant_cid": ""}, day, [])
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging'",
                     {"id": wid})
        return self.row(wid)

    def row(self, wid):
        r = one(self.conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                           "w.attacker_title, w.defender_title, w.goal_title, "
                           "w.claimant_cid, w.started_day, w.status, w.score, "
                           "w.holy, w.detail, w.tier", {"id": wid})
        keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
                "claimant_cid", "started_day", "status", "score", "holy",
                "detail", "tier")
        return dict(zip(keys, r)) if r else None

    def muster(self, war):
        # every fixture war musters the lord's full strength again (an
        # earlier war's muster emptied his fields)
        if self.mine in (war["attacker_title"], war["defender_title"]):
            self.conn.execute("MATCH (t:TitleNode {id: $t}) "
                              "SET t.military_strength = $s",
                              {"t": self.mine, "s": self.strength})
        ctx = self.we.WarContext(self.conn, self.cur)
        for side in ("attacker", "defender"):
            self.we._complete_muster(self.conn, ctx, war, side, self.cur)
        return self.hosts(war)

    def hosts(self, war):
        return self.we._hosts_of(self.conn, war["id"])

    def det(self, war):
        return json.loads(self.row(war["id"])["detail"] or "{}")

    # ------------------------------------------------------------ the places
    def xy(self, loc):
        r = one(self.conn, "MATCH (l:LocationNode {id: $l}) RETURN l.x, l.y",
                {"l": loc})
        return (float(r[0]), float(r[1])) if r and r[0] is not None else None

    def road_rows(self, loc):
        """A journey fixture: the lord's party on the road at a place."""
        x, y = self.xy(loc)
        return [{"_j": {"is_player": True, "v": 2}, "x": x, "y": y,
                 "character_id": self.pid, "kind": "", "is_player": True}]


def fingerprint(conn, d_from):
    out = []
    for r in rows(conn, "MATCH (w:WarNode) WHERE w.started_day >= $d RETURN w.id, "
                        "w.status, w.score, w.outcome, w.ended_day, w.detail "
                        "ORDER BY w.id", {"d": d_from}):
        out.append(["war", r[0], r[1], r[2], r[3], r[4],
                    json.dumps(json.loads(r[5] or "{}"), sort_keys=True)])
    for r in rows(conn, "MATCH (h:HostNode) RETURN h.id, h.state, h.banners, "
                        "h.loc_id, h.target_loc, h.detail ORDER BY h.id"):
        out.append(["host", r[0], r[1], r[2], r[3], r[4],
                    json.dumps(json.loads(r[5] or "{}"), sort_keys=True)])
    for r in rows(conn, "MATCH (a:TitleNode)-[o:OCCUPIED_BY]->(b:TitleNode) "
                        "RETURN a.id, b.id, o.war_id, o.since_day ORDER BY a.id"):
        out.append(["occ"] + list(r))
    return json.dumps(out, sort_keys=True, default=str)


# ------------------------------------------------------------------ sections

def run(conn):
    from db import host_orders as ho, war_field as wf
    W = World(conn)
    we, dp = W.we, W.dp
    check("fixture: the lord alone, a foe with two forted counties, two AI realms",
          W.ok)
    if not W.ok:
        return

    # ------------------------------------------------------------------ A
    print("A. defaults and the written date")
    da = ho.default_order("attacker")
    dd = ho.default_order("defender")
    check("attacker default: advance on the goal, seeking battle",
          (da["kind"], da["target_loc"], da["stance"]) == ("advance", "", "seek"))
    check("defender default: hold, seeking battle",
          (dd["kind"], dd["stance"]) == ("hold", "seek"))
    h = {"side": "attacker", "detail": json.dumps(
        {"order": {"kind": "hold", "stance": "seek", "effective_day": 10},
         "order_next": {"kind": "withdraw", "stance": "seek",
                        "effective_day": 20}})}
    check("an order is read only from its effective_day",
          ho.effective_order(h, 9)["kind"] == "advance"
          and ho.effective_order(h, 10)["kind"] == "hold"
          and ho.effective_order(h, 19)["kind"] == "hold"
          and ho.effective_order(h, 20)["kind"] == "withdraw")

    # ------------------------------------------------------------------ B
    print("B. courier vs presence")
    goal = W.goals[0]
    war = W.war(W.mine, W.foe, goal)
    check("a war of the lord's own is Tier A", war["tier"] == "A", war["tier"])
    hosts = W.muster(war)
    ha, hd = hosts.get("attacker"), hosts.get("defender")
    check("both hosts mustered; the defender stands at its seat fort",
          bool(ha and hd) and hd["loc_id"] == we._county_fort(conn, W.foe),
          str(hd and hd["loc_id"]))
    home = we._county_fort(conn, W.mine)
    far = we._county_fort(conn, goal)
    from db import rider_fog
    check("fixture: the forts' points lie in their own counties",
          rider_fog.county_at(conn, *W.xy(home)) == we._county_of(conn, home)
          and rider_fog.county_at(conn, *W.xy(far)) == we._county_of(conn, far))
    today = W.cur
    r = ho.issue(conn, war["id"], "hold", rows=W.road_rows(home))
    ha = W.hosts(war)["attacker"]
    check("at the host's side the word is law today",
          r.get("ok") and r.get("immediate") and r["effective_day"] == today
          and ho.effective_order(ha, today)["kind"] == "hold", str(r))
    n0 = len(dp.load_state(conn)["instruments"])
    r = ho.issue(conn, war["id"], "advance", target_loc=far,
                 rows=W.road_rows(far))
    st = dp.load_state(conn)
    inst = st["instruments"].get(r.get("inst_id") or "")
    expect = dp.courier_days(conn, dp.where_is(conn, W.pid),
                             ho.host_locator(conn, ha["id"]))
    check("on the road elsewhere (LOCATED_IN unchanged) the order rides",
          r.get("ok") and not r.get("immediate") and inst is not None
          and inst["kind"] == "host_order"
          and len(st["instruments"]) == n0 + 1, str(r))
    eff = int(r.get("effective_day") or 0)
    check("its effective day is the rider's arrival day",
          inst is not None and eff == int(inst["arrive_day"])
          and eff == today + expect and eff > today,
          f"{eff} vs {today}+{expect}")
    ha = W.hosts(war)["attacker"]
    check("effective_day honoured to the day",
          ho.effective_order(ha, eff - 1)["kind"] == "hold"
          and ho.effective_order(ha, eff)["kind"] == "advance")
    dp.daily_step(conn, eff)
    ha = W.hosts(war)["attacker"]
    det_h = json.loads(ha["detail"])
    check("the rider's arrival writes the order into force",
          (det_h.get("order") or {}).get("kind") == "advance"
          and not det_h.get("order_next")
          and dp.load_state(conn)["instruments"][inst["id"]]["state"] == "arrived")
    # a countermanded rider arrives void
    r1 = ho.issue(conn, war["id"], "withdraw", rows=W.road_rows(far))
    r2 = ho.issue(conn, war["id"], "hold", rows=W.road_rows(far))
    # (the spine's cursor already stands on the first rider's day: step past)
    dp.daily_step(conn, max(r1["effective_day"], r2["effective_day"]) + 1)
    st = dp.load_state(conn)
    check("a rider whose order was countermanded arrives void",
          st["instruments"][r1["inst_id"]]["state"] == "void"
          and st["instruments"][r2["inst_id"]]["state"] == "arrived")
    check("a defender's host refuses to advance; a stranger is refused a fort",
          not ho.build_order(conn, war, hd, "advance", None, None, today)[0]
          and not ho.issue(conn, war["id"], "advance", target_loc="nowhere",
                           rows=W.road_rows(home)).get("ok"))
    import statecraft_api as sa
    import war_api
    war_api.configure(conn)
    sa.configure(conn)
    rr = sa.do_act(conn, sa.ActBody(action="host_order", war_id=war["id"],
                                    kind="hold"))
    check("statecraft_api host_order answers in the act envelope",
          rr.get("ok") and isinstance(rr.get("lines"), list), str(rr))
    card = ho.card(conn, W.row(war["id"]), "attacker", rows=W.road_rows(far))
    check("the book's card speaks the order and the rider, with targets",
          card["mustered"] and card["line"] and card["targets"]
          and card["targets"][0]["goal"]
          and not any(ch.isdigit() for ch in card["line"]), str(card)[:300])

    # ------------------------------------------------------------------ C
    print("C. contact gating")
    war_c = W.war(W.mine, W.foe, W.goals[-1], cb="cb_border_raid",
                  day=W.cur - 1)
    hc = W.muster(war_c)
    ha, hd = hc["attacker"], hc["defender"]
    check("Tier A before contact: no contact, a skirmish in the default posture",
          not we.in_contact(conn, war_c, ha, hd, W.cur)
          and we.week_mode(conn, war_c, ha, hd, W.cur) == "skirmish")
    ho.issue(conn, war_c["id"], "hold", rows=W.road_rows(home))
    ha = W.hosts(war_c)["attacker"]
    check("under hold, no contact rolls no field at all",
          we.week_mode(conn, war_c, ha, hd, W.cur) is None)
    rep = we.week_report(conn, war_c, ha, hd, W.cur, "skirmish")
    full = we.resolve_battle(conn, war_c, ha, hd, W.cur)
    check("a skirmish is the same dice at a reduced step",
          rep["step"] == int(round(full["step"] * we.SKIRMISH_STEP_MULT)))
    a_t, b_t = W.tb
    ctxb = we.WarContext(conn, W.cur)
    gb = next((t for t in sorted(ctxb.members(b_t))
               if ctxb._title.get(t, ("",))[0] == "Count"), b_t)
    war_b = W.war(a_t, b_t, gb, day=W.cur - 2)
    hb = W.muster(war_b)
    check("an AI-vs-AI war is Tier B", war_b["tier"] == "B", war_b["tier"])
    check("Tier B: no contact before investment",
          not we.in_contact(conn, war_b, hb["attacker"], hb["defender"], W.cur))
    det_b = W.det(war_b)
    det_b["siege"] = {"invest_day": W.cur, "garrison": 50, "supply": 100,
                      "setback": 0}
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                 {"id": war_b["id"], "d": json.dumps(det_b)})
    war_b = W.row(war_b["id"])
    check("Tier B: investment is contact, wherever the hosts are",
          we.in_contact(conn, war_b, hb["attacker"], hb["defender"], W.cur)
          and we.week_mode(conn, war_b, hb["attacker"], hb["defender"],
                           W.cur) == "battle")

    # ------------------------------------------------------------- D and E
    print("D/E. the always-run week; hold pays and never invests")
    ds = wf.next_campaign_day(war_c["id"], W.cur)
    g0 = gold(conn, W.mine)
    s0 = int(W.row(war_c["id"])["score"])
    banners = int(W.hosts(war_c)["attacker"]["banners"])
    W.run_to(ds)
    det = W.det(war_c)
    import math
    charge = int(math.ceil(banners / 100.0 * we.WAR_CHEST_UPKEEP * 7 * (1.0 - we._stewardship_disc(conn, W.mine))))
    spent = g0 - gold(conn, W.mine)
    check("a battle-less week records itself and fights nothing",
          int(det.get("last_campaign_day") or 0) == ds
          and not det.get("battle")
          and int(W.row(war_c["id"])["score"]) in (s0, s0 - 1, s0 + 1))
    check("the battle-less week still charges the bread",
          spent >= charge, f"spent {spent}, a week costs {charge}")
    W.run_to(ds + 30)
    ha = W.hosts(war_c)["attacker"]
    det = W.det(war_c)
    check("hold never marches and never invests",
          ha["state"] == "camped" and not (det.get("siege") or {}).get("invest_day"),
          ha["state"])
    check("hold pays upkeep week on week",
          g0 - gold(conn, W.mine) >= 5 * charge,
          f"{g0 - gold(conn, W.mine)} < {5 * charge}")
    # fatigue: an old drawn war goes white on a quiet week
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.started_day = $s, w.score = 0",
                 {"id": war_c["id"], "s": W.cur - we.WAR_FATIGUE_DAYS - 10})
    W.run_to(wf.next_campaign_day(war_c["id"], W.cur))
    rc = W.row(war_c["id"])
    check("a quiet week ages the war into its fatigue white peace",
          rc["status"] == "ended"
          and one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.outcome",
                  {"id": war_c["id"]})[0] == "white", rc["status"])

    # ------------------------------------------------------------------ F
    print("F. withdraw lifts the leaguer")
    # war (B) still holds; send it on to its goal and let it sit down
    ho.issue(conn, war["id"], "advance", target_loc=far, rows=W.road_rows(home))
    for _ in range(4):
        W.run_to(W.cur + 7)
        if (W.det(war).get("siege") or {}).get("invest_day"):
            break
    det = W.det(war)
    ha, hd = W.hosts(war)["attacker"], W.hosts(war)["defender"]
    invested = bool((det.get("siege") or {}).get("invest_day"))
    check("the advance landed and sat down before its fort (contact)",
          invested and ha["loc_id"] == far
          and we.in_contact(conn, W.row(war["id"]), ha, hd, W.cur),
          f"{ha['state']} {ha['loc_id']} {det.get('siege')}")
    if W.row(war["id"])["status"] != "raging":
        check("withdraw (skipped: the war ended first)", True)
    else:
        r = ho.issue(conn, war["id"], "withdraw", rows=W.road_rows(far))
        check("withdraw at the host's side is immediate", r.get("immediate"),
              str(r))
        W.run_to(W.cur + 1)
        det = W.det(war)
        ha = W.hosts(war)["attacker"]
        check("the leaguer is lifted: no invest_day, the host marching home",
              not (det.get("siege") or {}).get("invest_day")
              and (det.get("siege_lifted") or {}).get("loc") == far
              and ha["state"] == "marching" and ha["target_loc"] == home,
              f"{det.get('siege')} {ha['state']} {ha['target_loc']}")
        check("siege_state reads nothing to fall",
              we.siege_state(W.row(war["id"])) is None)
        W.run_to(W.cur + 150)
        occ = one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                        "(:TitleNode) WHERE o.war_id = $w RETURN count(o)",
                  {"g": goal, "w": war["id"]})[0]
        fall = one(conn, "MATCH (e:EventNode) WHERE e.subject_id = $w AND "
                         "e.template_key = 'war_fall' RETURN count(e)",
                   {"w": war["id"]})[0]
        ha = W.hosts(war)["attacker"]
        check("no fort falls to an absent army", occ == 0 and fall == 0,
              f"occ {occ} fall {fall}")
        check("the host camps at home; the war goes on",
              ha["state"] == "camped" and ha["loc_id"] == home
              and W.row(war["id"])["status"] == "raging",
              f"{ha['state']} {ha['loc_id']} {W.row(war['id'])['status']}")

    # ------------------------------------------------------------------ G
    print("G. the relief march")
    # the war of section B's foe again, on its other county, a new war
    war_r = W.war(W.mine, W.foe, W.goals[0], cb="cb_border_raid",
                  day=W.cur - 3)
    if W.row(war["id"])["status"] == "raging":
        we._make_peace(conn, W.row(war["id"]), "white", W.cur, [])
    hr = W.muster(war_r)
    gfort = we._county_fort(conn, W.goals[0])
    for _ in range(4):
        W.run_to(W.cur + 4)
        if (W.det(war_r).get("siege") or {}).get("invest_day"):
            break
    war_r = W.row(war_r["id"])
    hr = W.hosts(war_r)
    import db.temperament as temperament
    real_vals, real_ratio = temperament.values_of, we.perceived_ratio
    try:
        temperament.values_of = lambda c, cid, cache=None: {"boldness": -95}
        we.perceived_ratio = lambda *a, **k: 0.3
        go_c, _w = ho.ai_relieves(conn, war_r, W.cur)
        wrote_c = ho.ai_week(conn, war_r, hr["attacker"], hr["defender"], W.cur)
        ord_c = ho.effective_order(W.hosts(war_r)["defender"], W.cur)
        temperament.values_of = lambda c, cid, cache=None: {"boldness": 95}
        we.perceived_ratio = lambda *a, **k: 1.6
        go_b, _w = ho.ai_relieves(conn, war_r, W.cur)
        wrote_b = ho.ai_week(conn, war_r, hr["attacker"], hr["defender"], W.cur)
    finally:
        temperament.values_of, we.perceived_ratio = real_vals, real_ratio
    hd = W.hosts(war_r)["defender"]
    # Realm Statecraft wave 3 (Argon F13): a cautious defender who will not
    # relieve keeps behind his walls - he holds, and takes stance avoid.
    check("a cautious, weaker defender does not relieve; he holds with stance avoid",
          not go_c and wrote_c and ord_c["kind"] == "hold"
          and ord_c["stance"] == "avoid" and ord_c["by"] == "ai", str(ord_c))
    check("a bold, stronger defender marches to relieve",
          go_b and wrote_b
          and ho.effective_order(hd, W.cur)["kind"] == "relieve"
          and ho.effective_order(hd, W.cur)["by"] == "ai")
    arrived = False
    for _ in range(12):
        W.run_to(W.cur + 1, step=True)
        hd = W.hosts(war_r)["defender"]
        if hd["state"] == "camped" and hd["loc_id"] == gfort:
            arrived = True
            break
        if W.row(war_r["id"])["status"] != "raging":
            break
    war_r = W.row(war_r["id"])
    if not arrived:
        check("relief arrival (skipped: the leaguer or the war ended first)",
              war_r["status"] != "raging"
              or not (W.det(war_r).get("siege") or {}).get("invest_day"))
    else:
        ha = W.hosts(war_r)["attacker"]
        check("the relief has come up to the besieged fort (recorded)",
              (json.loads(hd["detail"]).get("relief_arrived") or {}).get("loc")
              == gfort and we._relief_arrived(war_r, hd))
        check("it is in contact", we.in_contact(conn, war_r, ha, hd, W.cur))
        rep = we.resolve_battle(conn, war_r, ha, hd, W.cur)
        base = we._host_edge(conn, hd, True, {})
        check("it fights with the relief edge",
              abs(rep["edge_d"] - round(base + we.RELIEF_EDGE, 3)) < 1e-6,
              f"{rep['edge_d']} vs {base} + {we.RELIEF_EDGE}")

    # ------------------------------------------------------------------ H
    print("H. advance on a fort that is not the goal")
    if W.row(war_r["id"])["status"] == "raging":
        we._make_peace(conn, W.row(war_r["id"]), "white", W.cur, [])
    war_h = W.war(W.mine, W.foe, W.goals[0], cb="cb_border_raid",
                  day=W.cur - 4)
    W.muster(war_h)
    targets = ho.valid_targets(conn, war_h)
    other = next((t for t in targets if not t["goal"]), None)
    check("the targets: the goal first, every enemy county's fort",
          targets and targets[0]["goal"] and other is not None,
          str(targets)[:200])
    if other:
        r = ho.issue(conn, war_h["id"], "advance", target_loc=other["loc_id"],
                     rows=W.road_rows(home))
        check("an advance on another fort names its title",
              r.get("ok") and r["order"]["target_title"] == other["title_id"])
        for _ in range(4):
            W.run_to(W.cur + 4)
            if (W.det(war_h).get("siege") or {}).get("invest_day"):
                break
        sg = W.det(war_h).get("siege") or {}
        check("it sits down before that fort, not the goal",
              sg.get("target_title") == other["title_id"]
              and sg.get("target_loc") == other["loc_id"], str(sg))
        if sg.get("invest_day") and W.row(war_h["id"])["status"] == "raging":
            # P11 (49f58dfd): a castle joined to or inside a walled town is
            # invested at the town stage first; fall the town so the castle
            # stage begins before testing the fort's own fall.
            if sg.get("stage") == "town":
                det = W.det(war_h)
                det["siege"]["invest_day"] = W.cur - 400
                conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                             {"id": war_h["id"], "d": json.dumps(det)})
                W.run_to(W.cur + 1)
            nd = W.cur + 1
            while wf.is_campaign_day(war_h["id"], nd) or \
                    nd % we.DRIFT_PERIOD_DAYS == \
                    __import__("zlib").crc32(war_h["id"].encode()) % we.DRIFT_PERIOD_DAYS:
                nd += 1
            W.run_to(nd - 1)
            s0 = int(W.row(war_h["id"])["score"])
            det = W.det(war_h)
            det["siege"]["invest_day"] = nd - 400     # the larder is long gone
            conn.execute("MATCH (w:WarNode {id: $id}) SET w.detail = $d",
                         {"id": war_h["id"], "d": json.dumps(det)})
            W.run_to(nd)
            det = W.det(war_h)
            occ = one(conn, "MATCH (g:TitleNode {id: $g})-[o:OCCUPIED_BY]->"
                            "(:TitleNode) WHERE o.war_id = $w RETURN count(o)",
                      {"g": other["title_id"], "w": war_h["id"]})[0]
            check("its fall occupies it, without the goal's +30",
                  occ == 1 and other["title_id"] in (det.get("taken") or [])
                  and int(W.row(war_h["id"])["score"]) == s0
                  and not (det.get("siege") or {}).get("invest_day"),
                  f"occ {occ} score {s0}->{W.row(war_h['id'])['score']}")
            check("a taken fort is no longer a target",
                  other["loc_id"] not in [t["loc_id"]
                                          for t in ho.valid_targets(conn, W.row(war_h["id"]))])

    # ------------------------------------------------------------------ I
    print("I. take command")
    if W.row(war_h["id"])["status"] == "raging":
        we._make_peace(conn, W.row(war_h["id"]), "white", W.cur, [])
    war_i = W.war(W.mine, W.foe, W.goals[0], cb="cb_border_raid",
                  day=W.cur - 5)
    r = ho.take_command(conn, war_i["id"])
    det = W.det(war_i)
    check("take command writes the claim (a fact) before the muster",
          r.get("ok") and (det.get("command_claim") or {}).get("cid") == W.pid
          and det["command_claim"]["side"] == "attacker", str(r))
    real_pick = we._pick_commander
    try:
        we._pick_commander = lambda *a, **k: "someone_else"
        W.muster(W.row(war_i["id"]))
    finally:
        we._pick_commander = real_pick
    hi = W.hosts(war_i)
    check("the muster reads the claim: the lord commands",
          hi["attacker"]["commander_cid"] == W.pid
          and hi["defender"]["commander_cid"] == "someone_else",
          f"{hi['attacker']['commander_cid']} / {hi['defender']['commander_cid']}")
    check("take command after the muster is refused",
          not ho.take_command(conn, war_i["id"]).get("ok"))
    we._make_peace(conn, W.row(war_i["id"]), "white", W.cur, [])


def scenario(db_path, stepwise):
    """J: the same orders on a world copy, marched daily or in jumps."""
    db = kuzu.Database(db_path)
    conn = kuzu.Connection(db)
    try:
        from db import host_orders as ho
        W = World(conn)
        if not W.ok:
            return None
        we = W.we
        goal = W.goals[0]
        far = we._county_fort(conn, goal)
        home = we._county_fort(conn, W.mine)
        war = W.war(W.mine, W.foe, goal)
        W.muster(war)
        d_from = W.cur - 1
        # a courier order on muster day: hold, riding
        ho.issue(conn, war["id"], "hold", rows=W.road_rows(far))
        W.run_to(W.cur + 20, step=stepwise)
        # then advance on the goal at the host's side, and later withdraw
        ho.issue(conn, war["id"], "advance", target_loc=far,
                 rows=W.road_rows(home))
        W.run_to(W.cur + 30, step=stepwise)
        host = W.hosts(war)["attacker"]
        ho.issue(conn, war["id"], "withdraw",
                 rows=W.road_rows(we._host_place(conn, host)
                                  if host["state"] != "marching" else far))
        W.run_to(W.cur + 40, step=stepwise)
        return fingerprint(conn, d_from)
    finally:
        del conn
        db.close()


def main():
    print("=== host orders probe ===")
    src = world_paths.db_file()
    work = os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or tempfile.mkdtemp(
        prefix="host_orders_")
    copies = []
    for tag in ("j_daily", "j_jump"):
        d = os.path.join(work, tag)
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
        dst = os.path.join(d, "world.kuzu")
        shutil.copyfile(src, dst)
        if os.path.exists(src + ".wal"):
            shutil.copyfile(src + ".wal", dst + ".wal")
        copies.append(dst)
    db = kuzu.Database(src)
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print("J. replay determinism")
    from db import war_engine as we
    real_eval = we._evaluate_realm
    fa = scenario(copies[0], True)
    we._evaluate_realm = real_eval
    fb = scenario(copies[1], False)
    we._evaluate_realm = real_eval
    check("the scenario ran", fa is not None and fb is not None)
    check("daily ticks and jumps end byte-identical", fa == fb,
          "" if fa == fb else f"{len(fa or '')} vs {len(fb or '')}")
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
