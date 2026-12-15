"""Feudal relief (M2) and the customary aids (M3) - db/feudal_dues.py (commit 01eb774f).

Verifies, with real titles and souls in a world COPY:
1. RELIEF at inheritance. A Count dies (death_engine.kill, the real door) with a living heir: the heir
   pays his liege (db/lieges.py) RELIEF_MONTHS x the title's monthly coin render, TITLE -> TITLE, by
   purse.transfer. A chest too small pays what it holds and leaves finance_state["relief_due"][title]
   with inst_d = ceil(owed/12); relief_instalments() reads that back as (payer, liege, amount) and never
   more than is owed. A forgiving liege takes nothing (and the heir likes him for it).
2. Who owes nothing: a Duke's heir owes 3 months of the tribute he sends up; a King has no liege and owes
   nothing; a grant/conquest (titles.transfer) levies nothing, since only the succession hook calls it.
3. Coin is conserved: every title chest + every Character.gold + every county's folk_d / church_d sums
   to the same before and after each relief and each aid.
4. ask_aid: each DIRECT vassal title above its reserve pays 10% of (chest - reserve); one at or under
   its reserve pays 0; a household/council member whose purse holds more than 6 months of his wage gives
   10% of the excess; asking the same occasion key twice takes nothing the second time.
5. The wedding aid fires for the payer's ELDEST daughter's FIRST marriage only, once; the ransom aid
   fires at capture (dungeon.capture on a titled ruler) even when his chest is empty, under the key the
   ransom fate asks with, so it is not asked twice.
6. aid_occasions_due returns an NPC lord whose principal heir is exactly 16, not one whose heir is 15 / 17.

Headless (NO_LLM), deterministic (every chest and purse is set, temperament rolls are bypassed by
calling the deterministic function or passing forgive=), on a world COPY:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe feudal_dues_probe
"""
import datetime
import json
import math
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

import tick_engine  # noqa: E402
from db import probe_harness as ph  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""))


def main():
    work = tempfile.mkdtemp(prefix="feudal_dues_probe_",
                            dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "feudal_dues_probe"))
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
    if FAILED:
        print("FAILED:")
        for f in FAILED:
            print(f"  {f}")
    return 1 if FAILED else 0


# --------------------------------------------------------------------------- world helpers

def rows(conn, q, p=None):
    return ph.rows(conn, q, p)


def set_chest(conn, tid, pence):
    conn.execute("MATCH (t:TitleNode {id: $i}) SET t.gold = $g", {"i": tid, "g": int(pence)})


def set_purse(conn, cid, pence):
    conn.execute("MATCH (c:Character {id: $i}) SET c.gold = $g", {"i": cid, "g": int(pence)})


def total_coin(conn):
    """Every title chest + every Character.gold + every county's folk_d / church_d."""
    from db import econ
    t = rows(conn, "MATCH (t:TitleNode) RETURN coalesce(sum(t.gold), 0)")[0][0]
    c = rows(conn, "MATCH (c:Character) RETURN coalesce(sum(c.gold), 0)")[0][0]
    st = econ.load(conn)
    cty = 0
    for rec in (st.get("counties") or {}).values():
        if isinstance(rec, dict):
            cty += int(rec.get("folk_d") or 0) + int(rec.get("church_d") or 0)
    return int(t) + int(c) + int(cty)


def opinion(conn, a, b):
    r = rows(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
             {"a": a, "b": b})
    return int(r[0][0] or 0) if r else 0


def chest(conn, tid):
    from db import purse
    return purse.balance(conn, ("title", tid))


def living(conn, cid):
    r = rows(conn, "MATCH (c:Character {id: $i}) RETURN coalesce(c.is_dead, false)", {"i": cid})
    return bool(r) and not r[0][0]


def tier_of(conn, tid):
    r = rows(conn, "MATCH (t:TitleNode {id: $i}) RETURN t.tier", {"i": tid})
    return r[0][0] if r else None


def heir_of(conn, cid, tid):
    from db import death_engine as de
    law = rows(conn, "MATCH (t:TitleNode {id: $i}) RETURN coalesce(t.succession_law, '')", {"i": tid})
    line = de.line_of_succession(conn, cid, law[0][0] if law else "")
    return line[0] if line else None


def vassal_candidates(conn, pid):
    """[(title_id, tier, holder, liege_tid, liege_holder)] for every held title with a held liege title,
    holder and liege-holder distinct, neither the player."""
    from db import lieges
    out = []
    for tid, tier in rows(conn, "MATCH (t:TitleNode) RETURN t.id, t.tier ORDER BY t.id"):
        h = lieges.holder_of(conn, tid)
        if not h or h == pid:
            continue
        lt = lieges.title_liege(conn, tid)
        lh = lieges.holder_of(conn, lt) if lt else None
        if not lt or not lh or lh == h or lh == pid:
            continue
        out.append((tid, tier, h, lt, lh))
    return out


def sole_titled_heir_count(conn, cid):
    """Candidates must hold exactly the title under test, so the whole estate is one succession."""
    return rows(conn, "MATCH (c:Character {id: $i})-[:HOLDS_TITLE]->(t:TitleNode) RETURN count(t)",
                {"i": cid})[0][0]



def deed_rows(conn, kind):
    """[(deed id, facts, {cid: role})] of every deed of `kind`, by id."""
    out = []
    for did, facts in rows(conn, "MATCH (d:Deed) WHERE d.kind = $k RETURN d.id, d.facts ORDER BY d.id", {"k": kind}):
        roles = {c: r for c, r in rows(
            conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) RETURN c.id, r.role", {"d": did})}
        out.append((did, facts or "", roles))
    return out


def word_events(conn, kind):
    """ids of the Word's event nodes for `kind` (word.send_word's template key)."""
    return [r[0] for r in rows(conn, "MATCH (e:EventNode) WHERE e.template_key = $t RETURN e.id ORDER BY e.id",
                               {"t": f"word_{kind}"})]


def run(conn):
    from db import econ, feudal_dues as fd, finance_engine as fe, lieges, purse

    ph.wire(conn)
    pid = lieges.player_id(conn)
    w_ord, w_date = econ.world_date(conn)
    cands = vassal_candidates(conn, pid)

    _relief(conn, fd, fe, lieges, purse, pid, w_ord, cands)
    _aids(conn, fd, fe, lieges, purse, pid, w_ord)
    _wedding(conn, fd, fe, lieges, purse, pid, w_ord)
    _ransom(conn, fd, fe, lieges, purse, pid, w_ord)
    _coming_of_age(conn, fd, fe, lieges, pid, w_ord)


# --------------------------------------------------------------------------- 1, 2, 3 relief

def _relief(conn, fd, fe, lieges, purse, pid, w_ord, cands):
    # ---- a Count whose heir stands ready, and whose title yields a coin render
    counts = []
    for tid, tier, h, lt, lh in cands:
        if tier != "Count" or lieges.holder_of(conn, tid) != h:
            continue
        if fd.relief_amount(conn, tid) <= 0:
            continue
        heir = heir_of(conn, h, tid)
        if not heir or heir == pid or heir == lh:
            continue
        counts.append((tid, h, lt, lh, heir))
    check("0a the world offers a Count title with a liege, a coin render and a living heir", len(counts) >= 3,
          f"{len(counts)} candidates")
    if len(counts) < 3:
        return

    # ---- 1a a full payment, direct call, forgiveness bypassed (forgive=False)
    tid, h, lt, lh, heir = counts[0]
    relief = fd.relief_amount(conn, tid)
    monthly = relief // fd.RELIEF_MONTHS
    check("1a relief is RELIEF_MONTHS (3) x the title's monthly coin render",
          relief == fd.RELIEF_MONTHS * monthly and fd.RELIEF_MONTHS == 3 and monthly > 0, str((relief, monthly)))
    set_chest(conn, tid, relief + 700)
    set_chest(conn, lt, 1000)
    st = fe._load_state(conn)
    st.pop("relief_due", None)
    before = total_coin(conn)
    res = fd.levy_relief(conn, tid, heir, w_ord, state=st, forgive=False)
    after = total_coin(conn)
    check("1b a chest that covers it pays the liege's TITLE in full, title -> title",
          res["paid_d"] == relief and res["owed_d"] == 0 and res["liege_tid"] == lt
          and chest(conn, tid) == 700 and chest(conn, lt) == 1000 + relief, str((res, chest(conn, tid), chest(conn, lt))))
    check("1c nothing is left owing when the chest covered it", tid not in (st.get("relief_due") or {}),
          str(st.get("relief_due")))
    check("3a coin is conserved by a full relief", before == after, f"{before} -> {after}")
    from db import life_deeds
    rp = [d for d in deed_rows(conn, "relief_paid") if d[0] == life_deeds.relief_id(heir, lh, w_ord)]
    check("1k a paid relief mints ONE relief_paid deed, the heir its actor, the liege 'liege', the sum a noun phrase",
          len(rp) == 1 and rp[0][2].get(heir) == "actor" and rp[0][2].get(lh) == "liege"
          and f"what:{fd.fm.fmt_lsd(relief)}" in rp[0][1], str(rp))
    life_deeds.relief(conn, heir, lh, relief, False, w_ord)
    check("1l a replayed relief mints no second deed",
          len([d for d in deed_rows(conn, "relief_paid") if d[0] == life_deeds.relief_id(heir, lh, w_ord)]) == 1)
    w0 = len(word_events(conn, "relief"))
    fd._relief_deed(conn, heir, pid, 120, False, w_ord)
    check("1m the player as the liege hears of a relief by WORD (an event node), not a toast",
          len(word_events(conn, "relief")) == w0 + 1, f"{w0} -> {len(word_events(conn, 'relief'))}")

    # ---- 1d a chest too small pays what it holds and leaves a debt in 12 instalments
    tid, h, lt, lh, heir = counts[1]
    relief = fd.relief_amount(conn, tid)
    held = max(1, relief // 3)
    set_chest(conn, tid, held)
    set_chest(conn, lt, 500)
    st = fe._load_state(conn)
    st.pop("relief_due", None)
    before = total_coin(conn)
    res = fd.levy_relief(conn, tid, heir, w_ord, state=st, forgive=False)
    after = total_coin(conn)
    owed = relief - held
    rec = (st.get("relief_due") or {}).get(tid) or {}
    check("1d a short chest pays what it holds (and is emptied), the liege gains exactly that",
          res["paid_d"] == held and chest(conn, tid) == 0 and chest(conn, lt) == 500 + held, str((res, chest(conn, tid))))
    check("1e the remainder is stored: owed_d, liege_tid and inst_d = ceil(owed/12), dated today",
          rec.get("owed_d") == owed and rec.get("liege_tid") == lt
          and rec.get("inst_d") == math.ceil(owed / 12) and rec.get("since") == w_ord, str(rec))
    check("3b coin is conserved by a part-paid relief", before == after, f"{before} -> {after}")
    ins = fd.relief_instalments(st)
    check("1f relief_instalments returns (payer_tid, liege_tid, inst_d) for that title",
          (tid, lt, math.ceil(owed / 12)) in ins, str(ins))
    check("1g relief_instalments honours the title filter and an empty state",
          fd.relief_instalments(st, [tid]) == [(tid, lt, math.ceil(owed / 12))]
          and fd.relief_instalments(st, ["no_such_title"]) == [] and fd.relief_instalments({}) == [], str(ins))
    st["relief_due"][tid]["owed_d"] = 3
    check("1h the last instalment is never more than is owed",
          fd.relief_instalments(st, [tid]) == [(tid, lt, 3)], str(fd.relief_instalments(st, [tid])))
    # a later, bigger payment (instalment) via purse.transfer also conserves coin (the finance step's job)
    st["relief_due"][tid]["owed_d"] = owed
    # ---- 1h2 the month's step pays the instalment TITLE -> TITLE as far as the chest holds (finance_engine)
    inst = math.ceil(owed / 12)
    set_chest(conn, tid, inst + 40)
    set_chest(conn, lt, 500)
    before = total_coin(conn)
    paid_i = fe._pay_relief_instalments(conn, st, {tid: {}, lt: {}}, "9999-01", w_ord)
    check("1h2 the monthly step pays one instalment payer -> liege, owed_d falls by it, coin is conserved",
          paid_i == inst and chest(conn, tid) == 40 and chest(conn, lt) == 500 + inst
          and st["relief_due"][tid]["owed_d"] == owed - inst and total_coin(conn) == before,
          str((paid_i, chest(conn, tid), chest(conn, lt), st["relief_due"].get(tid))))
    paid_i = fe._pay_relief_instalments(conn, st, {tid: {}, lt: {}}, "9999-01", w_ord)
    check("1h3 a replayed month pays nothing twice (keyed per payer and month)",
          paid_i == 0 and st["relief_due"][tid]["owed_d"] == owed - inst, str(paid_i))
    set_chest(conn, tid, 1)
    paid_i = fe._pay_relief_instalments(conn, st, {tid: {}, lt: {}}, "9999-02", w_ord)
    check("1h4 a thin chest pays only what it holds and the balance stays owed",
          paid_i == 1 and st["relief_due"][tid]["owed_d"] == owed - inst - 1, str(paid_i))
    st["relief_due"][tid]["owed_d"] = 3
    set_chest(conn, tid, 50)
    fe._pay_relief_instalments(conn, st, {tid: {}, lt: {}}, "9999-03", w_ord)
    check("1h5 a settled record is deleted", tid not in st["relief_due"], str(st["relief_due"]))
    st["relief_due"][tid] = {"liege_tid": lt, "owed_d": owed, "inst_d": inst, "since": w_ord}

    # ---- 1p an unpaid relief 361 days old costs the liege's opinion ONCE, through the monthly account
    heir_h, liege_h = lieges.holder_of(conn, tid), lieges.holder_of(conn, lt)
    st["relief_due"][tid] = {"liege_tid": lt, "owed_d": owed, "inst_d": inst, "since": w_ord - 100}
    o0 = opinion(conn, liege_h, heir_h)
    fe._feudal_monthly_duties(conn, st, None, datetime.date.fromordinal(w_ord), w_ord)
    check("1p a relief unpaid under a year costs nothing yet",
          opinion(conn, liege_h, heir_h) == o0 and not st["relief_due"][tid].get("default_penalized"))
    st["relief_due"][tid]["since"] = w_ord - 361
    fe._feudal_monthly_duties(conn, st, None, datetime.date.fromordinal(w_ord), w_ord)
    o1 = opinion(conn, liege_h, heir_h)
    if liege_h == pid:
        check("1q a player liege is not toasted nor changed by the default (no-op on his own heart)",
              o1 == o0 and st["relief_due"][tid].get("default_penalized"))
    else:
        check("1q a relief unpaid 361 days cools the liege toward the heir (the monthly account calls it)",
              o1 == max(-100, o0 + fd.RELIEF_DEFAULT_OPINION) and st["relief_due"][tid].get("default_penalized"),
              f"{o0} -> {o1}")
        fe._feudal_monthly_duties(conn, st, None, datetime.date.fromordinal(w_ord + 31), w_ord + 31)
        check("1r the next month does not penalise the same relief twice", opinion(conn, liege_h, heir_h) == o1,
              f"{o1} -> {opinion(conn, liege_h, heir_h)}")
    st["relief_due"][tid] = {"liege_tid": lt, "owed_d": owed, "inst_d": inst, "since": w_ord}

    # ---- 1i a forgiving liege takes nothing
    tid, h, lt, lh, heir = counts[2]
    relief = fd.relief_amount(conn, tid)
    set_chest(conn, tid, relief + 50)
    set_chest(conn, lt, 100)
    st = fe._load_state(conn)
    st.pop("relief_due", None)
    before = total_coin(conn)
    res = fd.levy_relief(conn, tid, heir, w_ord, state=st, forgive=True)
    rf = [d for d in deed_rows(conn, "relief_forgiven") if d[0] == __import__("db.life_deeds", fromlist=["x"]).relief_id(
        heir, lh, w_ord, True)]
    check("1i2 a forgiven relief mints ONE relief_forgiven deed, the liege its actor, the heir 'heir'",
          len(rf) == 1 and rf[0][2].get(lh) == "actor" and rf[0][2].get(heir) == "heir", str(rf))
    check("1i a forgiven relief moves no coin and stores no debt",
          res["forgiven"] and res["paid_d"] == 0 and chest(conn, tid) == relief + 50 and chest(conn, lt) == 100
          and tid not in (st.get("relief_due") or {}) and total_coin(conn) == before, str(res))

    # ---- 1j the temperament gate itself, deterministic: dial the values
    check("1j should_forgive_relief: a compassionate, ungreedy liege forgives a stranger; a greedy one does not",
          fd.should_forgive_relief(conn, lh, heir, vals={"compassion": 90, "greed": 0})
          and not fd.should_forgive_relief(conn, lh, heir, vals={"compassion": 90, "greed": 40})
          and not fd.should_forgive_relief(conn, lh, heir, vals={"compassion": 10, "greed": 0})
          and not fd.should_forgive_relief(conn, lh, lh, vals={"compassion": 90, "greed": 0}))

    # ---- 1k the heir who IS the liege owes himself nothing
    st = fe._load_state(conn)
    res = fd.levy_relief(conn, tid, lh, w_ord, state=st, forgive=False)
    check("1k an heir who is already the liege owes nothing", res["relief_d"] == 0 and res["paid_d"] == 0, str(res))

    # ---- 2 a Duke's heir pays 3 months of the tribute his title sends up
    dukes = []
    for tid, tier, h, lt, lh in cands:
        if tier != "Duke":
            continue
        heir = heir_of(conn, h, tid)
        if heir and heir != pid and heir != lh:
            dukes.append((tid, h, lt, lh, heir))
    check("0b the world offers a Duke title with a liege and a living heir", bool(dukes))
    if dukes:
        tid, h, lt, lh, heir = dukes[0]
        st = fe._load_state(conn)
        st["npc_intake"] = dict(st.get("npc_intake") or {})
        st["npc_intake"][tid] = 4000
        monthly = int(round(4000 * fd.fm.TRIBUTE_UP_PCT))
        want = fd.RELIEF_MONTHS * monthly
        check("2a a Duke's relief is 3 x the monthly tribute he sends up (npc_intake x TRIBUTE_UP_PCT)",
              fd.relief_amount(conn, tid, state=st) == want and want > 0, str((fd.relief_amount(conn, tid, state=st), want)))
        set_chest(conn, tid, want + 10)
        set_chest(conn, lt, 0)
        before = total_coin(conn)
        res = fd.levy_relief(conn, tid, heir, w_ord, state=st, forgive=False)
        check("2b the Duke's heir pays it into the King's chest, title -> title, coin conserved",
              res["paid_d"] == want and chest(conn, lt) == want and chest(conn, tid) == 10
              and total_coin(conn) == before, str(res))

    # ---- 2c a King (no liege) pays nothing
    kings = [(tid, h) for tid, h in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode {tier: 'King'}) "
                                              "RETURN t.id, c.id ORDER BY t.id")
             if lieges.title_liege(conn, tid) is None]
    check("0c the world has a King title with no liege", bool(kings))
    if kings:
        ktid, kh = kings[0]
        kheir = heir_of(conn, kh, ktid) or pid
        set_chest(conn, ktid, 5000)
        st = fe._load_state(conn)
        before = total_coin(conn)
        res = fd.levy_relief(conn, ktid, kheir, w_ord, state=st, forgive=False)
        check("2c a King's heir owes no relief: no coin moves, no debt",
              res["relief_d"] == 0 and res["paid_d"] == 0 and chest(conn, ktid) == 5000
              and ktid not in (st.get("relief_due") or {}) and total_coin(conn) == before, str(res))

    # ---- 2d a grant / conquest (titles.transfer) levies nothing: only the succession hook calls feudal_dues
    from db import titles
    gt = next((c for c in cands if c[1] == "Count" and c[0] not in {x[0] for x in counts[:3]}), None)
    if gt:
        tid, tier, h, lt, lh = gt
        taker = next((c[0] for c in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
                                               "AND NOT 'Player' IN c.roles AND c.id <> $h "
                                               "RETURN c.id ORDER BY c.id LIMIT 3", {"h": h})), None)
        set_chest(conn, tid, 9000)
        set_chest(conn, lt, 0)
        st0 = fe._load_state(conn)
        before = total_coin(conn)
        titles.transfer(conn, tid, taker, "grant", w_ord)
        st1 = fe._load_state(conn)
        check("2d a grant through titles.transfer levies no relief: chests unmoved, no relief_due, coin unchanged",
              chest(conn, tid) == 9000 and chest(conn, lt) == 0
              and (st1.get("relief_due") or {}) == (st0.get("relief_due") or {}) and total_coin(conn) == before,
              f"{chest(conn, tid)} {chest(conn, lt)}")

    # ---- 1l THE REAL DOOR: death_engine.kill on a Count with an heir
    _relief_door(conn, fd, fe, lieges, pid, w_ord, cands, used={c[0] for c in counts[:3]})


def _relief_door(conn, fd, fe, lieges, pid, w_ord, cands, used):
    from db import death_engine as de
    door = None
    for tid, tier, h, lt, lh in cands:
        if tier != "Count" or tid in used or lieges.holder_of(conn, tid) != h:
            continue
        if sole_titled_heir_count(conn, h) != 1:        # one title: one succession, one relief
            continue
        heir = heir_of(conn, h, tid)
        if not heir or heir == pid or heir == lh or sole_titled_heir_count(conn, heir) != 0:
            continue
        if fd.relief_amount(conn, tid) <= 0:
            continue
        door = (tid, h, lt, lh, heir)
        break
    if door is None:
        check("1l a Count dies by kill() with an heir (the real door)", False,
              "no Count holding only that title with a landless heir in this world")
        return
    tid, h, lt, lh, heir = door
    relief = fd.relief_amount(conn, tid)
    # the liege must not forgive: pin the temperament gate (the death hook calls it with no override)
    real = fd.should_forgive_relief
    fd.should_forgive_relief = lambda *a, **k: False
    try:
        set_chest(conn, tid, relief + 400)
        set_chest(conn, lt, 250)
        st = fe._load_state(conn)
        st.pop("relief_due", None)
        fe._save_state(conn, st)
        lt_before = chest(conn, lt)
        res = de.kill(conn, h, "natural")
    finally:
        fd.should_forgive_relief = real
    ok_kill = bool(res) and any(s["title_id"] == tid and s["successor_id"] == heir for s in res.get("successions") or [])
    check("1l kill() on the Count passes his title to the heir the line named (the real door)", ok_kill,
          str(res.get("successions") if res else res))
    if not ok_kill:
        return
    # the estate may carry coin to the heir, but the title chest -> liege chest move is exactly the relief
    check("1m the real door levied relief: the liege's chest gained 3 months of the render, the title's lost it",
          chest(conn, lt) - lt_before == relief and chest(conn, tid) == 400, str((chest(conn, lt) - lt_before, relief, chest(conn, tid))))
    st = fe._load_state(conn)
    check("1n a covered relief leaves no relief_due behind", tid not in (st.get("relief_due") or {}), str(st.get("relief_due")))


# --------------------------------------------------------------------------- 4 ask_aid

def _lord_with_vassals(conn, fd, lieges, pid, want=2, exclude=()):
    best = None
    for (cid,) in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                             "WHERE coalesce(c.is_dead,false)=false RETURN DISTINCT c.id ORDER BY c.id"):
        if cid == pid or cid in exclude:
            continue
        vs = fd._direct_vassal_titles(conn, cid)
        if len(vs) >= want and (best is None or len(vs) > best[1]):
            best = (cid, len(vs))
    return best[0] if best else None


def _aids(conn, fd, fe, lieges, purse, pid, w_ord):
    from db import ruler_ai, wages_pay
    lord = _lord_with_vassals(conn, fd, lieges, pid, want=2)
    check("0d the world has an NPC lord with at least two direct vassal titles", lord is not None)
    if lord is None:
        return
    top = lieges.top_title(conn, lord)
    vs = fd._direct_vassal_titles(conn, lord)
    # Reset every other aid footprint for this lord's key; compute reserves the way ask_aid will
    st = fe._load_state(conn)
    titles, lm, _dem = fe._bulk_world(conn)
    strengths = ruler_ai.realm_strengths(titles, lm)
    reserves = {vt: fd._vassal_reserve(conn, vt, tier, hold, st, strengths) for vt, tier, hold in vs}

    rich_tid, poor_tid = vs[0][0], vs[1][0]
    extra = 1000 + 7 * 13                                   # an awkward excess so rounding is exercised
    set_chest(conn, rich_tid, reserves[rich_tid] + extra)
    set_chest(conn, poor_tid, reserves[poor_tid])           # exactly AT reserve: pays 0
    for vt, _tier, _h in vs[2:]:
        set_chest(conn, vt, 0)                              # under reserve (or reserve 0): pays 0
    set_chest(conn, top, 500)

    # household: wage-earners as the helper sees them, plus a seated councillor if the lord has too few
    wages = fd._household_and_council_wages(conn, lord, top, st)
    if len(wages) < 2:
        vholders = {h for _v, _t, h in vs}
        pool = [r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
                                         "AND NOT 'Player' IN c.roles AND c.id <> $l "
                                         "AND coalesce(c.council_of,'') = '' RETURN c.id ORDER BY c.id LIMIT 40",
                                   {"l": lord}) if r[0] not in vholders and r[0] not in wages]
        for cid in pool[: 2 - len(wages)]:
            conn.execute("MATCH (c:Character {id: $i}) SET c.council_of = $l", {"i": cid, "l": lord})
        wages = fd._household_and_council_wages(conn, lord, top, st)
    check("0e the lord has at least two wage-earning household/council members", len(wages) >= 2, str(wages))
    if len(wages) < 2:
        return
    members = sorted(wages)
    vholder_set = {h for _v, _t, h in vs}
    giver, edge = members[0], members[1]
    for cid in members:
        set_purse(conn, cid, 0)
    set_purse(conn, giver, fd.AID_WAGE_MONTHS * wages[giver] + 3000)
    set_purse(conn, edge, fd.AID_WAGE_MONTHS * wages[edge])          # exactly 6 months: gives 0
    overlap = (giver in vholder_set) or (edge in vholder_set)        # a vassal's own purse is untouched anyway

    want_v = int(round(extra * fd.AID_SHARE))
    want_h = int(round(3000 * fd.AID_GIFT_SHARE))
    chests0 = {vt: chest(conn, vt) for vt, _t, _h in vs}
    giver0, edge0, top0 = purse.balance(conn, ("char", giver)), purse.balance(conn, ("char", edge)), chest(conn, top)
    before = total_coin(conn)
    key = f"probe_aid|{lord}|1"
    res = fd.ask_aid(conn, lord, "knighting", key, w_ord)
    after = total_coin(conn)
    check("4a ask_aid succeeds and lands in the lord's TOP title", res.get("ok") and res.get("title_id") == top, str(res))
    ad = [d for d in deed_rows(conn, "aid_asked") if d[2].get(lord) == "actor"
          and "what:the heir's knighting" in d[1]]
    check("4a2 a levied aid mints ONE aid_asked deed, the lord its actor, the occasion a noun phrase", len(ad) == 1, str(ad))
    w0 = len(word_events(conn, "aid_asked"))
    fd._aid_deed(conn, lord, "knighting", w_ord, [(rich_tid, 50)], [], {rich_tid: pid})
    check("4a3 a player asked for the aid gets a LETTER (word event), not a toast",
          len(word_events(conn, "aid_asked")) == w0 + 1, f"{w0} -> {len(word_events(conn, 'aid_asked'))}")
    check("4b the vassal above its reserve pays exactly 10% of (chest - reserve)",
          chests0[rich_tid] - chest(conn, rich_tid) == want_v and want_v > 0
          and dict(res["vassals"]).get(rich_tid) == want_v, str((chests0[rich_tid] - chest(conn, rich_tid), want_v, res.get("vassals"))))
    check("4c a vassal AT its reserve pays 0 (and so do those under it)",
          chest(conn, poor_tid) == chests0[poor_tid]
          and all(chest(conn, vt) == chests0[vt] for vt, _t, _h in vs if vt != rich_tid), str(res.get("vassals")))
    check("4d a household member over 6 months' wage gives 10% of the excess",
          purse.balance(conn, ("char", giver)) == giver0 - want_h and dict(res["household"]).get(giver) == want_h
          and want_h > 0, str((giver0, purse.balance(conn, ("char", giver)), want_h, res.get("household"))))
    check("4e a member at exactly 6 months' wage gives nothing",
          purse.balance(conn, ("char", edge)) == edge0 and edge not in dict(res["household"]), str(res.get("household")))
    check("4f the lord's chest gained exactly the vassals' and the household's share; the result adds up",
          chest(conn, top) - top0 == res["total_d"] == res["vassal_d"] + res["household_d"]
          and res["vassal_d"] >= want_v and res["household_d"] >= want_h,
          str((chest(conn, top) - top0, res["total_d"], res["vassal_d"], res["household_d"])))
    check("3c coin is conserved by the aid", before == after, f"{before} -> {after}")
    st2 = fe._load_state(conn)
    check("4g the occasion is recorded in aids_asked", key in (st2.get("aids_asked") or {})
          and st2["aids_asked"][key].get("total_d") == res["total_d"], str((st2.get("aids_asked") or {}).get(key)))

    # asking the same key twice takes nothing
    # (refill the rich vassal so a second levy WOULD have something to take)
    set_chest(conn, rich_tid, reserves[rich_tid] + extra)
    snap = {vt: chest(conn, vt) for vt, _t, _h in vs}
    snap_top, snap_giver, before = chest(conn, top), purse.balance(conn, ("char", giver)), total_coin(conn)
    res2 = fd.ask_aid(conn, lord, "knighting", key, w_ord)
    check("4h the same occasion key asked twice takes nothing the second time",
          not res2.get("ok") and res2.get("reason") == "already_asked" and res2.get("total_d") == 0
          and all(chest(conn, vt) == snap[vt] for vt in snap) and chest(conn, top) == snap_top
          and purse.balance(conn, ("char", giver)) == snap_giver and total_coin(conn) == before, str(res2))

    # a different key is a different occasion
    res3 = fd.ask_aid(conn, lord, "knighting", f"probe_aid|{lord}|2", w_ord)
    check("4i a different occasion key is asked afresh", res3.get("ok") and res3["total_d"] > 0, str(res3))

    # the temperament gate, deterministic: greed >= 30 always asks, a kind soul rarely
    greedy = {"greed": 40, "compassion": 0}
    kind = {"greed": 0, "compassion": 90}
    keys = [f"gate|{i}" for i in range(400)]
    kind_rate = sum(fd.should_ask_aid(conn, lord, k, vals=kind) for k in keys) / len(keys)
    mid_rate = sum(fd.should_ask_aid(conn, lord, k, vals={"greed": 10, "compassion": 10}) for k in keys) / len(keys)
    check("4j should_ask_aid: a greedy lord always asks, a compassionate one rarely, an even one usually",
          all(fd.should_ask_aid(conn, lord, k, vals=greedy) for k in keys[:50])
          and abs(kind_rate - fd.AID_RARE_P) < 0.06 and abs(mid_rate - fd.AID_BASE_P) < 0.07,
          f"{kind_rate} {mid_rate}")
    check("4k a lord with no title cannot ask", not fd.ask_aid(conn, "no_such_soul", "knighting", "k|x", w_ord)["ok"])


# --------------------------------------------------------------------------- 5a wedding aid

def _wedding(conn, fd, fe, lieges, purse, pid, w_ord):
    from db import ruler_ai
    # a ruler with direct vassals and daughters; the eldest daughter never wed
    pick = None
    for (cid,) in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                             "WHERE coalesce(c.is_dead,false)=false RETURN DISTINCT c.id ORDER BY c.id"):
        if cid == pid or not fd._direct_vassal_titles(conn, cid):
            continue
        ds = rows(conn, "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(d:Character) "
                        "WHERE coalesce(d.gender,'')='Female' AND coalesce(d.is_dead,false)=false "
                        "RETURN d.id ORDER BY d.dob ASC, d.id ASC", {"p": cid})
        if len(ds) >= 2:
            pick = (cid, [r[0] for r in ds])
            break
    check("0f the world has a ruler with direct vassals and two living daughters", pick is not None)
    if pick is None:
        return
    payer, daughters = pick
    eldest, younger = daughters[0], daughters[1]
    # make the story clean: neither daughter is married or widowed
    for d in (eldest, younger):
        for q in ("MATCH (a:Character {id: $d})-[r:MARRIED_TO]->(b:Character) DELETE r",
                  "MATCH (a:Character)-[r:MARRIED_TO]->(b:Character {id: $d}) DELETE r",
                  "MATCH (a:Character {id: $d})-[r:WIDOW_OF]->(b:Character) DELETE r"):
            try:
                conn.execute(q, {"d": d})
            except Exception:
                pass
    groom = next(r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
                                          "AND c.gender='Male' AND c.id <> $p RETURN c.id ORDER BY c.id LIMIT 1", {"p": payer}))
    groom2 = next(r[0] for r in rows(conn, "MATCH (c:Character) WHERE coalesce(c.is_dead,false)=false "
                                           "AND c.gender='Male' AND c.id <> $p AND c.id <> $g RETURN c.id ORDER BY c.id LIMIT 1",
                                     {"p": payer, "g": groom}))
    top = lieges.top_title(conn, payer)
    vs = fd._direct_vassal_titles(conn, payer)
    st = fe._load_state(conn)
    titles, lm, _d = fe._bulk_world(conn)
    strengths = ruler_ai.realm_strengths(titles, lm)
    vt0, tier0, h0 = vs[0]
    set_chest(conn, vt0, fd._vassal_reserve(conn, vt0, tier0, h0, st, strengths) + 5000)
    set_chest(conn, top, 100)
    st.pop("wed_daughters", None)
    st["aids_asked"] = {k: v for k, v in (st.get("aids_asked") or {}).items() if not k.startswith(f"aid_marry|{payer}|")}
    fe._save_state(conn, st)

    top0 = chest(conn, top)
    # ---- 5g a generous lord (should_ask_aid False) asks no wedding aid; the wedding is still recorded
    _real = fd.should_ask_aid
    fd.should_ask_aid = lambda *a, **k: False
    try:
        before = total_coin(conn)
        rg = fd.on_wedding_aid(conn, payer, eldest, groom, w_ord)
    finally:
        fd.should_ask_aid = _real
    st = fe._load_state(conn)
    check("5g a lord whose temper declines asks no wedding aid: no coin moves, nothing keyed",
          not rg.get("ok") and rg.get("reason") == "declined_by_temper" and chest(conn, top) == top0
          and total_coin(conn) == before and f"aid_marry|{payer}|{eldest}" not in (st.get("aids_asked") or {}),
          str(rg))
    st.pop("wed_daughters", None)
    fe._save_state(conn, st)
    # ---- 5h the PLAYER's daughter's wedding levies nothing on his vassals or household
    _q = fd._is_eldest_daughter_first_marriage
    fd._is_eldest_daughter_first_marriage = lambda *a, **k: True
    try:
        ptop = lieges.top_title(conn, pid)
        p0 = chest(conn, ptop) if ptop else 0
        pv = fd._direct_vassal_titles(conn, pid)
        for vt, vtier, vh in pv:
            set_chest(conn, vt, 50000)
        vch = {vt: chest(conn, vt) for vt, _t, _h in pv}
        before = total_coin(conn)
        rp = fd.on_wedding_aid(conn, pid, younger, groom, w_ord)
        rr = fd.on_ransom_aid(conn, pid, w_ord, day=w_ord)
    finally:
        fd._is_eldest_daughter_first_marriage = _q
    st = fe._load_state(conn)
    check("5h the player's own daughter's wedding and ransom levy nothing: they wait for his chip",
          not rp.get("ok") and rp.get("reason") == "player_asks_by_chip"
          and rr.get("reason") in ("player_asks_by_chip", "not_ruler")
          and total_coin(conn) == before and (not ptop or chest(conn, ptop) == p0)
          and all(chest(conn, vt) == c for vt, c in vch.items())
          and f"aid_marry|{pid}|{younger}" not in (st.get("aids_asked") or {}), f"{rp} {rr}")
    check("5i ... yet the wedding is still recorded in wed_daughters", younger in (st.get("wed_daughters") or {}))
    st.pop("wed_daughters", None)
    fe._save_state(conn, st)
    top0 = chest(conn, top)
    # a younger daughter's wedding first: not the eldest, no aid, and she is noted as wed
    r1 = fd.on_wedding_aid(conn, payer, younger, groom, w_ord)
    st = fe._load_state(conn)
    check("5a a YOUNGER daughter's wedding asks no aid", not r1.get("ok") and chest(conn, top) == top0
          and not any(k.startswith(f"aid_marry|{payer}|") for k in (st.get("aids_asked") or {})), str(r1))

    before = total_coin(conn)
    fd.should_ask_aid = lambda *a, **k: True          # (the temper roll is its own check, 4j; 5g covers a decline)
    try:
        r2 = fd.on_wedding_aid(conn, payer, eldest, groom, w_ord)
    finally:
        fd.should_ask_aid = _real
    after = total_coin(conn)
    st = fe._load_state(conn)
    key = f"aid_marry|{payer}|{eldest}"
    check("5b the ELDEST daughter's first marriage asks the aid: keyed aid_marry|payer|bride, into the payer's top title",
          r2.get("ok") and r2.get("total_d", 0) > 0 and key in (st.get("aids_asked") or {})
          and chest(conn, top) - top0 == r2["total_d"], str(r2))
    check("3d coin is conserved by the wedding aid", before == after, f"{before} -> {after}")

    top1 = chest(conn, top)
    set_chest(conn, vt0, chest(conn, vt0) + 5000)
    r3 = fd.on_wedding_aid(conn, payer, eldest, groom, w_ord)
    check("5c the same wedding fires the aid only once", not r3.get("ok") and chest(conn, top) == top1, str(r3))
    r4 = fd.on_wedding_aid(conn, payer, eldest, groom2, w_ord)
    check("5d the eldest daughter's SECOND marriage (another groom) asks nothing",
          not r4.get("ok") and chest(conn, top) == top1, str(r4))
    # a daughter who was married before (still in kin-order eldest of ANOTHER payer) is not 'first'
    st = fe._load_state(conn)
    check("5e a bride who is nobody's daughter of the payer asks nothing",
          not fd._is_eldest_daughter_first_marriage(conn, payer, groom, groom2, st), "a man as bride")


# --------------------------------------------------------------------------- 5f ransom aid

def _ransom(conn, fd, fe, lieges, purse, pid, w_ord):
    from db import dungeon, ruler_ai
    lord = _lord_with_vassals(conn, fd, lieges, pid, want=1)
    # not a lord already used with a spent key; any is fine - keys are per-capture-day
    check("0g the world has an NPC lord with a direct vassal for the ransom", lord is not None)
    if lord is None:
        return
    top = lieges.top_title(conn, lord)
    captor_top = next((r[0] for r in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                                  "WHERE c.id <> $l AND NOT 'Player' IN c.roles "
                                                  "RETURN t.id ORDER BY t.id", {"l": lord})
                       if lieges.holder_of(conn, r[0]) not in (lord, None)), None)
    if captor_top is None:
        check("5f a captor title exists", False)
        return
    vs = fd._direct_vassal_titles(conn, lord)
    st = fe._load_state(conn)
    titles, lm, _d = fe._bulk_world(conn)
    strengths = ruler_ai.realm_strengths(titles, lm)
    vt0, tier0, h0 = vs[0]
    set_chest(conn, vt0, fd._vassal_reserve(conn, vt0, tier0, h0, st, strengths) + 4000)
    set_chest(conn, top, 0)                                  # his own chest is EMPTY at capture
    day = int(w_ord)
    _real = fd.should_ask_aid
    fd.should_ask_aid = lambda *a, **k: True  # (the temper roll is its own check, 4j)
    try:
        before = total_coin(conn)
        got = dungeon.capture(conn, lord, captor_top, day, "probe")
        after = total_coin(conn)
        st = fe._load_state(conn)
        key = f"aid_ransom|{lord}|{day}"
        asked = (st.get("aids_asked") or {}).get(key)
        check("5f capture of a titled ruler asks the ransom aid at once, under aid_ransom|cid|captivity_day, "
              "though his own chest is empty", bool(got) and asked is not None and asked.get("occasion") == "ransom"
              and chest(conn, top) == asked.get("total_d") > 0, str((got, asked, chest(conn, top))))
        check("3e coin is conserved by the ransom aid", before == after, f"{before} -> {after}")
        rec = (dungeon.load_state(conn).get("p") or {}).get(lord) or {}
        check("5g the captivity's 'since' is that same day, so the ransom fate's key is the capture's key",
              int(rec.get("since") or -1) == day, str(rec.get("since")))
        # the ransom fate re-asks with key aid_ransom|cid|since: it must take nothing
        set_chest(conn, vt0, chest(conn, vt0) + 4000)
        top1, v1, before = chest(conn, top), chest(conn, vt0), total_coin(conn)
        again = fd.on_ransom_aid(conn, lord, int(rec.get("since") or day), day=day + 9)
        check("5h _fate_ransom's ask (same key, later day) takes nothing: the ransom aid is never asked twice",
              not again.get("ok") and again.get("reason") == "already_asked"
              and chest(conn, top) == top1 and chest(conn, vt0) == v1 and total_coin(conn) == before, str(again))
    finally:
        fd.should_ask_aid = _real
    check("5i a man with no title raises no ransom aid",
          not fd.on_ransom_aid(conn, "no_such_soul", day, day=day).get("ok"))


# --------------------------------------------------------------------------- 6 coming of age

def _coming_of_age(conn, fd, fe, lieges, pid, w_ord):
    from db import death_engine as de
    today = datetime.date.fromordinal(w_ord)
    pick = None
    for (cid,) in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(:TitleNode) "
                             "WHERE coalesce(c.is_dead,false)=false RETURN DISTINCT c.id ORDER BY c.id"):
        if cid == pid:
            continue
        top = lieges.top_title(conn, cid)
        kids = rows(conn, "MATCH (:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
                          "WHERE coalesce(k.is_dead,false)=false RETURN k.id ORDER BY k.id", {"p": cid})
        if len(kids) != 1:
            continue
        law = rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.succession_law,'')", {"t": top})[0][0]
        line = de.line_of_succession(conn, cid, law)
        if line and line[0] == kids[0][0]:
            if pick is None:
                pick = (cid, kids[0][0])
            if fd._direct_vassal_titles(conn, cid):         # prefer a lord who has vassals to ask (6f)
                pick = (cid, kids[0][0])
                break
    check("0h the world has an NPC lord with exactly one living child, who is his heir", pick is not None)
    if pick is None:
        return
    lord, heir = pick

    def dob_for(age):
        try:
            return today.replace(year=today.year - age)
        except ValueError:                                   # 29 Feb
            return (today - datetime.timedelta(days=1)).replace(year=today.year - age)

    def due_for(age):
        conn.execute("MATCH (c:Character {id: $i}) SET c.dob = $d", {"i": heir, "d": dob_for(age)})
        st = fe._load_state(conn)
        st["aids_asked"] = {k: v for k, v in (st.get("aids_asked") or {}).items()
                            if not k.startswith(f"aid_heir|{lord}|")}
        return [d for d in fd.aid_occasions_due(conn, w_ord, st) if d["lord_cid"] == lord], st

    d16, st16 = due_for(16)
    check("6a a lord whose principal heir is exactly 16 is due, with the keyed knighting occasion",
          len(d16) == 1 and d16[0]["heir_cid"] == heir and d16[0]["occasion"] == "knighting"
          and d16[0]["key"] == f"aid_heir|{lord}|{heir}" and d16[0]["title_id"] == lieges.top_title(conn, lord), str(d16))
    check("6b ...not at 15", due_for(15)[0] == [])
    check("6c ...and not at 17", due_for(17)[0] == [])
    d16, st16 = due_for(16)
    st16.setdefault("aids_asked", {})[f"aid_heir|{lord}|{heir}"] = {"done": True}
    check("6d an occasion already asked is not due again",
          [d for d in fd.aid_occasions_due(conn, w_ord, st16) if d["lord_cid"] == lord] == [])
    # and the player's own lordship is never listed (his dubbing goes through ask_aid by the UI)
    check("6e the player is never in the NPC coming-of-age list",
          all(d["lord_cid"] != pid for d in fd.aid_occasions_due(conn, w_ord, st16)))

    # ---- 6f the monthly account asks an NPC lord's coming-of-age aid ONCE
    from db import ruler_ai
    d16, st16 = due_for(16)
    top = lieges.top_title(conn, lord)
    vs = fd._direct_vassal_titles(conn, lord)
    if vs:
        titles, lm, _d = fe._bulk_world(conn)
        strengths = ruler_ai.realm_strengths(titles, lm)
        vt0, tier0, h0 = vs[0]
        set_chest(conn, vt0, fd._vassal_reserve(conn, vt0, tier0, h0, st16, strengths) + 5000)
        set_chest(conn, top, 100)
    key = f"aid_heir|{lord}|{heir}"
    _real = fd.should_ask_aid
    fd.should_ask_aid = lambda *a, **k: True          # (the temper roll is its own check, 4j)
    try:
        t0 = chest(conn, top)
        fe._feudal_monthly_duties(conn, st16, None, today, w_ord)
        t1 = chest(conn, top)
        if vs:
            set_chest(conn, vt0, chest(conn, vt0) + 5000)
        fe._feudal_monthly_duties(conn, st16, None, today + datetime.timedelta(days=31), w_ord + 31)
        t2 = chest(conn, top)
    finally:
        fd.should_ask_aid = _real
    check("6f an NPC lord whose heir turned 16 asks the knighting aid through the monthly account",
          key in (st16.get("aids_asked") or {}) and (t1 > t0 or not vs), f"{t0} -> {t1}")
    check("6g ... once: the next month asks nothing more", t2 == t1, f"{t1} -> {t2}")


if __name__ == "__main__":
    sys.exit(main())
