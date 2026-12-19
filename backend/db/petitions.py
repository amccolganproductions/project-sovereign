"""
petitions - a soul asking the lord for something (Matters epic, phase P6a;
plans/matters.md B6).

Until now a petition lived only in the Span: rolled, shown as one dead line in
the Chronicle and forgotten by the next span. Here it is a SOURCE of matters:

  * the STORE is `GameState.matters_state["petitions"]` (matters.load/save), one
    short write, never inside a transaction that may roll back:
        {id: "petition:<cid>:<day>", kind, cid, name, role, target_cid,
         target_name, matter, ask, deed_id, asked_day, staged, staged_min}
    At most PETITION_OPEN_CAP are open; a soul never has two at once (a new one
    simply does not mint).
  * the SPAN writes into it (span_pursuits._queue_petition -> open_petition);
  * the LIVE ROLL (daily) mints at most ONE per PETITION_ROLL_EVERY_DAYS window
    from the souls under the lord's roof, by keyed dice (replay-safe);
  * the APPROACH (pass_) walks the petitioner up to the lord through the
    finance_elbow machinery (idle_engine._stage_arrival), once, retried if the
    staging fizzled;
  * the DOCKET adapter is matters._adapt_petitions; its verbs come back here:
    answer(grant | refuse), also the council's `answer_petition` motion;
  * LAPSE: a petition PETITION_LAPSE_DAYS old is dropped, the petitioner's
    opinion of the lord moves PETITION_LAPSE_OPINION, once, and no word is sent
    (the docket showed its date).
  * REST: a soul whose petition was answered or lapsed does not petition again
    for PETITION_REST_DAYS (matters_state["petition_rest"]); a granted debt rests
    for its respite_days. Without it a grant could be farmed for regard every
    window. The respite itself is matters_state["debt_respite"]: the month's servicing
    takes nothing the soul owes the lord until it ends (the OWES_DEBT edge has no due day).
  * The roll runs only while the lord is AT his household's hall: a lord abroad
    comes home to no petition that lapsed in his absence.

Everything said here is FIXED narration (the authored table below, the tiding);
nothing here calls a model and nothing writes a memory. The petitioner's own
WORDS at the door are the opener writer's, as for every walk-up.
"""
import datetime
import json
import zlib

# ---------------------------------------------------------------- the table
# {name}, {target}, {matter}, {ask} are filled from the petition.
PETITION_KINDS = {
    "redress":     {"why": "{name} comes to ask justice against {target} for {matter}",
                    "ask": "justice against {target} for {matter}",
                    "grant": {"press": True, "opinion": 10, "trust": 6}, "refuse": {"opinion": -10}},
    "debt":        {"why": "{name} comes to ask your patience over what is owed to you",
                    "ask": "your patience over what is owed to you",
                    "grant": {"respite_days": 90, "opinion": 12}, "refuse": {"opinion": -8}},
    "advancement": {"why": "{name} comes to ask to be remembered for a place in your household",
                    "ask": "a place in your household",
                    "grant": {"opinion": 10, "trust": 6}, "refuse": {"opinion": -6}},
    "officer":     {"why": "{name} comes about {ask}",
                    "ask": "{ask}",
                    "grant": {"opinion": 8, "trust": 4}, "refuse": {"opinion": -6}},
    # deed reactions P3: a soul begs the lord against a match he is making
    # for them (or for their child under eighteen) - db/contracts.py. Answered
    # hold_firm / relent / bargain (APPEAL_CHOICES), never grant / refuse; the
    # effects are the contract's, not this table's.
    "appeal":      {"why": "{name} comes to beg you to think again on {matter}",
                    "ask": "to think again on {matter}",
                    "grant": {}, "refuse": {}},
    # scarcity v2.19 item 9: a rich soul asks his lord to SELL him a manor and the courtesy
    # style that goes with it ("of <manor>"). Granted, the price goes from his purse to the
    # lord's top title and the manor is made (grant_manor below); refused, he keeps his coin.
    "manor_grant": {"why": "{name} comes to ask to buy {matter} of you",
                    "ask": "to buy {matter}",
                    "grant": {"opinion": 10, "trust": 4, "manor": True}, "refuse": {"opinion": -6}},
    # marriage under strain P4: a soul asks the lord, who is the one to answer, for what the faith's door
    # leaves to him - a kinswoman's khul' needs her blood head's leave; a concubine asks to be released
    # from his keeping. The store of the request is db/marriage_strain.py (religion_state); this record is
    # only the WALK-UP's bringer ({req_id}), answered grant / refuse through marriage_strain.answer_request
    # (db/marriage_player.py). "ask" is the matter card's fixed narration; "why" is the directive the
    # opening writer is given for her words at his elbow - model-voiced, so it is Opus's to write.
    "khul_permission": {
        # The opening writer's directive (Opus's text): her khul' needs her blood head's leave, and the
        # dowry her house would get back is forfeit by it.
        "why": ("{name} comes as your kinswoman to ask your leave to be quit of {matter}: by her faith she "
                "may buy her freedom from him, but only with the consent of the head of her house, and the "
                "dowry your house paid stays with him if you give it"),
        "ask": "your leave to be quit of {matter}",
        "grant": {}, "refuse": {}},
    # Living Towns (db/town_liberties.py): the head of a town asks the lord for a LIBERTY by charter -
    # the weekly market, a yearly fair, the free choice of its reeve, the farm of its render - with
    # the town's offer of a sum in the ask. Granted, the offer is gathered from the notables' purses
    # into the lord's chest and the charter is written on the town; refused, the town remembers
    # (the petitioner's regard here, a few of its written souls' in town_liberties.regard).
    # "why" is a directive to the opening writer: # PROMPT TEXT - orchestrator owns wording
    "liberty": {"why": "{name} comes for the town to ask {matter}",
                "ask": "{matter}",
                "grant": {"opinion": 10, "trust": 4, "liberty": True},
                "refuse": {"opinion": -6, "liberty": True}},
    "concubine_leave": {
        # The opening writer's directive (Opus's text).
        "why": "{name} comes to ask to be released from your keeping as your concubine; it is yours to say",
        "ask": "to be released from your keeping",
        "grant": {}, "refuse": {}},
    "vows_leave": {
        "why": "{name} comes as your kin to ask your leave to take holy vows and enter the cloister",
        "ask": "your leave to take holy vows",
        "grant": {"opinion": 14, "trust": 8, "vows_leave": True},
        "refuse": {"opinion": -12, "vows_leave": True}},
    "corvee_relief": {
        "why": "{name} comes to ask relief from {matter} while the fields need hands",
        "ask": "relief from {matter}",
        "grant": {"opinion": 10, "trust": 5, "corvee_relief": True},
        "refuse": {"opinion": -8, "corvee_relief": True}},
    "franchise_grant": {
        "why": "{name} comes to ask for the grant of {matter}",
        "ask": "the grant of {matter}",
        "grant": {"opinion": 12, "trust": 6, "franchise": True},
        "waive": {"opinion": 18, "trust": 10, "franchise": True, "waive": True},
        "refuse": {"opinion": -8, "franchise": True}},
    "town_petition": {
        "why": "{name} comes for the town about {matter}",
        "ask": "{ask}",
        "grant": {"opinion": 8, "trust": 4, "town_petition": True},
        "refuse": {"opinion": -6}},
}
STRUCTURED_SOURCES = frozenset({"chip", "act", "structured_act"})
MARRIAGE_KINDS = ("khul_permission", "concubine_leave")   # answered through db/marriage_player.py
APPEAL_CHOICES = ("hold_firm", "relent", "bargain")


def ask_of_lord(ask):
    """A petition's ask as the lord's COUNCIL and the TALK hear it: third
    person ("your charity" -> "the lord's charity"). The `ask` itself is
    addressed to the lord - right on his docket, wrong in the council's vote
    line ("Edda's petition: your charity") and in a bystander's note (Opus,
    10-17, from P6a's review). The asks are authored, so the swap is safe."""
    import re
    s = str(ask or "").strip()
    s = re.sub(r"\byour\b", "the lord's", s)
    s = re.sub(r"\bYour\b", "The lord's", s)
    s = re.sub(r"\byou\b", "the lord", s)
    return s


PETITION_LAPSE_DAYS = 30
PETITION_LAPSE_OPINION = -4
PETITION_OPEN_CAP = 8
PETITION_ROLL_EVERY_DAYS = 3

PETITION_REST_DAYS = 30        # after an answer or a lapse a soul does not come asking again
                               # for this long (a debt's grant rests for its respite_days)
REDRESS_WINDOW_DAYS = 60       # a wrong older than this is no petition's business
REDRESS_DIE = 0.25
DEBT_DIE = 0.10
RETRY_MIN = 180                # a staged approach that fizzled waits three hours
HOUSEHOLD_WORD = "of your household"
CHOICES = ("grant", "refuse")


# ---------------------------------------------------------------- small reads

def _m():
    from db import matters
    return matters


def _rows(conn, q, p=None):
    return _m()._rows(conn, q, p)


def _first(conn, q, p=None):
    rows = _rows(conn, q, p)
    return rows[0] if rows else None


def _alive(conn, cid):
    from db import supports
    return supports._alive(conn, cid)


def _name_of(conn, cid):
    return _m()._name_of(conn, cid)


def _date_words(day_ord):
    return _m()._date_words(day_ord)


def _age_on(dob, d_ord):
    """Whole years on day `d_ord`; None when there is no date of birth (ages.py
    answers 'not a minor' for None - an unknown age must not silence a soul)."""
    if not dob or not d_ord:
        return None
    try:
        today = datetime.date.fromordinal(int(d_ord))
        return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    except Exception as exc:
        print(f"[petitions] age read skipped: {exc}")
        return None


def role_word(roles):
    """The household role word of a soul ('cook', 'guard sergeant'), else the
    plain 'of your household'."""
    try:
        from db import household_generator
        key = household_generator.role_key_of(list(roles or []))
    except Exception as exc:
        print(f"[petitions] role word skipped: {exc}")
        key = None
    return str(key).replace("_", " ") if key else HOUSEHOLD_WORD


def fill(template, p):
    """An authored template with the petition's own words; a missing word is
    left as it stands rather than raising."""
    vals = {"name": p.get("name") or "a petitioner",
            "target": p.get("target_name") or "the accused",
            "matter": p.get("matter") or "a wrong",
            "ask": p.get("ask") or ""}
    try:
        return str(template).format(**vals)
    except Exception as exc:
        print(f"[petitions] template fill skipped: {exc}")
        return str(template)


def _spouses(conn, pid):
    return {r[0] for r in _rows(
        conn, "MATCH (a:Character {id: $p})-[:MARRIED_TO]-(b:Character) "
              "RETURN b.id ORDER BY b.id", {"p": pid})}


def _prisoner(conn, cid, d_ord):
    """Held by a captor (the dungeon's edge) or in a gaol sentence."""
    try:
        from db import dungeon
        if dungeon.held(conn, cid):
            return True
    except Exception as exc:
        print(f"[petitions] prisoner read skipped: {exc}")
    row = _first(conn, "MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.gaoled_until_day, 0)", {"c": cid})
    return bool(row and int(row[0] or 0) > int(d_ord or 0))


def _already_of_household(conn, pid, cid, roles, council_of, serves_cid):
    """bf1104-b (report 20261104-000606: the Court Volkhv asked for 'a place in your household'):
    is this soul already under the lord's roof or holding a household or council post? A council
    seat, a household post (household_generator.role_key_of, bar a bare 'courtier'), a service
    title, or service to the lord. (Residence in the lord's seat does not count: bf1104c.)"""
    if council_of or (serves_cid and serves_cid == pid):
        return True
    from db import household_roles
    from db.household_generator import role_key_of
    roles = list(roles or [])
    if any(r in household_roles.SERVICE_TITLES for r in roles):
        return True
    rk = role_key_of(roles)
    if rk is not None and rk != "courtier":
        return True
    # bf1104c: living at the seat is NOT household. The old last line (fort_of(cid) == seat)
    # made the bare-courtier exemption above dead and barred every keep courtier from ever
    # seeking a post; an unposted courtier at the keep may still ask for one.
    return False


def eligible(conn, pid, cid, d_ord, spouses=None, kind=None):
    """May this soul petition the lord now? Alive, not the lord, not his spouse,
    not a minor (ages.py), not a prisoner. `kind` 'advancement' ('a place in your
    household') is never raised by a soul already of the household."""
    if not cid or cid == pid:
        return False
    row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, "
                       "coalesce(c.is_dead, false), c.roles, "
                       "coalesce(c.council_of, ''), coalesce(c.serves_cid, '')", {"c": cid})
    if not row or row[1] or "Player" in (row[2] or []):
        return False
    if kind == "advancement" and _already_of_household(conn, pid, cid, row[2], row[3], row[4]):
        return False
    from db import ages
    if ages.is_minor(_age_on(row[0], d_ord)):
        return False
    if cid in (spouses if spouses is not None else _spouses(conn, pid)):
        return False
    return not _prisoner(conn, cid, d_ord)


# ---------------------------------------------------------------- the store

def open_petitions(conn):
    """The open petitions, oldest first (a copy of the stored list)."""
    out = [dict(p) for p in _m().load_matters_state(conn).get("petitions") or []
           if isinstance(p, dict) and p.get("id")]
    out.sort(key=lambda p: (int(p.get("asked_day") or 0), p["id"]))
    return out


def petition_by_id(conn, petition_id):
    return next((p for p in open_petitions(conn) if p["id"] == petition_id), None)


def open_petition(conn, kind, cid, day, *, name="", role="", target_cid="",
                  target_name="", matter="", ask="", deed_id="", pid=None,
                  check=True, extra=None, in_person=False):
    """Mint a petition into the store. -> the record, or None when it did not
    mint: an unknown kind, a soul who already has one open, the cap, or (check)
    a soul who may not petition (a minor, a prisoner, the lord's spouse, the
    dead). Never raises; every refusal prints."""
    if kind not in PETITION_KINDS or not cid:
        print(f"[petitions] not minted: kind {kind!r} / soul {cid!r}")
        return None
    mt = _m()
    pid = pid or mt.player_id(conn)
    day = int(day or 0)
    if check and not eligible(conn, pid, cid, day, kind=kind):
        print(f"[petitions] not minted: {cid} may not petition")
        return None
    ms = mt.load_matters_state(conn)
    pets = [p for p in ms.get("petitions") or [] if isinstance(p, dict)]
    if any(p.get("cid") == cid for p in pets):
        return None                       # the same soul never petitions twice at once
    if check and (ms.get("petition_rest") or {}).get(cid, 0) > day:
        print(f"[petitions] not minted: {cid} is resting until day "
              f"{ms['petition_rest'][cid]}")
        return None
    if len([p for p in pets if p.get("kind") != "appeal"]) >= PETITION_OPEN_CAP:
        print(f"[petitions] not minted: {PETITION_OPEN_CAP} are open already")
        return None
    row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.roles", {"c": cid})
    rec = {"id": f"petition:{cid}:{day}", "kind": kind, "cid": cid,
           "name": name or (row[0] if row and row[0] else "") or "a petitioner",
           "role": role or role_word(row[1] if row else []),
           "target_cid": target_cid or "", "target_name": target_name or "",
           "matter": matter or "", "ask": ask or "", "deed_id": deed_id or "",
           "asked_day": day, "staged": False, "staged_min": 0}
    rec["ask"] = fill(PETITION_KINDS[kind]["ask"], rec)
    if extra:
        rec.update({k: v for k, v in extra.items() if k not in rec})    # a kind's own fields (manor_grant: county)
    if any(p.get("id") == rec["id"] for p in pets):
        return None
    pets.append(rec)
    ms["petitions"] = pets
    mt.save_matters_state(conn, ms)
    mt.bump_epoch()
    away = False
    try:
        from db import regency
        away = regency.lord_away(conn, pid)
        if not away:
            # a child lord's petitioners write to no one at his desk: the regent hears them
            from db import regency_rule
            away = regency_rule.rules(conn, pid) is not None
    except Exception as exc:
        print(f"[petitions] away read skipped: {exc}")
    if kind in _bearer().LETTER_PETITIONS and not away and not in_person:
        # (in_person: the town court's - the soul comes to the lord's Hall herself, db/town_court.py)
        # (Away: NO letter - it would be routed to the host castle where he lodges. The
        # petition waits at home for the stand-in or for his return, visits D2/R5.)
        # redress, debt, advancement, officer, manor_grant come as the
        # petitioner's OWN LETTER (user, 2026-11-03): the card is held until he
        # opens it, and the petitioner does not also walk up. No letter (the
        # post refused it) means no hold: the walk-up stands as it was.
        try:
            lid = _bearer().petition_letter(conn, rec, pid)
            if lid:
                rec["letter"] = lid
                _set_field(conn, rec["id"], "letter", lid)
        except Exception as exc:
            print(f"[petitions] petition letter skipped: {exc}")
    # the petitioner DECIDED to ask: a soul of the lord's circle, kept in his decision ledger
    # (user 11-05) so that in dialogue he knows he came, and for what
    try:
        from db import decisions
        decisions.record(
            conn, cid, "petition_brought",
            {"asked_the_lord_for": ask_of_lord(rec.get("ask")), "kind": kind.replace("_", " ")},
            day=day)
    except Exception as exc:
        print(f"[petitions] petitioner's decision not kept: {exc}")
    return dict(rec)


def lodge_town_petition(conn, petitioner_cid, matter_text, *, settlement_id="", county_id="", ask="", motion=None, day=None, pid=None, source="chip"):
    """Lodge an explicit chip/structured-act town petition onto the Matters queue (never prose)."""
    src, clean = str(source or "").strip().lower(), " ".join(str(matter_text or "").split()).strip()[:160]
    if src not in STRUCTURED_SOURCES: return {"ok": False, "petition": None, "matter_id": "", "reason": "Requires an explicit structured act or chip."}
    if not petitioner_cid or not clean: return {"ok": False, "petition": None, "matter_id": "", "reason": "Missing petitioner or town matter."}
    mt = _m()
    pid, d_ord, sid, role_s = pid or mt.player_id(conn), int(day if day is not None else (mt._today(conn) or 0)), str(settlement_id or ""), ""
    if not sid and (r := _first(conn, "MATCH (c:Character {id: $c})-[:HEADS]->(s:LocationNode) RETURN s.id, s.name, s.blob ORDER BY s.id LIMIT 1", {"c": petitioner_cid})):
        sid = str(r[0] or "")
        try: kw = "Mayor" if (json.loads(r[2] or "{}") or {}).get("kind") == "City" else "Reeve"
        except Exception: kw = "Reeve"
        role_s = f"{kw} of {r[1]}" if r[1] else kw
    extra = {"settlement_id": sid, "county_id": str(county_id or ""), "source": src}
    if isinstance(motion, dict) and motion.get("kind"): extra["queued_motion"] = {"kind": str(motion["kind"]), "args": dict(motion.get("args") or {})}
    rec = open_petition(conn, "town_petition", petitioner_cid, d_ord, role=role_s, matter=clean, ask=" ".join(str(ask or clean).split()).strip()[:160], pid=pid, check=True, extra=extra, in_person=True)
    if not rec: return {"ok": False, "petition": None, "matter_id": "", "reason": "Petition could not be lodged."}
    _set_field(conn, rec["id"], "staged", True); rec["staged"] = True
    return {"ok": True, "petition": rec, "matter_id": rec["id"], "reason": ""}


def _ward_excluded():
    """The petition kinds a child lord's regent does not decide (regency_rule)."""
    try:
        from db import regency_rule
        return regency_rule.EXCLUDED_PETITION_KINDS
    except Exception:
        return ("manor_grant", "liberty")


def _bearer():
    from db import bearer
    return bearer


def _set_field(conn, petition_id, key, value):
    mt = _m()
    ms = mt.load_matters_state(conn)
    hit = False
    for p in ms.get("petitions") or []:
        if p.get("id") == petition_id:
            p[key] = value
            hit = True
    if hit:
        mt.save_matters_state(conn, ms)
    return hit


def may_appeal(conn, pid, cid, d_ord):
    """An APPEAL has its own gate (deed reactions P3): a minor or the lord's
    own spouse may beg him against a match (petitions.eligible turns both
    away), and neither the open cap nor the rest days hold - only the dead
    and the held cannot come before him."""
    if not cid or cid == pid or not _alive(conn, cid):
        return False
    return not _prisoner(conn, cid, d_ord)


def open_appeal(conn, cid, contract_iid, day, *, pid=None, about="", child="",
                kind="betrothal"):
    """Mint an APPEAL into the store (contracts._appeal, when the lord is the
    appellant's ruler). `about` is the soul the match/arrangement is with, `child`
    the appellant's child when they beg for one under eighteen (or as guardian).
    One appeal per soul per contract. -> the record, or None (dead, held, already open)."""
    mt = _m()
    pid = pid or mt.player_id(conn)
    day = int(day or 0)
    if not contract_iid or not may_appeal(conn, pid, cid, day):
        print(f"[petitions] appeal not minted: {cid} may not come before him")
        return None
    ms = mt.load_matters_state(conn)
    pets = [p for p in ms.get("petitions") or [] if isinstance(p, dict)]
    pid_ = f"petition:{cid}:appeal:{contract_iid}"
    if any(p.get("id") == pid_ for p in pets):
        return None
    from db import diplomacy as dp
    kind = str(kind or "betrothal")
    # Her own match reads "the match with Aldred"; a parent begging for a
    # child under eighteen names the child (P6: "the match of Edith and ..."
    # read oddly in Edith's own appeal). Concubinage names the patron / woman.
    if kind == "concubinage":
        if about and child:
            matter = (f"taking {dp.label_of(conn, pid, child)} as concubine to "
                      f"{dp.label_of(conn, pid, about)}")
        elif about:
            matter = f"taking them as concubine to {dp.label_of(conn, pid, about)}"
        elif child:
            matter = f"taking {dp.label_of(conn, pid, child)} as concubine"
        else:
            matter = "the concubinage"
    elif kind == "fosterage":
        if about and child:
            matter = (f"fostering {dp.label_of(conn, pid, child)} with "
                      f"{dp.label_of(conn, pid, about)}")
        elif about:
            matter = f"the fostering with {dp.label_of(conn, pid, about)}"
        else:
            matter = "the fostering"
    elif kind == "service":
        if about:
            matter = f"entering the service of {dp.label_of(conn, pid, about)}"
        else:
            matter = "entering service"
    else:
        if about and child:
            matter = (f"the match of {dp.label_of(conn, pid, child)} and "
                      f"{dp.label_of(conn, pid, about)}")
        elif about:
            matter = f"the match with {dp.label_of(conn, pid, about)}"
        else:
            matter = "the match"
    row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.name, c.roles", {"c": cid})
    rec = {"id": pid_, "kind": "appeal", "cid": cid,
           "name": (row[0] if row and row[0] else "") or "a petitioner",
           "role": role_word(row[1] if row else []),
           "target_cid": about or "", "target_name": dp.label_of(conn, pid, about) if about else "",
           "matter": matter, "ask": "", "deed_id": "", "asked_day": day,
           "staged": False, "staged_min": 0, "contract": contract_iid,
           "child": child or "", "contract_kind": kind}
    rec["ask"] = fill(PETITION_KINDS["appeal"]["ask"], rec)
    pets.append(rec)
    ms["petitions"] = pets
    mt.save_matters_state(conn, ms)
    mt.bump_epoch()
    return dict(rec)


def _drop(conn, ids):
    """Remove petitions by id in ONE short write; True when any went."""
    ids = set(ids)
    mt = _m()
    ms = mt.load_matters_state(conn)
    keep = [p for p in ms.get("petitions") or [] if p.get("id") not in ids]
    if len(keep) == len(ms.get("petitions") or []):
        return False
    ms["petitions"] = keep
    mt.save_matters_state(conn, ms)
    mt.bump_epoch()
    return True


def _consume_approaches(conn, cids):
    """A petitioner whose petition is settled (answered, lapsed, dropped) no
    longer walks up: kill any staged approach beat of theirs. Never raises."""
    try:
        from db import idle_engine as ie
        for cid in set(c for c in cids if c):
            ie.consume_pending_approach(conn, cid)
    except Exception as exc:
        print(f"[petitions] approach not consumed: {exc}")


def _mark_staged(conn, petition_id, now_min, landed):
    mt = _m()
    ms = mt.load_matters_state(conn)
    hit = False
    for p in ms.get("petitions") or []:
        if p.get("id") == petition_id:
            p["staged_min"] = int(now_min)
            if landed:
                p["staged"] = True
            hit = True
    if hit:
        mt.save_matters_state(conn, ms)
    return hit


def _rest_map(conn, today):
    return {c: d for c, d in _m().load_matters_state(conn).get("petition_rest", {}).items()
            if d > int(today)}


def _set_rest(conn, cid, until_day, today):
    """Rest `cid` until `until_day` (expired rests pruned in the same write)."""
    mt = _m()
    ms = mt.load_matters_state(conn)
    rest = {c: d for c, d in (ms.get("petition_rest") or {}).items() if d > int(today)}
    rest[cid] = max(int(until_day), rest.get(cid, 0))
    ms["petition_rest"] = rest
    mt.save_matters_state(conn, ms)


def on_player_changed(conn, old_pid, new_pid):
    """When succession passes play from `old_pid` to `new_pid`: drop any
    petition whose petitioner is `new_pid` (he was asking something of his
    father, and is now the lord himself), and refresh the asked day of the
    rest to today so they do not immediately lapse under the new ruler."""
    if not conn or not new_pid:
        return
    mt = _m()
    ms = mt.load_matters_state(conn)
    pets = ms.get("petitions") or []
    if not isinstance(pets, list):
        return
    today = _m()._today(conn)
    if not today:
        try:
            row = _first(conn, "MATCH (g:GameState) RETURN g.current_date")
            if row and row[0] is not None:
                today = row[0].toordinal() if hasattr(row[0], "toordinal") else int(row[0])
        except Exception:
            pass
    if not today:
        today = datetime.date(1066, 1, 1).toordinal()
    today = int(today)

    dropped_cids = []
    keep = []
    changed = False
    for p in pets:
        if not isinstance(p, dict):
            continue
        if p.get("cid") == new_pid:
            dropped_cids.append(p.get("cid"))
            changed = True
            continue
        if int(p.get("asked_day") or 0) != today:
            p["asked_day"] = today
            changed = True
        keep.append(p)

    if changed or len(keep) != len(pets):
        ms["petitions"] = keep
        mt.save_matters_state(conn, ms)
        mt.bump_epoch()
    if dropped_cids:
        _consume_approaches(conn, dropped_cids)


# --------------------------------------------------- validity (read + prune)

def _redress_open(conn, deed_id):
    """The wrong is still unpressed: the deed stands, is not absolved, has no
    case and nobody has pressed it. -> (ok, why_not)."""
    from db import deeds
    deed = deeds.get(conn, deed_id) if deed_id else None
    if not deed or deed.get("absolved") or not deed.get("crime_key"):
        return False, "There is no wrong on record to bring before the court."
    doers = [c for c, r in deeds.involved(conn, deed_id) if r == "actor"]
    if not doers or not _alive(conn, doers[0]):
        return False, "The one who did the wrong is dead."
    # crime-flow C1: an open inquiry (nobody charged yet) is no court: redress is still asked for
    if _first(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d AND NOT (k.state = 'inquiry' AND "
                    "coalesce(k.accused_id, '') = '') RETURN k.id ORDER BY k.id", {"d": deed_id}):
        return False, "That wrong is already before the court."
    if any(pressed for _c, _v, pressed in deeds.knowers(conn, deed_id)):
        return False, "That wrong is already before the court."
    return True, ""


def _debt_open(conn, cid, pid):
    row = _first(conn, "MATCH (a:Character {id: $a})-[r:OWES_DEBT]->"
                       "(b:Character {id: $b}) WHERE r.pence > 0 "
                       "RETURN r.pence ORDER BY r.case_id", {"a": cid, "b": pid})
    return bool(row)


def still_valid(conn, pid, p):
    """Does this petition still stand? The petitioner alive, and a redress
    still unpressed / a debt still owed. -> (ok, why_not). The docket reads this
    on every pass, so a petition its world has settled simply stops appearing."""
    if not _alive(conn, p.get("cid")):
        return False, "The petitioner is dead."
    kind = p.get("kind")
    if kind not in PETITION_KINDS:
        # (bug inbox 10-21 eve: old save with an alms petition must close quietly)
        return False, "That petition is already settled."
    try:
        if kind == "appeal":
            from db import contracts
            if not contracts.appeal_open(conn, p.get("contract"), p.get("cid")):
                ck = p.get("contract_kind") or "betrothal"
                word = "match" if ck in ("betrothal", "proposal") else "matter"
                return False, f"That {word} is settled already."
            return True, ""
        if kind in MARRIAGE_KINDS:
            from db import marriage_player
            return marriage_player.petition_valid(conn, p)
        if kind == "advancement":
            # bf1104c: minted before he took a seat, or the letter was in the post when he did
            row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, "
                               "coalesce(c.council_of, ''), coalesce(c.serves_cid, '')",
                         {"c": p.get("cid")})
            if row and _already_of_household(conn, pid, p.get("cid"), row[0], row[1], row[2]):
                return False, "Already of your household."
            return True, ""
        if kind == "officer" and p.get("seat_role"):
            from db.household_generator import role_key_of
            row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.roles",
                         {"c": p.get("cid")})
            if not row or role_key_of(list(row[0] or [])) != p.get("seat_role"):
                return False, "No longer holds that seat."
            return True, ""
        if kind == "redress":
            return _redress_open(conn, p.get("deed_id"))
        if kind == "debt" and not _debt_open(conn, p.get("cid"), pid):
            return False, "What was owed is owed no longer."
        if kind == "manor_grant":
            t = manor_terms(conn, p.get("cid"), pid, p.get("county") or "")
            if not t["ok"]:
                return False, t["reason"]
        if kind == "liberty":
            from db import town_liberties
            return town_liberties.petition_valid(conn, pid, p)
        if kind == "corvee_relief" and p.get("county_id"):
            from db import finance_works as fw
            if not fw.works_of(fw._county_blob(conn, p["county_id"])).get("active"):
                return False, "That work is no longer under way."
        if kind == "franchise_grant" and p.get("struct_id"):
            from db import keeper_franchises as _kf
            if not _kf.is_structure_vacant(conn, p["struct_id"]):
                return False, "That post is no longer vacant."
        if kind == "vows_leave":
            from db import religious_vows as _rv
            ok_v, why_v = _rv.can_take_vows(conn, p.get("cid"))
            if not ok_v: return False, why_v
    except Exception as exc:
        print(f"[petitions] validity read skipped for {p.get('id')}: {exc}")
    return True, ""


# ---------------------------------------------------------------- the answer

def _bump(conn, cid, pid, effects):
    """The petitioner's regard of the lord (drama_engine._bump_edge)."""
    from db import drama_engine as de
    for field, table in (("opinion", "OPINION_OF"), ("trust", "TRUST_OF")):
        delta = int((effects or {}).get(field) or 0)
        if delta:
            de._bump_edge(conn, cid, pid, table, delta)


def _settle_corvee_relief(conn, p, granted):
    """Grant eases the county's corvee larder dock; refuse keeps the pace."""
    name = p.get("name") or "the petitioner"
    if granted and p.get("county_id"):
        try:
            from db import finance_works as fw
            cid = str(p["county_id"])
            works = fw.works_of(fw._county_blob(conn, cid))
            today_d = datetime.date.fromordinal(max(1, int(_m()._today(conn) or 1)))
            mkey = f"{today_d.year:04d}-{today_d.month:02d}"
            works["corvee_month"] = None if works.get("corvee_month") == mkey else works.get("corvee_month")
            works["corvee_months"] = [m for m in (works.get("corvee_months") or []) if m != mkey]
            if isinstance(works.get("active"), dict):
                works["active"]["corvee_eased"] = True
            fw._save_works(conn, cid, works)
        except Exception as exc:
            print(f"[petitions] corvee_relief settle skipped: {exc}")
    return (f"You eased the corvee levy at {name}'s asking." if granted
            else f"You held the county to its corvee labour despite {name}'s petition.")


def _tiding(conn, text):
    """The word on the Council's page: finance_state.tidings, fixed narration."""
    try:
        from db import finance_engine as fe
        from db import finance_sweep as fsw
        state = fe._load_state(conn)
        fsw.push_tiding(state, text)
        fe._save_state(conn, state)
    except Exception as exc:
        print(f"[petitions] tiding skipped: {exc}")


def answer(conn, pid, petition_id, choice, by=None):
    """Grant or refuse a petition: the ONE door the docket, the parley chip and
    the council's `answer_petition` motion all come through. `by` is a stand-in's cid
    when the lord is away and the answer is given in his name (the tiding says so).
    -> {"ok", "reason", "lines"}. A wrong already before the court leaves/removes
    the petition with a reason, never a silent no-op; a second answer finds it gone."""
    choice = str(choice or "")
    pid = pid or _m().player_id(conn)
    p = petition_by_id(conn, petition_id)
    if p and p.get("kind") == "appeal":
        return _answer_appeal(conn, pid, p, choice)
    allowed = ("grant", "waive", "refuse") if (p and p.get("kind") == "franchise_grant") else CHOICES
    if choice not in allowed:
        return {"ok": False, "reason": "A petition is granted or refused.", "lines": []}
    if not p:
        return {"ok": False, "reason": "That petition is already settled.", "lines": []}
    spec = PETITION_KINDS.get(p.get("kind"))
    if not spec:
        _drop(conn, [p["id"]])
        print(f"[petitions] dropped {p['id']}: unknown kind {p.get('kind')!r}")
        return {"ok": False, "reason": "That petition is already settled.", "lines": []}
    name = p.get("name") or "the petitioner"
    effects = dict(spec[choice])
    ok_now, why = still_valid(conn, pid, p)
    if not ok_now:
        _drop(conn, [p["id"]])
        _consume_approaches(conn, [p["cid"]])
        if p.get("kind") == "franchise_grant" and p.get("struct_id"):
            try: from db import keeper_franchises as _kf_drop; _kf_drop.clear_vacancy_petition(conn, p.get("struct_id"), p["id"])
            except Exception: pass
        return {"ok": False, "reason": why or "That petition is already settled.",
                "lines": []}
    # The petition leaves the store BEFORE the world is touched: a second answer
    # (a double click, the docket and the talk) finds it gone and pays nothing twice.
    if not _drop(conn, [p["id"]]):
        return {"ok": False, "reason": "That petition is already settled.", "lines": []}
    _consume_approaches(conn, [p["cid"]])
    said = None
    if p.get("kind") in MARRIAGE_KINDS:
        # the request's own store answers (marriage_strain.answer_request): the khul' / the release goes
        # through the door, or the refusal holds a year
        from db import marriage_player
        said = marriage_player.settle_petition(conn, p, choice == "grant", _m()._today(conn))
    chartered = None
    if effects.get("liberty"):
        # the charter is the whole of the grant: if the coin cannot be counted out nothing else happens
        from db import town_liberties
        chartered = town_liberties.answer_petition(conn, pid, p, choice == "grant", _m()._today(conn))
        if not chartered.get("ok"):
            return {"ok": False, "reason": chartered.get("reason") or "The charter could not be made.",
                    "lines": []}
    sold = None
    if choice == "grant" and effects.get("manor"):
        # the sale is the whole of the grant: if the coin cannot be counted out nothing else happens
        sold = grant_manor(conn, p["cid"], pid, _m()._today(conn), county=p.get("county") or "")
        if not sold.get("ok"):
            return {"ok": False, "reason": sold.get("reason") or "The sale could not be made.",
                    "lines": []}
    if choice == "grant" and effects.get("press"):
        try:
            from db import deeds, drama_engine as de
            case_id = deeds.press(conn, pid, p.get("deed_id"), int(de.now_abs(conn)))
            if not case_id:
                print(f"[petitions] press of {p.get('deed_id')} for {p['id']} "
                      "found nothing to press")
        except Exception as exc:
            print(f"[petitions] press skipped for {p['id']}: {exc}")
    if choice == "grant" and effects.get("respite_days"):
        # The OWES_DEBT edge carries no due day (pence, case_id, kind, opened_day), so the
        # respite lives in matters_state["debt_respite"] {debtor: {"to", "until"}}: the month's
        # servicing (justice_engine._service_debts) takes nothing he owes the lord until then
        # (OPEN_ITEMS L2757). The grant also rests the soul from asking again for the respite.
        try:
            mt = _m()
            ms = mt.load_matters_state(conn)
            today_r = mt._today(conn)
            rs = {c: r for c, r in (ms.get("debt_respite") or {}).items()
                  if isinstance(r, dict) and int(r.get("until") or 0) > int(today_r)}
            rs[p["cid"]] = {"to": pid, "until": int(today_r) + int(effects["respite_days"])}
            ms["debt_respite"] = rs
            mt.save_matters_state(conn, ms)
        except Exception as exc:
            print(f"[petitions] respite for {p['cid']} not recorded: {exc}")
    corvee_line = _settle_corvee_relief(conn, p, choice == "grant") if effects.get("corvee_relief") else ""
    vows_line = ""
    if effects.get("vows_leave"):
        if choice == "grant":
            from db import religious_vows as _rv
            vr = _rv.schedule_vows_rite(conn, p["cid"], house_id=p.get("house_id") or "", sponsor_id=pid, day=_m()._today(conn) + _rv.RITE_DELAY_DAYS)
            if not vr.get("ok"): return {"ok": False, "reason": vr.get("reason") or "Could not schedule the vows rite.", "lines": []}
        vows_line = f"You {'gave' if choice == 'grant' else 'refused'} {name} leave to take holy vows."
    franchise_line = ""
    if effects.get("franchise"):
        from db import keeper_franchises as _kf
        if choice in ("grant", "waive"):
            fr = _kf.apply_franchise_grant(conn, pid, p.get("struct_id") or "", p["cid"], fine_d=int(p.get("entry_fine_d") or 0), waive=(choice == "waive"), day_ord=_m()._today(conn))
            if not fr.get("ok"):
                _kf.clear_vacancy_petition(conn, p.get("struct_id") or "", p["id"])
                return {"ok": False, "reason": fr.get("reason") or "The franchise could not be granted.", "lines": []}
            franchise_line = f"You granted {name} {p.get('matter') or 'the franchise'}" + (", waiving the entry fine." if choice == "waive" else ".")
        else:
            _kf.on_franchise_refused(conn, p.get("struct_id") or "", p["cid"], p["id"])
            franchise_line = f"You refused {name}'s petition for {p.get('matter') or 'the franchise'}."
    if choice == "grant" and effects.get("town_petition") and isinstance(p.get("queued_motion"), dict) and p["queued_motion"].get("kind"):
        qm = p["queued_motion"]
        tid_tp = _m().council_title_id(conn, pid)
        if tid_tp:
            _m().table(conn, tid_tp, "", str(qm["kind"]), dict(qm.get("args") or {}), day=_m()._today(conn))
    _bump(conn, p["cid"], pid, effects)
    today = _m()._today(conn)
    rest = int(effects.get("respite_days") or 0) if choice == "grant" else 0
    _set_rest(conn, p["cid"], today + max(rest, PETITION_REST_DAYS), today)
    is_grant = choice in ("grant", "waive")
    text = (f"You granted {name}'s petition." if is_grant
            else f"You refused {name}'s petition.")
    if by:
        text = (f"{_name_of(conn, by) or 'Your stand-in'} "
                f"{'granted' if is_grant else 'refused'} {name}'s petition "
                f"in your absence.")
    if said and said.get("line"):
        text = said["line"]
    if sold:
        text = f"You sold {name} {sold['name']}, and the style {sold['style']}."
    if chartered and chartered.get("line"):
        text = chartered["line"]
        if by:
            text = (f"{_name_of(conn, by) or 'Your stand-in'} "
                    f"{'granted' if is_grant else 'refused'} the town's petition in your absence.")
    if corvee_line and not by:
        text = corvee_line
    if franchise_line and not by:
        text = franchise_line
    if vows_line and not by:
        text = vows_line
    if not by:
        # A stand-in's answer is NOT posted to the Council page: the lord is away, and
        # a page he can open at the host castle would tell him home's news the moment
        # it happens (no omniscience). He hears it from the stand-in's letter on his
        # return (regency.tell_return).
        _tiding(conn, text)
    _m().bump_epoch()
    return {"ok": True, "reason": "", "lines": [text], "choice": choice}


APPEAL_LINES = {"hold_firm": "You hold to the match; {name} must bear it.",
                "relent": "You relent: the match will not be made for {name}.",
                "bargain": "You bargain with {name}, and the match goes on."}
APPEAL_LINES_OPEN = ("You bargain with {name}; it softens them, but they "
                     "still beg you against the match.")


def _answer_appeal(conn, pid, p, choice):
    """An APPEAL answered (deed reactions P3): hold firm / relent / bargain,
    the contract's own door (contracts.answer_appeal) - the appeal deed, the
    grudge, a withdrawn contract or a broken match are its doing. The
    petition leaves the store first, as every answer's does."""
    if choice not in APPEAL_CHOICES:
        return {"ok": False, "reason": "An appeal is held to, relented, or bargained.",
                "lines": []}
    ok_now, why = still_valid(conn, pid, p)
    if not ok_now:
        _drop(conn, [p["id"]])
        _consume_approaches(conn, [p["cid"]])
        if p.get("kind") == "franchise_grant" and p.get("struct_id"):
            try: from db import keeper_franchises as _kf_drop; _kf_drop.clear_vacancy_petition(conn, p.get("struct_id"), p["id"])
            except Exception: pass
        return {"ok": False, "reason": why or "That petition is already settled.",
                "lines": []}
    from db import contracts
    r = contracts.answer_appeal(conn, p.get("contract"), p["cid"], choice, ruler=pid)
    if not r.get("ok"):
        return {"ok": False, "reason": r.get("reason") or "That petition is already settled.",
                "lines": []}
    _consume_approaches(conn, [p["cid"]])
    ck = p.get("contract_kind") or "betrothal"
    is_match = ck in ("betrothal", "proposal")
    if choice == "bargain" and r.get("open"):
        # the terms moved them, but not yet to a view they can live with:
        # the appeal stays before him (hold firm, relent, or bargain again)
        tmpl = (APPEAL_LINES_OPEN if is_match
                else APPEAL_LINES_OPEN.replace("the match", "the arrangement"))
        text = tmpl.format(name=p.get("name") or "the petitioner")
        _tiding(conn, text)
        _m().bump_epoch()
        return {"ok": True, "reason": "", "lines": [text], "choice": choice,
                "open": True}
    _drop(conn, [p["id"]])
    tmpl = (APPEAL_LINES[choice] if is_match
            else APPEAL_LINES[choice].replace("the match", "the arrangement"))
    text = tmpl.format(name=p.get("name") or "the petitioner")
    _tiding(conn, text)
    _m().bump_epoch()
    return {"ok": True, "reason": "", "lines": [text], "choice": choice}


# ------------------------------------------------------------ the live roll

def _household_fort(conn, pid):
    """The fort whose household he is lord of: his council title's seat, else
    the fort he stands in."""
    fort = None
    tid = _m().council_title_id(conn, pid)
    if tid:
        try:
            from db import finance_engine as fe
            fort = fe._seat_fort(conn, tid)
        except Exception as exc:
            print(f"[petitions] seat fort skipped: {exc}")
    if not fort:
        try:
            from db import span_engine
            fort = span_engine._player_fort(conn, pid)
        except Exception as exc:
            print(f"[petitions] player fort skipped: {exc}")
    return fort


def _roof(conn, fort):
    """(homes, under): the souls whose bed is in the fort, and those under it
    now (a bed there, or standing within it). Living souls, sorted."""
    homes = {r[0]: r for r in _rows(
        conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
              "-[:CONTAINS]->(r:LocationNode)<-[:SLEEPS_AT]-(c:Character) "
              "WHERE coalesce(c.is_dead, false) = false "
              "RETURN DISTINCT c.id, coalesce(c.gold, 0), coalesce(c.is_noble, false) "
              "ORDER BY c.id", {"f": fort})}
    under = set(homes)
    try:
        from db import span_pursuits
        under |= set(span_pursuits._fort_souls(conn, fort))
    except Exception as exc:
        print(f"[petitions] fort souls skipped: {exc}")
    return homes, sorted(under)


def _redress_for(conn, pid, cids, d_ord):
    """{victim cid: (deed id, doer cid, crime key)} - the newest wrong each of
    these souls KNOWS of, within the window, against a living doer, with no case
    and not pressed."""
    from db import deeds
    cut = (int(d_ord) - REDRESS_WINDOW_DAYS) * 1440
    out = {}
    if not cids:
        return out
    for did, vic, crime in _rows(
            conn, "MATCH (d:Deed) WHERE d.victim_id IN $ids AND d.minute >= $cut "
                  "AND d.crime_key <> '' AND coalesce(d.absolved, false) = false "
                  "RETURN d.id, d.victim_id, d.crime_key "
                  "ORDER BY d.minute DESC, d.id", {"ids": list(cids), "cut": cut}):
        if vic in out:
            continue
        inv = deeds.involved(conn, did)
        doers = [c for c, r in inv if r == "actor"]
        if not doers or doers[0] in (pid, vic) or not _alive(conn, doers[0]):
            continue                      # never the lord's own deed; the doer must live
        ok, _why = _redress_open(conn, did)
        if not ok:
            continue
        known = [v for c, v, _p in deeds.knowers(conn, did) if c == vic]
        if not known or known[0] in ("saw_unknown", "told_unknown"):
            continue                      # she cannot name who wronged her
        out[vic] = (did, doers[0], crime)
    return out


def _candidates(conn, pid, d_ord, open_cids, pool=None, die_mult=1.0):
    """[(h, cid, kind, extra)] - every soul under the roof whose die passes for a
    kind he qualifies for, in priority redress > debt.

    `pool` / `die_mult` are the TOWN COURT's (db/town_court.py, Living Towns): the
    town's written souls stand in the roof's place, and a court day widens the dice.
    Unset, this is the keep's roll exactly as it was."""
    from db import drama_engine as de
    if pool is None:
        fort = _household_fort(conn, pid)
        if not fort:
            print("[petitions] no household fort: no petition rolled")
            return []
        _homes, under = _roof(conn, fort)
        spouses = _spouses(conn, pid)
        pool = [c for c in under if c != pid and c not in open_cids and c not in spouses]
    else:
        spouses = _spouses(conn, pid)
        pool = [c for c in pool if c != pid and c not in open_cids and c not in spouses]
    wronged = _redress_for(conn, pid, pool, d_ord)
    debtors = {r[0] for r in _rows(
        conn, "MATCH (a:Character)-[r:OWES_DEBT]->(b:Character {id: $p}) "
              "WHERE a.id IN $ids AND r.pence > 0 RETURN DISTINCT a.id ORDER BY a.id",
        {"p": pid, "ids": pool})} if pool else set()
    from db import kin as _kin_p, religious_vows as _rv_p
    close_set = set(_kin_p.close_kin(conn, pid, include_self=False)) if pool else set()
    prim_heirs = {r[0] for r in _rows(conn, "MATCH (c:Character)-[r:HEIR_TO]->(:TitleNode) WHERE c.id IN $ids AND r.line_of_succession = 1 RETURN DISTINCT c.id", {"ids": pool})} if pool else set()
    out = []
    for cid in pool:
        h = de.h01(f"petition|{cid}|{d_ord}")
        kind, extra = None, {}
        if cid in wronged and h < REDRESS_DIE * die_mult:
            kind, extra = "redress", {"deed": wronged[cid]}
        elif cid in debtors and h < DEBT_DIE * die_mult:
            kind = "debt"
        elif cid in close_set and cid not in prim_heirs and h < 0.04 * die_mult:
            tr = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.visible_traits", {"c": cid})
            if (set((tr[0] if tr else None) or ()) & {"Zealous", "Content", "Humble"}) and _rv_p.can_take_vows(conn, cid, day=d_ord)[0]:
                kind = "vows_leave"
        if kind and eligible(conn, pid, cid, d_ord, spouses):
            out.append((h, cid, kind, extra))
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def daily(conn, d_ord):
    """The day pass: lapse the old, drop the dead, then roll at most ONE new
    petition per PETITION_ROLL_EVERY_DAYS window. Deterministic: the dice are
    keyed on (soul, day) and the window is stamped in matters_state, so a replayed
    day mints nothing twice. -> the record minted, or None."""
    mt = _m()
    pid = mt.player_id(conn)
    if not pid:
        return None
    d_ord = int(d_ord)
    try:
        from db import needs as _needs
        if _needs.SPAN_SUSPEND:
            # A Span is stepping: nobody lapses inside the Turning (the lord is
            # not there to answer) and nobody new rolls (the Span's own beats
            # mint what he finds on landing). The first real day pass resumes.
            return None
    except Exception as exc:
        print(f"[petitions] span flag unread: {exc}")
    under_reg = False
    ward = None
    try:
        from db import regency
        under_reg = regency.under_regency(conn, pid)
        if under_reg:
            # a CHILD LORD's regent hears his petitions as the realm's ruler (regency_rule); a
            # captive lord's regency keeps the old rule (they lapse without cost)
            from db import regency_rule
            ward = regency_rule.rules(conn, pid)
    except Exception as exc:
        print(f"[petitions] regency read skipped: {exc}")
    # The lord's STAND-IN while he is away (visits D2/R5): the routine petitions are settled
    # at home in his name; the lord-only ones wait, their lapse clock frozen. Home again, the
    # stand-in's decisions are told to him once.
    away_sub = None
    away_now = False
    routine_kinds = ()
    if not under_reg:
        try:
            from db import regency
            routine_kinds = tuple(regency.STAND_IN_PETITIONS)
            away_sub = regency.away_stand_in(conn, pid)
            away_now = bool(regency.lord_away(conn, pid))
            if not away_now:
                regency.tell_return(conn)
        except Exception as exc:
            print(f"[petitions] stand-in read skipped: {exc}")
    mine = open_petitions(conn)
    drop = []
    # an answer already riding to the petitioner in the lord's letter
    # (db/matter_post.py): the petition does not lapse under the rider, nor
    # does the petitioner think less of a lord whose word is on the road
    try:
        from db import matter_post
        riding = matter_post.riding_ids(conn)
    except Exception as exc:
        print(f"[petitions] riding answers unread: {exc}")
        riding = set()
    for p in mine:
        if p.get("kind") == "appeal":
            # an appeal lives as long as its contract waits on it (the
            # contract's own due day lapses both), never on this clock
            if not still_valid(conn, pid, p)[0]:
                drop.append(p["id"])
                print(f"[petitions] {p['id']} dropped: the match is settled")
            continue
        if ward and p.get("kind") in _ward_excluded():
            # the sale of land waits for the lord's majority; its clock is held like an absent
            # lord's, so the petitioner does not think the worse of a boy who cannot answer
            _set_field(conn, p["id"], "asked_day",
                       min(int(p.get("asked_day") or 0) + 1, d_ord))
            continue
        if away_now and (not away_sub or p.get("kind") not in routine_kinds):
            # lord-only (or no stand-in to take it) and he is away: it waits for him and
            # does not lapse - the docket hides it while he is away (matters._adapt_petitions),
            # so a petition he cannot see must not cost him the petitioner's regard either.
            # The clock is held by moving its start a day on with each day he is gone
            _set_field(conn, p["id"], "asked_day",
                       min(int(p.get("asked_day") or 0) + 1, d_ord))
            continue
        if d_ord >= int(p.get("asked_day") or 0) + PETITION_LAPSE_DAYS \
                and p["id"] not in riding:
            drop.append(p["id"])
            if not under_reg:
                from db import drama_engine as de
                de._bump_edge(conn, p["cid"], pid, "OPINION_OF", PETITION_LAPSE_OPINION)
            _set_rest(conn, p["cid"], d_ord + PETITION_REST_DAYS, d_ord)
            print(f"[petitions] {p['id']} lapsed on day {d_ord}")
            if p.get("kind") in MARRIAGE_KINDS:
                # silence is no answer: the request is withdrawn (no refusal on file), she may ask again
                from db import marriage_player
                marriage_player.petition_lapsed(conn, p)
        elif not _alive(conn, p.get("cid")):
            drop.append(p["id"])
            print(f"[petitions] {p['id']} dropped: the petitioner is dead")
        elif not still_valid(conn, pid, p)[0]:
            drop.append(p["id"])
            print(f"[petitions] {p['id']} dropped: settled elsewhere")
    if drop:
        _drop(conn, drop)
        _gone = set(drop)
        _consume_approaches(conn, [p["cid"] for p in mine if p["id"] in _gone])
    if away_sub:
        # the stand-in settles the routine ones AT HOME, the day after they were asked, in
        # the lord's name and by the lord's own regard of the petitioner: patience or
        # remembrance for a soul he thinks well of, a refusal for one he does not
        from db import guests
        for p in open_petitions(conn):
            if p.get("kind") not in routine_kinds or int(p.get("asked_day") or 0) >= d_ord:
                continue
            if p["id"] in riding or p["id"] in drop:
                continue
            choice = "grant" if guests._opinion_of(conn, pid, p["cid"]) >= 0 else "refuse"
            res = answer(conn, pid, p["id"], choice, by=away_sub["cid"])
            if res.get("ok"):
                regency.record_decision(
                    conn, away_sub["cid"],
                    f"{'granted' if choice == 'grant' else 'refused'} "
                    f"{p.get('name') or 'a petitioner'}'s petition for {p.get('ask') or 'a favour'}")
    if ward:
        try:
            from db import regency_rule
            regency_rule.settle_petitions(conn, d_ord, ward, riding=riding)
        except Exception as exc:
            print(f"[petitions] regent's hearing skipped: {exc}")
    window = d_ord // PETITION_ROLL_EVERY_DAYS
    ms = mt.load_matters_state(conn)
    if int(ms.get("petition_window") or 0) == window:
        return None
    open_cids = {p["cid"] for p in ms.get("petitions") or []}
    # an appeal (deed reactions P3) neither counts against the cap nor is
    # held by it
    if len({p["cid"] for p in ms.get("petitions") or []
            if p.get("kind") != "appeal"}) >= PETITION_OPEN_CAP:
        return None
    if under_reg and not ward:
        print("[petitions] no roll: the lord is under regency")
        return None
    try:
        from db import word
        # lord_place = where he STANDS; place_of_char is his bed's roof, which is
        # his household fort too, so the old comparison could never see him away
        # (bug found 11-05, lord-abroad). Away: petitions roll at HOME only when a
        # stand-in holds his place (settled or held there, never posted to the host).
        if word.lord_place(conn, pid) != _household_fort(conn, pid) and not away_sub \
                and not ward:
            print("[petitions] no roll: the lord is away from his hall")
            return None
        if away_sub:
            print("[petitions] the lord is away from his hall: a stand-in holds his place "
                  "and the roll is kept at home")
    except Exception as exc:
        print(f"[petitions] no roll: where the lord stands is unread: {exc}")
        return None
    open_cids |= set(_rest_map(conn, d_ord))
    for _h, cid, kind, extra in _candidates(conn, pid, d_ord, open_cids):
        kw = {}
        if kind == "redress":
            did, doer, crime = extra["deed"]
            import justice_api
            kw = {"deed_id": did, "target_cid": doer,
                  "target_name": _name_of(conn, doer),
                  "matter": justice_api.matter_of(crime)}
        rec = open_petition(conn, kind, cid, d_ord, pid=pid, **kw)
        if rec:
            ms = mt.load_matters_state(conn)
            ms["petition_window"] = window
            mt.save_matters_state(conn, ms)
            return rec
    return None


# --------------------------------------------------------------- the approach

def pass_(conn, events, now_min):
    """Once per pulse, cheap: is a petitioner waiting to walk up, and can he?
    finance_elbow's pattern: the lord stands in his keep (not in a sitting, not
    in a pastime), the petitioner is under this roof; ONE petitioner is staged
    through idle_engine._stage_arrival and marked staged once it lands (a staging
    that fizzles is tried again after RETRY_MIN). Never two in one pulse."""
    # a petition that came by letter does not also walk up (appeal,
    # khul_permission and concubine_leave stay in person)
    mine = [p for p in open_petitions(conn)
            if not p.get("staged") and not p.get("letter")]
    if not mine:
        return False
    now_min = int(now_min)
    mine = [p for p in mine if not (int(p.get("staged_min") or 0)
                                    and now_min - int(p["staged_min"]) < RETRY_MIN)]
    if not mine:
        return False
    pid = _m().player_id(conn)
    if not pid:
        return False
    from db import opening_pace
    if not opening_pace.gate(conn, now_min):
        return False                      # the opening pace: none before day 2, one visit a day
    try:
        from db import regency
        if regency.under_regency(conn, pid):
            return False
    except Exception:
        pass
    try:
        import parley_session as _ps
        if _ps.multi_live(pid) or _ps.formal_state().get("live"):
            return False
        # A 1-on-1 talk too (bug inbox 10-21 eve): _stage_arrival answers a
        # lord mid-talk with the open-room interrupt-or-wait ask ("seek:door"),
        # which is not "seek_player" - _stage would put the petitioner back
        # where she stood while the ask stayed live for the room she left. A
        # petition is not marked staged, so it is tried again once he is free.
        if _ps.player_parley_busy():
            return False
    except Exception as exc:
        print(f"[petitions] parley read skipped: {exc}")
    try:
        from db import pastime_engine as pt
        if pt.active(conn):
            return False
    except Exception as exc:
        print(f"[petitions] pastime read skipped: {exc}")
    try:
        import tick_engine
        from db import post_engine
        locations = tick_engine._get_locations()
        p_room = locations.get(pid)
        fort = post_engine.place_of_char(conn, pid)
    except Exception as exc:
        print(f"[petitions] where the lord stands skipped: {exc}")
        return False
    if not p_room or not fort:
        return False
    try:
        from db import location_chain as _lc_pt
        if _lc_pt.fort_of_location(conn, p_room) != fort:
            return False                  # not on this fort's ground or in a room of it
    except Exception as exc:
        print(f"[petitions] fort check skipped: {exc}")
        return False
    try:
        from db import word
        if word.lord_place(conn, pid) != fort:
            return False                  # lodged at another castle: his bed's
            # fort is home, and a home petitioner must not walk up in the host's
            # hall (the room above is his live one; lord-abroad 11-05)
    except Exception as exc:
        print(f"[petitions] lord_place skipped: {exc}")
        return False
    d_ord = now_min // 1440
    spouses = _spouses(conn, pid)
    from db import post_engine
    for p in mine:
        cid = p["cid"]
        if locations.get(cid) is None:
            continue
        if post_engine.place_of_char(conn, cid) != fort:
            continue                      # not under this roof today
        if not still_valid(conn, pid, p)[0]:
            continue
        # an appellant may be a minor or the lord's own wife (its own gate)
        if p.get("kind") == "appeal":
            if not may_appeal(conn, pid, cid, d_ord):
                continue
        elif not eligible(conn, pid, cid, d_ord, spouses, kind=p.get("kind")):
            continue
        if _stage(conn, events, now_min, p, pid, fort, p_room, locations):
            opening_pace.staged(now_min)             # today's one paced visit is out (spent on arrival, main.py)
            return True
        return False
    return False


def _stage(conn, events, now_min, p, pid, fort, p_room, locations):
    cid = p["cid"]
    name = _name_of(conn, cid) or p.get("name") or "the petitioner"
    try:
        from db import idle_engine as ie
        from db import door_locks as dl
        if dl.sealed_against(conn, cid, p_room, now_min, locations):
            return False
        k_spec = PETITION_KINDS.get(p.get("kind"))
        why = fill(k_spec["why"], p) if k_spec else ""
        with ie._PUMP_LOCK:
            prev_loc = locations.get(cid)
            locations[cid] = p_room
            res = None
            try:
                res = ie._stage_arrival(
                    conn, {"cid": cid, "name": name, "fort_id": fort},
                    {"opening": "", "urgent": False, "why": why,
                     "flags": {"petition": {"id": p["id"], "kind": p["kind"]}}},
                    locations, pid, events, p_room, cordial=True, now_min=now_min)
            finally:
                if res != "seek_player":
                    # The beat did not land (a barred door, a lord with another at hand):
                    # he goes back where he stood - the placement was the arrival. A soul who stood
                    # nowhere on the map goes back to nowhere: no `None` location is ever written.
                    if prev_loc is None:
                        locations.pop(cid, None)
                    else:
                        locations[cid] = prev_loc
            if res == "seek_player" and prev_loc != p_room:
                ie._room_change_effects(conn, locations, cid, prev_loc, p_room,
                                         True, True, pid, now_min=now_min)
    except Exception as exc:
        print(f"[petitions] staging skipped: {exc}")
        return False
    _mark_staged(conn, p["id"], now_min, res == "seek_player")
    return res == "seek_player"


# ------------------------------------------------- the manor (scarcity v2.19 item 9)
# A rich soul buys a manor of his lord: a dwelling in the county with a guest chamber, and the
# courtesy style that goes with it ("of <manor>"). NEVER a TitleNode and never land with a render:
# a Structure, a property record and a style. The price is REAL coin, soul's purse -> the lord's
# top title (purse.transfer, keyed on the soul, so a replayed grant pays once). His `home_id` is
# left where it is - at his employer's seat while he serves (wages_pay reads it, and a man who
# moved it to a bare county Structure would drop from the pay-roll) - the manor is a PROPERTY,
# kept in finance_state["manors"][cid] and on the Structure's own blob.
MANOR_PRICE_D = 2400            # £10, the price of a manor house and its style
MANOR_KEEP_D = 240              # the buyer keeps a pound in hand
MANOR_SELL_BASE = 0.35          # an NPC lord's chance to sell, before his temperament ...
MANOR_SELL_GREED_DIV = 200.0    # ... plus greed / 200 (axes are -100..100): the greedy sell, the open-handed less so
MANOR_W, MANOR_H = 14.0, 10.0   # the footprint of the manor house (local units, as the camp's)


def _date_ord(d):
    return int(d.toordinal()) if hasattr(d, "toordinal") else int(d)


def _manors_of(conn, state=None):
    if state is None:
        from db import finance_engine as fe
        state = fe._load_state(conn)
    m = state.get("manors")
    return m if isinstance(m, dict) else {}


def manor_of(conn, cid, state=None):
    """The soul's manor record {structure, county, name, style, price_d, day} or None. `state` is the
    finance_state a pass already holds (omit it to read the saved one)."""
    rec = _manors_of(conn, state).get(cid)
    return dict(rec) if isinstance(rec, dict) else None


def style_of(conn, cid, state=None):
    """The courtesy style the soul bought ("of Ashby Manor"), or ''. Narration for the dossier."""
    rec = manor_of(conn, cid, state)
    return str(rec.get("style") or "") if rec else ""


def _manor_name(name):
    parts = str(name or "").split()
    return f"{parts[-1] if parts else 'a'} Manor"


def manor_terms(conn, cid, lord, county="", state=None):
    """What a manor sale would be, nothing touched: {ok, reason, price, top, county, county_name,
    name, style, manor_name}. `top` is the lord's top title (the chest the price goes to). The county
    is the one named, else the county of the lord's seat, else the one the buyer lives in. ok is False
    (with the reason as narration) for a dead or unknown buyer, a lord with no seal to sell under, a
    soul who already has a manor, a county that cannot be found, or a purse that cannot pay the
    price and keep a pound. `state` is the finance_state a pass already holds (omit it to read the saved
    one)."""
    out = {"ok": False, "reason": "", "price": MANOR_PRICE_D, "top": "", "county": "",
           "county_name": "", "name": "", "style": "", "manor_name": ""}
    row = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.name, coalesce(c.is_dead, false), "
                       "coalesce(c.gold, 0)", {"c": cid})
    if not row or row[1]:
        out["reason"] = "The buyer is gone."
        return out
    out["name"] = row[0] or ""
    from db import feasts
    top = feasts.house_of(conn, lord).get("top") if lord else ""
    if not top:
        out["reason"] = "The lord holds no seal to sell a manor under."
        return out
    out["top"] = top
    if manor_of(conn, cid, state):
        out["reason"] = "He has a manor already."
        return out
    cty = county
    if not cty:
        try:
            from db import deeds, finance_engine as fe
            seat = fe._seat_fort(conn, top)
            cty = deeds.county_of_place(conn, seat) if seat else ""
        except Exception as exc:
            print(f"[petitions] manor seat county skipped: {exc}")
        cty = cty or feasts.home_ground(conn, cid)[0]
    cname = _first(conn, "MATCH (l:LocationNode {id: $l}) WHERE l.type = 'County' RETURN l.name",
                   {"l": cty}) if cty else None
    if not cname:
        out["reason"] = "There is no land to be had."
        return out
    out.update(county=cty, county_name=cname[0] or "", manor_name=_manor_name(row[0]))
    out["style"] = f"of {out['manor_name']}"
    if int(row[2]) - MANOR_PRICE_D < MANOR_KEEP_D:
        out["reason"] = "He can no longer pay for it."
        return out
    out["ok"] = True
    return out


def ask_manor(conn, cid, lord, d, county="", state=None):
    """Soul `cid`, who can pay, asks his lord `lord` to sell him a manor and its style (P3 calls this
    from the month's weighing). The PLAYER lord is asked by a petition (kind manor_grant: the docket,
    the talk and the council's `answer_petition` motion answer it as any other); an NPC lord answers
    on the spot, by temperament - a greedy lord sells (MANOR_SELL_BASE + greed / MANOR_SELL_GREED_DIV,
    one keyed roll on the pair and the month) - and a sale is made through grant_manor at once.
    `d` is the day (a date or its ordinal). -> {ok, how: 'petition'|'granted'|'refused'|'no',
    reason, ...} (a grant adds grant_manor's fields). `state` is the finance_state a pass already holds
    and will save (the monthly outlets pass it; omitted, the grant loads and saves its own). Never raises."""
    try:
        day = _date_ord(d)
        t = manor_terms(conn, cid, lord, county, state)
        if not t["ok"]:
            return {"ok": False, "how": "no", "reason": t["reason"]}
        if lord == _m().player_id(conn):
            from db import finance_model as fm
            rec = open_petition(
                conn, "manor_grant", cid, day, pid=lord, target_cid=lord,
                matter=f"a manor in {t['county_name']} and the style {t['style']}, for {fm.fmt_lsd(t['price'])}",
                extra={"county": t["county"], "price": t["price"]})
            return {"ok": bool(rec), "how": "petition",
                    "reason": "" if rec else "He cannot come before you now.", "petition": rec}
        from db import temperament
        greed = int((temperament.values_for(conn, [lord]).get(lord) or {}).get("greed", 0))
        p = MANOR_SELL_BASE + greed / MANOR_SELL_GREED_DIV
        h = (zlib.crc32(f"manor|{cid}|{lord}|{day // 30}".encode()) % 100_000) / 100_000.0
        if h >= p:
            return {"ok": False, "how": "refused", "reason": "The lord will not sell."}
        got = grant_manor(conn, cid, lord, day, county=t["county"], state=state)
        return {**got, "how": "granted" if got.get("ok") else "no"}
    except Exception as exc:
        print(f"[petitions] ask_manor skipped: {exc}")
        return {"ok": False, "how": "no", "reason": "The sale could not be made."}


def _make_manor(conn, sid, name, county, owner, style, price, day):
    """The manor house and its rooms, idempotent on `sid`: a Structure in the county with a hall and a
    guest chamber. EVERY string column is written (Kuzu law 10: never insert a node with a string
    NULL)."""
    if _first(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.id", {"s": sid}):
        return sid
    at = _first(conn, "MATCH (c:LocationNode {id: $c}) RETURN c.x, c.y", {"c": county})
    x, y = (float(at[0] or 0.0), float(at[1] or 0.0)) if at else (0.0, 0.0)
    w, h = MANOR_W, MANOR_H
    poly = [[0.0, 0.0], [w, 0.0], [w, h], [0.0, h], [0.0, 0.0]]
    conn.execute(
        "CREATE (s:LocationNode {id: $id, name: $n, type: 'Structure', x: $x, y: $y, elevation: 0.0, "
        "local_x: 0.0, local_y: 0.0, width: $w, height: $h, z_level: 0, polygon: $poly, "
        "footprint: '', visual_buildings: '', visual_roads: '', blob: $blob})",
        {"id": sid, "n": name, "x": x, "y": y, "w": w, "h": h, "poly": json.dumps([poly]),
         "blob": json.dumps({"manor": True, "owner_cid": owner, "style": style,
                             "price_d": int(price), "since_day": int(day)})})
    conn.execute("MATCH (c:LocationNode {id: $c}), (s:LocationNode {id: $s}) "
                 "CREATE (c)-[:CONTAINS]->(s)", {"c": county, "s": sid})
    rooms = (("hall", "Hall", {"room_role": "great_hall", "privacy": 0, "owner_cids": [],
                               "style": {"kind": "hall", "floor": "boards", "wall": "plaster"}}),
             ("guest", "Guest Chamber", {"room_role": "guest_chamber", "privacy": 1, "owner_cids": [],
                                         "style": {"kind": "chamber", "floor": "boards", "wall": "plaster"}}))
    for suffix, rname, blob in rooms:
        rid = f"{sid}_{suffix}"
        conn.execute(
            "CREATE (r:LocationNode {id: $id, name: $n, type: 'Room', x: $x, y: $y, elevation: 0.0, "
            "local_x: 0.0, local_y: 0.0, width: $w, height: $h, z_level: 0, polygon: $poly, "
            "footprint: '', visual_buildings: '', visual_roads: '', blob: $blob})",
            {"id": rid, "n": rname, "x": x, "y": y, "w": w / 2.0, "h": h, "poly": json.dumps([poly]),
             "blob": json.dumps(blob)})
        conn.execute("MATCH (s:LocationNode {id: $s}), (r:LocationNode {id: $r}) "
                     "CREATE (s)-[:CONTAINS]->(r)", {"s": sid, "r": rid})
    return sid


def manor_passes(conn, cid, heir, d):
    """A manor's owner has DIED (death_engine.kill, post-commit): the manor and its style pass to his
    ADULT heir `heir` (alive, of age, and with no manor of his own), else the manor is cleared from the
    book and reverts to the county's lord (the house stands, ownerless: nobody is the seigneur of it).
    A manor's Structure keeps the id of its FIRST buyer, so the owner is found in the book, not by id.
    -> {how: 'none'|'heir'|'cleared', heir, structure}. Never raises."""
    sid = f"manor_{zlib.crc32(str(cid).encode()) & 0xffffffff:08x}"
    try:
        from db import finance_engine as fe
        state = fe._load_state(conn)
        manors = state.get("manors")
        rec = manors.get(cid) if isinstance(manors, dict) else None
        if not isinstance(rec, dict):
            return {"how": "none"}
        day = _date_ord(d)
        new_owner = ""
        if heir and heir != cid and heir not in manors:
            hrow = _first(conn, "MATCH (c:Character {id: $c}) RETURN c.dob, coalesce(c.is_dead, false)", {"c": heir})
            if hrow and not hrow[1]:
                from db import ages
                age = None
                if hrow[0] is not None:
                    dob = hrow[0].date() if hasattr(hrow[0], "date") else hrow[0]
                    age = int((datetime.date.fromordinal(day) - dob).days // 365.25)
                if not ages.is_minor(age):
                    new_owner = heir
        manors.pop(cid, None)
        if new_owner:
            manors[new_owner] = {**rec, "inherited_from": cid}
        row = _first(conn, "MATCH (s:LocationNode {id: $s}) RETURN s.blob", {"s": rec.get("structure") or sid})
        if row:
            try:
                blob = json.loads(row[0]) if row[0] else {}
                blob["owner_cid"] = new_owner
                conn.execute("MATCH (s:LocationNode {id: $s}) SET s.blob = $b",
                             {"s": rec.get("structure") or sid, "b": json.dumps(blob)})
            except Exception as exc:
                print(f"[petitions] manor blob of {sid} skipped: {exc}")
        fe._save_state(conn, state)
        return {"how": "heir" if new_owner else "cleared", "heir": new_owner, "structure": rec.get("structure") or sid}
    except Exception as exc:
        print(f"[petitions] manor of {cid} at his death skipped: {exc}")
        return {"how": "none"}


def grant_manor(conn, cid, lord, d, county="", state=None):
    """The sale. The price goes from the soul's purse to the lord's top title (purse.transfer, keyed on
    the soul: a replay pays nothing twice and makes nothing twice), the manor Structure is made in
    the county with its guest chamber, the property and the courtesy style are recorded on
    finance_state["manors"][cid]. `state` is the finance_state a pass already holds and will save;
    omitted, this loads and saves its own (an action: the petition's grant). home_id is NOT touched.
    -> {ok, reason, structure, county, name, style, price_d}."""
    t = manor_terms(conn, cid, lord, county, state)
    if not t["ok"]:
        return {"ok": False, "reason": t["reason"]}
    from db import purse
    day = _date_ord(d)
    moved = purse.transfer(conn, (purse.CHAR, cid), (purse.TITLE, t["top"]), t["price"],
                           f"A manor sold to {t['name']}", key=f"manor|{cid}", day_ord=day)
    if moved != t["price"]:
        return {"ok": False, "reason": "The coin could not be counted out."}
    sid = f"manor_{zlib.crc32(str(cid).encode()) & 0xffffffff:08x}"
    _make_manor(conn, sid, t["manor_name"], t["county"], cid, t["style"], t["price"], day)
    own = state is None
    if own:
        from db import finance_engine as fe
        state = fe._load_state(conn)
    state.setdefault("manors", {})[cid] = {
        "structure": sid, "county": t["county"], "name": t["manor_name"], "style": t["style"],
        "price_d": int(t["price"]), "day": day, "lord": lord}
    try:
        from db import soul_spend
        soul_spend.earmark_spent(state, cid, t["price"])      # the coin is out of his hoard (a death this month loses no more)
        soul_spend.outlet_booked(state, "manor", t["price"])  # the month's account counts a manor once it is PAID
    except Exception as exc:
        print(f"[petitions] manor earmark skipped: {exc}")
    if own:
        fe._save_state(conn, state)
    return {"ok": True, "reason": "", "structure": sid, "county": t["county"],
            "name": t["manor_name"], "style": t["style"], "price_d": int(t["price"])}
