"""
divorce_herald_probe.py - bf1103b-D: the lord's divorce is a DECREE the herald cries (db/marriage_player.py).

On a world COPY with a cast minted on it (NO_LLM):
 1. The chip STAGES the decree: still MARRIED_TO both ways, the piety paid ONCE, the settlement computed and
    ESCROWED out of his purse; a second chip is refused ("the herald has it") but is listed DISABLED by
    offers.eligible_for; a proposal to either spouse is refused (still married).
 2. The purse emptied during the fuse changes nothing: at the cry the spouse is paid the ESCROWED sum, coin is
    conserved, and not one minute earlier.
 3. The cry: the marriage is dissolved on the escrow, the deed minted, and herald.cry_decree is called with it
    (the proclamation); a crier dead at cry time never voids it. A daily pass after a time skip fires it too.
 4. The one-shot cue for HER next turn: spent by one read; only in a parley.
 5. A spouse (or the lord) dying in the fuse cancels the decree and the escrow comes home; so does another door
    ending the marriage first.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe divorce_herald_probe
"""
import datetime
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402,F401
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f" - {detail}" if detail and not cond else ""))


def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def one(conn, q, p=None):
    r = rows(conn, q, p)
    return r[0] if r else None


_N = [0]


def main():
    work = tempfile.mkdtemp(prefix="divorce_herald_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "divorce_herald_probe"))
            ph.assert_single_identity()
            run(conn)
    except Exception as e:
        import traceback
        traceback.print_exc()
        check("probe ran without crashing", False, str(e))
    finally:
        if db is not None:
            ph.close_world(db, conn)
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(PASSED)} passed, {len(FAILED)} failed")
    for f in FAILED:
        print(f"  FAILED: {f}")
    return 1 if FAILED else 0


def run(conn):
    from db import deeds, diplomacy as dp, dungeon as dg, herald, lieges, marriage_player as mp
    from db import noble_travel as nt, offer_eligibility as oe, offers, petitions, religion
    from db import religion_mechanics as rm, econ
    from db.placeholder_generator import insert_placeholder_char
    from db.travel_routing import RouteEngine

    locations = ph.wire(conn)
    import travel_api
    engine = RouteEngine(conn)
    nt.configure(conn, engine)
    travel_api.configure(conn, engine, set_room=locations.__setitem__, enrich=lambda cid: None)
    try:
        dg.ensure_schema(conn)
    except Exception as exc:
        print(f"dungeon schema: {exc}")
    deeds.configure(conn)
    rm.ensure_schema(conn)
    pid = lieges.player_id(conn)
    w_ord, _w_date = econ.world_date(conn)
    today = w_ord + 5
    fortP = petitions._household_fort(conn, pid)
    check("0 setup: the player has a household fort", bool(fortP) and bool(pid), str(fortP))
    if not fortP or not pid:
        return

    def mint(gender, tag, fort=fortP, gold=0, faith="rel_sunni", piety=50):
        _N[0] += 1
        cid = f"ch_dhp{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag}{'abcdefghij'[_N[0] % 10]}", datetime.date(1030, 3, 1), gender,
                                is_noble=True, roles=["Resident"])
        conn.execute("MATCH (c:Character {id: $c}) SET c.gold = $g, c.piety = $p", {"c": cid, "g": int(gold), "p": int(piety)})
        place(cid, fort)
        religion.follow(conn, cid, faith)
        return cid

    def place(cid, fort):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                     {"c": cid, "l": fort})
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h", {"c": cid, "h": fort})

    def marry(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x}), (q:Character {id: $y}) "
                         "CREATE (p)-[:MARRIED_TO {matrilineal: false, dowry: 0, dowry_from: '', dowry_to: '', "
                         "wed: $w}]->(q)", {"x": x, "y": y, "w": datetime.date(1060, 5, 1)})

    def unmarry(a, b):
        for x, y in ((a, b), (b, a)):
            conn.execute("MATCH (p:Character {id: $x})-[r:MARRIED_TO]->(q:Character {id: $y}) DELETE r", {"x": x, "y": y})

    def married(a, b):
        return bool(one(conn, "MATCH (a:Character {id: $a})-[:MARRIED_TO]->(b:Character {id: $b}) RETURN a.id",
                        {"a": a, "b": b}))

    def gold(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.gold, 0)", {"c": cid})
        return int(r[0]) if r else 0

    def piety(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": cid})
        return int(r[0]) if r else 0

    def deed_of(kind, actor):
        r = one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN {role: 'actor'}]->(d:Deed) "
                      "WHERE d.kind = $k RETURN d.id ORDER BY d.id", {"c": actor, "k": kind})
        return r[0] if r else None

    def as_player(gold_n=5000, pty=50):
        """A Sunni husband (repudiation: 5 piety, so the 'paid once' check bites), no bonds, at his own fort."""
        for tbl in ("MARRIED_TO", "CONCUBINE_OF", "FORMER_SPOUSE_OF", "FORMER_CONCUBINE_OF"):
            conn.execute(f"MATCH (a:Character {{id: $p}})-[r:{tbl}]->(:Character) DELETE r", {"p": pid})
            conn.execute(f"MATCH (:Character)-[r:{tbl}]->(a:Character {{id: $p}}) DELETE r", {"p": pid})
        conn.execute("MATCH (c:Character {id: $p}) SET c.gender = 'Male', c.piety = $pt, c.gold = $g",
                     {"p": pid, "g": int(gold_n), "pt": int(pty)})
        religion.follow(conn, pid, "rel_sunni")
        conn.execute("MATCH (c:Character {id: $p})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"p": pid})
        place(pid, fortP)

    def ofr(target, kind):
        return oe.one(conn, pid, target, kind, today=today)

    cries = []
    orig_cry = herald.cry_decree

    def spy_cry(c, lord, deed_id, now_min=None):
        out = orig_cry(c, lord, deed_id, now_min)
        cries.append({"lord": lord, "deed": deed_id, "out": out})
        return out

    herald.cry_decree = spy_cry
    try:
        _sections(conn, locals())
    finally:
        herald.cry_decree = orig_cry


def _sections(conn, L):
    mp, herald, deeds, offers = L["mp"], L["herald"], L["deeds"], L["offers"]
    pid, today, rm = L["pid"], L["today"], L["rm"]
    mint, marry, unmarry, married = L["mint"], L["marry"], L["unmarry"], L["married"]
    gold, piety, deed_of, as_player, ofr, cries = L["gold"], L["piety"], L["deed_of"], L["as_player"], L["ofr"], L["cries"]

    # =====================================================================================================
    print("\n1. the decree is staged, not executed")
    as_player(5000, 50)
    S = mint("Female", "Wife")
    marry(pid, S)
    expect = int(5000 * rm.DIVORCE_GOLD_FRAC)
    res = offers.make(conn, pid, S, "end_marriage", {}, "parley", today)
    check("1a staged: ok, status 'staged', a cry time given", res.get("ok") and res.get("status") == "staged"
          and int(res.get("cry_at") or 0) > 0, str(res))
    check("1b still MARRIED_TO both ways", married(pid, S) and married(S, pid))
    check("1c the piety is paid once (50 -> 45)", piety(pid) == 45, str(piety(pid)))
    rec = mp.decree_between(conn, pid, S)
    check("1d the settlement is escrowed: out of his purse, on the decree",
          rec is not None and int(rec["settlement"]) == expect and gold(pid) == 5000 - expect and expect > 0,
          f"{rec} gold={gold(pid)} expect={expect}")
    again = offers.make(conn, pid, S, "end_marriage", {}, "parley", today)
    check("1e a second chip is refused ('the herald has it'); no second piety, no second escrow",
          not again.get("ok") and "herald" in (again.get("reason") or "") and piety(pid) == 45
          and gold(pid) == 5000 - expect, str(again))
    listed = [o for o in offers.eligible_for(conn, pid, S, today=today) if o["kind"] == "end_marriage"]
    check("1f eligible_for lists the chip DISABLED with the reason",
          len(listed) == 1 and listed[0]["ok"] is False and "herald" in listed[0]["reason"], str(listed))
    stranger = mint("Female", "Maid")
    pr = ofr(stranger, "proposal")
    check("1g a proposal for the lord is refused while he is still wed", not pr["ok"] and "married" in pr["reason"], str(pr))
    other = mint("Male", "Suitor")
    pr2 = L["oe"].one(conn, other, S, "proposal", today=today)
    check("1h ... and a proposal TO the wife is refused as well", not pr2["ok"], str(pr2))

    # =====================================================================================================
    print("\n2. the purse emptied in the fuse; the cry pays the escrow")
    conn.execute("MATCH (c:Character {id: $p}) SET c.gold = 0", {"p": pid})
    s_gold0 = gold(S)
    cry_at = int(rec["cry_at"])
    n = mp.decree_pass(conn, cry_at - 1)
    check("2a not a minute early", n == 0 and married(pid, S), str(n))
    n = mp.decree_pass(conn, cry_at)
    check("2b at the cry: dissolved", n == 1 and not married(pid, S) and not married(S, pid), str(n))
    check("2c she is paid the ESCROWED sum though his purse was empty",
          gold(S) - s_gold0 == expect, f"{gold(S)} - {s_gold0} vs {expect}")
    check("2d the deed is minted, and herald.cry_decree was called with it",
          bool(deed_of("repudiation", pid)) and len(cries) == 1 and cries[0]["deed"] == deed_of("repudiation", pid)
          and cries[0]["out"]["heard"] >= 1, str(cries))
    check("2e the record is closed (a second pass does nothing)", mp.decree_pass(conn, cry_at + 5) == 0
          and mp.decree_between(conn, pid, S) is None)
    again = offers.make(conn, pid, S, "end_marriage", {}, "parley", today)
    check("2f afterwards the chip finds nobody wed", not again.get("ok") and "wed" in (again.get("reason") or ""), str(again))

    # =====================================================================================================
    print("\n3. a crier dead at cry time; a time skip")
    as_player(2000, 50)
    S2 = mint("Female", "Wife")
    marry(pid, S2)
    H = mint("Male", "Herald")
    try:
        herald.seat(conn, pid, H)
        seated = herald.herald_of(conn, pid) == H
    except Exception as exc:
        print(f"seat failed: {exc}")
        seated = False
    offers.make(conn, pid, S2, "end_marriage", {}, "parley", today)
    rec2 = mp.decree_between(conn, pid, S2)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": H})
    n0 = len(cries)
    mp.decree_pass(conn, int(rec2["cry_at"]))
    check("3a the herald is dead at the cry: it is cried all the same, by another or by nobody-named",
          not married(pid, S2) and len(cries) == n0 + 1 and cries[-1]["out"]["crier_cid"] != H,
          f"seated={seated} {cries[-1:] }")
    # a time skip: the daily pass cries a decree whose fuse ran out
    as_player(2000, 50)
    S3 = mint("Female", "Wife")
    marry(pid, S3)
    offers.make(conn, pid, S3, "end_marriage", {}, "parley", today)
    rec3 = mp.decree_between(conn, pid, S3)
    orig_now = deeds._now
    deeds._now = lambda c: int(rec3["cry_at"]) + 600
    try:
        herald.daily_pass(conn, today + 1)
    finally:
        deeds._now = orig_now
    check("3b a day pass after a time skip cries it", not married(pid, S3) and mp.decree_between(conn, pid, S3) is None)

    # =====================================================================================================
    print("\n4. her cue is one-shot, and only for a parley")
    as_player(2000, 50)
    S4 = mint("Female", "Wife")
    marry(pid, S4)
    offers.make(conn, pid, S4, "end_marriage", {}, "parley", today)
    rec4 = mp.decree_between(conn, pid, S4)
    cue = mp.pop_decree_cue(conn, S4, int(rec4["staged_at"]) + 2)
    check("4a her next turn gets the cue (who, how, when)", bool(cue) and cue["initiator"] == pid
          and cue["how"] == "repudiation" and cue["when"] == "in a few hours", str(cue))
    check("4b ... once only", mp.pop_decree_cue(conn, S4, int(rec4["staged_at"]) + 3) is None)
    check("4c the other party gets none", mp.pop_decree_cue(conn, pid, int(rec4["staged_at"]) + 3) is None)
    mp.decree_pass(conn, int(rec4["cry_at"]))
    as_player(2000, 50)
    S5 = mint("Female", "Wife")
    marry(pid, S5)
    offers.make(conn, pid, S5, "end_marriage", {}, "letter", today)
    rec5 = mp.decree_between(conn, pid, S5)
    check("4d by letter there is no cue (no one is there to answer)",
          mp.pop_decree_cue(conn, S5, int(rec5["staged_at"]) + 2) is None)
    check("4e a stale cue (an hour+ old) is not played",
          mp.pop_decree_cue(conn, S5, int(rec5["staged_at"]) + 10_000) is None)
    mp.decree_pass(conn, int(rec5["cry_at"]))

    # =====================================================================================================
    print("\n5. death or another door in the fuse: cancelled, escrow home")
    as_player(3000, 50)
    S6 = mint("Female", "Wife")
    marry(pid, S6)
    offers.make(conn, pid, S6, "end_marriage", {}, "parley", today)
    rec6 = mp.decree_between(conn, pid, S6)
    held = int(rec6["settlement"])
    after_stage = gold(pid)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": S6})
    mp.decree_pass(conn, int(rec6["staged_at"]) + 5)
    check("5a the wife dies in the fuse: the decree is void, the escrow back in his purse, still no dissolve cry",
          mp.decree_between(conn, pid, S6) is None and gold(pid) == after_stage + held and held > 0
          and mp.decrees(conn)[f"{pid}|{S6}"]["status"] == "void", f"{gold(pid)} vs {after_stage}+{held}")
    as_player(3000, 50)
    S7 = mint("Female", "Wife")
    marry(pid, S7)
    offers.make(conn, pid, S7, "end_marriage", {}, "parley", today)
    rec7 = mp.decree_between(conn, pid, S7)
    held7 = int(rec7["settlement"])
    g7 = gold(pid)
    unmarry(pid, S7)                                          # another door ended it first
    n0 = len(cries)
    mp.decree_pass(conn, int(rec7["cry_at"]))
    check("5b the bond already gone: void, escrow refunded, nothing cried",
          mp.decree_between(conn, pid, S7) is None and gold(pid) == g7 + held7 and len(cries) == n0,
          f"{gold(pid)} vs {g7}+{held7}")
    as_player(3000, 50)
    S8 = mint("Female", "Wife")
    marry(pid, S8)
    offers.make(conn, pid, S8, "end_marriage", {}, "parley", today)
    rec8 = mp.decree_between(conn, pid, S8)
    conn.execute("MATCH (c:Character {id: $c}) SET c.is_dead = true", {"c": pid})
    mp.decree_pass(conn, int(rec8["staged_at"]) + 5)
    check("5c the lord dies in the fuse: void, the escrow is not left held (it goes to his estate)",
          mp.decree_between(conn, pid, S8) is None
          and mp.decrees(conn)[f"{pid}|{S8}"]["status"] == "void", str(mp.decrees(conn).get(f"{pid}|{S8}")))


if __name__ == "__main__":
    sys.exit(main())
