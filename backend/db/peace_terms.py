"""
peace_terms — priced peace (Realm Statecraft wave 1, phase 1.2;
plans/realm-statecraft.md 1.2, Chips, Review findings 1, 2, 13, 15).

THE SCALE. The war LEDGER keeps its constants (a rescale would lengthen every
war). What the player and the pricing read is DEMAND:

    demand(score) = score * 100 / SCORE_CAPITULATE        (60 -> 100)

A side's demand is its own view: the attacker's is +score, the defender's is
-score. Nothing the client sees is a raw ledger number (war_api.py's law): a
sentence, or a price in demand points on the terms composer (the offer's own
currency). No host sizes.

THE TABLE. Terms are priced in demand points. A peace is a BASKET of term ids:

    main               75   the war's cause (transfer_title / transfer_de_facto /
                            independence / convert_state_religion /
                            depose_to_heir), attacker only; raids have none
    vassalage          45   transfer_de_facto INSTEAD of the title (only for a
                            cause whose main term is transfer_title)
    gold:10..gold:50    5   per ten per cent of the loser's treasury, max 25;
                            the amount is computed the day it is APPLIED
    release_prisoners  10
    renounce_claim     30   defender's term: the attacker's CLAIM_ON the goal
    (empty basket)      0   white peace (it also frees the war's prisoners, as
                            every white peace always has)

OFFERS ride the diplomacy courier as the instrument kind `peace_offer`:
  payload {war_id, sender_side, winner_side, basket, mode, ask}
  mode 'terms' | 'capitulate'; winner_side 'attacker'|'defender'|'white';
  ask True = an AI offer waiting on the lord's Accept/Refuse.
  ON ARRIVAL (the day's facts) the enemy accepts iff

      cost_to_them <= -their_demand + patience - pride

  patience = 20 * min(1, war_age / 540); pride = (boldness + honour) / 10 from
  temperament.values_of; keyed refusal dice h01("peace|war|day") < 0.15. A war
  that already ended makes the instrument void. The answer rides back as a
  `peace_reply` instrument (reply_of) whose text is FIXED NARRATION of terms and
  outcome - never a soul's first-person line (NO CANNED VOICE), never the post
  engine's understudy. SEAM: payload['cover'] is where a model-written covering
  line can be set later; with none, the letter is narration only.

AI-vs-AI wars keep today's end rules; the AI offers only to the PLAYER, only
from `maybe_ai_offer` (the war engine's weekly campaign step).
"""
import math

from db import diplomacy as dp
from db import ruler_mind

PRICE_MAIN = 75
PRICE_VASSALAGE = 45
PRICE_GOLD_PER_10 = 5
PRICE_GOLD_MAX = 25
PRICE_RELEASE = 10
PRICE_RENOUNCE = 30
PRICE_HOSTAGE = 25
PRICE_RAID_LOOT = 15
GOLD_PCTS = (10, 20, 30, 40, 50)
RAID_GOLD_PCTS = (10, 20)
RAID_GOLD_CAP_X = 12000

PATIENCE_MAX = 20.0
PATIENCE_DAYS = 540
PRIDE_DIV = 10.0
REFUSAL_P = 0.15
AI_OFFER_DEMAND = -60          # the AI side offers at/under this demand ...
AI_OFFER_COOLDOWN_DAYS = 30    # ... or once its goal fort fell; one per 30 days
PLAYER_RETRY_DAYS = 7          # a refused lord waits a week to ask again
HOSTAGE_DEMAND_BONUS = 15      # per close kin/heir/spouse held PRISONER_OF
HOSTAGE_DEMAND_CAP = 30        # max hostage leverage bonus per side

_TENTHS = {10: "a tenth", 20: "a fifth", 30: "three tenths",
           40: "two fifths", 50: "half"}


def _we():
    from db import war_engine
    return war_engine


# ------------------------------------------------------------------ the scale

def demand(score):
    """Ledger score (the winning side's sign) -> demand points."""
    return float(score) * 100.0 / _we().SCORE_CAPITULATE


def demand_for(war, side):
    """A side's own demand: attacker +score, defender -score."""
    s = int(war["score"])
    return demand(s if side == "attacker" else -s)


def hostage_bonus(conn, war, side):
    """+HOSTAGE_DEMAND_BONUS per living enemy close kin/heir/spouse held PRISONER_OF `side`, capped +30."""
    if conn is None or not war or side not in ("attacker", "defender"): return 0
    my_top, opp_top = war.get(f"{side}_title") or "", war.get(f"{other(side)}_title") or ""
    opp_ruler = _ruler(conn, opp_top) if opp_top else ""
    if not my_top or not opp_ruler: return 0
    cids = [r[0] for r in _we()._rows(conn, "MATCH (c:Character)-[:PRISONER_OF]->(t:TitleNode {id: $t}) WHERE NOT coalesce(c.is_dead, false) RETURN DISTINCT c.id ORDER BY c.id", {"t": my_top})]
    if not cids: return 0
    from db import war_leaguer as _wl
    return min(HOSTAGE_DEMAND_CAP, sum(1 for c in cids if _wl._hostage_rel(conn, opp_ruler, opp_top, c) in ("spouse", "heir", "kin")) * HOSTAGE_DEMAND_BONUS)

def effective_demand(conn, war, side):
    return demand_for(war, side) + hostage_bonus(conn, war, side) - hostage_bonus(conn, war, other(side))


def demand_sentence(d):
    d = float(d)
    if d >= 60:
        return "You hold the field entire; he would hear almost any terms."
    if d >= 30:
        return "The war runs well for you; he must give ground."
    if d >= 10:
        return "The war leans your way."
    if d > -10:
        return "Neither side has the better of it."
    if d > -30:
        return "The war leans against you."
    if d > -60:
        return "The war runs ill for you; you must give ground."
    return "You are all but beaten; he can name his own price."


def other(side):
    return "defender" if side == "attacker" else "attacker"


# ----------------------------------------------------------------- the table

def main_op(war):
    """The cause's main term op name, or None (a border raid has only gold)."""
    from db import war_catalog
    for op in war_catalog.get(war["cb"])["terms"]["attacker"]:
        if op["op"] not in ("gold_pct", "release_prisoners"):
            return op["op"]
    return None


def _gold_pct_of(tid):
    if isinstance(tid, str) and tid.startswith("gold:"):
        try:
            return int(tid.split(":", 1)[1])
        except Exception:
            return 0
    return 0


def price_of(tid):
    if tid == "main":
        return PRICE_MAIN
    if tid == "vassalage":
        return PRICE_VASSALAGE
    if tid == "raid_loot":
        return PRICE_RAID_LOOT
    if tid == "release_prisoners":
        return PRICE_RELEASE
    if tid == "renounce_claim":
        return PRICE_RENOUNCE
    if tid == "rebel_hostage":
        return PRICE_HOSTAGE
    pct = _gold_pct_of(tid)
    if pct:
        return min(PRICE_GOLD_MAX, PRICE_GOLD_PER_10 * (pct // 10))
    return 0


def price(basket):
    """Total price of a basket in demand points."""
    return sum(price_of(t) for t in (basket or []))


def _names(war):
    we = _we()
    det = we._det(war["detail"])
    return {"attacker": we._strip(det.get("atk_name", "")) or "the attacker",
            "defender": we._strip(det.get("def_name", "")) or "the defender",
            "goal": we._strip(det.get("goal_name", "")) or "the prize"}


def phrase(war, tid, winner):
    """Fixed narration of one term (third person, no voice)."""
    n = _names(war)
    loser = other(winner) if winner in ("attacker", "defender") else "defender"
    if tid == "main":
        op = main_op(war)
        if op == "transfer_title":
            return f"the claim to {n['goal']} is made good"
        if op == "transfer_de_facto":
            return f"{n['goal']} bows to {n[winner]}"
        if op == "independence":
            return f"{n['attacker']} is quit of its liege"
        if op == "convert_state_religion":
            return f"{n[loser]} takes up the faith of {n[winner]}"
        if op == "depose_to_heir":
            return f"the ruler of {n[loser]} is set aside for his heir"
        return "the cause is satisfied"
    if tid == "vassalage":
        return f"{n['goal']} becomes a vassal of {n[winner]}, the title staying where it is"
    if tid == "raid_loot":
        return f"the riders carry home their plunder from {n['goal']}"
    if tid == "release_prisoners":
        return "the prisoners are freed"
    if tid == "renounce_claim":
        return f"the claim upon {n['goal']} is renounced"
    if tid == "rebel_hostage":
        return f"the rebel lord of {n['attacker']} stands hostage at {n['defender']}'s seat for ninety days"
    pct = _gold_pct_of(tid)
    if pct:
        return f"{n[loser]} pays {_TENTHS.get(pct, 'a share')} of its treasury"
    return ""


def _has_prisoners(conn, war):
    we = _we()
    # D1: the dead are no prisoners to free (no term for a corpse).
    return bool(we._one(conn, "MATCH (c:Character)-[p:PRISONER_OF]->(:TitleNode) "
                              "WHERE p.war_id = $w AND NOT coalesce(c.is_dead, "
                              "false) RETURN count(p)",
                        {"w": war["id"]})[0])


def _has_claim(conn, war):
    cl = war.get("claimant_cid") or ""
    goal = war.get("goal_title") or ""
    if not cl or not goal:
        return False
    we = _we()
    row = we._one(conn, "MATCH (c:Character {id: $c})-[r:CLAIM_ON]->"
                        "(t:TitleNode {id: $g}) RETURN count(r)",
                  {"c": cl, "g": goal})
    return bool(row and row[0])


def _treasury(conn, top):
    we = _we()
    row = we._one(conn, "MATCH (t:TitleNode {id: $t}) RETURN coalesce(t.gold, 0)",
                  {"t": top})
    return int(row[0]) if row else 0


def _gold_listed(conn, top):
    """Is the gold indemnity on the table? When the loser's treasury holds
    something, yes. When it holds nothing, only if the lord may READ that
    treasury (realm_knowledge REAL): below it gold is ALWAYS offered - the
    settlement already caps the sum at what they hold - so its absence never
    tells the player a rival's chest is empty (Argon F1)."""
    if _treasury(conn, top) > 0:
        return True
    try:
        from db import realm_knowledge as rk
        pid = rk.player_id(conn)
        return bool(pid) and rk.tier_of(conn, pid, top) < rk.REAL
    except Exception as exc:
        print(f"[peace] treasury tier read skipped: {exc}")
        return False


def _is_stamped_raid(war):
    """True for a stamped border raid (detail.raid): keeps raid loot/capped
    terms instead of uncapped half-treasury indemnities."""
    return bool(_we()._is_raid(war))


def allowed_terms(conn, war, side):
    """The terms `side` may DEMAND of the other, priced: [{id, label, price,
    excludes?, options?}]. A white peace is always allowed and is the empty
    basket (not listed)."""
    loser = other(side)
    raid = _is_stamped_raid(war)
    out = []
    if side == "attacker":
        if raid:
            out.append({"id": "raid_loot",
                        "label": phrase(war, "raid_loot", side),
                        "price": PRICE_RAID_LOOT})
        else:
            op = main_op(war)
            if op:
                out.append({"id": "main", "label": phrase(war, "main", side),
                            "price": PRICE_MAIN, "excludes": ["vassalage"]})
                if op == "transfer_title":
                    out.append({"id": "vassalage",
                                "label": phrase(war, "vassalage", side),
                                "price": PRICE_VASSALAGE, "excludes": ["main"]})
    if (not (raid and side == "attacker")) and _gold_listed(conn, war[f"{loser}_title"]):
        pcts = RAID_GOLD_PCTS if raid else GOLD_PCTS
        opts = [{"id": f"gold:{p}", "pct": p, "price": price_of(f"gold:{p}"),
                 "label": phrase(war, f"gold:{p}", side)} for p in pcts]
        out.append({"id": "gold", "label": "Gold from the treasury",
                    "price": max(o["price"] for o in opts), "options": opts})
    if _has_prisoners(conn, war):
        out.append({"id": "release_prisoners",
                    "label": phrase(war, "release_prisoners", side),
                    "price": PRICE_RELEASE})
    if side == "defender" and _has_claim(conn, war):
        out.append({"id": "renounce_claim",
                    "label": phrase(war, "renounce_claim", side),
                    "price": PRICE_RENOUNCE})
    if side == "defender" and war.get("cb") == "cb_independence":
        out.append({"id": "rebel_hostage",
                    "label": phrase(war, "rebel_hostage", side),
                    "price": PRICE_HOSTAGE})
    return out


def _legal_ids(terms):
    ids = set()
    for t in terms:
        ids.add(t["id"])
        for o in t.get("options") or []:
            ids.add(o["id"])
    return ids


def clean_basket(conn, war, winner, basket):
    """(basket, error): ids validated against allowed_terms(winner); 'white'
    is the empty basket; one gold level; main XOR vassalage."""
    ids = []
    for t in basket or []:
        t = str(t)
        if t and t != "white" and t not in ids:
            ids.append(t)
    if not ids:
        return [], ""
    if winner not in ("attacker", "defender"):
        return None, "a white peace names no terms"
    legal = _legal_ids(allowed_terms(conn, war, winner))
    for t in ids:
        if t not in legal or t == "gold":
            return None, "those terms are not on the table"
    if "main" in ids and "vassalage" in ids:
        return None, "the title cannot be both taken and held in fealty"
    if sum(1 for t in ids if _gold_pct_of(t)) > 1:
        return None, "one sum of gold, not two"
    order = {"main": 0, "vassalage": 1, "raid_loot": 1, "renounce_claim": 2,
             "rebel_hostage": 2, "release_prisoners": 4}
    ids.sort(key=lambda t: (order.get(t, 3), t))
    return ids, ""


def ops_for(war, winner, basket):
    """The _apply_term op dicts for a basket (gold computed on application)."""
    if winner not in ("attacker", "defender"):
        return [{"op": "release_prisoners"}]    # a white peace frees the prisoned
    loser = other(winner)
    raid = _is_stamped_raid(war)
    ops = []
    for t in sorted(basket or [], key=lambda x: (
            {"main": 0, "vassalage": 1, "raid_loot": 1, "renounce_claim": 2,
             "rebel_hostage": 2, "release_prisoners": 4}.get(x, 3), x)):
        if t == "main":
            ops.append({"op": main_op(war)})
        elif t == "vassalage":
            ops.append({"op": "transfer_de_facto"})
        elif t == "raid_loot":
            ops.append({"op": "raid_loot"})
        elif t == "renounce_claim":
            ops.append({"op": "renounce_claim"})
        elif t == "rebel_hostage":
            ops.append({"op": "rebel_hostage", "days": 90, "opinion": -40})
        elif t == "release_prisoners":
            ops.append({"op": "release_prisoners"})
        elif _gold_pct_of(t):
            cap_x = RAID_GOLD_CAP_X if raid else 10 ** 9
            ops.append({"op": "gold_pct", "loser": loser,
                        "pct": _gold_pct_of(t) / 100.0, "cap_x": cap_x})
    return [o for o in ops if o.get("op")]


def apply(conn, war, side, basket, day_ord):
    """Apply a basket through the existing term ops. Called INSIDE
    war_engine._make_peace's transaction; `side` is the outcome (the winner
    or 'white'). Returns the applied-term records."""
    we = _we()
    applied = []
    for op in ops_for(war, side, basket):
        res = we._apply_term(conn, war, side, op, day_ord)
        if res:
            applied.append(res)
    return applied


# ------------------------------------------------------------------ the AI

def acceptance(conn, war, receiver_side, receiver_ruler, cost_to_them, day):
    """(accepts, why). `cost_to_them` is in demand points: what the receiver
    gives up (negative when he RECEIVES). Pure of side effects."""
    we = _we()
    their = effective_demand(conn, war, receiver_side)
    age = max(0, int(day) - int(war["started_day"]))
    patience = PATIENCE_MAX * min(1.0, age / float(PATIENCE_DAYS))
    try:
        from db import temperament
        v = temperament.values_of(conn, receiver_ruler)
        pride = (v.get("boldness", 0) + v.get("honour", 0)) / PRIDE_DIV
    except Exception:
        pride = 0.0
    if cost_to_them > -their + patience - pride + 1e-9:
        return False, "terms"
    if we.h01(f"peace|{war['id']}|{day}") < REFUSAL_P:
        return False, "pride"
    return True, ""


def _live_war(conn, war_id):
    we = _we()
    w = next((x for x in we.active_wars(conn) if x["id"] == war_id), None)
    return w if w and w["status"] == "raging" else None


def _ruler(conn, top):
    return _we().WarContext(conn, 0).ruler_of(top)


# ------------------------------------------------------------ the instruments

def _name_of(conn, viewer, cid):
    return dp.label_of(conn, viewer, cid)


def _narrate_offer(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    a = _name_of(conn, pid, inst["from_cid"])
    b = _name_of(conn, pid, inst["to_cid"])
    war = _war_any(conn, p.get("war_id", ""))
    if not war:
        return f"{a} offers {b} terms of peace."
    n = _names(war)
    head = f"In the war of {n['attacker']} upon {n['defender']}, "
    winner = p.get("winner_side")
    if p.get("mode") == "capitulate":
        text = (head + f"{a} yields to {b} all that the war was fought for.")
    elif winner not in ("attacker", "defender"):
        text = head + f"{a} offers {b} a white peace, each keeping his own."
    else:
        bits = "; ".join(phrase(war, t, winner) for t in p.get("basket") or [])
        sender_wins = winner == p.get("sender_side")
        who = f"{b} is asked to grant" if sender_wins else f"{a} will grant"
        text = (head + f"{a} offers {b} peace on these terms, which {who}: "
                f"{bits or 'none'}.")
    # SEAM: a model-written covering line goes here when one exists; until
    # then the letter is narration only (no first-person voice, no understudy).
    cover = str(p.get("cover") or "").strip()
    return text + (f" {cover}" if cover else "")


def _narrate_reply(conn, inst):
    p = inst.get("payload") or {}
    pid = dp.player_id(conn)
    a = _name_of(conn, pid, inst["from_cid"])
    out = p.get("outcome")
    if out == "accepted":
        text = f"{a} has accepted the terms; the war is done."
    elif out == "void":
        text = f"The war was done before your terms reached {a}."
    else:
        text = f"{a} has refused the terms; the war goes on."
    cover = str(p.get("cover") or "").strip()   # SEAM, as above
    return text + (f" {cover}" if cover else "")


def _war_any(conn, war_id):
    we = _we()
    row = we._one(conn, "MATCH (w:WarNode {id: $id}) RETURN w.id, w.cb, "
                        "w.attacker_title, w.defender_title, w.goal_title, "
                        "w.claimant_cid, w.started_day, w.status, w.score, "
                        "w.holy, w.detail, w.tier", {"id": war_id})
    if not row:
        return None
    keys = ("id", "cb", "attacker_title", "defender_title", "goal_title",
            "claimant_cid", "started_day", "status", "score", "holy",
            "detail", "tier")
    return dict(zip(keys, row))


def _spawn_reply(inst, outcome):
    return {"spawn": {"kind": "peace_reply", "from_cid": inst["to_cid"],
                      "to_cid": inst["from_cid"],
                      "from_title": inst.get("to_title", ""),
                      "to_title": inst.get("from_title", ""),
                      "payload": {"war_id": (inst["payload"] or {}).get("war_id"),
                                  "outcome": outcome, "cover": ""},
                      "reply_of": inst["id"]}}


def _note_answer(conn, inst, war, ok, p):
    """The ruler who answered peace terms keeps the decision in his ledger (ruler_mind: only when
    it touches the lord's realm or a soul the lord knows). Never raises."""
    try:
        ruler_mind.reconcile("peace_offer", inst["id"], "accept" if ok else "refuse")
        n = _names(war)
        ruler_mind.note(
            conn, inst["to_cid"], "peace_offer",
            {"what": f"{'accepted' if ok else 'refused'} terms of peace in the war of "
                     f"{n['attacker']} upon {n['defender']}",
             "with": ruler_mind._name(conn, inst["from_cid"]),
             "outcome": "accepted" if ok else "refused"},
            others=[inst["from_cid"]], ref=inst["id"])
    except Exception as exc:
        print(f"[peace] answer not kept: {exc}")


def _arrive_offer(conn, inst, day):
    p = inst.get("payload") or {}
    present = p.get("via") == "present"
    we = _we()
    war = _live_war(conn, p.get("war_id", ""))
    if p.get("ask"):
        # An AI offer reaching the lord: it waits on Accept/Refuse. A war that
        # ended on the road makes it void.
        if not war:
            inst["state"] = "void"
        return []
    if not war:
        inst["state"] = "void"
        p["outcome"] = "void"
        return [] if present else [_spawn_reply(inst, "void")]
    receiver_side = other(p["sender_side"])
    if p.get("mode") == "capitulate":
        ok = True
    else:
        winner = p.get("winner_side")
        pr = price(p.get("basket"))
        if winner == p["sender_side"]:
            cost = pr            # the sender demands: the receiver gives
        elif winner == "white":
            cost = 0
        else:
            cost = -pr           # the sender concedes: the receiver receives
        ok, _why = acceptance(conn, war, receiver_side, inst["to_cid"], cost, day)
        # under the lord's eyes the receiving ruler's MODEL chooses (terms the realm cannot bear
        # stay refused: a hard bar, not a temper) - ruler_mind, user 11-05
        m = ruler_mind.choose_binary(
            conn, inst["to_cid"], "peace_offer", ok, 0.0 if _why == "terms" else 1.0 - REFUSAL_P,
            {"from": ruler_mind.regard_facts(conn, inst["to_cid"], inst["from_cid"]),
             "terms": _narrate_offer(conn, inst), "terms_bearable": _why != "terms"},
            ref=inst["id"], can_accept=_why != "terms",
            accept_label="accept the terms", refuse_label="refuse them; the war goes on")
        if m.get("held"):
            return [{"hold": True}]     # the ruler's model is being asked off the tick: next pass
        ok = m["accept"]
    _note_answer(conn, inst, war, ok, p)
    if ok:
        if p.get("mode") == "capitulate":
            we._make_peace(conn, war, receiver_side, day, [])
        else:
            we._make_peace(conn, war, p.get("winner_side"), day, [],
                           terms=list(p.get("basket") or []))
        after = _war_any(conn, war["id"])
        if not after or after["status"] != "ended":
            ok = False      # the peace rolled back: nothing was struck
    outcome = "accepted" if ok else "refused"
    p["outcome"] = outcome
    if present:
        inst["state"] = "answered"
        return []
    return [_spawn_reply(inst, outcome)]


def _offer_answers(inst):
    if (inst.get("payload") or {}).get("ask"):
        return [{"id": "accept", "label": "Accept the terms"},
                {"id": "refuse", "label": "Refuse them"}]
    return []


def _answer_offer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    war = _live_war(conn, p.get("war_id", ""))
    if choice == "refuse":
        return [{"line": "You refuse the terms. The war goes on."}]
    if not war:
        return [{"line": "The war is already done; the terms come too late."}]
    we = _we()
    we._make_peace(conn, war, p.get("winner_side"), int(day), [],
                   terms=list(p.get("basket") or []))
    after = _war_any(conn, war["id"])
    if not after or after["status"] != "ended":
        return [{"line": "The clerks could not strike the peace; the war goes on."}]
    return [{"line": "The terms are struck, and the heralds cry the peace."}]


dp.register_kind("peace_offer", arrive=_arrive_offer, answers=_offer_answers,
                 on_answer=_answer_offer, narrate=_narrate_offer)
dp.register_kind("peace_reply", narrate=_narrate_reply)


# --------------------------------------------------------------- the player

def _today(conn):
    return dp._today(conn)


def _player_side(conn):
    we = _we()
    pid, top = we._player_top(conn)
    return (top or ""), (pid or "")


def _enemy(conn, war, side):
    if side in ("attacker", "defender"):
        es = other(side)
        top = war[f"{es}_title"]
        return es, top, _ruler(conn, top)
    es = "defender" if war.get("attacker_title") == side else "attacker"
    top = war[f"{es}_title"]
    ruler = conn.ruler_of(top) if hasattr(conn, "ruler_of") else _ruler(conn, top)
    return top, ruler


def _recent_offer(conn, pid, war_id, day, days=None):
    if days is None:
        war_id = pid
        pid = dp.player_id(conn)
        days = PLAYER_RETRY_DAYS
    st = dp.load_state(conn)
    for i in st["instruments"].values():
        if (i.get("kind") == "peace_offer" and i.get("from_cid") == pid
                and (i.get("payload") or {}).get("war_id") == war_id
                and day - int(i.get("sent_day") or 0) < days):
            return i
    return None


def _riding_offer(conn, pid, war_id=None):
    if war_id is None:
        war_id = pid
        pid = dp.player_id(conn)
    st = dp.load_state(conn)
    return any(i.get("kind") == "peace_offer" and i.get("from_cid") == pid
               and i.get("state") == "riding"
               and (i.get("payload") or {}).get("war_id") == war_id
               for i in st["instruments"].values())


def _my_war(conn, war_id, _my_top=None):
    we = _we()
    war = _live_war(conn, war_id)
    if not war:
        return None, None, {"ok": False, "reason": "no such war still rages"}
    side = we._player_belligerent(conn, war)
    if not side:
        return None, None, {"ok": False, "reason": "this war is not yours to end"}
    return war, side, None


def compose(conn, war_id):
    """The composer's read: the terms on the table with prices, the demand as
    a sentence AND the number, the courier's ETA."""
    war, side, err = _my_war(conn, war_id)
    if err:
        return err
    hb = int(hostage_bonus(conn, war, side) - hostage_bonus(conn, war, other(side)))
    d = math.floor(demand_for(war, side) + hb)
    es, etop, eruler = _enemy(conn, war, side)
    if d >= 0:
        mode, winner = "demand", side
    else:
        mode, winner = "concession", es
    pid = dp.player_id(conn)
    eta = dp.courier_days(conn, dp.where_is(conn, pid),
                          dp.where_is(conn, eruler)) if eruler else 0
    return {"ok": True, "war_id": war_id, "mode": mode,
            "demand": int(d), "hostage_bonus": hb, "sentence": demand_sentence(d),
            "terms": allowed_terms(conn, war, winner),
            "eta_days": int(eta),
            "eta_line": (f"A rider needs about {eta} day{'s' if eta != 1 else ''} "
                         f"to reach him." if eta else ""),
            "lines": []}


def send_offer(conn, war, side, winner, basket, day, *, capitulate=False,
               via="envoy"):
    """Seal and send a peace_offer to the enemy ruler. Returns the envelope."""
    es, etop, eruler = _enemy(conn, war, side)
    if not eruler:
        return {"ok": False, "reason": "there is no one on the other side to hear it"}
    pid = dp.player_id(conn)
    payload = {"war_id": war["id"], "sender_side": side, "winner_side": winner,
               "basket": list(basket or []),
               "mode": "capitulate" if capitulate else "terms",
               "ask": False, "cover": ""}
    if via and via != "envoy":
        payload["via"] = via
    my_top = war[f"{side}_title"]
    sent = dp.send(conn, "peace_offer", pid, eruler, payload, day,
                   from_title=my_top, to_title=etop,
                   immediate=(via == "present"))
    dp.after_commit(conn, sent["letters"])
    return {"ok": True, "sent": via != "present",
            "arrive_day": int(sent["arrive_day"]),
            "inst_id": sent["id"], "lines": []}


def offer(conn, war_id, basket, via="envoy"):
    """The player's priced offer (demands within his demand, or concessions
    when behind; a white peace always). `via='present'` delivers in the talk
    at once without spawning a peace_reply letter."""
    war, side, err = _my_war(conn, war_id)
    if err:
        return err
    pid = dp.player_id(conn)
    today = _today(conn)
    if _riding_offer(conn, pid, war_id):
        return {"ok": False, "reason": "your last offer is still on the road"}
    if _recent_offer(conn, pid, war_id, today, PLAYER_RETRY_DAYS):
        return {"ok": False, "reason": "their ear is still cold from the last asking"}
    d = math.floor(effective_demand(conn, war, side))
    es = other(side)
    ids = [str(t) for t in (basket or []) if str(t) and str(t) != "white"]
    if not ids:
        winner, clean = "white", []
    else:
        winner = side if d >= 0 else es
        clean, bad = clean_basket(conn, war, winner, ids)
        if bad:
            return {"ok": False, "reason": bad}
        if winner == side and price(clean) > d:
            return {"ok": False,
                    "reason": "those terms ask more than your standing in the war allows"}
    r = send_offer(conn, war, side, winner, clean, today, via=via)
    if r.get("ok"):
        if via == "present":
            inst = (dp.load_state(conn)["instruments"].get(r["inst_id"]) or {})
            p_out = (inst.get("payload") or {}).get("outcome")
            _es, _etop, eruler = _enemy(conn, war, side)
            ename = _name_of(conn, pid, eruler) if eruler else "They"
            if inst.get("state") == "riding" and not p_out:
                r.update({"accepted": False, "pending": True, "outcome": "pending",
                          "status": "pending",
                          "lines": [f"{ename} weighs the terms; their answer is not yet given."]})
            else:
                outcome = p_out or "refused"
                accepted = outcome == "accepted"
                line = (f"{ename} accepts the terms; the war is done."
                        if accepted else
                        (f"The war was done before your terms reached {ename}."
                         if outcome == "void" else
                         f"{ename} refuses the terms; the war goes on."))
                r.update({"accepted": accepted, "outcome": outcome,
                          "status": "done" if accepted else outcome,
                          "lines": [line]})
        else:
            n = r["arrive_day"] - today
            r["lines"] = [f"Your terms are sealed and the herald rides; he should "
                          f"reach them in {n} day{'s' if n != 1 else ''}."]
    return r


# ------------------------------------------------------------ the AI's offer

def _best_basket(conn, war, winner, budget, no_land=False, no_vassal=False):
    """The largest basket the losing side can afford: price <= budget,
    maximising price; ties prefer one without the main term (a title kept),
    then more terms. `no_land`: never the main term nor vassalage; `no_vassal`: never
    vassalage (a regent suing for a child lord's crown, regency_rule.maybe_sue: vassalage
    never, the main term only where it is a county ceded in defeat)."""
    terms = allowed_terms(conn, war, winner)
    ids = {t["id"] for t in terms}
    mains = [[]] + ([["main"]] if "main" in ids and not no_land else []) \
        + ([["vassalage"]] if "vassalage" in ids and not no_land and not no_vassal else [])
    golds = [[]]
    for t in terms:
        if t["id"] == "gold":
            golds += [[o["id"]] for o in t["options"]]
    smalls = [[]]
    for sid in ("raid_loot", "release_prisoners", "renounce_claim", "rebel_hostage"):
        if sid in ids:
            smalls = smalls + [s + [sid] for s in smalls]
    best, best_key = [], None
    for m in mains:
        for g in golds:
            for s in smalls:
                b = m + g + s
                pr = price(b)
                if not b or pr > budget:
                    continue
                key = (-pr, "main" in b, -len(b), sorted(b))
                if best_key is None or key < best_key:
                    best, best_key = b, key
    return best


def maybe_ai_offer(conn, war, day_ord):
    """Called from the weekly campaign step. The AI side of a war against the
    PLAYER, at demand <= -60 or with its goal fort fallen, offers him the
    largest basket it can afford, at most once in 30 days. Never offers any
    other AI anything."""
    try:
        # a child lord's REGENT sues as a beaten AI crown does (regency_rule.maybe_sue)
        from db import regency_rule
        regency_rule.maybe_sue(conn, war, day_ord)
    except Exception as exc:
        print(f"[peace] regent's suit skipped: {exc}")
    try:
        return _maybe_ai_offer(conn, war, day_ord)
    except Exception as exc:
        print(f"[peace] AI offer skipped: {exc}")
        return None


def _maybe_ai_offer(conn, war, day_ord):
    we = _we()
    if war.get("status") != "raging":
        return None
    sg = we.siege_state(war)
    fallen = bool(sg and sg.get("fallen_day"))
    cands = []
    for side in ("attacker", "defender"):
        d = effective_demand(conn, war, side)
        if d <= AI_OFFER_DEMAND or (side == "defender" and fallen and d < 0):
            cands.append((side, d))
    if not cands:
        return None
    psd = we._player_belligerent(conn, war)
    if not psd:
        return None            # an AI-vs-AI war: today's end rules stand
    ai_side = other(psd)
    hit = next((d for s, d in cands if s == ai_side), None)
    if hit is None:
        return None
    pid = dp.player_id(conn)
    ai_top = war[f"{ai_side}_title"]
    ruler = _ruler(conn, ai_top)
    if not ruler or not pid:
        return None
    st = dp.load_state(conn)
    for i in st["instruments"].values():
        pl = i.get("payload") or {}
        if (i.get("kind") == "peace_offer" and pl.get("war_id") == war["id"]
                and pl.get("ask")
                and (i.get("state") in ("riding", "arrived")
                     or day_ord - int(i.get("sent_day") or 0)
                     < AI_OFFER_COOLDOWN_DAYS)):
            return None
    basket = _best_basket(conn, war, psd, -hit)
    if not basket:
        return None
    payload = {"war_id": war["id"], "sender_side": ai_side, "winner_side": psd,
               "basket": basket, "mode": "terms", "ask": True, "cover": ""}
    ptop = war[f"{psd}_title"]
    sent = dp.send(conn, "peace_offer", ruler, pid, payload, int(day_ord),
                   from_title=ai_top, to_title=ptop)
    dp.after_commit(conn, sent["letters"])
    n = _names(war)
    ruler_mind.note(conn, ruler, "peace_offered",
                    {"what": f"offered terms of peace in the war of {n['attacker']} upon "
                             f"{n['defender']}", "to": ruler_mind._name(conn, pid)},
                    others=[pid])
    return sent["id"]
