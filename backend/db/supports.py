"""
supports.py - the glad side of a deed, made to matter (Realm Statecraft 1.8).

The foundation lives in deeds.py (the `beneficiary` role, the signed
`stake_of`, `react`, `witness_choice`). This module is the rest of the design:

  * THE GIFT. Coin that passes from one soul to another as a favour
    (dialogue_actions._give_gold, the ONE coin door: the player's `give` chip
    once the soul has ACCEPTED it - handshake._settle_gift - and an NPC's give
    act) is recorded as a `gift` deed (family "favour": no crime, not
    shameful). A carried thing handed over the same way (the player's
    `give_item` chip, accepted) is the same deed with the item's name for its
    fact (note_gift's `item_name`) - never a second gift system.
    A gift of at least GIFT_MIN_PENCE from a soul with an
    UNPUNISHED crime deed makes the receiver a BENEFICIARY of that deed - the
    giver's most recent such deed, one per gift. This is how a skimming
    steward feeds the chamberlain and the chaplain.
  * COMPURGATION (justice_engine.oath_answer / oath_candidates): a living
    beneficiary of the deed on trial swears for the accused, first, unless he
    is Honest.
  * THE AUDIT (finance_audit.resolve_audits): support_mod from the supporters
    the auditor owes; an auditor who is himself a beneficiary finds nothing.
  * THE COUNCIL (council_division.supporter_cast): a councillor who is a
    beneficiary of the officer's crime deeds votes against dismissing him.

Nothing here writes inside a transaction and nothing here calls an LLM.
"""
from db import deeds, pass_memo

# A gift is a favour worth a supporter at 12d: a day's wage of the 1066 low
# household rank is 10d (finance_model.WAGE_BY_RANK["low"]) and a skilled
# man's 20d; 12d is a day's keep and a little over - more than a trifle, less
# than a bribe. Fixed rather than per-station so the rule reads the same for a
# steward and a lord.
GIFT_MIN_PENCE = 12

# The audit: each supporter the auditor owes bends the margin by this much.
# The audit's slope is 0.04 a point, so one supporter costs the lord 24
# points of win chance, two or three leave only the 5% floor on an even
# match (and still a real chance for a gifted auditor).
SUPPORT_STEP = 6
# An auditor "owes" a supporter whose OPINION_OF he holds at or over this
# (finance_audit.AUDIT_FOND_SCORE's number), or who is his kin.
OWES_SCORE = 40
# The council: a supporter who holds the LORD this dear votes as he pleases.
LORD_LOYAL_SCORE = 60


def _rows(conn, q, p=None):
    return deeds._rows(conn, q, p)


def _traits(conn, cid):
    row = deeds._one(conn, "MATCH (c:Character {id: $c}) RETURN "
                           "c.visible_traits, c.hidden_traits", {"c": cid})
    if not row:
        return set()
    return set((row[0] or []) + (row[1] or []))


def is_honest(conn, cid):
    return "Honest" in _traits(conn, cid)


def _opinion(conn, a, b):
    row = deeds._one(conn, "MATCH (x:Character {id: $a})-[o:OPINION_OF]->"
                           "(y:Character {id: $b}) RETURN o.score",
                     {"a": a, "b": b})
    return int(row[0] or 0) if row else 0


def _is_kin(conn, a, b):
    return bool(deeds._one(
        conn, "MATCH (x:Character {id: $a})-"
              "[:IS_PARENT_OF|IS_CHILD_OF|MARRIED_TO]-(y:Character {id: $b}) "
              "RETURN y.id", {"a": a, "b": b}))


def _alive(conn, cid):
    row = deeds._one(conn, "MATCH (c:Character {id: $c}) "
                           "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


@pass_memo.memo("supports.living_ben", r"INVOLVED_IN|is_dead")
def living_beneficiaries(conn, deed_id):
    """The deed's beneficiaries who are alive, by id."""
    bens = deeds.beneficiaries(conn, deed_id)
    if not bens:
        return []
    alive = {r[0] for r in _rows(
        conn,
        "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
        "RETURN c.id",
        {"ids": sorted(set(bens))},
    )}
    return sorted(c for c in bens if c in alive)


def stands_with(conn, deed, cid, inv=None):
    """Does beneficiary `cid` stand WITH the deed's doers - is he their
    SUPPORTER, not merely glad of what the deed did? The friend's terms the
    oath rail settled in the matters epic (justice_engine._glad_swears,
    A3.9), for every reader that counts supporters: never the victim or his
    close kin; never one who thinks ill of a doer; and a soul who gains only
    by the VICTIM's harm (his rival - GLAD_RULES / the catalogue's
    'victim_rivals': a murder's, a slander's, an assault's) only when he is
    fond of the doer (deeds.ABET_FOND_FLOOR). The gift-taker (the steward
    feeding the chaplain) still stands with him (Argon P1 review: an
    assault's glad rivals counted as the assailant's council party)."""
    try:
        victim = deed.get("victim_id") or ""
        if victim and (cid == victim or deeds._kin(conn, cid, victim)):
            return False
        if inv is None:
            inv = deeds.involved(conn, deed["id"])
        doers = sorted({c for c, r in inv if r in ("actor", "partner")
                        and c != cid})
        ops = [_opinion(conn, cid, d) for d in doers]
        if any(o < 0 for o in ops):
            return False
        if victim and deeds._rivals(conn, cid, victim):
            return bool(ops) and max(ops) >= deeds.ABET_FOND_FLOOR
        return True
    except Exception as exc:
        print(f"[supports] stands_with {cid} skipped: {exc}")
        return False


def supporters(conn, deed_id):
    """The deed's living beneficiaries who STAND WITH its doers (stands_with):
    the council's party for an officer, the voices against pressing it."""
    bens = living_beneficiaries(conn, deed_id)
    if not bens:
        return []
    deed = deeds.get(conn, deed_id)
    if not deed:
        return []
    inv = deeds.involved(conn, deed_id)
    return [b for b in bens if stands_with(conn, deed, b, inv)]


# ---------------------------------------------------------------------------
# The gift
# ---------------------------------------------------------------------------

def live_crime_deed(conn, cid):
    """The soul's most recent UNPUNISHED crime deed he DID (actor), or None.
    Unpunished = no doom written and not absolved. A deed the giver is only
    glad of does not count."""
    row = deeds._one(
        conn, "MATCH (s:Character {id: $s})-[:INVOLVED_IN {role: 'actor'}]->"
              "(d:Deed) WHERE d.crime_key <> '' AND coalesce(d.punishment, '') = '' "
              "AND coalesce(d.absolved, false) = false "
              "RETURN d.id, d.victim_id ORDER BY d.minute DESC, d.id DESC",
        {"s": cid})
    return {"id": row[0], "victim_id": row[1] or ""} if row else None


def _is_toll_keeper(conn, cid):
    try:
        res = conn.execute("MATCH (c:Character {id: $c}) RETURN c.roles",
                           {"c": cid})
        if res.has_next():
            return "Toll Keeper" in (res.get_next()[0] or [])
    except Exception:
        pass
    return False


def note_gift(conn, giver, receiver, pence, place_id="", minute=None,
              item_name="", extra_facts=(), item_id=""):
    """Coin passed as a favour. Records the `gift` deed (the receiver its
    beneficiary) and, at GIFT_MIN_PENCE or over, makes the receiver a
    beneficiary of the giver's latest unpunished crime deed. Called AFTER the
    coin has moved and committed. -> {gift: deed id|None, supports: deed
    id|None}; never raises.

    `item_name`: a carried THING handed over instead of coin (the player's
    give_item chip, taken). The same deed, its fact `item:<name>`; there is no
    sum to measure, so the change-not-a-favour threshold does not apply (a
    ring is a gift at any price) and the receiver is made a beneficiary of the
    giver's crime exactly as a coin of GIFT_MIN_PENCE would.

    `pence` with an `item_name` is the thing's VALUE (not coin that moved): it reaches the
    visit ledger (visits.on_gift) so a host reads what a gift was worth; the deed's own fact
    stays `item:<name>`. `extra_facts`: more facts for the deed (the jeweller:
    `engraved_cid:<receiver>` when a ring is engraved with the receiver's own name -
    deeds.severity_factor doubles such a gift's weight).

    `item_id`: the carried thing's own id. Two things that share a display name (a plain silver ring
    and an engraved one, one for each hand) handed over in one minute are two deeds: the deed id
    is keyed on the id, the NAME only when no id is given."""
    out = {"gift": None, "supports": None}
    try:
        pence = int(pence or 0)
        # a comma is the facts' separator: "a gold ring, engraved with a name" must stay ONE fact
        item_name = str(item_name or "").replace(",", "").strip()
        if not (giver and receiver) or giver == receiver or (pence <= 0 and not item_name):
            return out
        # Below the threshold a coin is change, not a favour: no deed (the
        # Deed store records what matters - a busy hall's small coin would
        # flood it).
        if not item_name and pence < GIFT_MIN_PENCE:
            return out
        # A toll paid to its keeper is a due, not a favour (_give_gold is
        # also the toll bar's coin door - travel_api.note_toll_turn).
        if _is_toll_keeper(conn, receiver):
            return out
        if minute is None:
            minute = deeds._now(conn)
        out["gift"] = deeds.record(
            conn, "gift", giver, beneficiary_ids=[receiver],
            place_id=place_id or "", minute=minute, crime_key="",
            # the RECEIVER is in the id: two gifts of one minute to two souls are two deeds (the
            # beneficiary is not a "soul" of live_id, so a ring engraved with her name was lost
            # to a coin given the same minute to another)
            # ...and WHAT is in it: a coin and an engraved ring (or two things) handed over in one
            # minute are separate deeds - record() is check-before-create, so a shared id dropped
            # the second one's facts (engraved_cid, the doubled weight) - review 2026-11-12.
            deed_id=deeds.live_id(
                "gift", [giver, receiver, f"item:{item_id or item_name}" if item_name else "coin"],
                minute, place_id or ""),
            facts=[f"item:{item_name}" if item_name else f"pence:{pence}"]
            + [str(f) for f in (extra_facts or ())],
            origin="play",
            text=("a gift made by hand" if item_name
                  else "a gift of coin made by hand"))
        try:
            from db import visits as _visits_gf
            _visits_gf.on_gift(conn, giver, receiver, pence, item_name)
        except Exception as _vx:
            print(f"[supports] visit ledger skipped: {_vx}")
        # The receiver KNOWS he was given coin (record() makes only the doers
        # knowers): without this the glad react never ran and the gift moved
        # no regard (matters epic A3.3). queue=False - a gift taken is no
        # witness turn. He does NOT learn the crime the coin came from.
        if out["gift"]:
            deeds.learn(conn, receiver, out["gift"], "saw", minute,
                        queue=False)
        crime = live_crime_deed(conn, giver)
        # the wronged never become the glad: a gift to the victim buys no
        # beneficiary of his own wrong
        if not crime or crime["victim_id"] == receiver:
            return out
        if receiver in deeds.beneficiaries(conn, crime["id"]) \
                or any(c == receiver and r in ("actor", "partner")
                       for c, r in deeds.involved(conn, crime["id"])):
            out["supports"] = crime["id"]
            return out
        deeds.add_beneficiary(conn, crime["id"], receiver)
        out["supports"] = crime["id"]
    except Exception as exc:
        print(f"[supports] gift {giver}->{receiver} skipped: {exc}")
    return out


# ---------------------------------------------------------------------------
# The audit
# ---------------------------------------------------------------------------

def audit_support(conn, auditor, steward, deed_ids):
    """(support_mod, crooked) for an audit of `steward` over `deed_ids` (his
    skim deeds). Every DISTINCT living beneficiary of those deeds, other than
    the steward himself, whom the auditor owes (opinion of him >= OWES_SCORE,
    or kin) adds SUPPORT_STEP. crooked = the auditor is himself a beneficiary:
    his audit finds nothing."""
    bens = set()
    for did in deed_ids:
        bens.update(living_beneficiaries(conn, did))
    bens.discard(steward)
    if auditor in bens:
        return 0, True
    mod = 0
    for b in sorted(bens):
        if _opinion(conn, auditor, b) >= OWES_SCORE or _is_kin(conn, auditor, b):
            mod += SUPPORT_STEP
    return mod, False


# ---------------------------------------------------------------------------
# The council
# ---------------------------------------------------------------------------

def supports_officer(conn, voter, officer, deed_ids, lord):
    """True when `voter` is a living beneficiary of any of the officer's
    crime deeds and does not hold the lord as dear as LORD_LOYAL_SCORE (a
    councillor that fond of his lord votes as the table moves him)."""
    if not voter or voter == officer or not deed_ids:
        return False
    # a beneficiary who does not stand with him (a rival glad only of the
    # victim's harm) is no supporter (stands_with)
    if not any(voter in deeds.beneficiaries(conn, d)
               and stands_with(conn, deeds.get(conn, d) or {"id": d}, voter)
               for d in deed_ids):
        return False
    if lord and _opinion(conn, voter, lord) >= LORD_LOYAL_SCORE:
        return False
    return True
