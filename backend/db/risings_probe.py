"""Risings probe (macro-economy M6; db/risings.py).

  A  pressure arithmetic in pure form: every term, the clamp, the 10% step, the
     rising odds and their clamp, the claim-kind order
  B  pressure in the world: a Count-only ruler with a bankrupt purse, unrest and
     corruption lands where the arithmetic says; a replayed month changes
     nothing; the record carries the history; the player's title gets none
  C  the claim from poverty: minted on the nearest ELIGIBLE soul in the line,
     'succession', ten years; at most once per ruler per five years; not minted
     when a contender already stands
  D  the contender filters (minor, dead, the Player, prisoner, gaoled, outlawed,
     a higher tier, outside the realm, a secret lover's child) and the order
  E  a rising that succeeds: EVERY title passes to one holder, heirs refreshed
     from the new holder, governors gone, the winner's claims gone, rivals both
     ways, the deposed man's council released, debt halved and joined to the
     winner's seat, pressure reset to 30, the log, the player's titles untouched
  F  a rising that fails: the claim crushed, unrest -10, the vassals' fear +10,
     nothing changes hands
  G  no rising at war; once a year
  H  the news: a deposed liege of the player is a LETTER (and a tiding)
  I  the real monthly pass runs the step and stamps it
  J  (last) a rolled-back transaction leaves the world as it was

Run:  backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe risings_probe
"""
import copy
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

if not os.environ.get("SOVEREIGN_WORLD_DIR") \
        and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


def add_months(d, k):
    m = d.month - 1 + k
    return datetime.date(d.year + m // 12, m % 12 + 1, 1)


def fresh_state():
    return {"unrest": {}, "renown": {}, "pressure": {}, "tidings": []}


def hot(state, tid, v=95.0, above=5):
    state.setdefault("pressure", {})[tid] = {"v": v, "m": "", "above": above,
                                             "u3": {}, "fam": [], "dread": 0.0}


# ---------------------------------------------------------------------------
# A. the arithmetic
# ---------------------------------------------------------------------------

def section_a():
    print("A. arithmetic (pure)")
    from db import risings as r
    check("a calm realm has no pressure", r.target_of(0, "solvent", 0, 0, None, 0, 0) == 0)
    check("unrest counts half", r.target_of(80, "solvent", 0, 0, None, 0, 0) == 40)
    check("bankrupt +20, indebted +10",
          r.target_of(0, "bankrupt", 0, 0, None, 0, 0) == 20
          and r.target_of(0, "indebted", 0, 0, None, 0, 0) == 10)
    check("corruption counts a quarter", r.target_of(0, "solvent", 60, 0, None, 0, 0) == 15)
    check("famine months +10 each, capped at 20",
          r.target_of(0, "solvent", 0, 1, None, 0, 0) == 10
          and r.target_of(0, "solvent", 0, 6, None, 0, 0) == 20)
    check("vassals' opinion under -20 adds 10, -20 itself does not, no vassals nothing",
          r.target_of(0, "solvent", 0, 0, -21, 0, 0) == 10
          and r.target_of(0, "solvent", 0, 0, -20, 0, 0) == 0
          and r.target_of(0, "solvent", 0, 0, None, 0, 0) == 0)
    check("renown takes half, dread a quarter",
          r.target_of(80, "solvent", 0, 0, None, 20, 0) == 30
          and r.target_of(80, "solvent", 0, 0, None, 0, 40) == 30)
    check("a loved realm cannot go below nothing; a ruined one stops at 100",
          r.target_of(0, "solvent", 0, 0, None, 100, 100) == 0
          and r.target_of(100, "bankrupt", 100, 6, -50, 0, 0) == 100)
    check("the step closes 10% of the gap", r.step_toward(0, 70) == 7.0
          and r.step_toward(70, 70) == 70.0 and r.step_toward(80, 0) == 72.0)
    check("rising odds at 60 with no dread = 0.15", abs(r.rise_p(60, 0) - 0.15) < 1e-9)
    check("odds climb with pressure and fall with dread",
          r.rise_p(80, 0) > r.rise_p(60, 0) and r.rise_p(80, 100) < r.rise_p(80, 0))
    check("odds clamp to 0.05 .. 0.6", r.rise_p(0, 100) == 0.05 and r.rise_p(100, 0) == 0.6)
    check("claims rank blood first, a bare de jure right last",
          r.claim_rank("succession") < r.claim_rank("fabricated") < r.claim_rank("de_jure")
          and r.claim_rank("") == 9)
    check("age_on counts birthdays",
          r.age_on(datetime.date(1040, 6, 1), datetime.date(1066, 5, 31)) == 25
          and r.age_on(datetime.date(1040, 6, 1), datetime.date(1066, 6, 1)) == 26
          and r.age_on(None, datetime.date(1066, 1, 1)) is None)
    st = {}
    for i in range(r.RISINGS_LOG_KEEP + 20):
        r.log_event(st, i, "pressure", n=i)
    check("the log is capped", len(st["risings_log"]) == r.RISINGS_LOG_KEEP
          and st["risings_log"][-1]["n"] == r.RISINGS_LOG_KEEP + 19)


# ---------------------------------------------------------------------------
# World helpers
# ---------------------------------------------------------------------------

class World:
    def __init__(self, conn):
        from db import death_engine as de
        from db import lieges, risings, war_engine
        self.conn, self.r, self.de, self.lieges, self.we = conn, risings, de, lieges, war_engine
        war_engine.configure(conn)
        cur = one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
        self.d0 = (cur.date() if hasattr(cur, "date") else cur).replace(day=1)
        self.pid = lieges.player_id(conn)
        self.k = 0

    def next_day(self):
        self.k += 1
        d = add_months(self.d0, self.k)
        return d, d.toordinal()

    def holdings(self):
        return self.r._holdings(self.conn)

    def npc_rulers(self):
        h = self.holdings()
        return {c: v for c, v in h.items() if not v["player"] and v["titles"]}, h

    def at_war_tops(self):
        return self.we._tops_at_war(self.we.active_wars(self.conn))

    def unlanded_adults(self, d, limit=40):
        h = self.holdings()
        out = []
        for cid, dob, in rows(self.conn,
                              "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                              "AND NOT 'Player' IN c.roles RETURN c.id, c.dob ORDER BY c.id"):
            a = self.r.age_on(dob, d)
            if cid in h or a is None or a < 18 or a > 55:
                continue
            out.append(cid)
            if len(out) >= limit:
                break
        return out

    def free_contender(self, d, d_ord, rtop, exclude=()):
        """An unlanded adult who passes every filter against ruler top `rtop`."""
        h = self.holdings()
        realm = self.lieges.realm_top_title(self.conn, rtop[0])
        pool = [c for c in self.unlanded_adults(d, 120) if c not in exclude]
        ok = self.r.eligible(self.conn, pool, rtop[0], rtop[1], d, d_ord, h, realm_top=realm)
        for c in pool:
            if c in ok:
                return c
        return None

    def clear_claims(self, tids):
        self.conn.execute("MATCH (:Character)-[cl:CLAIM_ON]->(t:TitleNode) "
                          "WHERE t.id IN $t DELETE cl", {"t": list(tids)})

    def give_claim(self, cid, tid, kind="succession", exp_days=3650, d_ord=0):
        self.conn.execute(
            "MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
            "CREATE (c)-[:CLAIM_ON {kind: $k, since_day: $s, expires_day: $e}]->(t)",
            {"c": cid, "t": tid, "k": kind, "s": d_ord, "e": d_ord + exp_days})

    def claims_on(self, tid):
        return rows(self.conn, "MATCH (c:Character)-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
                               "RETURN c.id, cl.kind, cl.since_day, cl.expires_day "
                               "ORDER BY c.id", {"t": tid})

    def holders_of(self, tid):
        return [r[0] for r in rows(self.conn,
                                   "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) "
                                   "RETURN c.id ORDER BY c.id", {"t": tid})]

    def player_titles(self):
        if not self.pid:
            return []
        return [r[0] for r in rows(self.conn,
                                   "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                                   "RETURN t.id ORDER BY t.id", {"c": self.pid})]

    def all_holds(self):
        return [tuple(r) for r in rows(
            self.conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "RETURN t.id, c.id ORDER BY t.id, c.id")]


def count_only_leaf_ruler(w):
    """A ruler who holds Count titles only and has no vassal, with a capital
    blob for every county and no war."""
    rulers, h = w.npc_rulers()
    liege_vals = set(w.lieges.lieges_of(w.conn).values())
    wars = w.at_war_tops()
    book = w.r._county_book(w.conn)
    for cid in sorted(rulers):
        ts = rulers[cid]["titles"]
        if cid in liege_vals or any(t[1] != "Count" for t in ts):
            continue
        if any(t[0] in wars for t in ts):
            continue
        if all(t[0] in book for t in ts):
            return cid, rulers[cid]
    return None, None


# ---------------------------------------------------------------------------
# B. pressure in the world
# ---------------------------------------------------------------------------

def section_b(w):
    from db import npc_debt
    conn, r = w.conn, w.r
    print("B. pressure in the world")
    cid, rh = count_only_leaf_ruler(w)
    check("a Count-only ruler without vassals exists to test on", cid is not None)
    if not cid:
        return None
    top = r.top_of(rh["titles"])
    tid = top[0]
    book = r._county_book(conn)
    cmax = 0
    for t in rh["titles"]:
        lid, blob = book[t[0]]
        blob = dict(blob)
        blob["corruption"] = 40
        conn.execute("MATCH (l:LocationNode {id: $i}) SET l.blob = $b",
                     {"i": lid, "b": json.dumps(blob)})
        cmax = max(cmax, 40)
    state = fresh_state()
    for t in rh["titles"]:
        state["unrest"][t[0]] = 80
    rec0 = npc_debt._new_rec()
    rec0.update({"d": 1000, "status": "bankrupt"})
    state["npc_debt"] = {tid: rec0}
    d, d_ord = w.next_day()
    out = r.month_step(conn, state, d, d_ord, econ={})
    rec = state["pressure"][tid]
    want_t = r.target_of(80, "bankrupt", 40, 0, None, 0, 0)       # 40 + 20 + 10
    check("the target is unrest/2 + bankrupt + corruption/4", rec["target"] == want_t == 70.0,
          str(rec))
    check("pressure moved 10% toward it from calm", rec["v"] == r.step_toward(0, want_t) == 7.0,
          str(rec))
    check("the month is stamped and the record is month-stamped",
          state["risings_month"] == f"{d.year:04d}-{d.month:02d}" and rec["m"] == state["risings_month"])
    check("the record keeps the history (3-month unrest per county, famine window)",
          all(rec["u3"].get(t[0]) == [80] for t in rh["titles"]) and rec["fam"] == [0])
    snap = copy.deepcopy(state)
    out2 = r.month_step(conn, state, d, d_ord, econ={})
    check("a replayed month changes nothing", out2 == {} and state == snap)
    d2, d2_ord = w.next_day()
    r.month_step(conn, state, d2, d2_ord, econ={})
    check("the next month steps again toward the same target",
          state["pressure"][tid]["v"] == r.step_toward(7.0, 70.0)
          and state["pressure"][tid]["u3"][top[0]] == [80, 80], str(state["pressure"][tid]))
    # crossings: 7 -> 63 over the line is logged both ways
    st_x = fresh_state()
    hot(st_x, tid, v=48.0, above=0)
    st_x["unrest"].update({t[0]: 100 for t in rh["titles"]})
    st_x["npc_debt"] = {tid: dict(rec0)}
    dx, dx_ord = w.next_day()
    r.month_step(conn, st_x, dx, dx_ord, econ={})
    cross = [e for e in st_x["risings_log"] if e["kind"] == "pressure"]
    check("a crossing of 50 is logged with the ruler and the pressure",
          any(e["dir"] == "up" and e["at"] == 50 and e["ruler"] == cid for e in cross),
          str(cross))
    # the player (OI-2281: player's own top title now tracks rising pressure)
    ptop = w.lieges.top_title(conn, w.pid) if w.pid else None
    check("the player's own top title gets a pressure record", ptop is None or ptop in state["pressure"])
    # a record for a title nobody tops is dropped
    state["pressure"]["title_nobody"] = {"v": 5.0, "m": "", "above": 0}
    d3, d3_ord = w.next_day()
    r.month_step(conn, state, d3, d3_ord, econ={})
    check("a record for a title no ruler tops is dropped", "title_nobody" not in state["pressure"])
    return cid


# ---------------------------------------------------------------------------
# C. the claim from poverty
# ---------------------------------------------------------------------------

def section_c(w, cid):
    conn, r, de = w.conn, w.r, w.de
    print("C. the claim from poverty")
    rulers, h = w.npc_rulers()
    # a ruler with a live line of succession and an eligible heir
    pick = None
    wars = w.at_war_tops()
    d, d_ord = w.next_day()
    for c in sorted(rulers):
        ts = rulers[c]["titles"]
        top = r.top_of(ts)
        if top[0] in wars:
            continue
        realm = w.lieges.realm_top_title(conn, top[0])
        line = [x for x in de.line_of_succession(conn, c, top[3]) if x != c]
        ok = r.eligible(conn, line, top[0], top[1], d, d_ord, h, realm_top=realm)
        if ok:
            pick = (c, top, [x for x in line if x in ok][0], ts)
            break
    check("a ruler with an eligible kinsman in his line exists", pick is not None)
    if not pick:
        return None
    c, top, first_ok, ts = pick
    tid = top[0]
    held = {t[0] for t in ts}
    w.clear_claims(held)
    state = fresh_state()
    hot(state, tid, v=58.0, above=0)
    d, d_ord = w.next_day()
    out = r.month_step(conn, state, d, d_ord, econ={})
    claims = w.claims_on(tid)
    mine = [x for x in claims if x[0] == first_ok]
    mint = [x for x in out["claims"] if x["ruler"] == c]
    check("pressure over 50 with no contender mints a claim on the nearest eligible kinsman",
          len(mint) == 1 and mint[0]["claimant"] == first_ok and len(mine) == 1, str(out["claims"]))
    check("it is a 'succession' claim lasting ten years",
          bool(mine) and mine[0][1] == "succession" and mine[0][2] == d_ord
          and mine[0][3] == d_ord + r.CLAIM_DAYS, str(mine))
    check("it is in the log",
          any(e["kind"] == "claim" and e["claimant"] == first_ok for e in state["risings_log"]))
    # no rising yet: pressure under 60 and above=0
    check("a claim alone is no rising", not out["risings"] and w.holders_of(tid) == [c])
    # the cap: strike the claim, step again one month on
    conn.execute("MATCH (x:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl",
                 {"c": first_ok, "t": tid})
    hot(state, tid, v=58.0, above=0)
    d, d_ord = w.next_day()
    out = r.month_step(conn, state, d, d_ord, econ={})
    check("a second claim is not minted inside five years",
          not [x for x in out["claims"] if x["ruler"] == c] and not w.claims_on(tid), str(out["claims"]))
    for _ in range(60):
        w.next_day()
    hot(state, tid, v=58.0, above=0)
    d, d_ord = w.next_day()
    out = r.month_step(conn, state, d, d_ord, econ={})
    check("... but is minted again after five years",
          [x for x in out["claims"] if x["ruler"] == c], str(out["claims"]))
    # a contender already stands: no new claim
    conn.execute("MATCH (:Character)-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) DELETE cl", {"t": tid})
    w.give_claim(first_ok, tid, "fabricated", d_ord=d_ord)
    st2 = fresh_state()
    hot(st2, tid, v=58.0, above=0)
    d, d_ord = w.next_day()
    out = r.month_step(conn, st2, d, d_ord, econ={})
    check("with a contender standing no claim is minted",
          not [x for x in out["claims"] if x["ruler"] == c], str(out["claims"]))
    # calm realm: nothing
    st3 = fresh_state()
    hot(st3, tid, v=10.0, above=0)
    w.clear_claims(held)
    d, d_ord = w.next_day()
    out = r.month_step(conn, st3, d, d_ord, econ={})
    check("a calm realm (pressure well under 50) mints nothing and rises not",
          not [x for x in out["claims"] if x["ruler"] == c] and not w.claims_on(tid))
    w.clear_claims(held)
    return c


# ---------------------------------------------------------------------------
# D. the filters and the order
# ---------------------------------------------------------------------------

def section_d(w):
    conn, r, de = w.conn, w.r, w.de
    print("D. the contender filters")
    rulers, h = w.npc_rulers()
    wars = w.at_war_tops()
    d, d_ord = w.next_day()
    # a Count-topped ruler whose realm we can compare with another realm
    cands = [c for c in sorted(rulers) if r.top_of(rulers[c]["titles"])[1] == "Count"
             and r.top_of(rulers[c]["titles"])[0] not in wars]
    check("a Count ruler exists for the filter tests", bool(cands))
    if not cands:
        return
    rc = cands[0]
    top = r.top_of(rulers[rc]["titles"])
    tid, tier = top[0], top[1]
    realm = w.lieges.realm_top_title(conn, tid)
    x = w.free_contender(d, d_ord, top, exclude=(rc,))
    check("an unlanded adult passes every filter at the start", x is not None)
    if not x:
        return

    def passes(who=x):
        return who in r.eligible(conn, [who], tid, tier, d, d_ord, w.holdings(), realm_top=realm)

    check("baseline: eligible", passes())
    # minor
    dob = one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": x})[0]
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d",
                 {"c": x, "d": datetime.date(d.year - 10, 3, 3)})
    check("a minor is no contender", not passes())
    conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": x, "d": dob})
    # dead
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": x})
    check("a dead man is no contender", not passes())
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = false", {"c": x})
    # the Player role
    roles = list(one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": x})[0] or [])
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": x, "r": roles + ["Player"]})
    check("the Player is no contender", not passes())
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r", {"c": x, "r": roles})
    # prisoner
    other_title = one(conn, "MATCH (t:TitleNode) WHERE t.id <> $t RETURN t.id ORDER BY t.id",
                      {"t": tid})[0]
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: 'probe', since_day: 1, ransom: 0}]->(t)",
                 {"c": x, "t": other_title})
    check("a prisoner is no contender", not passes())
    conn.execute("MATCH (c:Character {id: $c})-[p:PRISONER_OF]->(:TitleNode) DELETE p", {"c": x})
    check("... and is one again when freed", passes())
    # gaoled / outlawed (lazy justice columns)
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = $d",
                     {"c": x, "d": d_ord + 50})
        check("a gaoled man is no contender", not passes())
        conn.execute("MATCH (c:Character {id: $c}) SET c.gaoled_until_day = 0", {"c": x})
        conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = true", {"c": x})
        check("an outlaw is no contender", not passes())
        conn.execute("MATCH (c:Character {id: $c}) SET c.outlawed = false", {"c": x})
        check("... free again", passes())
    except Exception as exc:
        check("justice columns present for the gaol/outlaw filters", False, str(exc))
    # higher tier
    big = one(conn, "MATCH (t:TitleNode) WHERE t.tier = 'King' RETURN t.id ORDER BY t.id")
    if big:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": x, "t": big[0]})
        check("a man holding a higher tier than the target is no contender", not passes())
        conn.execute("MATCH (c:Character {id: $c})-[h:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE h",
                     {"c": x, "t": big[0]})
        check("... and is one again without it", passes())
    # outside the realm
    foreign = None
    for t_id, in rows(conn, "MATCH (t:TitleNode {tier: 'Count'}) RETURN t.id ORDER BY t.id"):
        if w.lieges.realm_top_title(conn, t_id) != realm:
            foreign = t_id
            break
    if foreign:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": x, "t": foreign})
        check("a lord of another realm is no contender",
              x not in r.eligible(conn, [x], tid, tier, d, d_ord, w.holdings(), realm_top=realm))
        conn.execute("MATCH (c:Character {id: $c})-[h:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE h",
                     {"c": x, "t": foreign})
    else:
        check("(no second realm in this world to test the realm filter)", True)
    # secret lover's child
    real = de.is_secret_lover_child
    de.is_secret_lover_child = lambda conn_, cid_: cid_ == x
    try:
        check("a secret lover's child is no contender", not passes())
    finally:
        de.is_secret_lover_child = real
    check("... and the filter is lifted again", passes())

    # the order: kind, then age (older first), then id
    pool = [c for c in w.unlanded_adults(d, 120)
            if c in r.eligible(conn, [c], tid, tier, d, d_ord, w.holdings(), realm_top=realm)]
    check("three more eligible souls for the order test", len(pool) >= 3)
    if len(pool) < 3:
        return
    a, b, c3 = pool[0], pool[1], pool[2]
    saved = {k: one(conn, "MATCH (c:Character {id: $c}) RETURN c.dob", {"c": k})[0] for k in (a, b, c3)}
    held = {t[0] for t in rulers[rc]["titles"]}
    w.clear_claims(held)
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": a, "d": datetime.date(1020, 1, 1)})
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": b, "d": datetime.date(1030, 1, 1)})
        conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": c3, "d": datetime.date(1030, 1, 1)})
        w.give_claim(a, tid, "de_jure", d_ord=d_ord)
        w.give_claim(b, tid, "succession", d_ord=d_ord)
        w.give_claim(c3, tid, "succession", d_ord=d_ord)
        claims = r._all_claims(conn)
        order = [c for c, _t, _k in r.contenders_of(conn, held, tid, tier, d, d_ord,
                                                     w.holdings(), claims, realm)]
        want = [min(b, c3), max(b, c3), a]
        check("order: claim kind first, then older, then id", order == want, f"{order} vs {want}")
        # an expired claim stands for nothing
        conn.execute("MATCH (x:Character {id: $c})-[cl:CLAIM_ON]->(t:TitleNode {id: $t}) "
                     "SET cl.expires_day = $e", {"c": a, "t": tid, "e": d_ord - 1})
        claims = r._all_claims(conn)
        order = [c for c, _t, _k in r.contenders_of(conn, held, tid, tier, d, d_ord,
                                                     w.holdings(), claims, realm)]
        check("an expired claim is no contender", a not in order and len(order) == 2, str(order))
    finally:
        for k, v in saved.items():
            conn.execute("MATCH (c:Character {id: $c}) SET c.dob = $d", {"c": k, "d": v})
        w.clear_claims(held)


# ---------------------------------------------------------------------------
# E. a rising that succeeds
# ---------------------------------------------------------------------------

def multi_title_ruler(w, d, d_ord, want_vassals=None, skip=()):
    """A ruler with two or more titles (made so when none is), not at war, plus
    an eligible contender. Returns (cid, top, contender)."""
    rulers, h = w.npc_rulers()
    wars = w.at_war_tops()
    liege_vals = set(w.lieges.lieges_of(w.conn).values())
    best = None
    for c in sorted(rulers):
        if c in skip:
            continue
        ts = rulers[c]["titles"]
        top = r_top = w.r.top_of(ts)
        if any(t[0] in wars for t in ts):
            continue
        realm = w.lieges.realm_top_title(w.conn, top[0])
        if realm in wars:
            continue
        has_v = c in liege_vals
        if want_vassals is not None and has_v != want_vassals:
            continue
        x = w.free_contender(d, d_ord, r_top, exclude=(c,))
        if not x:
            continue
        if len(ts) >= 2:
            return c, top, x
        if best is None:
            best = (c, top, x)
    if best is None:
        return None
    c, top, x = best
    # give him a second Count title taken from another Count holder
    rulers, h = w.npc_rulers()
    for oc in sorted(rulers):
        if oc == c:
            continue
        for t in rulers[oc]["titles"]:
            if t[1] == "Count" and len(rulers[oc]["titles"]) >= 2 and t[0] != top[0]:
                w.conn.execute("MATCH (:Character)-[h:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE h",
                               {"t": t[0]})
                w.conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                               "CREATE (c)-[:HOLDS_TITLE]->(t)", {"c": c, "t": t[0]})
                return c, top, x
    return best


def section_e(w):
    from db import npc_debt
    conn, r, de = w.conn, w.r, w.de
    print("E. a rising that succeeds")
    d, d_ord = w.next_day()
    got = multi_title_ruler(w, d, d_ord, want_vassals=None)
    check("a ruler of several titles with a contender to test on", got is not None)
    if not got:
        return None
    ruler, top, X = got
    rulers, h = w.npc_rulers()
    ts = rulers[ruler]["titles"]
    held = [t[0] for t in ts]
    tid = top[0]
    w.clear_claims(held)
    w.give_claim(X, tid, "succession", d_ord=d_ord)
    # a governor, a council man, a steward snapshot, a debt
    gov = w.free_contender(d, d_ord, top, exclude=(ruler, X))
    sworn = [c for c in w.unlanded_adults(d, 120) if c not in (X, gov, ruler)][:1]
    S = sworn[0] if sworn else None
    if S:
        conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $r", {"c": S, "r": ruler})
    low = [t for t in held if t != tid]
    if gov and low:
        conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                     "CREATE (c)-[:GOVERNS {since_day: 1}]->(t)", {"c": gov, "t": low[0]})
    # snapshot of every player title before
    ptitles = w.player_titles()
    holds_before = w.all_holds()
    state = fresh_state()
    hot(state, tid, v=95.0, above=5)
    state["npc_debt"] = {tid: {**npc_debt._new_rec(), "d": 10000, "status": "indebted"}}
    if S:
        state["steward"] = {tid: {"cid": S, "stw": 10, "honest": True}}
    real_h01 = w.r.h01
    w.r.h01 = lambda key: 0.0
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        w.r.h01 = real_h01
    ris = [x for x in out["risings"] if x["ruler"] == ruler]
    check("the roll came up and the ruler was deposed", len(ris) == 1, str(out))
    if not ris:
        return None
    res = ris[0]
    check("EVERY title of the deposed passed to the winner, one holder each",
          all(w.holders_of(t) == [X] for t in held), str([(t, w.holders_of(t)) for t in held]))
    check("the deposed man holds nothing", not rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                                                          "(t:TitleNode) RETURN t.id", {"c": ruler}))
    # no title anywhere has two holders
    dup = rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                     "WITH t.id AS t, count(c) AS n WHERE n > 1 RETURN t, n")
    check("no title in the world has two holders", not dup, str(dup))
    # heirs: refreshed from the NEW holder
    bad = []
    for t in held:
        law = one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.succession_law, '')",
                  {"t": t})[0]
        want = de.line_of_succession(conn, X, law)
        have = [r_[0] for r_ in rows(conn, "MATCH (k:Character)-[e:HEIR_TO]->(t:TitleNode {id: $t}) "
                                           "RETURN k.id ORDER BY e.line_of_succession", {"t": t})]
        if have != want:
            bad.append((t, have, want))
    check("each title's heirs are the winner's line (refreshed)", not bad, str(bad))
    check("the winner is no heir to a title he holds",
          not rows(conn, "MATCH (c:Character {id: $c})-[:HEIR_TO]->(t:TitleNode) WHERE t.id IN $t "
                         "RETURN t.id", {"c": X, "t": held}))
    check("the winner's claims on those titles are spent",
          not [1 for t in held for c_ in w.claims_on(t) if c_[0] == X])
    if gov and low:
        check("a governor of a transferred title is recalled",
              not rows(conn, "MATCH (:Character)-[g:GOVERNS]->(t:TitleNode {id: $t}) RETURN t.id",
                       {"t": low[0]}))
    riv1 = rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN a.id",
                {"a": ruler, "b": X})
    riv2 = rows(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]->(b:Character {id: $b}) RETURN a.id",
                {"a": X, "b": ruler})
    check("the deposed and the winner are rivals both ways", bool(riv1) and bool(riv2))
    if S:
        cs = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.council_of, '')", {"c": S})[0]
        check("the deposed man's council is released (not seated at the winner's fort)",
              cs == "", f"council_of={cs!r}")
        check("a steward snapshot of a released man is dropped from the live state",
              not any((v or {}).get("cid") == S for v in (state.get("steward") or {}).values()))
    # debt: half struck, joined to the winner's seat
    new_top = res["new_top"]
    check("half the debt was struck and the rest sits on the winner's top seat",
          npc_debt.debt_of(state, new_top) == 5000 and (new_top == tid or tid not in state["npc_debt"]),
          str(state.get("npc_debt")))
    check("the pressure record is reset to 30 on the new seat",
          state["pressure"][new_top]["v"] == 30.0 and state["pressure"][new_top]["above"] == 0,
          str(state["pressure"].get(new_top)))
    check("the log tells it", any(e["kind"] == "rising" and e["winner"] == X for e in state["risings_log"]))
    check("the winner's rising is spent once (the year's stamp)",
          state["risings_marks"]["rise"].get(ruler) == d_ord)
    holds_after = w.all_holds()
    moved = {t for t, _c in set(holds_after) ^ set(holds_before)}
    check("nothing but the deposed man's titles changed hands",
          moved == set(held), f"{sorted(moved)} vs {sorted(held)}")
    check("the player's titles are untouched", w.player_titles() == ptitles)
    # the winner is styled for his seat; deposed NPC loses ruler roles & joins seekers (OI-2285)
    nm = one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": X})[0] or ""
    check("(the winner's name is still a name)", bool(nm))
    dep_roles = [str(x) for x in ((one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": ruler}) or [[]])[0] or [])]
    check("deposed NPC has ruler/tier roles stripped (OI-2285)",
          not any(rl in r._RULER_ROLES for rl in dep_roles), str(dep_roles))
    check("deposed NPC is registered in seekers (OI-2285)",
          ruler in (state.get("seekers") or {}), str(list((state.get("seekers") or {}).keys())[:5]))
    return ruler, X, held, top


# ---------------------------------------------------------------------------
# F. a rising that fails
# ---------------------------------------------------------------------------

def section_f(w):
    conn, r = w.conn, w.r
    print("F. a rising that fails")
    d, d_ord = w.next_day()
    got = multi_title_ruler(w, d, d_ord, want_vassals=True)
    if not got:
        got = multi_title_ruler(w, d, d_ord, want_vassals=None)
        check("(no ruler with vassals here: fear is checked where vassals exist)", True)
    check("a ruler to rise against", got is not None)
    if not got:
        return None
    ruler, top, X = got
    rulers, h = w.npc_rulers()
    ts = rulers[ruler]["titles"]
    held = [t[0] for t in ts]
    tid = top[0]
    w.clear_claims(held)
    w.give_claim(X, tid, "succession", d_ord=d_ord)
    state = fresh_state()
    for t in ts:
        if t[1] == "Count":
            state["unrest"][t[0]] = 50
    hot(state, tid, v=95.0, above=5)
    lieges_map = w.lieges.lieges_of(conn)
    vass = sorted(v for v, l in lieges_map.items() if l == ruler)
    fear0 = {v: (one(conn, "MATCH (a:Character {id: $a})-[e:FEAR_OF]->(b:Character {id: $b}) "
                           "RETURN e.score", {"a": v, "b": ruler}) or [0])[0] or 0 for v in vass}
    holds_before = w.all_holds()
    real_h01 = r.h01
    r.h01 = lambda key: 0.999
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        r.h01 = real_h01
    cr = [x for x in out["crushed"] if x["ruler"] == ruler]
    check("the roll failed: the rising was crushed", len(cr) == 1 and not out["risings"], str(out))
    check("nothing changed hands", w.all_holds() == holds_before)
    check("the contender's claim is struck", not [c for t in held for c in w.claims_on(t) if c[0] == X])
    check("each held county's unrest fell by 10",
          all(state["unrest"][t[0]] == 40 for t in ts if t[1] == "Count"), str(state["unrest"]))
    if vass:
        fear1 = {v: (one(conn, "MATCH (a:Character {id: $a})-[e:FEAR_OF]->(b:Character {id: $b}) "
                               "RETURN e.score", {"a": v, "b": ruler}) or [0])[0] or 0 for v in vass}
        check("his vassals fear him ten more",
              all(fear1[v] == min(100, fear0[v] + 10) for v in vass), f"{fear0} -> {fear1}")
    check("the log tells it", any(e["kind"] == "crushed" and e["contender"] == X
                                  for e in state["risings_log"]))
    check("the year's roll is spent", state["risings_marks"]["rise"].get(ruler) == d_ord)
    return ruler, X, held, top


# ---------------------------------------------------------------------------
# G. war, the year, the rollback
# ---------------------------------------------------------------------------

def section_g(w):
    conn, r = w.conn, w.r
    print("G. no rising at war; once a year")
    d, d_ord = w.next_day()
    got = multi_title_ruler(w, d, d_ord, want_vassals=None)
    check("a ruler to test on", got is not None)
    if not got:
        return
    ruler, top, X = got
    rulers, h = w.npc_rulers()
    held = [t[0] for t in rulers[ruler]["titles"]]
    tid = top[0]
    w.clear_claims(held)
    w.give_claim(X, tid, "succession", d_ord=d_ord)
    holds_before = w.all_holds()
    # at war
    state = fresh_state()
    hot(state, tid)
    real_war, real_h01 = w.we._tops_at_war, r.h01
    w.we._tops_at_war = lambda wars: {tid}
    r.h01 = lambda key: 0.0
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        w.we._tops_at_war = real_war
        r.h01 = real_h01
    check("a realm at war sees no rising", not out["risings"] and not out["crushed"]
          and w.all_holds() == holds_before, str(out))
    check("... and the year's roll is not spent", ruler not in state["risings_marks"]["rise"])
    # once a year
    state = fresh_state()
    hot(state, tid)
    state["risings_marks"] = {"claim": {}, "rise": {ruler: d_ord}}
    r.h01 = lambda key: 0.0
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
        check("a ruler rolled for this year is not rolled again", not out["risings"]
              and not out["crushed"], str(out))
        state["risings_marks"]["rise"][ruler] = d_ord - 400
        hot(state, tid)
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
        check("... a year on he can be", bool(out["risings"]) or bool(out["crushed"]), str(out))
    finally:
        r.h01 = real_h01
    # the first months: a record that has not been above 60 for three months does not rise
    state = fresh_state()
    hot(state, tid, v=95.0, above=0)
    r.h01 = lambda key: 0.0
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        r.h01 = real_h01
    check("it takes three months above 60: none on the first", not out["risings"] and not out["crushed"])


# ---------------------------------------------------------------------------
# J. the rollback (LAST: a rolled-back txn can wedge a row, kuzu-rollback-wedges-big-string)
# ---------------------------------------------------------------------------

def section_j(w):
    conn, r = w.conn, w.r
    print("J. a rollback leaves the world whole (runs last)")
    d, d_ord = w.next_day()
    got = multi_title_ruler(w, d, d_ord, want_vassals=None)
    check("a ruler to test on", got is not None)
    if not got:
        return
    ruler, top, X = got
    rulers, h = w.npc_rulers()
    held = [t[0] for t in rulers[ruler]["titles"]]
    tid = top[0]
    w.clear_claims(held)
    w.give_claim(X, tid, "succession", d_ord=d_ord)
    holds_before = w.all_holds()
    real_h01 = r.h01
    # rollback: the heirs' refresh throws AFTER the titles moved
    de_m = w.de
    real_rh = de_m.refresh_heirs

    def boom(conn_, tid_):
        raise RuntimeError("probe: the heir refresh fails")

    de_m.refresh_heirs = boom
    r.h01 = lambda key: 0.0
    state = fresh_state()
    hot(state, tid)
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        de_m.refresh_heirs = real_rh
        r.h01 = real_h01
    check("a failed transfer rolls the whole rising back (no half-deposed lord)",
          not out["risings"] and w.all_holds() == holds_before, str(out))
    check("... and says so in the log", any(e["kind"] == "rolled_back" for e in state["risings_log"]))



# ---------------------------------------------------------------------------
# H. the news
# ---------------------------------------------------------------------------

def section_h(w):
    conn, r = w.conn, w.r
    print("H. the player hears of it")
    pid = w.pid
    if not pid:
        check("(no player in this world)", True)
        return
    lm = w.lieges.lieges_of(conn)
    liege = lm.get(pid)
    if not liege:
        vass = sorted(v for v, l in lm.items() if l == pid)
        liege = vass[0] if vass else None
    check("the player has a direct liege or vassal to lose", liege is not None)
    if not liege:
        return
    rulers, h = w.npc_rulers()
    if liege not in rulers:
        check("(the player's liege is not an NPC ruler)", False)
        return
    top = r.top_of(rulers[liege]["titles"])
    d, d_ord = w.next_day()
    X = w.free_contender(d, d_ord, top, exclude=(liege,))
    check("a contender for the player's lord", X is not None)
    if not X:
        return
    held = [t[0] for t in rulers[liege]["titles"]]
    w.clear_claims(held)
    w.give_claim(X, top[0], "succession", d_ord=d_ord)
    from db import post_engine
    n0 = len([l for l in post_engine.all_letters(conn) if l.get("recipient_cid") == pid])
    ptitles = w.player_titles()
    state = fresh_state()
    hot(state, top[0])
    real_h01, real_war = r.h01, w.we._tops_at_war
    r.h01 = lambda key: 0.0
    w.we._tops_at_war = lambda wars: set()
    try:
        d, d_ord = w.next_day()
        out = r.month_step(conn, state, d, d_ord, econ={})
    finally:
        r.h01 = real_h01
        w.we._tops_at_war = real_war
    check("the lord was deposed", bool(out["risings"]), str(out))
    n1 = len([l for l in post_engine.all_letters(conn) if l.get("recipient_cid") == pid])
    check("a LETTER reaches the player (the six tidings would lose it)", n1 == n0 + 1, f"{n0} -> {n1}")
    check("and a tiding, and the log entry",
          any("put down" in t for t in state["tidings"])
          and any(e["kind"] == "letter" and e["sent"] for e in state["risings_log"]))
    check("nothing the player holds changed hands", w.player_titles() == ptitles)


# ---------------------------------------------------------------------------
# I. the real month
# ---------------------------------------------------------------------------

def section_i(conn):
    from db import finance_engine as fe
    print("I. the monthly pass runs the step")
    fe.ensure_schema(conn)
    cur = one(conn, "MATCH (g:GameState) RETURN g.current_date")[0]
    start = (cur.date() if hasattr(cur, "date") else cur).toordinal()
    fe.daily_pass(conn, start, [])
    fe.daily_pass(conn, start + 40, [])
    st = fe._load_state(conn)
    check("the month is stamped by the real pass", bool(st.get("risings_month")), str(st.get("risings_month")))
    check("every NPC ruler carries a pressure record", len(st.get("pressure") or {}) >= 5,
          f"{len(st.get('pressure') or {})} records")
    some = next(iter((st.get("pressure") or {}).values()), {})
    check("a record has v, m and above", {"v", "m", "above"} <= set(some), str(some))
    check("a calm start rises no one", not [e for e in st.get("risings_log", []) if e["kind"] == "rising"])


def main():
    work = tempfile.mkdtemp(prefix="risings_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        section_a()
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "risings_probe"))
            ph.assert_single_identity()
            w = World(conn)
            cid = section_b(w)
            section_c(w, cid)
            section_d(w)
            section_e(w)
            section_f(w)
            section_g(w)
            section_h(w)
            section_i(conn)
            section_j(w)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
