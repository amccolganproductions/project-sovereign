"""contracts.py - AN ARRANGEMENT STARTS AS A CONTRACT, NOT A DEED (deed
reactions P3; plans/deed-reactions.md sections 7 and 8, the user's design of
2026-10-21). Betrothal first; the one-night matter at the foot of the file.

THE STORE IS THE MATCH INSTRUMENT. One store, not two: a proposal of marriage
that touches the player (he proposes, or he is asked) carries its contract in
its own payload - `inst["payload"]["contract"]` in GameState.diplomacy_state -
changed only through diplomacy.edit / edit_instrument (that module stays the
ONE writer of the blob) or, inside an instrument hook that already holds the
state, on the instrument in hand. AI-to-AI matches keep the old shape (sealed
on arrival, "the world is the record").

    contract = {v, key, state: open|sealed|refused|withdrawn|lapsed|void|broken,
                proposer, counterparty, opened_day, due_day, ended_day,
                end_why, deed_id, parties: [row]}
    row = {cid, role: proposer|counterparty|subject|guardian, side: ours|theirs,
           for (a guardian's child), minor, knows, channel, told_day,
           stance, why, answered, answer, reply_day, reached,
           appeal: ''|'open', appeal_to, appeal_id, appeal_answer, appeal_seq,
           in_flight: ''|'letter:<id>'|'envoy:<id>'}

THE USER'S RULES, AS CODE
  * BINDING when EVERY party who must answer has answered and the last reply
    has REACHED the proposer (_try_bind). Who must answer: the proposer (his
    proposal is his answer), the counterparty, and every subject or guardian
    who KNOWS of it or to whom word of it is ON ITS WAY (a letter or an envoy
    in flight - `in_flight`; a second telling is refused while one rides) -
    an untold daughter is not waited on: the match binds without her and she
    may appeal after (tell her first and she appeals before it binds - the
    order is the player's choice). Sealing tells NOBODY of the match: the
    untold stay untold (and out of the deed's first knowers) until they are
    told, or hear it by the word - only then the last-to-know term applies.
    A reply's road (_reply_day) is counted by who is where: the answering
    soul to their own side's ruler, and that ruler to the proposer.
  * A DEATH voids an open contract (_void_on_death): a soul of the match or
    either arranging ruler dead (the dead ruler's heir did not propose it).
  * THE LORD IS NEVER DECIDED FOR: a match an AI house makes for him (or for
    his child under ACT_AGE) is a contract too; told by its ruler (face to
    face under one roof, else by a letter that carries it), his row waits on
    HIS answer - consent, or appeal to that ruler - on his docket.
  * Under ACT_AGE (12) - and, on a marriage offer (proposal / betrothal), under
    the romance floor ages.ROMANCE_MIN (18) - a subject takes a view but no act; a GUARDIAN (a parent
    who is not the arranging ruler) answers for them, and appeals only when
    set against it (unwilling).
  * A subject who is glad / dutiful / neutral accepts; reluctant / unwilling
    APPEALS to the arranging ruler of their own side (_appeal_to - only a
    partner's RULER may break a match). Nobody may refuse: only the ruler may
    RELENT. Held firm, the appellant SUBMITS (the view stays; an unwilling
    one bears a GRUDGE). Bargain: one band toward accepting - it proceeds
    once that is a view they can live with, else the appeal stays open for
    the ruler to bargain again, hold firm or relent (each answer its own
    `appeal` deed). Relent before binding withdraws the contract
    (or, on the answering house's side, is its refusal); after binding it
    BREAKS the match (religion_mechanics.break_betrothal - a live
    betrothal_broken deed, jilter = the ruler who relented). Each answered
    appeal is an `appeal` deed.
  * NO OMNISCIENCE: a party knows only when TOLD - in a talk (the matter
    chip), by letter (post_api: a letter that carries the contract), by an
    envoy (the chancellor or the herald, an abstract errand on the courier
    spine) - or, once sealed, by hearing the deed (the word, a herald, a roof
    shared with the arranger): the LAST TO KNOW. The channel colours the
    view: in person > envoy > letter > the word (CHANNEL_TERM, added to the
    bond weigher's terms).
  * The player's appeals are Matters (petitions kind 'appeal'); an NPC ruler
    decides by rules - or, ENRICHED, by the model on the mind lane (see THE
    MIND LANE below).
  * An unreachable party holds it open until the DUE day; then it LAPSES (a
    tiding: the lord knows his own deadline passed).

THE MIND LANE (deed reactions P2 -> P3, reaction_lane.register at the foot of
the file): where an ENRICHED soul (never the player, never a placeholder, never
a child under ACT_AGE) holds a decision in a match, the rules answer is NOT
struck at the hook. The row is marked `mind` {kind, day, ...} and left
unanswered - the contract waits on it exactly as it waits on any unanswered
row (_try_bind, the due day) - and the soul is queued on the lane:
    'proposal'        the counterparty ruler: accept / refuse   (on_arrive)
    'contract_answer' a told subject or guardian: accept / appeal (_answer_row)
    'appeal_answer'   an NPC ruler on an appeal: hold_firm / relent / bargain
                      (_appeal)
    'night'           an NPC after the night: again / once_was_enough (on_bed)
    'service_proposal' the soul asked to take a POST ('Offer a post'): accept /
                      refuse (on_arrive; applier lane_service_proposal)
    'conversion_proposal' the soul asked to TAKE THE ASKER'S FAITH (CONVERSION
                      V3, a direct two-party contract, db/conversion.py): accept
                      / refuse (on_arrive; applier lane_conversion_proposal)
The applier calls the SAME function the rules path calls. A stale entry, a
model that cannot be reached, a soul no longer enriched, and the daily
backstop (_lane_backstop: a marker older than LANE_BACKSTOP_DAYS, e.g. a queue
lost on a reload) all strike the RULES answer, so nothing ever hangs. A thin
soul never reaches the lane: the rules answer at once.

NO CANNED VOICE: every line here is fixed narration of the terms; the souls'
words (the appellant at the door, a told daughter) are the model's, elsewhere.
A letter to the LORD about a match (made for him, voided by a death, broken
off) is a written line in a ruler's voice: it goes through word.send_word, the
facts as plain sentences, and the model drafts it (_word); never a fixed body.
Deterministic: keyed hashes (religion.h01) only.
"""
import datetime

from db import diplomacy as dp

DUE_DAYS = 90              # a contract lapses this long after it is made (+ the road)
ACT_AGE = 12               # under it a subject has a view but no act (plan 7)
GUARDIANS_MAX = 2
LAPSE_SHOW_DAYS = 7        # a lapsed contract stays on the docket this long
WATCH_DAYS = 180           # a sealed match is watched for its last-to-know this long
GRUDGE_OPINION = -20       # an unwilling appellant held firm: of the ruler
GRUDGE_TRUST = -15
ERRAND = "contract_errand"
BROKEN_KIND = "match_broken"
LANE_BACKSTOP_DAYS = 5     # a mind marker this old (queue lost) is struck by rules
# The channel's term on the bond weigher (deeds._weigh_bond `adjust`): in
# person > envoy > letter > the word, and the last to know takes it worst.
CHANNEL_TERM = {"talk": ("in_person", 5), "envoy": ("by_envoy", 0),
                "letter": ("by_letter", -5), "word": ("last_to_know", -15)}
CHANNELS = tuple(CHANNEL_TERM)
ACCEPTING = ("glad", "dutiful", "neutral")
OK_ANSWERS = ("yes", "submitted", "bargained")
LADDER = ("unwilling", "reluctant", "neutral", "dutiful", "glad")
APPEAL_CHOICES = ("hold_firm", "relent", "bargain")
APPEAL_FACT = {"hold_firm": "held_firm", "relent": "relented",
               "bargain": "bargained"}
# a guardian's view of a match is a parent's: the onlooker scale on the deed
GUARDIAN_ONLOOKER = {"glad": "approving", "dutiful": "approving",
                     "neutral": "neutral", "reluctant": "against",
                     "unwilling": "against"}

OPEN, SEALED, VOID = "open", "sealed", "void"
EXCOMM_PENALTY_PIOUS, EXCOMM_PENALTY_ZEALOUS = -52, -62
EXCOMM_PIETY_MIN, EXCOMM_BETROTHAL_FLOOR = 60, -15


# ------------------------------------------------------------------ small reads

def _rows(conn, q, p=None):
    return dp._rows(conn, q, p)


def _one(conn, q, p=None):
    return dp._one(conn, q, p)


def _h01(key):
    from db.religion import h01
    return h01(key)


def _now(conn):
    from db import deeds
    return int(deeds._now(conn))


def _today(conn):
    return int(dp._today(conn))


def _alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
               {"c": cid})
    return bool(row) and not row[0]


def _age(conn, cid, day):
    from db import religion_mechanics as rm
    c = rm._char(conn, cid)
    if not c or not c.get("dob"):
        return None
    return rm._age(c, datetime.date.fromordinal(int(day)))


def _fort(conn, cid):
    from db import life_deeds
    return life_deeds.home_fort(conn, life_deeds.location_of(conn, cid))


def _label(conn, viewer, cid):
    return dp.label_of(conn, viewer, cid)


def _score(conn, a, b, table):
    from db import deeds
    return deeds._score(conn, a, b, table)


def _bump(conn, a, b, table, delta):
    from db.drama_engine import _bump_edge
    _bump_edge(conn, a, b, table, int(delta))


def _traits(conn, cid):
    from db import deeds
    return deeds._traits(conn, cid)[0]


def _regent_guardian(conn, cid):
    """If `cid` is a ruler under regency, return their regent's cid; else None."""
    if not cid:
        return None
    try:
        from db import regency, lieges
        # regency is a RULER's: a ruler's minor child is no ruler, and his
        # parents (the guardians kin.parents_of finds) answer for him - not
        # a regent regency would pick off the seat for any child.
        if not lieges.is_ruler(conn, cid):
            return None
        if not regency.under_regency(conn, cid):
            return None
        reg = regency.regent_of(conn, cid)
        if reg and reg.get("regent_cid"):
            return reg["regent_cid"]
    except Exception:
        pass
    return None


def _regency_refusal(conn, pid=None):
    """If `pid` (default the player) is under regency, return the plain refusal
    reason; else None."""
    pid = pid or dp.player_id(conn)
    if not pid or not _regent_guardian(conn, pid):
        return None
    try:
        from db import regency
        info = regency.regent_of(conn, pid) or {}
        if info.get("reason") == "captive":
            return "The regent holds the seal while you are held."
    except Exception:
        pass
    return "The regent holds the seal until you come of age."


def _parents(conn, cid):
    """A soul's living-or-dead parents' ids (kin.parents_of) - the guardian a
    child under ACT_AGE already has, which a regent's row must not double."""
    if not cid:
        return set()
    from db import kin
    return set(kin.parents_of(conn, cid) or ())


def _is_under_act_age(conn, cid, day):
    """True strictly when `cid` is younger than ACT_AGE (12) on `day`."""
    if not cid:
        return False
    age = _age(conn, cid, day)
    return bool(age is not None and age < ACT_AGE)


MARRIAGE_OFFER_KINDS = ("proposal", "betrothal")


def _answers_by_guardian(conn, cid, day, kind=None):
    """Does a GUARDIAN answer for `cid` on `day`? Always for a child under
    ACT_AGE (12). On a MARRIAGE OFFER (proposal / betrothal) also for anyone
    under the romance floor (ages.ROMANCE_MIN, 18 - user 2026-11-21): the
    promise holds, the wedding waits for the younger one's birthday. A RULER
    (the player included) answers his own marriage offers from
    ages.ADULT_AGE (16 - user 2026-11-29, "answer for a character over 16");
    12-15 his guardian answers - his regent where one rules, else the parent
    / liege fallback the party builders already use."""
    if not cid:
        return False
    if _is_under_act_age(conn, cid, day):
        return True
    if kind not in MARRIAGE_OFFER_KINDS:
        return False
    from db import ages, lieges
    age = _age(conn, cid, day)
    if not ages.is_romance_minor(age):
        return False
    if lieges.is_ruler(conn, cid):
        return age is not None and age < ages.ADULT_AGE
    return True


def _answered_for(conn, c, cid):
    """Is `cid` (the lord) answered for on this contract - under regency, or
    his own row stamped minor (a ruler under 16 with no regent, whose parent
    or liege answers)? Then nobody waits on his chips."""
    return bool(_regent_guardian(conn, cid)
                or (party(c, cid) or {}).get("minor"))


def _row_by_guardian(conn, c, inst, r, day):
    """_answers_by_guardian for a told row: the romance floor reaches only a
    SUBJECT's row (a guardian, proposer or ruler row keeps the ACT_AGE rule)."""
    return _answers_by_guardian(
        conn, r["cid"], day, _kind(c, inst) if r.get("role") == "subject" else None)


def _ask_mind(conn, who, kind, payload):
    """Queue `who`'s decision on the mind lane (reaction_lane): True only for
    an ENRICHED soul with a model reachable and the entry newly queued. The
    player, a placeholder, the dead and an infant are never asked (the rules
    answer, or the lord's own, stands). Never raises."""
    if not who or _is_player(conn, who) or _regent_guardian(conn, who):
        return False
    ck = (payload or {}).get("contract_kind") if isinstance(payload, dict) else None
    has_iid = isinstance(payload, dict) and bool(payload.get("iid"))
    if not ck and has_iid:
        try:
            _inst, _c = _inst_of(conn, payload["iid"])
            ck = _kind(_c, _inst) if _c else None
        except Exception:
            ck = None
    if has_iid and not ck:
        # Unsaved / unresolvable instrument (e.g. immediate=True before save_state):
        # never fall back to betrothal and leak non-betrothal offers onto the marriage lane.
        return False
    if ck == "service":
        # 'Offer a post' (C6b Part 7): ONLY its own lane kind reaches the model; the other asks a
        # service contract raises (contract_answer / proposal) settle on the rules answer.
        if kind != "service_proposal":
            return False
    elif ck == "conversion":
        # CONVERSION V3: ONLY the asked soul's own turn ('conversion_proposal') reaches the model.
        if kind != "conversion_proposal":
            return False
    elif ck and ck != "betrothal":
        # PROMPT: non-betrothal contract mind-lane prompts (concubinage,
        # fosterage, proposal) - settle on the rules answer until
        # the orchestrator wires their prompt builders.
        return False
    try:
        from db import reaction_lane as rl
        return bool(rl.request(conn, who, kind, payload, _now(conn)))
    except Exception as exc:
        print(f"[contracts] mind lane not asked ({kind}): {exc}")
        return False


def _word(conn, sender, subjects, kind, facts, deed_id="", contract_ids=()):
    """A written line in a ruler's voice TO THE LORD: through word.send_word
    (by post, the facts as plain sentences, the sender the bearer) - the
    model drafts the letter from the facts, in the sender's own voice, or no
    letter goes. Never a fixed body. -> the word's event id, or None."""
    try:
        from db import life_deeds, word
        return word.send_word(
            conn, scope="far", kind=kind, subjects=[s for s in subjects if s],
            facts=facts, origin_id=life_deeds.location_of(conn, sender),
            bearer=sender, sender=sender, at_minute=_now(conn),
            deed_id=deed_id or None, contract_ids=list(contract_ids) or None)
    except Exception as exc:
        print(f"[contracts] word {kind} skipped: {exc}")
        return None


def contract_of(inst):
    c = ((inst or {}).get("payload") or {}).get("contract")
    return c if isinstance(c, dict) and c.get("parties") is not None else None


def party(c, cid):
    return next((r for r in (c or {}).get("parties") or [] if r.get("cid") == cid),
                None)


def _side_ruler(c, side):
    return c["proposer"] if side == "ours" else c["counterparty"]


CONTRACT_KINDS = ("betrothal", "concubinage", "fosterage", "service", "proposal", "conversion", "take_vows", "amends")
APPEAL_CONTRACT_KINDS = ("betrothal", "proposal", "concubinage")


def _kind(c, inst=None):
    return ((c or {}).get("kind")
            or ((inst or {}).get("payload") or {}).get("contract_kind")
            or "betrothal")


def _is_match_kind(c, inst=None):
    return _kind(c, inst) in ("betrothal", "proposal")


def _noun(c, inst=None):
    k = _kind(c, inst)
    if k in ("betrothal", "proposal"):
        return "match"
    if k == "fosterage":
        return "fosterage"
    if k == "service":
        return "service"
    if k == "conversion":
        return "conversion"
    if k in ("take_vows", "amends"):
        return "vows" if k == "take_vows" else "amends"
    return "arrangement"


def _station_rank(conn, cid):
    """0 = commoner, 1 = unlanded noble, 2..5 = landed ruler by highest title tier."""
    if not cid:
        return 0
    try:
        from db import death_engine as de
        tiers = [r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.tier", {"c": cid})]
        top = max((de.TIER_ORDER.get(t or "", 0) for t in tiers), default=0)
        if top > 0:
            return top + 1
        row = _one(conn, "MATCH (c:Character {id: $c}) "
                         "RETURN coalesce(c.is_noble, false)", {"c": cid})
        return 1 if row and row[0] else 0
    except Exception:
        return 0


def _awaited(r):
    """Must this row's answer be in before the contract binds? The two rulers
    always; a subject or guardian once they KNOW, or while word of it rides
    to them (a letter or an envoy sent - the lord chose to tell them, and the
    contract does not bind under the rider); an untold one is not waited on;
    never a child under ACT_AGE once told (no act - the guardian answers)."""
    if r.get("minor") and r["role"] != "counterparty":
        return False
    if r["role"] in ("proposer", "counterparty") or r.get("is_cp"):
        return True
    if r.get("in_flight") and not r.get("knows"):
        return True
    return bool(r.get("knows")) and not r.get("minor")


def _is_player(conn, cid):
    return bool(cid) and cid == dp.player_id(conn)


def _road(conn, a, b):
    """Days for word to pass between two souls: none under one roof (or for
    one soul), else the courier's road between where each is."""
    if not a or not b or a == b:
        return 0
    fa, fb = _fort(conn, a), _fort(conn, b)
    if fa and fa == fb:
        return 0
    la, lb = dp.where_is(conn, a), dp.where_is(conn, b)
    if la and la == lb:
        return 0            # courier_days never answers under one day
    return int(dp.courier_days(conn, la, lb))


def _to_proposer(conn, c, ruler, day=None):
    """The road a side's word takes from its ruler to the PROPOSER (the
    binding is when the last reply reaches him). None on the day the two
    rulers stand face to face over it (a proposal made in person -
    `face_day`)."""
    if not ruler or ruler == c["proposer"]:
        return 0
    if day is not None and int(c.get("face_day") or -1) == int(day):
        return 0
    eff = _regent_guardian(conn, ruler) or ruler
    p_eff = _regent_guardian(conn, c["proposer"]) or c["proposer"]
    return _road(conn, eff, p_eff)


def _appeal_to(c, r):
    """Whom a party of THIS match appeals to: the arranging ruler of their own
    side. Only a partner's RULER may break a match (user, 10-21), and the one
    ruler who can give THIS match up for their side is the one who made it -
    lieges.ruler_of_subject names a soul's ruler in general, and for a
    married guardian (the other house's wife for her child), a page or a
    soul whose liege stands above the arranger it names a lord who has no
    say in this match. '' when the appellant is that ruler himself."""
    ruler = _side_ruler(c, r["side"])
    return "" if ruler == r["cid"] else ruler


# --------------------------------------------------------------------- making

def _row(cid, role, side, **kw):
    r = {"cid": cid, "role": role, "side": side, "for": "", "minor": False,
         "knows": False, "channel": "", "told_day": 0, "stance": "", "why": "",
         "answered": False, "answer": "", "reply_day": 0, "reached": False,
         "appeal": "", "appeal_to": "", "appeal_id": "", "appeal_answer": "",
         "appeal_seq": 0, "in_flight": ""}
    r.update(kw)
    return r


def _parent_or_liege_guardian(conn, proposer, cid):
    """Living parent of `cid` (other than `proposer`), or the house ruler /
    liege who speaks for `cid` when no parent lives. When a ruler is under
    regency, their regent speaks as guardian."""
    if not cid:
        return None
    rg = _regent_guardian(conn, cid)
    if rg and rg not in (proposer, cid) and _alive(conn, rg):
        return rg
    from db import kin, lieges
    for p in sorted(kin.parents_of(conn, cid)):
        if p and p not in (proposer, cid) and _alive(conn, p) and not _regent_guardian(conn, p):
            return p
    for p in sorted(kin.parents_of(conn, cid)):
        p_eff = _regent_guardian(conn, p)
        if p_eff and p_eff not in (proposer, cid) and _alive(conn, p_eff):
            return p_eff
    hr = lieges._house_ruler(conn, cid, None)
    if hr:
        hr = _regent_guardian(conn, hr) or hr
    if hr and hr not in (proposer, cid) and _alive(conn, hr):
        return hr
    r = lieges.ruler_of_subject(conn, cid)
    if r:
        r = _regent_guardian(conn, r) or r
    if r and r not in (proposer, cid) and _alive(conn, r):
        return r
    return None


def new_contract(conn, proposer, counterparty, ours, theirs, day, eta=0, *,
                 kind="betrothal", detail=None, terms=None):
    """The contract an arrangement carries from the day it is made.
    Kinds:
      * betrothal   — proposer, counterparty, ours & theirs as subject, plus
                      living parents (up to GUARDIANS_MAX) for a subject under
                      the romance floor, 18 (or regent when a ruler party is
                      under regency).
      * concubinage — the woman (`theirs`) as subject + ALWAYS her guardian
                      even when she is adult.
      * fosterage   — the two guardians ONLY (never the child).
      * service     — the soul (`theirs`) when adult, or a minor's guardian ONLY
                      when `theirs` is a minor (< 16).
      * proposal    — the target (`theirs`) + their guardian when one exists,
                      answering for a target under the romance floor, 18
                      (plus `ours` if distinct from `proposer`)."""
    day = int(day)
    kind = str(kind or "betrothal")
    det = dict(detail if detail is not None else (terms or {}))
    from db import kin
    key = (f"{proposer}|{counterparty}|{ours}|{theirs}|{day}"
           if kind == "betrothal"
           else f"{kind}|{proposer}|{counterparty}|{ours}|{theirs}|{day}")
    c = {"v": 1, "kind": kind, "detail": det, "terms": det, "key": key,
         "state": OPEN, "proposer": proposer, "counterparty": counterparty,
         "ours": ours or "", "theirs": theirs or "",
         "opened_day": day, "due_day": day + DUE_DAYS + 2 * int(eta or 0),
         "ended_day": 0, "end_why": "", "deed_id": "", "parties": []}
    c["parties"].append(_row(proposer, "proposer", "ours",
                             minor=_is_under_act_age(conn, proposer, day),
                             knows=True, channel="own", told_day=day,
                             answered=True, answer="yes", reply_day=day,
                             reached=True))
    rulers = {proposer, counterparty}
    if kind == "fosterage":
        if counterparty and counterparty != proposer:
            c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                     minor=_is_under_act_age(conn, counterparty, day)))
        for side, r_cid in (("ours", proposer), ("theirs", counterparty)):
            rg = _regent_guardian(conn, r_cid)
            if rg and rg not in rulers and _alive(conn, rg) and not party(c, rg):
                c["parties"].append(_row(rg, "guardian", side,
                                         is_cp=(side == "theirs"),
                                         regent_for=r_cid,
                                         **{"for": r_cid}))
        return c

    if kind == "concubinage":
        woman = theirs or counterparty or ""
        if counterparty and counterparty not in (proposer, woman):
            c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                     minor=_is_under_act_age(conn, counterparty, day),
                                     **{"for": woman}))
        if woman and woman != proposer and not party(c, woman):
            reg_w = _regent_guardian(conn, woman)
            min_w = _is_under_act_age(conn, woman, day)
            c["parties"].append(_row(woman, "subject", "theirs",
                                     minor=min_w,
                                     is_cp=(counterparty in (woman, proposer, "")
                                            and not min_w and not reg_w)))
        reg_w = _regent_guardian(conn, woman) if woman else None
        if reg_w and reg_w not in (proposer, woman) and _alive(conn, reg_w):
            guards = [reg_w]
            reg_for_w = woman
        else:
            reg_for_w = ""
            guards = sorted((_regent_guardian(conn, g) or g) for g in kin.parents_of(conn, woman)
                            if (_regent_guardian(conn, g) or g) not in (proposer, woman)
                            and _alive(conn, _regent_guardian(conn, g) or g)) if woman else []
            if not guards and woman:
                try:
                    from db import offer_eligibility as oe
                    g = oe._guardian_for_concubine(conn, proposer, woman)
                    if g:
                        g = _regent_guardian(conn, g) or g
                    if g and g not in (proposer, woman) and _alive(conn, g):
                        guards = [g]
                except Exception:
                    pass
        for g in guards[:GUARDIANS_MAX]:
            if not party(c, g):
                kw_g = {"for": woman}
                if reg_for_w and g == reg_w:
                    kw_g["regent_for"] = reg_for_w
                c["parties"].append(_row(g, "guardian", "theirs", **kw_g))
        for side, r_cid, subj in (("ours", proposer, ours), ("theirs", counterparty, woman)):
            rg = _regent_guardian(conn, r_cid)
            if not rg or rg in rulers or not _alive(conn, rg):
                continue
            existing = party(c, rg)
            if not existing:
                c["parties"].append(_row(rg, "guardian", side,
                                         is_cp=(side == "theirs"),
                                         regent_for=r_cid,
                                         **{"for": subj or r_cid}))
            elif side == "theirs":
                existing["is_cp"] = True
                if not existing.get("regent_for"):
                    existing["regent_cp"] = True
        return c

    if kind in ("conversion", "take_vows", "amends"):
        # Direct two-party ask, asker -> asked (no guardian/regent rows, not appealable).
        if counterparty and counterparty != proposer:
            c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                     minor=_is_under_act_age(conn, counterparty, day)))
        return c

    if kind == "service":
        subj = theirs or counterparty or ""
        age = _age(conn, subj, day) if subj else None
        from db import ages
        reg_s = _regent_guardian(conn, subj) if subj else None
        age_min = ages.is_minor(age) if age is not None else False
        is_min = age_min or bool(reg_s)
        if is_min:
            # Minor's guardian ONLY — never the minor child
            if counterparty and counterparty not in (proposer, subj):
                c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                         minor=_is_under_act_age(conn, counterparty, day),
                                         **{"for": subj}))
            if reg_s and reg_s not in (proposer, subj) and _alive(conn, reg_s):
                guards = [reg_s]
                reg_for_s = subj if not age_min else ""
            else:
                reg_for_s = ""
                guards = sorted(g for g in kin.parents_of(conn, subj)
                                if g not in (proposer, subj) and _alive(conn, g)
                                and not _regent_guardian(conn, g))
                if not guards and subj:
                    g = _parent_or_liege_guardian(conn, proposer, subj)
                    if g and g not in (proposer, subj) and _alive(conn, g):
                        guards = [g]
            for g in guards[:GUARDIANS_MAX]:
                if not party(c, g):
                    is_cp = counterparty in (proposer, subj, "") and g == guards[0]
                    if is_cp:
                        c["counterparty"] = g
                    kw_g = {"for": subj}
                    if reg_for_s and g == reg_s:
                        kw_g["regent_for"] = reg_for_s
                    c["parties"].append(_row(g, "guardian", "theirs",
                                             is_cp=is_cp, **kw_g))
        else:
            # Adult soul ONLY (plus counterparty ruler if distinct and not a guardian)
            if subj and subj != proposer:
                c["parties"].append(_row(subj, "subject", "theirs", minor=False,
                                         is_cp=(counterparty in (subj, proposer, ""))))
            if counterparty and counterparty not in (proposer, subj) and not party(c, counterparty):
                c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                         minor=_is_under_act_age(conn, counterparty, day)))
        for side, r_cid, s_cid in (("ours", proposer, ours), ("theirs", counterparty, subj)):
            rg = _regent_guardian(conn, r_cid)
            if not rg or rg in rulers or not _alive(conn, rg):
                continue
            existing = party(c, rg)
            if not existing:
                c["parties"].append(_row(rg, "guardian", side,
                                         is_cp=(side == "theirs"),
                                         regent_for=r_cid,
                                         **{"for": s_cid or r_cid}))
            elif side == "theirs":
                existing["is_cp"] = True
                if not existing.get("regent_for"):
                    existing["regent_cp"] = True
        return c

    if kind == "proposal":
        if counterparty and counterparty not in (proposer, theirs):
            c["parties"].append(_row(counterparty, "counterparty", "theirs",
                                     minor=_is_under_act_age(conn, counterparty, day)))
        if ours:
            reg_o = _regent_guardian(conn, ours)
            min_o = _answers_by_guardian(conn, ours, day, kind)
            need_g_o = min_o or bool(reg_o)
            if ours not in rulers:
                c["parties"].append(_row(ours, "subject", "ours", minor=min_o))
            elif min_o and party(c, ours):
                party(c, ours)["minor"] = True
            if need_g_o:
                if reg_o and reg_o not in rulers and _alive(conn, reg_o):
                    guards_o = [reg_o]
                    reg_for_o = ours if not min_o else ""
                else:
                    reg_for_o = ""
                    guards_o = sorted(g for g in kin.parents_of(conn, ours)
                                      if g not in rulers and _alive(conn, g)
                                      and not _regent_guardian(conn, g))
                    if not guards_o:
                        g = _parent_or_liege_guardian(conn, proposer, ours)
                        if g and g not in rulers and _alive(conn, g):
                            guards_o = [g]
                for g in guards_o[:GUARDIANS_MAX]:
                    if not party(c, g):
                        kw_g = {"for": ours}
                        if reg_for_o and g == reg_o:
                            kw_g["regent_for"] = reg_for_o
                        c["parties"].append(_row(g, "guardian", "ours", **kw_g))
        if theirs and theirs != proposer:
            reg_t = _regent_guardian(conn, theirs)
            min_t = _answers_by_guardian(conn, theirs, day, kind)
            need_g_t = min_t or bool(reg_t)
            if not party(c, theirs):
                c["parties"].append(_row(theirs, "subject", "theirs", minor=min_t,
                                         is_cp=(counterparty in (theirs, proposer, "") and not need_g_t)))
            elif min_t:
                party(c, theirs)["minor"] = True
            if reg_t and reg_t not in (proposer, theirs) and _alive(conn, reg_t):
                guards = [reg_t]
                reg_for_t = theirs if not min_t else ""
            else:
                reg_for_t = ""
                guards = sorted(g for g in kin.parents_of(conn, theirs)
                                if g not in (proposer, theirs) and _alive(conn, g)
                                and not _regent_guardian(conn, g))
                if not guards:
                    try:
                        from db import offer_eligibility as oe
                        g = oe._proposal_guardian(conn, proposer, theirs)
                        if g:
                            g = _regent_guardian(conn, g) or g
                        if g and g not in (proposer, theirs) and _alive(conn, g):
                            guards = [g]
                    except Exception:
                        pass
                if not guards and need_g_t:
                    g = _parent_or_liege_guardian(conn, proposer, theirs)
                    if g and g not in (proposer, theirs) and _alive(conn, g):
                        guards = [g]
            for g in guards[:GUARDIANS_MAX]:
                if not party(c, g):
                    is_cp = (counterparty in (theirs, proposer, "") and need_g_t and g == guards[0])
                    kw_g = {"for": theirs}
                    if reg_for_t and g == reg_t:
                        kw_g["regent_for"] = reg_for_t
                    c["parties"].append(_row(g, "guardian", "theirs",
                                             is_cp=is_cp, **kw_g))
        for side, r_cid, subj in (("ours", proposer, ours), ("theirs", counterparty, theirs)):
            rg = _regent_guardian(conn, r_cid)
            if not rg:
                continue
            if party(c, r_cid) and _is_under_act_age(conn, r_cid, day):
                party(c, r_cid)["minor"] = True
            if rg not in rulers and _alive(conn, rg):
                existing = party(c, rg)
                if not existing:
                    c["parties"].append(_row(rg, "guardian", side,
                                             is_cp=(side == "theirs"),
                                             regent_for=r_cid,
                                             **{"for": subj or r_cid}))
                elif side == "theirs":
                    existing["is_cp"] = True
                    if not existing.get("regent_for"):
                        existing["regent_cp"] = True
        return c

    # Default: betrothal
    c["parties"].append(_row(counterparty, "counterparty", "theirs",
                             minor=_is_under_act_age(conn, counterparty, day)))
    for side, subj in (("ours", ours), ("theirs", theirs)):
        if not subj:
            continue
        reg_s = _regent_guardian(conn, subj)
        minor = _answers_by_guardian(conn, subj, day, kind)
        need_g = minor or bool(reg_s)
        if subj not in rulers:
            c["parties"].append(_row(subj, "subject", side, minor=minor))
        elif minor and party(c, subj):
            party(c, subj)["minor"] = True
        if need_g:
            if reg_s and reg_s not in rulers and _alive(conn, reg_s):
                guards = [reg_s]
                reg_for_s = subj if not minor else ""
            else:
                reg_for_s = ""
                guards = sorted(g for g in kin.parents_of(conn, subj)
                                if g not in rulers and _alive(conn, g)
                                and not _regent_guardian(conn, g))
                if not guards:
                    g = _parent_or_liege_guardian(conn, proposer, subj)
                    if g and g not in rulers and _alive(conn, g):
                        guards = [g]
            for g in guards[:GUARDIANS_MAX]:
                if not party(c, g):
                    kw_g = {"for": subj}
                    if reg_for_s and g == reg_s:
                        kw_g["regent_for"] = reg_for_s
                    c["parties"].append(_row(g, "guardian", side,
                                             is_cp=(subj == counterparty and g == guards[0]),
                                             **kw_g))
    for side, r_cid, subj in (("ours", proposer, ours), ("theirs", counterparty, theirs)):
        rg = _regent_guardian(conn, r_cid)
        if not rg:
            continue
        if party(c, r_cid) and _is_under_act_age(conn, r_cid, day):
            party(c, r_cid)["minor"] = True
        if rg not in rulers and _alive(conn, rg):
            existing = party(c, rg)
            if not existing:
                c["parties"].append(_row(rg, "guardian", side,
                                         is_cp=(side == "theirs"),
                                         regent_for=r_cid,
                                         **{"for": subj or r_cid}))
            elif side == "theirs":
                existing["is_cp"] = True
                if not existing.get("regent_for"):
                    existing["regent_cp"] = True
    return c


def souls_bound(st_or_conn=None, kinds=None):
    """Every soul bound in an OPEN contract (matches.souls_in_flight passes
    kinds={'betrothal', 'proposal'}; kinds=None includes every contract kind):
    none may be offered again while open."""
    if isinstance(st_or_conn, dict):
        st = st_or_conn
    elif st_or_conn is not None:
        st = dp.load_state(st_or_conn)
    else:
        st = {}
    out = set()
    for inst in (st.get("instruments") or {}).values():
        c = contract_of(inst)
        if c and c.get("state") == OPEN:
            if kinds is not None and _kind(c, inst) not in kinds:
                continue
            pl = inst.get("payload") or {}
            out.update(x for x in (c.get("ours") or pl.get("ours"),
                                   c.get("theirs") or pl.get("theirs")) if x)
            det = c.get("detail") or c.get("terms") or {}
            for ck in ("child_cid", "child_id", "ward", "subject_cid"):
                if det.get(ck):
                    out.add(det[ck])
    return out


# ------------------------------------------------------------------- the views

def _intended(c, inst, r):
    """The soul a subject (or a guardian's child) is to be promised/bound to
    (the contract carries the pair: an NPC proposer consults his side before
    the instrument exists)."""
    pl = (inst or {}).get("payload") or {}
    ours = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
    theirs = c.get("theirs") or pl.get("theirs") or c.get("counterparty") or ""
    kind = _kind(c, inst)
    if kind in ("betrothal", "proposal"):
        me = r["cid"] if r["role"] == "subject" else r.get("for")
        return theirs if me == ours else ours
    if kind == "concubinage":
        patron = ours or c.get("proposer") or ""
        return patron if r.get("side") == "theirs" else theirs
    return (c.get("proposer") or ours) if r.get("side") == "theirs" else (c.get("counterparty") or theirs)


def excomm_penalty(conn, judge_cid, other_cid):
    """Loop 5: penalty (<= 0) when a pious same-faith judge weighs a contract with an excommunicated ruler."""
    if not judge_cid or not other_cid or judge_cid == other_cid: return 0
    try:
        ex = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.excommunicated, false)", {"c": other_cid})
        if not (ex and ex[0]): return 0
        from db import religion, religion_catalog as rc
        fj, fo = religion.religion_of(conn, judge_cid)[0], religion.religion_of(conn, other_cid)[0]
        if not (fj and fo) or rc.resolve_id(fj) != rc.resolve_id(fo): return 0
        jr = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.piety, 50), c.visible_traits, c.values", {"c": judge_cid})
        poles = (set(jr[1] or ()) | set(jr[2] or ())) if jr else set()
        if not jr or "Cynical" in poles: return 0
        return EXCOMM_PENALTY_ZEALOUS if "Zealous" in poles else (EXCOMM_PENALTY_PIOUS if int(jr[0] or 0) >= EXCOMM_PIETY_MIN else 0)
    except Exception:
        return 0


def _subject_view(conn, c, inst, r, channel):
    """(stance, why) of a subject told of the contract:
    - betrothal / proposal: deeds._weigh_bond (desire, regard, lover, age gap, faith)
    - concubinage: faith doctrine, station gap, regard toward the patron
    - fosterage / service: regard, respect, and rank of the lord."""
    from db import deeds
    kind = _kind(c, inst)
    term = CHANNEL_TERM.get(channel)
    other_house = _side_ruler(c, "theirs" if r.get("side") == "ours" else "ours")
    if kind in ("betrothal", "proposal"):
        adjust = {term[0]: term[1]} if term and term[1] else {}
        intended = _intended(c, inst, r) or ""
        ex_p = excomm_penalty(conn, r["cid"], other_house) or excomm_penalty(conn, r["cid"], intended)
        if ex_p:
            adjust["excommunicated"] = ex_p
        return deeds._weigh_bond(conn, r["cid"], intended,
                                 {"id": f"contract|{c['key']}"}, adjust=adjust or None)
    ctx = {"id": f"contract|{c['key']}"}
    me = r["cid"]
    other = _intended(c, inst, r) or c.get("proposer") or ""
    traits, values, _age_me, faith_me = deeds._sheet(conn, ctx, me)
    poles = traits | values
    parts = {}
    if kind == "concubinage":
        if other and other != me:
            parts["opinion"] = _score(conn, me, other, "OPINION_OF") * 0.35
            parts["attraction"] = _score(conn, me, other, "ATTRACTION_TO") * 0.25
            parts["respect"] = _score(conn, me, other, "ESTEEM_OF") * 0.15
            _t, _v, _ao, faith_o = deeds._sheet(conn, ctx, other)
            if faith_me and faith_o and faith_me != faith_o:
                parts["faith"] = -25 if "Zealous" in poles else -10
        try:
            from db import religion
            if int(religion.doctrine_of(conn, me, "concubine_cap", 0) or 0) <= 0:
                parts["faith"] = parts.get("faith", 0) + (-35 if "Zealous" in poles else -18)
        except Exception:
            pass
        rank_me = _station_rank(conn, me)
        rank_o = _station_rank(conn, other)
        if rank_me >= 1 and rank_o <= rank_me:
            parts["station"] = -15 * (1 + max(0, rank_me - rank_o))
            if "Arrogant" in poles or "Ambitious" in poles:
                parts["station"] -= 10
        elif rank_me == 0 and rank_o >= 1:
            parts["station"] = 6 * rank_o + (8 if "Ambitious" in poles else 0)
    else:
        if other and other != me:
            parts["opinion"] = _score(conn, me, other, "OPINION_OF") * 0.35
            parts["respect"] = (_score(conn, me, other, "ESTEEM_OF") * 0.25
                                + _score(conn, me, other, "TRUST_OF") * 0.15)
            rank_diff = _station_rank(conn, other) - _station_rank(conn, me)
            parts["rank"] = rank_diff * 6 + (6 if "Ambitious" in poles and rank_diff > 0 else 0)
        if kind == "fosterage" and (ex_p := excomm_penalty(conn, me, other_house) or excomm_penalty(conn, me, other)):
            parts["excommunicated"] = ex_p
        # 'Offer a post' (C6b Part 7): the office itself weighs - a seat, a herald's tabard, a
        # castle or an embassy is honour (the Ambitious feel it most, the Content least), and a
        # post that would put a friend out of it is a cost.
        pd = ((c.get("detail") or {}).get("post_detail")) if kind == "service" else None
        if isinstance(pd, dict) and pd.get("family"):
            if pd["family"] in ("council", "herald", "castellan", "envoy", "spy"):
                parts["office"] = 6 + (8 if "Ambitious" in poles else 0) - (6 if "Content" in poles else 0)
            holder = pd.get("filled_by") or ""
            if holder and holder != me:
                parts["displace"] = -max(0, _score(conn, me, holder, "OPINION_OF")) * 0.25
    if term and term[1]:
        parts[term[0]] = term[1]
    duty = bool(poles & set(deeds._DUTY_POLES))
    s = sum(parts.values()) + (_h01(f"stance|contract|{c['key']}|{me}") - 0.5) * 10
    st = deeds._band(s, duty)
    return st, deeds._why_of(parts, "duty" if st == "dutiful" else kind)


def _guardian_view(conn, c, inst, r, channel):
    """(stance, why) of a guardian told of a contract:
    - betrothal / proposal: opinion of the intended and house, age gap between
      the two subjects, faith, channel.
    - concubinage: faith doctrine, station gap, regard toward the patron.
    - fosterage / service: guardian-to-lord regard, respect, and rank."""
    from db import deeds
    kind = _kind(c, inst)
    ctx = {"id": f"contract|{c['key']}"}
    g, child = r["cid"], r.get("for") or ""
    other = _intended(c, inst, r) or ""
    other_side = "theirs" if r["side"] == "ours" else "ours"
    house = _side_ruler(c, other_side)
    traits, values, _age_g, faith = deeds._sheet(conn, ctx, g)
    poles = traits | values
    parts = {}
    if kind in ("betrothal", "proposal"):
        if other:
            parts["opinion"] = _score(conn, g, other, "OPINION_OF") * 0.3
            _t, _v, age_o, faith_o = deeds._sheet(conn, ctx, other)
            _t, _v, age_c, _f = deeds._sheet(conn, ctx, child) if child else (0, 0, None, "")
            if age_o is not None and age_c is not None:
                gap = abs(age_o - age_c)
                if gap > 25:
                    parts["age_gap"] = -35
                elif gap > 15:
                    parts["age_gap"] = -20
                elif gap > 10:
                    parts["age_gap"] = -8
            if faith and faith_o and faith != faith_o:
                parts["faith"] = -30 if "Zealous" in poles else -12
        if house and house != g:
            parts["house"] = _score(conn, g, house, "OPINION_OF") * 0.3
    elif kind == "concubinage":
        patron = other or house or c.get("proposer") or ""
        woman = child or c.get("theirs") or ""
        if patron and patron != g:
            parts["opinion"] = _score(conn, g, patron, "OPINION_OF") * 0.35
            parts["respect"] = (_score(conn, g, patron, "ESTEEM_OF") * 0.2
                                + _score(conn, g, patron, "FEAR_OF") * 0.15)
            _t, _v, _ao, faith_o = deeds._sheet(conn, ctx, patron)
            if faith and faith_o and faith != faith_o:
                parts["faith"] = -25 if "Zealous" in poles else -10
        try:
            from db import religion
            if int(religion.doctrine_of(conn, g, "concubine_cap", 0) or 0) <= 0:
                parts["faith"] = parts.get("faith", 0) + (-35 if "Zealous" in poles else -18)
        except Exception:
            pass
        rank_w = _station_rank(conn, woman or g)
        rank_p = _station_rank(conn, patron)
        if rank_w >= 1 and rank_p <= rank_w:
            parts["station"] = -15 * (1 + max(0, rank_w - rank_p))
        elif rank_w == 0 and rank_p >= 1:
            parts["station"] = 5 * rank_p
    else:
        lord = house or other or c.get("proposer") or ""
        if lord and lord != g:
            parts["opinion"] = _score(conn, g, lord, "OPINION_OF") * 0.35
            parts["respect"] = (_score(conn, g, lord, "ESTEEM_OF") * 0.25
                                + _score(conn, g, lord, "TRUST_OF") * 0.15)
            rank_diff = _station_rank(conn, lord) - _station_rank(conn, g)
            parts["rank"] = rank_diff * 6 + (6 if "Ambitious" in poles and rank_diff > 0 else 0)
    if kind in ("betrothal", "proposal", "fosterage") and (ex_p := excomm_penalty(conn, g, house) or excomm_penalty(conn, g, other)):
        parts["excommunicated"] = ex_p
    term = CHANNEL_TERM.get(channel)
    if term and term[1]:
        parts[term[0]] = term[1]
    duty = bool(poles & set(deeds._DUTY_POLES))
    s = sum(parts.values()) + (_h01(f"stance|contract|{c['key']}|{g}") - 0.5) * 10
    st = deeds._band(s, duty)
    default_why = "match" if kind in ("betrothal", "proposal") else kind
    return st, deeds._why_of(parts, "duty" if st == "dutiful" else default_why)


def _band_up(stance):
    i = LADDER.index(stance) if stance in LADDER else 2
    return LADDER[min(len(LADDER) - 1, i + 1)]


# -------------------------------------------------------------------- telling

def _mark_told(conn, c, inst, r, channel, day):
    r["knows"] = True
    r["channel"] = channel
    r["told_day"] = int(day)
    r["in_flight"] = ""
    if _is_player(conn, r["cid"]) and not r.get("minor") \
            and not _regent_guardian(conn, r["cid"]):
        # the lord's view is his own: no rule takes it for him
        r["stance"], r["why"] = "", ""
    elif r["role"] == "guardian":
        r["stance"], r["why"] = _guardian_view(conn, c, inst, r, channel)
    else:
        r["stance"], r["why"] = _subject_view(conn, c, inst, r, channel)


def _reply_day(conn, c, r, channel, day, back=None):
    """The day this row's answer reaches the PROPOSER, counted by who is
    where: from the soul to the ruler of their side (the road a letter's
    answer rides; an envoy's `back` - as long again as he rode; nothing face
    to face), then from that ruler to the proposer (nothing when he is the
    proposer)."""
    ruler = _side_ruler(c, r["side"])
    eff = _regent_guardian(conn, ruler) or ruler
    if back is None:
        back = 0 if channel in ("talk", "own") else _road(conn, r["cid"], eff)
    return int(day) + int(back) + _to_proposer(conn, c, ruler, day)


def _against(r):
    """Is this told soul set against the match - the guardian unwilling, the
    subject reluctant or worse? (An appeal.)"""
    if r["role"] == "guardian":
        return r["stance"] == "unwilling"
    return r["stance"] not in ACCEPTING


def _answer_row(conn, inst, c, r, day, st=None, back=None):
    """A told soul answers: a child under ACT_AGE (or, on a marriage offer, a
    subject under the romance floor, or a ruler under regency)
    has no act; one who can live with it says yes; the unwilling (and the
    reluctant, for a subject) appeal to their own ruler. Nobody refuses. THE
    LORD IS NEVER ANSWERED FOR unless a minor or under regency: his row waits
    on his own word (consent / appeal - act())."""
    if _row_by_guardian(conn, c, inst, r, day):
        r["minor"] = True
    if r.get("minor") or _regent_guardian(conn, r["cid"]):
        r.update(answered=True, answer="minor", reached=True,
                 reply_day=int(day))
        return
    if _is_player(conn, r["cid"]):
        return
    # MIND LANE 'contract_answer': an ENRICHED soul answers by the model
    # (accept / appeal); the row waits, unanswered, exactly as any unanswered
    # row does, and the rules answer below stands for a stale entry. Needs the
    # stored instrument (an NPC proposer's own side is consulted before it
    # exists: rules at once).
    if inst and inst.get("id") and c.get("state") in (OPEN, SEALED) and _ask_mind(
            conn, r["cid"], "contract_answer",
                          {"iid": inst["id"], "cid": r["cid"], "contract_kind": _kind(c, inst)}):
        r.update(answered=False, answer="",
                 mind={"kind": "contract_answer", "day": int(day),
                       "back": back})
        return
    _answer_by_rules(conn, inst, c, r, day, st, back)


def _answer_by_rules(conn, inst, c, r, day, st=None, back=None):
    """The rules answer of a told soul: one who can live with it says yes,
    the unwilling (and the reluctant, for a subject) appeal to their own
    ruler when the contract kind allows appeals. (The thin soul's, and the
    mind lane's fallback.)"""
    if not _against(r) or _kind(c, inst) not in APPEAL_CONTRACT_KINDS:
        rd = _reply_day(conn, c, r, r.get("channel"), day, back)
        r.update(answered=True, answer="yes", reply_day=rd,
                 reached=rd <= int(day))
        if r["role"] == "guardian" and r["side"] == "theirs" \
                and _regent_guardian(conn, c.get("counterparty")) == r["cid"]:
            cp = party(c, c.get("counterparty"))
            if cp and not cp.get("answered"):
                cp.update(knows=True, answered=True, answer="yes",
                          reply_day=rd, reached=rd <= int(day))
        return
    _appeal(conn, inst, c, r, day, st)


def _tell_row(conn, inst, c, r, channel, day, st=None, back=None):
    """THE TELLING (any channel): the row learns of the contract, takes its
    view, answers. Once sealed, the told soul also learns the DEED - through
    deeds.learn, the one door - keeping the view just taken."""
    _mark_told(conn, c, inst, r, channel, day)
    if c.get("state") == SEALED and c.get("deed_id"):
        _learn_deed(conn, c, r, channel)
    _answer_row(conn, inst, c, r, day, st, back)


def _reach_player(conn, inst, c, r, day):
    """An AI house's contract for the LORD (or his child under ACT_AGE): the
    ruler of that side tells him - face to face under one roof, else by a
    letter that CARRIES the contract (post_api.read_letter tells him when he
    reads it; the row waits in flight till then). Never answered for him."""
    if r.get("knows") or r.get("in_flight") or not inst or not inst.get("id"):
        return
    if r.get("minor") or _regent_guardian(conn, r["cid"]):
        ruler = _side_ruler(c, r["side"])
        here = _fort(conn, _regent_guardian(conn, ruler) or ruler) if ruler else None
        if here and here == _fort(conn, r["cid"]):
            _tell_row(conn, inst, c, r, "talk", day)
        return
    ruler = _side_ruler(c, r["side"])
    if not ruler or not _alive(conn, ruler):
        return
    here = _fort(conn, ruler)
    if here and here == _fort(conn, r["cid"]):
        _mark_told(conn, c, inst, r, "talk", day)
        return
    pl = inst.get("payload") or {}
    pid = r["cid"]
    mine = r.get("for") or pid
    other = _intended(c, inst, r) or (pl.get("theirs") if mine == pl.get("ours") else pl.get("ours"))
    from db import word
    who = "the lord" if mine == pid else f"the lord's child {word.tok(mine)}"
    kind = _kind(c, inst)
    if kind == "concubinage":
        facts = [f"{word.tok(ruler)} would give {who} as concubine to "
                 f"{word.tok(other)}, and the arrangement waits on the lord's answer."]
        wkind = "concubinage_proposed"
    elif kind == "fosterage":
        facts = [f"{word.tok(ruler)} proposes a fosterage of {who} with "
                 f"{word.tok(other)}, and the fosterage waits on the lord's answer."]
        wkind = "fosterage_proposed"
    elif kind == "service":
        facts = [f"{word.tok(ruler)} proposes that {who} enter the service of "
                 f"{word.tok(other)}, and it waits on the lord's answer."]
        wkind = "service_proposed"
    else:
        facts = [f"{word.tok(ruler)} would promise {who} in marriage to "
                 f"{word.tok(other)}, and the match waits on the lord's answer."]
        if pl.get("alliance"):
            facts.append("The match is asked with a pact that the two houses "
                         "stand as allies.")
        wkind = "match_proposed"
    # the ruler's OWN letter: the facts go to the word door and the model
    # drafts it (no fixed body); the row waits on it ('word:<event>') until
    # the drafted letter is sealed carrying the contract (word._post_letter)
    ev = _word(conn, ruler, [ruler, mine, other], wkind, facts,
               contract_ids=[inst["id"]])
    if ev:
        r["in_flight"] = f"word:{ev}"


def _deed_stance(r):
    if r["role"] == "guardian":
        return GUARDIAN_ONLOOKER.get(r["stance"], "")
    return r["stance"]


def _learn_deed(conn, c, r, channel):
    from db import deeds
    via = "letter" if channel == "letter" else "told"
    st = _deed_stance(r)
    if not deeds.learn(conn, r["cid"], c["deed_id"], via, _now(conn),
                       sctx={"preset": {r["cid"]: (st, r["why"])}}):
        deeds.restance(conn, r["cid"], c["deed_id"], st, r["why"])


def _consult_side(conn, inst, c, side, day, st=None):
    """An NPC ruler's own side, by rules and time: he tells the souls of the
    match who stand under his roof today, face to face; they answer, and any
    appeal comes to him at once (an ENRICHED soul's answer, and an enriched
    ruler's, ride the mind lane - 'contract_answer' / 'appeal_answer' - with
    these rules standing until it answers). Souls away hear it later, by the
    word."""
    ruler = _side_ruler(c, side)
    reg = _regent_guardian(conn, ruler)
    here = (_fort(conn, reg) or _fort(conn, ruler)) if reg else _fort(conn, ruler)
    for r in c["parties"]:
        if r["side"] != side or r["role"] not in ("subject", "guardian") \
                or r.get("knows"):
            continue
        if not _alive(conn, r["cid"]):
            continue
        if _is_player(conn, r["cid"]) and not r.get("minor") \
                and not _regent_guardian(conn, r["cid"]):
            # the lord is told wherever he is (never answered for); before
            # the proposal exists matches.offer reaches him after sending
            _reach_player(conn, inst, c, r, day)
            continue
        is_reg = r["role"] == "guardian" and (
            r["cid"] == reg
            or (r.get("for") and _regent_guardian(conn, r["for"]) == r["cid"]))
        if not is_reg and (not here or _fort(conn, r["cid"]) != here):
            continue
        _tell_row(conn, inst, c, r, "talk", day, st)
        if c.get("state") != OPEN:
            return


# ------------------------------------------------------------------- appeals

def _appeal(conn, inst, c, r, day, st=None):
    """The told soul begs THEIR OWN side's arranging ruler (_appeal_to).
    Appeals apply only to betrothal / proposal / concubinage; fosterage and
    service submit directly. The player's is a Matter (petitions kind 'appeal');
    an NPC ruler answers by rules now - again, while a bargain leaves the
    appeal open (at most once per band) - or, ENRICHED, by the model on the
    mind lane ('appeal_answer'). Nobody to appeal to: they submit."""
    kind = _kind(c, inst)
    if kind not in APPEAL_CONTRACT_KINDS:
        rd = _reply_day(conn, c, r, r.get("channel"), day)
        r.update(answered=True, answer="yes", reply_day=rd,
                 reached=rd <= int(day))
        return
    ruler = _appeal_to(c, r)
    eff_ruler = (_regent_guardian(conn, ruler) or ruler) if ruler else ""
    if eff_ruler and r["cid"] == eff_ruler:
        _resolve_appeal(conn, inst, c, r, "relent", eff_ruler, day, st,
                        mint=False)
        return
    r.update(answered=False, answer="appeal", appeal="open",
             appeal_to=eff_ruler or ruler or "")
    pid = dp.player_id(conn)
    iid = (inst or {}).get("id") or ""
    if not eff_ruler or (eff_ruler == pid and not iid):
        _resolve_appeal(conn, inst, c, r, "hold_firm", eff_ruler or "", day, st,
                        mint=False)
        return
    if eff_ruler == pid:
        from db import petitions
        rec = petitions.open_appeal(conn, r["cid"], iid, int(day), pid=pid,
                                    about=_intended(c, inst, r) or "",
                                    child=r.get("for") or "", kind=kind)
        if rec:
            r["appeal_id"] = rec["id"]
            return
        # a soul who cannot come before him (dead, held) cannot beg: submits
        _resolve_appeal(conn, inst, c, r, "hold_firm", eff_ruler, day, st,
                        mint=False)
        return
    # MIND LANE 'appeal_answer': an ENRICHED NPC ruler decides it by the
    # model; the row keeps `appeal: open` (the match waits on it)
    if iid and c.get("state") in (OPEN, SEALED) \
            and _queue_appeal(conn, iid, r, eff_ruler, day):
        return
    _appeal_by_rules(conn, inst, c, r, eff_ruler, day, st)


def _queue_appeal(conn, iid, r, ruler, day):
    """Queue the NPC ruler's answer on the lane and mark the row. True when
    queued (enriched ruler, a model reachable)."""
    if _ask_mind(conn, ruler, "appeal_answer",
                 {"iid": iid, "appellant": r["cid"], "ruler": ruler,
                  "seq": int(r.get("appeal_seq") or 0)}):
        r["mind"] = {"kind": "appeal_answer", "day": int(day),
                     "ruler": ruler}
        return True
    return False


def _appeal_by_rules(conn, inst, c, r, ruler, day, st=None):
    """The NPC ruler's rules answers, until the appeal settles (a bargain may
    leave it open: at most once per band)."""
    for _ in range(len(LADDER)):
        choice = _npc_appeal_choice(conn, ruler, r, c, inst)
        _resolve_appeal(conn, inst, c, r, choice, ruler, day, st)
        if r.get("appeal") != "open" or c.get("state") not in (OPEN, SEALED):
            return
    # bargained over and over and still set against it: he holds firm
    _resolve_appeal(conn, inst, c, r, "hold_firm", ruler, day, st)


def _npc_appeal_choice(conn, ruler, r, c, inst):
    """An NPC ruler's answer to an appeal, BY RULES (relenting is rare). What
    he thinks of the appellant and of the other house, and his traits, cited
    from db/traits.json: Compassionate "mercy comes easily"; Stubborn "will
    not be moved"; Callous "other people's pain is other people's problem";
    Arrogant "certain of their own splendour".
    An ENRICHED ruler's answer rides the mind lane ('appeal_answer', _appeal);
    this rules answer is the thin ruler's and the lane's fallback."""
    traits = _traits(conn, ruler)
    op = _score(conn, ruler, r["cid"], "OPINION_OF")
    other_side = "theirs" if r["side"] == "ours" else "ours"
    house = _side_ruler(c, other_side)
    op_house = _score(conn, ruler, house, "OPINION_OF") if house else 0
    relent = 0.04 + 0.08 * max(0, op) / 100.0
    bargain = 0.20 + 0.15 * max(0, op) / 100.0
    if "Compassionate" in traits:
        relent += 0.08
        bargain += 0.10
    if op_house <= -20:
        relent += 0.06
    for t in ("Stubborn", "Callous", "Arrogant"):
        if t in traits:
            relent -= 0.03
            bargain -= 0.07
    relent = max(0.01, min(0.25, relent))
    bargain = max(0.05, min(0.50, bargain))
    seq = int(r.get("appeal_seq") or 0)
    h = _h01(f"appeal|{c['key']}|{r['cid']}" + (f"|{seq}" if seq else ""))
    if h < relent:
        return "relent"
    if h < relent + bargain:
        return "bargain"
    return "hold_firm"


def _resolve_appeal(conn, inst, c, r, choice, ruler, day, st=None, mint=True):
    """The ruler's answer to an appeal, applied to the row and the match.
    hold_firm: the appellant SUBMITS (the view stays; unwilling -> a grudge).
    bargain: one band toward accepting - it proceeds once that is a view the
    appellant can live with, else the appeal STAYS OPEN (the ruler may
    bargain again, hold firm or relent). relent: before binding the contract
    is withdrawn (on the answering house's side: its refusal), after it the
    match is BROKEN. Each answer is its own `appeal` deed (appeal_seq). The
    submission's word reaches the proposer by the road: the appeal to an NPC
    ruler from afar, then that ruler's word to the proposer."""
    day = int(day)
    pid = dp.player_id(conn)
    r["appeal"] = ""
    r.pop("mind", None)         # the lane's marker: the ruler has answered
    r["appeal_answer"] = choice
    seq = int(r.get("appeal_seq") or 0)
    r["appeal_seq"] = seq + 1
    iid = (inst or {}).get("id") or ""
    if mint and ruler:
        try:
            from db import life_deeds
            life_deeds.appeal(conn, r["cid"], ruler, APPEAL_FACT[choice], day,
                              ref_id=iid or c["key"], for_cid=r.get("for") or "",
                              seq=seq)
        except Exception as exc:
            print(f"[contracts] appeal deed skipped: {exc}")
    # the appellant's word, now settled, rides to the proposer
    rd = day + (0 if not ruler or ruler == pid else _road(conn, r["cid"], ruler)) \
        + _to_proposer(conn, c, ruler, day)
    if choice == "hold_firm":
        r.update(answered=True, answer="submitted", reply_day=rd, reached=rd <= day)
        if r["stance"] == "unwilling" and ruler and ruler != r["cid"] \
                and r["cid"] != pid:
            _bump(conn, r["cid"], ruler, "OPINION_OF", GRUDGE_OPINION)
            _bump(conn, r["cid"], ruler, "TRUST_OF", GRUDGE_TRUST)
            r["grudge"] = ruler     # the hook a FLIGHT epic will read
    elif choice == "bargain":
        if r["cid"] != pid:
            r["stance"] = _band_up(r["stance"])
            r["why"] = "bargained"
        if r["cid"] != pid and _against(r):
            # still set against it: the appeal waits on the ruler again
            r.update(answered=False, answer="appeal", appeal="open")
        else:
            r.update(answered=True, answer="bargained", reply_day=rd,
                     reached=rd <= day)
    else:
        r.update(answered=True, answer="relented", reached=True, reply_day=day)
        if c["state"] == OPEN:
            if ruler and (ruler == c["counterparty"]
                          or _regent_guardian(conn, c["counterparty"]) == ruler):
                cp = party(c, c["counterparty"])
                # his refusal rides his reply to the proposer
                back = _to_proposer(conn, c, c["counterparty"], day)
                if cp:
                    cp.update(answered=True, answer="no", reply_day=day + back,
                              reached=back == 0)
            else:
                _withdraw(c, inst, st, day, "relented")
        elif c["state"] == SEALED:
            _break(conn, inst, c, r, ruler, day)
    if r["role"] == "guardian" and r["side"] == "theirs" \
            and r.get("answer") in OK_ANSWERS \
            and _regent_guardian(conn, c.get("counterparty")) == r["cid"]:
        cp = party(c, c.get("counterparty"))
        if cp and not cp.get("answered"):
            cp.update(knows=True, answered=True, answer="yes",
                      reply_day=r.get("reply_day", day),
                      reached=bool(r.get("reached")))
    if c["state"] == SEALED and c.get("deed_id") and r["role"] == "subject" \
            and choice in ("hold_firm", "bargain"):
        from db import deeds
        deeds.restance(conn, r["cid"], c["deed_id"], r["stance"], r["why"])


def _close(c, state, day, why=""):
    c["state"] = state
    c["ended_day"] = int(day)
    c["end_why"] = str(why or "")


def _withdraw(c, inst, st, day, why):
    _close(c, "withdrawn", day, why)
    if inst is not None and inst.get("state") in ("riding", "arrived"):
        inst["state"] = "void"
        inst["void_why"] = "withdrawn"
        inst["answered_day"] = int(day)
        if st is not None and inst.get("id") in st.get("pending", []):
            st["pending"].remove(inst["id"])


def _break(conn, inst, c, r, ruler, day):
    """Relented after binding: the match/arrangement is broken by the ruler
    (only a partner's RULER may), the betrothal_broken deed is his (for a
    match), and the other house is told BY LETTER."""
    from db import religion_mechanics as rm
    kind = _kind(c, inst)
    pl = (inst or {}).get("payload") or {}
    a = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
    b = c.get("theirs") or pl.get("theirs") or ""
    other = c["counterparty"] if r["side"] == "ours" else c["proposer"]
    if kind == "concubinage":
        if a and b:
            conn.execute("MATCH (k:Character {id: $k})-[rel:CONCUBINE_OF]->"
                         "(p:Character {id: $p}) DELETE rel",
                         {"k": b, "p": a})
        _close(c, "broken", day, "relented")
        c["broken_deed"] = ""
        if other and other != ruler and a and b:
            if _is_player(conn, other):
                from db import word
                _word(conn, ruler, [ruler, a, b], "concubinage_broken",
                      [f"{word.tok(ruler)} sets aside the concubinage of "
                       f"{word.tok(b)} to {word.tok(a)}."])
            else:
                _letter(conn, ruler, other, "",
                        f"{_label(conn, other, ruler)} sets aside the concubinage "
                        f"of {_label(conn, other, b)} to {_label(conn, other, a)}.")
        return
    if kind not in ("betrothal", "proposal"):
        _close(c, "broken", day, "relented")
        c["broken_deed"] = ""
        return
    freed = r["cid"] if r["role"] == "subject" else (r.get("for") or "")
    # the jilted is the OTHER side's soul of the match, whoever begged it
    jilted = b if r["side"] == "ours" else a
    did = rm.break_betrothal(conn, a, b, ruler, day, freed=freed, jilted=jilted)
    _close(c, "broken", day, "relented")
    c["broken_deed"] = did or ""
    # the pact sealed beside the match rested on it: it ends with it
    if pl.get("allied") or pl.get("alliance"):
        try:
            from db import alliances
            if alliances.end_with_match(conn, c["proposer"], c["counterparty"],
                                        (a, b), day, breaker_cid=ruler):
                pl["allied"] = False
        except Exception as exc:
            print(f"[contracts] the pact's end skipped: {exc}")
    if did and other and other != ruler:
        if _is_player(conn, other):
            # a written line to the LORD: the ruler's own letter, drafted by
            # the model from the facts (word.send_word); never a fixed body.
            # The deed is his when he reads it.
            from db import word
            _word(conn, ruler, [ruler, a, b], BROKEN_KIND,
                  [f"{word.tok(ruler)} breaks off the match of "
                   f"{word.tok(a)} and {word.tok(b)}, which had been "
                   f"promised."], deed_id=did)
        else:
            _letter(conn, ruler, other, did,
                    f"{_label(conn, other, ruler)} breaks off the match of "
                    f"{_label(conn, other, a)} and {_label(conn, other, b)}.")


def _letter(conn, sender, recipient, deed_id, body, contract_ids=()):
    """A sealed narration letter that RIDES the post (queued; the courier
    carries it) and makes the deed known to whoever it reaches - or,
    carrying a contract (`contract_ids`), tells its recipient of the match
    when it reaches them (post_engine). ONLY between NPCs (house to house:
    its body is the facts the recipient's own model reads, never a line the
    lord is shown). A letter to the LORD is a written line in a soul's voice
    and goes through _word instead (word.send_word)."""
    try:
        from db import post_engine as pe
        lid = pe.create_letter(conn, sender, recipient, body, intent="news",
                               signed=True, origin="instrument")
        if not lid:
            return ""
        letter = pe.load_letter(conn, lid)
        if letter is not None:
            if deed_id:
                letter["deed_ids"] = [deed_id]
            if contract_ids:
                letter["contract_ids"] = list(contract_ids)
            letter["narration"] = True
            pe.save_letter(conn, {**letter, "id": lid})
        return lid
    except Exception as exc:
        print(f"[contracts] letter skipped: {exc}")
        return ""


# ------------------------------------------------------------------- binding

def _present(conn, c, inst):
    """The souls of the couple who learn the sealed deed AT ONCE: one who
    KNEW of the contract (a ruler who is himself one of the couple knows his
    own proposal). Standing under an arranger's roof tells nobody: the order
    of telling is the lord's, and one not yet told stays untold until told
    or until the word reaches them (the last to know)."""
    pl = (inst or {}).get("payload") or {}
    out = set()
    for cid in (pl.get("ours"), pl.get("theirs")):
        if not cid:
            continue
        r = party(c, cid)
        if r is None or r.get("knows"):
            out.add(cid)
    return out


def _untold(c):
    """The living-or-not souls of the match not yet told of it (subject and
    guardian rows) - kept out of the sealed deed's first knowers."""
    return {r["cid"] for r in c["parties"]
            if r["role"] in ("subject", "guardian") and not r.get("knows")}


def _void_on_death(conn, inst, c, day, st=None):
    """A DEATH voids an open contract: one of the subjects dead (the
    arrangement cannot be made), or either arranging ruler dead (his heir did
    not propose it, nor consent - void, never handed on: the new ruler may
    make his own). The appeals it held close with it; the instrument still on
    the road is void; the other ruler, when he knew of it and the dead soul
    was of the first ruler's side, has it by letter from that ruler.
    -> True when voided."""
    if c.get("state") != OPEN:
        return False
    pl = (inst or {}).get("payload") or {}
    det = c.get("detail") or c.get("terms") or {}
    couple = [x for x in (pl.get("ours") or c.get("ours"),
                          pl.get("theirs") or c.get("theirs"),
                          det.get("child_cid"), det.get("child_id")) if x]
    # Deduplicate while preserving order
    seen_c = set()
    couple = [x for x in couple if not (x in seen_c or seen_c.add(x))]
    dead = next((x for x in couple if not _alive(conn, x)), "")
    gone = next((x for x in (c["proposer"], c["counterparty"])
                 if x and not _alive(conn, x)), "")
    if not dead and not gone:
        return False
    _close(c, "void", day, "death")
    for r in c["parties"]:
        if r.get("appeal") == "open":
            r["appeal"] = ""
        r["in_flight"] = ""
    if inst is not None and inst.get("state") in ("riding", "arrived"):
        inst["state"] = "void"
        inst["void_why"] = "death"
        inst["answered_day"] = int(day)
        if st is not None and inst.get("id") in st.get("pending", []):
            st["pending"].remove(inst["id"])
    if dead and not gone:
        side = "ours" if dead == couple[0] else "theirs"
        writer = _side_ruler(c, side)
        other = _side_ruler(c, "theirs" if side == "ours" else "ours")
        cp = party(c, c["counterparty"]) or {}
        if writer and other and writer != other \
                and not _is_player(conn, writer) and cp.get("knows"):
            pa, pb = couple[0], couple[-1]
            kind = _kind(c, inst)
            noun = _noun(c, inst)
            wkind = "match_void" if kind in ("betrothal", "proposal") else f"{kind}_void"
            if _is_player(conn, other):
                from db import word
                if kind in ("betrothal", "proposal"):
                    wtxt = (f"The match of {word.tok(pa)} and {word.tok(pb)} "
                            f"cannot be made: {word.tok(dead)} is dead.")
                else:
                    wtxt = (f"The {noun} of {word.tok(pb)} cannot be made: "
                            f"{word.tok(dead)} is dead.")
                _word(conn, writer, [writer, pa, pb], wkind, [wtxt])
            else:
                if kind in ("betrothal", "proposal"):
                    ltxt = (f"The match of {_label(conn, other, pa)} and "
                            f"{_label(conn, other, pb)} cannot be made: "
                            f"{_label(conn, other, dead)} is dead.")
                else:
                    ltxt = (f"The {noun} of {_label(conn, other, pb)} "
                            f"cannot be made: {_label(conn, other, dead)} is dead.")
                _letter(conn, writer, other, "", ltxt)
    return True


def _is_regent_row_for(conn, c, g, ruler_cid, for_cid, day):
    """Was guardian row `g` added solely to stand in as regent for `ruler_cid`
    (rather than as a parent guardian of a child under ACT_AGE)?"""
    if g.get("role") != "guardian":
        return False
    if g.get("regent_for") == ruler_cid or g.get("regent_cp"):
        return True
    target = g.get("for") or ""
    if not target or (target != ruler_cid and target != for_cid):
        return False
    if (_answers_by_guardian(conn, target, day, _kind(c))
            and g["cid"] in set(_parents(conn, target))):
        return False
    return True


def _reconcile_regency(conn, inst, c, day, st=None):
    """Reconcile regency dynamically on an OPEN contract:
      * While `_regent_guardian(conn, ruler)` is truthy on an unbound side,
        ensure that regent has an active `guardian` row on that side (and
        replace any unanswered stale regent row).
      * When `_regent_guardian(conn, ruler)` becomes None, remove any
        UNANSWERED regent guardian row for that ruler and clear any
        regency-stamped `"minor"` state on a ruler aged >= ACT_AGE so he
        regains his own say — while keeping any answer the regent already gave.
    """
    if not isinstance(c, dict) or c.get("state") != OPEN:
        return
    day = int(day)
    pl = (inst or {}).get("payload") or {}
    ours_sub = c.get("ours") or pl.get("ours") or ""
    theirs_sub = c.get("theirs") or pl.get("theirs") or ""
    for side, ruler_key, sub_cid in (
        ("ours", "proposer", ours_sub),
        ("theirs", "counterparty", theirs_sub),
    ):
        ruler = c.get(ruler_key) or ""
        if not ruler:
            continue
        r_row = party(c, ruler)
        # (a SUBJECT row, when the ruler side is the soul the offer is for, also
        # answers by guardian under the romance floor on a marriage offer; so
        # does a ruler who is himself the side's soul - a betrothal keeps his
        # counterparty / proposer row, never a subject one - batch-1129b)
        under_act = _is_under_act_age(conn, ruler, day) or bool(
            r_row is not None
            and (r_row.get("role") == "subject" or (sub_cid and ruler == sub_cid))
            and _answers_by_guardian(conn, ruler, day, _kind(c, inst)))
        reg = _regent_guardian(conn, ruler)
        for_cid = (
            ruler if (r_row and r_row.get("role") == "subject")
            else (sub_cid or ruler)
        )
        if reg:
            if r_row is not None:
                r_row["minor"] = bool(under_act)
            # Remove any unanswered regent row on this side for a previous regent
            kept = []
            for p in c["parties"]:
                if (
                    p.get("side") == side
                    and p.get("role") == "guardian"
                    and p.get("cid") != reg
                    and not p.get("answered")
                    and _is_regent_row_for(conn, c, p, ruler, for_cid, day)
                    and not (
                        _answers_by_guardian(conn, p.get("for") or "", day, _kind(c))
                        and p["cid"] in set(_parents(conn, p.get("for") or ""))
                    )
                ):
                    continue
                kept.append(p)
            c["parties"] = kept
            # Ensure the active regent has a guardian row on this side
            g_row = next(
                (p for p in c["parties"]
                 if p.get("cid") == reg and p.get("side") == side
                 and p.get("role") == "guardian"),
                None,
            )
            if g_row is None and not any(p.get("cid") == reg for p in c["parties"]):
                g_row = {
                    "cid": reg, "role": "guardian", "side": side,
                    "for": for_cid, "regent_for": ruler,
                    "minor": False,
                    "knows": side == "ours",
                    "channel": "own" if side == "ours" else "",
                    "told_day": day if side == "ours" else 0,
                    "stance": "", "why": "",
                    "answered": side == "ours",
                    "answer": "yes" if side == "ours" else "",
                    "reply_day": day if side == "ours" else 0,
                    "reached": side == "ours",
                    "appeal": "", "appeal_to": "", "appeal_answer": "",
                    "in_flight": "",
                }
                c["parties"].append(g_row)
                if side == "ours":
                    g_row["stance"], g_row["why"] = _guardian_view(
                        conn, c, inst, g_row, "own")
                elif (
                    r_row is not None
                    and r_row.get("role") == "subject"
                    and r_row.get("knows")
                    and not g_row.get("knows")
                ):
                    _tell_row(conn, inst, c, g_row,
                              r_row.get("channel") or "talk", day, st)
            elif g_row is not None:
                g_row.setdefault("regent_for", ruler)
        else:
            # Regency ended (came of age or freed from captivity): remove any
            # unanswered regent guardian row and restore the ruler's own say if
            # aged >= ACT_AGE, while keeping any answer the regent already gave.
            reg_answered_yes = False
            kept = []
            for p in c["parties"]:
                if (
                    p.get("side") == side
                    and p.get("role") == "guardian"
                    and _is_regent_row_for(conn, c, p, ruler, for_cid, day)
                ):
                    if p.get("answered") and p.get("answer") in OK_ANSWERS:
                        reg_answered_yes = True
                    if not p.get("answered"):
                        # a parent - or, for an orphan, the liege / kin the party
                        # builders chose (a row no regent stamp marks) - still
                        # answers for one who answers by guardian (batch-1129b)
                        if (
                            _answers_by_guardian(conn, p.get("for") or "", day, _kind(c))
                            and (p["cid"] in set(_parents(conn, p.get("for") or ""))
                                 or not (p.get("regent_for") or p.get("regent_cp")))
                        ):
                            p.pop("regent_for", None)
                            p.pop("regent_cp", None)
                            kept.append(p)
                        continue
                kept.append(p)
            c["parties"] = kept
            if r_row is not None and not under_act:
                r_row["minor"] = False
                if r_row.get("answer") == "minor":
                    if reg_answered_yes:
                        r_row.update(answered=True, answer="yes",
                                     reached=True, reply_day=day)
                    else:
                        r_row.update(answered=False, answer="",
                                     reached=False, reply_day=0)
    # Also check any non-ruler subject row (e.g. a ruler who is a subject in
    # another house's contract)
    for r_row in list(c["parties"]):
        if r_row.get("role") != "subject":
            continue
        scid = r_row["cid"]
        if scid in (c.get("proposer"), c.get("counterparty")):
            continue
        under_act = _answers_by_guardian(conn, scid, day, _kind(c, inst))
        reg = _regent_guardian(conn, scid)
        side = r_row["side"]
        if reg:
            r_row["minor"] = bool(under_act)
            g_row = next(
                (p for p in c["parties"]
                 if p.get("cid") == reg and p.get("side") == side
                 and p.get("role") == "guardian"),
                None,
            )
            if g_row is None and not any(p.get("cid") == reg for p in c["parties"]):
                g_row = {
                    "cid": reg, "role": "guardian", "side": side,
                    "for": scid, "regent_for": scid,
                    "minor": False, "knows": False, "channel": "",
                    "told_day": 0, "stance": "", "why": "",
                    "answered": False, "answer": "", "reply_day": 0,
                    "reached": False, "appeal": "", "appeal_to": "",
                    "appeal_answer": "", "in_flight": "",
                }
                c["parties"].append(g_row)
                if r_row.get("knows"):
                    _tell_row(conn, inst, c, g_row,
                              r_row.get("channel") or "talk", day, st)
        else:
            reg_answered_yes = False
            kept = []
            for p in c["parties"]:
                if (
                    p.get("side") == side
                    and p.get("role") == "guardian"
                    and _is_regent_row_for(conn, c, p, scid, scid, day)
                ):
                    if p.get("answered") and p.get("answer") in OK_ANSWERS:
                        reg_answered_yes = True
                    if not p.get("answered"):
                        if (
                            under_act
                            and p["cid"] in set(_parents(conn, scid))
                        ):
                            p.pop("regent_for", None)
                            kept.append(p)
                        continue
                kept.append(p)
            c["parties"] = kept
            if not under_act:
                r_row["minor"] = False
                if r_row.get("answer") == "minor":
                    if reg_answered_yes:
                        r_row.update(answered=True, answer="yes",
                                     reached=True, reply_day=day)
                    else:
                        r_row.update(answered=False, answer="",
                                     reached=False, reply_day=0)


def _try_bind(conn, inst, c, day, st=None):
    """Seal when every answer that must be in is in and has reached the
    proposer; a refusal that has reached him ends it; a death voids it.
    -> True when sealed."""
    if c.get("state") != OPEN:
        return False
    day = int(day)
    if _void_on_death(conn, inst, c, day, st):
        return False
    _reconcile_regency(conn, inst, c, day, st)
    for r in c["parties"]:
        if r.get("reply_day") and not r.get("reached") and r["reply_day"] <= day:
            r["reached"] = True
    cp = party(c, c["counterparty"])
    if cp and cp.get("answered") and cp.get("answer") == "no":
        if cp.get("reached"):
            _close(c, "refused", day, cp.get("why_no") or "refused")
        return False
    pid = dp.player_id(conn)
    for r in c["parties"]:
        if r["role"] in ("subject", "guardian") and not r.get("answered") \
                and (r.get("knows") or r.get("in_flight")) \
                and not _alive(conn, r["cid"]):
            # the dead hold nothing open (their appeal left the docket with
            # them; word riding to them finds no one); a dead soul OF the
            # match voided it above (_void_on_death)
            r.update(appeal="", answered=True, answer="dead", reached=True,
                     in_flight="")
        if r.get("appeal") == "open":
            return False
        if _row_by_guardian(conn, c, inst, r, day):
            r["minor"] = True
        is_min = bool(r.get("minor") or _regent_guardian(conn, r["cid"]))
        if is_min and r["role"] == "counterparty":
            g_rows = [g for g in c["parties"]
                      if g["side"] == "theirs" and g["role"] == "guardian"]
            if g_rows and all(g.get("answered") and g.get("answer") in OK_ANSWERS
                              and g.get("reached") for g in g_rows):
                if not r.get("answered") or r.get("answer") == "minor":
                    r.update(answered=True, answer="yes", reached=True,
                             reply_day=int(day))
                continue
        if is_min and r["role"] == "subject":
            if r["cid"] == pid:
                g_rows = [g for g in c["parties"]
                          if g["side"] == r["side"] and g["role"] == "guardian"
                          and (g.get("for") == r["cid"] or not g.get("for"))]
                if not g_rows or not all(
                    g.get("answered") and g.get("answer") in OK_ANSWERS
                    and g.get("reached") for g in g_rows
                ):
                    return False
            continue
        # THE LORD'S OWN ROW is always waited on (unless a minor or under
        # regency): a match made for him never binds before he has answered it
        # (told or not - the due day lapses it)
        if not (_awaited(r) or (r["cid"] == pid and not is_min)) \
                or r.get("answer") == "dead":
            continue
        if not (r.get("answered") and r.get("answer") in OK_ANSWERS
                and r.get("reached")):
            return False
    return _seal(conn, inst, c, day, st)


def _still_sealed(conn, c, inst=None):
    """Does a SEALED contract's arrangement still stand in the world?
      * betrothal / proposal: rm.betrothed_of(conn, ours) == theirs
      * concubinage: CONCUBINE_OF edge (rm.patron_of(conn, theirs) == patron)
      * fosterage / service: c.get('state') == SEALED"""
    if not isinstance(c, dict) or c.get("state") != SEALED:
        return False
    kind = _kind(c, inst)
    pl = (inst or {}).get("payload") or {}
    ours = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
    theirs = c.get("theirs") or pl.get("theirs") or ""
    if kind in ("betrothal", "proposal"):
        from db import religion_mechanics as rm
        return bool(ours and theirs and rm.betrothed_of(conn, ours) == theirs)
    if kind == "concubinage":
        from db import religion_mechanics as rm
        patron = ours or c.get("proposer") or ""
        return bool(patron and theirs and rm.patron_of(conn, theirs) == patron)
    return c.get("state") == SEALED


def _move_to_household(conn, lord_cid, cid):
    """Move `cid`'s home_id, LOCATED_IN, and SLEEPS_AT to `lord_cid`'s keep."""
    if not lord_cid or not cid:
        return ""
    from db import knights
    top_tid = None
    try:
        from db import lieges
        top_tid = lieges.top_title(conn, lord_cid)
    except Exception:
        pass
    fort = (knights.seat_fort_of(conn, top_tid, holder_cid=lord_cid) if top_tid else None) or _fort(conn, lord_cid) or knights.seat_fort_of(conn, lord_cid)
    keep = (knights.keep_of_fort(conn, fort) if fort else None) or fort or ""
    if not keep:
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.home_id, '')", {"c": lord_cid})
        keep = row[0] if row and row[0] else ""
    if not keep:
        return ""
    try:
        # A knight changing households leaves his old roster properly; anyone
        # else returns early here (never force was_knight: it would strip the
        # 'Household' role from a ward or servant who is JOINING one).
        knights.on_leave(conn, cid, new_home=keep, strip_roles=True)
    except Exception:
        pass
    conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $h",
                 {"c": cid, "h": keep})
    conn.execute("MATCH (c:Character {id: $c})-[r:LOCATED_IN]->(:LocationNode) "
                 "DELETE r", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": keep})
    room = knights.assign_bed_for(conn, cid, keep)
    try:
        from db import dungeon
        live = dungeon._live_locations()
        if live is not None:
            live[cid] = room or keep
    except Exception:
        pass
    return keep


def _take_into_service_fallback(conn, master_cid, target_cid, role, day):
    """Fallback when household_roles.take_into_service is not yet loaded."""
    from db import household_generator as hg
    hg._ensure_serves_column(conn)
    keep = _move_to_household(conn, master_cid, target_cid)
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles",
               {"c": target_cid})
    roles = [x for x in ((row[0] if row else None) or [])
             if x not in ("Lady-in-waiting", "Keeper of the linen", "Squire",
                          "Companion", "Page", "Handmaid")]
    if role and role not in roles:
        roles.append(role)
    conn.execute("MATCH (c:Character {id: $c}) "
                 "SET c.serves_cid = $m, c.roles = $r",
                 {"c": target_cid, "m": master_cid, "r": roles})
    return {"ok": True, "role": role, "serves_cid": master_cid, "keep_id": keep}


def _check_concubinage_seal(conn, patron, woman, day):
    """Re-verify concubinage eligibility (including Guard 5: a landed ruler can
    never be taken as a concubine) at seal time. -> (ok, reason)."""
    from db import dungeon, kin, lieges, religion_mechanics as rm
    if not patron or not woman or patron == woman:
        return False, "name two souls"
    if not _alive(conn, patron) or not _alive(conn, woman):
        return False, "a death has ended it"
    if dungeon.edge_of(conn, patron) is not None or dungeon.edge_of(conn, woman) is not None:
        return False, "Held in captivity."
    # Guard 5: a landed ruler may never be taken as a concubine
    if lieges.is_ruler(conn, woman):
        return False, "A ruler in her own right will not be taken as a concubine."
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender, c.roles",
               {"c": woman})
    if not row or (row[0] or "") != "Female":
        return False, "Only a woman may be taken as a concubine."
    prow = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.gender",
                {"c": patron})
    if not prow or (prow[0] or "") != "Male":
        return False, "Only a man may take a concubine."
    from db import ages as _ages_cc
    age_w = _age(conn, woman, day)
    if age_w is None or _ages_cc.is_romance_minor(age_w):
        return False, "She is not yet of age."
    age_p = _age(conn, patron, day)
    if age_p is None or _ages_cc.is_romance_minor(age_p):
        return False, "He is not yet of age."
    if rm.spouses_of(conn, woman):
        return False, "She is already wed."
    if rm.betrothed_of(conn, woman):
        return False, "She is already promised to another."
    if rm.patron_of(conn, woman):
        return False, "She is already taken as a concubine."
    if woman in kin.close_kin(conn, patron):
        return False, "She is of too close blood."
    cap = rm.marriage_capacity(conn, patron)
    if int(cap.get("concubines_max") or 0) <= 0:
        return False, "The patron's faith does not permit concubines."
    if int(cap.get("concubines") or 0) >= int(cap.get("concubines_max") or 0):
        return False, "The patron already keeps as many concubines as the faith allows."
    return True, ""


def _carry_post_effects(conn, inst, pre):
    """'Offer a post': the post's own door (a staged handoff, an envoy posted)
    wrote diplomacy_state itself, but this seal runs inside an arrive hook whose
    caller holds a STALE copy it will save over that write. The records the door
    changed ride on the instrument (which IS in the caller's copy) and
    diplomacy._arrive merges them in. (offer_post_probe)"""
    try:
        fresh = dp.load_state(conn)
        side = {}
        for key in ("post_handoffs", "envoys", "herald"):
            before = (pre or {}).get(key) or {}
            ch = {i_: r_ for i_, r_ in (fresh.get(key) or {}).items() if before.get(i_) != r_}
            if ch:
                side[key] = ch
        new_inst = {i_: r_ for i_, r_ in (fresh.get("instruments") or {}).items()
                    if i_ not in ((pre or {}).get("instruments") or {}) and i_ != inst.get("id")}
        if new_inst:
            side["instruments"] = new_inst
        if side:
            inst["_side"] = side
    except Exception as exc:
        print(f"[contracts] post effects not carried: {exc}")


def _seal(conn, inst, c, day, st=None):
    """BINDING by contract kind:
      * betrothal   — matches.check + matches._seal_promise (BETROTHED_TO + 'betrothal' deed)
      * proposal    — rm.can_betroth + matches._seal_promise
      * concubinage — Guard 5 & eligibility check + rm.take_concubine +
                      dungeon.bring_into_household + 'concubine_taken' deed
      * fosterage   — move child's home_id / LOCATED_IN / SLEEPS_AT to foster
                      house + 'fosterage' deed (actor = ward)
      * service     — household_roles.take_into_service + 'squire_service' deed
                      when role == 'Squire'"""
    from db import life_deeds, matches, religion_mechanics as rm
    kind = _kind(c, inst)
    pl = (inst or {}).get("payload") or {}
    ours = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
    theirs = c.get("theirs") or pl.get("theirs") or ""
    present = _present(conn, c, inst)
    stances = {}
    for r in c["parties"]:
        if r["role"] in ("subject", "guardian") and r.get("knows") and r.get("stance"):
            stances[r["cid"]] = (_deed_stance(r), r.get("why") or "")
    withhold = _untold(c)

    if kind == "concubinage":
        patron = ours or c.get("proposer") or ""
        woman = theirs
        ok, why = _check_concubinage_seal(conn, patron, woman, day)
        if not ok:
            _close(c, "void", day, why)
            return False
        d_date = datetime.date.fromordinal(int(day))
        if not rm.take_concubine(conn, patron, woman, d_date):
            _close(c, "void", day, "could not take as concubine")
            return False
        try:
            from db import dungeon
            if hasattr(dungeon, "bring_into_household"):
                dungeon.bring_into_household(conn, patron, woman, int(day))
            else:
                _move_to_household(conn, patron, woman)
        except Exception as exc:
            print(f"[contracts] concubinage bring_into_household fallback: {exc}")
            _move_to_household(conn, patron, woman)
        knowers = [x for x in (patron, woman, c.get("counterparty"))
                   if x and x not in withhold]
        did = life_deeds.mint(
            conn, "concubine_taken", patron,
            minute=int(day) * 1440 + 720,
            deed_id=f"deed_concubine_{woman}_{int(day)}",
            roles={woman: "concubine"},
            parties=[x for x in (patron, c.get("counterparty")) if x],
            knowers=knowers,
            allow_player=tuple(x for x in (patron, woman) if x),
            preset=stances)
        c["state"] = SEALED
        c["ended_day"] = int(day)
        c["deed_id"] = did or ""
        return True

    if kind == "fosterage":
        det = c.get("detail") or c.get("terms") or pl
        ward = det.get("child_cid") or det.get("child_id") or det.get("ward") or ""
        if not ward:
            age_o = _age(conn, ours, day) if ours else None
            if age_o is not None and 7 <= age_o < 16 and ours != c.get("proposer"):
                ward = ours
            else:
                ward = theirs or ours
        direction = det.get("direction") or ""
        if direction in ("send", "send_child") or (ward == ours and c.get("counterparty") != c.get("proposer")):
            foster_parent = det.get("foster_parent") or c.get("counterparty") or ""
        else:
            foster_parent = det.get("foster_parent") or c.get("proposer") or ""
        if not ward or not foster_parent or ward == foster_parent \
                or not _alive(conn, ward) or not _alive(conn, foster_parent):
            _close(c, "void", day, "the fosterage can no longer stand")
            return False
        from db import dungeon as _dg_f
        if _dg_f.edge_of(conn, ward) is not None or _dg_f.edge_of(conn, foster_parent) is not None:
            _close(c, "void", day, "held in captivity")
            return False
        age_w = _age(conn, ward, day)
        if age_w is not None and (age_w < 7 or age_w >= 16):
            _close(c, "void", day, "the child is no longer of fostering age")
            return False
        _move_to_household(conn, foster_parent, ward)
        knowers = [x for x in (ward, foster_parent, c.get("proposer"), c.get("counterparty"))
                   if x and x not in withhold]
        did = life_deeds.mint(
            conn, "fosterage", ward,
            minute=int(day) * 1440 + 720,
            deed_id=f"deed_fosterage_{ward}_{int(day)}",
            roles={foster_parent: "foster_parent"},
            parties=[x for x in (ward, foster_parent, c.get("proposer"), c.get("counterparty")) if x],
            knowers=knowers,
            allow_player=tuple(x for x in (foster_parent, ward, c.get("proposer"), c.get("counterparty")) if x),
            preset=stances)
        c["state"] = SEALED
        c["ended_day"] = int(day)
        c["deed_id"] = did or ""
        return True

    if kind == "service":
        det = c.get("detail") or c.get("terms") or pl
        role = det.get("role") or pl.get("role") or "Page"
        explicit_master = det.get("serves_cid") or ""
        master = explicit_master or c.get("proposer") or ours
        target = theirs or c.get("counterparty") or ""
        if not master or not target or master == target \
                or not _alive(conn, master) or not _alive(conn, target):
            _close(c, "void", day, "the service can no longer stand")
            return False
        from db import dungeon as _dg_s, lieges as _lg_s
        if (
            _dg_s.edge_of(conn, master) is not None
            or _dg_s.edge_of(conn, target) is not None
            or _lg_s.is_ruler(conn, target)
        ):
            _close(c, "void", day, "the service can no longer stand")
            return False
        res = None
        try:
            from db import household_roles as hr
            if det.get("post") and hasattr(hr, "appoint_post"):
                # 'Offer a post' (C6b Part 7): the ONE dispatcher seats him through the post's own door
                _pre_dp = dp.load_state(conn)
                res = hr.appoint_post(conn, c["proposer"], target,
                                      det.get("post_detail") or {"post_key": det["post"]}, int(day))
                if isinstance(res, dict) and res.get("ok") and res.get("deferred_to_council"):
                    c["handoff_id"] = res.get("handoff_id") or ""
                if isinstance(res, dict) and res.get("ok"):
                    _carry_post_effects(conn, inst, _pre_dp)
            elif hasattr(hr, "take_into_service"):
                res = hr.take_into_service(conn, c["proposer"], target, role, int(day))
                if explicit_master and explicit_master != c["proposer"]:
                    conn.execute("MATCH (c:Character {id: $c}) SET c.serves_cid = $m",
                                 {"c": target, "m": explicit_master})
            else:
                res = _take_into_service_fallback(conn, master, target, role, int(day))
        except Exception as exc:
            print(f"[contracts] service take_into_service fallback: {exc}")
            if det.get("post"):
                _close(c, "void", day, "the post could not be filled")
                return False
            res = _take_into_service_fallback(conn, master, target, role, int(day))
        if isinstance(res, dict) and res.get("ok") is False:
            _close(c, "void", day, res.get("reason") or "service could not be entered")
            return False
        srv_master = explicit_master or (res.get("serves_cid") if isinstance(res, dict) else "") or master
        did = (res.get("deed_id") if isinstance(res, dict) else "") or ""
        if role == "Squire" and not did:
            knowers = [x for x in (target, srv_master, c.get("proposer"), c.get("counterparty"))
                       if x and x not in withhold]
            did = life_deeds.mint(
                conn, "squire_service", target,
                minute=int(day) * 1440 + 720,
                deed_id=f"deed_squire_{target}_{int(day)}",
                roles={srv_master: "knight"},
                parties=[x for x in (target, srv_master, c.get("proposer")) if x],
                knowers=knowers,
                allow_player=tuple(x for x in (srv_master, target, c.get("proposer")) if x),
                preset=stances) or ""
        c["state"] = SEALED
        c["ended_day"] = int(day)
        c["deed_id"] = did
        return True

    if kind == "conversion":
        # CONVERSION V3: the asked soul takes the asker's faith (religion_mechanics.convert_soul - the graph
        # door, no clergy_near gate). It stands only while the world still matches the ask: both alive, the
        # asked soul not in a cell, the asker still professing (openly) the very faith he asked.
        det = c.get("detail") or c.get("terms") or pl
        asker, target = c.get("proposer") or "", c.get("counterparty") or ""
        faith = det.get("faith") or ""
        if not asker or not target or asker == target or not faith \
                or not _alive(conn, asker) or not _alive(conn, target):
            _close(c, "void", day, "the asking can no longer stand")
            return False
        from db import dungeon as _dg_v, religion as _rel_v, religion_catalog as _cat_v
        if _dg_v.edge_of(conn, target) is not None:
            _close(c, "void", day, "held in captivity")
            return False
        asker_now = _rel_v.religion_of(conn, asker)[0]
        if not asker_now or _cat_v.resolve_id(asker_now) != _cat_v.resolve_id(faith) \
                or _rel_v.secret_religion_of(conn, asker):
            _close(c, "void", day, "their faith is no longer the one asked")
            return False
        res = rm.convert_soul(conn, target, faith, day=datetime.date.fromordinal(int(day)),
                              asker=asker, via="ask")
        if not res.get("ok"):
            _close(c, "void", day, res.get("reason") or "the faith could not be taken")
            return False
        c["state"] = SEALED
        c["ended_day"] = int(day)
        c["deed_id"] = res.get("deed") or ""
        return True

    if kind in ("take_vows", "amends"):
        from db import religious_vows as rv
        det = c.get("detail") or c.get("terms") or pl
        res = (rv.propose_vows(conn, c.get("proposer") or "", c.get("counterparty") or "", house_id=det.get("house_id") or "", via=det.get("via") or "parley", llm_verdict="accept", day=int(day))
               if kind == "take_vows" else rv.seal_amends(conn, c.get("proposer") or "", c.get("counterparty") or "", det, int(day)))
        if not res.get("ok"): _close(c, "void", day, res.get("reason") or f"{kind} could not be sealed"); return False
        c["state"], c["ended_day"], c["deed_id"] = SEALED, int(day), (res.get("event_id") or res.get("deed_id") or "")
        return True

    if kind == "proposal":
        if not ours or not theirs or ours == theirs:
            _close(c, "void", day, "name two souls")
            return False
        ok, why, wed = rm.can_betroth(conn, ours, theirs)
        if not ok:
            _close(c, "void", day, why)
            return False
        if inst is None:
            inst = {"from_cid": c["proposer"], "to_cid": c["counterparty"],
                    "payload": {"ours": ours, "theirs": theirs}}
        else:
            inst.setdefault("payload", {})
            inst["payload"].setdefault("ours", ours)
            inst["payload"].setdefault("theirs", theirs)
        out = {}
        if not matches._seal_promise(conn, inst, wed, day, present=present,
                                     stances=stances, deed_out=out,
                                     withhold=withhold):
            _close(c, "void", day, "the promise could not be written")
            return False
        c["state"] = SEALED
        c["ended_day"] = int(day)
        c["deed_id"] = out.get("deed_id") or ""
        return True

    # Default: betrothal
    w = matches._world(conn, day)
    ok, why = matches.check(conn, w, inst["from_cid"], inst["to_cid"],
                            ours, theirs)
    if not ok:
        _close(c, "void", day, why)
        return False
    _ok, _why, wed = rm.can_betroth(conn, ours, theirs)
    out = {}
    if not matches._seal_promise(conn, inst, wed, day, present=present,
                                 stances=stances, deed_out=out,
                                 withhold=withhold):
        _close(c, "void", day, "the promise could not be written")
        return False
    c["state"] = SEALED
    c["ended_day"] = int(day)
    c["deed_id"] = out.get("deed_id") or ""
    return True


# ---------------------------------------------------- the match instrument's side

def on_arrive(conn, inst, c, outcome, why, day):
    """The proposal reaches an NPC counterparty (matches._arrive_offer, inside
    the courier spine's own state). His verdict is the acceptance formula - or,
    ENRICHED, his own: the mind lane's 'proposal' (accept / refuse) is queued,
    the row waits unanswered (-> "asked"; matches leaves the instrument
    'arrived' and sends no reply yet) and `lane_proposal` strikes the verdict
    the day it comes, the formula standing for a stale entry. Saying yes, he
    tells his own side under his roof, and their appeals come to him now; a
    relenting is his refusal. The reply rides home: the match binds when it
    REACHES the proposer (face to face: now). -> (outcome, why)."""
    day = int(day)
    if _void_on_death(conn, inst, c, day):
        # a dead ruler answers nothing; a dead soul of the match is no match
        return "void", "a death has ended it"
    cp = party(c, c["counterparty"])
    if cp is None:
        return "void", "no counterparty on contract"
    cp.update(knows=True, channel="own", told_day=day)
    if outcome == "accepted" and _kind(c, inst) == "betrothal" and (ex_p := excomm_penalty(conn, c.get("counterparty"), c.get("proposer"))):
        if _score(conn, c["counterparty"], c["proposer"], "OPINION_OF") * 0.35 + _score(conn, c["counterparty"], c["proposer"], "ESTEEM_OF") * 0.15 + ex_p < EXCOMM_BETROTHAL_FLOOR:
            outcome, why = "refused", "excommunicated"
    if (inst.get("payload") or {}).get("via") == "present":
        c["face_day"] = day         # the two rulers stand face to face today
    # CONVERSION V3: the asked soul decides in his OWN turn (the mind lane's 'conversion_proposal':
    # accept / refuse, no referee). A thin soul, the player and no model keep the rules answer
    # (conversion.rules_answer, struck at _arrive_contract_inst).
    if outcome in ("accepted", "refused") and inst.get("id") and _kind(c, inst) == "conversion" \
            and _ask_mind(conn, c["counterparty"], "conversion_proposal",
                          {"iid": inst["id"], "contract_kind": "conversion"}):
        cp.update(answered=False, answer="",
                  mind={"kind": "conversion_proposal", "day": day, "rules": outcome,
                        "why": why or ""})
        return "asked", ""
    # 'Offer a post' (C6b Part 7): the asked soul himself (the counterparty is the subject of
    # the offer) decides on the mind lane - accept / refuse, no referee; a thin soul, the
    # player and a soul asked through his ruler or guardian keep the formula's answer.
    if outcome in ("accepted", "refused") and inst.get("id") \
            and _kind(c, inst) == "service" and cp.get("role") == "subject" \
            and c["counterparty"] == c.get("theirs") and _ask_mind(
                conn, c["counterparty"], "service_proposal",
                {"iid": inst["id"], "contract_kind": "service"}):
        cp.update(answered=False, answer="",
                  mind={"kind": "service_proposal", "day": day, "rules": outcome,
                        "why": why or ""})
        return "asked", ""
    if outcome in ("accepted", "refused") and inst.get("id") and _ask_mind(
            conn, c["counterparty"], "proposal",
                          {"iid": inst["id"], "contract_kind": _kind(c, inst)}):
        cp.update(answered=False, answer="",
                  mind={"kind": "proposal", "day": day, "rules": outcome,
                        "why": why or ""})
        return "asked", ""
    return _answer_arrival(conn, inst, c, cp, outcome, why, day, day)


def _send_arrival_reply(conn, inst, c, outcome, why):
    """Send the arrival reply word (to the player proposer) or narration
    refusal letter (to an NPC proposer) when a contract instrument is
    answered on arrival."""
    if outcome not in ("accepted", "refused", "void"):
        return
    pid = dp.player_id(conn)
    pl = (inst or {}).get("payload") or {}
    via = pl.get("via") or ("present" if (inst or {}).get("in_person") else "letter")
    if via == "present":
        return
    from_cid = (inst or {}).get("from_cid") or c.get("proposer") or ""
    to_cid = (inst or {}).get("to_cid") or c.get("counterparty") or ""
    if not from_cid or not to_cid:
        return
    noun = _noun(c, inst)
    if from_cid == pid:
        who = _label(conn, pid, to_cid)
        if outcome == "accepted":
            fact = f"{who} has accepted the {noun}."
        elif outcome == "void":
            fact = f"The {noun} can no longer stand ({why or 'void'})."
        else:
            fact = f"{who} has refused the {noun}{f' ({why})' if why else ''}."
        _word(
            conn,
            to_cid or pid,
            [x for x in (to_cid, c.get("ours") or pid, c.get("theirs") or "") if x],
            f"{_kind(c, inst)}_reply",
            [fact],
        )
    elif outcome in ("refused", "void"):
        reg = _regent_guardian(conn, to_cid)
        sender = reg or to_cid
        who = _label(conn, from_cid, sender)
        if outcome == "void":
            body = f"The {noun} can no longer stand ({why or 'void'})."
        else:
            body = f"{who} has refused the {noun}{f' ({why})' if why else ''}."
        _letter(conn, sender, from_cid, "", body)


def _note_regent(conn, inst, c, reg, outcome):
    """A child lord's regent answered an arrangement for his house: keep the line for the
    digest the child is sent (regency_rule), as data. Never raises."""
    try:
        from db import regency_rule
        if reg and (inst or {}).get("to_cid") == dp.player_id(conn):
            if outcome in ("accepted", "refused") and (inst or {}).get("id"):
                regency_rule.ruler_mind.reconcile(
                    "match_offer", inst["id"], "accept" if outcome == "accepted" else "refuse")
            regency_rule.note_contract(
                conn, reg, inst, _noun(c, inst),
                _label(conn, dp.player_id(conn), (inst or {}).get("from_cid")), outcome)
            inst["regent_decided"] = reg
    except Exception as exc:
        print(f"[contracts] regent's line not kept: {exc}")


def _regent_answer_arrival(conn, inst, c, day, st=None):
    """Evaluate an arrived contract for a counterparty under regency as a
    guardian would (`matches.verdict` for betrothals plus the regent's
    `_guardian_view`), strike `_answer_arrival`, mark the instrument answered,
    and send the refusal letter back to an NPC proposer."""
    day = int(day)
    _reconcile_regency(conn, inst, c, day, st)
    cp = party(c, c["counterparty"])
    if cp is None or cp.get("answered"):
        return None, ""
    reg = _regent_guardian(conn, c.get("counterparty"))
    g_cp = next(
        (g for g in c["parties"]
         if g["side"] == "theirs" and g["role"] == "guardian"
         and (not reg or g["cid"] == reg)),
        None,
    ) or next(
        (g for g in c["parties"]
         if g["side"] == "theirs" and g["role"] == "guardian"),
        None,
    )
    pl = (inst or {}).get("payload") or {}
    via = pl.get("via") or ("present" if (inst or {}).get("in_person") else "letter")
    ch = "talk" if via == "present" else "letter"
    kind = _kind(c, inst)
    outcome, why = "accepted", ""
    if kind == "betrothal":
        from db import matches
        w = matches._world(conn, day)
        outcome, why, _wed = matches.verdict(conn, w, inst, day, decider=reg or (g_cp or {}).get("cid") or None)
        if outcome == "held":
            return None, ""             # the regent's model is being asked off the tick: tomorrow
    if outcome != "void" and g_cp is not None:
        st_v, why_v = _guardian_view(conn, c, inst, g_cp, ch)
        g_cp["stance"], g_cp["why"] = st_v, why_v
        if st_v == "unwilling":
            outcome, why = "refused", why_v or "refused"
    elif outcome != "void" and cp is not None:
        if cp.get("role") == "subject":
            st_v, why_v = _subject_view(conn, c, inst, cp, ch)
        else:
            st_v, why_v = _guardian_view(conn, c, inst, cp, ch)
        if cp.get("role") in ("subject", "guardian"):
            cp["stance"], cp["why"] = st_v, why_v
        if st_v == "unwilling":
            outcome, why = "refused", why_v or "refused"
    if outcome == "void":
        _close(c, "void", day, why)
    else:
        arrived = int((inst or {}).get("arrived_day") or day)
        outcome, why = _answer_arrival(
            conn, inst, c, cp, outcome, why, arrived, day, st)
    if inst is not None:
        inst["state"] = "answered"
        inst["answer"] = outcome
        inst["answered_day"] = day
        iid = inst.get("id")
        if st is not None and iid in st.get("pending", []):
            st["pending"].remove(iid)
        _send_arrival_reply(conn, inst, c, outcome, why)
        _note_regent(conn, inst, c, reg, outcome)
    return outcome, why


def _answer_arrival(conn, inst, c, cp, outcome, why, arrived, day, st=None):
    """The counterparty's verdict, struck (on arrival by the formula, or later
    by the mind lane): yes tells his own side, a relenting is his refusal;
    the reply rides home and the match may bind when it reaches the proposer.
    `arrived`: the day it reached him; `day`: today. -> (outcome, why)."""
    if outcome == "accepted":
        _consult_side(conn, inst, c, "theirs", day, st)
        if c["state"] != OPEN or cp.get("answer") == "no":
            outcome, why = "refused", "an appeal was granted"
    if outcome != "accepted":
        cp["why_no"] = why or outcome
    via = (inst.get("payload") or {}).get("via")
    same_roof = (_kind(c, inst) != "betrothal"
                 and _road(conn, inst.get("to_cid"), inst.get("from_cid")) == 0)
    # a conversion is the asked soul's own act, done the day he says yes (the word of it rides home after)
    back = 0 if (via == "present" and int(day) == int(arrived)) or same_roof \
        or _kind(c, inst) in ("conversion", "take_vows", "amends") else dp.courier_days(
        conn, dp.where_is(conn, inst["to_cid"]),
        dp.where_is(conn, inst["from_cid"]))
    cp.update(answered=True, answer="yes" if outcome == "accepted" else "no",
              reply_day=int(day) + int(back), reached=int(back) == 0)
    _remember_answer(conn, inst, c, outcome)
    if c["state"] == OPEN:
        _try_bind(conn, inst, c, day, st)
    return outcome, why


def _remember_answer(conn, inst, c, outcome):
    """The ruler (or guardian) who answered an arrangement remembers what he decided
    (ruler_mind, user 11-05; only when it touches the lord's realm or a soul the lord knows).
    A child lord's regent is remembered by _note_regent instead. Never raises."""
    try:
        from db import ruler_mind
        to_cid = (inst or {}).get("to_cid") or ""
        if outcome not in ("accepted", "refused") or not to_cid \
                or to_cid == dp.player_id(conn):
            return
        pl = (inst or {}).get("payload") or {}
        sender = (inst or {}).get("from_cid") or ""
        if (inst or {}).get("id"):
            ruler_mind.reconcile("match_offer", inst["id"],
                                 "accept" if outcome == "accepted" else "refuse")
        souls = [x for x in (pl.get("ours"), pl.get("theirs")) if x]
        ruler_mind.note(
            conn, to_cid, "match_offer",
            f"{ruler_mind._name(conn, to_cid)} {outcome} the {_noun(c, inst)} proposed by "
            f"{ruler_mind._name(conn, sender)}"
            + (f" for {' and '.join(ruler_mind._name(conn, x) for x in souls)}" if souls else ""),
            others=[sender] + souls, ref=(inst or {}).get("id") or "")
    except Exception as exc:
        print(f"[contracts] answer not remembered: {exc}")


def on_player_answer(conn, inst, c, choice, day):
    """The lord answers a proposal made TO him (matches._answer_offer, inside
    diplomacy.answer's own state). His yes binds when it reaches the
    proposer and every answer is in. -> lines (fixed narration)."""
    from db import matches
    day = int(day)
    pid = dp.player_id(conn)
    ref = _regency_refusal(conn, pid)
    if ref:
        return [{"line": ref}]
    kind = _kind(c, inst)
    noun = _noun(c, inst)
    cp = party(c, pid)
    if cp is None:
        return [{"line": f"The {noun} can no longer stand."}]
    _reconcile_regency(conn, inst, c, day)      # (a birthday since: his own say back)
    if cp.get("minor"):
        return [{"line": "Your guardian answers this for you until you come of age."}]
    if _void_on_death(conn, inst, c, day):
        return [{"line": f"The {noun} can no longer stand: a death has ended it."}]
    cp.update(knows=True, channel="own", told_day=day)
    if choice == "refuse":
        cp.update(answered=True, answer="no", reached=True, reply_day=day)
        _close(c, "refused", day, "refused")
        if kind == "conversion":
            return [{"line": "You keep your faith. Your word goes back to them."}]
        return [{"line": f"You refuse the {noun}. The courier carries your word back."}]
    pl = inst.get("payload") or {}
    if kind == "betrothal":
        w = matches._world(conn, day)
        ok, why = matches.check(conn, w, inst["from_cid"], inst["to_cid"],
                                pl.get("ours"), pl.get("theirs"))
        if not ok:
            _close(c, "void", day, why)
            return [{"line": f"The {noun} can no longer stand: {why}."}]
        # the dowry his house is to pay must be in his coffers today, as for one he offers
        # (matches.offer; OPEN_ITEMS L2256). Not closed: he may refuse it, or answer when he can.
        if pl.get("dowry_payer") == pid and int(pl.get("dowry_d") or 0) > 0:
            from db import feasts
            if int(feasts.house_of(conn, pid).get("chest_d") or 0) < int(pl["dowry_d"]):
                # "refused": diplomacy.answer then leaves the instrument arrived and pending
                return [{"refused": True,
                         "line": f"Your coffers cannot meet the dowry of {int(pl['dowry_d'])} "
                                 f"pence this {noun} asks of your house."}]
    if inst.get("in_person"):
        c["face_day"] = day         # answered face to face
    back = 0 if (inst.get("in_person") or kind in ("conversion", "take_vows", "amends")) else dp.courier_days(
        conn, dp.where_is(conn, pid), dp.where_is(conn, inst["from_cid"]))
    cp.update(answered=True, answer="yes", reply_day=day + int(back),
              reached=int(back) == 0)
    if c["state"] == OPEN:
        _try_bind(conn, inst, c, day)
    if c["state"] == SEALED:
        if kind in ("betrothal", "proposal"):
            return [{"line": "The promise is sealed between the two houses."}]
        if kind == "conversion":
            fn = (c.get("detail") or {}).get("faith_name") or "their faith"
            return [{"line": f"You take the {fn}."}]
        return [{"line": f"The {noun} is sealed."}]
    if c["state"] != OPEN:
        return [{"line": f"The {noun} can no longer stand: {c.get('end_why') or 'it is ended'}."}]
    if kind in ("betrothal", "proposal"):
        return [{"line": "Your answer goes to them; the promise is sealed when it "
                         "reaches them and every answer is in."}]
    return [{"line": f"Your answer goes to them; the {noun} is sealed when it "
                     f"reaches them and every answer is in."}]


def consult_proposer(conn, c, day):
    """An NPC proposer's own side, before his proposal is sent (matches.offer):
    he tells those under his roof; a relenting withdraws it before it goes."""
    _consult_side(conn, None, c, "ours", int(day))
    return c["state"] == OPEN


def reach_players(conn, iid, day):
    """matches.offer, once an AI house's proposal exists: the lord, a soul of
    the proposer's side of it (or the guardian of one), is told by that
    ruler - face to face under one roof, else by a letter carrying it (the
    letter needs the instrument's id, so this runs after the sending; the
    answering side reaches him on arrival - on_arrive)."""
    pid = dp.player_id(conn)

    def fn(inst, st):
        c = contract_of(inst)
        if not c or c.get("state") != OPEN:
            return False
        if c.get("counterparty") == pid and _answered_for(conn, c, pid) \
                and inst.get("state") == "arrived":
            cp = party(c, pid)
            if cp and not cp.get("answered"):
                _regent_answer_arrival(conn, inst, c, int(day), st)
                return True
        r = party(c, pid)
        if r is None or r["side"] != "ours" or r["role"] not in ("subject", "guardian"):
            return False
        _reach_player(conn, inst, c, r, int(day))
        return True
    try:
        return bool(dp.edit_instrument(conn, iid, fn))
    except Exception as exc:
        print(f"[contracts] the lord's telling of {iid} skipped: {exc}")
        return False


# ------------------------------------------------------------- the lord's verbs

def _own_side(c, pid):
    if pid == c["proposer"]:
        return "ours"
    if pid == c["counterparty"]:
        return "theirs"
    for r in (c or {}).get("parties") or []:
        if r.get("cid") == pid and r.get("role") == "guardian":
            return r.get("side") or ""
    return ""


def _tellable(conn, c, pid, cid, flight=""):
    """(ok, why): may the lord tell `cid` of this contract? One of his own
    side's souls of the match/arrangement, living, not yet told, and no word
    of it already riding to them (a letter or an envoy in flight - only that
    one may deliver it, `flight`); the contract open or sealed."""
    if not c:
        return False, "There is no such match."
    noun = _noun(c)
    if c.get("state") not in (OPEN, SEALED):
        return False, f"That {noun} is no longer to be made."
    side = _own_side(c, pid)
    r = party(c, cid)
    if not side or r is None or r["side"] != side \
            or r["role"] not in ("subject", "guardian"):
        return False, f"That {noun} is not theirs to be told of by you."
    if r.get("knows"):
        return False, "They know of it already."
    if not _alive(conn, cid):
        return False, "The dead are told nothing."
    if r.get("in_flight") and r["in_flight"] != flight:
        return False, "Word of it is already on its way to them."
    return True, ""


def _st_inst(st, iid):
    return (st.get("instruments") or {}).get(iid)


def _reached_lord(conn, inst):
    """Has a proposal made TO the lord reached him - arrived (in person, or
    its letter in his hand)? dp.inst_known alone counts a proposal still on
    the road as known (no letter yet = a legacy paper)."""
    if not inst or not int(inst.get("arrived_day") or 0):
        return False
    return dp.inst_known(conn, inst)


def mark_in_flight(conn, iid, cid, flight, by=None):
    """Word of the match is on its way to `cid` (post_api: a letter carrying
    it is sealed; send_envoy: an envoy rides): the row is awaited and a
    second telling refused until it lands. -> True when marked."""
    pid = by or dp.player_id(conn)
    if _is_player(conn, pid) and _regency_refusal(conn, pid):
        return False

    def fn(inst, st):
        c = contract_of(inst)
        if not _tellable(conn, c, pid, cid)[0]:
            return False
        party(c, cid)["in_flight"] = str(flight or "")
        return True
    try:
        got = bool(dp.edit_instrument(conn, iid, fn))
    except Exception as exc:
        print(f"[contracts] in-flight mark {iid} {cid} skipped: {exc}")
        return False
    _bump_matters()
    return got


def _clear_flight(conn, iid, cid, flight):
    """The rider carrying word of the match to `cid` never reached them."""
    def fn(inst, st):
        r = party(contract_of(inst), cid) if contract_of(inst) else None
        if r is not None and r.get("in_flight") == flight:
            r["in_flight"] = ""
        return True
    try:
        dp.edit_instrument(conn, iid, fn)
    except Exception as exc:
        print(f"[contracts] flight clear {iid} {cid} skipped: {exc}")


def tell(conn, iid, cid, channel, minute=None, back=None, by=None, flight=""):
    """THE ONE DOOR to telling a party of a contract (talk, letter, envoy).
    `flight`: the letter / envoy that carries it ('letter:<id>' /
    'envoy:<id>') - the one rider a row in flight may be told by.
    -> {ok, reason?, lines, stance, answer}. Never raises."""
    if channel not in CHANNELS:
        return {"ok": False, "reason": "No such way to tell them.", "lines": []}
    day = int((minute if minute is not None else _now(conn)) // 1440)
    pid = by or dp.player_id(conn)
    if _is_player(conn, pid):
        ref = _regency_refusal(conn, pid)
        if ref:
            return {"ok": False, "reason": ref, "lines": []}

    def fn(inst, st):
        c = contract_of(inst)
        ok, why = _tellable(conn, c, pid, cid, flight)
        if not ok:
            return {"ok": False, "reason": why, "lines": []}
        r = party(c, cid)
        _tell_row(conn, inst, c, r, channel, day, st, back)
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        return {"ok": True, "lines": [], "stance": r["stance"],
                "answer": r.get("answer") or "", "state": c["state"]}
    try:
        got = dp.edit_instrument(conn, iid, fn)
    except Exception as exc:
        print(f"[contracts] tell {iid} {cid} failed: {exc}")
        return {"ok": False, "reason": "It could not be done.", "lines": []}
    if got is None:
        return {"ok": False, "reason": "There is no such match.", "lines": []}
    _bump_matters()
    return got


def _bump_matters():
    try:
        from db import matters
        matters.bump_epoch()
    except Exception:
        pass


def _in_presence(conn, pid, cid):
    """Do the lord and `cid` stand in the same place now (the live feet
    positions, else their LOCATED_IN)?"""
    try:
        import tick_engine
        locs = tick_engine._get_locations() or {}
        a, b = locs.get(pid), locs.get(cid)
        if a and b:
            return a == b
    except Exception:
        pass
    from db import life_deeds
    a, b = life_deeds.location_of(conn, pid), life_deeds.location_of(conn, cid)
    return bool(a) and a == b


def tell_in_person(conn, pid, iid, cid, minute=None):
    """The matter chip (or the docket) telling a soul face to face."""
    ref = _regency_refusal(conn, pid)
    if ref:
        return {"ok": False, "reason": ref, "lines": []}
    if not _in_presence(conn, pid, cid):
        return {"ok": False, "reason": "They are not before you.", "lines": []}
    res = tell(conn, iid, cid, "talk", minute, by=pid)
    if res.get("ok"):
        inst = _st_inst(dp.load_state(conn), iid)
        noun = _noun(contract_of(inst), inst)
        res["lines"] = [f"You tell them of the {noun}."]
    return res


# ------------------------------------------------------------------ the envoy

def _errands(st):
    return [i for i in (st.get("instruments") or {}).values()
            if i.get("kind") == ERRAND]


def envoys(conn, pid, st=None):
    """[(cid, office, why_not)] - the lord's chancellor and herald, each with
    the reason he cannot go now ('' when he can)."""
    st = st if st is not None else dp.load_state(conn)
    out = []
    try:
        from db import officer_missions as om
        ch = om.seat_holder(conn, pid, "chancellor")
    except Exception as exc:
        print(f"[contracts] chancellor unread: {exc}")
        ch = ""
    try:
        from db import herald
        he = herald.herald_of(conn, pid) or ""
    except Exception as exc:
        print(f"[contracts] herald unread: {exc}")
        he = ""
    busy = {i.get("from_cid") for i in _errands(st) if i.get("state") == "riding"}
    try:
        from db import herald
        busy |= herald.riding_cids(conn)
    except Exception:
        pass
    abroad = dp.envoy_cids(conn, st)
    for cid, office in ((ch, "chancellor"), (he, "herald")):
        if not cid or any(cid == o[0] for o in out):
            continue
        why = ""
        if not _alive(conn, cid):
            why = "Dead."
        else:
            try:
                from db import dungeon
                if dungeon.edge_of(conn, cid):
                    why = "Held prisoner."
            except Exception:
                pass
        if not why and cid in busy:
            why = "Away on another errand."
        if not why and cid in abroad:
            why = "Abroad as an envoy."
        out.append((cid, office, why))
    return out


def send_envoy(conn, iid, cid, envoy_cid, day=None):
    """The lord sends his chancellor or herald to tell `cid` of the match: an
    abstract errand on the courier spine (like the herald's cry). Under one
    roof he tells them today; else he rides, tells them on arrival, and their
    answer comes back with him. -> {ok, reason?, lines}."""
    pid = dp.player_id(conn)
    ref = _regency_refusal(conn, pid)
    if ref:
        return {"ok": False, "reason": ref, "lines": []}
    day = _today(conn) if day is None else int(day)
    st = dp.load_state(conn)
    inst = _st_inst(st, iid)
    ok, why = _tellable(conn, contract_of(inst), pid, cid)
    if not ok:
        return {"ok": False, "reason": why, "lines": []}
    mine = {e[0]: e for e in envoys(conn, pid, st)}
    if envoy_cid not in mine:
        return {"ok": False, "reason": "Not yours to send.", "lines": []}
    if mine[envoy_cid][2]:
        return {"ok": False, "reason": mine[envoy_cid][2], "lines": []}
    here = _fort(conn, envoy_cid)
    imm = bool(here) and here == _fort(conn, cid)
    ename = _label(conn, pid, envoy_cid)
    pname = _label(conn, pid, cid)
    noun = _noun(contract_of(inst), inst)
    sent = dp.send(conn, ERRAND, envoy_cid, cid,
                   {"iid": iid, "party": cid, "lord": pid, "done": False,
                    "text": f"{ename} is sent to tell {pname} of the {noun}."},
                   day, from_title="Envoy", immediate=imm)
    dp.after_commit(conn, sent.get("letters") or [])
    if imm:
        dp.edit(conn, lambda st2: _errand_tell(conn, st2, _st_inst(st2, sent["id"]), day))
        _bump_matters()
        return {"ok": True, "lines": [f"{ename} tells {pname} of the {noun}."],
                "inst_id": sent["id"], "days": 0}
    # he rides: the row waits on him, and no second telling goes after it
    mark_in_flight(conn, iid, cid, f"envoy:{sent['id']}", by=pid)
    n = int(sent["arrive_day"]) - day
    return {"ok": True, "inst_id": sent["id"], "days": n,
            "lines": [f"{ename} rides to tell {pname} of the {noun}; he should "
                      f"reach them in {n} day{'s' if n != 1 else ''}."]}


def _errand_tell(conn, st, errand, day):
    """An errand that has reached its soul: tell them, if the envoy lives and
    is free; their answer comes back with him (as long again as he rode)."""
    if not errand or errand.get("state") != "arrived":
        return False
    p = errand.get("payload") or {}
    if p.get("done"):
        return False
    p["done"] = True
    errand["state"] = "answered"
    errand["answered_day"] = int(day)
    envoy = errand.get("from_cid") or ""
    held = False
    try:
        from db import dungeon
        held = bool(dungeon.edge_of(conn, envoy))
    except Exception:
        pass
    inst = _st_inst(st, p.get("iid"))
    c = contract_of(inst)
    flight = f"envoy:{errand.get('id') or ''}"
    if not _alive(conn, envoy) or held:
        errand["state"] = "void"
        errand["void_why"] = "envoy_lost"
        # the word he carried is lost with him: the row is waited on no more
        r = party(c, p.get("party") or "") if c else None
        if r is not None and r.get("in_flight") == flight:
            r["in_flight"] = ""
        return False
    ok, _why = _tellable(conn, c, p.get("lord") or "", p.get("party") or "",
                         flight)
    if not ok:
        return False
    back = max(0, int(day) - int(errand.get("sent_day") or day))
    r = party(c, p["party"])
    _tell_row(conn, inst, c, r, "envoy", day, st, back=back)
    if c["state"] == OPEN:
        _try_bind(conn, inst, c, day, st)
    return True


def _arrive_errand(conn, inst, day):
    return []          # the contract step tells them (it holds both instruments)


def _narrate_errand(conn, inst):
    return str((inst.get("payload") or {}).get("text") or "")


dp.register_kind(ERRAND, arrive=_arrive_errand, narrate=_narrate_errand)


def _arrive_contract_inst(conn, inst, day):
    """Arrival handler for non-betrothal contract instruments ('concubinage',
    'fosterage', 'service', 'proposal') sent via diplomacy.send."""
    pid = dp.player_id(conn)
    c = contract_of(inst)
    if inst.get("to_cid") == pid:
        if c is not None:
            _reconcile_regency(conn, inst, c, int(day))
        if c is None or not _answered_for(conn, c, pid):
            return []   # the lord answers his own
        # answered for (a regent, or a ruler under 16 whose guardian answers):
        # the guardian answers on arrival - never left on the lord's chips
    if c is None:
        inst["state"] = "answered"
        inst["answer"] = "accepted"
        inst["answered_day"] = int(day)
        return []
    _reconcile_regency(conn, inst, c, int(day))
    cp = party(c, c["counterparty"])
    reg_cp = _regent_guardian(conn, c["counterparty"])
    if cp is not None and (cp.get("minor") or reg_cp):
        g_cp = next(
            (g for g in c["parties"]
             if g["side"] == "theirs" and g["role"] == "guardian"
             and (not reg_cp or g["cid"] == reg_cp)),
            None,
        ) or next(
            (g for g in c["parties"]
             if g["side"] == "theirs" and g["role"] == "guardian"),
            None,
        )
        if g_cp is not None:
            cp = g_cp
    via = (inst.get("payload") or {}).get("via") or "letter"
    ch = "talk" if via == "present" else "letter"
    outcome, why = "accepted", ""
    if _kind(c, inst) == "conversion":
        # CONVERSION V3: the asked soul's RULES answer (zeal, piety, regard, the faiths' tolerance, a liege or
        # a spouse asking, the land's faith); an enriched soul's own turn replaces it in on_arrive.
        from db import conversion
        outcome, why = conversion.rules_answer(
            conn, c["proposer"], c["counterparty"], int(day),
            (c.get("detail") or c.get("terms") or {}).get("faith"))
    elif _kind(c, inst) in ("take_vows", "amends"):
        from db import religious_vows as rv
        outcome, why = rv.contract_answer(conn, _kind(c, inst), c["proposer"], c["counterparty"], int(day), c.get("detail") or c.get("terms") or {}, via=via)
    elif cp is not None:
        if cp.get("role") == "subject":
            st_v, why_v = _subject_view(conn, c, inst, cp, ch)
        else:
            st_v, why_v = _guardian_view(conn, c, inst, cp, ch)
        if cp.get("role") in ("subject", "guardian"):
            cp["stance"], cp["why"] = st_v, why_v
        if st_v == "unwilling":
            outcome, why = "refused", why_v or "refused"
    outcome, why = on_arrive(conn, inst, c, outcome, why, day)
    if outcome == "asked":
        return []
    inst["state"] = "answered"
    inst["answer"] = outcome
    inst["answered_day"] = int(day)
    _send_arrival_reply(conn, inst, c, outcome, why)
    _note_regent(conn, inst, c, reg_cp, outcome)
    return []


def _contract_inst_answers(inst):
    c = contract_of(inst)
    noun = _noun(c, inst)
    if _kind(c, inst) == "conversion":
        return [{"id": "accept", "label": "Take their faith"},
                {"id": "refuse", "label": "Keep your own faith"}]
    return [{"id": "accept", "label": f"Accept the {noun}"},
            {"id": "refuse", "label": "Refuse it"}]


def _answer_contract_inst(conn, inst, choice, day):
    c = contract_of(inst)
    if c is not None:
        return on_player_answer(conn, inst, c, choice, day)
    return [{"line": "It is answered."}]


def _narrate_contract_inst(conn, inst):
    pl = inst.get("payload") or {}
    c = contract_of(inst) or {}
    kind = _kind(c, inst)
    pid = dp.player_id(conn)
    s = _label(conn, pid, inst.get("from_cid"))
    ours = c.get("ours") or pl.get("ours") or inst.get("from_cid")
    theirs = c.get("theirs") or pl.get("theirs") or inst.get("to_cid")
    if kind == "concubinage":
        return f"{s} offers to take {_label(conn, pid, theirs)} as a concubine."
    if kind == "fosterage":
        det = c.get("detail") or pl.get("detail") or {}
        w = det.get("child_cid") or det.get("child_id") or theirs or ours
        return f"{s} proposes the fosterage of {_label(conn, pid, w)}."
    if kind == "conversion":
        det = c.get("detail") or pl.get("detail") or {}
        return f"{s} asks you to take the {det.get('faith_name') or 'faith'} they keep."
    if kind in ("take_vows", "amends"):
        return f"{s} urges you to take holy vows." if kind == "take_vows" else f"{s} offers amends for a past wrong."
    if kind == "service":
        det = c.get("detail") or pl.get("detail") or {}
        role = det.get("role") or pl.get("role") or "household service"
        return f"{s} offers {_label(conn, pid, theirs)} a place in service ({role})."
    return f"{s} proposes a marriage between {_label(conn, pid, ours)} and {_label(conn, pid, theirs)}."


for _ck in ("concubinage", "fosterage", "service", "proposal", "conversion", "take_vows", "amends"):
    dp.register_kind(_ck, arrive=_arrive_contract_inst,
                     answers=_contract_inst_answers,
                     on_answer=_answer_contract_inst,
                     narrate=_narrate_contract_inst)


# ------------------------------------------------------------------ the letter

def letter_ok(conn, pid, recipient, iid):
    """(ok, why): may the lord's letter to `recipient` carry this contract?"""
    ref = _regency_refusal(conn, pid)
    if ref:
        return False, ref
    inst = _st_inst(dp.load_state(conn), iid)
    return _tellable(conn, contract_of(inst), pid, recipient)


def _flight_of(conn, iid, cid, letter):
    """The rider this letter is for `cid`'s row: its own id, or - a letter the
    model drafted from word the ruler sent (word.send_word, 'word:<event>') -
    the word's flight the row already carries."""
    mine = f"letter:{letter.get('id') or ''}"
    words = {f"word:{e}" for e in letter.get("word_events") or []}
    if not words:
        return mine
    c = contract_of(_st_inst(dp.load_state(conn), iid))
    cur = ((party(c, cid) if c else None) or {}).get("in_flight") or ""
    return cur if cur in words else mine


def on_letter(conn, letter, cid, minute):
    """post_engine: a letter carrying contracts reaches `cid` - they are told
    (the one door), by letter, and their answer rides back to the proposer.
    post_api.read_letter: the LORD is told when he READS one (his row then
    waits on his own answer). Only the soul it is addressed to is told by
    it; the letter is the one rider its row waits on."""
    if letter.get("returned"):
        # it never reached them (back to its sender): the word it carried
        # is not riding any more - the row is waited on no longer
        for iid in letter.get("contract_ids") or []:
            _clear_flight(conn, iid, letter.get("recipient_cid") or "",
                          _flight_of(conn, iid, letter.get("recipient_cid") or "",
                                     letter))
        return
    if not cid or (letter.get("recipient_cid") and letter["recipient_cid"] != cid):
        return
    for iid in letter.get("contract_ids") or []:
        try:
            tell(conn, iid, cid, "letter", minute,
                 by=letter.get("sender_cid") or None,
                 flight=_flight_of(conn, iid, cid, letter))
        except Exception as exc:
            print(f"[contracts] letter {iid} to {cid} skipped: {exc}")


# ------------------------------------------------------------ the appeal answer

def appeal_open(conn, iid, appellant):
    """Does this appeal still wait on its ruler?"""
    inst = _st_inst(dp.load_state(conn), iid)
    c = contract_of(inst)
    r = party(c, appellant) if c else None
    if not r or r.get("appeal") != "open":
        return False
    if c["state"] == SEALED:
        return _still_sealed(conn, c, inst)
    return c["state"] == OPEN


def answer_appeal(conn, iid, appellant, choice, ruler=None, day=None):
    """The ruler's word on an appeal (the player's, through petitions.answer).
    -> {ok, reason?, lines, state}."""
    if choice not in APPEAL_CHOICES:
        return {"ok": False, "reason": "An appeal is held to, relented, or bargained.",
                "lines": []}
    ruler = ruler or dp.player_id(conn)
    if _is_player(conn, ruler):
        ref = _regency_refusal(conn, ruler)
        if ref:
            return {"ok": False, "reason": ref, "lines": []}
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        r = party(c, appellant) if c else None
        if not r or r.get("appeal") != "open" or r.get("appeal_to") != ruler:
            return {"ok": False, "reason": "That appeal is already answered.",
                    "lines": []}
        _resolve_appeal(conn, inst, c, r, choice, ruler, day, st)
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        # a bargain that left them still set against it keeps the appeal
        # before him (petitions keeps its card)
        return {"ok": True, "lines": [], "state": c["state"],
                "open": r.get("appeal") == "open"}
    got = dp.edit_instrument(conn, iid, fn)
    if got is None:
        return {"ok": False, "reason": "That match is no longer to be made.",
                "lines": []}
    _bump_matters()
    return got


OWN_CHOICES = ("consent", "appeal")


def answer_own(conn, iid, choice, day=None):
    """THE LORD AS A PARTY (a soul of an AI house's match/arrangement, or the
    guardian of one): his own answer, never a rule's - consent, or appeal to
    the ruler who made it. Only once he has been told of it.
    -> {ok, reason?, lines, state}."""
    if choice not in OWN_CHOICES:
        return {"ok": False, "reason": "Consent to it, or appeal against it.",
                "lines": []}
    pid = dp.player_id(conn)
    ref = _regency_refusal(conn, pid)
    if ref:
        return {"ok": False, "reason": ref, "lines": []}
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        noun = _noun(c, inst)
        r = party(c, pid) if c else None
        if r is None or r["role"] not in ("subject", "guardian") \
                or c.get("state") not in (OPEN, SEALED):
            return {"ok": False, "reason": f"That {noun} is no longer to be made.",
                    "lines": []}
        if not r.get("knows"):
            return {"ok": False, "reason": "You have not been told of it.",
                    "lines": []}
        if r.get("answered") or r.get("appeal") == "open":
            return {"ok": False, "reason": "You have given your answer.",
                    "lines": []}
        if choice == "appeal" and _kind(c, inst) not in APPEAL_CONTRACT_KINDS:
            return {"ok": False, "reason": f"There is no appeal against this {noun}.",
                    "lines": []}
        if choice == "consent":
            rd = _reply_day(conn, c, r, r.get("channel"), day)
            r.update(answered=True, answer="yes", reply_day=rd,
                     reached=rd <= day)
            line = f"You give your consent to the {noun}."
        else:
            _appeal(conn, inst, c, r, day, st)
            ans = r.get("appeal_answer") or ""
            line = {"hold_firm": f"You appeal; the {noun} is held to, and you must bear it.",
                    "relent": f"You appeal, and the {noun} is given up.",
                    "bargain": f"You appeal; terms are agreed, and the {noun} goes on."
                    }.get(ans, f"You appeal against the {noun}.")
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        return {"ok": True, "lines": [line], "state": c["state"]}
    try:
        got = dp.edit_instrument(conn, iid, fn)
    except Exception as exc:
        print(f"[contracts] the lord's answer to {iid} failed: {exc}")
        return {"ok": False, "reason": "It could not be done.", "lines": []}
    if got is None:
        return {"ok": False, "reason": "That match is no longer to be made.",
                "lines": []}
    _bump_matters()
    return got


# -------------------------------------------------------------- the day's step

def _watch_word(conn, inst, c, day, st):
    """A sealed contract: an untold soul of it who has HEARD the deed (the word,
    a herald, a letter) is the last to know - told by the word, they answer
    now (an appeal after binding may break it)."""
    if not _still_sealed(conn, c, inst):
        return
    rows = [r for r in c["parties"] if r["role"] in ("subject", "guardian")
            and not r.get("knows")]
    if not rows or not c.get("deed_id"):
        return
    knew = {x[0] for x in _rows(
        conn, "MATCH (k:Character)-[:KNOWS_DEED]->(d:Deed {id: $d}) "
              "WHERE k.id IN $ids RETURN k.id", {"d": c["deed_id"],
                                                  "ids": [r["cid"] for r in rows]})}
    for r in rows:
        if r["cid"] not in knew or not _alive(conn, r["cid"]):
            continue
        _mark_told(conn, c, inst, r, "word", day)
        from db import deeds
        deeds.restance(conn, r["cid"], c["deed_id"], _deed_stance(r), r["why"])
        _answer_row(conn, inst, c, r, day, st)
        if c["state"] != SEALED:
            return


def _needs_step(st, day):
    for inst in (st.get("instruments") or {}).values():
        if inst.get("kind") == ERRAND and inst.get("state") == "arrived":
            return True
        c = contract_of(inst)
        if not c:
            continue
        if c.get("state") == OPEN:
            return True
        if c.get("state") == SEALED and day - int(c.get("ended_day") or 0) <= WATCH_DAYS:
            return True
        if any(r.get("mind") for r in c.get("parties") or []):
            return True
    return False


def open_considering_concubinage(conn, patron_cid, woman_cid):
    """Return (iid, inst, c) if `woman_cid` is currently considering an open
    concubinage offer from `patron_cid`, else (None, None, None)."""
    if not patron_cid or not woman_cid:
        return None, None, None
    st = dp.load_state(conn)
    for iid in sorted(st.get("instruments") or ()):
        inst = st["instruments"][iid]
        c = contract_of(inst)
        if not c or c.get("state") != OPEN or _kind(c, inst) != "concubinage":
            continue
        if c.get("proposer") == patron_cid and c.get("theirs") == woman_cid and c.get("considering"):
            return iid, inst, c
    return None, None, None


def _resolve_considering_concubinage(conn, inst, c, day, st, lines):
    """Delayed resolution (1-3 days) for a concubine offer put to 'consider' in parley."""
    patron, woman = c.get("proposer") or "", c.get("theirs") or ""
    cp = party(c, woman) or party(c, c.get("counterparty"))
    c["considering"] = False
    if cp is not None:
        cp["considering"] = False
    ok, bad = _check_concubinage_seal(conn, patron, woman, day)
    if not ok:
        _close(c, "void", day, bad)
        inst.update(state="void", void_why=bad, answered_day=int(day))
        pid = dp.player_id(conn)
        if pid == patron:
            wnm = _label(conn, pid, woman)
            msg = f"Your offer of concubinage to {wnm} has lapsed."
            lines.append(msg)
            _word(conn, woman or pid, [x for x in (woman, patron) if x],
                  "concubinage_reply", [msg])
        _bump_matters()
        return
    st_v, why_v = _subject_view(conn, c, inst, cp, "talk") if cp is not None else ("willing", "")
    if cp is not None:
        cp["stance"], cp["why"] = st_v, why_v
    outcome = "refused" if st_v == "unwilling" else "accepted"
    why = (why_v or "declines") if outcome == "refused" else ""
    if cp is not None:
        cp.update(knows=True, answered=True, answer="yes" if outcome == "accepted" else "no",
                  reply_day=int(day), reached=True)
    inst.update(state="answered", answer=outcome, answered_day=int(day))
    if outcome == "accepted":
        _try_bind(conn, inst, c, day, st)
    else:
        _close(c, "refused", day, why)
    _send_arrival_reply(conn, inst, c, outcome, why)
    pid = dp.player_id(conn)
    if pid == patron:
        wnm = _label(conn, pid, woman)
        msg = (f"{wnm} accepts your offer and becomes your concubine."
               if c.get("state") == SEALED
               else f"{wnm} declines your offer of concubinage.")
        lines.append(msg)
        _word(conn, woman or pid, [x for x in (woman, patron) if x],
              "concubinage_reply", [msg])
    _bump_matters()


def daily(conn, day):
    """matches.daily_step's hook, after the day's arrivals: errands that
    reached their soul tell them; answers that reached the proposer may bind;
    a due day passed lapses it; a sealed match watches for its last to know.
    -> fixed tidings for the lord's council page."""
    day = int(day)
    pid = dp.player_id(conn)
    if not _needs_step(dp.load_state(conn), day):
        return []
    lines = []

    def fn(st):
        for e in sorted(_errands(st), key=lambda i: i.get("id") or ""):
            if e.get("state") == "arrived":
                try:
                    _errand_tell(conn, st, e, day)
                except Exception as exc:
                    print(f"[contracts] errand {e.get('id')} skipped: {exc}")
        for iid in sorted(st["instruments"]):
            inst = st["instruments"][iid]
            c = contract_of(inst)
            if not c:
                continue
            try:
                if c["state"] == OPEN:
                    if inst.get("state") == "void":
                        _close(c, "lapsed" if inst.get("void_why") == "unanswered"
                               else "void", day, inst.get("void_why") or "")
                        continue
                    _reconcile_regency(conn, inst, c, day, st)
                    _lane_backstop(conn, inst, c, day, st)
                    if c["state"] != OPEN:
                        continue
                    if c.get("considering") and _kind(c, inst) == "concubinage":
                        if day >= int(c.get("consider_due_day") or 0):
                            _resolve_considering_concubinage(conn, inst, c, day, st, lines)
                        continue
                    if c.get("counterparty") == pid and _answered_for(conn, c, pid) \
                            and inst.get("state") == "arrived":
                        cp_row = party(c, pid)
                        if cp_row and not cp_row.get("answered"):
                            _regent_answer_arrival(conn, inst, c, day, st)
                    # a match made for the lord whose telling did not go out
                    # (no letter could be sealed that day): his side's ruler
                    # tries again - once the proposal is in that ruler's hands
                    mine = party(c, pid)
                    if mine is not None and mine["role"] in ("subject", "guardian") \
                            and not mine.get("minor") \
                            and not _regent_guardian(conn, pid) \
                            and not mine.get("knows") and not mine.get("in_flight") \
                            and (mine["side"] == "ours"
                                 or (party(c, c["counterparty"]) or {}).get("knows")):
                        _reach_player(conn, inst, c, mine, day)
                    _try_bind(conn, inst, c, day, st)
                    if c["state"] == OPEN and day > int(c.get("due_day") or 0):
                        _close(c, "lapsed", day, "lapsed")
                        c["lapsed"] = True
                        if inst.get("state") in ("riding", "arrived"):
                            inst["state"] = "void"
                            inst["void_why"] = "lapsed"
                            inst["answered_day"] = day
                            if iid in st["pending"]:
                                st["pending"].remove(iid)
                        # the lord hears of a lapse only of a match he knew
                        # of: his own proposal, one whose letter reached him,
                        # one made for him that he was told of
                        mine = party(c, pid) or {}
                        if pid == c["proposer"] \
                                or (pid == c["counterparty"] and _reached_lord(conn, inst)) \
                                or (mine.get("role") in ("subject", "guardian")
                                    and mine.get("knows")):
                            pl = inst.get("payload") or {}
                            ours = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
                            theirs = c.get("theirs") or pl.get("theirs") or ""
                            kind = _kind(c, inst)
                            if kind in ("betrothal", "proposal"):
                                lines.append(
                                    f"The match of {_label(conn, pid, ours)} and "
                                    f"{_label(conn, pid, theirs)} lapsed: not "
                                    f"every answer came in time.")
                            elif kind == "concubinage":
                                lines.append(
                                    f"The concubinage of {_label(conn, pid, theirs)} to "
                                    f"{_label(conn, pid, ours)} lapsed: not "
                                    f"every answer came in time.")
                            elif kind == "fosterage":
                                det = c.get("detail") or c.get("terms") or pl
                                w = det.get("child_cid") or theirs or ours
                                lines.append(
                                    f"The fosterage of {_label(conn, pid, w)} lapsed: "
                                    f"not every answer came in time.")
                            elif kind == "conversion":
                                lines.append(
                                    f"The asking of {_label(conn, pid, theirs)} to take a faith "
                                    f"lapsed: no answer came in time.")
                            else:
                                lines.append(
                                    f"The service of {_label(conn, pid, theirs)} lapsed: "
                                    f"not every answer came in time.")
                elif c["state"] == SEALED \
                        and day - int(c.get("ended_day") or 0) <= WATCH_DAYS:
                    _lane_backstop(conn, inst, c, day, st)
                    _watch_word(conn, inst, c, day, st)
            except Exception as exc:
                print(f"[contracts] {iid} step skipped: {exc}")
        return lines
    try:
        dp.edit(conn, fn)
    except Exception as exc:
        print(f"[contracts] day step skipped: {exc}")
    _flush_late(conn)
    _flush_late_svc(conn)
    _flush_late_conv(conn)
    _bump_matters()
    return lines


# ------------------------------------------------------------------ the docket

def _summary(conn, pid, c):
    out = []
    for r in c["parties"]:
        out.append({"cid": r["cid"], "name": _label(conn, pid, r["cid"]),
                    "role": r["role"], "side": r["side"],
                    "knows": bool(r.get("knows")),
                    "answered": bool(r.get("answered")),
                    "answer": r.get("answer") or "",
                    "channel": r.get("channel") or "",
                    "appeal": r.get("appeal") or "",
                    "minor": bool(r.get("minor")),
                    "in_flight": bool(r.get("in_flight")),
                    "reached": bool(r.get("reached")),
                    "considering": bool(r.get("considering")),
                    "is_cp": bool(r.get("is_cp")),
                    # a guardian answers for a child under ACT_AGE, or a marriage offer's subject under 18 (the
                    # docket's leaf names whom - deed reactions P6)
                    "for": r.get("for") or "",
                    "for_name": _label(conn, pid, r["for"]) if r.get("for") else "",
                    "is_you": r["cid"] == pid})
    return out


def _proposer_envoys(conn, st, proposer, pid):
    """The proposer's envoys resident at the lord's court: in a talk with one
    of them the lord may give his answer to the proposal."""
    try:
        return [e.get("cid") for e in dp.envoys_of(conn, proposer, st)
                if e.get("to_cid") == pid and e.get("cid")]
    except Exception:
        return []


def _own_card(conn, pid, iid, inst, c, r, today):
    """A contract an AI house made for the LORD (or his child under ACT_AGE),
    once he has been told of it: consent or appeal, his own word. About the
    ruler who made it (a talk with him offers the answer)."""
    state = c.get("state")
    pl = inst.get("payload") or {}
    kind = _kind(c, inst)
    if state == SEALED:
        if r.get("answered") or today - int(c.get("ended_day") or 0) > WATCH_DAYS \
                or not _still_sealed(conn, c, inst):
            return None
    elif state != OPEN:
        return None
    ruler = _side_ruler(c, r["side"])
    mine = r.get("for") or pid
    other = _intended(c, inst, r) or (pl.get("theirs") if mine == pl.get("ours") else pl.get("ours"))
    who = "you" if mine == pid else _label(conn, pid, mine)
    can = (not r.get("answered") and r.get("appeal") != "open"
           and not r.get("minor") and not _regent_guardian(conn, pid))
    choices = OWN_CHOICES if kind in APPEAL_CONTRACT_KINDS else ("consent",)
    own = [{"id": x, "label": {"consent": "Give your consent",
                               "appeal": f"Appeal to {_label(conn, pid, ruler)}"}[x],
            "enabled": can} for x in choices] if can else []
    if kind in ("betrothal", "proposal"):
        line = (f"A match made for {who} by {_label(conn, pid, ruler)}: "
                f"{_label(conn, pid, other)}")
    elif kind == "concubinage":
        line = (f"An arrangement made for {who} by {_label(conn, pid, ruler)}: "
                f"concubine to {_label(conn, pid, other)}")
    elif kind == "fosterage":
        line = (f"A fosterage made for {who} by {_label(conn, pid, ruler)}: "
                f"with {_label(conn, pid, other)}")
    else:
        line = (f"Service arranged for {who} by {_label(conn, pid, ruler)}: "
                f"to {_label(conn, pid, other)}")
    return {"iid": iid, "kind": kind, "state": state, "line": line, "about": [ruler],
            # the two to be promised, as the lord knows them (the docket's
            # leaf draws the match from these - deed reactions P6)
            "pair": [{"cid": mine, "name": _label(conn, pid, mine), "is_you": mine == pid},
                     {"cid": other or "", "name": _label(conn, pid, other), "is_you": False}],
            "deed_id": c.get("deed_id") or "",
            "raised_day": int(r.get("told_day") or c.get("opened_day") or 0),
            "due_day": int(c.get("due_day") or 0) if state == OPEN else 0,
            "ended_day": int(c.get("ended_day") or 0),
            "parties": _summary(conn, pid, c), "answer": None,
            "tell": [], "envoy": [], "own": own,
            "scope": {x: [ruler] for x in choices},
            "from_cid": ruler, "from_title_id": ""}


def cards(conn, pid, today=None):
    """The lord's contracts as the docket wants them (matters._adapt_contracts
    makes the cards). Only what he KNOWS: a proposal to him whose letter has
    not reached him is not his to see; a match made for him, only once he has
    been told of it. Each card names, per verb, the souls of a talk it may be
    raised with (`scope`): the answer with the proposer or his envoy, the
    telling with the untold soul, the envoy's errand with the envoy.
    -> [dict]."""
    today = _today(conn) if today is None else int(today)
    st = dp.load_state(conn)
    out = []
    env = None
    for iid in sorted(st["instruments"]):
        inst = st["instruments"][iid]
        c = contract_of(inst)
        if not c:
            continue
        if pid not in (c["proposer"], c["counterparty"]):
            mine = party(c, pid)
            if mine is not None and mine["role"] in ("subject", "guardian") \
                    and mine.get("knows"):
                cd = _own_card(conn, pid, iid, inst, c, mine, today)
                if cd:
                    out.append(cd)
            continue
        if pid == c["counterparty"] and not _reached_lord(conn, inst):
            continue
        state = c.get("state")
        pl = inst.get("payload") or {}
        kind = _kind(c, inst)
        side = _own_side(c, pid)
        untold = [r for r in c["parties"] if r["side"] == side
                  and r["role"] in ("subject", "guardian") and not r.get("knows")
                  and _alive(conn, r["cid"])]
        if state == SEALED:
            if not untold or today - int(c.get("ended_day") or 0) > WATCH_DAYS \
                    or not _still_sealed(conn, c, inst):
                continue
        elif state == "lapsed":
            if today - int(c.get("ended_day") or 0) > LAPSE_SHOW_DAYS:
                continue
        elif state != OPEN:
            continue
        ours_cid = c.get("ours") or pl.get("ours") or c.get("proposer") or ""
        theirs_cid = c.get("theirs") or pl.get("theirs") or ""
        a, b = _label(conn, pid, ours_cid), _label(conn, pid, theirs_cid)
        cp = party(c, c["counterparty"])
        answer = None
        asked_by = []
        if state == OPEN and pid == c["counterparty"] and inst.get("state") == "arrived" \
                and not cp.get("answered") and not cp.get("minor") \
                and not _regent_guardian(conn, pid):
            answer = [{"id": x["id"], "label": x["label"], "enabled": True}
                      for x in dp.answers_of(inst)]
            asked_by = [c["proposer"]] + [e for e in _proposer_envoys(
                conn, st, c["proposer"], pid) if e != c["proposer"]]
        # word already riding to one (a letter, an envoy): not told twice
        free = [r for r in untold if not r.get("in_flight")]
        tells = ([{"id": r["cid"], "label": _label(conn, pid, r["cid"]),
                   "enabled": True} for r in free]
                 if state in (OPEN, SEALED) and not _regent_guardian(conn, pid)
                 else [])
        sends = []
        sent_by = []
        if tells:
            if env is None:
                env = envoys(conn, pid, st)
            for ecid, office, why in env:
                sent_by.append(ecid)
                for r in free:
                    sends.append({"id": f"{ecid}|{r['cid']}",
                                  "label": f"Send your {office} to "
                                           f"{_label(conn, pid, r['cid'])}",
                                  "enabled": not why, "why_not": why})
        if kind in ("betrothal", "proposal"):
            if state == "lapsed":
                line = f"The match of {a} and {b} lapsed"
            elif state == SEALED:
                line = f"The match of {a} and {b} is sealed"
            elif pid == c["proposer"]:
                line = f"Your proposal of a match: {a} and {b}"
            else:
                line = f"A proposal of a match: {b} and {a}"
        elif kind == "concubinage":
            if state == "lapsed":
                line = f"The concubinage of {b} to {a} lapsed"
            elif state == SEALED:
                line = f"The concubinage of {b} to {a} is sealed"
            elif pid == c["proposer"]:
                line = f"Your offer of concubinage: {b}"
            else:
                line = f"An offer of concubinage for {b} from {a}"
        elif kind == "fosterage":
            det = c.get("detail") or c.get("terms") or pl
            w_cid = det.get("child_cid") or theirs_cid or ours_cid
            w_lbl = _label(conn, pid, w_cid)
            if state == "lapsed":
                line = f"The fosterage of {w_lbl} lapsed"
            elif state == SEALED:
                line = f"The fosterage of {w_lbl} is sealed"
            elif pid == c["proposer"]:
                line = f"Your offer of fosterage: {w_lbl}"
            else:
                line = f"An offer of fosterage: {w_lbl}"
        elif kind == "conversion":
            fn = (c.get("detail") or {}).get("faith_name") or "a faith"
            if state == "lapsed":
                line = f"Your asking of {b} to take the {fn} lapsed"
            elif state == SEALED:
                line = f"{b} took the {fn}"
            elif pid == c["proposer"]:
                line = f"You asked {b} to take the {fn}"
            else:
                line = f"{a} asks you to take the {fn}"
        else:
            det = c.get("detail") or c.get("terms") or pl
            role_lbl = det.get("role") or pl.get("role") or "service"
            if state == "lapsed":
                line = f"The {role_lbl.lower()} service of {b} lapsed"
            elif state == SEALED:
                line = f"The {role_lbl.lower()} service of {b} is sealed"
            elif pid == c["proposer"]:
                line = f"Your offer of service ({role_lbl}): {b}"
            else:
                line = f"An offer of service ({role_lbl}) for {b} from {a}"
        told_to = [r["cid"] for r in free]
        about = []
        for x in told_to + asked_by + sent_by:
            if x and x not in about and x != pid:
                about.append(x)
        out.append({"iid": iid, "kind": kind, "state": state, "line": line,
                    "about": about,
                    "pair": [{"cid": ours_cid, "name": a,
                              "is_you": ours_cid == pid},
                             {"cid": theirs_cid, "name": b,
                              "is_you": theirs_cid == pid}],
                    "deed_id": c.get("deed_id") or "",
                    "raised_day": int(c.get("opened_day") or 0),
                    "due_day": int(c.get("due_day") or 0) if state == OPEN else 0,
                    "ended_day": int(c.get("ended_day") or 0),
                    "parties": _summary(conn, pid, c), "answer": answer,
                    "tell": tells, "envoy": sends, "own": [],
                    "scope": {"answer": asked_by, "decree": asked_by,
                              "tell": told_to, "envoy": sent_by},
                    "can_withdraw": bool(state == OPEN and pid == c["proposer"]
                                         and not _regent_guardian(conn, pid)),
                    "considering": bool(c.get("considering")),
                    "consider_due_day": int(c.get("consider_due_day") or 0),
                    "from_cid": inst.get("from_cid") or "",
                    "from_title_id": inst.get("from_title") or ""})
    return out


def act(conn, pid, iid, verb, args):
    """A contract card's verb (matters.act routes here). -> {ok, reason, lines}."""
    ref = _regency_refusal(conn, pid)
    if ref:
        return {"ok": False, "reason": ref, "lines": []}
    args = dict(args or {})
    if verb in OWN_CHOICES:
        return answer_own(conn, iid, verb)
    if verb in ("answer", "decree"):
        choice = str(args.get("choice") or "")
        if not choice:
            return {"ok": False, "reason": "Choose your answer.", "lines": [],
                    "needs": ["choice"]}
        return dp.answer(conn, iid, choice, note=str(args.get("note") or ""))
    if verb == "tell":
        cid = str(args.get("cid") or args.get("choice") or "")
        if not cid:
            return {"ok": False, "reason": "Choose whom to tell.", "lines": [],
                    "needs": ["choice"]}
        return tell_in_person(conn, pid, iid, cid)
    if verb == "envoy":
        pick = str(args.get("choice") or "")
        if "|" not in pick:
            return {"ok": False, "reason": "Choose whom to send, and to whom.",
                    "lines": [], "needs": ["choice"]}
        envoy_cid, cid = pick.split("|", 1)
        return send_envoy(conn, iid, cid, envoy_cid)
    if verb == "withdraw_offer":
        out_r = {"ok": False, "reason": "This offer cannot be withdrawn.", "lines": []}
        def _do_wd(st):
            inst = _st_inst(st, iid)
            c = contract_of(inst)
            if not c or c.get("state") != OPEN or c.get("proposer") != pid:
                return
            _withdraw(c, inst, st, _today(conn), "withdrawn by proposer")
            c["considering"] = False
            out_r.update(ok=True, reason="", lines=[f"You withdraw your offer of {_noun(c, inst)}."])
        dp.edit(conn, _do_wd)
        if out_r["ok"]:
            _bump_matters()
        return out_r
    return {"ok": False, "reason": "That cannot be done with this matter.",
            "lines": []}


# =========================================================================
# THE ONE-NIGHT MATTER (the user's design, 2026-10-21)
# =========================================================================
# After a bed between two who hold no lover tie, each side answers: another
# night, or once was enough. Both yes -> lovers. The other's yes and the
# lord's no -> the other is JADED. The lord's yes and the other's no ->
# nothing (the lord holds no regard to wound). Whenever it ends there, the
# `one_night` deed is minted live and the night's affair closes. Two NPCs
# answer at once by rules. The store is matters_state["nights"] (the docket's
# own small store, as petitions are): {id, a, b, did, parent, day, answers
# {cid: yes|no}, by {cid: rule|lord}, state open|lovers|ended, ended_day}.
NIGHT_CHOICES = ("again", "once_was_enough")
NIGHT_ANSWER_DAYS = 7        # unanswered this long, the lord's silence is a no
NIGHT_KEEP_DAYS = 60
NIGHT_YES_AT = 10
NIGHT_SAME_MIN = 12 * 60     # the open and the record of one bed fall within this
JADED_OPINION = -15
JADED_ATTRACTION = -10


def _m():
    from db import matters
    return matters


def nights(conn):
    return [dict(n) for n in _m().load_matters_state(conn).get("nights") or []
            if isinstance(n, dict) and n.get("id")]


def _save_nights(conn, rows):
    mt = _m()
    ms = mt.load_matters_state(conn)
    ms["nights"] = rows
    mt.save_matters_state(conn, ms)
    mt.bump_epoch()


def _has_edge(conn, table, a, b):
    from db import lovers
    return lovers._has_edge(conn, table, a, b)


def _no_tie(conn, a, b, minute=None):
    """Two who hold no REAL tie to each other: not lovers (IS_LOVER), not
    married or kept (lovers.openly_bound), not promised (BETROTHED_TO). An
    open affair DEED is no tie: a seen embrace (eyeshot's be_intimate) opens
    one with no bed and no edge, and reading it here once barred both the
    one-night matter and every lover tie for the pair for good. (A world-gen
    secret affair stands on an IS_LOVER edge; a night both wanted again is
    bound by lovers.bind.) `minute` is kept for the callers."""
    if _has_edge(conn, "IS_LOVER", a, b):
        return False
    from db import lovers
    if lovers.openly_bound(conn, a, b):
        return False
    if _has_edge(conn, "BETROTHED_TO", a, b):
        return False
    return True


def night_wants_more(conn, cid, other, key):
    """An NPC's answer after the night, BY RULES: desire and regard for the
    other, and the traits (db/traits.json): Lustful "appetite rules the
    heart" (yes), Chaste "keeps desire on a short leash" (no), Fickle
    "loyalties shift like spring weather" (no); a spouse of another who is no
    Adulterer, or a lover already held, weighs against.
    An ENRICHED soul answers by the model on the mind lane ('night', on_bed);
    this rules answer is the thin soul's and the lane's fallback."""
    traits = _traits(conn, cid)
    s = 0.5 * _score(conn, cid, other, "ATTRACTION_TO") \
        + 0.3 * _score(conn, cid, other, "OPINION_OF")
    if "Lustful" in traits:
        s += 15
    if "Chaste" in traits:
        s -= 20
    if "Fickle" in traits:
        s -= 10
    married = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(s:Character) "
              "WHERE coalesce(s.is_dead, false) = false AND s.id <> $o "
              "RETURN s.id", {"c": cid, "o": other})]
    if married and "Adulterer" not in traits:
        s -= 25
    if _rows(conn, "MATCH (c:Character {id: $c})-[:IS_LOVER]-(l:Character) "
                   "WHERE coalesce(l.is_dead, false) = false AND l.id <> $o "
                   "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid, "o": other}):
        s -= 10
    s += (_h01(f"night|{key}|{cid}") - 0.5) * 20
    return s >= NIGHT_YES_AT


def on_bed(conn, a, b, did="", parent="", minute=None):
    """A bed between two with NO lover tie opens the one-night matter (once
    per pair while one is open). Called by deeds.record_intimacy and by
    lovers.on_intimacy for a bed. NPCs answer at once; two NPCs settle it on
    the spot. -> the night's id or None."""
    if not a or not b or a == b:
        return None
    minute = int(minute if minute is not None else _now(conn))
    day = minute // 1440
    rows = nights(conn)
    pair = sorted((a, b))
    # ONE night, one matter: the talk opens it when the bed is taken
    # (lovers.on_intimacy), the record of it comes when they rise
    # (record_intimacy) - the second only fills in the deed it names
    same = [n for n in rows if sorted((n["a"], n["b"])) == pair
            and (n.get("state") == OPEN
                 or abs(minute - int(n.get("minute") or 0)) < NIGHT_SAME_MIN)]
    if same:
        rec = same[-1]
        later = minute > int(rec.get("last_minute") or rec.get("minute") or 0)
        if (did and not rec.get("did")) or (parent and not rec.get("parent")) \
                or (later and rec.get("state") == OPEN):
            rec["did"] = rec.get("did") or did or ""
            rec["parent"] = rec.get("parent") or parent or ""
            if later and rec.get("state") == OPEN:
                rec["last_minute"] = minute     # the night goes on
            _save_nights(conn, rows)
        if rec.get("state") == "ended" and parent:
            # it went no further before the record of it was made: the
            # affair the record just opened closes with it
            try:
                from db import life_deeds
                life_deeds.close_affair(conn, a, b, minute, mint=False)
            except Exception as exc:
                print(f"[contracts] night's affair close skipped: {exc}")
        return None
    if not _no_tie(conn, a, b, minute):
        return None
    from db import contact_engine
    if contact_engine.romance_barred(conn, a, b):
        return None
    pid = dp.player_id(conn)
    nid = f"night:{pair[0]}|{pair[1]}:{day}"
    if any(n["id"] == nid for n in rows):
        return None
    rec = {"id": nid, "a": a, "b": b, "did": did or "", "parent": parent or "",
           "day": day, "minute": minute, "last_minute": minute, "answers": {},
           "by": {}, "state": OPEN, "ended_day": 0, "outcome": ""}
    for cid, other in ((a, b), (b, a)):
        if cid != pid:
            want = night_wants_more(conn, cid, other, nid)
            # MIND LANE 'night': an ENRICHED soul answers by the model; the
            # night waits on it (a pair is settled only when both answered)
            # and the rules answer above stands for a stale entry
            if _ask_mind(conn, cid, "night",
                         {"night": nid, "soul": cid, "other": other}):
                rec.setdefault("mind", {})[cid] = {
                    "day": day, "rules": "yes" if want else "no"}
                continue
            rec["answers"][cid] = "yes" if want else "no"
            rec["by"][cid] = "rule"
    rows = [n for n in rows if n.get("state") == OPEN
            or day - int(n.get("ended_day") or n.get("day") or 0) <= NIGHT_KEEP_DAYS]
    rows.append(rec)
    # Two NPCs have answered already; it SETTLES when the night is over
    # (nights_daily - a pair still at it is one night, one affair).
    _save_nights(conn, rows)
    return nid


def _tied_since(conn, rec, day):
    """A night whose pair have since been BOUND another way (a courting date
    or an affair's culmination made them lovers - drama_engine /
    romance_engine bind before they lie together, but a date's bed may come
    before its verdict; a promise; a marriage): it settles onto nothing - no
    jading, no one_night deed, their affair left to them. -> True when it
    was closed so."""
    if _no_tie(conn, rec["a"], rec["b"]):
        return False
    rec["ended_day"] = int(day)
    rec["state"] = "tied"
    rec["outcome"] = "tied"
    return True


def _settle_night(conn, rec, day):
    """The user's table, applied once both have answered (never onto a pair
    that are lovers, or bound, by now - _tied_since)."""
    a, b = rec["a"], rec["b"]
    if _tied_since(conn, rec, day):
        return
    ya, yb = rec["answers"].get(a) == "yes", rec["answers"].get(b) == "yes"
    rec["ended_day"] = int(day)
    if ya and yb:
        from db import lovers
        lovers.bind(conn, a, b)
        rec["state"] = "lovers"
        rec["outcome"] = "lovers"
        return
    pid = dp.player_id(conn)
    for yes, no in ((a, b), (b, a)):
        if rec["answers"].get(yes) == "yes" and rec["answers"].get(no) != "yes" \
                and yes != pid:
            # wanted more and was turned away: jaded with the other
            _bump(conn, yes, no, "OPINION_OF", JADED_OPINION)
            _bump(conn, yes, no, "ATTRACTION_TO", JADED_ATTRACTION)
            rec["jaded"] = yes
    rec["state"] = "ended"
    rec["outcome"] = "one_night"
    try:
        from db import life_deeds
        life_deeds.close_affair(conn, a, b,
                                int(rec.get("last_minute") or rec.get("minute")
                                    or day * 1440), mint=False)
        rec["deed_id"] = life_deeds.one_night(
            conn, a, b, int(rec.get("minute") or day * 1440),
            rec.get("parent") or "") or ""
    except Exception as exc:
        print(f"[contracts] one_night deed skipped: {exc}")


def answer_night(conn, night_id, cid, choice, day=None):
    """The lord's answer to the night (the docket / the talk chip):
    again | once_was_enough. -> {ok, reason?, lines, outcome}."""
    if choice not in NIGHT_CHOICES:
        return {"ok": False, "reason": "Another night, or once was enough.",
                "lines": []}
    day = _today(conn) if day is None else int(day)
    rows = nights(conn)
    rec = next((n for n in rows if n["id"] == night_id), None)
    if not rec or rec.get("state") != OPEN or cid not in (rec["a"], rec["b"]) \
            or rec["answers"].get(cid):
        return {"ok": False, "reason": "That is already settled.", "lines": []}
    if _tied_since(conn, rec, day):
        _save_nights(conn, rows)
        return {"ok": False, "reason": "That is already settled.", "lines": []}
    rec["answers"][cid] = "yes" if choice == "again" else "no"
    rec["by"][cid] = "lord"
    if len(rec["answers"]) == 2:
        _settle_night(conn, rec, day)
    _save_nights(conn, rows)
    if rec.get("state") == OPEN:
        # the other's answer (the mind lane) is still to come
        line = "You have given your answer."
    else:
        line = ("You are lovers now." if rec.get("outcome") in ("lovers", "tied")
                else "It goes no further.")
    return {"ok": True, "lines": [line], "outcome": rec.get("outcome") or ""}


def nights_daily(conn, day):
    """The day pass (matches.daily_step): a night between two NPCs that is
    OVER (no bed for NIGHT_SAME_MIN) settles by their answers; one the lord
    let lie past NIGHT_ANSWER_DAYS - his silence is a no."""
    day = int(day)
    pid = dp.player_id(conn)
    rows = nights(conn)
    hit = False
    for rec in rows:
        if rec.get("state") != OPEN:
            continue
        for who, m in list((rec.get("mind") or {}).items()):
            # a night's answer the lane never brought (a queue lost on a
            # reload): the rules answer, struck now
            if day - int(m.get("day") or 0) >= LANE_BACKSTOP_DAYS:
                rec["mind"].pop(who, None)
                if rec["answers"].get(who) is None:
                    rec["answers"][who] = m.get("rules") or "no"
                    rec["by"][who] = "rule"
                hit = True
        if not rec.get("mind"):
            rec.pop("mind", None)
        if _tied_since(conn, rec, day):
            hit = True
            continue
        if pid not in (rec["a"], rec["b"]):
            last = int(rec.get("last_minute") or rec.get("minute") or 0)
            if len(rec["answers"]) == 2 and day * 1440 - last >= NIGHT_SAME_MIN:
                _settle_night(conn, rec, day)
                hit = True
            continue
        if day - int(rec.get("day") or day) >= NIGHT_ANSWER_DAYS \
                and not rec["answers"].get(pid):
            rec["answers"][pid] = "no"
            rec["by"][pid] = "silence"
            _settle_night(conn, rec, day)
            hit = True
    if hit:
        _save_nights(conn, rows)


def night_cards(conn, pid, today=None):
    """The lord's open nights, awaiting his answer (matters._adapt_nights)."""
    today = _today(conn) if today is None else int(today)
    out = []
    for rec in nights(conn):
        if rec.get("state") != OPEN or pid not in (rec["a"], rec["b"]) \
                or rec["answers"].get(pid):
            continue
        other = rec["b"] if rec["a"] == pid else rec["a"]
        if not _alive(conn, other) or not _no_tie(conn, pid, other):
            continue        # bound since (lovers, promised): nothing to answer
        out.append({"id": rec["id"], "other": other,
                    "name": _label(conn, pid, other),
                    "day": int(rec.get("day") or today),
                    "due_day": int(rec.get("day") or today) + NIGHT_ANSWER_DAYS})
    return out


# =========================================================================
# THE MIND LANE (deed reactions P2 -> P3)
# =========================================================================
# Where an ENRICHED soul holds a decision, the hook queued it (_ask_mind) and
# left the RULES answer in its marker; these are the lane kinds: the prompt
# builders (reaction_lane's own SYSTEM text and headings, verbatim - the
# decision as plain facts under WHAT HAS COME TO YOU, the rules answer as a
# sentence under YOUR FIRST FEELING) and the appliers, which call the SAME
# functions the rules path calls. Every applier is also the rules fallback
# (choice None): a stale entry, a soul no longer enriched and the daily
# backstop strike it, and each is idempotent on the row's `mind` marker.

_late = []        # [(inst, outcome, why, day)] replies to send once saved

PARTY_LADDER = ["glad", "dutiful", "neutral", "reluctant", "unwilling"]
_CHANNEL_FACT = {
    "talk": "You were told of it face to face.",
    "envoy": "An envoy brought you word of it.",
    "letter": "A letter told you of it.",
    "word": "You heard of it only by the word, after it was settled.",
}
ACT_WORDS_PROPOSAL = {
    "accept": "give your house's yes, and let the match go forward",
    "refuse": "refuse the match",
}
ACT_WORDS_ANSWER = {
    "accept": "accept the match and bear it",
    "appeal": "go before the one who made the match and beg that it be given up",
}
ACT_WORDS_APPEAL = {
    "hold_firm": "hold them to the match; they must bear it",
    "relent": "give the match up, as they ask",
    "bargain": "ease their objection and keep the match",
}
ACT_WORDS_NIGHT = {
    "again": "want another night with them, and be lovers",
    "once_was_enough": "let it end with the one night",
}
FIRST_PROPOSAL = {
    "accepted": "Your first inclination is to give them your yes.",
    "refused": "Your first inclination is to refuse them.",
}
FIRST_APPEAL = {
    "hold_firm": "Your first inclination is to hold them to the match.",
    "relent": "Your first inclination is to give the match up.",
    "bargain": "Your first inclination is to ease their objection and keep "
               "the match.",
}
FIRST_NIGHT = {
    "yes": "Your first inclination is to want another night with them.",
    "no": "Your first inclination is that once was enough.",
}
APPEAL_STANCE_FACT = {
    "unwilling": "They are set against it.",
    "reluctant": "They go along with it reluctantly.",
}


def _rl():
    from db import reaction_lane
    return reaction_lane


def _flush_late(conn):
    """Send the replies a late verdict owes (after the state is saved)."""
    while _late:
        inst, outcome, why, day = _late.pop(0)
        try:
            from db import matches
            matches.reply_late(conn, inst, outcome, why, day)
        except Exception as exc:
            print(f"[contracts] late reply skipped: {exc}")


def _inst_of(conn, iid):
    inst = _st_inst(dp.load_state(conn), iid)
    return inst, contract_of(inst)


def _you(nm, cid, me):
    return "you" if cid == me else nm(cid)


# --------------------------------------------------------------- proposal

def _settle_proposal(conn, inst, c, cp, choice, day, st):
    """The counterparty's verdict, from the lane (`choice` accept / refuse) or
    - None - the acceptance formula the arrival kept. Idempotent on the
    marker. -> (outcome, why) or None."""
    mind = cp.pop("mind", None) or {}
    if cp.get("answered") or c.get("state") != OPEN or not mind:
        return None
    rules = mind.get("rules") or "refused"
    outcome = {"accept": "accepted", "refuse": "refused"}.get(choice) or rules
    why = (mind.get("why") or "") if outcome == rules else ""
    if _void_on_death(conn, inst, c, day, st):
        return None
    from db import matches
    pl = inst.get("payload") or {}
    ck_sp = _kind(c, inst)
    if ck_sp in ("betrothal", "proposal"):
        ok, bad = matches.check(conn, matches._world(conn, day), inst["from_cid"],
                                inst["to_cid"], pl.get("ours"), pl.get("theirs"))
    elif ck_sp == "concubinage":
        ok, bad = _check_concubinage_seal(
            conn, c.get("ours") or c.get("proposer") or "", c.get("theirs") or "", day)
    else:
        ok, bad = True, ""
    if not ok:               # the world has moved since it arrived
        outcome, why = "void", bad
    outcome, why = _answer_arrival(
        conn, inst, c, cp, outcome, why,
        int(inst.get("arrived_day") or day), day, st)
    inst["state"] = "answered"
    inst["answer"] = outcome
    inst["answered_day"] = int(day)
    _late.append((inst, outcome, why, int(day)))
    return outcome, why


def lane_proposal(conn, iid, choice, day=None):
    """The mind lane's applier for 'proposal' (and its rules fallback, choice
    None): strike the counterparty's verdict and send the reply the arrival
    would have. -> {ok, outcome}."""
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        cp = party(c, c["counterparty"]) if c else None
        if cp is None or not cp.get("mind"):
            return {"ok": False}
        got = _settle_proposal(conn, inst, c, cp, choice, day, st)
        return {"ok": got is not None, "outcome": (got or ("", ""))[0]}
    got = dp.edit_instrument(conn, iid, fn)
    _flush_late(conn)
    _bump_matters()
    return got or {"ok": False}


def _build_proposal(conn, entry, now):
    # PROMPT: non-betrothal contract kinds (concubinage / fosterage / service / proposal)
    # settle via rules in _ask_mind until orchestrator adds prompt wording here.
    rl = _rl()
    from db import deeds
    iid = entry["payload"]["iid"]
    inst, c = _inst_of(conn, iid)
    cp = party(c, c["counterparty"]) if c else None
    if cp is None or not cp.get("mind") or cp.get("answered") \
            or c.get("state") != OPEN:
        return None
    cid = c["counterparty"]
    if not rl.enriched(conn, cid):
        lane_proposal(conn, iid, None)       # nobody to ask: the formula
        return None
    pl = inst.get("payload") or {}
    nm = deeds.viewer_namer(conn, cid)
    prop, ours, theirs = c["proposer"], pl.get("ours"), pl.get("theirs")
    if ours == prop:
        facts = [f"{nm(prop)} offers their own hand to "
                 f"{_you(nm, theirs, cid)}."]
    else:
        facts = [f"{nm(prop)} asks that {nm(ours)} of their house be wed to "
                 f"{_you(nm, theirs, cid)}."]
    if pl.get("matrilineal"):
        facts.append("The groom would take the bride's house and name.")
    if pl.get("alliance"):
        facts.append("They ask also that the two houses stand as allies.")
    # NOT OF YOUR FAITH (bug inbox 10-21 eve, user: a match across faiths is
    # never blocked from being proposed - the one asked decides, knowing it is
    # against their religion). matches.offer stamps the fact on the payload.
    fd = pl.get("faith_differs") or {}
    if fd.get("differs") and fd.get("ours_faith") and fd.get("theirs_faith"):
        tol = fd.get("tolerance")
        regard = {3: "a faith gone astray from it", 2: "a faith it suffers",
                  1: "a faith it is hostile to", 0: "a faith it holds anathema"}.get(
                      int(tol) if tol is not None else 2, "a faith not its own")
        facts.append(f"{nm(fd.get('ours') or ours)} is not of your faith: they keep "
                     f"the {fd['ours_faith']}, which your {fd['theirs_faith']} counts "
                     f"{regard}. To wed across faiths goes against your religion.")
    facts.append({"present": "They put it to you face to face.",
                  "envoy": "Their envoy brought it to you."}.get(
                      pl.get("via"), "It came to you by a rider."))
    people = [rl._feel_line(conn, cid, prop, nm(prop), "who proposes it")]
    for x, role in ((ours, "of their house"), (theirs, "of your house")):
        if x and x not in (prop, cid):
            people.append(rl._feel_line(conn, cid, x, nm(x), role))
    acts = list(ACT_WORDS_PROPOSAL.items())
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, cid)),
        ("WHAT HAS COME TO YOU", "\n".join(facts)),
        ("THE PEOPLE IN IT", "\n".join(people)),
        ("YOUR FIRST FEELING", FIRST_PROPOSAL.get(
            (cp.get("mind") or {}).get("rules"), "")),
    ], [], acts)
    return {"system": rl.SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": ""}


def _apply_proposal(conn, entry, answer, live):
    pick = answer["act"] if answer["act"] in ("accept", "refuse") else None
    return lane_proposal(conn, entry["payload"]["iid"], pick)


# -------------------------------------------------- service_proposal ('Offer a post')

_late_svc = []        # [(inst, c, outcome, why)] replies a late post verdict owes

ACT_WORDS_SERVICE = {
    "accept": "take the post",
    "refuse": "refuse the post",
}


def _flush_late_svc(conn):
    """A post verdict that came late (the soul was asked on the lane) is told to the lord as a
    model-drafted word - even one asked face to face, there was no verdict to give on the spot."""
    while _late_svc:
        inst, c, outcome, why = _late_svc.pop(0)
        try:
            if (inst.get("payload") or {}).get("via") == "present":
                inst = {**inst, "payload": {**(inst.get("payload") or {}), "via": "letter"}}
            _send_arrival_reply(conn, inst, c, outcome, why)
        except Exception as exc:
            print(f"[contracts] late post reply skipped: {exc}")


def _settle_service(conn, inst, c, cp, choice, day, st):
    """The asked soul's verdict on a post, from the lane (`choice` accept / refuse) or - None - the
    formula the arrival kept. Idempotent on the marker. -> (outcome, why) or None."""
    mind = cp.pop("mind", None) or {}
    if cp.get("answered") or c.get("state") != OPEN or not mind:
        return None
    rules = mind.get("rules") or "refused"
    outcome = {"accept": "accepted", "refuse": "refused"}.get(choice) or rules
    why = (mind.get("why") or "") if outcome == rules else ""
    if outcome == "refused" and not why:
        why = "turned the post down"
    if _void_on_death(conn, inst, c, day, st):
        return None
    outcome, why = _answer_arrival(
        conn, inst, c, cp, outcome, why,
        int(inst.get("arrived_day") or day), day, st)
    inst["state"] = "answered"
    inst["answer"] = outcome
    inst["answered_day"] = int(day)
    _late_svc.append((inst, c, outcome, why))
    return outcome, why


def lane_service_proposal(conn, iid, choice, day=None):
    """The mind lane's applier for 'service_proposal' (and its rules fallback, choice None): the
    asked soul takes the post or refuses it. -> {ok, outcome}."""
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        cp = party(c, c["counterparty"]) if c else None
        if cp is None or not cp.get("mind"):
            return {"ok": False}
        got = _settle_service(conn, inst, c, cp, choice, day, st)
        return {"ok": got is not None, "outcome": (got or ("", ""))[0]}
    got = dp.edit_instrument(conn, iid, fn)
    _flush_late_svc(conn)
    _bump_matters()
    return got or {"ok": False}


def _post_place(conn, pd):
    """The place a castellan's or envoy's post is at, as plain words ('' for any other post)."""
    try:
        if pd.get("family") == "castellan" and pd.get("fort_id"):
            row = _one(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.name", {"i": pd["fort_id"]})
            return (row[0] if row and row[0] else "") or ""
        if pd.get("family") == "envoy":
            return dp._title_name(conn, pd.get("target_tid") or "")
    except Exception:
        pass
    return ""


def _build_service_proposal(conn, entry, now):
    # c6_opus_text.md section 3, pasted exactly; an empty slot drops its sentence part.
    rl = _rl()
    from db import deeds
    iid = entry["payload"]["iid"]
    inst, c = _inst_of(conn, iid)
    cp = party(c, c["counterparty"]) if c else None
    if cp is None or not cp.get("mind") or cp.get("answered") \
            or c.get("state") != OPEN:
        return None
    cid = c["counterparty"]
    if not rl.enriched(conn, cid):
        lane_service_proposal(conn, iid, None)       # nobody to ask: the formula
        return None
    pl = inst.get("payload") or {}
    det = c.get("detail") or pl.get("detail") or {}
    pd = det.get("post_detail") or {}
    nm = deeds.viewer_namer(conn, cid)
    prop = c["proposer"]
    holder = pd.get("filled_by") or ""
    if holder == cid:
        holder = ""
    post_words = str(pd.get("label") or det.get("role") or "a place in service").lower()
    place = _post_place(conn, pd)
    where_words = f" at {place}" if place and pd.get("family") in ("castellan", "envoy") else ""
    holder_words = f", which {nm(holder)} holds now" if holder else ""
    how_words = {"present": f"{nm(prop)} asks it of you to your face."}.get(
        pl.get("via"), "The offer came to you by a rider.")
    displace_words = f" and toward {nm(holder)}, whom you would put out of it" if holder else ""
    lean_words = ("Your first thought is to take it - but that is only a first thought."
                  if (cp.get("mind") or {}).get("rules") == "accepted"
                  else "Your first thought is to refuse - but that is only a first thought.")
    text = (f"{nm(prop)} offers you the post of {post_words}{where_words}{holder_words}. "
            f"{how_words} Weigh it as yourself:\n"
            f"what you feel toward {nm(prop)}{displace_words}, what the post would make of you, "
            f"and what you would leave\nbehind for it. {lean_words} Answer it with an act: "
            f"accept, or refuse.")
    people = [rl._feel_line(conn, cid, prop, nm(prop), "who offers it")]
    if holder:
        people.append(rl._feel_line(conn, cid, holder, nm(holder), "who holds it now"))
    acts = list(ACT_WORDS_SERVICE.items())
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, cid)),
        ("WHAT HAS COME TO YOU", text),
        ("THE PEOPLE IN IT", "\n".join(people)),
    ], [], acts)
    return {"system": rl.SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": ""}


def _apply_service_proposal(conn, entry, answer, live):
    pick = answer["act"] if answer["act"] in ("accept", "refuse") else None
    return lane_service_proposal(conn, entry["payload"]["iid"], pick)


# ------------------------------------------- conversion_proposal ('Ask them to take your faith')

_late_conv = []       # [(inst, c, outcome, why)] replies a late conversion verdict owes

# PROMPT (Opus): the asked soul's own turn. EVERY string below is a placeholder, empty until Opus writes it;
# while ANY is empty _build_conversion_proposal strikes the RULES answer and asks no model (so nothing here
# can reach a model half-written). The facts to be composed are conversion.ask_facts(...) (DATA).
# Opus's text (conversion V3). A str.format template filled in _build_conversion_proposal from
# conversion.ask_facts: {asker} as he knows the asker, {how} present/letter, {their_faith} his own,
# {faith} the one he is asked to take, {ties} liege/spouse, {land} the faith of the land he lives in.
CONVERSION_ASK_TEXT = ("{asker} asks you{how} to leave the {their_faith} and take the {faith} as your "
                       "own.{ties}{land} Whether you accept or refuse is yours alone to decide, as the "
                       "person you are.")
CONVERSION_HOW = {"present": " to your face", "letter": " by letter"}
CONVERSION_TIES = {"liege": " {asker} is your liege.", "spouse": " {asker} is your spouse."}
CONVERSION_LAND = " The land you live in keeps the {land_faith}."
CONVERSION_FIRST = {"accepted": "Something in you is ready to hear it.",
                    "refused": "Everything in you sets itself against it."}
ACT_WORDS_CONVERSION = {"accept": "take their faith as your own",
                        "refuse": "keep your own faith"}


def _flush_late_conv(conn):
    """A conversion verdict that came late (the soul was asked on the lane) is told to the lord as a
    model-drafted word - even one asked face to face, there was no verdict to give on the spot."""
    while _late_conv:
        inst, c, outcome, why = _late_conv.pop(0)
        try:
            if (inst.get("payload") or {}).get("via") == "present":
                inst = {**inst, "payload": {**(inst.get("payload") or {}), "via": "letter"}}
            _send_arrival_reply(conn, inst, c, outcome, why)
        except Exception as exc:
            print(f"[contracts] late conversion reply skipped: {exc}")


def _settle_conversion(conn, inst, c, cp, choice, day, st):
    """The asked soul's verdict, from the lane (`choice` accept / refuse) or - None - the rules answer the
    arrival kept. Idempotent on the marker. -> (outcome, why) or None."""
    mind = cp.pop("mind", None) or {}
    if cp.get("answered") or c.get("state") != OPEN or not mind:
        return None
    rules = mind.get("rules") or "refused"
    outcome = {"accept": "accepted", "refuse": "refused"}.get(choice) or rules
    why = (mind.get("why") or "") if outcome == rules else ""
    if outcome == "refused" and not why:
        why = "will not change faith"
    if _void_on_death(conn, inst, c, day, st):
        return None
    outcome, why = _answer_arrival(
        conn, inst, c, cp, outcome, why,
        int(inst.get("arrived_day") or day), day, st)
    if c.get("state") == VOID and outcome == "accepted":
        outcome, why = "void", c.get("end_why") or "the asking can no longer stand"
    inst["state"] = "answered"
    inst["answer"] = outcome
    inst["answered_day"] = int(day)
    _late_conv.append((inst, c, outcome, why))
    return outcome, why


def lane_conversion_proposal(conn, iid, choice, day=None):
    """The mind lane's applier for 'conversion_proposal' (and its rules fallback, choice None): the asked
    soul takes the faith or keeps his own. -> {ok, outcome}."""
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        cp = party(c, c["counterparty"]) if c else None
        if cp is None or not cp.get("mind"):
            return {"ok": False}
        got = _settle_conversion(conn, inst, c, cp, choice, day, st)
        return {"ok": got is not None, "outcome": (got or ("", ""))[0]}
    got = dp.edit_instrument(conn, iid, fn)
    _flush_late_conv(conn)
    _bump_matters()
    return got or {"ok": False}


def _build_conversion_proposal(conn, entry, now):
    rl = _rl()
    iid = entry["payload"]["iid"]
    inst, c = _inst_of(conn, iid)
    cp = party(c, c["counterparty"]) if c else None
    if cp is None or not cp.get("mind") or cp.get("answered") \
            or c.get("state") != OPEN:
        return None
    cid = c["counterparty"]
    if not rl.enriched(conn, cid):
        lane_conversion_proposal(conn, iid, None)        # nobody to ask: the rules answer
        return None
    if not (CONVERSION_ASK_TEXT and all(CONVERSION_FIRST.values())
            and all(ACT_WORDS_CONVERSION.values())):
        # PROMPT (Opus) not yet written: no model reads a half-made prompt; the rules answer stands
        lane_conversion_proposal(conn, iid, None)
        return None
    from db import conversion, deeds
    facts = conversion.ask_facts(conn, c["proposer"], cid, int(now) // 1440,
                                 (c.get("detail") or {}).get("faith"))
    nm = deeds.viewer_namer(conn, cid)
    asker = nm(c["proposer"]) or "someone"
    via = (inst.get("payload") or {}).get("via") or "letter"
    ties = "".join(CONVERSION_TIES[k].format(asker=asker) for k in ("liege", "spouse") if facts.get(k))
    land = (CONVERSION_LAND.format(land_faith=facts["land_faith_name"])
            if facts.get("land_faith_name") else "")
    ask_text = CONVERSION_ASK_TEXT.format(
        asker=asker, how=CONVERSION_HOW.get(via, CONVERSION_HOW["letter"]),
        their_faith=facts.get("their_faith_name") or "faith you keep",
        faith=facts.get("faith_name") or "faith they keep", ties=ties, land=land)
    people = [rl._feel_line(conn, cid, c["proposer"], asker, "who asks it")]
    acts = list(ACT_WORDS_CONVERSION.items())
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, cid)),
        ("WHAT HAS COME TO YOU", ask_text),
        ("THE PEOPLE IN IT", "\n".join(people)),
        ("YOUR FIRST FEELING", CONVERSION_FIRST.get(facts["lean"], "")),
    ], [], acts)
    return {"system": rl.SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": ""}


def _apply_conversion_proposal(conn, entry, answer, live):
    pick = answer["act"] if answer["act"] in ("accept", "refuse") else None
    return lane_conversion_proposal(conn, entry["payload"]["iid"], pick)


# -------------------------------------------------------- contract_answer

def _marked_row(c, cid, kind):
    r = party(c, cid) if c else None
    m = (r or {}).get("mind") or {}
    return r if r is not None and m.get("kind") == kind else None


def lane_contract_answer(conn, iid, cid, choice, stance="", day=None):
    """The mind lane's applier for 'contract_answer' (and its rules fallback,
    choice None): the told soul accepts (yes, the reply rides home) or
    appeals to their own ruler - the same `_appeal` the rules path calls. The
    model's stance, when offered, is the soul's view of the match from now.
    -> {ok, answer, appeal}."""
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        r = _marked_row(c, cid, "contract_answer")
        if r is None or r.get("answered") or r.get("appeal") == "open":
            return {"ok": False}
        mind = r.pop("mind")
        if c.get("state") not in (OPEN, SEALED):
            return {"ok": False}
        if stance in PARTY_LADDER:
            r["stance"], r["why"] = stance, "mind"
            if c.get("state") == SEALED and c.get("deed_id"):
                from db import deeds
                deeds.restance(conn, cid, c["deed_id"], _deed_stance(r),
                               r["why"])
        if choice == "accept":
            rd = _reply_day(conn, c, r, r.get("channel"), day,
                            mind.get("back"))
            r.update(answered=True, answer="yes", reply_day=rd,
                     reached=rd <= int(day))
        elif choice == "appeal":
            _appeal(conn, inst, c, r, day, st)
        else:
            _answer_by_rules(conn, inst, c, r, day, st, mind.get("back"))
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        return {"ok": True, "answer": r.get("answer") or "",
                "appeal": r.get("appeal") or ""}
    got = dp.edit_instrument(conn, iid, fn)
    _bump_matters()
    return got or {"ok": False}


def _build_contract_answer(conn, entry, now):
    # PROMPT: non-betrothal contract kinds (concubinage / fosterage / service / proposal)
    # settle via rules in _ask_mind until orchestrator adds prompt wording here.
    rl = _rl()
    from db import deeds
    p = entry["payload"]
    cid = p["cid"]
    inst, c = _inst_of(conn, p["iid"])
    r = _marked_row(c, cid, "contract_answer")
    if r is None or r.get("answered") or r.get("appeal") == "open" \
            or c.get("state") not in (OPEN, SEALED):
        return None
    if not rl.enriched(conn, cid):
        lane_contract_answer(conn, p["iid"], cid, None)
        return None
    nm = deeds.viewer_namer(conn, cid)
    mine = cid if r["role"] == "subject" else (r.get("for") or cid)
    other = _intended(c, inst, r) or ""
    ruler = _side_ruler(c, r["side"])
    who = "you" if mine == cid else f"your child {nm(mine)}"
    facts = [f"{_you(nm, ruler, cid)} has arranged that {who} be wed to "
             f"{nm(other)}.",
             _CHANNEL_FACT.get(r.get("channel"), "You were told of it.")]
    facts.append("The match is already sealed between the two houses."
                 if c.get("state") == SEALED else
                 "It is not yet sealed; it waits on the answers of those it "
                 "touches.")
    people = [rl._feel_line(conn, cid, other, nm(other),
                            "who is to be wed" if mine == cid
                            else "whom your child is to wed")]
    if ruler and ruler != cid:
        people.append(rl._feel_line(conn, cid, ruler, nm(ruler),
                                    "who made the match"))
    if mine != cid:
        people.append(rl._feel_line(conn, cid, mine, nm(mine), "your child"))
    acts = [("accept", ACT_WORDS_ANSWER["accept"])]
    if _appeal_to(c, r) and _kind(c, inst) in APPEAL_CONTRACT_KINDS:
        acts.append(("appeal", ACT_WORDS_ANSWER["appeal"]))
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, cid, r.get("stance") or "")),
        ("WHAT HAS COME TO YOU", "\n".join(facts)),
        ("THE PEOPLE IN IT", "\n".join(people)),
        ("YOUR FIRST FEELING", deeds.STANCE_WORDS.get(r.get("stance"), "")),
    ], list(PARTY_LADDER), acts)
    return {"system": rl.SYSTEM, "user": user, "stances": list(PARTY_LADDER),
            "acts": acts, "nothing": "accept"}


def _apply_contract_answer(conn, entry, answer, live):
    p = entry["payload"]
    pick = answer["act"] if answer["act"] in ("accept", "appeal") else None
    res = lane_contract_answer(conn, p["iid"], p["cid"], pick,
                               answer["stance"])
    res["line_shown"] = bool(res.get("ok") and pick and _rl().show_line(
        conn, live, p["cid"], answer["line"]))
    return res


# ----------------------------------------------------------- appeal_answer

def lane_appeal(conn, iid, appellant, ruler, choice, day=None):
    """The mind lane's applier for 'appeal_answer' (and its rules fallback,
    choice None): the ruler's word on the appeal - the SAME `_resolve_appeal`
    the rules path calls (answer_appeal's door). A bargain that leaves the
    appellant still set against it asks the ruler again, else the rules
    finish it. -> {ok, choice, open, state}."""
    day = _today(conn) if day is None else int(day)

    def fn(inst, st):
        c = contract_of(inst)
        r = party(c, appellant) if c else None
        if r is None or r.get("appeal") != "open" \
                or r.get("appeal_to") != ruler \
                or c.get("state") not in (OPEN, SEALED):
            return {"ok": False}
        pick = choice if choice in APPEAL_CHOICES \
            else _npc_appeal_choice(conn, ruler, r, c, inst)
        _resolve_appeal(conn, inst, c, r, pick, ruler, day, st)
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        return {"ok": True, "choice": pick, "state": c["state"],
                "open": r.get("appeal") == "open"}
    got = dp.edit_instrument(conn, iid, fn) or {"ok": False}
    if got.get("ok") and got.get("open"):
        _reask_appeal(conn, iid, appellant, ruler, day)
    _bump_matters()
    return got


def _reask_appeal(conn, iid, appellant, ruler, day):
    """A bargain left the appeal open: the ruler is asked again (a new round),
    or - no model - the rules finish it."""
    def fn(inst, st):
        c = contract_of(inst)
        r = party(c, appellant) if c else None
        if r is None or r.get("appeal") != "open" \
                or c.get("state") not in (OPEN, SEALED):
            return None
        if _queue_appeal(conn, iid, r, ruler, day):
            return "asked"
        _appeal_by_rules(conn, inst, c, r, ruler, day, st)
        if c["state"] == OPEN:
            _try_bind(conn, inst, c, day, st)
        return "rules"
    dp.edit_instrument(conn, iid, fn)


def _build_appeal_answer(conn, entry, now):
    # PROMPT: non-betrothal contract kinds (concubinage / proposal)
    # settle via rules in _ask_mind until orchestrator adds prompt wording here.
    rl = _rl()
    from db import deeds
    p = entry["payload"]
    ruler, appellant = p["ruler"], p["appellant"]
    inst, c = _inst_of(conn, p["iid"])
    r = party(c, appellant) if c else None
    if r is None or r.get("appeal") != "open" or r.get("appeal_to") != ruler \
            or c.get("state") not in (OPEN, SEALED):
        return None
    if not rl.enriched(conn, ruler):
        lane_appeal(conn, p["iid"], appellant, ruler, None)
        return None
    nm = deeds.viewer_namer(conn, ruler)
    mine = appellant if r["role"] == "subject" else (r.get("for") or appellant)
    other = _intended(c, inst, r) or ""
    if r["role"] == "subject":
        facts = [f"{nm(appellant)} comes before you and begs that the match "
                 f"you made for them, to {nm(other)}, be given up."]
    else:
        facts = [f"{nm(appellant)}, parent of {nm(mine)}, comes before you "
                 f"and begs that the match you made for {nm(mine)}, to "
                 f"{nm(other)}, be given up."]
    fact = APPEAL_STANCE_FACT.get(r.get("stance"))
    if fact:
        facts.append(fact)
    facts.append("The match is already sealed; giving it up would break it."
                 if c.get("state") == SEALED else
                 "The match is not yet sealed; giving it up would withdraw it.")
    if int(r.get("appeal_seq") or 0):
        facts.append("You have already eased their terms once, and they are "
                     "still set against it.")
    people = [rl._feel_line(conn, ruler, appellant, nm(appellant),
                            "who appeals")]
    if mine != appellant:
        people.append(rl._feel_line(conn, ruler, mine, nm(mine),
                                    "whom the match concerns"))
    if other:
        people.append(rl._feel_line(conn, ruler, other, nm(other),
                                    "the other of the match"))
    house = _side_ruler(c, "theirs" if r["side"] == "ours" else "ours")
    if house and house not in (ruler, other):
        people.append(rl._feel_line(conn, ruler, house, nm(house),
                                    "who rules the other house"))
    first = FIRST_APPEAL.get(_npc_appeal_choice(conn, ruler, r, c, inst), "")
    acts = list(ACT_WORDS_APPEAL.items())
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, ruler)),
        ("WHAT HAS COME TO YOU", "\n".join(facts)),
        ("THE PEOPLE IN IT", "\n".join(people)),
        ("YOUR FIRST FEELING", first),
    ], [], acts)
    return {"system": rl.SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": "hold_firm"}


def _apply_appeal_answer(conn, entry, answer, live):
    p = entry["payload"]
    pick = answer["act"] if answer["act"] in APPEAL_CHOICES else None
    res = lane_appeal(conn, p["iid"], p["appellant"], p["ruler"], pick)
    res["line_shown"] = bool(res.get("ok") and pick and _rl().show_line(
        conn, live, p["ruler"], answer["line"]))
    return res


# ------------------------------------------------------------------- night

def lane_night(conn, night_id, cid, choice, day=None):
    """The mind lane's applier for 'night' (and its rules fallback, choice
    None): the soul's answer after the night. The lord's pair settles when
    both have answered (answer_night's own rule); two NPCs settle in
    nights_daily. -> {ok, answer}."""
    day = _today(conn) if day is None else int(day)
    rows = nights(conn)
    rec = next((n for n in rows if n["id"] == night_id), None)
    mind = ((rec or {}).get("mind") or {}).get(cid)
    if rec is None or not mind:
        return {"ok": False}
    rec["mind"].pop(cid, None)
    if not rec["mind"]:
        rec.pop("mind", None)
    if rec.get("state") != OPEN or rec["answers"].get(cid):
        _save_nights(conn, rows)
        return {"ok": False}
    if _tied_since(conn, rec, day):
        _save_nights(conn, rows)
        return {"ok": False}
    ans = {"again": "yes", "once_was_enough": "no"}.get(choice) \
        or mind.get("rules") or "no"
    rec["answers"][cid] = ans
    rec["by"][cid] = "mind" if choice in NIGHT_CHOICES else "rule"
    if len(rec["answers"]) == 2 and dp.player_id(conn) in (rec["a"], rec["b"]):
        _settle_night(conn, rec, day)
    _save_nights(conn, rows)
    return {"ok": True, "answer": ans}


def _build_night(conn, entry, now):
    rl = _rl()
    from db import deeds
    p = entry["payload"]
    cid, other = p["soul"], p["other"]
    rec = next((n for n in nights(conn) if n["id"] == p["night"]), None)
    if rec is None or rec.get("state") != OPEN \
            or not (rec.get("mind") or {}).get(cid):
        return None
    if not rl.enriched(conn, cid) or not _alive(conn, other):
        lane_night(conn, p["night"], cid, None)
        return None
    nm = deeds.viewer_namer(conn, cid)
    facts = [f"You have spent a night with {nm(other)}. Nothing binds the two "
             f"of you: you are not lovers, wed to one another, or promised."]
    people = [rl._feel_line(conn, cid, other, nm(other), "who shared the night")]
    for s in sorted(r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:MARRIED_TO]-(s:Character) "
                  "WHERE coalesce(s.is_dead, false) = false AND s.id <> $o "
                  "RETURN DISTINCT s.id", {"c": cid, "o": other})):
        facts.append(f"You are wed to {nm(s)}.")
        people.append(rl._feel_line(conn, cid, s, nm(s), "your spouse"))
    for lv in sorted(r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $c})-[:IS_LOVER]-(l:Character) "
                  "WHERE coalesce(l.is_dead, false) = false AND l.id <> $o "
                  "RETURN DISTINCT l.id", {"c": cid, "o": other})):
        facts.append(f"You already have a lover, {nm(lv)}.")
        people.append(rl._feel_line(conn, cid, lv, nm(lv), "your lover"))
    acts = list(ACT_WORDS_NIGHT.items())
    user = rl.compose([
        ("WHO YOU ARE", rl.who_you_are(conn, cid)),
        ("WHAT HAS COME TO YOU", "\n".join(facts)),
        ("THE PEOPLE IN IT", "\n".join(people)),
        ("YOUR FIRST FEELING", FIRST_NIGHT.get(
            rec["mind"][cid].get("rules"), "")),
    ], [], acts)
    return {"system": rl.SYSTEM, "user": user, "stances": [], "acts": acts,
            "nothing": ""}


def _apply_night(conn, entry, answer, live):
    p = entry["payload"]
    return lane_night(conn, p["night"], p["soul"],
                      answer["act"] if answer["act"] in NIGHT_CHOICES else None)


# ------------------------------------------------------- the rules fallback

def strike_rules(conn, kind, payload, day=None):
    """The RULES answer of a queued decision, struck now (reaction_lane's
    on_stale; also the builders' give-up). Idempotent."""
    if kind == "proposal":
        return lane_proposal(conn, payload["iid"], None, day)
    if kind == "service_proposal":
        return lane_service_proposal(conn, payload["iid"], None, day)
    if kind == "conversion_proposal":
        return lane_conversion_proposal(conn, payload["iid"], None, day)
    if kind == "contract_answer":
        return lane_contract_answer(conn, payload["iid"], payload["cid"],
                                    None, "", day)
    if kind == "appeal_answer":
        return lane_appeal(conn, payload["iid"], payload["appellant"],
                           payload["ruler"], None, day)
    if kind == "night":
        return lane_night(conn, payload["night"], payload["soul"], None, day)
    return {"ok": False}


def _lane_backstop(conn, inst, c, day, st):
    """A mind marker older than LANE_BACKSTOP_DAYS (a queue lost on a reload,
    a model that never came): the rules answer, struck inside the day's own
    step. Nothing waits on the lane forever."""
    for r in list(c["parties"]):
        m = r.get("mind")
        if not m or int(day) - int(m.get("day") or 0) < LANE_BACKSTOP_DAYS:
            continue
        kind = m.get("kind")
        if kind == "proposal":
            _settle_proposal(conn, inst, c, r, None, day, st)
        elif kind == "service_proposal":
            _settle_service(conn, inst, c, r, None, day, st)
        elif kind == "conversion_proposal":
            _settle_conversion(conn, inst, c, r, None, day, st)
        elif kind == "contract_answer":
            r.pop("mind", None)
            if not r.get("answered") and r.get("appeal") != "open":
                _answer_by_rules(conn, inst, c, r, day, st, m.get("back"))
        elif kind == "appeal_answer":
            r.pop("mind", None)
            ruler = m.get("ruler") or r.get("appeal_to") or ""
            if r.get("appeal") == "open" and ruler:
                _appeal_by_rules(conn, inst, c, r, ruler, day, st)
        else:
            r.pop("mind", None)


def _on_stale(kind):
    def stale(conn, entry, now):
        strike_rules(conn, kind, entry["payload"], int(now) // 1440)
    return stale


def _register_kinds():
    rl = _rl()
    rl.register("proposal", _build_proposal, _apply_proposal,
                key=lambda p: p["iid"], on_stale=_on_stale("proposal"))
    rl.register("service_proposal", _build_service_proposal, _apply_service_proposal,
                key=lambda p: p["iid"], on_stale=_on_stale("service_proposal"))
    rl.register("conversion_proposal", _build_conversion_proposal, _apply_conversion_proposal,
                key=lambda p: p["iid"], on_stale=_on_stale("conversion_proposal"),
                rules_if_silent=True)
    rl.register("contract_answer", _build_contract_answer,
                _apply_contract_answer,
                key=lambda p: f"{p['iid']}|{p['cid']}",
                speaks=("accept", "appeal"),
                on_stale=_on_stale("contract_answer"))
    rl.register("appeal_answer", _build_appeal_answer, _apply_appeal_answer,
                key=lambda p: f"{p['iid']}|{p['appellant']}|{p['seq']}",
                speaks=("hold_firm", "relent", "bargain"),
                on_stale=_on_stale("appeal_answer"))
    rl.register("night", _build_night, _apply_night,
                key=lambda p: f"{p['night']}|{p['soul']}",
                on_stale=_on_stale("night"))


_register_kinds()
