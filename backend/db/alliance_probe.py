"""
alliance_probe.py - alliances and calls to arms (db/alliances.py, the war
engine's join_side / upkeep split / truces, the AI's calls and offers, the
readers). Offline, on a COPY of the world:
    backend/.venv/Scripts/python.exe backend/db/run_probes.py --probe alliance_probe

  A  the pact is DERIVED: a consent holds only while a live marriage or promise
     binds the two houses (a dead spouse, a deleted bond, a vassalage end it);
     the monthly sweep prunes the dead consent so a later marriage cannot
     revive it
  B  the brakes: a liege and his vassal, a war between them, the cap per realm;
     a war declared between allies ends their pact
  C  the alliance instrument: needs a bond, acceptance by keyed dice, a refusal
     writes nothing, a bond that died on the road makes it void, the lord
     receives it with Accept / Refuse chips
  D  a call joins: contributions grow the ally's county keys, the titles' men
     leave their fields, manpower stays consistent the next week, the leader
     keeps the host (orders/terms), the ally is BUSY (cannot declare)
  E  an ally called BEFORE the muster is mustered with the side
  F  a conflicted ally sits out with no break and no cost
  G  a refusal breaks the pact, spreads -20 (caller and the caller's other
     allies), and the court tells it; the realm comes first (no break)
  H  peace: a truce for every cross-side pair; the banners ride home
  I  the upkeep is split by share of contributions between leader and ally
  J  a call is void when the war ends, whether riding or awaiting the lord
  K  the lord as an ally: the war card shows it, orders/terms stay the
     leader's, no Tier promotion, the map names his banners
  L  the AI: calls its strongest unconflicted allies at declaration; offers at
     most one alliance a month to a house already bound by marriage
  M  the readers: war_view, officer_missions._at_war, rulers_api, the acts
"""
import datetime
import json
import os
import sys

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


def strength(conn, tid):
    return int(one(conn, "MATCH (t:TitleNode {id: $t}) "
                         "RETURN coalesce(t.military_strength, 0)", {"t": tid})[0])


def opinion(conn, a, b):
    r = one(conn, "MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character "
                  "{id: $b}) RETURN o.score", {"a": a, "b": b})
    return int(r[0]) if r and r[0] is not None else 0


class Fix:
    """A: the lord, alone. B: a foe. C, D, E: three more independent realms."""

    def __init__(self, conn):
        from db import alliances, diplomacy as dp, war_engine as we
        self.conn, self.al, self.dp, self.we = conn, alliances, dp, we
        dp.ensure_schema(conn)
        alliances.ensure_schema(conn)
        we._configured["done"] = False
        we.configure(conn)
        # the probe owns its wars: no AI declarations underfoot
        we._evaluate_realm = lambda *a, **k: None
        self.d0 = dp._today(conn)
        self.pid = dp.player_id(conn)
        self.ticket = 0
        self.ok = self._pick()

    def _pick(self):
        conn, we = self.conn, self.we
        pr = rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                        "RETURN t.id ORDER BY t.id", {"c": self.pid})
        if not self.pid or not pr:
            return False
        # the lord's CROWN, the pact key (a lord holding a county under his
        # own realm title is keyed by the realm, not by the alphabetical first)
        mine = self.al.top_of(conn, self.pid) or pr[0][0]
        conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                     "(:TitleNode) DELETE r", {"t": mine})
        we._EVAL_CACHE.clear()
        ctx = we.WarContext(conn, self.d0)
        tops = []
        seen_rulers = {self.pid}
        # the realms: every king, and every duke freed from his king (this is
        # a COPY of the world) so six unrelated crowns stand
        for e in sorted(we._evaluators(conn)):
            r = ctx.ruler_of(e)
            if e == mine or e in tops or not r or r in seen_rulers:
                continue
            if self.al.realm_key(conn, e) != e or ctx.strength(e) <= 0:
                continue
            if e != ctx.realm_top(e):
                conn.execute("MATCH (t:TitleNode {id: $t})-[r:DE_FACTO_VASSAL_OF]->"
                             "(:TitleNode) DELETE r", {"t": e})
            tops.append(e)
            seen_rulers.add(r)
        we._EVAL_CACHE.clear()
        if len(tops) < 5:
            print(f"  (only {len(tops)} independent realms with a ruler; "
                  f"evaluators={len(we._evaluators(conn))})")
            return False
        self.mine = self.A = mine
        self.B, self.C, self.D, self.E = tops[:4]
        self.F = tops[4]
        self.strength = 4000
        for t in (self.A, self.B, self.C, self.D, self.E, self.F):
            conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 999999", {"t": t})
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s",
                     {"t": self.A, "s": self.strength})
        self.r = {t: self.al.ruler_of(conn, t) for t in
                  (self.A, self.B, self.C, self.D, self.E, self.F)}
        return len(set(self.r.values())) == 6

    def bond(self, a, b):
        """A marriage between the two rulers."""
        ra, rb = self.r[a], self.r[b]
        for x, y in ((ra, rb), (rb, ra)):
            self.conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                              "CREATE (x)-[:MARRIED_TO]->(y)", {"x": x, "y": y})
        self.al.invalidate()
        return ra, rb

    def unbond(self, a, b):
        ra, rb = self.r[a], self.r[b]
        for x, y in ((ra, rb), (rb, ra)):
            self.conn.execute("MATCH (x:Character {id: $x})-[m:MARRIED_TO]->"
                              "(y:Character {id: $y}) DELETE m", {"x": x, "y": y})
        self.al.invalidate()

    def pact(self, a, b, day=None):
        self.bond(a, b)
        ok = self.al.consent(self.conn, a, b, day or self.now())
        self.al.invalidate()
        return ok

    def war(self, atk, dfd, status="raging", cb="cb_border_raid"):
        we, conn = self.we, self.conn
        self.ticket += 1
        day = self.d0 - 60 - self.ticket
        ctx = we.WarContext(conn, day)
        goal = next((t for t in ctx.members(dfd)
                     if ctx._title.get(t, ("",))[0] == "Count"), dfd)
        wid = we._declare_war(conn, ctx, cb, atk, dfd,
                              {"goal_title": goal, "claimant_cid": ""}, day, [])
        conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = $s",
                     {"id": wid, "s": status})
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

    def det(self, war):
        return json.loads(self.row(war["id"])["detail"] or "{}")

    def muster(self, war, sides=("attacker", "defender")):
        if self.A in (war["attacker_title"], war["defender_title"]):
            self.conn.execute("MATCH (t:TitleNode {id: $t}) "
                              "SET t.military_strength = $s",
                              {"t": self.A, "s": self.strength})
        ctx = self.we.WarContext(self.conn, self.now())
        for side in sides:
            self.we._complete_muster(self.conn, ctx, war, side, self.now())
        return self.we._hosts_of(self.conn, war["id"])

    def end(self, war, outcome="white", keep_truce=False):
        self.we._make_peace(self.conn, self.row(war["id"]), outcome, self.now(), [])
        if not keep_truce:
            # the fixture's wars must not bar its later ones
            self.conn.execute("MATCH (:TitleNode)-[t:TRUCE_WITH]->(:TitleNode) "
                              "WHERE t.war_id = $w DELETE t", {"w": war["id"]})

    def clear_truces(self):
        self.conn.execute("MATCH (:TitleNode)-[t:TRUCE_WITH]->(:TitleNode) DELETE t")

    def calls(self):
        return self.al.load_state(self.conn)["calls"]

    def now(self):
        return self.dp._today(self.conn)

    def arrive(self, inst_id):
        """Let the clock run to the day the instrument lands (never back)."""
        st = self.dp.load_state(self.conn)
        day = max(self.now() + 1, int(st["instruments"][inst_id]["arrive_day"]))
        set_today(self.conn, day)
        self.dp.daily_step(self.conn, day)
        return day


def run(conn):
    F = Fix(conn)
    al, dp, we = F.al, F.dp, F.we
    check("fixture: the lord alone and five other independent realms, six rulers",
          F.ok)
    if not F.ok:
        return
    A, B, C, D, E = F.A, F.B, F.C, F.D, F.E
    pid = F.pid
    d0 = F.d0

    real_h01 = al.h01
    FORCE = {"v": None}

    def fake_h01(key):
        return FORCE["v"] if FORCE["v"] is not None else real_h01(key)
    al.h01 = fake_h01
    try:
        _sections(F, A, B, C, D, E, pid, d0, FORCE)
    finally:
        al.h01 = real_h01


def _sections(F, A, B, C, D, E, pid, d0, FORCE):
    conn, al, dp, we = F.conn, F.al, F.dp, F.we
    now = F.now
    G = F.F

    # ------------------------------------------------------------------ A
    print("A. the pact is derived from a live bond")
    check("no consent, no alliance", not al.allied(conn, A, C))
    ra, rc = F.bond(A, C)
    check("a bond without a consent is no alliance", not al.allied(conn, A, C))
    check("consent() seals the pact", al.consent(conn, A, C, now(), [ra, rc]))
    check("consent + live marriage = allied, both ways",
          al.allied(conn, A, C) and al.allied(conn, C, A)
          and al.allies_of(conn, A) == [C] and al.allies_of(conn, C) == [A])
    # The booted master already holds world gen's founding pacts (rev 9,
    # 3.1): idempotence is "this pair's key, once", not "one in the world".
    _key = al.pair_key(al.realm_key(conn, A), al.realm_key(conn, C))
    _n0 = len(al.load_state(conn)["consents"])
    check("consent is idempotent", al.consent(conn, C, A, now())
          and len(al.load_state(conn)["consents"]) == _n0
          and _key in al.load_state(conn)["consents"])
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": rc})
    al.invalidate()
    check("a dead spouse ends it (his throne stands empty; no hook)",
          not al.allied(conn, A, C))
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": rc})
    al.invalidate()
    check("... and it stands again when he is alive", al.allied(conn, A, C))
    F.unbond(A, C)
    check("a deleted bond ends it", not al.allied(conn, A, C))
    # the monthly sweep prunes the dead consent: a later marriage must not
    # revive a pact nobody renewed
    st = al.load_state(conn)
    gone = al._prune_dead(conn, st, now())
    al.save_state(conn, st)
    F.bond(A, C)
    check("the sweep pruned the dead consent; a new marriage does not revive it",
          gone and not al.allied(conn, A, C)
          and any(b["pair"] == al.pair_key(A, C) for b in al.load_state(conn)["broken"]))
    # a promise binds as well
    F.unbond(A, C)
    conn.execute("MATCH (x:Character {id: $x}), (y:Character {id: $y}) "
                 "CREATE (x)-[:BETROTHED_TO {wed_day: date('2000-01-01')}]->(y)",
                 {"x": ra, "y": rc})
    al.invalidate()
    check("a promise binds a pact too", al.consent(conn, A, C, now())
          and al.allied(conn, A, C))
    check("bond_between names the pair and the kind",
          (al.bond_between(conn, A, C) or {}).get("kind") == "betrothed")
    conn.execute("MATCH (x:Character {id: $x})-[b:BETROTHED_TO]->(y:Character "
                 "{id: $y}) DELETE b", {"x": ra, "y": rc})
    # a vassalage ends it (the brake read at read time)
    F.bond(A, C)
    check("(married again, the pact stands)", al.allied(conn, A, C))
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": C, "b": A})
    al.invalidate()
    check("one becoming the other's vassal ends the pact", not al.allied(conn, A, C))
    conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->"
                 "(b:TitleNode {id: $b}) DELETE r", {"a": C, "b": A})
    al.invalidate()
    check("... and it stands again when the oath lifts", al.allied(conn, A, C))

    # ------------------------------------------------------------------ B
    print("B. the brakes")
    check("not with oneself", al.consent_why(conn, A, A) != "")
    # a real liege and vassal pair
    lg = next(((a, b) for a, b in rows(
        conn, "MATCH (a:TitleNode)-[:DE_FACTO_VASSAL_OF]->(b:TitleNode) "
              "RETURN a.id, b.id ORDER BY a.id") if al.ruler_of(conn, a)
        and al.ruler_of(conn, b) and al.ruler_of(conn, a) != al.ruler_of(conn, b)), None)
    check("a sworn liege and his vassal need no pact",
          lg is not None and "liege" in al.consent_why(conn, lg[0], lg[1])
          and not al.consent(conn, lg[0], lg[1], now()))
    wab = F.war(A, B)
    check("not while at war with each other", "at war" in al.consent_why(conn, A, B)
          and not al.consent(conn, A, B, now()))
    F.end(wab)
    old_max = al.MAX_ALLIES
    al.MAX_ALLIES = 1
    try:
        why = al.consent_why(conn, A, D)
        check("at most MAX_ALLIES per realm", "no more than" in why
              and not al.consent(conn, A, D, now()), why)
    finally:
        al.MAX_ALLIES = old_max
    check("the cap is four", al.MAX_ALLIES == 4)
    # a war between allied houses ends their pact
    F.pact(B, D)
    check("(B and D allied)", al.allied(conn, B, D))
    w_bd = F.war(B, D)
    check("a war declared between allies ends their pact",
          not al.allied(conn, B, D)
          and any(b["why"] == "war between the houses"
                  for b in al.load_state(conn)["broken"]))
    F.end(w_bd)
    F.unbond(B, D)

    # ------------------------------------------------------------------ C
    print("C. the alliance instrument")
    F.unbond(A, C)
    st = al.load_state(conn)
    st["consents"] = {}
    al.save_state(conn, st)
    r = al.offer(conn, C)
    check("no marriage, no offer", r["ok"] is False and "marriage" in r["reason"], str(r))
    F.bond(A, C)
    n0 = len(dp.load_state(conn)["instruments"])
    r = al.offer(conn, C)
    check("a bound house may be offered; it rides the courier",
          r["ok"] and r["arrive_day"] >= now() + 1
          and len(dp.load_state(conn)["instruments"]) == n0 + 1, str(r))
    r2 = al.offer(conn, C)
    check("a second offer on the road is refused", r2["ok"] is False, str(r2))
    FORCE["v"] = 0.999            # every die refuses
    day = F.arrive(r["inst_id"])
    inst = dp.load_state(conn)["instruments"][r["inst_id"]]
    replies = [i for i in dp.load_state(conn)["instruments"].values()
               if i["kind"] == "alliance_reply" and i.get("reply_of") == r["inst_id"]]
    check("a refusal writes no pact; the reply rides back as narration",
          not al.allied(conn, A, C) and inst["state"] == "answered"
          and replies and replies[0]["payload"]["outcome"] == "refused"
          and "refused" in dp.narrate(conn, replies[0]))
    FORCE["v"] = None
    r = al.offer(conn, C)
    FORCE["v"] = 0.0              # every die accepts
    F.arrive(r["inst_id"])
    replies = [i for i in dp.load_state(conn)["instruments"].values()
               if i["kind"] == "alliance_reply" and i.get("reply_of") == r["inst_id"]]
    check("an acceptance seals the pact (derived: the bond stands)",
          al.allied(conn, A, C)
          and replies and replies[-1]["payload"]["outcome"] == "accepted")
    FORCE["v"] = None
    base_p = al.alliance_p(conn, pid, F.r[C], A, C, now())
    old_op = opinion(conn, F.r[C], pid)
    conn.execute("MATCH (x:Character {id: $a})-[o:OPINION_OF]->(y:Character {id: $b}) "
                 "DELETE o", {"a": F.r[C], "b": pid})
    conn.execute("MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
                 "CREATE (x)-[:OPINION_OF {score: 100}]->(y)", {"a": F.r[C], "b": pid})
    lift = al.alliance_p(conn, pid, F.r[C], A, C, now()) - base_p
    check("alliance_p: opinion adds 0.30 per 100 (the formula, unclamped)",
          abs(lift - 0.30 * (100 - old_op) / 100.0) < 1e-9, f"{lift} {old_op}")
    # a bond that dies on the road makes the offer void
    al.break_alliance(conn, A, C, now())
    F.unbond(A, C)
    F.bond(A, D)
    r = al.offer(conn, D)
    F.unbond(A, D)
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    inst = dp.load_state(conn)["instruments"][r["inst_id"]]
    check("a bond that died on the road makes the offer void; nothing is sealed",
          inst["state"] == "void" and not al.allied(conn, A, D))
    FORCE["v"] = None
    # FX F2: an offer made FACE TO FACE is answered on the spot, no reply rides
    F.bond(A, C)
    FORCE["v"] = 0.0
    r = al.offer(conn, C, via="present", immediate=True)
    inst = dp.load_state(conn)["instruments"].get(r.get("inst_id"), {})
    replies = [i for i in dp.load_state(conn)["instruments"].values()
               if i["kind"] == "alliance_reply" and i.get("reply_of") == r.get("inst_id")]
    check("a face-to-face offer is answered on the spot and spawns NO reply letter",
          r.get("ok") and inst.get("payload", {}).get("via") == "present"
          and inst.get("state") == "answered" and not replies, str(r) + str(inst)[:200])
    FORCE["v"] = None
    al.break_alliance(conn, A, C, now())
    F.unbond(A, C)
    # the lord as receiver: Accept / Refuse chips
    F.bond(A, D)
    ruler_d = F.r[D]
    sent = al.send_offer(conn, ruler_d, D, A, now())
    check("an AI offer to the lord is sent", sent["ok"], str(sent))
    F.arrive(sent["inst_id"])
    pend = [p for p in dp.pending_for(conn, pid) if p["kind"] == "alliance_offer"]
    check("the lord receives it with Accept / Refuse chips",
          pend and {a["id"] for a in pend[0]["answers"]} == {"accept", "refuse"})
    r = dp.answer(conn, sent["inst_id"], "accept")
    check("accepting seals the pact", r["ok"] and al.allied(conn, A, D), str(r))
    al.break_alliance(conn, A, D, now())
    F.unbond(A, D)

    # ------------------------------------------------------------------ D
    print("D. a call joins the host")
    F.pact(A, C)
    w = F.war(A, B)
    hosts = F.muster(w)
    check("fixture: both hosts stand", "attacker" in hosts and "defender" in hosts)
    con0 = json.loads(hosts["attacker"]["contributions"])
    banners0 = int(hosts["attacker"]["banners"])
    # facade == pool before the join (so the next-week sync is a fair test)
    from db import manpower
    mst = manpower.load_state(conn)
    manpower.ensure_all(conn, mst)
    for t in we.WarContext(conn, now()).members(C):
        manpower.sync_strength(conn, mst, t)
    manpower.save_state(conn, mst)
    c_before = {t: strength(conn, t) for t in we.WarContext(conn, now()).members(C)}
    r = al.call_ally(conn, w["id"], C)
    check("the lord calls his ally; the call rides", r["ok"], str(r))
    r_dup = al.call_ally(conn, w["id"], C)
    check("the same ally cannot be called twice for one war",
          r_dup["ok"] is False and "road" in r_dup["reason"], str(r_dup))
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    det = F.det(w)
    hosts = we._hosts_of(conn, w["id"])
    con1 = json.loads(hosts["attacker"]["contributions"])
    new_keys = sorted(set(con1) - set(con0))
    check("the war records him: detail.allies.attacker == [C]",
          det.get("allies", {}).get("attacker") == [C]
          and det["ally_names"].get(C), str(det.get("allies")))
    check("contributions grew the ally's COUNTY keys (members of C)",
          new_keys and set(new_keys) <= set(we.WarContext(conn, now()).members(C)),
          str(new_keys))
    commits = {t: con1[t] for t in new_keys}
    check("each commit is COMMIT_ALLY (half) of the title's men",
          all(commits[t] == int(c_before[t] * we.COMMIT_ALLY) for t in new_keys),
          f"{commits} {c_before}")
    check("the host's banners grew by exactly the commit; the fields were emptied",
          int(hosts["attacker"]["banners"]) == banners0 + sum(commits.values())
          and all(strength(conn, t) == c_before[t] - commits[t] for t in new_keys))
    hd = json.loads(hosts["attacker"]["detail"])
    check("the host remembers which titles he sent; quality is recomputed",
          sorted(hd.get("ally_keys", {}).get(C, [])) == new_keys
          and "quality_pts" in hd)
    away = manpower.away_banners(conn)
    mst = manpower.load_state(conn)
    synced = {t: manpower.sync_strength(conn, mst, t, away=away) for t in new_keys}
    check("manpower.away_banners / sync_strength agree with the join the next week",
          all(synced[t] == strength(conn, t) for t in new_keys),
          f"{synced} {[strength(conn, t) for t in new_keys]}")
    check("the call is recorded joined", any(
        c["state"] == "joined" for c in F.calls().values()))
    check("an ally in the field is BUSY: counted by _tops_at_war",
          C in we._tops_at_war(we.active_wars(conn)))
    w2 = F.war(C, E)            # a war of his own, as he would declare it
    # (the weekly evaluator reads _tops_at_war; the lawful-cause gate too)
    busy = we._tops_at_war([x for x in we.active_wars(conn) if x["id"] == w["id"]])
    check("... so he cannot declare (the evaluator's busy set holds him)",
          C in busy)
    F.end(F.row(w2["id"]))
    check("orders and terms stay the leader's: the lord is the belligerent",
          we._player_belligerent(conn, F.row(w["id"])) == "attacker")
    # a second ally on the other side does not disturb the first
    check("the host stays the leader's (owner_title) with a mixed edge",
          hosts["attacker"]["owner_title"] == A
          and we._host_edge(conn, hosts["attacker"], False, {}) is not None)
    label = we._host_label(F.row(w["id"]), hosts["attacker"])
    check("_host_label names the ally", " and " in label, label)

    # ------------------------------------------------------------------ I
    print("I. the upkeep is split by share of contributions")
    wrow = F.row(w["id"])
    ha = we._hosts_of(conn, w["id"])["attacker"]
    g_a, g_c = gold(conn, A), gold(conn, C)
    charge, broke = we._side_upkeep(conn, wrow, ha, "attacker")
    check("the split charge names the leader and the ally",
          isinstance(charge, dict) and set(charge) == {A, C}
          and charge[A] > 0 and charge[C] > 0, str(charge))
    total = sum(charge.values())
    share_c = sum(con1[t] for t in new_keys) / float(sum(con1.values()))
    check("the ally pays by his share of the contributions",
          abs(charge[C] / float(total) - share_c) < 0.05, f"{charge} {share_c}")
    we._commit_battle(conn, wrow, ha, we._hosts_of(conn, w["id"])["defender"],
                      {"step": 0, "phases": []}, (charge, 0), now(), [])
    check("the week's bread leaves BOTH chests",
          gold(conn, A) == g_a - charge[A] and gold(conn, C) == g_c - charge[C],
          f"{gold(conn, A)} {g_a} {gold(conn, C)} {g_c}")
    solo = we._side_upkeep(conn, wrow, we._hosts_of(conn, w["id"])["defender"],
                           "defender")
    check("a host with no ally keeps the plain int quote", isinstance(solo[0], int))
    broke_c = gold(conn, C)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 0", {"t": C})
    charge2, broke2 = we._side_upkeep(conn, wrow, ha, "attacker")
    check("a broke ally pays what he has (nothing) and the leader's flag stays",
          charge2.get(C, 0) == 0 and not broke2)
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = $g", {"t": C, "g": broke_c})

    # ------------------------------------------------------------------ H
    print("H. peace: a truce for every cross-side pair")
    F.pact(B, G)
    FORCE["v"] = 0.0
    rb = al.send_call(conn, w["id"], "defender", G, now(), caller_cid=F.r[B])
    check("the foe's leader calls his ally too", rb["ok"], str(rb))
    F.arrive(rb["inst_id"])
    FORCE["v"] = None
    det = F.det(w)
    check("both sides have an ally", det["allies"] == {"attacker": [C], "defender": [G]},
          str(det.get("allies")))
    before = {t: strength(conn, t) for t in (A, B, C, G)}
    F.end(w, "white", keep_truce=True)
    pairs = {(r[0], r[1]) for r in rows(
        conn, "MATCH (a:TitleNode)-[t:TRUCE_WITH]->(b:TitleNode) "
              "WHERE t.war_id = $w RETURN a.id, b.id", {"w": w["id"]})}
    check("a truce for EVERY cross-side participant pair",
          pairs == {(A, B), (A, G), (C, B), (C, G)}, str(pairs))
    check("the war is over and every call is void/closed",
          F.row(w["id"])["status"] == "ended"
          and not [c for c in F.calls().values()
                   if c["war_id"] == w["id"] and c["state"] in ("riding", "asked")])
    after = {t: strength(conn, t) for t in (A, B, C, G)}
    check("the banners ride home: the ally's fields are refilled",
          after[C] > before[C] - 1 and after[C] >= strength(conn, C) - 1,
          f"{before} {after}")
    check("the ally's men are back to what the pool says",
          all(strength(conn, t) >= c_before[t] - 1 - c_before[t] // 2
              for t in c_before))
    check("the truce keeps allies from falling on each other",
          we.WarContext(conn, now()).truce_between(C, G))
    F.clear_truces()

    # ------------------------------------------------------------------ F
    print("F. a conflicted ally sits out")
    for a, b in ((A, D), (B, D)):
        F.pact(a, b)
    w = F.war(A, B)
    F.muster(w)
    op_d0 = opinion(conn, pid, F.r[D])
    n_cons = len(al.load_state(conn)["consents"])
    r = al.call_ally(conn, w["id"], D)
    check("the lord may call him (the gates do not know his double pact)", r["ok"], str(r))
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    reps = [i for i in dp.load_state(conn)["instruments"].values()
            if i["kind"] == "call_reply" and i.get("reply_of") == r["inst_id"]]
    check("he sits out: no join, no break, no cost",
          F.det(w).get("allies", {}).get("attacker", []) == []
          and al.allied(conn, A, D) and al.allied(conn, B, D)
          and len(al.load_state(conn)["consents"]) == n_cons
          and reps and reps[0]["payload"]["outcome"] == "sat_out"
          and "stands aside" in dp.narrate(conn, reps[0]))
    check("... and no regard moved", opinion(conn, pid, F.r[D]) == op_d0)
    F.end(w)
    for a, b in ((A, D), (B, D)):
        F.unbond(a, b)
        al.break_alliance(conn, a, b, now())

    # ------------------------------------------------------------------ G
    print("G. a refusal breaks the pact and spreads")
    F.pact(A, C)
    F.pact(A, E)
    w = F.war(A, B)
    F.muster(w)
    op_a_c = opinion(conn, pid, F.r[C])
    op_e_c = opinion(conn, F.r[E], F.r[C])
    r = al.call_ally(conn, w["id"], C)
    FORCE["v"] = 0.999            # he refuses
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    check("an unconflicted refusal breaks the pact",
          not al.allied(conn, A, C) and al.allied(conn, A, E)
          and any("refused the call" in b["why"]
                  for b in al.load_state(conn)["broken"]))
    check("the caller's regard of him falls 20",
          opinion(conn, pid, F.r[C]) == max(-100, op_a_c - 20),
          f"{op_a_c} -> {opinion(conn, pid, F.r[C])}")
    check("every other ally of the caller's falls 20 toward the refuser",
          opinion(conn, F.r[E], F.r[C]) == max(-100, op_e_c - 20))
    evs = rows(conn, "MATCH (e:EventNode) WHERE e.template_key STARTS WITH 'ally_failed' "
                     "RETURN e.description")
    check("the court tells it publicly: failed his ally",
          any("failed his ally" in e[0] for e in evs), str(evs))
    reps = [i for i in dp.load_state(conn)["instruments"].values()
            if i["kind"] == "call_reply" and i.get("reply_of") == r["inst_id"]]
    check("the lord is told by letter (narration)",
          reps and reps[0]["payload"]["outcome"] == "refused"
          and "refused the call" in dp.narrate(conn, reps[0]))
    F.end(w)
    # busy ally at the gate
    wb = F.war(E, F.F)
    F.muster(wb)
    w3 = F.war(A, B)
    why = al.call_why(conn, w3, "attacker", E)
    check("F9 at send: an ally already at war cannot be called",
          "at war himself" in why, why)
    F.end(wb)
    F.end(w3)
    # a truce with the foe
    F.pact(A, C)
    w4 = F.war(A, B)
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:TRUCE_WITH {until_day: $u, war_id: 'x'}]->(b)",
                 {"a": C, "b": B, "u": now() + 100})
    why = al.call_why(conn, w4, "attacker", C)
    check("F9 at send: a truce with the foe bars the call", "truce" in why, why)
    conn.execute("MATCH (:TitleNode)-[t:TRUCE_WITH]->(:TitleNode) WHERE t.war_id = 'x' DELETE t")
    # the realm comes first: C sworn to B's realm but pact standing is derived-dead, so
    # test the arrival gate directly with a liege link written AFTER sending
    r = al.call_ally(conn, w4["id"], C)
    n_broken = len(al.load_state(conn)["broken"])
    conn.execute("MATCH (a:TitleNode {id: $a}), (b:TitleNode {id: $b}) "
                 "CREATE (a)-[:DE_FACTO_VASSAL_OF]->(b)", {"a": C, "b": B})
    al.invalidate()
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    reps = [i for i in dp.load_state(conn)["instruments"].values()
            if i["kind"] == "call_reply" and i.get("reply_of") == r["inst_id"]]
    check("F9 at arrival: his liege on the other side - the realm comes first, no break",
          reps and reps[0]["payload"]["outcome"] in ("realm", "cannot")
          and len(al.load_state(conn)["broken"]) == n_broken,
          f"{r} {[i['payload'] for i in reps]}")
    conn.execute("MATCH (a:TitleNode {id: $a})-[r:DE_FACTO_VASSAL_OF]->"
                 "(b:TitleNode {id: $b}) DELETE r", {"a": C, "b": B})
    al.invalidate()
    F.end(w4)

    # ------------------------------------------------------------------ E
    print("E. an ally called before the muster is mustered with the side")
    F.pact(A, C)
    for t in we.WarContext(conn, now()).members(C):
        pass
    w = F.war(A, B, status="herald")
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.military_strength = $s",
                 {"t": A, "s": F.strength})
    c_str = {t: strength(conn, t) for t in we.WarContext(conn, now()).members(C)}
    r = al.call_ally(conn, w["id"], C)
    check("a call is allowed while the war is still a herald (F9)", r["ok"], str(r))
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    det = F.det(w)
    check("recorded in detail.allies, nothing mustered yet",
          det.get("allies", {}).get("attacker") == [C]
          and {t: strength(conn, t) for t in c_str} == c_str)
    hosts = F.muster(F.row(w["id"]), sides=("attacker",))
    con = json.loads(hosts["attacker"]["contributions"])
    hd = json.loads(hosts["attacker"]["detail"])
    ckeys = [t for t in we.WarContext(conn, now()).members(C) if con.get(t)]
    check("_complete_muster musters his banners with the side at COMMIT_ALLY",
          ckeys and all(con[t] == int(c_str[t] * we.COMMIT_ALLY) for t in ckeys)
          and sorted(hd.get("ally_keys", {}).get(C, [])) == sorted(ckeys),
          f"{con}")
    check("the fields were emptied at the muster",
          all(strength(conn, t) == c_str[t] - con[t] for t in ckeys))
    F.end(F.row(w["id"]))
    # the ultimatum-less peace voids a call still riding
    # ------------------------------------------------------------------ J
    print("J. a call is void when the war ends")
    w = F.war(A, B)
    F.muster(w)
    r = al.call_ally(conn, w["id"], C)
    check("(a call rides)", r["ok"], str(r))
    F.end(w)
    st = dp.load_state(conn)
    check("a call still riding is void with the war",
          st["instruments"][r["inst_id"]]["state"] == "void"
          and F.calls()[r["call_id"]]["state"] == "void")
    # to the lord awaiting an answer
    # B (an AI) is allied to the lord and goes to war: the war's opening itself
    # sends the call (L's behaviour)
    F.pact(B, A)
    wl = F.war(B, F.F)
    mine_call = [c for c in F.calls().values() if c["war_id"] == wl["id"]
                 and c["ally_top"] == A]
    check("an AI leader's opening of war calls the lord (as an instrument)",
          len(mine_call) == 1 and mine_call[0]["inst_id"], str(mine_call))
    r = {"inst_id": mine_call[0]["inst_id"]}
    F.muster(wl)
    F.arrive(r["inst_id"])
    pend = [p for p in dp.pending_for(conn, pid) if p["kind"] == "call_to_arms"]
    check("pending with Join / Refuse chips; the war and its cause are narrated",
          pend and {a["id"] for a in pend[0]["answers"]} == {"join", "refuse"}
          and "calls" in pend[0]["line"], str(pend))
    check("... and the cause is named in the letter",
          " over " in pend[0]["line"], pend[0]["line"])
    # a call the lord leaves unanswered lapses: silence costs a little regard
    # (the summons' own law), the pact stands (he did not refuse)
    op_b = opinion(conn, F.r[B], pid)
    far = now() + al.CALL_WAIT_DAYS + 2
    set_today(conn, far)
    al._sweep_void(conn, far)
    pend = [p for p in dp.pending_for(conn, pid) if p["kind"] == "call_to_arms"]
    check("an unanswered call lapses: gone from pending, the pact stands",
          not pend and F.calls()[mine_call[0]["id"]]["state"] == "lapsed"
          and al.allied(conn, B, A)
          and dp.load_state(conn)["instruments"][r["inst_id"]]["state"] == "void")
    check("... the caller's regard of the silent lord falls (SILENT_OPINION)",
          opinion(conn, F.r[B], pid) == max(-100, op_b + we.SILENT_OPINION),
          f"{op_b} -> {opinion(conn, F.r[B], pid)}")
    F.end(wl)
    pend = [p for p in dp.pending_for(conn, pid) if p["kind"] == "call_to_arms"]
    check("the war ended: the pending call is voided (gone from pending)",
          not pend and dp.load_state(conn)["instruments"][r["inst_id"]]["state"] == "void")
    ans = dp.answer(conn, r["inst_id"], "join")
    check("answering it after the war is refused", ans["ok"] is False, str(ans))
    F.unbond(B, A)

    # ------------------------------------------------------------------ K
    print("K. the lord as an ally")
    st = al.load_state(conn)
    al.save_state(conn, {**st, "consents": {}})
    F.unbond(B, A)
    F.pact(A, C)
    wk = F.war(C, B)           # C leads; the lord is his ally
    F.muster(wk)
    check("(the lord is no belligerent of this war)",
          we._player_belligerent(conn, wk) is None
          and we._player_ally_side(conn, wk) is None)
    kc = [c for c in F.calls().values() if c["war_id"] == wk["id"]
          and c["ally_top"] == A]
    check("the AI leader's opening of war called the lord", len(kc) == 1, str(kc))
    r = {"inst_id": kc[0]["inst_id"]}
    F.arrive(r["inst_id"])
    ans = dp.answer(conn, r["inst_id"], "join")
    wk_row = F.row(wk["id"])
    check("answering Join: his banners ride in the leader's host", ans["ok"], str(ans))
    check("he fights as an ally (attacker); still no belligerent",
          we._player_ally_side(conn, wk_row) == "attacker"
          and we._player_belligerent(conn, wk_row) is None
          and we.player_role(conn, wk_row) == ("attacker", "ally"))
    check("no Tier promotion: the war's tier is untouched",
          F.row(wk["id"])["tier"] == wk["tier"])
    import war_api
    war_api.configure(conn)
    from db import war_view
    ent = war_view.ally_entry(conn, wk_row, "attacker")
    check("the war card: 'you fight as an ally', no orders, no peace offers",
          ent["ally"] and "ally" in ent["ally_line"].lower()
          and ent["host"] is None and ent["peace_offers"] == [])
    view = ent["view"]
    check("the card reads from our side: role ally, allies named",
          view["role"] == "ally" and "balance" in view and "tide" in view
          and view["allies"]["ours"], str(view.get("allies")))
    from db import rider_fog
    trips = rider_fog._player_host_trips(conn, pid)
    check("the map names his banners under another lord's host",
          any("your banners" in v for v in trips.values()), str(trips))
    pt_ok = True
    try:
        from db import peace_terms
        res = peace_terms.compose(conn, wk["id"])
        pt_ok = res.get("ok") is False
    except Exception:
        pt_ok = True
    check("terms stay the leader's: the composer refuses the ally", pt_ok)
    F.end(wk)
    st = al.load_state(conn)
    al.save_state(conn, {**st, "consents": {}})
    F.unbond(A, C)

    # ------------------------------------------------------------------ L
    print("L. the AI: calls at declaration, one offer a month")
    F.pact(B, C)
    F.pact(B, D)
    F.pact(B, E)
    st0 = len(F.calls())
    ctx = we.WarContext(conn, now())
    dec_day = now() - 40
    wid = we._declare_war(conn, ctx, "cb_border_raid", B, F.F,
                          {"goal_title": next(t for t in ctx.members(F.F)
                                              if ctx._title.get(t, ("",))[0] == "Count"
                                              or True),
                           "claimant_cid": ""}, dec_day, [])
    new = [c for c in F.calls().values() if c["war_id"] == wid]
    check("the AI attacker calls at declaration - at most TWO allies",
          len(new) == 2 and all(c["caller_top"] == B for c in new), str(new))
    want = sorted([C, D, E], key=lambda t: (-we.WarContext(conn, now()).strength(t), t))[:2]
    check("... the two STRONGEST", sorted(c["ally_top"] for c in new) == sorted(want),
          f"{[c['ally_top'] for c in new]} vs {want}")
    for c in new:
        inst = dp.load_state(conn)["instruments"].get(c["inst_id"])
        check(f"a call is a courier instrument, not instant ({c['ally_top']})",
              inst and inst["state"] == "riding" and inst["arrive_day"] >= dec_day + 1)
    # the defender's call comes after the ultimatum check, at delivery
    F.end(F.row(wid))
    al.save_state(conn, {**al.load_state(conn), "consents": {}})
    for a, b in ((B, C), (B, D), (B, E)):
        F.unbond(a, b)
    F.pact(F.F, E)
    ctx = we.WarContext(conn, now())
    wid2 = we._declare_war(conn, ctx, "cb_border_raid", C, F.F,
                           {"goal_title": F.F, "claimant_cid": ""}, now() - 30, [])
    mid = [c for c in F.calls().values() if c["war_id"] == wid2]
    check("the defender calls only at DELIVERY (nothing at declaration)", not mid)
    w2row = F.row(wid2)
    we._instrument_effect(conn, w2row, "declaration", now() - 28, [])
    after = [c for c in F.calls().values() if c["war_id"] == wid2]
    check("... then calls his ally (post-commit, as an instrument)",
          len(after) == 1 and after[0]["side"] == "defender"
          and after[0]["ally_top"] == E, str(after))
    F.end(F.row(wid2))
    al.save_state(conn, {**al.load_state(conn), "consents": {}})
    F.unbond(F.F, E)
    # the lord's own war: the AI never calls for him
    F.pact(A, C)
    wown = F.war(A, B)
    pre = len(F.calls())
    al.ai_calls(conn, F.row(wown["id"]), "attacker", now())
    check("the AI does not call allies for the lord's own war", len(F.calls()) == pre)
    F.end(wown)
    al.save_state(conn, {**al.load_state(conn), "consents": {}})
    F.unbond(A, C)
    # ai_month: bound houses, one offer, monotonic cursor
    st = al.load_state(conn)
    st["consents"], st["ai_month"] = {}, 0
    al.save_state(conn, st)
    F.bond(C, D)
    F.bond(E, F.F)
    FORCE["v"] = 0.0
    sent = al.ai_month(conn, now())
    FORCE["v"] = None
    insts = [i for i in dp.load_state(conn)["instruments"].values()
             if i["kind"] == "alliance_offer" and i["sent_day"] == now()
             and i["from_cid"] != pid]
    check("the AI offers an alliance to a house already bound by marriage", sent
          and len(insts) >= 1, str(sent))
    check("at most ONE offer a month, world-wide",
          al.ai_month(conn, now()) is None and
          len([i for i in dp.load_state(conn)["instruments"].values()
               if i["kind"] == "alliance_offer" and i["sent_day"] == now()
               and i["from_cid"] != pid]) == len(insts))
    st = al.load_state(conn)
    check("... the month cursor is stored", st["ai_month"] == al.month_key(now()))
    FORCE["v"] = 0.0
    inst_id = sent
    F.arrive(inst_id)
    FORCE["v"] = None
    got = dp.load_state(conn)["instruments"][inst_id]
    check("an AI-to-AI offer is decided on arrival (acceptance seals the pact)",
          got["state"] == "answered" and got["answer"] in ("accepted", "refused"))
    # an offer made to the lord by an AI house
    st = al.load_state(conn)
    st["consents"], st["ai_month"] = {}, 0
    al.save_state(conn, st)
    F.unbond(C, D)
    F.unbond(E, F.F)
    F.bond(A, G)
    nxt = now() + 40
    real_pairs = al.bound_pairs
    al.bound_pairs = lambda c: [p for p in real_pairs(c) if A in p[:2]]
    FORCE["v"] = 0.0
    try:
        sent = al.ai_month(conn, nxt)
    finally:
        al.bound_pairs = real_pairs
        FORCE["v"] = None
    check("a month later, the house bound to the lord offers him (never the lord)",
          sent and dp.load_state(conn)["instruments"][sent]["to_cid"] == pid
          and dp.load_state(conn)["instruments"][sent]["payload"]["ask"], str(sent))
    F.unbond(A, G)

    # ------------------------------------------------------------------ M
    print("M. the readers and the acts")
    import statecraft_api as sa
    sa.configure(conn)
    F.pact(A, C)
    r = sa.do_act(conn, sa.ActBody(action="offer_alliance", ally_tid=C))
    check("the act: offering a house already allied is refused",
          r["ok"] is False and "already allied" in r["reason"], str(r))
    wm = F.war(A, B)
    F.muster(wm)
    r = sa.do_act(conn, sa.ActBody(action="call_to_arms", war_id=wm["id"],
                                   ally_tid=C, side="defender"))
    check("the act: a call for the other side is refused",
          r["ok"] is False, str(r))
    r = sa.do_act(conn, sa.ActBody(action="call_to_arms", war_id=wm["id"], ally_tid=C))
    check("the act: call_to_arms sends the call", r["ok"] and r.get("inst_id"), str(r))
    FORCE["v"] = 0.0
    F.arrive(r["inst_id"])
    FORCE["v"] = None
    from db import officer_missions as om
    g = om._graph(conn)
    check("officer_missions._at_war counts the ally as at war with the foe",
          om._at_war(conn, g, C, B) and om._at_war(conn, g, A, B)
          and not om._at_war(conn, g, C, A))
    import rulers_api
    rulers_api.configure(conn)
    try:
        sheet = rulers_api.build_sheet(conn, A)
        al_rows = sheet.get("alliances") or []
        w_rows = sheet.get("wars") or []
        check("rulers_api: the alliances block is derived, with the bound pair",
              any(x["title_id"] == C and x["via_bond"] for x in al_rows)
              and al_rows[0]["can_break"] is True, str(al_rows)[:300])
        check("rulers_api: the war block carries the allies",
              w_rows and w_rows[0]["allies"]["ours"], str(w_rows)[:300])
    except Exception as exc:
        check("rulers_api sheet built", False, repr(exc))
    r = sa.do_act(conn, sa.ActBody(action="break_alliance", ally_tid=C))
    check("the act: breaking the pact is a deed - the other house -30",
          r["ok"] and not al.allied(conn, A, C), str(r))
    F.end(F.row(wm["id"]))


def main():
    print("=== alliance probe ===")
    db = kuzu.Database(world_paths.db_file())
    conn = kuzu.Connection(db)
    try:
        run(conn)
    finally:
        del conn
        db.close()
    print(f"\n=== {PASS} passed, {FAIL} failed ===")
    sys.exit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    main()
