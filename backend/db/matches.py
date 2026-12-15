"""
matches — the match instrument (Realm Statecraft wave 3, 3.1; plans/realm-
statecraft.md "3.1 Arranged marriages and betrothals" and the Argon review).

A MATCH is a proposal between two rulers' houses: `ours` (the sender's unwed
close kin, himself included) for `theirs` (the receiver's), carried by the
diplomacy courier as the instrument kind `match_offer`, answered by a
`match_reply`. The study model is peace_terms.py: an instrument with a verdict
on arrival and a reply that rides back.

THE THREE DISTANCES, ONE DOOR - `offer(conn, from_ruler, to_ruler, payload,
day, via)`:
    letter   the courier rides (diplomacy.send)
    envoy    his resident envoy at their court hands it over: immediate, +0.10
    present  face to face with the ruler: immediate

THE ACCEPTANCE (mine, pure, keyed) - p = 0.30
    + 0.10 * clamp(rank(sender) - rank(receiver), -2, 2)     county 1 .. empire 4
    + 0.25 * opinion/100 + 0.10 * trust/100 + 0.05 * esteem/100
    + 0.10 * max(0, fear)/100       the RECEIVER's regard of the sender
    + 0.10   if the sender's realm is >= 1.5 times the receiver's in banners
    + 0.05 * sociability/100 + 0.05 * greed/100   if the sender's chest is the
                                                  larger (the receiver's nature)
    + the embassy bonus (diplomacy_state.embassies), or 0.10 via an envoy
    + 0.15 if `ours` is the sender's heir, - 0.15 if `theirs` is the receiver's
    - 0.25 * (1 + boldness/200)   if matrilineal and `theirs` is the groom
    - 0.10   if an alliance is asked too
    + the DOWRY term (scarcity P4, feasts.dowry_term) when the offer names one:
      +- up to 0.20 by how the named dowry stands to the paying house's expected
      one (3 months of its income). The bride's house pays (the groom's if matrilineal);
      a dowry the receiving house is to GET raises its odds the more it exceeds
      the expected, and lowers them below it; one it is asked to PAY works the
      other way. No dowry named: no term.
  refused outright: the houses are at war, `rm.can_betroth` fails on the day,
  either child is no longer of the house, or one is already promised elsewhere.
  Accept iff h01("match|<instrument id>") < clamp(p, 0.05, 0.92).

ON ARRIVAL the verdict is struck: an accepted match WRITES THE BETROTHAL then
and there (the promise is sealed when the house says yes, as a peace is), and
the alliance consent too when asked. The reply rides back as narration.
SEAM: `payload['cover']` is where the shared covering-line prompt (B4, 3.4)
will set a model-written line later; with none the letter is narration only.
NO CANNED VOICE: nothing here is a soul's spoken word.

THE PLAYER AS RECEIVER: the instrument lands in the pending list with answer
chips accept / refuse and his own kin named; the betrothal is written when he
says yes.

AI: `ai_month` sends at most AI_MONTH_CAP offers world-wide a month (and at
most one to the player per AI_PLAYER_GAP_DAYS). Its month cursor and the
cooldown live in diplomacy_state['match'] (diplomacy.match_state: that module
is the ONE writer of diplomacy_state).
"""
import datetime

from db import ages
from db import diplomacy as dp
from db import kin
from db import religion_mechanics as rm
from db import ruler_mind
from db.religion import h01

MATCH_OFFER = "match_offer"
MATCH_REPLY = "match_reply"

P_FLOOR, P_CEIL = 0.05, 0.92
ENVOY_BONUS = 0.10
VIAS = ("letter", "envoy", "present")

AI_MONTH_CAP = 2            # match_offers world-wide a month
AI_PLAYER_GAP_DAYS = 90     # AI -> player: at most one in this many days
ASK_EXPIRE_DAYS = 90        # an unanswered proposal to the lord lapses
AI_PAIR_TRIES = 12          # can_betroth calls per (sender, target) house
AI_TARGET_TRIES = 3

_LIVE = ("riding", "arrived")


def _we():
    from db import war_engine
    return war_engine


def _om():
    from db import officer_missions
    return officer_missions


def _clamp(x, lo, hi):
    return max(lo, min(hi, x))


# ------------------------------------------------------------------ the world

def _world(conn, day):
    """One bulk read shared by a verdict: the war context and the live wars."""
    we = _we()
    return {"ctx": we.WarContext(conn, int(day)), "wars": we.active_wars(conn),
            "day": int(day)}


def _top(ctx, cid):
    """The highest title a ruler holds (tier, then id), or ''."""
    from db import death_engine as de
    tids = ctx._char_titles.get(cid) or []
    if not tids:
        return ""
    return sorted(tids, key=lambda t: (
        -de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0), t))[0]


def _rank(ctx, cid):
    from db import death_engine as de
    t = _top(ctx, cid)
    return de.TIER_ORDER.get(ctx._title.get(t, ("",))[0], 0) if t else 0


def _at_war(w, a, b):
    ctx = w["ctx"]
    for war in w["wars"]:
        at, df = war["attacker_title"], war["defender_title"]
        if (ctx.char_in_realm(a, at) and ctx.char_in_realm(b, df)) \
                or (ctx.char_in_realm(a, df) and ctx.char_in_realm(b, at)):
            return True
    return False


def _heirs_of(conn, ctx, ruler):
    tids = list(ctx._char_titles.get(ruler) or [])
    if not tids:
        return set()
    return {r[0] for r in dp._rows(
        conn, "MATCH (c:Character)-[:HEIR_TO]->(t:TitleNode) "
              "WHERE t.id IN $t RETURN DISTINCT c.id", {"t": tids})}


def _gender(conn, cid):
    row = dp._one(conn, "MATCH (c:Character {id: $id}) RETURN c.gender",
                  {"id": cid})
    return row[0] if row else None


def _month_key(day):
    d = datetime.date.fromordinal(int(day))
    return d.year * 12 + d.month


# --------------------------------------------------------------------- gates

def souls_in_flight(conn, st=None):
    """Every soul named in a match_offer still riding or awaiting an answer:
    none may be offered again, and the parish register (matchmaking's pairing
    pass) leaves them alone."""
    st = st if st is not None else dp.load_state(conn)
    out = set()
    for inst in st["instruments"].values():
        if inst.get("kind") == MATCH_OFFER and inst.get("state") in _LIVE:
            pl = inst.get("payload") or {}
            out.update(c for c in (pl.get("ours"), pl.get("theirs")) if c)
    # an OPEN contract (deed reactions P3) holds its souls after the
    # instrument itself is answered - until it binds, lapses or is withdrawn
    from db import contracts
    out |= contracts.souls_bound(st, kinds={"betrothal", "proposal"})
    return out


def check(conn, w, sender, receiver, ours, theirs):
    """(ok, reason): may this match stand TODAY? Used at sending, on arrival
    and on the lord's answer."""
    if not sender or not receiver or sender == receiver:
        return False, "a house does not propose to itself"
    if not ours or not theirs or ours == theirs:
        return False, "name two souls"
    if ours not in kin.close_kin(conn, sender):
        return False, "that one is no longer of the sender's house"
    if theirs not in kin.close_kin(conn, receiver):
        return False, "that one is no longer of their house"
    if _at_war(w, sender, receiver):
        return False, "the two houses are at war"
    ok, why, _wed = rm.can_betroth(conn, ours, theirs)
    if not ok:
        return False, why
    return True, ""


# What a faith difference costs the receiving ruler, by how his house's faith
# regards the other (religion_catalog.tolerance: 3 astray .. 0 anathema).
FAITH_PENALTY = {3: 0.05, 2: 0.12, 1: 0.25, 0: 0.40}


def faith_differs(conn, ours, theirs):
    """None when the two souls share a faith (or either has none on record);
    else the fact the proposal carries (bug inbox 10-21 eve: a betrothal across
    faiths is never blocked - the receiver decides, knowing):
    {"differs": True, "ours": cid, "theirs": cid, "ours_faith": name,
     "theirs_faith": name, "ours_faith_id": id, "theirs_faith_id": id,
     "tolerance": 0..3} - tolerance is how the faith of `theirs` regards the
    faith of `ours` (the orchestrator words the 'not of your faith' line)."""
    from db import religion_catalog as catalog
    a_rid, a_name = rm.religion.religion_of(conn, ours)
    b_rid, b_name = rm.religion.religion_of(conn, theirs)
    if not a_rid or not b_rid:
        return None
    a_id, b_id = catalog.resolve_id(a_rid), catalog.resolve_id(b_rid)
    if a_id == b_id:
        return None
    return {"differs": True, "ours": ours, "theirs": theirs,
            "ours_faith": a_name or a_id, "theirs_faith": b_name or b_id,
            "ours_faith_id": a_id, "theirs_faith_id": b_id,
            "tolerance": int(catalog.tolerance(b_id, a_id))}


def _fin(conn, w):
    """finance_state, read once per world read (`w`): the dowry term needs the ruler AI's
    recorded intake. {} when unreadable."""
    if "fin" not in w:
        try:
            from db import finance_engine as fe
            w["fin"] = fe._load_state(conn)
        except Exception:
            w["fin"] = {}
    return w["fin"]


def acceptance(conn, w, sender, receiver, ours, theirs, matrilineal, alliance,
               via, day, dowry_d=None, decider=None):
    """(p, parts) - the formula in the module doc, clamped to the floor and
    ceiling. `parts` names each term for tests and the odds words. `dowry_d`:
    the dowry the offer names (None = none named, no term). `decider`: the soul
    whose regard and temper answer for the receiving house when the receiver is
    a child lord under a regent (regency_rule); the house's rank, strength,
    purse and faith stay the receiver's."""
    from db import temperament
    ctx, om = w["ctx"], _om()
    dec = decider or receiver
    s_top, r_top = _top(ctx, sender), _top(ctx, receiver)
    parts = {"base": 0.30}
    parts["rank"] = 0.10 * _clamp(_rank(ctx, sender) - _rank(ctx, receiver), -2, 2)
    parts["regard"] = (
        0.25 * om.rel(conn, dec, sender, "opinion") / 100.0
        + 0.10 * om.rel(conn, dec, sender, "trust") / 100.0
        + 0.05 * om.rel(conn, dec, sender, "esteem") / 100.0
        + 0.10 * max(0, om.rel(conn, dec, sender, "fear")) / 100.0)
    ratio = ctx.strength(s_top) / max(1, ctx.strength(r_top)) if s_top and r_top else 0.0
    parts["strength"] = 0.10 if ratio >= 1.5 else 0.0
    vals = temperament.values_of(conn, dec)
    parts["purse"] = 0.0
    if s_top and r_top and ctx.gold(s_top) > ctx.gold(r_top):
        parts["purse"] = (0.05 * vals.get("sociability", 0) / 100.0
                          + 0.05 * vals.get("greed", 0) / 100.0)
    emb = max([dp.embassy_bonus(conn, sender, t, day)
               for t in (ctx._char_titles.get(receiver) or [])] or [0.0])
    if via == "envoy":
        emb = max(emb, ENVOY_BONUS)
    parts["embassy"] = emb
    parts["heirs"] = 0.0
    if ours in _heirs_of(conn, ctx, sender):
        parts["heirs"] += 0.15
    if theirs in _heirs_of(conn, ctx, receiver):
        parts["heirs"] -= 0.15
    parts["pride"] = 0.0
    if matrilineal and _gender(conn, theirs) == "Male":
        parts["pride"] = -0.25 * (1.0 + vals.get("boldness", 0) / 200.0)
    parts["alliance"] = -0.10 if alliance else 0.0
    # C6b: an envoy's (or kinswoman's) sounding-out of this very match leaves a bonus
    parts["sounded"] = 0.0
    try:
        parts["sounded"] = dp.sounded_bonus(
            conn, "match", f"{sender}|{receiver}|{ours}|{theirs}", day)
    except Exception:
        pass
    # scarcity P4 (v2.10 #4): a negotiated dowry moves the odds
    parts["dowry"] = 0.0
    if dowry_d is not None:
        from db import feasts
        dt = feasts.dowry_terms(conn, sender, receiver, ours, theirs, matrilineal, dowry_d,
                                _fin(conn, w))
        if dt:
            parts["dowry"] = feasts.dowry_term(dt["dowry_d"], dt["expected_d"],
                                               dt["receiver_is_payee"])
    # (bug inbox 10-21 eve: a cross-faith match is the receiver's call) the
    # harsher of how the receiver's own faith and how his kinsman's faith
    # regard the sender's soul
    parts["faith"] = 0.0
    fd = faith_differs(conn, ours, theirs)
    if fd:
        from db import religion_catalog as catalog
        tol = fd["tolerance"]
        r_rid, _rn = rm.religion.religion_of(conn, receiver)
        if r_rid:
            tol = min(tol, int(catalog.tolerance(
                catalog.resolve_id(r_rid), fd["ours_faith_id"])))
        parts["faith"] = -FAITH_PENALTY.get(tol, 0.0)
    p = sum(parts.values())
    return _clamp(p, P_FLOOR, P_CEIL), parts


def verdict(conn, w, inst, day, decider=None):
    """('accepted'|'refused'|'void', reason, wed_day) for an instrument whose
    receiver is NOT the lord (or is a child lord, whose regent is the `decider`).
    Pure: writes nothing."""
    pl = inst.get("payload") or {}
    ok, why = check(conn, w, inst["from_cid"], inst["to_cid"],
                    pl.get("ours"), pl.get("theirs"))
    if not ok:
        return "void", why, None
    _ok, _why, wed = rm.can_betroth(conn, pl["ours"], pl["theirs"])
    p, _parts = acceptance(conn, w, inst["from_cid"], inst["to_cid"],
                           pl["ours"], pl["theirs"], bool(pl.get("matrilineal")),
                           bool(pl.get("alliance")), pl.get("via", "letter"),
                           day, dowry_d=pl.get("dowry_d"), decider=decider)
    acc = h01(f"match|{inst['id']}") < p
    # under the lord's eyes the answering ruler's (or the regent's) MODEL chooses between the two
    # answers; elsewhere the die stands (ruler_mind, user 11-05)
    asker = decider or inst["to_cid"]
    m = ruler_mind.choose_binary(
        conn, asker, "match_offer", acc, p,
        {"from": ruler_mind.regard_facts(conn, asker, inst["from_cid"]),
         "bride_or_groom_of_his_house": _name_of(conn, pl.get("theirs")),
         "of_the_proposer_house": _name_of(conn, pl.get("ours")),
         "alliance_asked": bool(pl.get("alliance")), "via": pl.get("via", "letter"),
         "odds_of_accepting": round(float(p), 3)}, ref=inst["id"],
        accept_label="accept the match", refuse_label="refuse it")
    if m.get("held"):
        return "held", "", None         # the ruler's model is being asked off the tick: next pass
    return ("accepted" if m["accept"] else "refused"), "", wed


def _name_of(conn, cid):
    return ruler_mind._name(conn, cid) if cid else ""


def _consent(conn, inst, day):
    """The alliance consent a match may carry. SEAM: db/alliances.py (agent
    B2, wave 3 3.2) is the ONE writer of alliance_state; until it lands the
    consent is simply not written."""
    try:
        from db import alliances
    except ImportError:
        return False
    pl = inst.get("payload") or {}
    try:
        w = _world(conn, day)
        return bool(alliances.consent(
            conn, _top(w["ctx"], inst["from_cid"]),
            _top(w["ctx"], inst["to_cid"]), int(day),
            [pl.get("ours"), pl.get("theirs")], deed=True))
    except Exception as exc:
        print(f"[matches] alliance consent skipped: {exc}")
        return False


def _alliance_brake(conn, w, from_ruler, to_ruler):
    """'' when the asked alliance may be sealed, else the brake's words."""
    try:
        from db import alliances
        return alliances.consent_why(conn, _top(w["ctx"], from_ruler),
                                     _top(w["ctx"], to_ruler)) or ""
    except ImportError:
        return ""


def _seal_promise(conn, inst, wed, day, present=None, stances=None,
                  deed_out=None, withhold=None):
    """Write the betrothal (and the asked alliance). True when it stood.
    present / stances / deed_out / withhold: a sealed CONTRACT's presence
    gate, the views its parties took, the deed id back, and the souls of the
    match not yet told of it - kept out of the deed's first knowers
    (db/contracts.py; rm.betroth)."""
    pl = inst.get("payload") or {}
    # the two rulers who sealed it ARRANGED it (deed reactions P1): the
    # couple's circle echoes their stance toward them
    if not rm.betroth(conn, pl["ours"], pl["theirs"], wed,
                      matrilineal=bool(pl.get("matrilineal")), deed=True,
                      arrangers=(inst.get("from_cid") or "",
                                 inst.get("to_cid") or ""),
                      present=present, stances=stances, deed_out=deed_out,
                      withhold=withhold):
        return False
    if pl.get("alliance"):
        # Record whether the pact was ACTUALLY sealed (a brake may refuse it);
        # the narration reads this, never the request flag.
        pl["allied"] = bool(_consent(conn, inst, day))
    # scarcity P4: the dowry and the houses are frozen at the betrothal (the wedding,
    # maybe years on, pays what was promised and the player saw)
    from db import feasts
    feasts.freeze_dowry(conn, inst, wed, day)
    return True


# ---------------------------------------------------------------- narration

def _label(conn, cid):
    return dp.label_of(conn, dp.player_id(conn), cid)


def _narrate_offer(conn, inst):
    p = inst.get("payload") or {}
    s = _label(conn, inst["from_cid"])
    ours, theirs = p.get("ours"), p.get("theirs")
    if ours == inst["from_cid"]:
        text = f"{s} offers his own hand to {_label(conn, theirs)}"
    else:
        text = (f"{s} offers {_label(conn, ours)} of his house in marriage "
                f"to {_label(conn, theirs)}")
    if p.get("matrilineal"):
        text += ", the groom to take the bride's house and name"
    if p.get("alliance"):
        text += ", and asks that the two houses stand as allies"
    if p.get("dowry_d"):
        # fixed narration: the dowry named in the offer, and whose chest it comes from
        text += (f", with a dowry of {int(p['dowry_d'])} pence to be paid by "
                 f"{_label(conn, p.get('dowry_payer'))}")
    return text + "."


def _narrate_reply(conn, inst):
    p = inst.get("payload") or {}
    r = _label(conn, inst["from_cid"])
    out = p.get("outcome")
    a, b = _label(conn, p.get("ours")), _label(conn, p.get("theirs"))
    if out == "accepted" and p.get("contract"):
        # a CONTRACT (deed reactions P3) binds when every answer is in and
        # this reply has reached the proposer - not when it was written
        text = (f"{r} has accepted the match of {a} and {b}; it binds once "
                f"every answer is in.")
        # the asked pact is sealed WITH the binding, not with this reply
        if p.get("allied"):
            text += " The houses are to stand as allies."
        elif p.get("alliance"):
            text += " The alliance asked with it is sealed when the match binds."
    elif out == "accepted":
        text = f"{r} has accepted: {a} and {b} are promised."
        if p.get("allied"):
            text += " The houses are to stand as allies."
    elif out == "void":
        text = f"The match came to nothing before it was read: {p.get('reason') or 'the world had moved'}."
    else:
        text = f"{r} has refused the match of {a} and {b}."
    cover = str(p.get("cover") or "").strip()   # SEAM, as peace_terms
    return text + (f" {cover}" if cover else "")


def _spawn_reply(inst, outcome, reason=""):
    pl = inst.get("payload") or {}
    return {"spawn": {"kind": MATCH_REPLY, "from_cid": inst["to_cid"],
                      "to_cid": inst["from_cid"],
                      "from_title": inst.get("to_title", ""),
                      "to_title": inst.get("from_title", ""),
                      "payload": {"ours": pl.get("ours"),
                                  "theirs": pl.get("theirs"),
                                  "alliance": bool(pl.get("alliance")),
                                  "allied": bool(pl.get("allied")),
                                  "outcome": outcome, "reason": reason,
                                  "contract": bool(pl.get("contract")),
                                  "cover": ""},
                      "reply_of": inst["id"]}}


# ------------------------------------------------------------- the instrument

def _offer_answers(inst):
    if (inst.get("payload") or {}).get("ask"):
        return [{"id": "accept", "label": "Accept the match"},
                {"id": "refuse", "label": "Refuse it"}]
    return []


def _arrive_offer(conn, inst, day):
    """The day it reaches the house. An AI receiver strikes the verdict now;
    the lord's own proposal waits on his chips."""
    pid = dp.player_id(conn)
    w = _world(conn, day)
    if inst["to_cid"] == pid:
        ok, _why = check(conn, w, inst["from_cid"], inst["to_cid"],
                         (inst.get("payload") or {}).get("ours"),
                         (inst.get("payload") or {}).get("theirs"))
        if not ok:
            inst["state"] = "void"      # moot on the road: no pending, no letter
        return []
    # An ENRICHED counterparty ruler answers by the model on the mind lane
    # (reaction_lane kind 'proposal', contracts.on_arrive); the acceptance
    # formula stays the rules answer (the thin ruler's, and a stale entry's).
    outcome, why, wed = verdict(conn, w, inst, day)
    if outcome == "held":
        return [{"hold": True}]         # diplomacy._arrive keeps it on the road till the ruling is in
    from db import contracts
    c = contracts.contract_of(inst)
    if c is not None:
        # A CONTRACT (the player proposes, deed reactions P3): nothing is
        # written yet. He tells his own side, his reply rides home, and the
        # match binds when every answer is in and the reply has reached the
        # proposer (contracts.on_arrive; face to face, at once).
        outcome, why = contracts.on_arrive(conn, inst, c, outcome, why, day)
        if outcome == "asked":
            # the house is deciding (the mind lane): the instrument stays
            # 'arrived', no verdict and no reply yet - contracts.lane_proposal
            # strikes it and sends the reply (reply_late) the day it comes
            return []
    elif outcome == "accepted" and not _seal_promise(conn, inst, wed, day):
        outcome, why = "void", "the promise could not be written"
    if c is None and outcome in ("accepted", "refused"):
        # a plain offer (the contract path keeps its own: contracts._remember_answer)
        pl_ = inst.get("payload") or {}
        ruler_mind.reconcile("match_offer", inst["id"], "accept" if outcome == "accepted" else "refuse")
        ruler_mind.note(
            conn, inst["to_cid"], "match_offer",
            {"what": f"{outcome} a match", "for": _name_of(conn, pl_.get("theirs")),
             "with": _name_of(conn, pl_.get("ours")),
             "proposed_by": _name_of(conn, inst["from_cid"]), "outcome": outcome},
            others=[inst["from_cid"], pl_.get("ours"), pl_.get("theirs")], ref=inst["id"])
    inst["state"] = "answered"          # an AI house answers itself
    inst["answer"] = outcome
    inst["answered_day"] = int(day)
    if inst["from_cid"] == pid and (inst.get("payload") or {}).get("via") != "present":
        # Face to face the answer is given on the spot (offer() returns the
        # verdict); a reply letter days later would duplicate it.
        return [_spawn_reply(inst, outcome, why)]
    return []                           # AI to AI: the world is the record


def reply_late(conn, inst, outcome, why, day):
    """The reply an AI house sends the lord when its verdict came LATE (the
    mind lane's 'proposal', contracts.lane_proposal): what _arrive_offer would
    have spawned on arrival - always a letter that rides, even for a proposal
    made face to face (there was no verdict to give on the spot). Called after
    the verdict is saved. -> the letters' ids, or []."""
    if inst.get("from_cid") != dp.player_id(conn):
        return []
    sp = _spawn_reply(inst, outcome, why)["spawn"]
    sent = dp.send(conn, sp["kind"], sp["from_cid"], sp["to_cid"],
                   sp["payload"], int(day), from_title=sp["from_title"],
                   to_title=sp["to_title"], reply_of=sp["reply_of"])
    return dp.after_commit(conn, sent["letters"])


def _answer_offer(conn, inst, choice, day):
    p = inst.get("payload") or {}
    from db import contracts
    c = contracts.contract_of(inst)
    if c is not None:
        # a CONTRACT (deed reactions P3): his yes binds when it reaches them
        return contracts.on_player_answer(conn, inst, c, choice, day)
    if choice == "refuse":
        return [{"line": "You refuse the match. The courier carries your word back."}]
    w = _world(conn, day)
    ok, why = check(conn, w, inst["from_cid"], inst["to_cid"],
                    p.get("ours"), p.get("theirs"))
    if not ok:
        return [{"line": f"The match can no longer stand: {why}."}]
    _ok, _why, wed = rm.can_betroth(conn, p["ours"], p["theirs"])
    if not _seal_promise(conn, inst, wed, day):
        return [{"line": "The clerks could not write the promise."}]
    return [{"line": "The promise is sealed between the two houses."}]


dp.register_kind(MATCH_OFFER, arrive=_arrive_offer, answers=_offer_answers,
                 on_answer=_answer_offer, narrate=_narrate_offer)
dp.register_kind(MATCH_REPLY, narrate=_narrate_reply)


# ------------------------------------------------------------------ the door

def offer(conn, from_ruler, to_ruler, payload, day, via="letter"):
    """Seal a match and send it. payload {ours, theirs, matrilineal,
    alliance}. Returns {ok, reason?, inst_id, arrive_day, verdict?, lines}.
    `verdict` ('accepted'|'refused'|'void') is present when the instrument
    arrived at once (envoy, present)."""
    if via not in VIAS:
        return {"ok": False, "reason": "no such way to carry it", "lines": []}
    pl = payload or {}
    ours, theirs = pl.get("ours"), pl.get("theirs")
    day = int(day)
    pid = dp.player_id(conn)
    w = _world(conn, day)
    ok, why = check(conn, w, from_ruler, to_ruler, ours, theirs)
    if not ok:
        code, text = rm.reason_text(why)
        return {"ok": False, "reason": why, "reason_code": code,
                "reason_text": text, "lines": []}
    if pl.get("alliance"):
        brake = _alliance_brake(conn, w, from_ruler, to_ruler)
        if brake:
            return {"ok": False, "reason": brake, "lines": []}
    if {ours, theirs} & souls_in_flight(conn):
        return {"ok": False, "lines": [],
                "reason": "a match for one of them is already abroad"}
    # scarcity P4 (v2.10 #4): the dowry named in the offer. None = none named (0 is
    # frozen, no term in the roll); a number is checked against the paying house's
    # chest - what you promise must be in your coffers today, and what you ask of
    # another house may not exceed DOWRY_PLAYER_ASK_CAP of its own.
    dowry = pl.get("dowry_d")
    dterms = None
    if dowry is not None:
        from db import feasts
        try:
            dowry = max(0, int(dowry))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "name the dowry in pence", "lines": []}
        dterms = feasts.dowry_terms(conn, from_ruler, to_ruler, ours, theirs,
                                    bool(pl.get("matrilineal")), dowry, _fin(conn, w))
        if dterms and dowry > 0:
            limit = dterms["payer_chest_d"] if dterms["payer"] == from_ruler else int(
                feasts.DOWRY_PLAYER_ASK_CAP * dterms["payer_chest_d"])
            if dowry > limit:
                who = ("your coffers cannot meet a dowry of that size"
                       if dterms["payer"] == from_ruler
                       else "that is more than their house could pay")
                return {"ok": False, "reason": who, "reason_code": "dowry_too_big",
                        "reason_text": who.capitalize() + ".", "lines": [],
                        "dowry_limit_d": int(limit)}
    if via == "envoy":
        top = _top(w["ctx"], to_ruler)
        envoys = dp.envoys_of(conn, from_ruler)
        if not any(e.get("to_cid") == to_ruler or e.get("to_top") == top
                   for e in envoys):
            return {"ok": False, "reason": "you have no envoy at their court",
                    "lines": []}
    body = {"ours": ours, "theirs": theirs,
            "matrilineal": bool(pl.get("matrilineal")),
            "alliance": bool(pl.get("alliance")), "via": via,
            "ask": bool(to_ruler == pid), "cover": ""}
    if dterms and dowry is not None:
        body["dowry_d"] = int(dowry)
        body["dowry_payer"] = dterms["payer"]
        body["dowry_payee"] = dterms["payee"]
        body["dowry_expected_d"] = int(dterms["expected_d"])
    fd = faith_differs(conn, ours, theirs)
    if fd:
        body["faith_differs"] = fd      # the receiver's answer weighs it
    c = None
    if pid:
        # AN ARRANGEMENT STARTS AS A CONTRACT (deed reactions P3,
        # db/contracts.py): a row per party, a due day; nothing is written
        # until every answer is in and has reached the proposer. Whenever
        # the LORD is any party - a ruler of it, one of the two souls (an AI
        # house may offer its unwed kin, and he may be one), or the guardian
        # of a child under eighteen - never only when he rules one side: a
        # match made for him waits on his own answer.
        from db import contracts
        eta = 0 if via in ("envoy", "present") else dp.courier_days(
            conn, dp.where_is(conn, from_ruler), dp.where_is(conn, to_ruler))
        c = contracts.new_contract(conn, from_ruler, to_ruler, ours, theirs,
                                   day, eta=eta)
        if pid not in (from_ruler, to_ruler) and contracts.party(c, pid) is None:
            c = None                    # AI to AI: the world is the record
        elif from_ruler != pid and not contracts.consult_proposer(conn, c, day):
            # an AI house's own child begged him, and he relented: it never goes
            return {"ok": False, "lines": [],
                    "reason": "withdrawn on an appeal before it was sent"}
        if c is not None:
            if "dowry_d" in body:
                # "frozen on the contract at betrothal": the terms ride with it
                c["terms"]["dowry_d"] = body["dowry_d"]
                c["terms"]["dowry_payer"] = body["dowry_payer"]
            body["contract"] = c
    sent = dp.send(conn, MATCH_OFFER, from_ruler, to_ruler, body, day,
                   from_title=_top(w["ctx"], from_ruler),
                   to_title=_top(w["ctx"], to_ruler),
                   immediate=via in ("envoy", "present"))
    dp.after_commit(conn, sent["letters"])
    if c is not None and from_ruler != pid:
        # the lord of the proposer's side is told by its ruler now the
        # proposal exists (a letter carrying it needs its id)
        from db import contracts
        contracts.reach_players(conn, sent["id"], day)
    out = {"ok": True, "sent": True, "inst_id": sent["id"],
           "arrive_day": int(sent["arrive_day"]), "lines": []}
    if "dowry_d" in body:
        out["dowry_d"] = body["dowry_d"]
        out["dowry_payer"] = body["dowry_payer"]
    if via in ("envoy", "present"):
        st = dp.load_state(conn)
        inst = st["instruments"].get(sent["id"]) or {}
        out["verdict"] = inst.get("answer") or ""
        out["allied"] = bool((inst.get("payload") or {}).get("allied"))
        c = ((inst.get("payload") or {}).get("contract") or {})
        if c:
            # accepted is not yet sealed: the contract binds when every
            # answer is in (statecraft_api reads this for its line)
            out["sealed"] = c.get("state") == "sealed"
            out["contract_state"] = c.get("state") or ""
    else:
        n = int(sent["arrive_day"]) - day
        out["lines"] = [f"The match is sealed and the rider goes; he should "
                        f"reach them in {n} day{'s' if n != 1 else ''}."]
    return out


def odds(conn, from_ruler, to_ruler, ours, theirs, matrilineal=False,
         alliance=False, via="letter", day=None, dowry_d=None, w=None):
    """The odds as WORDS for the composer, at the tier the lord's knowledge
    of that house allows (an UNKNOWN house: he cannot judge their mind)."""
    from db import realm_knowledge as rk
    day = dp._today(conn) if day is None else int(day)
    tier = rk.figures_tier(conn, from_ruler, to_ruler, day)
    if tier == rk.UNKNOWN:
        return {"tier": tier, "word": "you cannot judge their mind", "ok": True}
    w = w if w is not None else _world(conn, day)
    ok, why = check(conn, w, from_ruler, to_ruler, ours, theirs)
    if not ok:
        code, text = rm.reason_text(why)
        return {"tier": tier, "word": "", "ok": False, "reason": why,
                "reason_code": code, "reason_text": text}
    if alliance:
        brake = _alliance_brake(conn, w, from_ruler, to_ruler)
        if brake:
            return {"tier": tier, "word": "", "ok": False, "reason": brake}
    p, _parts = acceptance(conn, w, from_ruler, to_ruler, ours, theirs,
                           matrilineal, alliance, via, day, dowry_d=dowry_d)
    out = {"tier": tier, "word": _om().odds_word(p), "ok": True}
    fd = faith_differs(conn, ours, theirs)
    if fd:
        out["faith_differs"] = fd
    return out


def _unwed_kin(conn, ruler, taken):
    """The ruler's close kin who are neither wed nor promised (sorted)."""
    out = []
    for cid in sorted(kin.close_kin(conn, ruler)):
        if cid in taken:
            continue
        if rm.spouses_of(conn, cid) or rm.betrothed_of(conn, cid):
            continue
        out.append(cid)
    return out


def _age_of(conn, cid, today):
    c = rm._char(conn, cid)
    if not c or not c.get("dob"):
        return None
    return rm._age(c, today)


def candidates(conn, from_ruler, to_ruler=None, day=None):
    """The composer's read. Our unwed close kin with ages; for a chosen ruler
    his unwed close kin, each pair's can_betroth verdict and the odds words,
    and the courier's ETA."""
    day = dp._today(conn) if day is None else int(day)
    today = datetime.date.fromordinal(day)
    taken = souls_in_flight(conn)
    ours = _unwed_kin(conn, from_ruler, taken)

    def row(cid):
        c = rm._char(conn, cid) or {}
        return {"cid": cid, "name": _label(conn, cid),
                "age": _age_of(conn, cid, today), "gender": c.get("gender")}
    out = {"ok": True, "ours": [row(c) for c in ours], "theirs": [],
           "pairs": [], "eta_days": 0, "eta_line": "", "lines": []}
    if not to_ruler:
        return out
    theirs = _unwed_kin(conn, to_ruler, taken)
    out["theirs"] = [row(c) for c in theirs]
    from db import feasts as feasts_mod
    snap_t = feasts_mod.titles_snapshot(conn)        # one read for every pair's dowry block
    w = _world(conn, day)
    for a in ours[:10]:
        for b in theirs[:10]:
            ok, why, _wed = rm.can_betroth(conn, a, b)
            pair = {"ours": a, "theirs": b, "ok": bool(ok), "reason": why}
            if ok and _at_war(w, from_ruler, to_ruler):
                pair.update(ok=False, reason="the two houses are at war")
            pair["reason_code"], pair["reason_text"] = rm.reason_text(
                pair["reason"])
            fd = faith_differs(conn, a, b)
            if fd:
                pair["faith_differs"] = fd
            if pair["ok"]:
                pair["odds"] = odds(conn, from_ruler, to_ruler, a, b, day=day, w=w)
                # scarcity P4: what the dowry would be (the form's suggested figure, who
                # pays, what that house holds) - for BOTH carriages of the match
                for key, matri in (("dowry", False), ("dowry_matrilineal", True)):
                    dt = feasts_mod.dowry_terms(conn, from_ruler, to_ruler, a, b, matri, None,
                                                _fin(conn, w), snap_t)
                    if dt:
                        pair[key] = {"suggested_d": dt["suggested_d"],
                                     "payer": dt["payer"], "payee": dt["payee"],
                                     "you_pay": dt["payer"] == from_ruler,
                                     "payer_chest_d": dt["payer_chest_d"],
                                     "max_d": dt["payer_chest_d"] if dt["payer"] == from_ruler
                                     else int(feasts_mod.DOWRY_PLAYER_ASK_CAP * dt["payer_chest_d"])}
            out["pairs"].append(pair)
    eta = dp.courier_days(conn, dp.where_is(conn, from_ruler),
                          dp.where_is(conn, to_ruler))
    out["eta_days"] = int(eta)
    out["eta_line"] = (f"A rider needs about {eta} day{'s' if eta != 1 else ''} "
                       f"to reach them." if eta else "")
    return out


# --------------------------------------------------------------------- the AI

def _unwed_sets(conn):
    return ({r[0] for r in dp._rows(
                conn, "MATCH (a:Character)-[:MARRIED_TO]->(:Character) RETURN a.id")}
            | {r[0] for r in dp._rows(
                conn, "MATCH (a:Character)-[:BETROTHED_TO]->(:Character) RETURN a.id")})


def _faith_id(conn, cid):
    from db import religion_catalog as catalog
    rid, _n = rm.religion.religion_of(conn, cid)
    return catalog.resolve_id(rid) if rid else None


def _pick_pair(conn, sender, target, spoken, mk, day=None):
    """The first can_betroth pair of the two houses' unwed kin in a keyed
    order, or None. `day`: the SIMULATED day the ages are read on (a month
    played day by day equals one jump: never the landing date)."""
    ours = _unwed_kin(conn, sender, spoken)
    theirs = _unwed_kin(conn, target, spoken)
    pairs = [(a, b) for a in ours for b in theirs]
    pairs.sort(key=lambda ab: (h01(f"aimatch|pair|{ab[0]}|{ab[1]}|{mk}"), ab))
    for a, b in pairs[:AI_PAIR_TRIES]:
        # The AI keeps a sensible age preference (user, 2026-10-19: the player
        # may arrange any ages; the AI must not pair babes with greybeards).
        today = datetime.date.fromordinal(dp._today(conn) if day is None else int(day))
        ka, kb = _age_of(conn, a, today), _age_of(conn, b, today)
        if ka is None or kb is None:
            continue
        cap = rm.MINOR_GAP_MAX if min(ka, kb) < ages.ROMANCE_MIN else rm.AGE_GAP_MAX
        if abs(ka - kb) > cap:
            continue
        # (bug inbox 10-21 eve: can_betroth no longer refuses for faith - that
        # is the PLAYER's door; the AI still only pairs souls of one faith)
        fa, fb = _faith_id(conn, a), _faith_id(conn, b)
        if fa and fb and fa != fb:
            continue
        ok, _why, _wed = rm.can_betroth(conn, a, b)
        if ok:
            return a, b
    return None


def _ambition_seekers(conn, ctx):
    """{ruler cid: target top} of the rulers whose war ambition (war_engine's
    store, as the war pass last saved it) stands at the stage "friends": they
    seek a strong house to marry into (war-ambition P2). Never the lord's."""
    try:
        wst = _we()._load_state(conn)
    except Exception:
        return {}
    out = {}
    for top, a in sorted((wst.get("ambitions") or {}).items()):
        if isinstance(a, dict) and a.get("stage") == "friends":
            r = ctx.ruler_of(top)
            if r:
                out[r] = a.get("target_top") or ""
    return out


RICH_SITE_WEIGHT = 0.05     # per rich site the scoring lord knows in a house's county, up to 3 (M6, P7c)


def _rich_weight(conn, w, lord, house):
    """A small pull toward a house whose county holds rich sites the scoring lord knows or sees worked.
    The only thing it changes is the target order; a lord who knows none gets 0 (the old order)."""
    try:
        from db import sites
        memo = w.setdefault("_house_counties", {})
        if house not in memo:
            memo[house] = sites.counties_held(conn, house)       # every county the house holds, read once
        if not memo[house]:
            return 0.0
        n = sites.known_rich_sites_in_counties(conn, _fin(conn, w), lord, memo[house])
        return RICH_SITE_WEIGHT * min(3, n)
    except Exception as exc:
        print(f"[matches] rich-site weight skipped: {exc}")
        return 0.0


def ai_month(conn, day, fin=None):
    """The month's AI matchmaking inside ONE sites pass (worked ids, county sites read once), unless a
    caller's pass is already open. See `_ai_month`."""
    from db import sites
    own = sites._pass(conn) is None
    if own:
        sites.begin_pass(conn, fin if isinstance(fin, dict) else None)
    try:
        return _ai_month(conn, day, fin)
    finally:
        if own:
            sites.end_pass(conn)


def _ai_month(conn, day, fin=None):
    """The AI houses' matchmaking for the month: <= AI_MONTH_CAP offers
    world-wide, the sender weighted by sociability + ambition, the target one
    of the neighbouring houses of his faith that he KNOWS, the pair by
    can_betroth, about half asking an alliance too. AI -> player at most one
    per AI_PLAYER_GAP_DAYS. A ruler nursing a war at the stage "friends"
    (war-ambition P2) goes first, is all but sure to send, seeks the STRONGEST
    such neighbour (never the house he means to fight) and stands outside the
    world-wide cap. Returns the number sent. `fin`: the finance pass's own in-memory
    state (the dowry term reads the ruler AI's recorded intake from it): inside a catch-up
    the saved copy is days or months behind it, so a jump and a day-by-day run priced the
    dowries differently (scarcity, 10-25)."""
    from db import realm_knowledge as rk, temperament
    om = _om()
    mk = _month_key(day)
    pid = dp.player_id(conn)
    g = om._graph(conn)
    w = _world(conn, day)
    if isinstance(fin, dict):
        w["fin"] = fin
    # A CHILD LORD'S REALM (regency_rule): his REGENT makes matches for the ward's household as an
    # AI ruler does - the ward's realm joins the senders, and the regent's temper, regard and
    # knowledge decide (dec[r]). The ward himself is never one of the pair (his own marriage is
    # his majority's), and his realm is still the one the letter goes out in.
    ward = None
    try:
        from db import regency_rule
        ward = regency_rule.rules(conn)
    except Exception as exc:
        print(f"[matches] regency read skipped: {exc}")
    rulers = sorted({h for h in g["holder"].values()
                     if h and (h != pid or ward) and _top(w["ctx"], h)})
    if not rulers:
        return 0
    dec = {r: (ward["regent_cid"] if ward and r == pid else r) for r in rulers}
    vals_d = temperament.values_for(conn, sorted(set(dec.values())))
    vals = {r: vals_d.get(dec[r]) or {} for r in rulers}
    seek = {r: t for r, t in _ambition_seekers(conn, w["ctx"]).items() if r in rulers}

    def weight(r):
        v = vals.get(r) or {}
        return max(5.0, 100.0 + v.get("sociability", 0) + v.get("ambition", 0))

    order = sorted(rulers, key=lambda r: (
        0 if r in seek else 1,
        -(h01(f"aimatch|ord|{r}|{mk}") ** (1.0 / weight(r))), r))
    spoken = set(souls_in_flight(conn))
    ms = dp.match_state(conn)
    sent = 0
    idle = 0                    # the offers that count against the world-wide cap
    for r in order:
        if idle >= AI_MONTH_CAP and r not in seek:
            continue
        v = vals.get(r) or {}
        p_send = 0.25 + 0.25 * max(0.0, v.get("sociability", 0)
                                   + v.get("ambition", 0)) / 200.0
        if r in seek:
            p_send = max(p_send, 0.9)       # a ruler who needs a friend does not wait on his mood
        if h01(f"aimatch|go|{r}|{mk}") >= p_send:
            continue
        faith = _faith_id(conn, r)
        cands = []
        for t in om._neighbours(g, r):
            if t == pid and day - int(ms.get("player_day") or 0) < AI_PLAYER_GAP_DAYS:
                continue
            if faith and _faith_id(conn, t) != faith:
                continue
            cands.append(t)
        cands.sort(key=lambda t: (h01(f"aimatch|tgt|{r}|{t}|{mk}") - _rich_weight(conn, w, dec[r], t), t))
        if r in seek:
            ctx = w["ctx"]
            foe = seek[r]
            cands = [t for t in cands if _top(ctx, t) != foe
                     and ctx.realm_top(_top(ctx, t)) != ctx.realm_top(foe)]
            cands.sort(key=lambda t: (-ctx.strength(_top(ctx, t)), t))
        if not cands:
            continue
        sv = rk.Survey(conn, dec[r], day)
        tries = 0
        for t in cands:
            if tries >= AI_TARGET_TRIES:
                break
            t_top = _top(w["ctx"], t)
            if not t_top or sv.tier(t_top) < rk.KNOWN:
                continue
            tries += 1
            pair = _pick_pair(conn, r, t, spoken | ({pid} if ward and r == pid else set()),
                              mk, day)
            if not pair:
                continue
            payload = {"ours": pair[0], "theirs": pair[1], "matrilineal": False,
                       "alliance": h01(f"aimatch|ally|{r}|{t}|{mk}") < 0.5}
            # scarcity P4 (v2.10 #4): an AI proposer names a dowry by his means and temper
            try:
                from db import feasts, npc_sinks
                if not feasts.SINKS_OFF:
                    payload["dowry_d"] = npc_sinks.choose_dowry(
                        conn, _fin(conn, w), r, t, pair[0], pair[1], False,
                        decider=dec[r] if dec[r] != r else None)
            except Exception as exc:
                print(f"[matches] AI dowry skipped: {exc}")
            res = offer(conn, r, t, payload, day, via="letter")
            if res.get("ok"):
                sent += 1
                if r not in seek:
                    idle += 1
                spoken.update(pair)
                if ward and r == pid:
                    try:
                        regency_rule.note_initiative(
                            conn, ward["regent_cid"], "proposed a match between "
                            f"{_label(conn, pair[0])} of the lord's house and "
                            f"{_label(conn, pair[1])} of {_label(conn, t)}'s")
                    except Exception as exc:
                        print(f"[matches] regent's match line skipped: {exc}")
                elif r != pid:
                    ruler_mind.note(
                        conn, r, "match_proposed",
                        {"what": "proposed a match", "for": _name_of(conn, pair[0]),
                         "with": _name_of(conn, pair[1]), "to": _name_of(conn, t)},
                        others=[t, pair[0], pair[1]])
                if t == pid:
                    dp.match_state(conn, player_day=int(day))
                    ms["player_day"] = int(day)
                break
    return sent


def daily_step(conn, state, d_ord):
    """finance_sweep.daily's hook (called with the finance state, unused). The
    month rollover sends the AI's matches and lets an unanswered proposal to
    the lord lapse. The cursor is written FIRST and only ever moves forward,
    so a crash can never double a month; the first call after a world opens
    only plants the cursor, as the missions do."""
    d_ord = int(d_ord)
    # Lapses run EVERY day (not behind the month cursor): a proposal the lord
    # let lie lapses on its own day, and every lapse is told to him.
    lines = _expire_asks(conn, d_ord)
    try:
        from db import alliances
        lines = lines + alliances.take_word(conn)
    except Exception as exc:
        print(f"[matches] alliance word skipped: {exc}")
    # the contracts (deed reactions P3): errands, answers reaching the
    # proposer, binding, lapses, the last to know; the one-night matters the
    # lord let lie. After the day's arrivals (diplomacy.daily_step runs first).
    try:
        from db import contracts, feasts
        # a contract binding here freezes its dowry into the finance pass's own state
        with feasts.active_state(state):
            lines = lines + contracts.daily(conn, d_ord)
            contracts.nights_daily(conn, d_ord)
    except Exception as exc:
        print(f"[matches] contracts step skipped: {exc}")
    _tell_lord(conn, state, lines)
    mk = _month_key(d_ord)
    ms = dp.match_state(conn)
    if int(ms.get("month") or 0) >= mk:
        return 0
    first = not ms.get("month")
    dp.match_state(conn, month=mk)
    if first:
        return 0
    return ai_month(conn, d_ord, fin=state)


def _expire_asks(conn, d_ord):
    """Void every match ask the lord let lie past ASK_EXPIRE_DAYS. Returns the
    fixed tidings (one per instrument actually voided - dp.void answers False
    for one already gone, so a repeated pass tells nothing twice)."""
    st = dp.load_state(conn)
    stale = [iid for iid, i in sorted(st["instruments"].items())
             if i.get("kind") == MATCH_OFFER and i.get("state") == "arrived"
             and (i.get("payload") or {}).get("ask")
             and d_ord - int(i.get("arrived_day") or 0) > ASK_EXPIRE_DAYS]
    lines = []
    for iid in stale:
        if dp.void(conn, iid, "unanswered"):
            who = dp.label_of(conn, dp.player_id(conn),
                              st["instruments"][iid].get("from_cid"))
            lines.append(f"The match proposed by {who} lapsed unanswered.")
    return lines


def _tell_lord(conn, state, lines):
    """Fixed narration onto the Council's tidings (finance_state.tidings).
    `state` is the finance sweep's in-memory state, saved by its caller; with
    none handed in, the blob is loaded and saved here."""
    if not lines:
        return
    from db import finance_sweep as fsw
    if isinstance(state, dict):
        for ln in lines:
            fsw.push_tiding(state, ln)
        return
    from db import finance_engine as fe
    own = fe._load_state(conn)
    for ln in lines:
        fsw.push_tiding(own, ln)
    fe._save_state(conn, own)