"""
finance_elbow — the steward at the lord's elbow (finances II, D10).

On the day something of the chest cannot wait — a loan's day within the
week or past, the king's geld landed, the first month in arrears, a train
of the lord's lost on the road, an audit's finding — the steward comes to
the lord where he stands and says so. This is the valet's own machinery
(valet_engine.intro_pass → idle_engine._stage_arrival): the approach beat,
one per room, queued behind whatever beat already waits, walked in through
the door. His WORDS are the model's (`why` is handed to the opener writer;
no canned line); the ASK rides the beat's flags so the FACTS block and the
client know what he came about.

One ask is staged once (finance_state.elbow_done[key]); a staging that
could not land (the lord away, a sitting live, a pastime) is simply asked
again next pulse. Never while the lord's circle sits.

The officers' own asks (bug inbox 10-31) - the opening of the books' and a
month's steward / marshal ask - are RAISED IN PERSON first: withheld from the
docket by a timed hold (see "the elbow holds" below) until the walk-up is
delivered, the door is sealed against him, or six game hours pass; latched
done at DELIVERY, and the matter rides the beat (matter_offer) so the talk
offers its own verbs.
"""
import datetime

from db import finance_model as fm

LOAN_SOON_D = 7
RETRY_MIN = 180          # a staged ask that fizzled waits three hours of world time


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def pending_ask(state, title_id, day_ord, now_min=None):
    """The one ask that cannot wait today and is told IN PERSON, or None:
    {key, kind, args, why}. Only what is truly pressing walks up to the lord
    (user, 2026-11-03): a theft found by the audit, a train lost on the road.
    The loan's day, the king's geld and the first month in arrears used to
    walk up too; they reach him now as the matter's own letter (the demand,
    the writ) or the steward's digest (db/bearer.py), and their cards join the
    docket when he opens it."""
    last = (state.get("audit_last") or {}).get(title_id) or {}
    # Crime-flow D1/W1: the chancellor walks up with a finding no earlier than
    # DAY 3 (Day 1 is the building, Day 2 the steward's books), even when
    # Day 2's paced slot is free.
    from db.world_start import START_DATE
    # ...and never before 09:00 on Day 3 (FR1: the scenario saw him walk up at midnight)
    _at = int(now_min) if now_min is not None else int(day_ord or 0) * 1440 + 9 * 60
    # FR11d K5: an audit whose finding rides the auditor's word (by_word) never walks up here
    # too - only the opening skim (opening_hook._make_skim) is the chancellor's elbow walk-up.
    if (last.get("found") and not last.get("told") and not last.get("by_word")
            and _at >= (START_DATE.toordinal() + 2) * 1440 + 9 * 60):
        return {"key": f"audit|{title_id}|{last.get('day', 0)}", "kind": "dismiss_officer",
                "args": {"office": "steward"},
                "why": "the chancellor's audit found coin gone from the chest — this is "
                       "the CHANCELLOR'S word to bring, not the steward's. " + _onboard(),
                # told at DELIVERY (on_arrival_raised): the finding's card is held
                # out of the docket until the chancellor has said it (db/bearer.py)
                "latch_at_delivery": True,
                "flags_extra": {"bearer_walk": {
                    "matter_id": f"fiscal:{title_id}:skim_found",
                    "audit": {"title_id": title_id}}}}
    for t_ in (state.get("tidings") or [])[-3:]:
        if "train" in t_ and ("taken" in t_ or "lost" in t_) and "your" in t_:
            return {"key": f"train|{t_[:40]}", "kind": "patrol_road", "args": {},
                    "why": f"word has come that {t_}; the lord's coin is gone with it"}
    return None


# Day one (bug inbox 10-31, "this matter needs to be discussed personally"):
# the steward is the second voice the lord meets - soon after the page's
# introduction, not an hour and a half later while his ask sat in the docket.
INTRO_GAP_MIN = 15       # the books wait this long after the page's introduction


# ---------------------------------------------------------------- the elbow holds
# An officer's ask (finance_state.officer_goals[tid][office]) is RAISED IN PERSON
# first (bug inbox 10-31). When a month's strike writes a NEW ask, a timed hold
# is minted beside it: state["elbow_holds"][tid][office] = {sig, until_min,
# raised}. While the hold stands unraised and unexpired the ask is WITHHELD at its
# one source (finance_matters.all_acute_matters: the docket, its count, the
# Chronicle and the council's own fiscal matter all agree), and from the
# Economy book's "What the officers ask". It is released - raised - when the
# officer's walk-up is DELIVERED (/api/room -> on_arrival_delivered), when the
# door is sealed against him, or when the hold lapses (HOLD_MIN). A missing,
# mismatched, raised or expired hold is NOT withheld: an old save, or a probe
# that seeds officer_goals by hand, behaves exactly as before.

HOLD_MIN = 360           # six game hours, the January letter's own hold
GOAL_OFFICES = ("steward", "marshal")
ASK_OF = {"steward": "steward_ask", "marshal": "marshal_ask"}
_LAPSE = {"next": None, "booted": False}      # earliest unraised until_min (None: unread)
_OPENING_WAIT = {"until": 0}                  # day one: the steward's books are awaited
LETTER_LEAD = 60         # the pace looks this far ahead of a held letter's run-out (a held letter past its hold is the post's)
_LAPSE_LETTER = {"next": 10 ** 12}            # earliest (held_until - LETTER_LEAD) of a held opening letter


def note_letter_hold(until_min):
    """lord_day held the January letter until `until_min`: the pace's carry looks at it near then."""
    _LAPSE_LETTER["next"] = min(int(_LAPSE_LETTER["next"]), int(until_min) - LETTER_LEAD)


def goal_sig(goal):
    """[kind, args] of an officer goal (the hold's identity), or None."""
    if not isinstance(goal, dict):
        return None
    return [str(goal.get("kind") or ""), dict(goal.get("args") or {})]


# The officers' building asks: they come by letter only (user 11-29).
BUILDING_KINDS = ("start_work", "build_walls")


def withheld(state, tid, office, now_min, goal=None):
    """True while `office`'s ask on `tid` waits to be raised in person: a hold
    for exactly this ask, not raised, not lapsed. now_min None (no clock to
    read) is never withheld; nor is a building ask (by letter only - a hold
    an older save still carries for one is ignored)."""
    if now_min is None:
        return False
    if goal is None:
        goal = ((state.get("officer_goals") or {}).get(tid) or {}).get(office)
    sig = goal_sig(goal)
    if sig is None or sig[0] in BUILDING_KINDS:
        return False
    h = ((state.get("elbow_holds") or {}).get(tid) or {}).get(office)
    if not isinstance(h, dict) or h.get("raised"):
        return False
    if int(now_min) >= int(h.get("until_min") or 0):
        return False
    return h.get("sig") == sig


def _note_lapse(until_min):
    if _LAPSE["next"] is not None:
        _LAPSE["next"] = min(int(_LAPSE["next"]), int(until_min))


def _carrier_cid(conn, state, pid, tid, office):
    if office == "steward":
        cid = ((state.get("steward") or {}).get(tid) or {}).get("cid") or ""
        if not cid and conn is not None and pid:
            cid = _officer_cid(conn, pid, "steward")
        return cid
    return _officer_cid(conn, pid, office) if (conn is not None and pid) else ""


def mint_holds(conn, state, tid, old_goals, new_goals, now_min, pid=None):
    """finance_sweep.after_commit's hook, as it writes officer_goals[tid]: a NEW
    [kind, args] an officer sits to bring gets a hold of HOLD_MIN; an ask that
    stands unchanged keeps the hold it had (raised or not); a seat with no ask,
    or no officer in it to walk up, holds nothing (it goes to the docket at once)."""
    if now_min is None:
        return
    if (state.get("elbow_done") or {}).get(f"opening_books|{tid}") is not None:
        # Past the opening of the books an officer's month ask is not raised in
        # person: it reaches the lord in his officer's digest letter
        # (db/bearer.py, user 2026-11-03). Only day one's walk-up is kept.
        state.get("elbow_holds", {}).pop(tid, None)
        return
    if conn is not None and pid:
        # The docket builds the officers' asks for the COUNCIL title only
        # (matters._adapt_finance): a hold on a secondary title would be
        # withheld from nothing and raised by nobody.
        try:
            from db import matters
            dt = matters.council_title_id(conn, pid)
            if dt and tid != dt:
                return
        except Exception as exc:
            print(f"[elbow] council title read for the hold skipped: {exc}")
    holds = state.setdefault("elbow_holds", {}).setdefault(tid, {})
    old_goals = old_goals if isinstance(old_goals, dict) else {}
    for office in GOAL_OFFICES:
        sig = goal_sig((new_goals or {}).get(office))
        if sig is None or sig[0] in BUILDING_KINDS:
            # A building suggestion is never raised in person, day one included:
            # unheld, bearer.sweep puts it in his first digest letter (user 11-29).
            holds.pop(office, None)
            continue
        if goal_sig(old_goals.get(office)) == sig and office in holds:
            continue
        cid = ""
        try:
            cid = _carrier_cid(conn, state, pid, tid, office)
        except Exception as exc:
            print(f"[elbow] {office} read for the hold skipped: {exc}")
        if not cid or cid == pid:
            holds.pop(office, None)
            continue
        from db import opening_pace
        until = opening_pace.anchor(now_min) + HOLD_MIN     # day 1's holds run from day 2, 09:00
        holds[office] = {"sig": sig, "until_min": until, "raised": False}
        _note_lapse(until)
    if not holds:
        state["elbow_holds"].pop(tid, None)


def restamp_holds(conn, now_min, opening=True):
    """lord_day.pass_'s opening day: the strike just minted its holds against
    whatever clock the month read; the six hours run from THIS minute. With
    the January letter held (`opening`), marks the books as awaited (lord_day
    lets the steward past the beat gap)."""
    from db import finance_engine as fe, opening_pace
    state = fe._load_state(conn)
    n = 0
    now_min = opening_pace.anchor(now_min)   # the news opens day 2 at 09:00: the hours run from there
    for tid, offs in (state.get("elbow_holds") or {}).items():
        for office, h in (offs or {}).items():
            if isinstance(h, dict) and not h.get("raised"):
                h["until_min"] = int(now_min) + HOLD_MIN
                _note_lapse(h["until_min"])
                n += 1
    if n:
        fe._save_state(conn, state)
    if opening:
        _OPENING_WAIT["until"] = int(now_min) + HOLD_MIN
    return n


def opening_waiting(now_min, conn=None):
    """True while the day-one books are still awaited (cheap: no DB read). With a `conn`, a
    reload's first call restores the wait from the held letter first (sweep_holds' boot), so the
    steward still goes first when another door asks before lord_day's own sweep has run."""
    if conn is not None and not _LAPSE["booted"]:
        try:
            sweep_holds(conn, now_min)
        except Exception as exc:
            print(f"[elbow] boot restore for the wait skipped: {exc}")
    return int(now_min) < int(_OPENING_WAIT["until"] or 0)


def raise_hold(state, tid, office, lapsed=False):
    """The ask is raised (or lapsed): it enters the docket. -> True if it moved."""
    h = ((state.get("elbow_holds") or {}).get(tid) or {}).get(office)
    if not isinstance(h, dict) or h.get("raised"):
        return False
    h["raised"] = True
    if lapsed:
        h["lapsed"] = True
    return True


def _bump():
    try:
        from db import matters
        matters.bump_epoch()
    except Exception as exc:
        print(f"[elbow] matters epoch bump skipped: {exc}")


def _restore_opening_wait(conn, state, now_min, done):
    """A reload on day one, before the steward's walk-up: the held January
    letter (origin 'instrument', held_until in the future) whose title's
    opening_books is not yet done means the books are still awaited."""
    from db import opening_pace, post_engine
    changed = False
    if opening_pace.closed(now_min):
        # a save from before the pace, loaded on day one: its holds still run from day one's
        # clock. Re-anchor them to day 2, 09:00 (the pace's own anchor) so nothing lapses early.
        target = opening_pace.news_open() + HOLD_MIN
        for offs in (state.get("elbow_holds") or {}).values():
            for h in (offs or {}).values():
                if isinstance(h, dict) and not h.get("raised") and int(h.get("until_min") or 0) < target:
                    h["until_min"] = target
                    changed = True
        _note_lapse(target)
    prow = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id ORDER BY p.id LIMIT 1")
    if not prow:
        return changed
    pid = prow[0][0]
    until = 0
    for tid, rec in (state.get("steward") or {}).items():
        cid = (rec or {}).get("cid") or ""
        if not cid or cid == pid or f"opening_books|{tid}" in done:
            continue
        for l in _held_letters(conn, cid, pid, now_min):
            if l.get("origin") == "instrument":
                if opening_pace.closed(now_min) and int(l.get("held_until") or 0) < opening_pace.news_open() + HOLD_MIN:
                    l["held_until"] = opening_pace.news_open() + HOLD_MIN
                    post_engine.save_letter(conn, l)
                until = max(until, int(l.get("held_until") or 0))
                _LAPSE_LETTER["next"] = min(_LAPSE_LETTER["next"], int(l["held_until"]) - LETTER_LEAD)
    if until > int(_OPENING_WAIT["until"] or 0):
        _OPENING_WAIT["until"] = until
    return changed


def _carry_letters(conn, now_min):
    """THE PACE CARRIES a held opening letter whose hold runs out on a day whose one visit is
    spent (a second title's January books): to the next paced day's 09:00 + its hold, so it is
    not dropped to the desk while its steward is gated out. Looks LETTER_LEAD ahead of the run-out
    (a letter past its hold is already the post's). Cheap: nothing is read until one is near."""
    if now_min < _LAPSE_LETTER["next"]:
        return
    from db import opening_pace, post_engine
    nxt = 10 ** 12
    for l in post_engine.all_letters(conn):
        hu = int(l.get("held_until") or 0)
        if not (l.get("held_for") and l.get("origin") == "instrument" and l.get("state") == "queued"):
            continue
        # R3-P8: a hold that ran out in a time jump (a long wait over 15:00, no pulse between)
        # is still queued, not yet the post's: it is carried like one about to run out
        if hu - LETTER_LEAD <= now_min:
            nu = opening_pace.carry_to(conn, now_min, HOLD_MIN, waiting=False)   # (the wait IS this letter)
            if nu is not None and nu > hu:
                l["held_until"] = hu = nu
                post_engine.save_letter(conn, l)
                print(f"[elbow] the held letter {l['id']} is carried to the next paced day")
        if hu > now_min:
            nxt = min(nxt, hu - LETTER_LEAD)
    _LAPSE_LETTER["next"] = nxt


def sweep_holds(conn, now_min):
    """Every pulse (lord_day), cheap: a hold whose six hours have run is
    released into the docket, and the docket's caches told. On the first
    sweep after a boot, a walk-up staged in the last process and never
    delivered (no live approach survives a restart) is cleared, so it is
    tried again rather than waiting out RETRY_MIN."""
    now_min = int(now_min)
    # crime-flow FR1: the opening's own dawn (cheap, memoised a day): the Day-1 sitting minted on
    # first entry (the header tells the truth from the first second), the dealt crime made on Day 2
    try:
        from db import council_session as _cs_o, opening_hook as _oh_o
        _cs_o.seed_opening_day(conn, now_min)
        _oh_o.dawn_pass(conn, now_min)
    except Exception as exc:
        print(f"[elbow] opening dawn skipped: {exc}")
    boot = not _LAPSE["booted"]
    if not boot:
        try:
            _carry_letters(conn, now_min)
        except Exception as exc:
            print(f"[elbow] held letter carry skipped: {exc}")
    nxt = _LAPSE["next"]
    if not boot and nxt is not None and now_min < int(nxt):
        return False
    from db import finance_engine as fe
    state = fe._load_state(conn)
    changed = moved = False
    if boot:
        _LAPSE["booted"] = True
        try:
            from db import idle_engine as ie
            live = bool(ie._live_approaches)
        except Exception:
            live = True
        done = state.get("elbow_done") or {}
        st_ = state.get("elbow_staged") or {}
        try:
            changed = bool(_restore_opening_wait(conn, state, now_min, done)) or changed
        except Exception as exc:
            print(f"[elbow] opening wait restore skipped: {exc}")
        if not live:
            for k in [k for k in st_ if (k.startswith("goal|") or k.startswith("opening_books|"))
                      and k not in done]:
                st_.pop(k, None)
                changed = True
    if boot:
        try:        # R4-P8: the boot sweep carries too, AFTER the wait is restored from the letters as
            _carry_letters(conn, now_min)   # they stand (a reload past a second title's run-out)
        except Exception as exc:
            print(f"[elbow] held letter carry skipped: {exc}")
    earliest = None
    lapsed_mids = []
    for tid, offs in (state.get("elbow_holds") or {}).items():
        for office, h in (offs or {}).items():
            if not isinstance(h, dict) or h.get("raised"):
                continue
            until = int(h.get("until_min") or 0)
            if now_min >= until:
                from db import opening_pace
                carried = opening_pace.carry_to(conn, now_min, HOLD_MIN)
                if carried is not None:
                    # gated out, not forgotten: the day's one visit was spent, so the ask is
                    # CARRIED to the next paced day, not dropped to the docket
                    h["until_min"] = carried
                    changed = True
                    earliest = carried if earliest is None else min(earliest, carried)
                    continue
                h["raised"] = True
                h["lapsed"] = True
                changed = moved = True
                lapsed_mids.append(f"fiscal:{tid}:{ASK_OF.get(office, '')}")
                print(f"[elbow] {office}'s ask on {tid} was never raised in person: "
                      "it goes to the docket")
            else:
                earliest = until if earliest is None else min(earliest, until)
    _LAPSE["next"] = earliest if earliest is not None else 10 ** 12
    if changed:
        fe._save_state(conn, state)
    # a lapsed ask is not NEWS to the bearer's sweep: it was withheld, not unseen,
    # so no digest tells him of it behind his back (db/bearer.py)
    _mark_seen_all(conn, lapsed_mids)
    if moved:
        _bump()
    return moved


def _mark_seen_all(conn, mids):
    if not mids:
        return
    try:
        from db import bearer
        for mid in mids:
            bearer.mark_seen(conn, mid)
    except Exception as exc:
        print(f"[elbow] seen mark skipped: {exc}")


def _pron(conn, cid):
    """(he, him, his) of a soul, by Character.gender ('F...' is a woman)."""
    try:
        row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
        if row and str(row[0][0] or "").upper().startswith("F"):
            return "she", "her", "her"
    except Exception as exc:
        print(f"[elbow] gender read skipped: {exc}")
    return "he", "him", "his"


_GOAL_REASON = {"banditry": "because bandits hold the roads more than the reeves do",
                "banditry_high": "because bandits hold the roads more than the reeves do",
                "unrest": "because the folk grumble at the wells",
                "hostile_neighbour": "because a hostile neighbour borders the land"}


def _goal_fact(conn, goal, he, him, his):
    """The officer's ask as a plain FACT for the opener writer (no speech)."""
    kind = goal.get("kind", "")
    args = goal.get("args") or {}
    county = ""
    if args.get("county_id"):
        try:
            from db import finance_works as fw
            county = fw._county_name(conn, args["county_id"])
        except Exception:
            county = ""
    where = f" in {county}" if county else ""
    if kind == "start_work" and args.get("key") == "walls":
        what = "raise the walls"
    elif kind == "start_work":
        from db import finance_matters as fmat
        return (f"{he} would ask whether the lord wishes {him} "
                f"to begin the {fmat._work_name(args.get('key'))}{where}, the work {he} "
                "favours and the chest can bear")
    elif kind == "build_walls":
        what = f"raise the walls{where}"
    elif kind == "raise_retinue":
        what = "send for another sworn man to take the hall's service"
    elif kind in ("patrol_road", "hunt_road"):
        what = f"put men on the roads{where}"
    elif kind == "set_policy" and (args.get("alms") == "open"):
        what = "open the alms"
    elif kind == "set_tax":
        what = f"set the render {args.get('rate', 'customary')}"
    else:
        what = "have the lord's word on a standing ask of " + his + " office"
    why = _GOAL_REASON.get(str(goal.get("why") or ""), "")
    return f"{he} would ask the lord's leave to {what}" + (f", {why}" if why else "")


def _intro_cleared(conn, fe, state, pid, now_min):
    """The page's once-ever introduction (valet_engine.intro_pass, flag
    intro_done) must be over, and INTRO_GAP_MIN of world time must have
    passed since we first saw it over. No bound page -> nothing to wait for."""
    try:
        from db.household_generator import page_of
        from db import valet_engine
        if page_of(conn, pid) and not valet_engine._load(conn).get("intro_done"):
            return False
    except Exception as exc:
        print(f"[finance] opening books intro read skipped (waits): {exc}")
        return False
    seen = state.get("elbow_intro_seen")
    if seen is None:
        state["elbow_intro_seen"] = int(now_min)
        fe._save_state(conn, state)
        seen = int(now_min)
    return now_min - int(seen) >= INTRO_GAP_MIN


def _opening_why(conn, state, tid, gold, goal, cid="", pid=""):
    """Plain FACTS for the opener writer: the January account, from the
    Economy book's own numbers (finance_policy.treasury_band / band_facts,
    the LedgerNode the strike wrote, finance_state loans/arrears, the
    steward's officer_goals pick). No speech. The pronouns are the steward's
    and the lord's own (the reported steward of 10-31 is a woman)."""
    from db import finance_policy as pol
    he, him, his = _pron(conn, cid) if cid else ("he", "him", "his")
    _l_he, l_him, l_his = _pron(conn, pid) if pid else ("he", "him", "his")
    # The first time the steward comes before this lord (the user, 10-19: a
    # reason to meet a council member): who he is, what he brings.
    parts = [f"{he} is the steward of the household and comes before this lord for the "
             f"first time, to give {l_him} the January account, the first of {l_his} lordship"]
    est = int((state.get("expenses_est") or {}).get(tid, 0))
    band = pol.treasury_band(gold, est) if est else None
    if band:
        parts.append(f"the chest holds {fm.fmt_lsd(int(gold))} and stands {band}: "
                     f"{pol.band_facts(band)}")
    else:
        parts.append(f"the chest holds {fm.fmt_lsd(int(gold))}")
    led = _rows(conn, "MATCH (l:LedgerNode {kind: 'month', title_id: $t}) "
                      "RETURN l.net ORDER BY l.day DESC LIMIT 1", {"t": tid})
    if led:
        net = int(led[0][0] or 0)
        parts.append(f"the month's net was {fm.fmt_lsd(abs(net))} "
                     f"{'gained' if net >= 0 else 'lost'}")
    owed = []
    for key, sch in sorted((state.get("loan_sched") or {}).items()):
        s_ = dict((state.get("loans") or {}).get(key) or {})
        s_.update(sch or {})
        if int(s_.get("amount") or 0) > 0:
            owed.append(f"{fm.fmt_lsd(int(s_['amount']))} to "
                        f"{s_.get('creditor_name') or 'a creditor'}")
    arrears = int((state.get("arrears") or {}).get(tid, 0))
    if owed:
        parts.append("the estate owes " + "; ".join(owed))
    if arrears:
        parts.append(f"the household's wages stand {arrears} month(s) in arrears")
    if not owed and not arrears:
        parts.append("nothing is owed and no wages are in arrears")
    if isinstance(goal, dict) and goal.get("kind"):
        try:
            parts.append(_goal_fact(conn, goal, he, him, his))
        except Exception as exc:
            print(f"[finance] opening books work pick skipped: {exc}")
    return "; ".join(parts)


def _goal_why(conn, office, goal, cid, pid):
    """Plain FACTS for the opener writer when an officer walks up with his
    month's ask (a later month's steward, the marshal). No speech."""
    he, him, his = _pron(conn, cid)
    _l_he, l_him, _l_his = _pron(conn, pid)
    parts = [f"{he} is the {office} of this lord's household and comes to {l_him} in "
             f"person with an ask of {his} office, so the lord hears it from {his} own "
             "mouth first",
             _goal_fact(conn, goal, he, him, his)]
    return "; ".join(parts)


def _held_letters(conn, cid, pid, now_min):
    from db import post_engine
    return [l for l in post_engine.all_letters(conn)
            if l.get("held_for") == cid and l.get("recipient_cid") == pid
            and l.get("state") == "queued" and int(l.get("held_until") or 0) > now_min]


def _hold_flag(state, tid, office, key, now_min):
    """The beat's elbow_hold flag when this walk-up carries a withheld ask."""
    goal = ((state.get("officer_goals") or {}).get(tid) or {}).get(office)
    if not withheld(state, tid, office, now_min, goal):
        return None
    return {"title_id": tid, "office": office, "key": key, "sig": goal_sig(goal)}


def _opening_ask(conn, fe, state, pid, titles, now_min):
    """The opening of the books: while the January letter lies held for the
    steward (lord_day.hold_account_letter), once ever per title. -> (ask, tid),
    (None, None), or ("wait", None) while the page's introduction (and the
    short gap after it) is not yet over: nobody walks up before the page."""
    done = state.get("elbow_done") or {}
    for tid in titles:
        key = f"opening_books|{tid}"
        if key in done:
            continue
        cid = ((state.get("steward") or {}).get(tid) or {}).get("cid") or ""
        if not cid or cid == pid:
            continue
        held = _held_letters(conn, cid, pid, now_min)
        if not held:
            continue
        if not _intro_cleared(conn, fe, state, pid, now_min):
            return "wait", None
        lid = sorted(l["id"] for l in held)[0]
        gold_row = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.gold", {"t": tid})
        gold = int((gold_row[0][0] if gold_row else 0) or 0)
        goal = ((state.get("officer_goals") or {}).get(tid) or {}).get("steward")
        if not isinstance(goal, dict) or not goal.get("kind") or goal.get("kind") in BUILDING_KINDS:
            goal = None                  # a building ask goes in his digest letter, not the walk-up
        extra = {"opening_books": {"letter_id": lid, "title_id": tid}}
        hold = _hold_flag(state, tid, "steward", key, now_min)
        if hold:
            extra["elbow_hold"] = hold
        return ({"key": key, "kind": goal.get("kind") if goal else "opening_books",
                 "args": dict(goal.get("args") or {}) if goal else {},
                 "why": _opening_why(conn, state, tid, gold, goal, cid, pid),
                 "office": "steward", "latch_at_delivery": True,
                 "flags_extra": extra},
                tid)
    return None, None


def _goal_asks(conn, state, pid, titles, now_min):
    """Every officer's month's ask still withheld for him to raise in person: the
    steward's (any kind, any month the opening did not carry it) and the
    marshal's. Yields (ask, tid); the caller skips an officer who cannot walk
    now and goes on to the next, so one idle office never starves the other."""
    for tid in titles:
        for office in GOAL_OFFICES:
            goal = ((state.get("officer_goals") or {}).get(tid) or {}).get(office)
            if not withheld(state, tid, office, now_min, goal):
                continue
            h = state["elbow_holds"][tid][office]
            key = f"goal|{tid}|{office}|{int(h.get('until_min') or 0)}"
            cid = _carrier_cid(conn, state, pid, tid, office)
            yield ({"key": key, "kind": goal.get("kind", ""),
                    "args": dict(goal.get("args") or {}),
                    "why": _goal_why(conn, office, goal, cid, pid) if cid else "",
                    "office": office, "latch_at_delivery": True,
                    "flags_extra": {"elbow_hold": {"title_id": tid, "office": office,
                                                   "key": key, "sig": goal_sig(goal)}}},
                   tid)


def _bearer_walk_asks(conn, state, pid, now_min):
    """The pressing matters the bearer holds for a walk-up (riot), not yet told:
    (ask, tid) for each, the steward's or marshal's own."""
    from db import bearer
    done = state.get("elbow_done") or {}
    for mid, h in sorted(bearer.walk_holds(conn).items()):
        if h.get("fact") is None or not h.get("office") or not h.get("by"):
            continue
        if (h.get("tid") or "") == "" or mid.endswith(":skim_found"):
            continue                     # the audit finding rides pending_ask's own walk
        key = f"walk|{mid}"
        if key in done:
            continue
        he, him, his = _pron(conn, h["by"])
        _l_he, l_him, _l_his = _pron(conn, pid)
        why = (f"{he} is the {h['office']} of this lord's household and comes to {l_him} "
               f"in person because this cannot wait: {h['fact']}")
        yield ({"key": key, "kind": "riot", "args": {}, "why": why,
                "office": h["office"], "latch_at_delivery": True,
                "flags_extra": {"bearer_walk": {"matter_id": mid}}},
               h["tid"])


def _onboard():
    """The lord's options, one more fact for the bearer's turn (opening_hook.ONBOARD_FACT)."""
    try:
        from db.opening_hook import ONBOARD_FACT
        return ONBOARD_FACT
    except Exception:
        return ""


def _teach_lord_audit(conn, state, tid, now_min):
    """crime-flow FR1 (Neon [2]): the chancellor's finding reaches the lord (his walk-up
    delivered, or lapsed to the docket): the lord learns the deed from him, 'told' (heard -
    undecided, the belief is his to make). Without this the skim road taught him nothing."""
    last = (state.get("audit_last") or {}).get(tid) if tid else None
    if not isinstance(last, dict) or not last.get("deed_id"):
        return
    try:
        from db import deeds
        row = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles RETURN c.id ORDER BY c.id LIMIT 1")
        if row and row[0][0]:
            deeds.learn(conn, row[0][0], str(last["deed_id"]), "told", int(now_min), queue=False,
                        source=str(last.get("by") or ""))
    except Exception as exc:
        print(f"[elbow] the lord was not taught the audit's deed: {exc}")


def _surface_hook(conn, now_min):
    """A hidden opening crime (opening_hook issue_surfaced_day == 0) becomes
    known the moment its discoverer's word reaches the lord."""
    try:
        from db import opening_hook
        opening_hook.mark_surfaced(conn, int(now_min) // 1440)
    except Exception as exc:
        print(f"[elbow] hook surfacing skipped: {exc}")


def _lapse_ask(conn, fe, state, ask, tid, now_min, why):
    """The walk-up cannot be: its held ask goes to the docket NOW (not after six
    hours), the January letter to the desk, and the ask is not tried again."""
    flags = ask.get("flags_extra") or {}
    hold = flags.get("elbow_hold")
    moved = False
    if hold:
        moved = raise_hold(state, hold["title_id"], hold["office"], lapsed=True)
        _mark_seen_all(conn, [f"fiscal:{hold['title_id']}:{ASK_OF.get(hold['office'], '')}"])
    bw = flags.get("bearer_walk")
    if bw and bw.get("matter_id"):
        # the walk-up cannot be: the card goes to the docket now (db/bearer.py)
        try:
            from db import bearer
            bearer.release(conn, bw["matter_id"])
        except Exception as exc:
            print(f"[elbow] walk hold release skipped: {exc}")
        if bw.get("audit"):
            _teach_lord_audit(conn, state, (bw.get("audit") or {}).get("title_id"), now_min)
            _surface_hook(conn, now_min)         # the finding is on the docket: the hook is known
    state.setdefault("elbow_done", {})[ask["key"]] = now_min // 1440
    ob = flags.get("opening_books")
    if ob and ob.get("letter_id"):
        try:
            from db import post_engine
            l_ = post_engine.load_letter(conn, ob["letter_id"])
            if l_ and l_.get("held_for"):
                l_["held_for"], l_["held_until"] = "", 0
                post_engine.save_letter(conn, l_)
        except Exception as exc:
            print(f"[elbow] held letter release skipped: {exc}")
        _OPENING_WAIT["until"] = 0
    fe._save_state(conn, state)
    if moved:
        _bump()
    print(f"[elbow] {ask['key']}: {why}; the ask goes to the docket")


def on_arrival_raised(conn, flags, now_min):
    """The walk-up was DELIVERED (/api/room): the ask is raised - it enters the
    docket whatever the lord answers, walking off mid-talk included - and the
    walk-up is latched done. The docket's caches are told at once, so the
    talk's own matters list (/api/parley/matters) offers it this same hour."""
    flags = flags or {}
    hold = flags.get("elbow_hold")
    key = (hold or {}).get("key") or (flags.get("steward_ask") or {}).get("key") or ""
    bw = flags.get("bearer_walk")
    if not hold and not flags.get("opening_books") and not bw:
        return False
    from db import finance_engine as fe, opening_pace
    opening_pace.made(conn, now_min)            # the walk-up reached him: today's one paced visit is spent
    state = fe._load_state(conn)
    if key:
        state.setdefault("elbow_done", {})[key] = int(now_min) // 1440
    if bw and (bw.get("audit") or {}).get("title_id"):
        last = (state.get("audit_last") or {}).get(bw["audit"]["title_id"])
        if isinstance(last, dict):
            last["told"] = True                  # the chancellor has said it
        _teach_lord_audit(conn, state, bw["audit"]["title_id"], now_min)
        _surface_hook(conn, now_min)             # the lord knows now: the hook's readers wake
    moved = bool(hold) and raise_hold(state, hold.get("title_id", ""), hold.get("office", ""))
    if flags.get("opening_books"):
        _OPENING_WAIT["until"] = 0
    fe._save_state(conn, state)
    if hold:
        # He was told in person: the card joins the docket, and no digest letter
        # tells him again (db/bearer.py).
        try:
            from db import bearer
            mid = f"fiscal:{hold.get('title_id', '')}:{ASK_OF.get(hold.get('office'), '')}"
            bearer.mark_seen(conn, mid)
            bearer.release(conn, mid)
        except Exception as exc:
            print(f"[elbow] delivery hold release skipped: {exc}")
    if bw and bw.get("matter_id"):
        # a pressing matter, told in person: its card joins the docket, and no
        # digest tells him again (db/bearer.py)
        try:
            from db import bearer
            bearer.mark_seen(conn, bw["matter_id"])
            bearer.release(conn, bw["matter_id"])
        except Exception as exc:
            print(f"[elbow] walk hold release skipped: {exc}")
        moved = True
    if moved:
        _bump()
    return moved


def matter_offer(conn, flags, pid, cid):
    """The matter this walk-up raised, as the talk's chip group wants it
    (matters.for_members' row: {id, line, cid, name, verbs, ...}), or None.
    Read AFTER on_arrival_raised, so the matter stands in the docket."""
    hold = (flags or {}).get("elbow_hold")
    bw = (flags or {}).get("bearer_walk")
    if (not hold and not bw) or not cid:
        return None
    if hold:
        mid = f"fiscal:{hold.get('title_id', '')}:{ASK_OF.get(hold.get('office'), '')}"
    else:
        mid = str(bw.get("matter_id") or "")
    from db import matters
    for row in matters.for_members(conn, pid, [cid], fresh=True):
        if row.get("id") == mid:
            return row
    return None


def on_arrival_delivered(conn, flags, pid, now_min, events_out=None):
    """THE HOOK for main.py's parley-open handler (beside courier_letter):
    the walk-up's held ask is raised (on_arrival_raised), and when the beat's
    flags carry opening_books, the steward puts the held January letter into
    the lord's hand. Returns True when the letter was handed over."""
    try:
        on_arrival_raised(conn, flags, now_min)
    except Exception as exc:
        print(f"[elbow] raise at delivery skipped: {exc}")
    ob = (flags or {}).get("opening_books")
    if not ob or not ob.get("letter_id"):
        return False
    try:
        from db import post_engine
        letter = post_engine.load_letter(conn, ob["letter_id"])
        cid = (letter or {}).get("held_for") or (letter or {}).get("sender_cid") or ""
        return bool(post_engine.deliver_by_hand(conn, ob["letter_id"], pid, cid,
                                                now_min, events_out))
    except Exception as exc:
        print(f"[finance] opening books hand-over skipped: {exc}")
        return False


def pass_(conn, events, now_min):
    """Once per pulse, cheap: is there an ask, and can the steward walk up?"""
    try:
        from db import finance_engine as fe
    except Exception:
        return False
    prow = _rows(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                       "RETURN p.id ORDER BY p.id LIMIT 1")
    if not prow:
        return False
    pid = prow[0][0]
    try:
        from db import regency
        if regency.under_regency(conn, pid):
            return False
    except Exception:
        pass
    try:
        from db import bearer
        if bearer.lapse_walks(conn, now_min):
            _bump()                          # a walk-up that never came: the card shows
    except Exception as exc:
        print(f"[elbow] walk hold lapse skipped: {exc}")
    from db import opening_pace
    if not opening_pace.gate(conn, now_min, "elbow"):
        # the opening days: the news opens day 2 at 09:00, one visit a day - BUT the opening crime
        # is never paced (word's opening_crime is urgent). FR8c O10: the Count's skim walked never,
        # because the page's 08:00 daily word had spent Day 3's one visit. The audit finding walks.
        # FR11d K1: the bypass is for a SPENT day only - never past a visit in flight (another
        # walk-up staged today) nor the steward's day-one books; those finish first, he walks once.
        _idx = opening_pace.day_index(now_min)
        if (opening_waiting(now_min, conn)
                or (opening_pace._STAGED["day"] == _idx and now_min < opening_pace._STAGED["until"])):
            return False
        st_ = fe._load_state(conn)
        done_ = st_.setdefault("elbow_done", {})
        for (t_,) in _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                                 "RETURN t.id ORDER BY t.id", {"p": pid}):
            a_ = pending_ask(st_, t_, now_min // 1440, now_min)
            if a_ and str(a_.get("key") or "").startswith("audit|") and a_["key"] not in done_:
                return bool(_walk_up(conn, fe, st_, pid, a_, t_, now_min, events, done_, now_min // 1440))
        return False
    state = fe._load_state(conn)
    titles = [r[0] for r in _rows(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->"
                                        "(t:TitleNode) RETURN t.id ORDER BY t.id", {"p": pid})]
    if not titles:
        return False
    dt = ""
    try:
        from db import matters
        dt = matters.council_title_id(conn, pid)
        if dt in titles:
            titles.remove(dt)
            titles.insert(0, dt)         # the docket's own title walks first
    except Exception as exc:
        print(f"[elbow] council title read skipped: {exc}")
    day_ord = now_min // 1440
    done = state.setdefault("elbow_done", {})
    ask, tid = None, None
    try:
        ask, tid = _opening_ask(conn, fe, state, pid, titles, now_min)
    except Exception as exc:
        print(f"[finance] opening books ask skipped: {exc}")
        ask, tid = None, None
    if ask == "wait":
        return False                      # nobody walks up before the page has
    if not ask:
        # FR13 E4: the opening audit finding walks before any officer's goal ask (a marshal goal
        # withheld must not stall it: _has_goal_ask returned before the audit was ever tried)
        for t_ in titles:
            a_ = pending_ask(state, t_, day_ord, now_min)
            if a_ and str(a_.get("key") or "").startswith("audit|") and a_["key"] not in done:
                ask, tid = a_, t_
                break
    if not ask:
        # Officers' asks walk only for the title the docket builds them for;
        # an officer who cannot walk now (None) is skipped, the next tried.
        g_titles = [dt] if dt in titles else titles
        try:
            for g_ask, g_tid in _goal_asks(conn, state, pid, g_titles, now_min):
                r_ = _walk_up(conn, fe, state, pid, g_ask, g_tid, now_min, events,
                              done, day_ord)
                if r_ is not None:
                    return r_
        except Exception as exc:
            print(f"[elbow] officer ask skipped: {exc}")
        # a riot is pressing: the steward (else the marshal) brings it in person
        try:
            for w_ask, w_tid in _bearer_walk_asks(conn, state, pid, now_min):
                r_ = _walk_up(conn, fe, state, pid, w_ask, w_tid, now_min, events,
                              done, day_ord)
                if r_ is not None:
                    return r_
        except Exception as exc:
            print(f"[elbow] bearer walk ask skipped: {exc}")
        if _has_goal_ask(state, g_titles, now_min):
            return False
    for t in titles:
        if ask:
            break
        a = pending_ask(state, t, day_ord, now_min)
        if a and a["key"] not in done:
            ask, tid = a, t
            break
    if not ask:
        return False
    return bool(_walk_up(conn, fe, state, pid, ask, tid, now_min, events, done, day_ord))


def _has_goal_ask(state, titles, now_min):
    """Is any officer's ask on `titles` still withheld (so no other ask walks)?"""
    for tid in titles:
        for office in GOAL_OFFICES:
            goal = ((state.get("officer_goals") or {}).get(tid) or {}).get(office)
            if withheld(state, tid, office, now_min, goal):
                return True
    return False


def _walk_up(conn, fe, state, pid, ask, tid, now_min, events, done, day_ord):
    """Stage one ask's walk-up. -> True (staged), False (not now, for a reason
    that holds for every officer), or None (THIS officer cannot walk now: a
    caller with another officer to try goes on to him)."""
    staged = int((state.get("elbow_staged") or {}).get(ask["key"], 0) or 0)
    if staged and now_min - staged < RETRY_MIN:
        return None
    # The chancellor brings the audit; the steward brings the rest.
    # The marshal brings his own ask.
    if ask["kind"] == "dismiss_officer" and not ask.get("office"):
        cid = _officer_cid(conn, pid, "chancellor")
    elif ask.get("office") == "marshal":
        cid = _officer_cid(conn, pid, "marshal")
    else:
        cid = _carrier_cid(conn, state, pid, tid, "steward")
    if not cid or cid == pid:
        if ask.get("latch_at_delivery"):
            _lapse_ask(conn, fe, state, ask, tid, now_min, "no officer to carry it")
            return False
        done[ask["key"]] = day_ord          # nobody to carry it: the letter did
        fe._save_state(conn, state)
        return False
    try:
        import parley_session as _ps
        if _ps.multi_live(pid):
            return False
        # FR11d K1: nor while the lord is in ANY talk (a formal sitting, a 1-on-1 with the page):
        # an urgent ask would knock into it flagless ("seek:knock"), never latch told, and walk
        # again RETRY_MIN later. He waits by and comes once the talk is done (petitions.py does so).
        if _ps.formal_state().get("live") or _ps.player_parley_busy():
            return False
    except Exception:
        pass
    if _visit_in_flight(conn):
        return False
    try:
        # FR13 E4: nor while any hail is live (a soul stopped to speak with him): he walks after
        import time as _t_h
        from db import idle_engine as _ie_h
        if any(float(v or 0) > _t_h.monotonic() for v in list(_ie_h._hailed.values())):
            return False
    except Exception as exc:
        print(f"[elbow] hail read skipped (waits): {exc}")
        return False
    try:
        from db import dungeon as _dg_w
        if _dg_w.edge_of(conn, cid):
            return None                   # FR13 E4: a captive carries no ask
    except Exception as exc:
        print(f"[elbow] captivity read skipped: {exc}")
    try:
        from db import pastime_engine as pt
        if pt.active(conn):
            return False
    except Exception:
        pass
    p_room = fort = None
    try:
        import tick_engine
        from db import post_engine
        locations = tick_engine._get_locations()
        p_room = locations.get(pid)
        fort = post_engine.place_of_char(conn, pid)
    except Exception:
        return False
    if not p_room or not fort:
        return False
    try:
        from db import location_chain as _lc_fe
        if _lc_fe.fort_of_location(conn, p_room) != fort:
            return False                  # not on this fort's ground or in a room of it
    except Exception as exc:
        print(f"[elbow] fort check failed: {exc}")
        return False
    if locations.get(cid) is None:
        return None
    # Where the two STAND now, not where they sleep: a steward who lives at
    # the keep but is out riding must not walk into the lord's chamber.
    # (This once called noble_travel._fort_of with a conn it does not take;
    # the TypeError was swallowed and the check always passed.)
    try:
        from db.idle_engine import fort_of_room
        here = fort_of_room(conn, p_room)
        if not here or fort_of_room(conn, locations.get(cid)) != here:
            return None                   # he is not under this roof today
    except Exception as exc:
        print(f"[elbow] roof check failed: {exc}")
        return False
    # Not while he is walking somewhere of his own (an errand, the council
    # hall), nor while he sits at a sitting: he comes when he is free, and his
    # ask waits withheld meanwhile (the hold's six hours bound the wait).
    try:
        from db import idle_engine as _ie_w
        if cid in _ie_w.walking_cids():
            return None
    except Exception as exc:
        print(f"[elbow] walking read skipped (waits): {exc}")
        return False
    try:
        from db import council_session as _cs_w
        sit = _cs_w.live_sitting(conn, here, now_min)
        if sit and sit.get("room_id") and locations.get(cid) == sit["room_id"]:
            return None
    except Exception as exc:
        print(f"[elbow] sitting read skipped (waits): {exc}")
        return False
    name_row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    name = (name_row[0][0] if name_row else "") or f"the {ask.get('office') or 'steward'}"
    try:
        from db import idle_engine as ie
        from db import door_locks as dl
        if dl.sealed_against(conn, cid, p_room, now_min, locations):
            if ask.get("latch_at_delivery"):
                # The door is shut against him: his ask is not held from the
                # docket for six hours behind a door he cannot pass.
                _lapse_ask(conn, fe, state, ask, tid, now_min,
                           "the door is sealed against him")
            return False
        with ie._PUMP_LOCK:
            prev_loc = locations.get(cid)
            locations[cid] = p_room
            res = None
            try:
                res = ie._stage_arrival(
                    conn, {"cid": cid, "name": name, "fort_id": fort},
                    {"opening": "", "urgent": True, "why": ask["why"],
                     "flags": dict({"steward_ask": {"kind": ask["kind"], "args": ask["args"],
                                                    "key": ask["key"], "title_id": tid,
                                                    "office": ask.get("office") or ""}},
                                   **(ask.get("flags_extra") or {}))},
                    locations, pid, events, p_room, cordial=True, now_min=now_min)
            finally:
                if res != "seek_player":
                    # The beat did not stage (a barred door, a full queue): he goes
                    # back where he stood — the placement was the arrival, not a move.
                    if prev_loc is None:
                        locations.pop(cid, None)
                    else:
                        locations[cid] = prev_loc
            if res == "seek_player" and prev_loc != p_room:
                ie._room_change_effects(conn, locations, cid, prev_loc, p_room,
                                         True, True, pid, now_min=now_min)
    except Exception as exc:
        print(f"[finance] elbow staging skipped: {exc}")
        return False
    state.setdefault("elbow_staged", {})[ask["key"]] = now_min
    if res == "seek_player":
        from db import opening_pace
        opening_pace.staged(now_min)           # today's one paced visit is out (spent at DELIVERY)
        if not ask.get("latch_at_delivery"):
            opening_pace.made(conn, now_min)   # an ask with no delivery hook (the lost train) spends it now
    # A held ask (the opening, an officer's month's ask) is latched done at
    # DELIVERY (on_arrival_raised), not here: a walk-up that never reached the
    # lord (a reload, a restart) is tried again, and its hold bounds the wait.
    if res == "seek_player" and not ask.get("latch_at_delivery"):
        done[ask["key"]] = day_ord
        if ask["kind"] == "dismiss_officer":
            last = (state.get("audit_last") or {}).get(tid)
            if last:
                last["told"] = True
    fe._save_state(conn, state)
    return res == "seek_player"


def _visit_in_flight(conn):
    """FR11d K1: another seeker's approach beat is staged at the door (idle_engine's
    _live_approaches, pruned of beats already played as _stage_arrival prunes them), or a
    bearer is walking word to the lord (word._carrying). An urgent walk-up skips the queue
    in _stage_arrival, so the elbow waits here instead of stacking a second beat."""
    try:
        from db import idle_engine as ie
        for lid in list(ie._live_approaches):
            r = _rows(conn, "MATCH (e:EventNode {id: $id}) RETURN e.state", {"id": lid})
            if r and r[0][0] != "scheduled":   # FR13 E4: a missing row is no proof of delivery
                ie._live_approaches.pop(lid, None)
        if ie._live_approaches:
            return True
    except Exception as exc:
        print(f"[elbow] approach queue unread (waits): {exc}")
        return True
    try:
        from db import word
        if word._carrying:
            return True
    except Exception:
        pass
    return False


def _officer_cid(conn, pid, office):
    for r in _rows(conn, "MATCH (c:Character) WHERE c.council_of = $p RETURN c.id, c.roles "
                         "ORDER BY c.id", {"p": pid}):
        if any(office == str(x).strip().lower() for x in (r[1] or [])):
            return r[0]
    return ""
