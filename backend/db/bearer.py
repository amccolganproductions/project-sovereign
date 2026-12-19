"""
bearer - news reaches the lord by a bearer, not by his docket (bug inbox 11-03).

The user: "these items are appearing in my docket without people actually
talking to me about it", and "most of these should only be letters... he
should only get something that's really pressing come to him in person".

A DELIVERY HOLD keeps a matter's card out of the lord's DOCKET VIEW until the
word of it has reached him: the officer's digest letter (or the matter's own
letter, or the petitioner's letter) is OPENED, a walk-up delivers it, or a
sitting hears it. The hold lives in ONE small JSON (`matters_state["bearer"]`,
written outside any transaction, bounded) and gates NOTHING but the view:
matters.docket / matters.summary / GET /api/matters. The engines, the deadline
clocks (geld auto-collect, loan grace, the moot's lapse, sanctuary), the
council's own fiscal matter and the court read the matters directly - the
officers are at the table. A matter with no hold behaves exactly as it always
did, so an old world, an untouched kind and a probe are unchanged.

HOW A HOLD IS MADE
  * A matter that already has its OWN letter (the king's geld writ, a loan
    demand) is claimed by that letter's minting site (`claim`).
  * Every other held kind is gathered by `sweep` - run from the pulse and the
    docket window, never from a read - into ONE letter per officer per day
    (the officer digest), written by the model through word.py's draft lane.
    No usable officer, no hold: the card shows as it always did (better seen
    than lost).
  * A petition (redress, debt, advancement, officer, manor_grant) is held on
    the petitioner's own letter (`petition_letter`, called by
    petitions.open_petition).
  * Statecraft papers and blackmail demands already join the docket only when
    their letter is opened (diplomacy.inst_known, blackmail.on_letter); they
    need no hold. witnessed_deed, reported_deed, motions, a grievance (the page
    brings it in person) and a hall case are never held (his own eyes, a
    bearer already, the table).
  * PRESSING things come IN PERSON (route 'walk'): a riot (the steward, else
    the marshal) and the chancellor's audit finding (skim_found) are held out
    of the docket until their walk-up (db/finance_elbow.py) is delivered, the
    door is sealed, or WALK_HOLD_MIN passes.

HOW A HOLD ENDS
  * the lord opens the letter (post_api.read_letter -> release_letter), or the
    sweep sees it read some other way;
  * a walk-up delivers the matter (finance_elbow, main's arrival hook);
  * a sitting hears it (matters.pick_for_chair, moot_session.call_the_moot);
  * its letter is gone, or the matter is past its due day, or 21 days passed.

Nothing here speaks for anyone: the digest and the petition are written by the
model (word.LETTER_PURPOSES), or wait.
"""
import json

# kind -> the office whose digest carries it (a kind not here is never held)
DIGEST_OFFICE = {}
for _office, _kinds in {
    "steward": ("steward_ask", "arrears", "dearth", "stalled_work", "wreck",
                "loan_due", "loan_missed", "geld"),
    "marshal": ("marshal_ask", "knight_commend", "knight_hedge", "knight_post",
                "knight_retire", "knight_squire", "knight_raise", "banditry",
                "unrest"),
    "chancellor": ("envoy_suggest", "claim_found", "claim", "independence",
                   "faith_policy", "succession", "feud", "post_handoff"),
    "spymaster": ("spy_suggest",),
    "reeve": ("charge_against_you", "wergild", "sanctuary",
              "prisoner", "sentence"),
}.items():
    for _k in _kinds:
        DIGEST_OFFICE[_k] = _office

# the kinds that come IN PERSON (route 'walk'): kind -> offices that may carry it,
# first living one first. skim_found is the chancellor's audit finding, told by his
# own walk-up (finance_elbow.pending_ask)
WALK_KINDS = {"riot": ("steward", "marshal"), "skim_found": ("chancellor",)}
# every kind a hold may stand on (a hold whose matter has become another kind -
# a pressed grievance turns hall_case - is let go)
HELD_KINDS = frozenset(DIGEST_OFFICE) | frozenset(WALK_KINDS) | {
    "petition",
    # a visit proposed to the lord by letter (db/visits.py): held on that
    # letter until he opens it, like a petition
    "visit_proposal", "visit_invite",
    # a town's Michaelmas choosing of its reeve, told in the head's own letter
    # (db/reeve_choosing.py): held on that letter like a petition
    "reeve_choice"}
# The opening pace (db/opening_pace.py, user 11-24): a day-one hall case or reported deed that is
# not the opening hook's own stays out of the Matters list and badge (route 'pace') until the word
# that carries it reaches the lord (word._learn_reported_deed), a sitting hears it, or the pace ends.
# Its record is untouched: it still says day one.
PACE_KINDS = frozenset({"hall_case", "reported_deed"})     # NOT in HELD_KINDS: a letter hold on a
# matter that has become a hall case is still let go (bearer_docket_probe I6)
YOUNG_WORLD_DAYS = 45      # bf1107 G-SPAN-2: a world this young is not 'old': its first sweep holds
WALK_HOLD_MIN = 360         # six game hours, the elbow holds' own bound
EVENING_MIN = 17 * 60       # an officer writes his day's digest in the evening

# the matters whose own letter carries them (claimed by the minting site)
OWN_LETTER_KINDS = ("geld", "loan_missed")
# the petitions that come as the petitioner's own letter
LETTER_PETITIONS = ("redress", "debt", "advancement", "officer", "manor_grant", "liberty")

# the roles a soul may hold to stand for an office
OFFICE_ROLES = {
    "steward": ("steward", "seneschal"),
    "marshal": ("marshal",),
    "chancellor": ("chancellor",),
    "spymaster": ("spymaster",),
    "reeve": ("reeve", "gaoler", "bailiff"),
}
# who writes when the proper officer cannot: chancellor, steward, marshal, then
# any other soul of the household table
FALLBACK_ORDER = ("chancellor", "steward", "marshal")
HOLD_MAX_DAYS = 21          # a hold never outlives this: better seen than lost
CLAIM_FRESH_DAYS = 3        # an own-letter claim older than this is another matter's
SEEN_ABSENT_DAYS = 3        # a matter gone this long may be news again
BOUND = 200                 # a safety bound on every map

_EMPTY = {"init": 0, "holds": {}, "seen": {}, "claims": {}, "digests": {}}


# ----------------------------------------------------------------- state

def _m():
    from db import matters
    return matters


def _load(conn):
    raw = _m().load_matters_state(conn).get("bearer")
    b = {k: (dict(v) if isinstance(v, dict) else v) for k, v in _EMPTY.items()}
    if isinstance(raw, dict):
        for k in ("holds", "seen", "claims", "digests"):
            if isinstance(raw.get(k), dict):
                b[k] = dict(raw[k])
        try:
            b["init"] = int(raw.get("init") or 0)
        except Exception:
            b["init"] = 0
    return b


def _save(conn, b):
    """ONE short write outside any transaction (a rolled-back big string wedges
    the row): the maps are bounded here. Bumps BEARER's own epoch (the filtered
    views key their caches on it) - NOT matters' epoch: the raw docket is
    unchanged by a hold, so a pulse that changes holds builds it once."""
    for k in ("holds", "seen", "claims", "digests"):
        if len(b[k]) > BOUND:
            keep = sorted(b[k].items(), key=lambda kv: str(kv[1]))[-BOUND:]
            b[k] = dict(keep)
    mt = _m()
    ms = mt.load_matters_state(conn)
    ms["bearer"] = b
    mt.save_matters_state(conn, ms)
    _WALK_NEXT[0] = None
    _bump()


_EPOCH = [0]
_WALK_NEXT = [None]         # earliest walk-hold lapse (None: unread)


def _bump():
    _EPOCH[0] += 1


def epoch():
    return _EPOCH[0]


def _today(conn):
    try:
        return int(_m()._today(conn))
    except Exception:
        return 0


def _now_min(conn):
    """Absolute game minute (the post's and the elbow's own clock)."""
    try:
        from db import post_engine as pe
        return int(pe._now_abs(conn))
    except Exception:
        return _today(conn) * 1440


# ---------------------------------------------- a suggested soul's name is told

SUGGEST_KINDS = ("envoy_suggest", "spy_suggest")


def _suggested_cid(conn, matter_id):
    """The candidate a suggestion card names, '' for any other matter. The ids
    are `spy_suggest:<cid>` and `envoy_suggest:<suggestion id>` (matters.py)."""
    mid = str(matter_id or "")
    if mid.startswith("spy_suggest:"):
        return mid.split(":", 1)[1]
    if mid.startswith("envoy_suggest:"):
        try:
            from db import diplomacy
            sug = (diplomacy.load_state(conn).get("chancellor_envoy") or {}).get("open")
            if isinstance(sug, dict) and sug.get("id") == mid.split(":", 1)[1]:
                return str(sug.get("candidate_cid") or "")
        except Exception as exc:
            print(f"[bearer] suggestion candidate unread: {exc}")
    return ""


def teach_suggested(conn, matter_ids):
    """The lord LEARNS of a suggestion card (its hold released, or no hold at
    all): the officer's named soul becomes known by NAME ('told'; HAS_MET never -
    the lord has not met him). Minted-time teaching leaked the name into the
    Known Circle before the officer had spoken (bf1104 review: omniscience).
    Idempotent, never raises, never inside a transaction."""
    try:
        ids = [i for i in matter_ids or () if str(i).startswith(("spy_suggest:", "envoy_suggest:"))]
        # the town's choosing: the letter named the head it chose and the one it set aside
        for i in matter_ids or ():
            if str(i).startswith("reeve_choice:"):
                from db import reeve_choosing
                reeve_choosing.teach_names(conn, str(i))
        if not ids:
            return 0
        from db import name_knowledge
        pid = _m().player_id(conn)
        now = _now_min(conn)
        n = 0
        for mid in ids:
            cid = _suggested_cid(conn, mid)
            if cid and pid and name_knowledge.ensure_knows_name(conn, pid, cid, "told", now):
                n += 1
        return n
    except Exception as exc:
        print(f"[bearer] suggested name not taught: {exc}")
        return 0


# ------------------------------------------------------------- the four calls

def hold(conn, matter_id, route, bearer_cid, letter_id="", day=None):
    """Hold `matter_id` out of the docket view until its word reaches the lord.
    route: 'letter' (an officer/own/petition letter) or 'walk' (a walk-up)."""
    if not matter_id:
        return False
    b = _load(conn)
    day = _today(conn) if day is None else int(day)
    b["holds"][str(matter_id)] = {"route": str(route or "letter"),
                                  "by": str(bearer_cid or ""),
                                  "letter": str(letter_id or ""), "day": day}
    b["seen"][str(matter_id)] = day
    _save(conn, b)
    return True


def release(conn, matter_id):
    """The word reached the lord: the card joins his docket. -> True if a hold went."""
    b = _load(conn)
    if str(matter_id) not in b["holds"]:
        return False
    b["holds"].pop(str(matter_id), None)
    _save(conn, b)
    teach_suggested(conn, [matter_id])
    return True


def release_many(conn, matter_ids):
    ids = {str(i) for i in matter_ids or () if i}
    b = _load(conn)
    gone = [i for i in ids if i in b["holds"]]
    if not gone:
        return 0
    for i in gone:
        b["holds"].pop(i, None)
    _save(conn, b)
    teach_suggested(conn, gone)
    return len(gone)


def release_paced(conn, matter_ids):
    """Its paced bearer told the lord: only a hold of route 'pace' goes. Every id told is also
    marked SEEN, so a card that was not yet on the docket when it was told (its deed unknown to
    him until now) is never pace-held afresh on the next sweep."""
    ids = {str(i) for i in matter_ids or () if i}
    b = _load(conn)
    gone = [i for i in ids if (b["holds"].get(i) or {}).get("route") == "pace"]
    for i in gone:
        b["holds"].pop(i, None)
    fresh = [i for i in ids if i not in b["seen"]]
    for i in fresh:
        b["seen"][i] = _today(conn)
    if gone or fresh:
        _save(conn, b)
    return len(gone)


def release_deed(conn, deed_id):
    """The lord has been TOLD of this deed in play (a parley 'tell', idle gossip, a word, a
    sitting): its pace-held card AND the hall case that carries it join the docket, seen
    (R3-P8). The one place a deed learnt by the player releases the opening pace."""
    if not deed_id:
        return 0
    ids = [f"deed:{deed_id}"]
    try:
        rs = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.id ORDER BY k.id",
                          {"d": deed_id})
        while rs.has_next():
            ids.append(f"case:{rs.get_next()[0]}")
    except Exception as exc:
        print(f"[bearer] cases of a told deed unread: {exc}")
    return release_paced(conn, ids)


def release_letter(conn, letter_id):
    """The lord opened a letter: every card held on it joins his docket."""
    if not letter_id:
        return 0
    b = _load(conn)
    gone = [i for i, h in b["holds"].items() if h.get("letter") == letter_id]
    if not gone:
        return 0
    for i in gone:
        b["holds"].pop(i, None)
    _save(conn, b)
    teach_suggested(conn, gone)
    return len(gone)


def held_ids(conn):
    """The set of held matter ids - ONE read."""
    return set(_load(conn)["holds"])


def is_held(conn, matter_id):
    return str(matter_id) in _load(conn)["holds"]


def mark_seen(conn, matter_id):
    """A matter the lord was told of in person (a walk-up): it is not news to
    the next sweep and gets no digest line."""
    b = _load(conn)
    b["seen"][str(matter_id)] = _today(conn)
    _save(conn, b)


def claim(conn, key, letter_id):
    """A minting site records the letter that carries a matter of its own
    ('geld', 'loan_missed:<loan key>'); the next sweep holds the matter on it."""
    if not key or not letter_id:
        return False
    b = _load(conn)
    b["claims"][str(key)] = {"letter": str(letter_id), "day": _today(conn)}
    _save(conn, b)
    return True


def walk_holds(conn):
    """{matter id: hold} of the holds that wait on a walk-up."""
    return {i: dict(h) for i, h in _load(conn)["holds"].items()
            if h.get("route") == "walk"}


def lapse_walks(conn, now_min):
    """A walk-up that never came lets its card go after WALK_HOLD_MIN (the
    elbow holds' own bound). Cheap: one memo, no read until one is due.
    -> how many were released."""
    now_min = int(now_min)
    nxt = _WALK_NEXT[0]
    if nxt is not None and now_min < nxt:
        return 0
    b = _load(conn)
    due = [i for i, h in b["holds"].items() if h.get("route") == "walk"
           and now_min >= int(h.get("until_min") or 0)]
    from db import opening_pace
    carried = opening_pace.carry_to(conn, now_min, WALK_HOLD_MIN) if due else None
    if carried is not None:
        for i in due:             # gated out on a spent day, not forgotten: the walk is carried on
            b["holds"][i]["until_min"] = carried
        _save(conn, b)
        due = []
    for i in due:
        b["holds"].pop(i, None)
    if due:
        _save(conn, b)
    rest = [int(h.get("until_min") or 0) for h in b["holds"].values()
            if h.get("route") == "walk"]
    _WALK_NEXT[0] = min(rest) if rest else 10 ** 12
    return len(due)


def visible(conn, matters):
    """The docket VIEW: `matters` less the held ones. Never writes."""
    try:
        held = held_ids(conn)
    except Exception as exc:
        print(f"[bearer] hold read skipped (nothing withheld): {exc}")
        return matters
    if not held:
        return matters
    return [m for m in matters if m.get("id") not in held]


# ------------------------------------------------------------ the officers

def _alive_adult(conn, cid):
    try:
        row = conn.execute("MATCH (c:Character {id: $c}) RETURN "
                           "coalesce(c.is_dead, false), c.dob", {"c": cid})
        if not row.has_next():
            return False
        r = row.get_next()
        if r[0]:
            return False
    except Exception:
        return False
    try:
        from db import dungeon
        if dungeon.edge_of(conn, cid):
            return False                       # a prisoner writes no digest
    except Exception:
        pass
    return True


def _council(conn, pid):
    """[(cid, [roles lower])] of the lord's household table, ordered by id."""
    out = []
    res = conn.execute("MATCH (c:Character) WHERE c.council_of = $p "
                       "RETURN c.id, c.roles ORDER BY c.id", {"p": pid})
    while res.has_next():
        r = res.get_next()
        out.append((r[0], [str(x).strip().lower() for x in (r[1] or [])]))
    return out


def _words(office):
    return OFFICE_ROLES.get(office, (office,))


def officer_of(conn, pid, office):
    """The cid of the living, free soul (never the lord) who holds `office` at
    the lord's table, else ''."""
    try:
        table = _council(conn, pid)
    except Exception as exc:
        print(f"[bearer] table read skipped: {exc}")
        return ""
    for cid, roles in table:
        if cid != pid and any(w in roles for w in _words(office))                 and _alive_adult(conn, cid):
            return cid
    return ""


def lord_holds(conn, pid, office):
    """Does the LORD hold this office himself (his own roles, or his own seat at
    his table)? His matters of it are his own business: nobody writes him of
    what he does himself, and nobody walks up to him with it."""
    words = _words(office)
    try:
        res = conn.execute("MATCH (c:Character {id: $c}) RETURN c.roles", {"c": pid})
        if res.has_next():
            roles = [str(x).strip().lower() for x in (res.get_next()[0] or [])]
            if any(w in roles for w in words):
                return True
    except Exception as exc:
        print(f"[bearer] lord roles read skipped: {exc}")
    try:
        for cid, roles in _council(conn, pid):
            if cid == pid and any(w in roles for w in words):
                return True
    except Exception:
        pass
    return False


def pick_bearer(conn, pid, office):
    """(cid, the office word he writes under) or None. The proper officer, else
    chancellor -> steward -> marshal, else any other soul of the table; none
    usable (vacant, dead, captive, or the lord himself) -> None: no hold."""
    try:
        table = _council(conn, pid)
    except Exception as exc:
        print(f"[bearer] table read skipped: {exc}")
        return None
    order = [office] + [o for o in FALLBACK_ORDER if o != office]
    for o in order:
        words = OFFICE_ROLES.get(o, (o,))
        for cid, roles in table:
            if cid != pid and any(w in roles for w in words) \
                    and _alive_adult(conn, cid):
                return cid, o
    for cid, roles in table:
        if cid != pid and roles and _alive_adult(conn, cid):
            return cid, next((r for r in roles if r not in ("player",)), "household")
    return None


# ------------------------------------------------------------------- facts

def matter_fact(m):
    """One factual line for a matter: its card line, its lede, its due day."""
    mt = _m()
    line = str(m.get("line") or "").strip().rstrip(".")
    lede = str(m.get("lede") or "").strip()
    text = line
    if lede and lede.lower().rstrip(".") != line.lower():
        text = f"{line}. {lede.rstrip('.')}" if line else lede.rstrip(".")
    due = int(m.get("due_day") or 0)
    if due:
        text += f". It falls due on {mt._date_words(due)}"
    return text.strip().rstrip(".") + "."


# ------------------------------------------------------------- the letters

def route_to_lord(conn, letter, pid):
    """Address a queued letter to where the lord actually IS: the keep he is
    lodged at when he is away (and not on the road), else his seat. Called at the
    mint and again when the model has written it (a digest waits for the
    evening, and he may have ridden on since). -> True if the address moved."""
    try:
        if letter is None or letter.get("state") != "queued":
            return False
        from db import word
        here = word.lord_place(conn, pid)
        seat = word.seat_of(conn, pid)
        if not here or not seat:
            return False
        want = seat if (here == seat or word._lord_travelling(conn, pid)) else here
        if letter.get("to_place") == want:
            return False
        from db import post_engine as pe
        letter["to_place"] = want
        pe.save_letter(conn, letter)
        return True
    except Exception as exc:
        print(f"[bearer] letter routing skipped: {exc}")
        return False


def _letter_to_lord(conn, sender, pid, purpose, facts, extra=None):
    """Mint a held, soul-voiced letter to the lord (word.py's draft lane).
    -> letter id or None. Under NO_LLM the plain marker body stands in at once."""
    from db import post_engine as pe
    draft = {"purpose": purpose, "facts": list(facts), "deliver": ""}
    draft.update(extra or {})
    lid = pe.create_letter(conn, sender, pid, "", intent="news", signed=True,
                           origin="instrument", draft=draft)
    if not lid:
        return None
    route_to_lord(conn, pe.load_letter(conn, lid), pid)
    return lid


def render_digest_letter(conn, pid, facts, word_event_ids=(), now_min=None):
    """The steward's account of render day, written to a lord who was never in his keep that
    day (db/render_day.py at the hall's close). An officer_digest by the steward, written at
    once (the day is over), routed to where he is (route_to_lord). `word_event_ids` are the
    morning's household words folded into it: the letter carries them, so reading it teaches
    what the telling would (a skim's deed). -> letter id or None (no steward, no post)."""
    try:
        picked = pick_bearer(conn, pid, "steward")
        if picked is None or not facts:
            return None
        sender, office = picked
        now = _now_min(conn) if now_min is None else int(now_min)
        lid = _letter_to_lord(conn, sender, pid, "officer_digest", list(facts),
                              {"office": office, "write_after": now})
        if lid and word_event_ids:
            from db import post_engine as pe
            letter = pe.load_letter(conn, lid)
            if letter is not None:
                letter["word_events"] = list(word_event_ids)
                pe.save_letter(conn, letter)
        return lid
    except Exception as exc:
        print(f"[bearer] render digest skipped: {exc}")
        return None


def council_check_letter(conn, pid, ev_id, abs_min, room_name="", sender_cid=None, now_min=None):
    try:
        sender = str(sender_cid or "").strip()
        if not sender or sender == pid or not _alive_adult(conn, sender): sender = (pick_bearer(conn, pid, "chancellor") or ("",))[0]
        if not sender: return None
        from db import council_session as cs, drama_engine as de
        hall = f"the {cs.the(room_name)}" if room_name else "the council hall"
        facts = [f"The council is scheduled on {de.date_of_abs(int(abs_min)).strftime('%A, %d %b %Y')} {cs.clock_words(int(abs_min))} in {hall}.",
                 "No actionable matters and no fresh officer reports stand on the agenda; the chancellor asks whether to stand the sitting down or hold it anyway."]
        lid = _letter_to_lord(conn, sender, pid, "council_check", facts, {"office": "chancellor", "write_after": _now_min(conn) if now_min is None else int(now_min), "council_ev_id": str(ev_id)})
        if lid: _stamp_matters(conn, lid, [f"council_check:{ev_id}"])
        return lid
    except Exception: return None


def petition_letter(conn, petition, pid=None):
    """A petition that comes by the petitioner's own letter: mint it and hold
    the card on it. -> letter id or None (no letter, no hold: the walk-up
    stands as it always did). Called by petitions.open_petition."""
    if petition.get("kind") not in LETTER_PETITIONS:
        return None
    mt = _m()
    pid = pid or mt.player_id(conn)
    cid = petition.get("cid") or ""
    if not pid or not cid or cid == pid:
        return None
    ask = str(petition.get("ask") or "").strip()
    facts = [f"The writer asks of the lord: {ask}." if ask else
             "The writer has a petition for the lord."]
    if petition.get("matter") and petition.get("kind") == "redress":
        facts.append(f"The wrong is {petition['matter']}"
                     + (f", done by {petition['target_name']}"
                        if petition.get("target_name") else "") + ".")
    if petition.get("reason"):
        # the asker's true reason, where the petition knows one (town_liberties.WHY): without it the
        # purpose's "and why" is answered from nothing (live smoke 11-12: invented granaries)
        facts.append(f"The reason: {str(petition['reason']).strip()}.")     # PROMPT TEXT - orchestrator owns wording
    lid = _letter_to_lord(conn, cid, pid, "petition", facts)
    if not lid:
        return None
    hold(conn, petition["id"], "letter", cid, lid)
    _stamp_matters(conn, lid, [petition["id"]])
    return lid


def _stamp_matters(conn, lid, matter_ids):
    """The letter keeps the ids of the matters it carries (bug inbox 11-04,
    report 001904: a petition by letter had no way to be answered from the
    Letters window). Kept after reading - release_letter drops the HOLD only."""
    try:
        from db import matter_post
        matter_post.stamp_letter(conn, lid, matter_ids)
    except Exception as exc:
        print(f"[bearer] letter matter ids skipped: {exc}")


def _in_flight(lid):
    """Is the drafter writing this letter right now (its facts are fixed)?"""
    try:
        from db import word
        return word.in_flight(lid)
    except Exception:
        return False


def _joinable(letter, lid):
    """May today's digest still take a fact? Unwritten and not in the drafter's
    hands - or, under SOVEREIGN_NO_LLM (the marker body stands at once), the
    marker letter not yet opened."""
    from db import post_engine as pe
    if letter is None or letter.get("state") in pe.TERMINAL_STATES:
        return False
    if letter.get("draft") and not letter.get("body"):
        return not _in_flight(lid)
    return bool(pe.no_llm() and not letter.get("draft")
                and letter.get("body") == pe.NO_LLM_MARKER)


def _digest_slot(conn, b, sender, today, now_min, facts):
    """(key, write_after, joined letter id or ''). An officer writes his digest in
    the EVENING: matters minted for him before it is written (today's, still
    unwritten) JOIN it; once it is written (or in the drafter's hands) they start
    tomorrow's, which is written tomorrow evening."""
    from db import post_engine as pe
    day = today
    while True:
        key = f"{sender}|{day}"
        ent = b["digests"].get(key) or {}
        lid = ent.get("letter") or ""
        letter = pe.load_letter(conn, lid) if lid else None
        if letter is None:
            from db import opening_pace
            # the opening pace: day one's 17:00 digests are written on day 2, from 09:00
            return key, max(day * 1440 + EVENING_MIN, now_min if day == today else 0,
                            opening_pace.news_open() if opening_pace.closed(now_min) else 0), ""
        if _joinable(letter, lid):
            if letter.get("draft"):
                have = list(letter["draft"].get("facts") or [])
                letter["draft"]["facts"] = have + [f for f in facts if f not in have]
                pe.save_letter(conn, letter)
            return key, 0, lid
        day += 1
        if day > today + 2:
            return f"{sender}|{day}", day * 1440 + EVENING_MIN, ""


# ------------------------------------------------------------------- sweep

def _audit_untold(conn, tid):
    """The chancellor's audit finding on this title has not yet been told in person."""
    try:
        from db import finance_engine as fe
        last = (fe._load_state(conn).get("audit_last") or {}).get(tid) or {}
        return bool(last.get("found")) and not last.get("told")
    except Exception as exc:
        print(f"[bearer] audit read skipped: {exc}")
        return False


def _pace_holds(conn, pid, m):
    """Does the opening pace hold this day-one card for its bearer? Never the opening hook's own
    card (ref.opening_hook / via 'opening'), never what the lord saw or did himself, and never a
    hall case he has already been told of (pressed, heard, told by the page)."""
    ref = m.get("ref") or {}
    if ref.get("opening_hook") or ref.get("via") in ("opening", "saw", "did"):
        return False
    if m.get("kind") == "hall_case" and ref.get("case_id"):
        try:
            from db import justice_engine as je
            case = je.case_of(conn, ref["case_id"])
            if case and je.lord_told(conn, pid, case):
                return False
        except Exception as exc:
            print(f"[bearer] told test for the pace skipped (held): {exc}")
    return True


def sweep(conn, pid, matters, today=None, now_min=None):
    """Register the held-kind matters the lord has not been told of: one digest
    letter per officer per day (written in the evening), the matter's own letter
    where it has one, a walk-up for what is pressing. Run by the pulse and the
    docket window (matters.refresh_holds) - NEVER from a read. `matters` is the
    UNFILTERED docket. The first sweep of a world only seeds what is already
    there (an old world is not flooded). -> holds made."""
    today = _today(conn) if today is None else int(today)
    now_min = _now_min(conn) if now_min is None else int(now_min)
    if not now_min:
        now_min = today * 1440
    b = _load(conn)
    ids = {m["id"] for m in matters}
    fresh_kind = [m for m in matters
                  if m.get("kind") in DIGEST_OFFICE or m.get("kind") in WALK_KINDS]
    changed = False
    if not b["init"]:
        b["init"] = today or 1
        # bf1107 G-SPAN-2 (user 11-07 'Nobody told me this, it just suddenly appeared in my
        # docket'): the first sweep of an OLD world only seeds what is there, so it is not
        # flooded. A YOUNG world (a Span from day one, the first docket view on day 8) has no
        # old matters to spare: its day-one officer matter (the chancellor's envoy suggestion)
        # was marked seen with no hold and showed on the docket with no bearer. Young worlds
        # fall through to the normal sweep, so it rides its digest like any other.
        young = False
        try:
            from db.world_start import START_DATE      # the leaf: never population_engine here
            young = bool(today) and 0 <= today - START_DATE.toordinal() <= YOUNG_WORLD_DAYS
        except Exception as exc:
            print(f"[bearer] young-world check skipped: {exc}")
        if not young:
            for m in fresh_kind:
                b["seen"][m["id"]] = today
            _save(conn, b)
            return 0
        _save(conn, b)
    # 1) holds that have run their course
    from db import post_engine as pe
    released = []
    by_id = {m["id"]: m for m in matters}
    for mid, h in list(b["holds"].items()):
        m = by_id.get(mid)
        why = ""
        if m is None:
            why = "the matter is gone"
        elif m.get("kind") not in (PACE_KINDS if h.get("route") == "pace" else HELD_KINDS):
            why = "the matter has become another kind (a pressed grievance is a hall case)"
        else:
            lid = h.get("letter") or ""
            letter = pe.load_letter(conn, lid) if lid else None
            due = int(m.get("due_day") or 0)
            if lid and letter is None:
                why = "its letter is lost"
            elif letter is not None and letter.get("state") in pe.TERMINAL_STATES:
                why = "its letter is no longer in play"     # read, replied, lost, taken
            elif h.get("route") in ("walk", "pace") and now_min >= int(h.get("until_min") or 0):
                from db import opening_pace
                _c = opening_pace.carry_to(conn, now_min, WALK_HOLD_MIN) if h["route"] == "walk" else None
                if _c is not None:
                    h["until_min"] = _c          # gated out on a spent day: carried, not lapsed
                    changed = True
                else:
                    why = "its walk-up never came"    # (a 'pace' hold: the opening pace is over)
            elif due and today > due:
                why = "it is past its day"
            elif today - int(h.get("day") or today) > HOLD_MAX_DAYS:
                why = "it has waited too long"
        if why:
            b["holds"].pop(mid, None)
            changed = True
            if m is not None:
                released.append(mid)
    # 2) seen: refresh the present, forget the long gone (it may be news again)
    for mid in list(b["seen"]):
        if mid in ids:
            b["seen"][mid] = today
        elif today - int(b["seen"][mid] or 0) > SEEN_ABSENT_DAYS:
            b["seen"].pop(mid, None)
            changed = True
    # 2b) the opening pace: a day-one card that is not the opening hook's own waits for its bearer
    paced = 0
    from db import opening_pace
    if opening_pace.active(now_min):
        day_one = opening_pace.START_DATE.toordinal()
        for m in matters:
            if (m.get("kind") in PACE_KINDS and m["id"] not in b["seen"]
                    and m["id"] not in b["holds"] and int(m.get("raised_day") or 0) <= day_one):
                b["seen"][m["id"]] = today       # judged once: a card is paced at its first sight only
                changed = True
                if not _pace_holds(conn, pid, m):
                    continue
                b["holds"][m["id"]] = {"route": "pace", "by": "", "letter": "", "day": today,
                                       "until_min": opening_pace.end_min()}
                paced += 1
    # 3) the newly minted
    # the opening works card (crime-flow W1) is the steward's Day-1 ask, led in
    # person by Before You and the council: never an evening digest
    fresh = [m for m in fresh_kind if m["id"] not in b["seen"]
             and m["id"] not in b["holds"]
             and not (m.get("ref") or {}).get("opening_hook")]
    made = 0
    groups = {}
    for m in fresh:
        b["seen"][m["id"]] = today
        changed = True
        kind = m["kind"]
        qkey = (m.get("ref") or {}).get("qualified_key") or kind
        cl = b["claims"].get(qkey)
        if kind in OWN_LETTER_KINDS and cl \
                and today - int(cl.get("day") or 0) <= CLAIM_FRESH_DAYS:
            cl_letter = pe.load_letter(conn, cl["letter"])
            # never hold on a letter already read or gone: the card shows
            if cl_letter is not None and cl_letter.get("state") not in pe.TERMINAL_STATES:
                b["holds"][m["id"]] = {"route": "letter", "by": "", "letter": cl["letter"],
                                       "day": today}
                _stamp_matters(conn, cl["letter"], [m["id"]])
                made += 1
            continue
        if kind in WALK_KINDS:
            if kind == "skim_found" and not _audit_untold(conn, m.get("title_id") or ""):
                continue                       # already told: shown as today
            carrier, office = "", ""
            for o in WALK_KINDS[kind]:
                if lord_holds(conn, pid, o):
                    continue
                cid = officer_of(conn, pid, o)
                if cid:
                    carrier, office = cid, o
                    break
            if not carrier:
                continue                       # no one to walk it up: shown as today
            _until = opening_pace.anchor(now_min) + WALK_HOLD_MIN
            if kind == "skim_found":
                # crime-flow: the chancellor walks up on DAY 3 (finance_elbow.pending_ask),
                # so his card holds until Day 3 09:00 + the walk window, never Day 2's
                _until = max(_until, opening_pace.news_open() + 1440 + WALK_HOLD_MIN)
            b["holds"][m["id"]] = {"route": "walk", "by": carrier, "office": office,
                                   "letter": "", "day": today,
                                   "until_min": _until,
                                   "tid": m.get("title_id") or "",
                                   "fact": matter_fact(m)[:400]}
            made += 1
            continue
        office = DIGEST_OFFICE[kind]
        if lord_holds(conn, pid, office):
            continue                           # his own office: nobody writes him of it
        groups.setdefault(office, []).append(m)
    for office in sorted(groups):
        picked = pick_bearer(conn, pid, office)
        if picked is None:
            continue                            # no one to carry it: shown as today
        sender, word_office = picked
        ms_ = sorted(groups[office], key=lambda x: x["id"])
        facts = [matter_fact(x) for x in ms_]
        key, write_after, lid = _digest_slot(conn, b, sender, today, now_min, facts)
        if not lid:
            lid = _letter_to_lord(conn, sender, pid, "officer_digest", facts,
                                  {"office": word_office, "write_after": write_after})
            if lid:
                b["digests"][key] = {"letter": lid, "day": int(key.rsplit("|", 1)[1])}
        if not lid:
            continue                            # the post refused: shown as today
        for x in ms_:
            b["holds"][x["id"]] = {"route": "letter", "by": sender, "letter": lid,
                                   "day": today}
            made += 1
        # a digest begun today or joined (_digest_slot) carries these ids too
        _stamp_matters(conn, lid, [x["id"] for x in ms_])
    for k in list(b["digests"]):
        if today - int(b["digests"][k].get("day") or 0) > 2:
            b["digests"].pop(k, None)
    for k in list(b["claims"]):
        if today - int(b["claims"][k].get("day") or 0) > 60:
            b["claims"].pop(k, None)
    if changed or made:
        _save(conn, b)
    # a suggestion card that stands UNHELD is known to the lord (told in person, a hold
    # that ran its course, or no one to carry it): he learns the named soul now
    teach_suggested(conn, released + [m["id"] for m in matters
                                      if m.get("kind") in SUGGEST_KINDS and m["id"] not in b["holds"]])
    return made + paced


# ------------------------------------------------- gossip: what concerns him

def close_circle(conn, pid):
    """The souls whose trouble is the lord's own: himself, his kin (blood and
    marriage, word._kin) and the officers of his council. A crime touching none
    of them is the chancellor's to deal with, not walked up to the lord (user,
    2026-11-04: 'all these crimes should not be coming to me unless it affects
    me or my council or my kin')."""
    out = {pid} if pid else set()
    if not pid:
        return out
    try:
        from db import word
        out |= set(word._kin(conn, pid))
    except Exception as exc:
        print(f"[bearer] kin read skipped: {exc}")
    try:
        res = conn.execute("MATCH (c:Character) WHERE c.council_of = $p RETURN c.id",
                           {"p": pid})
        while res.has_next():
            out.add(res.get_next()[0])
    except Exception as exc:
        print(f"[bearer] council read skipped: {exc}")
    return out


HOUSEHOLD_DEED_MIN_SEVERITY = 3
HOUSEHOLD_DEED_MIN_SALIENCE = 7


def _deed_is_crime(conn, deed_id):
    """A deed the law names a crime (Deed.crime_key, set by deeds.law_of when it
    is recorded or re-lawed) - as against a shame or a romance, which is not."""
    try:
        res = conn.execute("MATCH (d:Deed {id: $d}) RETURN coalesce(d.crime_key, '')",
                           {"d": deed_id})
        return bool(res.has_next() and res.get_next()[0])
    except Exception as exc:
        print(f"[bearer] deed crime read skipped: {exc}")
        return False


def _deed_meta(conn, deed_id):
    """Read the fields `concerns_lord` needs for one deed:
    `(crime_key, kind, severity, facts, origin)`, or None if not found."""
    try:
        res = conn.execute(
            "MATCH (d:Deed {id: $d}) "
            "RETURN coalesce(d.crime_key, ''), coalesce(d.kind, ''), "
            "coalesce(d.severity, 0), coalesce(d.facts, ''), "
            "coalesce(d.origin, '')",
            {"d": deed_id})
        if res.has_next():
            row = res.get_next()
            return (row[0] or "", row[1] or "", int(row[2] or 0),
                    row[3] or "", row[4] or "")
    except Exception as exc:
        print(f"[bearer] deed meta read skipped: {exc}")
    return None


def _deed_household_worthy(crime_key, kind, severity, facts, origin):
    """Is a non-crime deed weighty enough to concern the lord through a
    household commoner outside his close circle? High-severity deeds (>= 3),
    shameful deeds, and major life/realm milestones (salience >= 7: weddings,
    births, deaths, wars) qualify; petty commoner slights (severity 0, low
    salience) and world-gen annals backstory do not."""
    if origin == "annals":
        return False
    if int(severity or 0) >= HOUSEHOLD_DEED_MIN_SEVERITY:
        return True
    if kind == "shame":
        return True
    try:
        from db import deed_catalog, deeds
        spec = deed_catalog.CATALOG.get(kind or "")
        if spec is not None and (
                spec.shame
                or int(getattr(spec, "salience", 0) or 0)
                >= HOUSEHOLD_DEED_MIN_SALIENCE):
            return True
        fact_list = [f for f in (facts or "").split(",") if f]
        if deeds.is_shameful({"kind": kind or "", "facts": fact_list,
                              "crime_key": crime_key or ""}):
            return True
    except Exception:
        pass
    return False


def _cased_in_lands(conn, pid, deed_id):
    """Is there a case on this deed in the lord's lands (his places or counties)? Fail-soft False."""
    try:
        from justice_api import _player_counties
        places, counties = _player_counties(pid, conn)
        spots = sorted(set(places) | set(counties))
        if not spots:
            return False
        r = conn.execute("MATCH (k:CaseNode) WHERE k.deed_id = $d "
                         "AND (k.fort_id IN $s OR k.county_id IN $s) RETURN k.id LIMIT 1",
                         {"d": deed_id, "s": spots})
        return bool(r.has_next())
    except Exception as exc:
        print(f"[bearer] case-in-lands read skipped: {exc}")
        return False


def concerns_lord(conn, pid, cast, deed_id="", household=()):
    """Does a deed concern the lord - he, his kin, his council, or (for a
    weighty non-crime deed) his household? `cast`: the cids in it (actor,
    partner, victim, ...); `household`: souls of his hall to count as his own.
    A CRIME counts only through the close circle: there is no county clause any
    more (user, 2026-11-04: a stranger's theft on his ground flooded him with
    vague walk-ups); it goes to the chancellor. Low-severity non-shameful
    commoner slights (severity < 3, low salience) and world-gen annals
    backstory also require the close circle rather than matching every commoner
    sleeping under the keep roof. Other hearsay is not walked up."""
    people = set(cast or ())
    if not people:
        return False
    if people & close_circle(conn, pid):
        return True
    if deed_id:
        meta = _deed_meta(conn, deed_id)
        if meta is not None:
            crime_key, kind, severity, facts, origin = meta
            if crime_key:
                # crime-flow C2.1: a CASE on it in his lands is his concern (no
                # silent swallowing); a bare deed stays below his notice
                return _cased_in_lands(conn, pid, deed_id)
            if not _deed_household_worthy(crime_key, kind, severity,
                                          facts, origin):
                return False
        elif _deed_is_crime(conn, deed_id):
            return _cased_in_lands(conn, pid, deed_id)
    if people & set(household or ()):
        return True
    # his household: anyone who lives under his roof or serves him - not only
    # the officers of his table (a groom, a maid, a page)
    try:
        from db import name_knowledge, post_engine
        seat = post_engine.place_of_char(conn, pid)
        for c in sorted(people):
            if name_knowledge._serves_this_lord(conn, c, pid):
                return True
            if seat and post_engine.place_of_char(conn, c) == seat:
                return True
    except Exception as exc:
        print(f"[bearer] household read skipped: {exc}")
    return False
