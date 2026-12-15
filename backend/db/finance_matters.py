"""
finance_matters — what the council hears about money (finances II, D7).

Two doors, both structured. (1) The ACUTE fiscal matter: on a sitting day
under fiscal pressure the chair reads a money matter instead of the county's
trouble, and it carries a motion_spec the division can carry or lose.
(2) The lord's AGENDA: the {kind, args} motions he has queued per title (the
book's "Queue for council"), kept by db/matters.py and put to the table one
at a time.

The lines here are NARRATION the chair reads (the matter line is already
mechanical in council_session.opening_words); the chair's QUESTION on it is
the model's, as today (council_division.propose_motion). Nothing here is a
soul's spoken line.
"""
import datetime

from db import finance_model as fm

# Priority order of the acute matters: the one that cannot wait comes first.
PRIORITY = ("skim_found", "loan_missed", "geld", "loan_due", "arrears", "riot",
            "dearth", "unrest", "banditry", "wreck", "stalled_work",
            "marshal_ask", "steward_ask", "claim_found")

UNREST_AT = 50
BANDITRY_AT = 40
LOAN_DUE_WITHIN_D = 30


def _name(blob, fallback="the county"):
    return (blob or {}).get("name") or fallback


def _bare(key):
    """The unqualified key of a qualified one ('loan_due:loan_3' -> 'loan_due').
    Everything that reads a key by name (mark_heard, the dawn seed's EventNode
    id, PRIORITY) reads the bare form."""
    return str(key).split(":", 1)[0]


def _work_name(key):
    """A work's spoken name ('muster_yard' -> 'muster yard', 'ind:mill' ->
    'Mill works'). (bug inbox 10-21: the raw key reached prose - "begin the
    muster_yard at the county".) Resolves through finance_works.WORKS; an
    unknown key is de-snaked, never shown with its underscore, and an industry
    falls back to '<kind> works'."""
    s = str(key or "").strip()
    if not s or s in ("ind", "ind:"):
        return "work"
    if s.startswith("ind:"):
        kind = s.split(":", 1)[1].strip()
        if not kind:
            return "work"
        try:
            from db import finance_works as _fw
            n = (_fw.WORKS.get(f"ind:{kind}") or {}).get("name")
            if n:
                return str(n)
        except Exception:
            pass
        try:
            from db import econ_catalog as _ec
            ind = _ec.INDUSTRIES.get(kind)
            if ind and ind.get("name"):
                return f"{ind['name']} works"
        except Exception:
            pass
        return f"{kind.replace('_', ' ')} works"
    k = _bare(s)
    if not k or k == "ind":
        return "work"
    try:
        from db import finance_works as _fw
        n = (_fw.WORKS.get(k) or {}).get("name")
        if n:
            return str(n)
    except Exception:
        pass
    return k.replace("_", " ")


def _agenda_items_for(conn, state, title_id=""):
    items = []
    seen = set()
    ag = (state or {}).get("agenda") if isinstance(state, dict) else None
    if isinstance(ag, dict):
        order = ([title_id] if title_id and title_id in ag else []) + [
            k for k in sorted(ag) if k != title_id
        ]
        for k in order:
            for it in (ag.get(k) or ()):
                if isinstance(it, dict):
                    sig = (it.get("matter_id"), it.get("kind"), str(it.get("args")))
                    if sig not in seen:
                        seen.add(sig)
                        items.append(it)
    if conn is not None:
        try:
            from db import matters as _matters
            all_ag = _matters.all_agendas(conn) or {}
            order = ([title_id] if title_id and title_id in all_ag else []) + [
                k for k in sorted(all_ag) if k != title_id
            ]
            for k in order:
                for it in (all_ag.get(k) or ()):
                    if isinstance(it, dict):
                        sig = (it.get("matter_id"), it.get("kind"), str(it.get("args")))
                        if sig not in seen:
                            seen.add(sig)
                            items.append(it)
        except Exception:
            pass
    return items


def _pick_tabled_motion(agenda_items, motions):
    if not motions:
        return None
    for it in (agenda_items or ()):
        if not isinstance(it, dict):
            continue
        ik = it.get("kind") or ""
        iargs = dict(it.get("args") or {})
        for m_ in motions:
            if m_.get("kind") == ik and dict(m_.get("args") or {}) == iargs:
                return {"kind": m_["kind"], "args": dict(m_.get("args") or {})}
    return {"kind": motions[0]["kind"], "args": dict(motions[0].get("args") or {})}


def acute_matter(conn, state, title, county_blobs, day_ord):
    """-> {"key", "line", "motion": {"kind", "args"}} or None: the FIRST of
    all_acute_matters, with the bare key the dawn seed and mark_heard have
    always read ("qualified_key" rides beside it). Reads only the finance
    state and the county blobs the orchestrator hands over (durable facts),
    so a sitting minted today and one minted on replay agree."""
    found = all_acute_matters(conn, state, title, county_blobs, day_ord)
    if not found:
        return None
    entry = found[0]
    qkey, line, motion = entry[:3]
    if len(entry) > 3 and entry[3]:
        motions_list = list(entry[3])
        motion = _pick_tabled_motion(
            _agenda_items_for(conn, state, (title or {}).get("id", "")),
            motions_list,
        ) or motion
        return {
            "key": _bare(qkey),
            "qualified_key": qkey,
            "line": line,
            "motion": motion,
            "motions": motions_list,
        }
    return {"key": _bare(qkey), "qualified_key": qkey, "line": line,
            "motion": motion}


def _opening_hidden(last, county_blobs):
    """Crime-flow D2: the opening skim is known only to the chancellor (and the
    steward) until his walk-up surfaces it (opening_hook.issue_surfaced_day):
    no card before then, on any reader of this one source."""
    if not str(last.get("deed_id") or "").startswith("deed_opening_") or last.get("told"):
        return False
    try:
        from db import opening_hook as _oh
        for b in (county_blobs or {}).values():
            if (isinstance(b, dict) and b.get("issue_kind") == "steward_skim"
                    and not _oh.is_surfaced(b)):
                return True
    except Exception as exc:
        print(f"[finance] opening skim gate skipped: {exc}")
    return False


def _word_not_come(conn, last, title):
    """FR11d K5: an audit finding carried on the auditor's word (finance_audit by_word) stays off
    the board until that word has reached the lord - he holds none of the found deeds yet. Not
    while he is away either: the letter brings it, not the dawn."""
    if not last.get("by_word") or conn is None:
        return False
    holder = (title or {}).get("holder") or ""
    dids = [d for d in (last.get("deed_ids") or [last.get("deed_id")]) if d]
    if not holder or not dids:
        return False
    try:
        from db import deeds
        return not any(deeds.via_of(conn, holder, d) for d in dids)
    except Exception as exc:
        print(f"[finance] audit word check skipped (shown): {exc}")
        return False


def all_acute_matters(conn, state, title, county_blobs, day_ord,
                      include_claims=True, econ_st=None):
    """Every active acute matter, in PRIORITY order: [(qualified_key, line,
    motion[, motions])]. A matter that can stand twice at once carries its
    instance in its key (loan_due:<loan_key>, loan_missed:<loan_key>,
    dearth:<county>, banditry:<county>, wreck:<wreck_id>, stalled_work:<county>,
    and riot/unrest:<county>), so two of a kind never collide; the bare key is
    everything before the first ':'. The docket passes include_claims=False: the
    military adapter reads the lawful causes itself and owns the claim matters
    (one world-context build, not two)."""
    tid = title["id"]
    counties = list(county_blobs or {})
    found = []
    agenda_items = _agenda_items_for(conn, state, tid)

    if econ_st is None and conn is not None:
        try:
            from db import econ as _econ
            econ_st = _econ.load(conn)
        except Exception as exc:
            print(f"[finance] econ load for matters skipped: {exc}")
            econ_st = None

    # A skim the audit found: the gravest matter at the board.
    last = (state.get("audit_last") or {}).get(tid) or {}
    if (last.get("found") and not last.get("heard") and not _opening_hidden(last, county_blobs)
            and not _word_not_come(conn, last, title)):
        found.append(("skim_found",
                      "false stewardship — the audit found coin gone from the "
                      f"chest, {fm.fmt_lsd(int(last.get('total_pence') or 0))} of it",
                      {"kind": "dismiss_officer", "args": {"office": "steward"}}))

    # Loans: a missed quarter, then one falling due within the month.
    sched = state.get("loan_sched") or {}
    missed = state.get("loan_missed") or {}
    loans = state.get("loans") or {}
    for key in sorted(sched):
        # balance from the schedule; day_due and the name from the record
        s = dict(loans.get(key) or {})
        s.update(sched[key] or {})
        if int(s.get("amount") or 0) <= 0:
            continue
        who = s.get("creditor_name") or "the creditor"
        if key in missed:
            found.append((f"loan_missed:{key}",
                          f"the debt to {who} — the quarter day is past and "
                          f"{fm.fmt_lsd(int(s['amount']))} stands unpaid",
                          {"kind": "repay_loan", "args": {"loan_key": key,
                                                          "pence": int(s["amount"])}}))
        elif 0 <= int(s.get("day_due") or 0) - day_ord <= LOAN_DUE_WITHIN_D:
            found.append((f"loan_due:{key}",
                          f"the debt to {who} — {fm.fmt_lsd(int(s['amount']))} "
                          "falls due on the quarter day",
                          {"kind": "repay_loan", "args": {"loan_key": key,
                                                          "pence": int(s["amount"])}}))

    pend = (state.get("geld") or {}).get("pending")
    if pend:
        found.append(("geld", f"the king's geld — {fm.fmt_lsd(int(pend['amount']))} "
                              "demanded of the county",
                      {"kind": "pay_geld", "args": {}}))

    if int((state.get("arrears") or {}).get(tid, 0)) >= 1:
        found.append(("arrears", "the household's wages, which the chest could not "
                                 "meet last month",
                      {"kind": "set_policy", "args": {"table": "lean"}}))

    unrest = int((state.get("unrest") or {}).get(tid, 0))
    for cid in counties:
        blob = county_blobs.get(cid) or {}
        if isinstance(econ_st, dict):
            try:
                from db import econ as _econ
                from db import econ_catalog as _ec
                band = _econ.band_of(econ_st, cid)
                if band in (_ec.BAND_DEARTH, _ec.BAND_FAMINE):
                    dearth_motions = [
                        {"kind": "econ_open_barn", "args": {"county_id": cid}},
                        {"kind": "econ_buy_grain", "args": {"county_id": cid}},
                        {"kind": "econ_forbid_export", "args": {"county_id": cid}},
                        {"kind": "econ_assize", "args": {"county_id": cid}},
                        {"kind": "econ_remit", "args": {"county_id": cid}},
                    ]
                    found.append((
                        f"dearth:{cid}",
                        f"the dearth in {_name(blob)}, where the stores are thin and the folk go hungry",
                        _pick_tabled_motion(agenda_items, dearth_motions),
                        dearth_motions,
                    ))
            except Exception as exc:
                print(f"[finance] dearth matter skipped for {cid}: {exc}")
        if unrest >= 85 or (state.get("matters") or {}).get(tid, {}).get("kind") == "riot":
            found.append((f"riot:{cid}", f"the folk of {_name(blob)}, who have risen against "
                                  "the reeves and pay nothing",
                          {"kind": "set_policy", "args": {"alms": "open"}}))
        elif unrest >= UNREST_AT:
            found.append((f"unrest:{cid}", f"the grumbling at the wells of {_name(blob)}",
                          {"kind": "set_tax", "args": {"rate": "light"}}))
        if int(blob.get("banditry") or 0) >= BANDITRY_AT:
            found.append((f"banditry:{cid}", f"the roads of {_name(blob)}, which the bandits "
                                      "hold more than the reeves do",
                          {"kind": "patrol_road", "args": {"county_id": cid, "patrol": 1}}))
        if isinstance(econ_st, dict):
            wrecks = econ_st.get("wrecks")
            if isinstance(wrecks, dict):
                for wid in sorted(wrecks):
                    w = wrecks.get(wid)
                    if not isinstance(w, dict) or w.get("county") != cid:
                        continue
                    if str(w.get("status") or "open") != "open":
                        continue
                    w_day = int(w.get("day") or 0)
                    if w_day > 0 and day_ord and (int(day_ord) - w_day) > 30:
                        continue
                    wreck_motions = [
                        {"kind": "econ_claim_wreck", "args": {"wreck_id": wid}},
                        {"kind": "econ_return_wreck", "args": {"wreck_id": wid}},
                    ]
                    found.append((
                        f"wreck:{wid}",
                        f"a wrecked cog washed ashore on the coast of {_name(blob)}",
                        _pick_tabled_motion(agenda_items, wreck_motions),
                        wreck_motions,
                    ))
        act = ((blob.get("works") or {}).get("active") or {})
        if act and int(act.get("stalled") or 0) >= 1:
            found.append((f"stalled_work:{cid}",
                          f"the {_work_name(act.get('key'))} at {_name(blob)}, which stands "
                          "half-built for want of coin",
                          {"kind": "start_work", "args": {"county_id": cid,
                                                          "key": act.get("key", "")}}))

    # The officers' asks. One that its officer is on his way to raise IN PERSON
    # (finance_elbow's hold, bug inbox 10-31) is withheld HERE, at the one
    # source the docket, its count, the Chronicle and the council's own fiscal
    # matter all read - so they agree - unless the lord has already tabled it.
    # A works ask whose county already has a work under way is not asked twice.
    goals = (state.get("officer_goals") or {}).get(tid) or {}
    now_abs = _now_of(conn)
    for office, bare, who in (("marshal", "marshal_ask", "the marshal"),
                              ("steward", "steward_ask", "the steward")):
        g = goals.get(office)
        if not g:
            continue
        motion = {"kind": g.get("kind", ""), "args": dict(g.get("args") or {})}
        if _works_underway(g, county_blobs):
            continue
        if _withheld(state, tid, office, now_abs, g) and not _on_agenda(agenda_items, motion):
            continue
        line_g = g
        if g.get("kind") == "start_work" and not (g.get("args") or {}).get("place_name"):
            _pn = start_site(conn, state, g.get("args"), title.get("holder") or None)[1]
            if _pn:             # the line names the real site, not "the county"
                line_g = dict(g, args=dict(g.get("args") or {}, place_name=_pn))
        found.append((bare, _goal_line(who, line_g, county_blobs), motion))

    # A claim the officers found, not yet put to the table (military options).
    if include_claims:
        found.extend(_claims_found(conn))

    rank = {k: i for i, k in enumerate(PRIORITY)}
    found.sort(key=lambda f: rank.get(_bare(f[0]), 99))   # stable: ties keep their order
    return found


# The war catalog's two claim-based causes (db/war_catalog.py): "a claim of
# blood" (CLAIM_ON kind 'succession') and "a claim pressed" (the kinds in
# war_catalog.CLAIM_KINDS: fabricated, forged, de_jure). Matched by CAUSE id as
# lawful_causes names them, never by guessing the claim's kind: a fabricated
# claim the chancellor spent ninety days on must reach the table too.
CLAIM_CBS = ("cb_succession", "cb_claim")


def _claims_found(conn):
    """Every claim cause lawful_causes would let the lord press that the
    council has not yet heard: [("claim_found:<cb>:<def_top>", line, motion)].
    Best-effort: war is its own world. The cheap CLAIM_ON read first keeps a
    lord who holds no claim of any kind from paying for a war context."""
    out = []
    try:
        from db import war_declare
        from db import war_engine as we
        pid, _top, _kind = we._player_war_title(conn)
        if not pid:
            return out
        res = conn.execute("MATCH (c:Character {id: $p})-[cl:CLAIM_ON]->(t:TitleNode) "
                           "RETURN t.id ORDER BY t.id", {"p": pid})
        if not res.has_next():
            return out
        for c in (we.lawful_causes(conn).get("causes") or []):
            if c["cb"] in CLAIM_CBS and not war_declare.is_heard(
                    conn, c["cb"], c["def_top"]):
                name = c["line"].rsplit("against ", 1)[-1].rstrip(".")
                out.append((f"claim_found:{c['cb']}:{c['def_top']}",
                            f"the claim the officers found, to press against {name}",
                            {"kind": "press_claim",
                             "args": {"cb": c["cb"], "def_top": c["def_top"],
                                      "def_name": name}}))
    except Exception as exc:
        print(f"[council] claim matter skipped: {exc}")
    return out


def _claim_found(conn):
    """The first claim matter, or None (the single-slot shape callers had)."""
    found = _claims_found(conn)
    return found[0] if found else None


def _now_of(conn):
    """The world's minute (GameState), or None with no conn / no clock - and
    None is never withheld (a pure call reads the asks as it always did)."""
    if conn is None:
        return None
    try:
        from db import drama_engine
        return int(drama_engine.now_abs(conn)) or None
    except Exception as exc:
        print(f"[finance] clock read for the elbow holds skipped: {exc}")
        return None


def _withheld(state, tid, office, now_abs, goal):
    try:
        from db import finance_elbow
        return finance_elbow.withheld(state, tid, office, now_abs, goal)
    except Exception as exc:
        print(f"[finance] elbow hold read skipped: {exc}")
        return False


def _on_agenda(agenda_items, motion):
    for it in agenda_items or ():
        if (isinstance(it, dict) and it.get("kind") == motion.get("kind")
                and dict(it.get("args") or {}) == dict(motion.get("args") or {})):
            return True
    return False


def _works_underway(goal, county_blobs):
    """A start_work / build_walls ask whose county already has a work under
    way: settled (decreed from the walk-up, handed on, carried) - it is not
    asked again while the work stands."""
    if (goal or {}).get("kind") not in ("start_work", "build_walls"):
        return False
    args = goal.get("args") or {}
    cid = args.get("county_id")
    blobs = county_blobs or {}
    if cid:
        return bool(((blobs.get(cid) or {}).get("works") or {}).get("active"))
    key = args.get("key")
    return bool(key) and any(
        (((b or {}).get("works") or {}).get("active") or {}).get("key") == key
        for b in blobs.values())


# P10: who pays a town wall, as the chair and the rolls say it (narration, fixed).
_PAYER_WORDS = {"lord": "at the chest's cost", "shared": "the cost shared with its burgesses",
                "burgesses": "paid by its burgesses"}


def start_site(conn, state, args, lord_cid=None):
    """(where_text, place_name) of where a proposed start_work would stand, as the
    Economy book's view() resolves it (work_sites.resolve, read-only, the same
    visibility rules for this lord); ('', '') when it cannot stand or on any fault -
    the council names no site the works system does not."""
    try:
        from db import work_sites
        args = args or {}
        cid, key = str(args.get("county_id") or ""), str(args.get("key") or "")
        if conn is None or not cid or not key:
            return "", ""
        r = work_sites.resolve(conn, state, cid, key, lord_cid=lord_cid,
                               place_id=args.get("place_id") or None, slot=False)
        if not r.get("ok"):
            return "", ""
        return str(r.get("where_text") or ""), str(r.get("place_name") or "")
    except Exception:
        return "", ""


def work_phrase(args, county):
    """'the mill at Payshire'; a town wall names its town and who pays it (P10):
    'the town walls of Ashford, the cost shared with its burgesses'."""
    args = args or {}
    name = _work_name(args.get("key"))
    place = str(args.get("place_name") or "").strip()
    if args.get("key") != "town_walls" or not place:
        # the site the works system resolves, whenever it is known (Neon diff
        # review 11-22: a named county hid it - "the mill at Northvale")
        return f"the {name} at {place or county}"
    pay = _PAYER_WORDS.get(str(args.get("paid_by") or "lord"), _PAYER_WORDS["lord"])
    return f"the {name} of {place}, {pay}"


def _goal_line(who, goal, county_blobs):
    kind = goal.get("kind", "")
    args = goal.get("args") or {}
    county = _name(county_blobs.get(args.get("county_id")) if county_blobs else None)
    if kind == "start_work":
        return f"{who}'s wish to begin {work_phrase(args, county)}"
    if kind == "raise_retinue":
        return f"{who}'s wish for more sworn men in the hall"
    if kind in ("patrol_road", "hunt_road"):
        return f"{who}'s wish to put men on the roads of {county}"
    if kind in ("build_walls",):
        return f"{who}'s wish to raise the walls"
    if kind == "set_policy":
        return f"{who}'s wish to open the alms"
    return f"{who}'s standing ask"


# The dungeon's fates as the chair names them (Realm Statecraft 2.4, D5).
# Plain narration; orchestrator-reviewed.
_PRISONER_FATE_WORDS = {
    "release": "be set free without price",
    "ransom": "be held for ransom",
    "execute": "be put to death",
    "sacrifice": "be given to the gods",
    "concubine": "be taken as the lord's concubine",
    "conversion": "be made to take the lord's faith",
    "torture": "be put to the question",
    "price": "buy freedom at the lord's price",
    "banish": "be banished from the lord's lands",
    "recruit": "be offered a place at the lord's court",
}


def _prisoner_fate_line(args, names=None):
    who = (names or {}).get(args.get("cid")) or args.get("name") or "the prisoner"
    what = _PRISONER_FATE_WORDS.get(args.get("fate") or "", "be judged")
    return f"the lord's wish that {who}, held in his cells, should {what}"


_INST_THING = {"match_offer": "offer of a match", "alliance_offer": "offer of alliance",
               "call_to_arms": "call to arms", "peace_offer": "terms of peace",
               "ransom_demand": "demand of ransom", "price_demand": "demand for freedom",
               "war_warning": "warning of war", "rising_demand": "claimant's demand",
               "kings_peace": "command of the king's peace", "summons": "summons to war"}
_INST_CHOICE = {"accept": "to accept it", "refuse": "to refuse it", "join": "to join him",
                "pay": "to pay it", "counter_ransom": "to offer coin instead",
                "answer_call": "to ride himself",
                "send_banners": "to send his banners", "beg_off": "to beg off"}


def _ask_of_lord(ask):
    """petitions.ask_of_lord, guarded (a petition's ask in the third person)."""
    try:
        from db import petitions
        return petitions.ask_of_lord(ask)
    except Exception as exc:
        print(f"[finance] petition ask unread: {exc}")
        return str(ask or "")


def proposal_line(proposal, county_blobs, names=None):
    """The lord's queued proposal, as the chair reads it."""
    if not proposal:
        return ""
    kind = proposal.get("kind", "")
    args = proposal.get("args") or {}
    county = _name((county_blobs or {}).get(args.get("county_id")))
    lines = {
        "start_work": f"the lord's wish to begin {work_phrase(args, county)}",
        "take_loan": f"the lord's wish to borrow from {args.get('creditor_kind') or args.get('kind') or 'a creditor'}",
        "repay_loan": "the lord's wish to clear a debt from the chest",
        "set_tax": f"the lord's wish to set the render {args.get('rate', 'customary')}",
        "set_policy": "the lord's wish to change the household's keeping",
        "raise_retinue": (
            f"the lord's wish to keep {args['n']} sworn men"
            if "n" in args
            else "the marshal's wish to send for a knight to take the hall's service"
        ),
        "patrol_road": f"the lord's wish to put men on the roads of {county}",
        "hunt_road": f"the lord's wish to hunt the roads of {county}",
        "sponsor_train": "the lord's wish to send a train to market at the chest's cost",
        "tallage": f"a tallage on {county}",
        "pay_geld": "the king's geld",
        "dismiss_officer": f"the putting-out of the {args.get('office', 'steward')}",
        "build_walls": "the raising of the walls",
        "audit": "an audit of the accounts",
        "press_claim": f"the lord's wish to press his claim upon {args.get('def_name') or 'a rival'}",
        "press_independence": f"the lord's wish to renounce his oath to {args.get('def_name') or 'his liege'}",
        "prisoner_fate": _prisoner_fate_line(args, names),
        "press_case": f"the lord's wish to bring {args.get('doer_name') or 'the accused'} to answer for {args.get('matter') or 'a wrong'}",
        "pardon_case": f"the lord's wish to pardon {args.get('name') or 'the accused'} of {args.get('matter') or 'the charge'}",
        "inquire": f"the lord's wish to have {args.get('officer_name') or 'an officer'} look into {args.get('case_label') or 'the matter'}",
        "charge_suspect": f"the lord's wish to charge {args.get('accused_name') or 'a suspect'} with {args.get('case_label') or 'the matter'}",
        "close_inquiry": f"the lord's wish to close the inquiry into {args.get('case_label') or 'the matter'}, no fault found",
        # crime-flow E: the case's table-only courses
        "search_suspect": f"the lord's wish to have {args.get('target_name') or 'a suspect'}'s chamber searched over {args.get('case_label') or 'the matter'}",
        "watch_suspect": f"the lord's wish to have {args.get('watched_name') or args.get('target_name') or 'a suspect'} watched over {args.get('case_label') or 'the matter'}",
        "read_letters_suspect": f"the lord's wish to have {args.get('watched_name') or args.get('target_name') or 'a suspect'}'s letters read over {args.get('case_label') or 'the matter'}",
        "release_sentence": f"the lord's wish to release {args.get('name') or 'a prisoner'} from the gaol before the term is served",
        "answer_instrument": f"the lord's answer to {args.get('from_name') or 'a letter'}'s {_INST_THING.get(args.get('kind'), 'letter')}: {_INST_CHOICE.get(args.get('choice'), 'to answer it')}",
        # The council must know WHICH answer it votes on, and hear the ask in
        # the third person (petitions.ask_of_lord).
        "answer_petition": (f"{args.get('name') or 'a petitioner'}'s petition for "
                            f"{_ask_of_lord(args.get('ask')) or 'a favour'}: to "
                            f"{'refuse' if args.get('choice') == 'refuse' else 'grant'} it"),
        # matters epic P6b (Opus text, verbatim)
        "settle_feud": f"the lord's wish to command an end to {args.get('name') or 'a'}'s quarrel with him",
        "succession_clause": f"that {args.get('name') or 'the child'} stand in the succession {'by age' if args.get('clause') == 'full' else 'behind every trueborn sibling'}",
        "post_handoff": (f"the lord's wish to seat {args.get('incoming_name') or 'another'} as "
                         f"{args.get('post_words') or 'the holder of a post'} in place of "
                         f"{args.get('outgoing_name') or 'its holder'}"),
        "econ_open_barn": f"the lord's wish to open the barns to the folk of {county}",
        "econ_buy_grain": f"the lord's wish to buy emergency grain for {county}",
        "econ_forbid_export": f"the lord's wish to forbid the carrying of food out of {county}",
        "econ_assize": f"the lord's wish to set an assize of bread in {county}",
        "econ_remit": f"the lord's wish to remit the render in kind of {county}",
        "econ_claim_wreck": "the lord's wish to claim the wrecked cargo for the hall",
        "econ_return_wreck": "the lord's wish to restore the wrecked cargo to its merchants",
    }
    return lines.get(kind, "the lord's proposal")


def mark_heard(state, title_id, key):
    """A matter put once is not put every sitting: the found skim is marked
    heard; the rest clear themselves as the pressure lifts. A qualified key
    ('riot:<county>') is read by its bare name."""
    key = _bare(key)
    if key == "skim_found":
        last = (state.get("audit_last") or {}).get(title_id)
        if last:
            last["heard"] = True
    if key == "riot":
        (state.get("matters") or {}).pop(title_id, None)
    # An officer's ask, settled (decreed, carried, handed on): it leaves the
    # docket for the month - next month's strike asks again if it still wants.
    # Without this an ask decreed in the walk-up stood in the docket at once,
    # and a relative ask (raise_retinue {"by": 1}) decreed again hired twice.
    office = {"steward_ask": "steward", "marshal_ask": "marshal"}.get(key)
    if office:
        ((state.get("officer_goals") or {}).get(title_id) or {}).pop(office, None)
        ((state.get("elbow_holds") or {}).get(title_id) or {}).pop(office, None)
