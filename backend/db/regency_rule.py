"""
regency_rule.py - THE REGENT RULES A CHILD LORD'S REALM (user 11-05).

"The player should only play as the child, and if it sucks in playtesting we can change it.
Regents of children need more power; the child isn't old enough to lead. A regent would do
everything until the child came of age."

WHO: the player while he is a MINOR with a regent (`regency.regent_of(...)['reason'] ==
'minor'`). A CAPTIVE lord is not covered, on purpose: a captive lord comes home and rules, so
his regent keeps only the ROUTINE stand-in powers (`regency.STAND_IN_ROUTINE`, enforced in
council_recs.add) - a child cannot come home and rule, so his regent rules fully, bar the
EXCLUDED acts below. An AWAY lord is `regency.stand_in`'s business, untouched here.

WHAT: every instrument addressed to the child is decided by the SAME function an AI ruler's
realm answers it with, the regent as the decider (his values and his regard, not the child's):

    alliance_offer   alliances.alliance_p (+ the keyed die alliances._arrive_offer rolls)
    call_to_arms     alliances.call_p     (+ the keyed die alliances._arrive_call rolls)
    peace_offer      peace_terms.acceptance (what an AI belligerent answers with)
    ransom_demand    dungeon.ransom_odds  (what an AI payer pays by, one function with
                                           dungeon._ransom_arrive)
    match_offer + the contract kinds (concubinage, fosterage, service, proposal, conversion)
                     contracts' regent path (_regent_answer_arrival / _arrive_contract_inst),
                     with matches.verdict's regard and temper read from the regent
    a visit proposal visits._willingness read for the regent (the lord is the host; he is
                     never sent abroad as a guest unless duty or homage binds him)

and the realm ACTS as an AI realm does: war_engine._evaluate_realm declares by the regent's
temper (appetite, cause weights) and his regard (opinions, rivals, esteem, fear), the war's
deed names the REGENT as the declarer in the ward's name (war_deeds), alliances.ai_calls calls
the pact's allies, the host orders (host_orders._ruler_of) are the regent's, and `maybe_sue`
sues for peace as a beaten AI crown does (peace_terms.maybe_ai_offer's mirror) - ceding a
county in a lost war when it comes to that, never the crown or vassalage.

THE REGENT TAKES THE INITIATIVE, as an AI ruler does (the ward's realm joins each AI pass, the
regent's temper and regard deciding): matches.ai_month proposes matches for the ward's house
(never the ward himself), alliances._ai_idle_offer / ai_war_offers offer pacts,
diplomacy._ai_envoys posts envoys (their reports go to the regent), and `month_step` below runs
the ward's taxes, table and works monthly by ruler_ai's own choice functions and the council's
own door (finance_sweep.apply_decision). Petitions roll and are settled by the regent
(petitions.daily -> settle_petitions). Each initiative is kept as a data line (`note_initiative`).

EXCLUDED (the acts that permanently alienate the crown or change the succession; a king could
undo them at his majority, so they WAIT for the lord): see EXCLUDED_* below. They are held,
told to nobody as asks, and appear on his docket the day he comes of age.

THE CHILD HEARS NOTHING RAW: instruments to him (and their replies) are HELD in
diplomacy._arrive - no pending ask, no letter on his desk. What the regent decided is kept as
DATA lines (`record`) and goes to him as ONE digest letter FROM the regent (bearer's
officer_digest lane, the model writes it, or it waits - no canned voice), every DIGEST_DAYS,
and a last one when he comes of age.

Store: finance_state['regency_rule'] = {"minor", "regent", "log": [{cid, line, day}],
"recent": [...told...], "waiting": [{kind, ref, line}], "last_digest"}.
"""
from db import ages
from db import diplomacy as dp
from db import regency
from db import ruler_mind

STATE_KEY = "regency_rule"
DIGEST_DAYS = 14
LOG_BOUND = 60
HELD = "held"          # _govern's word: a choice is still with the regent's model (ruler_mind)
RECENT_BOUND = 12

# every kind of instrument the regency holds from the child's desk
SWEEP_KINDS = ("alliance_offer", "call_to_arms", "peace_offer", "ransom_demand",
               "price_demand")
CONTRACT_KINDS = ("match_offer", "concubinage", "fosterage", "service", "proposal",
                  "conversion")
REPLY_KINDS = ("alliance_reply", "call_reply", "peace_reply", "match_reply",
               "ransom_reply", "price_reply")
HELD_KINDS = SWEEP_KINDS + CONTRACT_KINDS + REPLY_KINDS

# --- THE EXCLUDED ACTS (permanent: they wait for the lord's majority) -----------------------
# council motions the regent does not carry out
EXCLUDED_MOTION_KINDS = ("succession_clause",)       # the succession law / a legitimised child
# an answer_petition motion that GRANTS one of these petition kinds (selling land away)
EXCLUDED_PETITION_KINDS = ("manor_grant", "liberty")
# peace terms that give the crown's title or land away (price table: peace_terms.PRICE_*)
EXCLUDED_PEACE_TERMS = ("main", "vassalage")
# fealty/title demands are never taken for a ward (fealty_demand is not decided by the sweep);
# releasing vassals from fealty and granting titles have no AI door at all: they are the
# lord's own seal (statecraft_api / rulers_api refuse them while the regent holds it).


def _fe():
    from db import finance_engine
    return finance_engine


def _player(conn):
    return regency._player(conn)


def _name(conn, cid):
    row = regency._one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
    return (row[0] if row and row[0] else "") or "one of the household"


def _today_ord(conn):
    t = regency._today(conn)
    return t.toordinal() if hasattr(t, "toordinal") else int(t)


# ------------------------------------------------------------------ who is under the rule

def _minor_by_age(conn, pid):
    row = regency._one(conn, "MATCH (c:Character {id: $id}) RETURN c.dob", {"id": pid})
    age = regency._age_on(row[0], regency._today(conn)) if row else None
    return ages.is_minor(age)


def rules(conn, cid=None):
    """{ruler_cid, regent_cid} when the PLAYER is a minor with a regent (reason 'minor'), else
    None. A captive lord's regent is not covered (see the module doc)."""
    try:
        pid = _player(conn)
        if not pid or (cid and cid != pid):
            return None
        reg = regency.regent_of(conn, pid)
        if reg and reg.get("reason") == "minor" and reg.get("regent_cid"):
            return {"ruler_cid": pid, "regent_cid": reg["regent_cid"]}
    except Exception as exc:
        print(f"[regency_rule] rules skipped: {exc}")
    return None


def decider_for(conn, cid):
    """The soul whose temper and regard decide for `cid`: his regent when `cid` is the player
    and a minor, else `cid` himself."""
    r = rules(conn, cid) if cid else None
    return r["regent_cid"] if r else cid


def holds(conn, inst):
    """Is this instrument one the regency holds from the child's desk?"""
    try:
        if (inst.get("kind") or "") not in HELD_KINDS:
            return False
        return rules(conn, inst.get("to_cid")) is not None
    except Exception:
        return False


def excluded_motion(conn, kind, args=None):
    """True when a carried council motion is one of the EXCLUDED acts (it waits for the lord)."""
    kind = str(kind or "")
    if kind in EXCLUDED_MOTION_KINDS:
        return True
    if kind == "answer_petition" and str((args or {}).get("choice") or "") == "grant":
        try:
            from db import petitions
            for p in petitions.open_petitions(conn):
                if p.get("id") == (args or {}).get("petition_id"):
                    return p.get("kind") in EXCLUDED_PETITION_KINDS
        except Exception as exc:
            print(f"[regency_rule] petition kind unread, treated as excluded: {exc}")
            return True
    return False


def cedes_land_only(conn, war):
    """Is this war's MAIN term a cession of land below the crown - the one thing a beaten ward's
    realm may lose in a peace? A regent MAY cede a county when the realm is losing badly (regents
    did: a treaty forced by defeat is not a grant, and the realm is the lord's to hold only if it
    survives); NEVER vassalage, and never the ward's own crown (the war's goal being his top title)
    or a main term that is not a transfer of a title (independence, a faith, a deposition)."""
    try:
        from db import peace_terms as pt
        from db import war_engine as we
        if pt.main_op(war) != "transfer_title":
            return False
        _pid, top, _kind = we._player_war_title(conn)
        goal = war.get("goal_title") or ""
        return bool(goal) and bool(top) and goal != top
    except Exception as exc:
        print(f"[regency_rule] land cession unread, treated as the crown: {exc}")
        return False


def land_terms(basket, conn=None, war=None):
    """The terms of a basket that wait for the lord's majority: vassalage, and the main term
    unless (with `conn` and `war` given) it is only a county ceded in defeat (cedes_land_only)."""
    held = [t for t in (basket or []) if str(t) in EXCLUDED_PEACE_TERMS]
    if conn is not None and war is not None and "main" in held and cedes_land_only(conn, war):
        held.remove("main")
    return held


# ------------------------------------------------------------------ the store

def _state(conn):
    st = _fe()._load_state(conn)
    rr = st.get(STATE_KEY)
    if not isinstance(rr, dict):
        rr = {}
    for k in ("log", "recent", "waiting"):
        if not isinstance(rr.get(k), list):
            rr[k] = []
    return st, rr


def _save(conn, st, rr):
    st[STATE_KEY] = rr
    _fe()._save_state(conn, st)


def record(conn, regent_cid, line, remember=True, mind=None):
    """Keep one decision of the regent (who, what) for the digest. Fixed DATA, never prose.

    The regent REMEMBERS it too (user 11-05; ruler_mind.remember -> decisions.record): a ledger
    entry of his own, in plain data - with his own reason when his model chose it in view - so
    his dialogue and idle turns know what he decided. `mind`: (decision_kind, ref) the choice was
    made under (ruler_mind.choose), to find that reason; `remember` False for a line that is news
    to him, not a decision of his (a reply to what he sent)."""
    try:
        st, rr = _state(conn)
        rr["log"].append({"cid": regent_cid, "line": str(line)[:240],
                          "day": _today_ord(conn)})
        rr["log"] = rr["log"][-LOG_BOUND:]
        _save(conn, st, rr)
    except Exception as exc:
        print(f"[regency_rule] decision not kept: {exc}")
    if remember:
        _remember(conn, regent_cid, line, mind)


def _remember(conn, regent_cid, line, mind=None):
    """The regent's ledger entry for one decision made in the ward's name (never raises)."""
    try:
        kind, ref = mind if mind else ("regent_decision", "")
        ruler_mind.remember(conn, regent_cid, kind,
                            {"what": str(line), "in_whose_name": "the lord, a child under "
                                                                 "regency"},
                            ref=ref, force=True)
    except Exception as exc:
        print(f"[regency_rule] decision not remembered: {exc}")


def _wait(conn, regent_cid, kind, ref, line):
    """An excluded act is held for the lord's majority (once per ref)."""
    try:
        st, rr = _state(conn)
        if any(w.get("ref") == ref for w in rr["waiting"]):
            return False
        rr["waiting"].append({"kind": kind, "ref": str(ref), "line": str(line)[:240]})
        rr["log"].append({"cid": regent_cid,
                          "line": ("left for the lord's majority: " + str(line))[:240],
                          "day": _today_ord(conn)})
        rr["log"] = rr["log"][-LOG_BOUND:]
        _save(conn, st, rr)
        _remember(conn, regent_cid, "left for the lord's majority: " + str(line))
        return True
    except Exception as exc:
        print(f"[regency_rule] wait not kept: {exc}")
        return False


def note_waiting_motion(conn, regent_cid, key, line):
    """council_recs.add: a carried EXCLUDED motion is held for the lord."""
    return _wait(conn, regent_cid, "motion", key, line or key)


def waiting(conn):
    try:
        return [dict(w) for w in _state(conn)[1]["waiting"]]
    except Exception:
        return []


def pending_log(conn):
    try:
        return [dict(x) for x in _state(conn)[1]["log"]]
    except Exception:
        return []


def recent(conn):
    """What the regent decided and the lord has been TOLD (digested), newest last - for the
    docket's 'decided' list. Undigested decisions are not shown: he does not know them yet."""
    try:
        return [dict(x) for x in _state(conn)[1]["recent"]]
    except Exception:
        return []


# ------------------------------------------------------------------ the decisions

def _verb(choice):
    return {"accept": "accepted", "refuse": "refused", "join": "answered the call of",
            "pay": "paid the ransom asked by", "counter_ransom": "offered coin in place of the price asked by",
            "void": "found moot"}.get(choice, choice)


def decide(conn, inst, reg, day):
    """(choice, why) for one arrived instrument, by the AI function that answers it for an AI
    ruler, the regent deciding. choice None = it WAITS (an excluded act); 'void' = moot."""
    kind = inst.get("kind") or ""
    p = inst.get("payload") or {}
    rc = reg["regent_cid"]
    iid = inst.get("id") or ""
    day = int(day)
    if kind == "alliance_offer":
        from db import alliances as al
        ta, tb, against = p.get("ta", ""), p.get("tb", ""), p.get("against", "")
        if al.offer_why(conn, ta, tb, against):
            return "void", "moot"
        pr = al.alliance_p(conn, inst["from_cid"], rc, ta, tb, day, p.get("via", "letter"),
                           against=against)
        ok = al.h01(f"alliance|{iid}") < pr
        # the regent is always in view: his MODEL chooses between the two legal answers
        m = ruler_mind.choose_binary(
            conn, rc, "alliance_offer", ok, pr,
            {"offer": dp.narrate(conn, inst), "from": ruler_mind.regard_facts(
                conn, rc, inst["from_cid"]), "deciding_for": "the child lord's house",
             "odds_of_accepting": round(float(pr), 3)}, ref=iid,
            accept_label="accept the alliance", refuse_label="refuse it")
        if m.get("held"):
            return "hold", "ruling asked"      # his model is being asked off the tick: next pass
        return ("accept" if m["accept"] else "refuse"), "alliance_p"
    if kind == "call_to_arms":
        from db import alliances as al
        war = al._war_live(conn, p.get("war_id", ""))
        call = al.load_state(conn)["calls"].get(p.get("call_id", ""))
        if not war or not call:
            return "void", "moot"
        ctx = al._we().WarContext(conn, day)
        pr = al.call_p(conn, ctx, war, p["side"], p["ally_tid"], inst["from_cid"], rc)
        return ("join" if al.h01(f"call|{iid}") < pr else "refuse"), "call_p"
    if kind == "peace_offer":
        from db import peace_terms as pt
        war = pt._live_war(conn, p.get("war_id", ""))
        if not war:
            return "void", "moot"
        sender_side = p.get("sender_side")
        recv = pt.other(sender_side)
        if p.get("mode") == "capitulate":
            return "accept", "capitulate"
        winner = p.get("winner_side")
        basket = list(p.get("basket") or [])
        pr = pt.price(basket)
        cost = pr if winner == sender_side else (0 if winner == "white" else -pr)
        if cost > 0 and land_terms(basket, conn, war):
            return None, "land"          # the crown or a vassalage: the lord's, at his majority
        ok, why = pt.acceptance(conn, war, recv, rc, cost, day)
        # in view: the regent's model chooses - but terms the realm cannot bear (why == 'terms')
        # are a hard bar, not a temper, and stay refused
        m = ruler_mind.choose_binary(
            conn, rc, "peace_offer", ok, 0.0 if why == "terms" else 1.0 - pt.REFUSAL_P,
            {"offer": dp.narrate(conn, inst), "from": ruler_mind.regard_facts(
                conn, rc, inst["from_cid"]), "deciding_for": "the child lord's realm",
             "terms_bearable": why != "terms"}, ref=iid, can_accept=why != "terms",
            accept_label="accept the terms", refuse_label="refuse them; the war goes on")
        if m.get("held"):
            return "hold", "ruling asked"
        return ("accept" if m["accept"] else "refuse"), why or "acceptance"
    if kind == "ransom_demand":
        from db import dungeon as dg
        cid = p.get("cid") or ""
        e = dg.edge_of(conn, cid)
        if not e or not dg._alive(conn, cid) or (p.get("captor_top") and e[0] != p.get("captor_top")):
            return "void", "moot"
        price = int(p.get("price") or 0)
        have, pp = dg.ransom_odds(conn, inst.get("to_cid") or "", cid,
                                  p.get("payer_top") or "", decider=rc)
        if have < price:
            return "refuse", "poor"
        return ("pay" if dg.h01(f"ransom|{iid}") < pp else "refuse"), "ransom_odds"
    if kind == "price_demand":
        from db import dungeon as dg
        cid, ctop = p.get("cid") or "", p.get("captor_top") or ""
        if not dg.is_prisoner_of(conn, cid, ctop):
            return "void", "moot"
        arg = str(p.get("price") or "")
        # EXCLUDED: a regent never swears fealty or alienates land for a child lord.
        if arg == "fealty" or arg.startswith("cede:"):
            return "refuse", "excluded"
        cg = int(p.get("counter_gold") or 0)
        if cg > 0 and dg._player_coin_source(conn, cid, cg, ctop):
            return "counter_ransom", "coin_buyout"
        return "refuse", "regent_refuses_price"
    return "void", "unknown kind"


def sweep_instruments(conn, day, reg):
    """Decide every instrument that has arrived for the child: answer it through diplomacy's own
    answer (the on_answer the player's chip would run), mark it decided by the regent, keep the
    line. A WAITING one is dropped from the pending list and held. -> the number decided."""
    pid, rc = reg["ruler_cid"], reg["regent_cid"]
    st = dp.load_state(conn)
    todo = sorted(
        (i for i in st["instruments"].values()
         if i.get("state") == "arrived" and i.get("to_cid") == pid
         and i.get("kind") in SWEEP_KINDS and not i.get("regent_decided")
         and not i.get("regent_waits")),
        key=lambda i: (int(i.get("arrived_day") or 0), i["id"]))
    n = 0
    for inst in todo:
        iid = inst["id"]
        try:
            choice, why = decide(conn, inst, reg, day)
            if choice == "hold":
                continue                 # his ruling is being asked off the tick; it stays arrived
            narr = dp.narrate(conn, inst)
            if choice is None:
                def _hold(i, s):
                    i["regent_waits"] = True
                    i["regent_hold"] = True
                    if iid in s["pending"]:
                        s["pending"].remove(iid)
                dp.edit_instrument(conn, iid, _hold)
                _wait(conn, rc, "instrument", iid, narr)
                continue
            if choice == "void":
                dp.void(conn, iid, "regent")
                continue
            res = dp.answer(conn, iid, choice, int(day))
            if not res.get("ok"):
                print(f"[regency_rule] {iid} not answered: {res.get('reason')}")
                continue
            dp.edit_instrument(conn, iid, lambda i, s: i.update(
                regent_decided=rc, regent_hold=True))
            record(conn, rc, f"{_verb(choice)} - {narr}", mind=(inst.get("kind") or "", iid))
            n += 1
        except Exception as exc:
            print(f"[regency_rule] {iid} not decided: {exc}")
    return n


def visit_answer(conn, v, regent_cid, pid):
    """(answer 'yes'|'no', why) to a visit proposed to the lord: the regent answers as the
    lord's host would (visits.verdict, then visits._willingness read for the regent). The
    ward is not sent abroad as a guest unless duty or homage binds him."""
    from db import visits
    # the one visit rule, with the regent deciding in the ward's stead (visits.npc_answer's
    # `decider`, 11-05 - replaced a shim that swapped the lord's id for the regent's)
    ans = visits.npc_answer(conn, v["id"], decider=regent_cid)
    if not ans:
        return "no", "not a proposal awaiting him"
    if ans.get("held"):
        return "hold", "ruling asked"        # his model is being asked off the tick: next pass
    ref = f"{v['id']}|{int(v.get('round') or 0)}"
    if ans["answer"] == "yes" and v.get("guest") == pid \
            and (v.get("purpose") or "") not in ("homage", "summons"):
        ruler_mind.forget("visit_answer", ref)       # the server overrode his word
        return "no", "ward stays home"   # a child is sent abroad only when duty binds him
    if ans["answer"] == "another_time":
        ruler_mind.forget("visit_answer", ref)
        return "no", ans.get("why") or "another_time"   # a regent does not haggle days
    return ans["answer"], ans.get("why") or ""


def sweep_visits(conn, day, reg):
    """Answer every visit proposed to the lord, as the regent. -> the number answered."""
    from db import visits
    pid, rc = reg["ruler_cid"], reg["regent_cid"]
    n = 0
    for v in visits.live_for(conn, pid):
        if v.get("state") != "proposed" or visits.answerer_cid(v) != pid:
            continue
        try:
            ans, why = visit_answer(conn, v, rc, pid)
            if ans == "hold":
                continue                 # stays proposed; the ruling is found next pass
            visits.record_last(conn, v["id"], rc, ans, 0, why)
            who = v["host"] if v.get("guest") == pid else v["guest"]
            if ans == "yes":
                visits.agree(conn, v["id"])
            else:
                visits.decline(conn, v["id"])
            record(conn, rc, f"{'agreed to' if ans == 'yes' else 'declined'} a "
                             f"{v.get('purpose') or 'friendly'} visit with {_name(conn, who)}",
                   mind=("visit_answer", f"{v['id']}|{int(v.get('round') or 0)}"))
            n += 1
        except Exception as exc:
            print(f"[regency_rule] visit {v.get('id')} not answered: {exc}")
    return n


def on_held(conn, inst):
    """diplomacy._arrive held `inst` from the child. A REPLY (to what the regent sent in his
    name) is decided by nobody: it is kept as a line for the digest."""
    try:
        if inst.get("kind") in REPLY_KINDS:
            inst["regent_decided"] = "reply"
            rules_ = rules(conn, inst.get("to_cid"))
            if rules_:
                # news of what he sent, not a decision of his: the digest carries it, no memory
                record(conn, rules_["regent_cid"], dp.narrate(conn, inst), remember=False)
    except Exception as exc:
        print(f"[regency_rule] reply not kept: {exc}")


def note_initiative(conn, regent_cid, line):
    """The regent began something in the ward's name (a match, a pact, an envoy, a work): kept as a
    data line for the digest, like a decision."""
    record(conn, regent_cid, line)


def note_contract(conn, regent_cid, inst, noun, who, outcome):
    """contracts: the regent answered a match or an arrangement for the child's house."""
    word = {"accepted": "accepted", "refused": "refused", "void": "found moot"}.get(outcome, outcome)
    record(conn, regent_cid, f"{word} the {noun} proposed by {who}",
           mind=("match_offer", (inst or {}).get("id") or ""))


# ------------------------------------------------------------------ making peace

def maybe_sue(conn, war, day):
    """The regent sues for peace as a beaten AI crown does (peace_terms.maybe_ai_offer's mirror):
    the ward's side losing badly (or its goal fort fallen), once in AI_OFFER_COOLDOWN_DAYS, the
    largest concession he can afford - NEVER the crown's title or land (EXCLUDED_PEACE_TERMS).
    -> the instrument id, or None."""
    reg = rules(conn)
    if not reg or war.get("status") != "raging":
        return None
    from db import peace_terms as pt
    we = pt._we()
    side = we._player_belligerent(conn, war)
    if not side:
        return None
    d = pt.demand_for(war, side)
    sg = we.siege_state(war)
    fallen = bool(sg and sg.get("fallen_day"))
    if not (d <= pt.AI_OFFER_DEMAND or (side == "defender" and fallen and d < 0)):
        return None
    pid, rc, day = reg["ruler_cid"], reg["regent_cid"], int(day)
    if pt._riding_offer(conn, pid, war["id"]) or pt._recent_offer(
            conn, pid, war["id"], day, pt.AI_OFFER_COOLDOWN_DAYS):
        return None
    winner = pt.other(side)
    # LAND IN DEFEAT: a regent MAY cede a county to buy peace when the realm is losing badly (the
    # budget -d reaches the price of the main term only past a rout), never vassalage and never the
    # crown (cedes_land_only). Before 11-05 this was no_land=True for every suit; the leftover
    # "a beaten ward cannot lose land" let a war he could not win drag on until the field ended it.
    basket = pt._best_basket(conn, war, winner, -d, no_land=not cedes_land_only(conn, war),
                             no_vassal=True)
    if not basket:
        return None
    r = pt.send_offer(conn, war, side, winner, basket, day, via="envoy")
    if not r.get("ok"):
        return None
    iid = r["inst_id"]
    dp.edit_instrument(conn, iid, lambda i, s: i.update(regent_decided=rc))
    try:
        inst = dp.load_state(conn)["instruments"].get(iid) or {}
        record(conn, rc, f"sued for peace - {dp.narrate(conn, inst)}")
    except Exception as exc:
        print(f"[regency_rule] peace line not kept: {exc}")
    return iid


def note_war(conn, regent_cid, war_id, mind=None):
    """A war the regent declared in the ward's name (war_engine._evaluate_realm). `mind`:
    (decision_kind, ref) of the model's choice, for the reason in his memory."""
    try:
        from db import peace_terms as pt
        w = pt._war_any(conn, war_id)
        if w:
            n = pt._names(w)
            record(conn, regent_cid, f"declared the war of {n['attacker']} upon {n['defender']}",
                   mind=mind)
        else:
            record(conn, regent_cid, "declared a war", mind=mind)
    except Exception as exc:
        print(f"[regency_rule] war line not kept: {exc}")


# ------------------------------------------------------------------ governing the realm

def month_step(conn, day):
    """Once a month while the ward is a minor: the regent governs the ward's realm as an AI ruler
    does - the tax of each county, the table of the household, one work raised, the dearth met -
    by ruler_ai's OWN choice functions (his temper, his reserve, his keep-back for a war) carried
    out through the council's own door (finance_sweep.apply_decision), so the player's pipeline
    pays and builds exactly as it does for a carried motion. Nothing here gives anything away: a
    work is a repair or an improvement, never an alienation. -> the number of acts, or None."""
    reg = rules(conn)
    if not reg:
        return None
    t = regency._today(conn)
    mk = t.year * 12 + t.month
    st, rr = _state(conn)
    if int(rr.get("month") or 0) >= mk:
        return None
    rr["month"] = mk                       # the cursor first: a crash never doubles a month
    mem0 = rr.get("mem") if isinstance(rr.get("mem"), dict) else {}
    _save(conn, st, rr)
    try:
        res = _govern(conn, reg, t, mk, mem0)
        if res == HELD:
            st2, rr2 = _state(conn)
            rr2["month"] = mk - 1          # tomorrow's pass governs the month again
            _save(conn, st2, rr2)
            return None
        return res
    except Exception as exc:
        print(f"[regency_rule] month not governed: {exc}")
        return None


def _govern(conn, reg, t, mk, mem):
    from db import econ, finance_engine as fe, finance_sweep as fsw
    from db import finance_works as fw, npc_debt, ruler_ai as ra, temperament
    from db import econ_catalog as ec
    pid, rc = reg["ruler_cid"], reg["regent_cid"]
    vals = temperament.values_for(conn, [rc]).get(rc) or {}
    titles, lieges, demesne = fe._bulk_world(conn)
    held = sorted((x for x in titles.values() if x.get("holder") == pid),
                  key=lambda x: (-ra._TIER_ORDER.get(x["tier"], 0), x["id"]))
    if not held:
        return 0
    tid = held[0]["id"]
    counties = [(x["id"], demesne[x["id"]]["county"]) for x in held
                if x["tier"] == "Count" and x["id"] in demesne and demesne[x["id"]].get("county")]
    pool = [tid] + [c for c, _ in counties if c != tid]
    gold = sum(int(titles[p]["gold"]) for p in pool)
    state = fe._load_state(conn)
    strengths = ra.realm_strengths(titles, lieges)
    reserve = ra.reserve_of(vals, 0, 0, ra.war_chest_of(strengths.get(tid, 0)))
    spendable = gold - reserve
    status = npc_debt.status_of(state, tid)
    econ_st = econ.load(conn)
    unrest = state.get("unrest") or {}
    tax_rates = state.get("tax") or {}
    tax_next = state.get("tax_next") or {}
    mem = dict(mem or {})
    tax_month = dict(mem.get("tax_month") or {})
    unrest3 = {k: list(v) for k, v in (mem.get("unrest3") or {}).items()}
    acts = []                              # (kind, title_id, args, line)
    held_any = False                       # a tax choice is still with his model (off the tick)
    mind_of = {}                         # line -> (decision_kind, ref) a model choice was made under

    # the table of the household: lean in want, customary otherwise (the lordly table needs the
    # customary bill, which only the account knows)
    cur_table = ((state.get("policy") or {}).get(tid) or {}).get("table", "customary")
    last_t = mem.get("table_month")
    if last_t is None or mk - int(last_t) >= ra.TABLE_HOLD_MONTHS:
        want_t = ra.table_choice(vals, status, False, gold, 0, cur_table)
        if want_t != cur_table:
            acts.append(("set_policy", tid, {"table": want_t}, f"set the household to a {want_t} table"))
            mem["table_month"] = mk

    # the tax of each county, three months between changes; never harsh in a dearth
    dearth = []
    for ctid, county in counties:
        u_now = int(unrest.get(ctid, 0))
        hist = (unrest3.get(ctid, []) + [u_now])[-3:]
        unrest3[ctid] = hist
        band = econ.band_of(econ_st, county) if isinstance(econ_st, dict) else ec.BAND_ENOUGH
        if band in (ec.BAND_DEARTH, ec.BAND_FAMINE):
            dearth.append((ctid, county))
        cur = tax_rates.get(ctid, "customary")
        pend = tax_next.get(ctid)
        if band in (ec.BAND_DEARTH, ec.BAND_FAMINE) and (cur == "harsh" or pend == "harsh"):
            want = "customary"
        else:
            last = tax_month.get(ctid)
            if last is not None and mk - int(last) < ra.TAX_HOLD_MONTHS:
                continue
            want = ra.tax_choice(vals, u_now, hist, gold, reserve, band=band, cur=cur)
            if want != (pend or cur):
                # a change is about to be set: in view, the regent's MODEL chooses among the
                # rates the realm may bear (never harsh in a dearth or a famine)
                bar = (ec.BAND_DEARTH, ec.BAND_FAMINE)
                legal = [r for r in ("light", "customary", "harsh")
                         if not (r == "harsh" and band in bar)]
                m = ruler_mind.choose(
                    conn, rc, "set_tax",
                    [{"id": r, "label": f"{r} tax", "server_p": 1.0 if r == want else 0.0}
                     for r in legal],
                    {"county": fw._county_name(conn, county), "rate_now": pend or cur,
                     "unrest_now": u_now, "unrest_last_3_months": hist, "food_band": str(band),
                     "chest_gold": gold, "reserve": reserve},
                    ref=f"{ctid}|{mk}", server_pick=want)
                if m.get("held"):
                    held_any = True            # his model is being asked off the tick
                    want = pend or cur
                else:
                    want = m["choice"]
                    mind_of[f"set the tax of {fw._county_name(conn, county)} to {want}"] = \
                        ("set_tax", f"{ctid}|{mk}")
        if want != (pend or cur):
            acts.append(("set_tax", ctid, {"rate": want},
                         f"set the tax of {fw._county_name(conn, county)} to {want}"))
            tax_month[ctid] = mk

    # a dearth is met by his temper (open the barn, buy grain, or nothing)
    for ctid, county in dearth:
        dk = ra.dearth_choice(vals, can_afford=spendable > 0)
        if dk:
            acts.append((dk, ctid, {"county_id": county},
                         f"met the dearth at {fw._county_name(conn, county)}"))

    # one work, if his keyed roll turns him to building, the realm is not at war, the books are
    # sound and the chest covers the whole cost beyond his reserve
    at_war = ra._wars_by_top(conn)
    fighting = tid in at_war or ra._realm_top(lieges, tid) in at_war
    mkey = f"{t.year:04d}-{t.month:02d}"
    if spendable > 0 and counties and not fighting and status == npc_debt.SOLVENT \
            and ra.wants_to_build(tid, mkey, vals) and isinstance(econ_st, dict):
        cands = []
        for ctid, county in counties:
            works = fw.works_of(fw._county_blob(conn, county))
            if works["active"]:
                continue
            villages = int((demesne.get(ctid) or {}).get("Village") or 0)
            for key in ra.ECON_WORKS:
                if key not in fw.WORKS or str(key).startswith("ind:") or key in works["built"]:
                    continue
                cost = int(fw.WORKS[key]["cost_d"])
                if cost * ra.NPC_BUILD_COVER > spendable:
                    continue
                pay = fw.monthly_return_d(econ_st, county, key, villages) / float(max(1, cost))
                if pay <= 0.0:
                    continue
                ok, _why = fw.can_start(conn, state, {"id": ctid, "tier": "Count", "holder_cid": pid},
                                        county, key)
                if ok:
                    cands.append((-round(pay, 6), ra.h01(f"regency_work|{tid}|{county}|{key}|{mkey}"),
                                  ctid, county, key))
        if cands:
            _p, _h, ctid, county, key = sorted(cands)[0]
            acts.append(("start_work", tid, {"title_id": ctid, "county_id": county, "key": key},
                         f"had the {fw.WORKS[key]['name']} raised at {fw._county_name(conn, county)}"))

    if held_any:
        # nothing is done and nothing saved: the whole month is governed again tomorrow, when
        # the ruling is in (month_step winds its cursor back); every choice reads from the
        # state as it then stands
        return HELD

    done = 0
    for kind, title_id, args, line in acts:
        res = fsw.apply_decision(conn, fe, pid, title_id, {"kind": kind, "args": args}, by="regent")
        if res.get("ok"):
            done += 1
            record(conn, rc, line, mind=mind_of.get(line))
    st, rr = _state(conn)
    rr["mem"] = {"tax_month": tax_month, "unrest3": unrest3, "table_month": mem.get("table_month")}
    _save(conn, st, rr)
    return done


# ------------------------------------------------------------------ the petitions

def settle_petitions(conn, day, reg, riding=()):
    """petitions.daily, while the ward is a minor: the regent hears every petition the day after it
    was made, by his own regard of the petitioner (an opinion at or above nought grants), in the
    ward's name. EXCLUDED_PETITION_KINDS (the sale of land) are not decided - the caller freezes
    their clock and they wait for his majority. An appeal is its contract's, not decided here.
    -> the number settled."""
    from db import guests, petitions
    pid, rc = reg["ruler_cid"], reg["regent_cid"]
    n = 0
    for p in petitions.open_petitions(conn):
        if p.get("kind") == "appeal" or p.get("kind") in EXCLUDED_PETITION_KINDS:
            continue
        if int(p.get("asked_day") or 0) >= int(day) or p["id"] in riding:
            continue
        choice = "grant" if guests._opinion_of(conn, rc, p["cid"]) >= 0 else "refuse"
        res = petitions.answer(conn, pid, p["id"], choice, by=rc)
        if res.get("ok"):
            n += 1
            record(conn, rc, f"{'granted' if choice == 'grant' else 'refused'} "
                             f"{p.get('name') or 'a petitioner'}'s petition for {p.get('ask') or 'a favour'}")
    return n


# ------------------------------------------------------------------ the digest, the majority

def tell_digest(conn, day, final=False):
    """What the regent decided, to the child as ONE letter from the regent (the officer_digest
    lane: the model writes it from these facts, or it waits). Every DIGEST_DAYS; `final` at his
    majority. -> the letter id, or None."""
    try:
        st, rr = _state(conn)
        log = rr["log"]
        pid = _player(conn)
        if not log or not pid:
            return None
        if not final and int(day) - int(rr.get("last_digest") or 0) < DIGEST_DAYS:
            return None
        from db import bearer
        sender = rr.get("regent") or ""
        if not sender or not regency._free_adult(conn, sender):
            sender = next((x["cid"] for x in reversed(log)
                           if regency._free_adult(conn, x["cid"])), "")
        if not sender:
            return None
        facts = [f"{_name(conn, x['cid'])} decided in the lord's name: {x['line']}" for x in log]
        lid = bearer._letter_to_lord(conn, sender, pid, "regent_digest", facts,
                                     {"write_after": bearer._now_min(conn)})
        if lid:
            st, rr = _state(conn)
            rr["recent"] = (rr["recent"] + [
                {"cid": x["cid"], "name": _name(conn, x["cid"]), "line": x["line"],
                 "day": x.get("day")} for x in log])[-RECENT_BOUND:]
            rr["log"] = []
            rr["last_digest"] = int(day)
            _save(conn, st, rr)
        return lid
    except Exception as exc:
        print(f"[regency_rule] digest skipped: {exc}")
        return None


def release_held(conn):
    """His majority: the instruments held for him appear on his desk and his docket."""
    pid = _player(conn)
    descs = []

    def fn(st):
        for iid in sorted(st["instruments"]):
            inst = st["instruments"][iid]
            if (inst.get("to_cid") == pid and inst.get("kind") in SWEEP_KINDS
                    and inst.get("state") == "arrived" and inst.get("regent_hold")
                    and not inst.get("regent_decided")):
                inst.pop("regent_hold", None)
                inst.pop("regent_waits", None)
                if dp.answers_of(inst) and iid not in st["pending"]:
                    st["pending"].append(iid)
                descs.append({"sender": inst["from_cid"], "recipient": pid,
                              "body": dp.narrate(conn, inst), "intent": "news",
                              "instrument_id": iid, "deliver": "in"})
        return len(descs)

    n = dp.edit(conn, fn)
    dp.after_commit(conn, descs)
    return n


def on_majority(conn, day):
    """The lord has come of age: what waited reaches his docket, and what the regency decided is
    told him once (a last digest). Idempotent - the minor flag is cleared first."""
    st, rr = _state(conn)
    if not rr.get("minor"):
        return None
    rc = rr.get("regent") or ""
    rr["minor"] = False
    waiting_ = list(rr["waiting"])
    rr["waiting"] = []
    if rc:
        rr["log"].append({"cid": rc, "line": "the regency is ended; the lord is of age",
                          "day": int(day)})
    _save(conn, st, rr)
    out = {"instruments": 0, "motions": 0, "letter": None, "waited": len(waiting_)}
    try:
        out["instruments"] = release_held(conn)
    except Exception as exc:
        print(f"[regency_rule] held instruments not released: {exc}")
    try:
        from db import council_recs
        out["motions"] = council_recs.release_waiting(conn)
    except Exception as exc:
        print(f"[regency_rule] waiting motions not released: {exc}")
    out["letter"] = tell_digest(conn, day, final=True)
    try:
        pid = _player(conn)
        regency.end_if_over(conn, pid)
    except Exception as exc:
        print(f"[regency_rule] regency not closed: {exc}")
    return out


def daily(conn, day):
    """Once a day (diplomacy.daily_step, cursor-guarded): while the ward is a minor, the regent
    decides what has arrived for him and the digest goes out; the day he is of age, his
    majority. Cheap for every other world: one dob read."""
    pid = _player(conn)
    if not pid:
        return None
    minor_now = _minor_by_age(conn, pid)
    st, rr = _state(conn)
    if not minor_now and not rr.get("minor"):
        return None
    if not minor_now:
        return on_majority(conn, day)
    reg = rules(conn)
    if not reg:
        return None
    if not rr.get("minor") or rr.get("regent") != reg["regent_cid"]:
        rr["minor"] = True
        rr["regent"] = reg["regent_cid"]
        _save(conn, st, rr)
    sweep_instruments(conn, day, reg)
    sweep_visits(conn, day, reg)
    month_step(conn, day)
    tell_digest(conn, day)
    return reg
