"""
regency_rule_probe.py - THE REGENT RULES A CHILD LORD'S REALM (user 11-05; db/regency_rule.py).

The PLAYER is made a minor of ten (his dob moved on the world copy); his regent is whoever
regency.regent_of names. Then:

  R  the regency: reason 'minor', a regent who is not the child; the child's seal is REFUSED
     (statecraft_api._regency_refusal, contracts._regency_refusal)
  A  an ALLIANCE OFFER to the child is answered by alliances.alliance_p with the REGENT as the
     receiver (not the child), recorded as decided by the regent; held from the child (no pending
     ask, no letter on his desk)
  B  a MATCH OFFER for the child's kin is answered by the contracts regent path, matches.verdict
     reading the REGENT's regard and temper (decider), recorded; no letter on the child's desk
  C  PEACE TERMS to the child are answered by peace_terms.acceptance with the regent as the
     receiver_ruler; the war ends on accept; terms that would give the crown's land away WAIT
     (not decided, not pending, the war goes on)
  D  a VISIT PROPOSAL to the child is answered by the regent (visits.verdict + _willingness read
     for him), the visit leaves 'proposed', the answer is recorded as the regent's
  E  a RANSOM DEMAND and a CALL TO ARMS are decided by the AI functions with the regent as the
     decider (dungeon.ransom_odds / alliances.call_p)
  F  the EXCLUDED acts wait: a carried succession_clause motion is not enacted and not on the
     docket; a routine motion is enacted as the regent's; a grant-of-land petition motion waits
  G  the REALM ACTS: war_engine._evaluate_realm no longer returns at the player's realm for a
     ward (the regent's temper declares); the regent's host orders are his; the regent SUES for
     peace when the ward's side is beaten (no land in the basket)
  H  the DIGEST: what the regent decided goes to the child as ONE letter from the regent (facts
     only), and the docket's 'regent_decided' lists it; told once
  I  a CAPTIVE lord's regent keeps routine powers only: a routine motion is enacted, a big one
     stays advice; instruments to a captive lord are not decided by the regent
  K  THE REGENT TAKES THE INITIATIVE (11-05): a match for the ward's house, an alliance and a
     war-pact, an envoy (K1-K3: the regent's temper, knowledge and regard decide; lines kept);
     the monthly governance of taxes and works (K4); the petitions heard by the regent, the sale
     of land waiting (K5); the regent's regard in the war pass (K6); the war declared by the
     REGENT in the child's name (K7); a county ceded in a lost war, never the crown (K8)
  J  COMING OF AGE: what waited reaches his docket (the waiting offer is pending again, the
     waiting motion is on the docket), a last digest names the regency's decisions, and the
     regency record is closed

Runs on a COPY of the world:
    backend\\.venv\\Scripts\\python.exe backend\\db\\run_probes.py --probe regency_rule_probe
"""
import datetime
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

import main as m  # noqa: E402  - boots the world copy exactly as uvicorn would

import statecraft_api as sa  # noqa: E402
from db import (alliances, contracts, council_recs, diplomacy as dp, dungeon,  # noqa: E402
                matches, matters, peace_terms as pt, post_engine, regency,
                regency_rule, span_engine, visits)
from db import war_engine as we  # noqa: E402

PASSED, FAILED = [], []


def check(name, cond, detail=""):
    (PASSED if cond else FAILED).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f" - {detail}" if detail and not cond else ""), flush=True)


def rows(q, p=None):
    res = m.conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


conn = m.conn
pid = span_engine.player_id(conn)
today = regency._today(conn)
d0 = today.toordinal()
orig_dob = rows("MATCH (c:Character {id: $p}) RETURN c.dob", {"p": pid})[0][0]


def set_dob(years):
    conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d",
                 {"p": pid, "d": datetime.date(today.year - years, 1, 1)})


def inst_of(iid):
    return dp.load_state(conn)["instruments"].get(iid) or {}


def pending_ids():
    return [x["inst_id"] for x in dp.pending_for(conn, pid)]


def letter_facts(lid):
    """The facts of a digest letter: the drafter lane is switched on for the read (under
    SOVEREIGN_NO_LLM the post folds a draft into its marker body at once)."""
    dl = post_engine.load_letter(conn, lid) if lid else None
    return list(((dl or {}).get("draft") or {}).get("facts") or []), dl


class _LLMLane:
    """Switch the drafter lane on around one call so the facts of a draft can be read."""
    def __enter__(self):
        self.real = post_engine.no_llm
        post_engine.no_llm = lambda: False

    def __exit__(self, *a):
        post_engine.no_llm = self.real


# ------------------------------------------------------------------------------ R
check("R0 the world has a player", bool(pid))
set_dob(10)
reg = regency.regent_of(conn, pid)
if not reg:
    print("FAIL R1 the ten-year-old lord has no regent on this world (cannot run)")
    sys.exit(1)
RC = reg["regent_cid"]
check("R1 a ten-year-old lord has a regent who is not himself, reason 'minor'",
      reg.get("reason") == "minor" and RC and RC != pid, str(reg))
check("R2 regency_rule.rules names the same regent; decider_for gives him",
      (regency_rule.rules(conn) or {}).get("regent_cid") == RC
      and regency_rule.decider_for(conn, pid) == RC
      and regency_rule.decider_for(conn, RC) == RC)
refusal = sa._regency_refusal(conn)
check("R3 the child's seal is refused (statecraft_api and contracts)",
      bool(refusal) and "regent" in refusal.lower()
      and "regent" in str(contracts._regency_refusal(conn, pid) or "").lower(), str(refusal))

# the cast: another ruling house
ctx = we.WarContext(conn, d0)
seated = []
for cid, in rows("MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                 "WHERE coalesce(c.is_dead, false) = false AND NOT 'Player' IN c.roles "
                 "RETURN DISTINCT c.id ORDER BY c.id"):
    if cid != pid and cid != RC:
        seated.append(cid)
sender = next((c for c in seated if alliances.top_of(conn, c)), None)
check("R4 another ruling house exists to write to the child", bool(sender), str(seated[:3]))
my_top = we._player_war_title(conn)[1]
check("R5 the child holds a banner", bool(my_top))

dp.ensure_schema(conn)
DAY = d0 + 1
# the digest cadence is held off so each section can read the log before it goes out
_st, _rr = regency_rule._state(conn)
_rr["last_digest"] = DAY
regency_rule._save(conn, _st, _rr)


def send_to_child(kind, payload, from_cid=sender, from_title="", to_title=""):
    return dp.send(conn, kind, from_cid, pid, payload, DAY, from_title=from_title,
                   to_title=to_title, immediate=True)


# ------------------------------------------------------------------------------ A. alliance
seen = {}
real_alliance_p, real_offer_why, real_consent = (
    alliances.alliance_p, alliances.offer_why, alliances.consent)


def spy_alliance_p(conn_, sender_cid, rec_cid, *a, **k):
    seen["rec"] = rec_cid
    return 1.0                      # the regent would take it: the die can only say yes


alliances.alliance_p = spy_alliance_p
alliances.offer_why = lambda *a, **k: ""
alliances.consent = lambda *a, **k: True
ta = alliances.top_of(conn, sender)
tb = alliances.realm_key(conn, my_top)
sent = send_to_child("alliance_offer", {"ta": ta, "tb": tb, "ask": True, "via": "letter",
                                        "marriage": [], "cover": ""},
                     from_title=ta, to_title=tb)
aid = sent["id"]
a0 = inst_of(aid)
check("A1 the offer reached the child HELD: arrived, flagged, no pending ask, no letter",
      a0.get("state") == "arrived" and a0.get("regent_hold") and aid not in pending_ids()
      and not a0.get("letter_id") and not [l for l in sent.get("letters") or []
                                          if l.get("deliver") == "in"],
      str({k: a0.get(k) for k in ("state", "regent_hold", "letter_id")}))
regency_rule.daily(conn, DAY)
a1 = inst_of(aid)
check("A2 the regent answered it (accepted by alliances.alliance_p with HIM as the receiver)",
      a1.get("answer") == "accept" and seen.get("rec") == RC and seen.get("rec") != pid,
      f"{a1.get('answer')} rec={seen.get('rec')}")
check("A3 recorded as decided by the regent; not pending",
      a1.get("regent_decided") == RC and aid not in pending_ids())
log = regency_rule.pending_log(conn)
check("A4 the decision is a data line under the regent's name",
      any(x["cid"] == RC and "accepted" in x["line"] for x in log), str(log))
alliances.alliance_p, alliances.offer_why, alliances.consent = (
    real_alliance_p, real_offer_why, real_consent)

# ------------------------------------------------------------------------------ B. match
real_verdict = matches.verdict
seen_b = {}


def spy_verdict(conn_, w_, inst_, day_, decider=None):
    seen_b["decider"] = decider
    return "accepted", "", None


try:
    from db import kin as kin_mod
    from db.placeholder_generator import insert_placeholder_char
    fam = list(kin_mod.close_kin(conn, pid))
    # an unwed kinswoman of the child to be asked for, and a suitor of the sender's house
    parents = list(kin_mod.parents_of(conn, pid))

    def mint(cid, name, age, gender, parent):
        insert_placeholder_char(conn, cid, name, datetime.date(today.year - age, 1, 1),
                                gender, is_noble=True, roles=["Resident"])
        if parent:
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (p)-[:IS_PARENT_OF]->(k)", {"p": parent, "k": cid})
            conn.execute("MATCH (p:Character {id: $p}), (k:Character {id: $k}) "
                         "CREATE (k)-[:IS_CHILD_OF]->(p)", {"p": parent, "k": cid})
        return cid

    kinswoman = mint("ch_rr_sis", "Rowena the Ward's Sister", 19, "Female",
                     parents[0] if parents else RC)
    suitor = mint("ch_rr_suitor", "Osric of the Other House", 21, "Male", sender)
    matches.verdict = spy_verdict
    ok_close = kinswoman in set(kin_mod.close_kin(conn, pid))
    res = matches.offer(conn, sender, pid, {"ours": suitor, "theirs": kinswoman}, DAY, "letter")
    mid = res.get("inst_id")
    check("B0 a match for the child's kinswoman was sent to him",
          bool(res.get("ok") and mid), f"{res} close={ok_close}")
    if mid:
        arrive = int(res.get("arrive_day") or DAY)
        for dd in range(DAY, arrive + 3):
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": datetime.date.fromordinal(dd)})
            dp.daily_step(conn, dd)
            contracts.daily(conn, dd)
        mi = inst_of(mid)
        c = contracts.contract_of(mi) or {}
        cp = contracts.party(c, pid) or {}
        check("B1 the regent answered for the child's house (yes), the verdict read HIM",
              cp.get("answered") and cp.get("answer") == "yes" and seen_b.get("decider") == RC,
              f"{cp.get('answered')} {cp.get('answer')} decider={seen_b.get('decider')}")
        check("B2 recorded as decided by the regent; no letter for the child, not pending",
              mi.get("regent_decided") == RC and not mi.get("letter_id")
              and mid not in pending_ids(), str({k: mi.get(k) for k in ("regent_decided", "letter_id")}))
        check("B3 a data line names the match",
              any(x["cid"] == RC and "accepted" in x["line"] for x in regency_rule.pending_log(conn)),
              str(regency_rule.pending_log(conn)[-2:]))
    matches.verdict = real_verdict
except Exception as exc:
    matches.verdict = real_verdict
    check("B match fixture ran", False, f"{type(exc).__name__}: {exc}")

# ------------------------------------------------------------------------------ C. peace
foe_top = next((t for t in we._evaluators(conn)
                if t != my_top and ctx.realm_top(t) != ctx.realm_top(my_top)
                and ctx.ruler_of(t) and ctx.strength(t) > 0), None)
foe_ruler = ctx.ruler_of(foe_top) if foe_top else None
check("C0 a foe realm with a ruler exists", bool(foe_ruler), str(foe_top))
goal = next((t for t in sorted(ctx.members(foe_top))
             if ctx._title.get(t, ("",))[0] == "Count"), foe_top) if foe_top else None
ticket = {"n": 0}


def craft(cb, atk, dfd, score, goal_=None):
    ticket["n"] += 1
    day = d0 - 200 - ticket["n"]
    c = we.WarContext(conn, day)
    wid = we._declare_war(conn, c, cb, atk, dfd,
                          {"goal_title": goal_ or goal, "claimant_cid": foe_ruler}, day, [])
    conn.execute("MATCH (w:WarNode {id: $id}) SET w.status = 'raging', w.score = $s",
                 {"id": wid, "s": score})
    return next(x for x in we.active_wars(conn) if x["id"] == wid)


def war_status(wid):
    return rows("MATCH (w:WarNode {id: $id}) RETURN w.status", {"id": wid})[0][0]


if foe_ruler and goal:
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": my_top})
    conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 50000", {"t": foe_top})
    # C1: the foe is beaten and offers terms; the ward's side (attacker) holds the field
    w1 = craft("cb_border_raid", my_top, foe_top, 30)
    seen_c = {}
    real_acc = pt.acceptance

    def spy_acc(conn_, war_, side_, ruler_, cost_, day_):
        seen_c["ruler"] = ruler_
        return True, ""

    pt.acceptance = spy_acc
    s1 = send_to_child("peace_offer", {"war_id": w1["id"], "sender_side": "defender",
                                       "winner_side": "attacker", "basket": ["gold:20"],
                                       "mode": "terms", "ask": True, "cover": ""},
                       from_cid=foe_ruler, from_title=foe_top, to_title=my_top)
    p1 = s1["id"]
    check("C1 the terms reached the child HELD (no pending ask, no letter)",
          inst_of(p1).get("regent_hold") and p1 not in pending_ids()
          and not inst_of(p1).get("letter_id"))
    regency_rule.daily(conn, DAY)
    check("C2 the regent accepted by peace_terms.acceptance with HIM as the receiver; the war is done",
          inst_of(p1).get("answer") == "accept" and seen_c.get("ruler") == RC
          and war_status(w1["id"]) == "ended", f"{inst_of(p1).get('answer')} {seen_c} {war_status(w1['id'])}")
    check("C3 recorded as the regent's", inst_of(p1).get("regent_decided") == RC)
    pt.acceptance = real_acc
    # C4: terms that would give the crown's title away WAIT
    w2 = craft("cb_succession", foe_top, my_top, 20, goal_=my_top)      # the war is for the CROWN
    s2 = send_to_child("peace_offer", {"war_id": w2["id"], "sender_side": "attacker",
                                       "winner_side": "attacker", "basket": ["main"],
                                       "mode": "terms", "ask": True, "cover": ""},
                       from_cid=foe_ruler, from_title=foe_top, to_title=my_top)
    p2 = s2["id"]
    regency_rule.daily(conn, DAY)
    i2 = inst_of(p2)
    check("C4 a demand for the crown's title is NOT decided: held, waiting, the war goes on",
          i2.get("regent_waits") and not i2.get("regent_decided") and i2.get("state") == "arrived"
          and p2 not in pending_ids() and war_status(w2["id"]) == "raging",
          str({k: i2.get(k) for k in ("regent_waits", "regent_decided", "state")}))
    check("C5 it is on the waiting list",
          any(w["ref"] == p2 for w in regency_rule.waiting(conn)), str(regency_rule.waiting(conn)))
    # G3: the regent SUES when the ward's side is beaten (no land in the basket)
    w3 = craft("cb_border_raid", foe_top, my_top, 60)
    before = len(dp.load_state(conn)["instruments"])
    sid = regency_rule.maybe_sue(conn, w3, DAY)
    sued = inst_of(sid) if sid else {}
    check("G3 the regent sues for peace for a beaten ward, with no land in the basket",
          bool(sid) and sued.get("regent_decided") == RC
          and sued.get("payload", {}).get("sender_side") == "defender"
          and not regency_rule.land_terms(sued["payload"].get("basket")),
          f"{sid} {sued.get('payload')}")
    check("G3b ... and not again inside the cooldown",
          regency_rule.maybe_sue(conn, w3, DAY + 1) is None)
else:
    check("C war fixture", False, "no foe realm")

# ------------------------------------------------------------------------------ D. visit
guest = next((c for c in seated if c != sender), sender)
vid = visits.create(conn, guest, pid, "friendship", d0 + 25, 3, "guest")
seen_d = {}
real_will = visits._willingness


def spy_will(conn_, v_, answerer_):
    seen_d["answerer"] = answerer_
    return real_will(conn_, v_, answerer_)


visits._willingness = spy_will
regency_rule.daily(conn, DAY)
visits._willingness = real_will
v = visits.get(conn, vid)
check("D1 the visit proposed to the child was answered by the regent",
      v and v["state"] != "proposed" and (v.get("last") or {}).get("by") == RC,
      str(v and (v["state"], v.get("last"))))
check("D2 ... by the regent's willingness (or refused outright by the verdict), recorded",
      (seen_d.get("answerer") == RC or (v.get("last") or {}).get("why"))
      and any(x["cid"] == RC and "visit" in x["line"] for x in regency_rule.pending_log(conn)),
      str(seen_d))

# ------------------------------------------------------------------------------ E. ransom, call
cap = next((c for c in seated if c not in (sender, foe_ruler)), None)
if cap and foe_top:
    seen_e = {}
    real_odds = dungeon.ransom_odds

    def spy_odds(conn_, payer, cid, ptop, decider=None):
        seen_e["decider"] = decider
        return 10**9, 1.0

    dungeon.ransom_odds = spy_odds
    # a captive of the realm: the ward's kinsman held by the foe
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": cap})
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 100}]->(t)",
                 {"c": cap, "t": foe_top, "d": d0})
    s5 = send_to_child("ransom_demand", {"cid": cap, "price": 100, "captor_top": foe_top,
                                         "payer_top": my_top}, from_cid=foe_ruler,
                       from_title=foe_top, to_title=my_top)
    r5 = s5["id"]
    ok_held = inst_of(r5).get("regent_hold") and r5 not in pending_ids()
    regency_rule.daily(conn, DAY)
    dungeon.ransom_odds = real_odds
    check("E1 a ransom demand to the child: held, then decided by ransom_odds with the REGENT "
          "as the decider",
          ok_held and seen_e.get("decider") == RC and inst_of(r5).get("regent_decided") == RC
          and inst_of(r5).get("answer") in ("pay", "refuse"),
          f"{ok_held} {seen_e} {inst_of(r5).get('answer')}")
    conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": cap})
    # the call to arms: decide() reads call_p with the regent as the ally
    seen_call = {}
    real_call_p, real_live = alliances.call_p, alliances._war_live
    def spy_call_p(conn_, ctx_, war_, side_, ally_top_, caller_, ally_cid_):
        seen_call["ally"] = ally_cid_
        return 1.0

    alliances.call_p = spy_call_p
    alliances._war_live = lambda conn_, wid_: {"id": wid_, "status": "raging"}
    real_state = alliances.load_state
    st_calls = dict(real_state(conn))
    st_calls["calls"] = {"c_rr": {"id": "c_rr"}}
    alliances.load_state = lambda conn_: st_calls
    fake_call = {"id": "ins_rr_call", "kind": "call_to_arms", "from_cid": sender,
                 "to_cid": pid, "payload": {"call_id": "c_rr", "war_id": "w_rr",
                                            "side": "attacker", "ally_tid": my_top}}
    try:
        choice, why = regency_rule.decide(conn, fake_call, {"ruler_cid": pid, "regent_cid": RC}, DAY)
    finally:
        alliances.call_p, alliances._war_live, alliances.load_state = (
            real_call_p, real_live, real_state)
    check("E2 a call to arms is decided by call_p with the REGENT as the ally",
          seen_call.get("ally") == RC and choice in ("join", "refuse"), f"{seen_call} {choice}")
else:
    check("E fixtures", False, "no second house")

# ------------------------------------------------------------------------------ F. council
tid = matters.council_title_id(conn, pid)
check("F0 the child has a council title", bool(tid))


def rec(key, kind, args=None, verdict="carried"):
    return {"key": key, "matter_id": key, "verdict": verdict,
            "motion": {"kind": kind, "args": args or {}, "line": key},
            "votes": {}, "seated": [RC], "chair_id": RC, "sat_abs": 1,
            "status": "pending", "by": "mechanical"}


r_ok = council_recs.add(conn, tid, rec("rr:routine", "audit"))
check("F1 a routine carried motion is enacted as the regent's",
      r_ok and r_ok["status"] != "pending" and r_ok.get("decreed_by") == RC,
      str(r_ok and (r_ok["status"], r_ok.get("decreed_by"))))
r_ex = council_recs.add(conn, tid, rec("rr:succession", "succession_clause",
                                       {"cid": pid, "clause": "legitimate"}))
check("F2 a carried succession_clause is NOT enacted: pending, held, off the docket",
      r_ex and r_ex["status"] == "pending" and r_ex.get("regent_wait") and not r_ex.get("applied")
      and "rr:succession" not in [x["key"] for x in council_recs.pending(conn, tid)]
      and "rr:succession" not in [x["key"] for x in council_recs.undelivered(conn, tid)],
      str(r_ex and (r_ex["status"], r_ex.get("regent_wait"))))
check("F3 ... and the regent's line names it",
      any(w["ref"] == "rr:succession" for w in regency_rule.waiting(conn)))
r_big = council_recs.add(conn, tid, rec("rr:big", "start_work"))
check("F4 a big motion that is NOT excluded (a building) is the regent's to carry",
      r_big and r_big["status"] != "pending" and r_big.get("decreed_by") == RC,
      str(r_big and (r_big["status"], r_big.get("decreed_by"))))
check("F5 the excluded set is exactly as written",
      regency_rule.EXCLUDED_MOTION_KINDS == ("succession_clause",)
      and regency_rule.EXCLUDED_PETITION_KINDS == ("manor_grant", "liberty")
      and regency_rule.EXCLUDED_PEACE_TERMS == ("main", "vassalage"))
check("F6 a manor grant waits; a refusal or another petition does not",
      regency_rule.excluded_motion(conn, "succession_clause", {})
      and not regency_rule.excluded_motion(conn, "audit", {})
      and not regency_rule.excluded_motion(conn, "answer_petition",
                                           {"petition_id": "nobody", "choice": "refuse"}))

# ------------------------------------------------------------------------------ G. the realm acts
real_decider = regency_rule.decider_for
ctx2 = we.WarContext(conn, d0 + 1)
called = {}
real_appetite = we._appetite_of


def spy_appetite(conn_, ctx_, ruler_):
    called["temper"] = ruler_
    return real_appetite(conn_, ctx_, ruler_)


we._appetite_of = spy_appetite
conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900000, t.military_strength = 20000",
             {"t": my_top})
try:
    we._evaluate_realm(conn, ctx2, my_top, d0 + 1, [], wars=[], state=None)
except Exception as exc:
    print(f"        (evaluate raised {type(exc).__name__}: {exc})")
we._appetite_of = real_appetite
check("G1 the ward's realm is no longer skipped by the declaration pass: the REGENT's temper "
      "is read", called.get("temper") == RC, str(called))
from db import host_orders  # noqa: E402
check("G2 the host orders read the regent's temper for the ward's host",
      host_orders._ruler_of(conn, my_top) == RC, str(host_orders._ruler_of(conn, my_top)))

# ------------------------------------------------------------------------------ H. the digest
with _LLMLane():
    lid = regency_rule.tell_digest(conn, DAY, final=True)
facts, dl = letter_facts(lid)
check("H1 what the regent decided goes to the child as ONE letter FROM the regent",
      bool(lid) and dl and dl.get("sender_cid") == RC and dl.get("recipient_cid") == pid,
      str(dl and (dl.get("sender_cid"), dl.get("recipient_cid"))))
check("H2 its facts name the regent's decisions (alliance, peace, visit), as data",
      any("accepted" in f for f in facts) and any("sued for peace" in f for f in facts)
      and any("visit" in f for f in facts), str(facts))
check("H3 told once: the log is empty and a second digest sends nothing",
      not regency_rule.pending_log(conn) and regency_rule.tell_digest(conn, DAY + 1) is None)
view = matters.view(conn, pid)
check("H4 the docket lists what the regent decided as DECIDED (the told ones only)",
      any(x["cid"] == RC for x in view.get("regent_decided") or []), str(view.get("regent_decided"))[:200])
check("H5 the waiting peace terms are NOT on the docket as an ask",
      not any(p2 in str(mm.get("id")) for mm in view["matters"]) if foe_ruler and goal else True)

# ------------------------------------------------------------------------------ K. the regent takes the initiative
# (user 11-05: the realm of a nine-year-old is not left to idle) - matches, pacts, envoys, the
# monthly governance, petitions, the regent's regard in the war pass, the regent as the declarer,
# and land ceded in a lost war
from db import (deeds as deeds_mod, drama_engine as de_mod, finance_engine as fe_mod,  # noqa: E402
                finance_works as fw_mod, officer_missions as om_mod, petitions as pet_mod,
                realm_knowledge as rk_mod, ruler_ai as ra_mod, temperament as temp_mod,
                war_deeds as wd_mod, war_catalog as wc_mod)

K_REG = {"ruler_cid": pid, "regent_cid": RC}
real_h01_m, real_cap_m = matches.h01, matches.AI_MONTH_CAP
real_survey, real_faith, real_values_for = rk_mod.Survey, matches._faith_id, temp_mod.values_for


def _out_of_ward(kind):
    return [i for i in dp.load_state(conn)["instruments"].values()
            if i.get("kind") == kind and i.get("from_cid") == pid]


# ---- K1 a match for the ward's house
try:
    seen_k = {"survey": [], "values": []}
    k_sis = mint("ch_rr_sis2", "Aldith the Ward's Cousin", 19, "Female", parents[0] if parents else RC)
    k_suit = mint("ch_rr_suitor2", "Godric of the Other House", 21, "Male", sender)

    class _SvK:
        def __init__(self, conn_, who, day_):
            seen_k["survey"].append(who)

        def tier(self, top):
            return rk_mod.KNOWN

    def _values_for_k(conn_, cids, *a, **k):
        seen_k["values"].extend(cids)
        return real_values_for(conn_, cids, *a, **k)

    rk_mod.Survey = _SvK
    temp_mod.values_for = _values_for_k
    matches._faith_id = lambda conn_, cid_: "f"
    # every house sends, the ward's FIRST (so no other house takes the cast), no alliance asked too
    matches.h01 = lambda key_: (0.99 if pid in key_ else 0.5) if "|ord|" in key_ else (
        0.0 if "|go|" in key_ else 0.9)
    matches.AI_MONTH_CAP = 10 ** 6
    matches.AI_TARGET_TRIES, matches.AI_PAIR_TRIES = 60, 500
    real_nb = om_mod._neighbours
    om_mod._neighbours = lambda g_, r_: [sender] if r_ == pid else real_nb(g_, r_)
    tried_k = []
    real_pick = matches._pick_pair

    def _pick_k(conn_, s_, t_, sp_, mk_, day=None):
        r_ = real_pick(conn_, s_, t_, sp_, mk_, day)
        if s_ == pid:
            tried_k.append((t_[:6], r_))
        return r_

    matches._pick_pair = _pick_k
    real_offer_k = matches.offer

    def _offer_k(conn_, fr_, to_, pl_, day_, via="letter"):
        r_ = real_offer_k(conn_, fr_, to_, pl_, day_, via)
        if fr_ == pid:
            tried_k.append(("offer", {k_: r_.get(k_) for k_ in ("ok", "reason")}))
        return r_

    matches.offer = _offer_k
    before_m = {i["id"] for i in _out_of_ward("match_offer")}
    matches.ai_month(conn, d0 + 40)
    new_m = [i for i in _out_of_ward("match_offer") if i["id"] not in before_m]
    check("K1 the regent proposed a match for the ward's house (an offer FROM the ward's realm)",
          bool(new_m), f"tried={tried_k[:6]} " + str([
              (a_[:6], b_[:6], matches.rm.can_betroth(conn, a_, b_)[:2])
              for a_ in matches._unwed_kin(conn, pid, {pid}) for b_ in matches._unwed_kin(conn, sender, set())
              if "ch_rr_sis2" in a_ or "ch_rr_suitor2" in b_][:6])
          + f" ours={[x_[:9] for x_ in matches._unwed_kin(conn, pid, {pid})]}"
          + f" theirs={[x_[:9] for x_ in matches._unwed_kin(conn, sender, set())]}"
          + f" inflight={sorted(x_[:9] for x_ in matches.souls_in_flight(conn))}")
    if new_m:
        pl_m = new_m[0].get("payload") or {}
        check("K1b ... never the ward himself, a soul of his own house, the regent's knowledge and "
              "temper read (not the child's)",
              pl_m.get("ours") != pid and pl_m.get("ours") in set(kin_mod.close_kin(conn, pid))
              and RC in seen_k["survey"] and pid not in seen_k["survey"]
              and RC in seen_k["values"] and pid not in seen_k["values"],
              f"{pl_m.get('ours')} survey={seen_k['survey'][:3]} values={seen_k['values'][:4]}")
        check("K1c ... no letter or ask for the child, and the regent's line names it",
              new_m[0]["id"] not in pending_ids() and any(
                  x["cid"] == RC and "proposed a match" in x["line"]
                  for x in regency_rule.pending_log(conn)), str(regency_rule.pending_log(conn)[-2:]))
        arrive_k = int(new_m[0].get("arrive_day") or d0 + 41)
        for dd in range(d0 + 40, arrive_k + 16):
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": datetime.date.fromordinal(dd)})
            dp.daily_step(conn, dd)
            contracts.daily(conn, dd)
        mk_i = inst_of(new_m[0]["id"])
        ck = contracts.contract_of(mk_i) or {}
        cp_k = contracts.party(ck, ck.get("counterparty")) or {}
        check("K1d ... the other house answered it (the boy answered nothing: he is the proposer, "
              "the regent's act), nothing raw on his desk",
              bool(cp_k.get("answered")) and mk_i.get("state") == "answered"
              and new_m[0]["id"] not in pending_ids() and not [
                  r_ for r_ in ck.get("parties", []) if r_.get("cid") == pid and r_.get("answered")
                  and r_.get("role") != "proposer"],
              str(ck.get("state")) + str([(r_["role"], r_["side"], r_.get("knows"), r_.get("answered"),
                                           r_.get("answer"), r_.get("reached")) for r_ in ck.get("parties", [])])
              + f" inst={mk_i.get('state')} {mk_i.get('answer')} due={ck.get('due_day')} now={arrive_k + 3}")
        def _replies_k():
            return [i for i in dp.load_state(conn)["instruments"].values()
                    if i.get("kind") == "match_reply" and i.get("to_cid") == pid
                    and i.get("from_cid") == new_m[0].get("to_cid")]

        dd = arrive_k + 16
        while any(i.get("state") == "riding" for i in _replies_k()) and dd < arrive_k + 200:
            conn.execute("MATCH (g:GameState) SET g.current_date = $d",
                         {"d": datetime.date.fromordinal(dd)})
            dp.daily_step(conn, dd)
            dd += 1
        rep_k = _replies_k()
        check("K1e ... and the reply that rides home is HELD from the boy (no pending, no letter), "
              "kept as a line for the digest",
              bool(rep_k) and all(i["id"] not in pending_ids() and not i.get("letter_id")
                                  and i.get("regent_decided") == "reply" for i in rep_k),
              str([(i.get("state"), i.get("regent_decided"), i.get("letter_id")) for i in rep_k]))
except Exception as exc:
    check("K1 match initiative ran", False, f"{type(exc).__name__}: {exc}")
finally:
    rk_mod.Survey, matches._faith_id, temp_mod.values_for = real_survey, real_faith, real_values_for
    matches.h01, matches.AI_MONTH_CAP = real_h01_m, real_cap_m
    matches.AI_TARGET_TRIES, matches.AI_PAIR_TRIES = 3, 12
    om_mod._neighbours = real_nb
    matches._pick_pair = real_pick
    matches.offer = real_offer_k
    conn.execute("MATCH (g:GameState) SET g.current_date = $d", {"d": datetime.date.fromordinal(d0)})

# ---- K2 an alliance offered, a war-pact sought
real_al = (alliances.bound_pairs, alliances.bond_between, alliances.consent_why, alliances._values,
           alliances.h01, alliances._war_state, alliances._war_pact_candidates,
           alliances.alliance_p, alliances.offer_why)
try:
    ta_k = alliances.top_of(conn, sender)
    tb_k = alliances.realm_key(conn, my_top)
    seen_v, seen_p = [], {}
    alliances.bound_pairs = lambda conn_: [(min(ta_k, tb_k), max(ta_k, tb_k),
                                            {"a": sender, "b": pid, "kind": "married"})]
    alliances.bond_between = lambda *a, **k: {"a": sender, "b": pid, "kind": "married"}
    alliances.consent_why = lambda *a, **k: ""

    def _values_k(conn_, cid_):
        seen_v.append(cid_)
        return ({"sociability": 100, "ambition": 100} if cid_ == RC
                else {"sociability": -100, "ambition": -100})

    alliances._values = _values_k
    alliances.h01 = lambda key_: 0.0
    st_k = alliances.load_state(conn)
    st_k["consents"] = {}
    sent_k = alliances._ai_idle_offer(conn, st_k, alliances.month_key(d0 + 60), d0 + 60)
    ik = inst_of(sent_k) if sent_k else {}
    check("K2 the regent offered an alliance in the ward's name (an offer FROM the ward, by the "
          "REGENT's temper)",
          bool(sent_k) and ik.get("from_cid") == pid and RC in seen_v and pid not in seen_v,
          f"{sent_k} {ik.get('from_cid')} {seen_v[:4]}")
    check("K2b ... and kept as the regent's line", any(
        x["cid"] == RC and "offered an alliance" in x["line"] for x in regency_rule.pending_log(conn)))
    # the war-pact: a ruler at the stage 'friends' seeks a friend; the ward's realm is one
    seen_p.clear()
    dp.void(conn, sent_k, "probe")                 # the idle offer no longer rides between them
    alliances._war_state = lambda conn_: {"ambitions": {
        my_top: {"stage": "friends", "target_top": foe_top or ta_k, "cause": ""}}}
    alliances._war_pact_candidates = lambda *a, **k: [tb_k if tb_k != my_top else ta_k]
    alliances.offer_why = lambda *a, **k: ""

    def _p_k(conn_, s_cid, r_cid, *a, **k):
        seen_p["sender"] = s_cid
        return 1.0

    alliances.alliance_p = _p_k
    n_pact = alliances.ai_war_offers(conn, d0 + 61, alliances.month_key(d0 + 61))
    check("K2c the regent sought a war-pact for the ward's realm, the pact judged from HIS side",
          n_pact == 1 and seen_p.get("sender") == RC, f"{n_pact} {seen_p}")
except Exception as exc:
    check("K2 alliance initiative ran", False, f"{type(exc).__name__}: {exc}")
finally:
    (alliances.bound_pairs, alliances.bond_between, alliances.consent_why, alliances._values,
     alliances.h01, alliances._war_state, alliances._war_pact_candidates,
     alliances.alliance_p, alliances.offer_why) = real_al

# ---- K3 an envoy
real_env = (dp.envoy_candidates, dp._envoy_gate, dp.AI_ENVOY_CAP, om_mod.h01, dp._npc_pick_task)
try:
    g_k = om_mod._graph(conn)
    neigh = om_mod._neighbours(g_k, pid)
    dp.envoy_candidates = lambda conn_, by_, st_=None, **k: [{"cid": sender}]
    dp._envoy_gate = lambda *a, **k: ""
    dp.AI_ENVOY_CAP = 10 ** 6
    dp._npc_pick_task = lambda *a, **k: ("improve_relations", "", {})
    om_mod.h01 = lambda key_: 0.0
    st_e = dp.load_state(conn)
    dp._ai_envoys(conn, st_e, d0 + 70, om_mod._month_key(d0 + 70), g_k, ward=K_REG)
    by_ward = [e for e in dp._envoys(st_e).values() if e.get("by") == pid]
    check("K3 the regent posted an envoy for the ward's realm", bool(neigh) and bool(by_ward),
          f"neighbours={neigh[:2]} envoys={len(by_ward)}")
    if by_ward:
        from db import carriers as carriers_mod
        real_dr = carriers_mod.dispatch_report
        got_r = {}

        def _dr(conn_, **kw):
            got_r.update(kw)
            return {"id": "spy"}

        carriers_mod.dispatch_report = _dr
        try:
            dp._dispatch_to_lord(conn, st_e, by_ward[0], d0 + 100, "envoy_report", {"facts": []})
        finally:
            carriers_mod.dispatch_report = real_dr
        check("K3b ... whose reports go to the REGENT, not to the boy",
              got_r.get("recipient_cid") == RC and got_r.get("viewer_cid") == RC, str(got_r)[:200])
        check("K3c ... kept as the regent's line", any(
            x["cid"] == RC and "envoy" in x["line"] for x in regency_rule.pending_log(conn)))
except Exception as exc:
    check("K3 envoy initiative ran", False, f"{type(exc).__name__}: {exc}")
finally:
    dp.envoy_candidates, dp._envoy_gate, dp.AI_ENVOY_CAP, om_mod.h01, dp._npc_pick_task = real_env

# ---- K4 the monthly governance
real_gov = (ra_mod.wants_to_build, ra_mod.tax_choice, fw_mod.can_start, fw_mod.monthly_return_d,
            temp_mod.values_for)
try:
    held_k = [r[0] for r in rows("MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                 "RETURN t.id ORDER BY t.id", {"p": pid})]
    for t_ in held_k:
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900000", {"t": t_})
    seen_g = {"vals": [], "tax": 0}
    asked = []

    def _values_g(conn_, cids, *a, **k):
        asked.extend(cids)
        return real_values_for(conn_, cids, *a, **k)

    def _tax_g(vals, *a, **k):
        seen_g["tax"] += 1
        return "light"

    temp_mod.values_for = _values_g
    ra_mod.tax_choice = _tax_g
    ra_mod.wants_to_build = lambda *a, **k: True
    real_wbt = ra_mod._wars_by_top
    ra_mod._wars_by_top = lambda conn_: {}          # the crafted wars of C/G leave the realm at peace
    fw_mod.can_start = lambda *a, **k: (True, None)
    fw_mod.monthly_return_d = lambda *a, **k: 5.0
    _s0, _r0 = regency_rule._state(conn)
    _r0["month"], _r0["mem"] = 0, {}
    regency_rule._save(conn, _s0, _r0)
    n_gov = regency_rule.month_step(conn, d0 + 80)
    stg = fe_mod._load_state(conn)
    taxes = stg.get("tax_next") or {}
    log_g = [x["line"] for x in regency_rule.pending_log(conn)]
    check("K4 the month was governed by the REGENT's temper (his values asked, not the child's)",
          bool(n_gov) and RC in asked and pid not in asked, f"{n_gov} {asked[:4]}")
    check("K4b ... the tax of the ward's counties was set by ruler_ai.tax_choice",
          seen_g["tax"] >= 1 and any(taxes.get(t_) == "light" for t_ in held_k)
          and any("tax of" in ln for ln in log_g), f"{seen_g} {taxes} {log_g[-3:]}")
    act_k = [r[0] for r in rows(
        "MATCH (l:LocationNode) WHERE l.blob CONTAINS 'active' RETURN l.id")]
    check("K4c ... a work was raised (a repair or improvement, never a grant of anything)",
          any("raised" in ln for ln in log_g), str(log_g[-4:]))
    check("K4d ... once a month: a second call in the same month does nothing",
          regency_rule.month_step(conn, d0 + 81) is None)
except Exception as exc:
    check("K4 monthly governance ran", False, f"{type(exc).__name__}: {exc}")
finally:
    (ra_mod.wants_to_build, ra_mod.tax_choice, fw_mod.can_start, fw_mod.monthly_return_d,
     temp_mod.values_for) = real_gov
    ra_mod._wars_by_top = real_wbt

# ---- K5 petitions under a minor's regency
real_pet = (pet_mod.still_valid, pet_mod.eligible, pet_mod._candidates)
try:
    pet_mod.still_valid = lambda conn_, pid_, p_: (True, "")
    pet_mod.eligible = lambda *a, **k: True
    people_k = [c for c in seated if c not in (RC, pid)][:3]
    PD = d0 + 120
    cp1, cp2, cp3 = people_k[0], people_k[1], people_k[2] if len(people_k) > 2 else people_k[0]
    p_debt = pet_mod.open_petition(conn, "debt", cp1, PD - 1, pid=pid, check=False)
    p_manor = pet_mod.open_petition(conn, "manor_grant", cp2, PD - 40, pid=pid, check=False,
                                    matter="a manor", extra={"county": ""})
    check("K5a petitions to the ward's desk come with NO letter to the boy",
          bool(p_debt) and not p_debt.get("letter") and bool(p_manor) and not p_manor.get("letter"),
          str((p_debt or {}).get("letter")))
    ms_k = matters.load_matters_state(conn)
    ms_k["petition_window"] = 0
    matters.save_matters_state(conn, ms_k)
    pet_mod._candidates = lambda conn_, pid_, d_, oc_: [(0.0, cp3, "debt", {})] if cp3 not in (cp1, cp2) else []
    pet_mod.daily(conn, PD)
    left = {p_["id"] for p_ in pet_mod.open_petitions(conn)}
    check("K5b the regent SETTLED the routine petition the day after it was made (it left the store)",
          (p_debt or {}).get("id") not in left)
    check("K5c ... as the regent's line", any(
        x["cid"] == RC and "petition" in x["line"] for x in regency_rule.pending_log(conn)))
    held_m = next((p_ for p_ in pet_mod.open_petitions(conn) if p_["id"] == (p_manor or {}).get("id")), None)
    check("K5d a manor-grant WAITS: not decided, not lapsed (forty days old), its clock held",
          held_m is not None and int(held_m.get("asked_day") or 0) > PD - 40,
          str(held_m and held_m.get("asked_day")))
    check("K5e ... and is off the child's docket",
          not any((p_manor or {}).get("id") in str(mm.get("id")) for mm in matters.view(conn, pid)["matters"]))
    check("K5f the roll runs under a minor's regency (a new petition was minted)",
          cp3 in (cp1, cp2) or any(p_["cid"] == cp3 for p_ in pet_mod.open_petitions(conn)),
          str([p_["cid"] for p_ in pet_mod.open_petitions(conn)]))
except Exception as exc:
    check("K5 petitions ran", False, f"{type(exc).__name__}: {exc}")
finally:
    pet_mod.still_valid, pet_mod.eligible, pet_mod._candidates = real_pet

# ---- K6 the regent's regard in the war pass, K7 the regent as the declarer, K8 land in defeat
if foe_ruler and goal:
    try:
        de_mod._bump_edge(conn, RC, foe_ruler, "OPINION_OF", -77)
        de_mod._bump_edge(conn, pid, foe_ruler, "OPINION_OF", 30)
        ctx_k = we.WarContext(conn, d0 + 1)
        check("K6 the war context carries the REGENT's opinions (the ward's realm is judged by them)",
              ctx_k.opinion(RC, foe_ruler) <= -50, str(ctx_k.opinion(RC, foe_ruler)))
        seen_rf = {}
        real_rf = we.regard_factor

        def _rf(ctx_, a_, b_, rival=False):
            seen_rf.setdefault("a", []).append(a_)
            return real_rf(ctx_, a_, b_, rival)

        we.regard_factor = _rf
        conn.execute("MATCH (t:TitleNode {id: $t}) SET t.gold = 900000, t.military_strength = 20000",
                     {"t": my_top})
        try:
            we._evaluate_realm(conn, ctx_k, my_top, d0 + 1, [], wars=[], state=None)
        finally:
            we.regard_factor = real_rf
        check("K6b the declaration pass weighs the neighbour by the REGENT's regard, never the child's",
              seen_rf.get("a") and set(seen_rf["a"]) == {RC}, str(seen_rf))
    except Exception as exc:
        we.regard_factor = real_rf if "real_rf" in dir() else we.regard_factor
        check("K6 regard ran", False, f"{type(exc).__name__}: {exc}")
    try:
        w_k = craft("cb_border_raid", my_top, foe_top, 0)
        did_k = wd_mod.deed_id_of(w_k["id"])
        roles_k = {(r[0], r[1]) for r in rows(
            "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed {id: $d}) RETURN c.id, r.role", {"d": did_k})}
        check("K7 the ward's war is declared by the REGENT in the child's name (actor = regent, "
              "the child named as the deed's subject, never a doer)",
              (RC, "actor") in roles_k and (pid, "subject") in roles_k
              and (pid, "actor") not in roles_k, str(sorted(roles_k)))
    except Exception as exc:
        check("K7 declaration deed ran", False, f"{type(exc).__name__}: {exc}")
    try:
        cb_land = next((c_ for c_ in wc_mod.all_ids()
                        if pt.main_op({"cb": c_}) == "transfer_title"), None)
        w_land = craft(cb_land, foe_top, my_top, 60)       # the goal is a county of the FOE's realm
        sid_l = regency_rule.maybe_sue(conn, w_land, DAY + 5)
        bl = (inst_of(sid_l).get("payload") or {}).get("basket") if sid_l else None
        check("K8 a ward beaten past hope may CEDE a county: the suit offers the war's main term",
              bool(sid_l) and "main" in (bl or []) and "vassalage" not in (bl or []), f"{cb_land} {bl}")
        w_crown = craft(cb_land, foe_top, my_top, 60)
        w_crown_goal = dict(w_crown)
        w_crown_goal["goal_title"] = my_top                # the war is for the CROWN itself
        sid_c = regency_rule.maybe_sue(conn, w_crown_goal, DAY + 5)
        bc = (inst_of(sid_c).get("payload") or {}).get("basket") if sid_c else None
        check("K8b ... but never the crown (the goal being his top title) nor vassalage",
              bool(sid_c) and "main" not in (bc or []) and "vassalage" not in (bc or []), str(bc))
        check("K8c ... and the land_terms rule agrees: a county ceded in defeat is decidable, the "
              "crown and a vassalage wait",
              not regency_rule.land_terms(["main"], conn, w_land)
              and regency_rule.land_terms(["main"], conn, w_crown_goal) == ["main"]
              and regency_rule.land_terms(["vassalage"], conn, w_land) == ["vassalage"])
    except Exception as exc:
        check("K8 land in defeat ran", False, f"{type(exc).__name__}: {exc}")
else:
    check("K6-K8 fixtures", False, "no foe")

# ------------------------------------------------------------------------------ I. captive
set_dob(30)
conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": pid})
if foe_top:
    conn.execute("MATCH (c:Character {id: $c}), (t:TitleNode {id: $t}) "
                 "CREATE (c)-[:PRISONER_OF {war_id: '', since_day: $d, ransom: 100}]->(t)",
                 {"c": pid, "t": foe_top, "d": d0})
    regc = regency.regent_of(conn, pid)
    check("I1 a captive lord's regency has reason 'captive' and regency_rule does NOT rule it",
          regc and regc.get("reason") == "captive" and regency_rule.rules(conn) is None
          and regency_rule.decider_for(conn, pid) == pid, str(regc))
    CC = (regc or {}).get("regent_cid")
    rc_ok = council_recs.add(conn, tid, rec("rr:cap_routine", "audit"))
    check("I2 a captive lord's regent carries a ROUTINE motion",
          rc_ok and rc_ok["status"] != "pending" and rc_ok.get("decreed_by") == CC,
          str(rc_ok and (rc_ok["status"], rc_ok.get("decreed_by"), CC)))
    rc_big = council_recs.add(conn, tid, rec("rr:cap_big", "start_work"))
    check("I3 ... but a big one stays ADVICE for the lord's seal (he comes home and rules)",
          rc_big and rc_big["status"] == "pending" and not rc_big.get("applied")
          and not rc_big.get("decreed_by"), str(rc_big and (rc_big["status"], rc_big.get("decreed_by"))))
    alliances.offer_why = lambda *a, **k: ""
    sc = send_to_child("alliance_offer", {"ta": ta, "tb": tb, "ask": True, "via": "letter",
                                          "marriage": [], "cover": ""}, from_title=ta, to_title=tb)
    alliances.offer_why = real_offer_why
    check("I4 an instrument to a captive lord is not held or decided for him",
          not inst_of(sc["id"]).get("regent_hold") and sc["id"] in pending_ids(),
          str(inst_of(sc["id"]).get("regent_hold")))
    dp.void(conn, sc["id"], "probe")
    dungeon.release_edge(conn, pid)
else:
    check("I fixtures", False, "no foe")

# ------------------------------------------------------------------------------ J. majority
set_dob(10)
regency_rule.daily(conn, DAY + 2)            # the minor flag is set while he is a child
conn.execute("MATCH (c:Character {id: $c})-[r:PRISONER_OF]->(:TitleNode) DELETE r", {"c": pid})
st_r = regency_rule._state(conn)[1]
check("J0 the regency is on record as running", bool(st_r.get("minor")) and st_r.get("regent") == RC)
set_dob(30)
check("J1 the lord is of age: regent_of turns None", regency.regent_of(conn, pid) is None)
with _LLMLane():
    out = regency_rule.daily(conn, DAY + 3)
check("J2 the waiting peace terms are on his desk and docket again (pending)",
      bool(out) and out.get("instruments", 0) >= 1 and (p2 in pending_ids()) if foe_ruler and goal else True,
      str(out))
check("J3 the waiting succession motion joins his docket as advice",
      out and out.get("motions", 0) >= 1
      and "rr:succession" in [x["key"] for x in council_recs.pending(conn, tid)], str(out))
facts2, dl2 = letter_facts((out or {}).get("letter"))
check("J4 the regency's decisions are summarised ONCE by a last digest from the regent",
      bool(dl2) and dl2.get("sender_cid") == RC and any("regency is ended" in f for f in facts2),
      str(facts2)[:300])
check("J5 told once: a second pass does nothing; the regency record is closed",
      regency_rule.daily(conn, DAY + 4) is None and not regency_rule._state(conn)[1].get("minor"))

conn.execute("MATCH (c:Character {id: $p}) SET c.dob = $d", {"p": pid, "d": orig_dob})
print(f"\n{len(PASSED)} passed, {len(FAILED)} failed", flush=True)
sys.exit(1 if FAILED else 0)
