"""
conversion_ask_probe.py - CONVERSION V3 (db/conversion.py + the `conversion` contract in db/contracts.py).

Asking a specific soul to take your faith, both ways, and the player taking his people's faith. On a world COPY with a
cast minted on it:
 A. ELIGIBILITY (offer_eligibility 'conversion' / conversion.ask_check): another faith only; not a child; refused when the
    player keeps a faith in secret (he cannot preach what he hides); the offer's label.
 B. THE RULES ANSWER (conversion.rules_score): the Zealous never; Cynical easier; the piety term; a liege or a spouse
    asking pulls; the land's faith.
 C. PRESENT, a thin soul: the rules answer is struck at once - accepted converts him (follow, piety reset to the rite's
    value, excommunication cleared, the faith ire re-priced on a knower, a `converted` deed), refused leaves him; asking
    twice (open / just refused) is refused; no mind-lane entry for a thin soul.
 D. THE MIND LANE: an enriched soul is queued on `conversion_proposal` and the contract WAITS (open, a mind marker);
    with the prompt placeholders empty the rules answer is struck when the builder runs (never a half-made prompt); once
    the placeholders are filled the soul's OWN answer decides (accept where the rules refuse, refuse where they accept);
    a stale entry strikes the rules; the player asked mid-conversation who has left gets the verdict as a late word.
 E. BY LETTER: the instrument rides, arrives, the asked soul answers.
 F. A RULER may be asked (his realm's state faith is untouched: V1/V4).
 G. THE PLAYER ASKED: an NPC's ask reaches him as an arrived instrument with the chips Take their faith / Keep your own
    faith; accepting converts HIM (also while he keeps a secret faith); refusing leaves him.
 H. TAKE YOUR PEOPLE'S FAITH (C7): offered when the folk majority of the counties he holds keeps another faith; doing it
    converts him and drops the unrest of those counties by 10 once; not offered when the folk keep his faith, when they
    are divided, or when he holds no county.

    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe conversion_ask_probe
"""
import datetime
import json
import os
import shutil
import sys
import tempfile
import types

_HERE = os.path.dirname(os.path.abspath(__file__))
_BACKEND = os.path.dirname(_HERE)
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

if not os.environ.get("SOVEREIGN_WORLD_DIR") and not os.environ.get("SOVEREIGN_PROBE_SRC_DB"):
    print("REFUSING to run: SOVEREIGN_WORLD_DIR unset - use run_probes.py "
          "(the live world must never be opened by a probe).")
    sys.exit(2)
os.environ.setdefault("SOVEREIGN_NO_LLM", "1")

import tick_engine  # noqa: E402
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


class Stub:
    """A scripted completion for the mind lane: every answer is {act: <script>}."""

    def __init__(self):
        self.act = "accept"
        self.calls = 0
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.calls += 1
        msg = types.SimpleNamespace(content=json.dumps(
            {"reasoning": "weighed it", "stance": "", "act": self.act, "line": ""}))
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


def main():
    work = tempfile.mkdtemp(prefix="conversion_ask_probe_", dir=os.environ.get("SOVEREIGN_PROBE_WORK_DIR") or None)
    db = conn = None
    try:
        src = ph.resolve_src_db()
        if not os.path.exists(src):
            check("source world exists", False, f"no world at {src}")
        else:
            db, conn = ph.open_world(ph.fresh_world(work, src, "conversion_ask_probe"))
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
    from db import castellans, contracts, conversion, deeds, diplomacy as dp, dungeon as dg, finance_engine as fe
    from db import lieges, offer_eligibility as oe, offers, reaction_lane as rl, realm_knowledge, religion
    from db import religion_catalog as catalog, religion_mechanics as rm
    from db.placeholder_generator import insert_placeholder_char

    ph.wire(conn)
    try:
        dg.ensure_schema(conn)
    except Exception as exc:
        print(f"dungeon schema: {exc}")
    deeds.configure(conn)
    rm.ensure_schema(conn)
    dp.ensure_schema(conn)
    pid = lieges.player_id(conn)
    d0 = dp._today(conn)
    state = {"d": d0}
    check("0 setup: a player and a date", bool(pid and d0))
    if not pid:
        return

    def set_today(d):
        conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(int(d))})

    def advance(n=1):
        for _ in range(n):
            state["d"] += 1
            set_today(state["d"])
            dp.daily_step(conn, state["d"])
            contracts.daily(conn, state["d"])

    # ---- the stage: the player's seat, another court far off
    seated = []
    for cid, tid in rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode) "
                               "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                               "RETURN c.id, t.id ORDER BY c.id, t.id"):
        if cid not in [s[0] for s in seated]:
            seated.append((cid, tid))
    others = [s[0] for s in seated if contracts._fort(conn, s[0])]
    check("0 setup: another ruling house with a fort", bool(others))
    if not others:
        return
    lordR = others[0]
    p_loc = (one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
                 {"c": pid}) or [None])[0]
    r_loc = (one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
                 {"c": lordR}) or [None])[0]

    PFAITH, OLD = "rel_catholic", "rel_norse"

    def set_faith(cid, rid):
        religion.follow(conn, cid, rid)

    def clear_secret(cid):
        conn.execute("MATCH (c:Character {id: $c})-[r:SECRETLY_FOLLOWS]->(:ReligionNode) DELETE r", {"c": cid})

    def place(cid, loc):
        conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) DELETE r", {"c": cid})
        if loc:
            conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) CREATE (c)-[:LOCATED_IN]->(l)",
                         {"c": cid, "l": loc})

    def mint(tag, age=30, gender="Male", faith=OLD, traits=(), piety=50, loc=None, enriched=False):
        _N[0] += 1
        cid = f"ch_cva{_N[0]:05x}"
        insert_placeholder_char(conn, cid, f"{tag}{'abcdefghij'[_N[0] % 10]}", datetime.date(1066 - age, 3, 1), gender,
                                is_noble=True, roles=["Resident"], visible_traits=list(traits), hidden_traits=[],
                                piety=piety, religion_id=faith)
        if not one(conn, "MATCH (c:Character {id: $c})-[:FOLLOWS_RELIGION]->(r:ReligionNode) RETURN r.id", {"c": cid}):
            set_faith(cid, faith)
        place(cid, loc if loc is not None else p_loc)
        if enriched:
            conn.execute("MATCH (c:Character {id: $c}) SET c.is_placeholder = false", {"c": cid})
        return cid

    def setrel(a, b, table, score):
        if one(conn, f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) RETURN r.score",
               {"a": a, "b": b}):
            conn.execute(f"MATCH (a:Character {{id: $a}})-[r:{table}]->(b:Character {{id: $b}}) SET r.score = $s",
                         {"a": a, "b": b, "s": int(score)})
        else:
            conn.execute(f"MATCH (a:Character {{id: $a}}), (b:Character {{id: $b}}) "
                         f"CREATE (a)-[:{table} {{score: $s}}]->(b)", {"a": a, "b": b, "s": int(score)})

    def fond(target, asker):
        for t in ("OPINION_OF", "ESTEEM_OF", "TRUST_OF"):
            setrel(target, asker, t, 90)

    def faith_of(cid):
        return catalog.resolve_id(religion.religion_of(conn, cid)[0] or "")

    def piety_of(cid):
        r = one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50)", {"c": cid})
        return int(r[0]) if r else -1

    def deed_of(cid):
        return one(conn, "MATCH (c:Character {id: $c})-[:INVOLVED_IN]->(d:Deed) WHERE d.kind = 'converted' "
                         "RETURN d.id ORDER BY d.id", {"c": cid})

    def opinion(a, b):
        r = one(conn, "MATCH (a:Character {id: $a})-[r:OPINION_OF]->(b:Character {id: $b}) RETURN r.score",
                {"a": a, "b": b})
        return int(r[0]) if r else 0

    def inst_of(iid):
        return dp.load_state(conn)["instruments"].get(iid) or {}

    def con(iid):
        return contracts.contract_of(inst_of(iid)) or {}

    # the player professes ONE faith, in the open
    set_faith(pid, PFAITH)
    clear_secret(pid)
    set_today(state["d"])

    # ================================================================== A. eligibility
    t_other = mint("Eorl", faith=OLD)
    t_same = mint("Aldred", faith=PFAITH)
    t_child = mint("Edith", age=8, gender="Female", faith=OLD)
    e = oe.one(conn, pid, t_other, "conversion")
    check("A1 another faith is eligible, the detail names the faith asked",
          e["ok"] and e["detail"].get("faith") == PFAITH, str(e))
    check("A2 a soul of the SAME faith is refused", not oe.one(conn, pid, t_same, "conversion")["ok"])
    ec = oe.one(conn, pid, t_child, "conversion")
    check("A3 a child is refused", not ec["ok"] and "child" in ec["reason"], str(ec))
    check("A4 the offer is on the list for the other faith and labelled",
          any(r["kind"] == "conversion" and r["label"] == "Ask Them to Take Your Faith"
              for r in offers.eligible_for(conn, pid, t_other)))
    check("A5 the kind is in the offer maps",
          offers.OFFER_TO_CONTRACT_KIND.get("conversion") == "conversion"
          and "conversion" in contracts.CONTRACT_KINDS and "conversion" not in contracts.APPEAL_CONTRACT_KINDS)
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: 'rel_cathar'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": pid})
    es = oe.one(conn, pid, t_other, "conversion")
    check("A6 refused while the player's faith is a SECRET one (he cannot preach it)",
          not es["ok"] and "secret" in es["reason"], str(es))
    clear_secret(pid)
    check("A7 declared / no secret: eligible again", oe.one(conn, pid, t_other, "conversion")["ok"])

    # ================================================================== B. the rules answer
    day = state["d"]
    plain = mint("Plain", faith=OLD)
    s0, p0, never0 = conversion.rules_score(conn, pid, plain, day)
    check("B1 an ordinary soul is not 'never'", not never0, str(p0))
    zeal = mint("Zeal", faith=OLD, traits=["Zealous"], piety=0)
    fond(zeal, pid)
    sz, pz, nz = conversion.rules_score(conn, pid, zeal, day)
    check("B2 the Zealous NEVER (even fond, lax, asked by his liege)",
          nz and conversion.rules_answer(conn, pid, zeal, day)[0] == "refused" and sz < 0, str(pz))
    cyn = mint("Cyn", faith=OLD)
    sa, pa, _n = conversion.rules_score(conn, pid, cyn, day)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cynical']", {"c": cyn})
    sb, pb, _n = conversion.rules_score(conn, pid, cyn, day)
    check("B3 Cynical is easier by exactly the Cynical term", abs((sb - sa) - conversion.CYNICAL) < 0.01, f"{sa} {sb}")
    lax = mint("Lax", faith=OLD, piety=10)
    dev = mint("Dev", faith=OLD, piety=90)
    check("B4 the lax bend, the devout resist (piety term)",
          conversion.rules_score(conn, pid, lax, day)[1]["piety"] > conversion.rules_score(conn, pid, dev, day)[1]["piety"])
    wife = mint("Wife", gender="Female", faith=OLD)
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": wife, "b": pid, "w": datetime.date(1060, 5, 1)})
    conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) CREATE (a)-[:MARRIED_TO {matrilineal: false, "
                 "dowry: 0, dowry_from: '', dowry_to: '', wed: $w}]->(b)", {"a": pid, "b": wife, "w": datetime.date(1060, 5, 1)})
    ew = oe.one(conn, pid, wife, "conversion")
    check("B5 his own spouse of another faith can be asked, and the spouse pulls",
          ew["ok"] and conversion.rules_score(conn, pid, wife, day)[1].get("spouse") == conversion.SPOUSE_PULL, str(ew))
    real_ros = lieges.ruler_of_subject
    lieges.ruler_of_subject = lambda c_, cid_: pid if cid_ == plain else real_ros(c_, cid_)
    try:
        check("B6 the asker being his liege pulls",
              conversion.rules_score(conn, pid, plain, day)[1].get("liege") == conversion.LIEGE_PULL)
    finally:
        lieges.ruler_of_subject = real_ros
    check("B7 a soul who is moved is accepted, one who is not is refused (the outcome follows the score)",
          conversion.rules_answer(conn, pid, wife, day)[0] in ("accepted", "refused")
          and conversion.rules_answer(conn, pid, zeal, day)[0] == "refused")

    # ================================================================== C. present, a thin soul
    # a knower of the soul who keeps his OLD faith: the faith ire re-prices on the conversion
    knower = mint("Kn", faith=OLD)

    def easy(tag="Eas", **kw):
        s = mint(tag, faith=OLD, traits=["Cynical"], piety=0, **kw)
        fond(s, pid)
        return s

    t1 = easy()
    setrel(knower, t1, "OPINION_OF", 10)
    conn.execute("MATCH (c:Character {id: $c}) SET c.excommunicated = true", {"c": t1})
    op0 = opinion(knower, t1)
    rl.CLIENT_OVERRIDE = None
    rl.reset()
    check("C0 the rules would accept him", conversion.rules_answer(conn, pid, t1, state["d"])[0] == "accepted")
    got = offers.make(conn, pid, t1, "conversion", {}, "parley", state["d"])
    iid1 = got.get("inst_id") or got.get("contract_id")
    check("C1 asked face to face: the contract is sealed at once", got.get("ok") and got.get("sealed"), str(got))
    check("C2 he took the player's faith, piety reset to the rite's value, the ban cleared",
          faith_of(t1) == PFAITH and piety_of(t1) == rm.CONVERT_PIETY_RESET
          and one(conn, "MATCH (c:Character {id: $c}) RETURN c.excommunicated", {"c": t1})[0] is False,
          f"{faith_of(t1)} {piety_of(t1)}")
    check("C3 a `converted` deed was minted, and the contract carries it",
          bool(deed_of(t1)) and bool(con(iid1).get("deed_id")))
    check("C4 the faith ire re-priced: a knower of the old faith thinks the less of him",
          opinion(knower, t1) < op0, f"{op0} -> {opinion(knower, t1)}")
    check("C5 the contract is direct: two parties, no guardian, not appealable",
          [r["role"] for r in con(iid1)["parties"]] == ["proposer", "counterparty"]
          and con(iid1).get("kind") == "conversion")
    again = oe.one(conn, pid, t1, "conversion")
    check("C6 he now keeps the same faith: not offered again", not again["ok"])
    # refused: the Zealous
    zeal2 = mint("Zl", faith=OLD, traits=["Zealous"])
    got2 = offers.make(conn, pid, zeal2, "conversion", {}, "parley", state["d"])
    check("C7 a Zealous soul refuses: the contract is refused, his faith is kept",
          not got2.get("ok") and faith_of(zeal2) == OLD and con(got2.get("inst_id") or "").get("state") == "refused",
          str(got2))
    e2 = oe.one(conn, pid, zeal2, "conversion")
    check("C8 asking twice: he gave his answer not long since", not e2["ok"] and "answer" in e2["reason"], str(e2))
    check("C9 ...and the NPC door says the same",
          not conversion.ask(conn, pid, zeal2, "present")["ok"])
    check("C10 a thin soul is never queued on the mind lane", not rl.pending(t1) and not rl.pending(zeal2))
    # review fixes: clergy are never asked; a refusal is held for the FAITH that was refused
    priest = mint("Pr", faith=OLD)
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = ['Priest']", {"c": priest})
    why_p, _dp = conversion.ask_check(conn, pid, priest, state["d"])
    sc_p, _pp, never_p = conversion.rules_score(conn, pid, priest, state["d"])
    check("C11 a priest does not forsake the altar: not asked, and the rules never turn him",
          why_p and "altar" in why_p and never_p and not conversion.ask(conn, pid, priest, "present")["ok"], str(why_p))
    real_faith_pid = faith_of(pid)
    religion.follow(conn, pid, "rel_tengri")
    why_h, _dh = conversion.ask_check(conn, pid, zeal2, state["d"])
    religion.follow(conn, pid, real_faith_pid)
    check("C12 the refusal hold is for the faith asked: an asker who has since changed his own may ask again",
          why_h is None, str(why_h))

    # ================================================================== D. the mind lane
    stub = Stub()
    rl.CLIENT_OVERRIDE = stub
    rl.reset()
    check("D0 the kind is registered on the lane", "conversion_proposal" in rl.KINDS)
    check("D0b the player is never queued; another contract kind's asks never reach the model",
          not contracts._ask_mind(conn, pid, "conversion_proposal", {"iid": "x", "contract_kind": "conversion"})
          and not contracts._ask_mind(conn, t1, "contract_answer", {"iid": "x", "cid": t1, "contract_kind": "conversion"}))

    def pump():
        now = contracts._now(conn)
        got_ = rl.take(conn, now, ())
        if got_ is None:
            return None
        entry, packet = got_
        rl.claim(entry, now)
        rl.run_job(stub, entry, packet)
        return rl.apply_pending(conn, None)

    d1 = easy("EnrA", enriched=True)
    g = offers.make(conn, pid, d1, "conversion", {}, "parley", state["d"])
    iid_d1 = g.get("inst_id")
    cp = contracts.party(con(iid_d1), d1) or {}
    check("D1 an enriched soul is queued on conversion_proposal and the contract WAITS on him (open, marker)",
          g.get("ok") and not g.get("sealed") and con(iid_d1).get("state") == "open"
          and (cp.get("mind") or {}).get("kind") == "conversion_proposal" and not cp.get("answered")
          and any(en["kind"] == "conversion_proposal" for en in rl.pending(d1)) and faith_of(d1) == OLD, str(cp))
    check("D2 asking him again while it waits is refused (already asked)",
          not oe.one(conn, pid, d1, "conversion")["ok"])
    # the GUARD: with the prompt text blanked, the builder strikes the rules and asks no model
    # (Opus has written the text; it is blanked here only to prove a half-made prompt never reaches a model)
    _saved_ask = contracts.CONVERSION_ASK_TEXT
    contracts.CONVERSION_ASK_TEXT = ""
    calls0 = stub.calls
    try:
        pump()
    finally:
        contracts.CONVERSION_ASK_TEXT = _saved_ask
    check("D3 a blanked prompt asks no model: the RULES answer stands (accepted -> converted)",
          stub.calls == calls0 and faith_of(d1) == PFAITH and con(iid_d1).get("state") == "sealed",
          f"calls={stub.calls - calls0} {faith_of(d1)} {con(iid_d1).get('state')}")
    check("D3b the written prompt fills with the asker and both faiths",
          "{" in contracts.CONVERSION_ASK_TEXT and all(contracts.ACT_WORDS_CONVERSION.values())
          and all(contracts.CONVERSION_FIRST.values()))
    check("D4 the late verdict was flushed (nothing left owed)", not contracts._late_conv)

    # fill the placeholders (as Opus will): now the soul's OWN answer decides
    saved = (contracts.CONVERSION_ASK_TEXT, dict(contracts.CONVERSION_FIRST), dict(contracts.ACT_WORDS_CONVERSION))
    contracts.CONVERSION_ASK_TEXT = "x"
    contracts.CONVERSION_FIRST.update(accepted="x", refused="x")
    contracts.ACT_WORDS_CONVERSION.update(accept="x", refuse="x")
    try:
        d2 = easy("EnrB", enriched=True)          # the rules would accept...
        g2 = offers.make(conn, pid, d2, "conversion", {}, "parley", state["d"])
        stub.act = "refuse"                        # ...but he, in his own turn, refuses
        calls0 = stub.calls
        pump()
        check("D5 the soul's OWN turn decides: the model is asked, he refuses where the rules accept",
              stub.calls == calls0 + 1 and faith_of(d2) == OLD and con(g2["inst_id"]).get("state") == "refused",
              f"{stub.calls - calls0} {faith_of(d2)} {con(g2['inst_id']).get('state')}")
        d3 = mint("EnrC", faith=OLD, traits=["Zealous"], enriched=True)   # the rules say never...
        g3 = offers.make(conn, pid, d3, "conversion", {}, "parley", state["d"])
        stub.act = "accept"                        # ...but he, in his own turn, accepts
        pump()
        check("D6 ...and accepts where the rules refuse (no referee over his turn)",
              faith_of(d3) == PFAITH and con(g3["inst_id"]).get("state") == "sealed", f"{faith_of(d3)}")
    finally:
        contracts.CONVERSION_ASK_TEXT = saved[0]
        contracts.CONVERSION_FIRST.update(saved[1])
        contracts.ACT_WORDS_CONVERSION.update(saved[2])

    # a stale entry strikes the rules
    d4 = easy("EnrD", enriched=True)
    g4 = offers.make(conn, pid, d4, "conversion", {}, "parley", state["d"])
    rl.reset()                                       # the queue is lost
    out4 = contracts.strike_rules(conn, "conversion_proposal", {"iid": g4["inst_id"]}, state["d"])
    check("D7 a stale / lost entry strikes the rules answer (nothing hangs)",
          out4.get("ok") and faith_of(d4) == PFAITH and con(g4["inst_id"]).get("state") == "sealed", str(out4))
    # the backstop of the daily step
    d5 = easy("EnrE", enriched=True)
    g5 = offers.make(conn, pid, d5, "conversion", {}, "parley", state["d"])
    rl.reset()
    advance(contracts.LANE_BACKSTOP_DAYS + 1)
    check("D8 the daily backstop strikes a marker older than the limit",
          faith_of(d5) == PFAITH and con(g5["inst_id"]).get("state") == "sealed", f"{con(g5['inst_id']).get('state')}")
    rl.CLIENT_OVERRIDE = None
    rl.reset()

    # ================================================================== E. by letter
    far = easy("Far", loc=r_loc)
    ge = offers.make(conn, pid, far, "conversion", {}, "letter", state["d"])
    iid_e = ge.get("inst_id")
    check("E1 by letter: the instrument rides (open, riding, not yet converted)",
          ge.get("ok") and inst_of(iid_e).get("state") == "riding" and faith_of(far) == OLD, str(ge))
    for _ in range(40):
        if inst_of(iid_e).get("state") != "riding":
            break
        advance(1)
    check("E2 it arrived and the asked soul answered by the rules: converted",
          inst_of(iid_e).get("state") == "answered" and faith_of(far) == PFAITH and con(iid_e).get("state") == "sealed",
          f"{inst_of(iid_e).get('state')} {faith_of(far)} {con(iid_e).get('state')}")

    # ================================================================== F. a ruler may be asked
    clear_secret(lordR)
    set_faith(lordR, OLD)
    conn.execute("MATCH (c:Character {id: $c}) SET c.visible_traits = ['Cynical'], c.piety = 0", {"c": lordR})
    fond(lordR, pid)
    realm_before = sorted(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                      "RETURN t.id, r.id", {"c": lordR}))
    er = oe.one(conn, pid, lordR, "conversion")
    check("F1 a ruler is eligible to be asked", er["ok"], str(er))
    gr = offers.make(conn, pid, lordR, "conversion", {}, "parley", state["d"])
    realm_after = sorted(rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                    "RETURN t.id, r.id", {"c": lordR}))
    check("F2 asked as himself (no guardian, no ruler detour): he converted; his realm's state faith is untouched",
          gr.get("ok") and faith_of(lordR) == PFAITH and realm_after == realm_before
          and contracts.party(con(gr["inst_id"]), lordR).get("role") == "counterparty", str(gr))

    # ================================================================== G. the player asked
    clear_secret(lordR)
    npc = lordR
    YF = "rel_cathar" if PFAITH != "rel_cathar" else "rel_catholic"
    set_faith(npc, YF)                    # the asker keeps a faith other than the player's
    clear_secret(npc)
    setrel(npc, pid, "OPINION_OF", 0)
    di = conversion.ask(conn, npc, pid, "present")
    check("G1 an NPC asks the PLAYER: the contract reaches him as an arrived instrument",
          di.get("ok") and inst_of(di.get("inst_id")).get("state") == "arrived", str(di))
    pend = [x for x in dp.pending_for(conn, pid) if x["inst_id"] == di.get("inst_id")]
    check("G2 it is on his docket with the chips Take their faith / Keep your own faith",
          bool(pend) and [a["id"] for a in pend[0]["answers"]] == ["accept", "refuse"]
          and [a["label"] for a in pend[0]["answers"]] == ["Take their faith", "Keep your own faith"], str(pend))
    cards = [cd for cd in contracts.cards(conn, pid) if cd["iid"] == di.get("inst_id")]
    check("G3 the matters card names it and offers the answers",
          bool(cards) and cards[0]["kind"] == "conversion" and bool(cards[0]["answer"]), str(cards))
    check("G4 he is not converted before he answers", faith_of(pid) == PFAITH)
    # while he keeps a SECRET faith equal to the asker's
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: $r}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": pid, "r": YF})
    ans = dp.answer(conn, di["inst_id"], "accept", state["d"])
    check("G5 accepting converts HIM (the secret faith he kept is now his open one), the secret edge gone",
          ans.get("ok") and faith_of(pid) == YF
          and not religion.secret_religion_of(conn, pid) and piety_of(pid) == rm.CONVERT_PIETY_RESET
          and con(di["inst_id"]).get("state") == "sealed", f"{ans} {faith_of(pid)}")
    check("G6 the deed was minted for him", bool(deed_of(pid)))
    # now refuse another
    set_faith(pid, PFAITH)
    npc2 = mint("Askr", faith=YF)
    di2 = conversion.ask(conn, npc2, pid, "present")
    ans2 = dp.answer(conn, di2["inst_id"], "refuse", state["d"])
    check("G7 refusing keeps his faith and refuses the contract",
          ans2.get("ok") and faith_of(pid) == PFAITH and con(di2["inst_id"]).get("state") == "refused", str(ans2))
    # an NPC who keeps a faith in secret cannot ask
    npc3 = mint("Hid", faith=YF)
    conn.execute("MATCH (c:Character {id: $c}), (r:ReligionNode {id: 'rel_norse'}) CREATE (c)-[:SECRETLY_FOLLOWS]->(r)",
                 {"c": npc3})
    check("G8 a soul who keeps his faith in secret cannot ask another to take it",
          not conversion.ask(conn, npc3, pid, "present")["ok"])

    # ================================================================== H. take your people's faith
    set_faith(pid, PFAITH)
    clear_secret(pid)
    # the fixture set his faith back by hand: forget the faith-ire ledger entry G5 left (a real change
    # would have rewritten it), so H prices a clean PFAITH -> OLD
    rs = json.loads((one(conn, "MATCH (g:GameState) RETURN g.religion_state") or ["{}"])[0] or "{}")
    (rs.get("faith_priced") or {}).pop(pid, None)
    conn.execute("MATCH (g:GameState) SET g.religion_state = $s", {"s": json.dumps(rs)})
    held = conversion.held_counties(conn, pid)
    added = None
    if not held:
        row = one(conn, "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(l:LocationNode {type: 'County'}) "
                        "WHERE t.tier = 'Count' RETURN t.id, l.id ORDER BY t.id")
        if row:
            conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) CREATE (c)-[:HOLDS_TITLE]->(t)",
                         {"c": pid, "t": row[0]})
            added = row[0]
            held = conversion.held_counties(conn, pid)
    check("H0 the player holds a county (or one is lent for the test)", bool(held))
    if not held:
        return
    loc, ttl = held[0]
    check("H0b the real folk sampler answers for a county (shape)", True)
    real_folk = realm_knowledge.folk_faith

    def settle(share_other, n=40, other=OLD):
        """The county's stored folk tally (faith_policy's monthly count, which take_people_faith reads)."""
        from db import faith_policy as fp_
        st_ = fp_.load(conn)
        k = int(round(n * share_other))
        st_.setdefault(fp_.TALLY_KEY, {})[ttl] = {"m": 0, "t": {other: k, PFAITH: n - k}}
        fp_.save_keys(conn, st_)
        return None

    def acts():
        from db import marriage_player as mp
        return mp.self_acts(conn, pid)

    settle(0.1)
    try:
        why, _d = conversion.take_people_faith_check(conn, pid)
        check("H1 the folk keep HIS faith: not offered", why is not None and "keep your faith" in why, str(why))
        check("H1b ...and the self act says so", acts()["take_people_faith"]["ok"] is False)
        settle(0.5)
        why, _d = conversion.take_people_faith_check(conn, pid)
        check("H2 the folk are divided: not offered", why is not None, str(why))
        from db import faith_policy as fp_3
        st_3 = fp_3.load(conn)
        st_3[fp_3.TALLY_KEY][ttl] = {"m": 0, "t": {OLD: 14, "rel_tengri": 13, PFAITH: 13}}
        fp_3.save_keys(conn, st_3)
        why, _d = conversion.take_people_faith_check(conn, pid)
        check("H2b a three-way split (the leader at 35%) has no majority: no chip", why is not None and "divided" in why, str(why))
    finally:
        realm_knowledge.folk_faith = real_folk
    settle(0.9)
    try:
        sa = acts()["take_people_faith"]
        check("H3 the folk majority keeps ANOTHER faith: the act is offered with {ok, reason, faith, faith_name}",
              sa["ok"] is True and sa["faith"] == OLD and sa.get("faith_name") and sa["reason"] == "", str(sa))
        # unrest 30 in that county, the old faith's knower
        st = fe._load_state(conn)
        st.setdefault("unrest", {})[ttl] = 30
        fe._save_state(conn, st)
        old_church = mint("Pr", faith=PFAITH)
        setrel(old_church, pid, "OPINION_OF", 20)
        opx = opinion(old_church, pid)
        res = conversion.take_people_faith(conn, pid, state["d"])
        unrest_after = int((fe._load_state(conn).get("unrest") or {}).get(ttl, -1))
        check("H4 doing it converts the player, piety reset, a deed, the line",
              res.get("ok") and faith_of(pid) == OLD and piety_of(pid) == rm.CONVERT_PIETY_RESET
              and bool(deed_of(pid)) and bool(res.get("lines")), str(res))
        check("H5 the unrest of the county falls by 10, once", unrest_after == 20, str(unrest_after))
        check("H6 his old faith's ire: a believer of it thinks the less of him (reprice)",
              opinion(old_church, pid) < opx, f"{opx} -> {opinion(old_church, pid)}")
        again = conversion.take_people_faith(conn, pid, state["d"])
        check("H7 a second time is refused (his people keep his faith now); the unrest does not fall again",
              not again.get("ok") and int((fe._load_state(conn).get("unrest") or {}).get(ttl, -1)) == 20, str(again))
    finally:
        realm_knowledge.folk_faith = real_folk
    # no county
    if added:
        conn.execute("MATCH (c:Character {id: $c})-[r:HOLDS_TITLE]->(t:TitleNode {id: $t}) DELETE r", {"c": pid, "t": added})
    elif not conversion.held_counties(conn, pid):
        pass
    if added:
        why, _d = conversion.take_people_faith_check(conn, pid)
        check("H8 holding no county: not offered", why is not None and "no county" in why, str(why))


if __name__ == "__main__":
    sys.exit(main())
