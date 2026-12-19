"""
matters - the docket: everything that waits on the lord, in one list, with one
set of verbs (Matters epic, phase P1; plans/matters.md B1, B2, B5, Part D).

A matter is a VIEW, never a new store (the one-store law). Each source keeps
its own state and each adapter below only READS it:

    finance      finance_matters.all_acute_matters      -> fiscal:<title>:<key>
    statecraft   diplomacy.pending_for                  -> inst:<iid>
    justice      justice_api.get_cases + case queries   -> case:<id>
    dungeon      dungeon.view                           -> prisoner:<cid>
    military     war_engine.lawful_causes               -> cause:<cb>:<def_top>
    petitions    petitions.open_petitions               -> petition:<cid>:<day>
    agenda       the lord's own queue (below)           -> whatever he tabled

Ids are stable and derived from the source's own id, so tabling twice,
deferring and a reload all land on the same matter. Every read re-validates:
a matter its source no longer produces simply stops appearing, and a source-
backed item on the agenda that the source dropped leaves the agenda with a note
("settled elsewhere").

THE ONLY STATE THIS MODULE OWNS
  * the AGENDA - `finance_state["agenda"][title_id]`, an ordered list of
    {matter_id, kind, args, tabled_day}. It REPLACES the old single
    `finance_state["proposal"][title_id]` slot in the same store: a legacy
    proposal migrates to the FRONT of its title's agenda on the first read and
    the `proposal` key is deleted (one store, never two). No cap - the user
    rejected one - but a safety bound of AGENDA_BOUND items with a printed
    warning if it is ever hit.
  * DEFERRALS - `GameState.matters_state`, a small JSON
    {"deferred": {matter_id: until_day}, "petitions": [], "gloss_dismissed_day": 0},
    written '' never NULL (Kuzu law 10), in ONE short write outside any
    transaction (a rolled-back big STRING update wedges the row).

COST. docket() is expensive (lawful_causes builds a world context; dungeon.view,
case and instrument scans). It runs ONLY on /api/matters and /api/matters/act.
The pulse carries summary(): {count, due_soon, top_line} from a one-slot cache
keyed (conn, pid, day, hour, epoch); bump_epoch() is called by every write this
module makes, so the lord's own act is never answered with a stale count.

Everything fixed here (verb labels, costs of ignoring) is UI narration, never a
soul's spoken line; nothing here calls a model.
"""
import copy
import datetime
import json
import zlib

AGENDA_BOUND = 64          # a safety bound, not a cap (the user rejected a cap)
DUE_SOON_DAYS = 7          # "soon" for the pulse summary
DEFER_FALLBACK_DAYS = 3    # when no council day can be found
STATE_DEFAULT = {"deferred": {}, "petitions": [], "gloss_dismissed_day": 0, "notes": [],
                 # the towns' yearly choosing of their reeves (db/reeve_choosing.py):
                 # {place id: the choosing's own state}; WHITELISTED in load_matters_state
                 "reeve_choices": {}}
# (reeve_choices, the fifth key, is the towns' yearly choosing: db/reeve_choosing.py.)
# Keys that exist only once a petition has used them (never in the default, so
# an untouched world's state still reads as the four above): petition_window
# (the roll's last window, int) and petition_rest ({cid: day it may ask again}),
# and clauses ({child cid: 'full' | 'beaufort'}, the succession clause the lord
# ruled - death_engine._kids_of reads it).
NOTES_KEEP = 10
CLAUSES = ("full", "beaufort")
WITNESSED_KEEP = 200       # witnessed deeds the lord has dealt with, remembered

DEED_NEWS_DAYS = 90        # a reported deed leaves the docket as old news after this
DEED_MATTERS_BOUND = 30    # a safety bound on the reported-deed cards (printed when hit)
INQUIRY_COOL_DAYS = 21     # an inquiry nobody has worked this long moves to "Set aside" (still openable)
SANCTUARY_BOUND = 12       # ... and on the sanctuary cards
FEUD_PEACE_REGARD = 5      # the feuder's regard when the lord commands the peace
CLAUSE_GRIEVANCE = -10     # the displaced side's opinion of the lord

VERB_LABELS = {
    "table": "Put to the council",
    "untable": "Take off the agenda",
    "decree": "Decree",
    "answer": "Answer",
    "defer": "Not now",
    "undefer": "Take it up again",
    "hear": "Hear it at the moot",
    "delegate": "Hand it to the {seat}",     # {seat} is filled per matter
    "release": "Release",
    "grant": "Grant it",
    "refuse": "Refuse it",
    # a blackmail demand that came by letter (C7; db/blackmail.py): his own answer
    "comply": "Comply",
    # deed reactions P3: a contract's telling (db/contracts.py), an appeal's
    # answer (petitions kind 'appeal'), the one-night matter's answer
    "tell": "Tell them of it",
    "envoy": "Send word by an envoy",
    "withdraw_offer": "Withdraw offer",
    "hold_firm": "Hold firm",
    "relent": "Relent",
    "bargain": "Bargain",
    "again": "Another night",
    "once_was_enough": "Once was enough",
    # a match an AI house made for the lord himself (or his young child):
    # his own word, never a rule's (db/contracts.answer_own)
    "consent": "Give your consent",
    "appeal": "Appeal against it",
    # the council's advice while the lord was away (council_recs): a carried
    # recommendation is sealed or refused, a rejected one overruled or let stand.
    # Own ids: "refuse" is the petition verb and must not change meaning.
    "seal": "Seal it",
    "rec_refuse": "Refuse",
    "overrule": "Overrule",
    "let_stand": "Let it stand",
    # Knights P2: dubbing ceremonies, squires coming of age, battle-worthy men,
    # and hedge knights at the gate (db/knights_make.py).
    "dub": "Dub knight",
    "reschedule": "Set a new day",
    "let_it_go": "Let it go",
    "take_service": "Take into service",
    "send_off": "Send away",
    "send_on_patrol": "Send on patrol",
    "assign_escort": "Assign to escort",
    "retire_honourably": "Stand down with honour",
    # Spy staff (Epic C, C6a; db/spy_staff.py)
    "appoint_spy": "Take into the spy staff",
    "spy_continue": "Continue task",
    "spy_watch": "Keep watch instead",
    "spy_stand_down": "Call him home",
    # the chancellor's envoy suggestion, an envoy awaiting leave, a post handed
    # to another soul (C6b; db/diplomacy.py, db/household_roles.py)
    "envoy_offer": "Offer the envoy post",
    "envoy_decline": "Not this one",
    "envoy_continue": "Press on",
    "envoy_polite": "Let him keep court",
    "withdraw_handoff": "Let {outgoing} keep the post",
    # the council turned on the lord (C8; db/plot_depose.answer_council_turning): his own answer
    "yield_crown": "Yield the seat",
    "defy_council": "Defy the table",
    # visits & letters (db/visits.py): a visit proposed to the lord, or an
    # invitation to him. Own ids: "defer" is the lord's put-off and "decline"/
    # "grant" belong to other kinds.
    "receive": "Receive them",
    "not_now": "Send word: not now",
    "another_time": "Propose another time",
    "will_come": "I will come",
    "decline": "Decline",
    # a town's Michaelmas choosing of its reeve (db/reeve_choosing.py). Own ids: "overrule" is
    # the council's advice verb (REC_VERBS, matter_post.HOUSEKEEPING) and is intercepted in act().
    "confirm_reeve": "Confirm",
    "overrule_reeve": "Overrule",
    # a village's manor court, the lord sitting in it (db/village_life.py): his word on a matter
    "hm_for": "Find for the claimant",
    "hm_against": "Dismiss the claim",
    "hm_pay": "Order it paid",
    "hm_respite": "Grant respite",
    # a crime BROUGHT to the lord (crime-flow C3, reported_deed): not a case until he says so
    "open_case": "Open a case",
    "let_lie": "Let it lie",
    "keep_quiet": "Keep it quiet",
    # burnt houses after a raid or town fall (db/raid_burn.py): the lord's word on timber
    "grant_timber": "Grant timber",
    "refuse_timber": "Refuse timber",
    # war council matters (W2a-B)
    "war_relieve": "Order relief march", "war_herald": "Send siege herald", "war_muster_defence": "Prepare the walls",
    "war_hold_defensive": "Order defensive stance", "war_send_supply": "Dispatch supply train",
    "war_recall_host": "Recall host home", "war_fund_chest": "Fund from privy purse", "war_disband_company": "Disband a company",
    # risings & war threat warnings (Rival AI Agency)
    "crush_rising": "Crush the rising", "concede_rising": "Concede to their demands",
    "war_warn_rival": "Send formal warning", "war_prep_defence": "Prepare defences",
    "dismiss_threat": "Dismiss the report",
    # Living Council: empty-sitting check
    "cancel_sitting": "Stand the sitting down", "hold_sitting": "Hold the sitting",
    # Loop 2: Feudal statecraft (relief & customary aids)
    "collect_relief": "Collect instalments", "forgive_relief": "Forgive relief",
    "spare_vassals": "Spare your vassals",
}
STRATEGIC_MOTION_KINDS = ("war_counsel", "town_relief", "order_inspection")
FEUDAL_MOTION_KINDS = ("ask_aid", "levy_subsidy")
SPOKEN_MOTION_KINDS = ("spoken_order",)
SPOKEN_SOURCES = frozenset({"chip", "act", "structured_act"})
# The brought crime's verbs, in the order the lord meets them, each with its plain why
# (UI text, not voice). Anything else the card carries (Not now, hand it on) follows.
BROUGHT_ORDER = ("open_case", "table", "decree", "let_lie", "keep_quiet")
BROUGHT_HINTS = {
    "open_case": "You take it up as a case of your own; whom to send to look into it is a later choice.",
    "table": "The council weighs it at its next sitting.",
    "decree": "The one named answers for it at your moot, without the council's word.",
    "let_lie": "It leaves your docket; it stays in the Deeds book, and the wronged may still press it.",
    "keep_quiet": "You ask the one who told you, and the wronged, to say nothing more of it; as Let it lie after.",
}
VISIT_VERBS = ("receive", "not_now", "another_time", "will_come", "decline")
REC_VERBS = ("seal", "rec_refuse", "overrule", "let_stand")
REC_STANDALONE_LAPSE_DAYS = 14   # advice on a free motion (no source deadline) goes cold

STAKE_BOUND = 8            # at most this many souls named per side
ABSENT_ITEMS_PER_SITTING = 4   # what an unattended table can reach (the rest carries over)

# The glyph / kicker of each source (UI narration, fixed).
GLYPH_OF_KIND = {
    "press_case": "scales", "pardon_case": "scales", "release_sentence": "keys",
    "answer_instrument": "seal", "prisoner_fate": "keys", "press_claim": "sword",
    "press_independence": "sword", "dismiss_officer": "scales",
    "settle_feud": "scales", "succession_clause": "crown",
    "post_handoff": "seal",
    "reconcile_officers": "scales", "hush_bastard": "seal",
    "legitimise_bastard": "crown", "deny_bastard": "crown",
    "hush_affair": "seal", "buy_cargo": "coin",
    "ask_aid": "coin", "levy_subsidy": "crown", "protection_offer": "seal",
}
SOURCE_LABEL = {"finance": "The Treasury", "justice": "Your court",
                "dungeon": "The cells", "military": "The war council",
                "agenda": "The council's agenda", "petition": "A petition",
                "council": "The council's advice", "knights": "Your knights",
                "intrigue": "A quiet word", "blackmail": "Word from afar",
                "spies": "Your spymaster", "council_turning": "Your council",
                "envoys": "Your chancellor", "household": "Your household",
                "paternity": "Your blood", "choosing": "The town's choosing",
                "hallmote": "The manor court", "opening": "Before your council",
                "rebuild": "Rebuilding", "rising": "A rising", "feudal": "Feudal dues", "wards": "Wards & fosterage", "countryside": "Your demesne"}
SOURCE_GLYPH = {"finance": "coin", "statecraft": "seal", "justice": "scales",
                "dungeon": "keys", "military": "sword", "agenda": "scroll",
                "petition": "scroll", "council": "seal", "knights": "sword",
                "intrigue": "seal", "blackmail": "dagger", "spies": "seal", "envoys": "seal",
                "household": "seal", "council_turning": "crown",
                "paternity": "crown", "choosing": "seal",
                "hallmote": "scales", "opening": "seal", "rebuild": "coin", "rising": "crown", "feudal": "crown", "wards": "seal", "countryside": "scroll"}
BANDS = ("week", "month", "later", "set_aside")

# The kinds whose id comes from the thing they are about, so the same matter
# reached from the docket, the military book or the Prisoners window is ONE id.
_CAUSE_KINDS = ("press_claim", "press_independence")


# ---------------------------------------------------------------- small reads

def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _clock(conn):
    """(day_ord, hour). 0, 0 when there is no clock row."""
    try:
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if rows and rows[0][0]:
            return rows[0][0].toordinal(), int(rows[0][1] or 0) // 60
    except Exception as exc:
        print(f"[matters] clock read skipped: {exc}")
    return 0, 0


def _today(conn):
    return _clock(conn)[0]


def player_id(conn):
    rows = _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                       "RETURN c.id ORDER BY c.id")
    return rows[0][0] if rows else None


def _date_words(day_ord):
    try:
        d = datetime.date.fromordinal(int(day_ord))
        return f"{d.day} {d.strftime('%B')}"
    except Exception:
        return ""


def _sitting_fort(conn):
    """The fort of the room a council is sitting in right now, else None."""
    try:
        import parley_session as ps
        room = ps.formal_room()
        if room:
            from db.idle_engine import fort_of_room
            return fort_of_room(conn, room)
    except Exception as exc:
        print(f"[matters] sitting fort skipped: {exc}")
    return None


def council_title(conn, pid=None, fort_id=None):
    """{id, tier, holder} of the title whose board hears the lord's business, or
    None - THE ONE TITLE the agenda is filed under. It is exactly what
    main._council_title(pid) has always used: council_session.fiscal_title with
    the fort of the sitting's room (None outside a sitting - fiscal_title takes
    fort_id=None on purpose: a lord with one title and a seat the graph cannot
    name still has it heard at this board). Every agenda writer (the Economy,
    Military and Prisoners books, the docket) and every reader (propose, convene,
    chair_motion, state, has_proposal) resolves through this, so an item queued
    from any book is the one the sitting sees."""
    pid = pid or player_id(conn)
    if not pid:
        return None
    try:
        from db import council_session as cs
    except Exception as exc:
        print(f"[matters] council_title skipped: {exc}")
        return None

    def _read(fort_id=fort_id):
        if fort_id is None:
            fort_id = _sitting_fort(conn)
        try:
            return cs.fiscal_title(conn, fort_id, pid)
        except Exception as exc:
            print(f"[matters] council_title skipped: {exc}")
            return None
    return cs.memo(("council_title", pid, fort_id), _read)


def council_title_id(conn, pid=None, fort_id=None):
    """The id of council_title, '' when the lord holds none."""
    t = council_title(conn, pid, fort_id)
    return (t or {}).get("id", "")


def lord_title(conn, pid):
    """The docket's name for council_title (kept for the adapters)."""
    return council_title(conn, pid)


# Keys a motion's args may CARRY without being part of what the motion IS
# (bug inbox 10-30, "is the motion just a string?"): a press_case put to the
# table carries the witnesses it rests on, the court and the sitting it goes
# before - derived from the graph at put time and refreshed at execution, so
# they must never change the motion's identity (its agenda row, its docket
# card, settle_on_agenda's pop). parley_session's spec equality strips the same.
DERIVED_ARG_KEYS = ("witnesses", "court", "sitting_day")


def identity_args(args):
    """`args` without the DERIVED_ARG_KEYS: what makes two motions the same."""
    return {k: v for k, v in dict(args or {}).items() if k not in DERIVED_ARG_KEYS}


def _canon(args):
    return json.dumps(identity_args(args), sort_keys=True, separators=(",", ":"),
                      default=str)


def motion_key(kind, args):
    """kind:<8-hex crc32 of the canonical json of args> - the identity of a
    motion, whoever queued it."""
    h = zlib.crc32(_canon(args).encode()) & 0xFFFFFFFF
    return f"{kind}:{h:08x}"


def matter_id_for(kind, args):
    """The matter id of a book-queued motion. A prisoner's fate and a cause of
    war take the id their docket adapter gives them, so the book, the window
    and the docket agree on ONE matter; anything else is motion:<kind>:<crc>."""
    args = args or {}
    if kind == "prisoner_fate" and args.get("cid"):
        return f"prisoner:{args['cid']}"
    if kind == "answer_instrument" and args.get("iid"):
        return f"inst:{args['iid']}"       # the instrument's docket id, whatever the answer
    if kind == "answer_petition" and args.get("petition_id"):
        return str(args["petition_id"])    # the petition's docket id, whatever the answer
    if kind == "release_sentence" and args.get("cid"):
        return f"sentence:{args['cid']}"
    if kind == "settle_feud" and args.get("thread_id"):
        return f"feud:{args['thread_id']}"
    if kind == "post_handoff" and args.get("handoff_id"):
        return f"handoff:{args['handoff_id']}"
    if kind == "succession_clause" and args.get("cid"):
        return f"succession:{args['cid']}"      # whichever clause is put
    if kind == "pardon_case" and args.get("case_id"):
        return f"case:{args['case_id']}"
    if kind == "press_case" and args.get("case_id"):
        return f"case:{args['case_id']}"
    if kind in ("inquire", "close_inquiry", "charge_suspect", "search_suspect", "watch_suspect",
                "read_letters_suspect") and args.get("case_id"):
        return f"case:{args['case_id']}"       # the inquiry's own card
    if kind in ("audit", "dismiss_officer") and args.get("case_id"):
        return f"case:{args['case_id']}"       # crime-flow E1: an audit / a dismissal from the case's card
    if kind in _CAUSE_KINDS and args.get("cb") and args.get("def_top"):
        return f"cause:{args['cb']}:{args['def_top']}"
    if kind == "ask_aid" and args.get("key"): return f"feudal_aid:{args['key']}"
    if kind == "levy_subsidy" and args.get("cause"): return f"feudal_subsidy:{args['cause']}"
    return f"motion:{motion_key(kind, args)}"


# ------------------------------------------------------------------ the agenda

def _fe():
    from db import finance_engine
    return finance_engine


def _migrate(state):
    """Fold every legacy finance_state['proposal'][title] into the FRONT of its
    title's agenda and delete the legacy entry. True when anything moved."""
    prop = state.get("proposal")
    if not isinstance(prop, dict):
        if "proposal" in state:
            state.pop("proposal", None)
            return True
        return False
    ag = state.setdefault("agenda", {})
    for tid in sorted(prop):
        legacy = prop.get(tid)
        if isinstance(legacy, dict) and legacy.get("kind"):
            args = dict(legacy.get("args") or {})
            item = {"matter_id": matter_id_for(legacy["kind"], args),
                    "kind": legacy["kind"], "args": args,
                    "tabled_day": int(legacy.get("tabled_day") or 0)}
            lst = ag.setdefault(tid, [])
            # the same matter may already stand on the agenda: never two of it
            lst[:] = [x for x in lst if x.get("matter_id") != item["matter_id"]]
            lst.insert(0, item)
    state.pop("proposal", None)
    return True        # the legacy key itself was removed (even an empty one)


def _fold_titles(conn, state):
    """ONE AGENDA PER LORD. Every other title's list folds into the council
    title's (append, order kept, de-duplicated by matter_id) and its key is
    dropped. True only when an item actually moved (a save is then owed)."""
    ag = state.get("agenda")
    if not isinstance(ag, dict) or len(ag) < 2:
        return False
    ct = council_title_id(conn)
    if not ct:
        return False
    moved = False
    for tid in sorted(k for k in ag if k != ct):
        items = ag.pop(tid) or []
        if not items:
            continue
        lst = ag.setdefault(ct, [])
        have = {x.get("matter_id") for x in lst}
        for it in items:
            if it.get("matter_id") not in have:
                lst.append(it)
                have.add(it.get("matter_id"))
        moved = True
    return moved


def _load_agenda_state(conn):
    """(state, dirty): finance_state with any legacy proposal already folded."""
    state = _fe()._load_state(conn)
    dirty = _migrate(state)
    if not isinstance(state.get("agenda"), dict):
        state["agenda"] = {}          # an empty in-memory dict is no reason to save
    if _fold_titles(conn, state):
        dirty = True
    return state, dirty


def _save(conn, state):
    _fe()._save_state(conn, state)


def agenda(conn, title_id):
    """The ordered agenda of one title (a copy). Migrates a legacy proposal on
    the way."""
    state, dirty = _load_agenda_state(conn)
    if dirty:
        _save(conn, state)
    return copy.deepcopy(list(state["agenda"].get(title_id) or []))


def all_agendas(conn):
    """{title_id: [items]} for every title with anything tabled."""
    state, dirty = _load_agenda_state(conn)
    if dirty:
        _save(conn, state)
    return {t: copy.deepcopy(list(v)) for t, v in sorted(state["agenda"].items()) if v}


def table(conn, title_id, matter_id, kind, args, day=None, replace=False):
    """Put a motion on a title's agenda (the end of the line).
    -> {"ok", "reason", "item"}. A matter already there, or the same motion
    under another id, is REFUSED with a reason - unless replace=True, where the
    old entry of the same matter id is swapped in place (a prisoner whose fate
    the lord changed his mind about)."""
    if not title_id or not kind:
        return {"ok": False, "reason": "There is nothing to put to the council."}
    from db import finance_sweep
    if kind not in finance_sweep.MOTION_KINDS and kind not in STRATEGIC_MOTION_KINDS and kind not in FEUDAL_MOTION_KINDS and kind not in SPOKEN_MOTION_KINDS:
        return {"ok": False, "reason": "The council has no such motion.",
                "code": "no_such_motion"}
    args = dict(args or {})
    if kind == "start_work" and args.get("place_id") and not args.get("place_name"):
        # P10: a town wall's motion carries its town and who pays through tabling, carrying,
        # sealing and the decree (the args go whole); the town's NAME rides along for the chair
        r_ = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": str(args["place_id"])})
        if r_ and r_[0][0]:
            args["place_name"] = str(r_[0][0])
    matter_id = matter_id or matter_id_for(kind, args)
    if day is None:
        day = _today(conn)
    state, _dirty = _load_agenda_state(conn)
    lst = state["agenda"].setdefault(title_id, [])
    mk = motion_key(kind, args)
    for i, it in enumerate(lst):
        same = it.get("matter_id") == matter_id
        if same and replace:
            lst[i] = {"matter_id": matter_id, "kind": kind, "args": args,
                      "tabled_day": int(it.get("tabled_day") or day)}
            _save(conn, state)
            bump_epoch()
            return {"ok": True, "reason": "", "item": copy.deepcopy(lst[i])}
        if same or motion_key(it.get("kind", ""), it.get("args")) == mk:
            return {"ok": False, "reason": "That matter is already on the agenda.",
                    "code": "duplicate"}
    if len(lst) >= AGENDA_BOUND:
        print(f"[matters] WARNING: the agenda of {title_id} holds {len(lst)} items "
              f"(bound {AGENDA_BOUND}); refusing {matter_id}")
        return {"ok": False, "reason": "The agenda is full; the council cannot "
                                       "hold more than it has.", "code": "full"}
    item = {"matter_id": matter_id, "kind": kind, "args": args,
            "tabled_day": int(day)}
    lst.append(item)
    _save(conn, state)
    bump_epoch()
    return {"ok": True, "reason": "", "item": copy.deepcopy(item)}


def untable(conn, title_id, matter_id):
    """Take a matter off the agenda. -> {"ok", "reason"}."""
    state, dirty = _load_agenda_state(conn)
    lst = state["agenda"].get(title_id) or []
    keep = [x for x in lst if x.get("matter_id") != matter_id]
    if len(keep) == len(lst):
        if dirty:
            _save(conn, state)
        return {"ok": False, "reason": "That matter is not on the agenda."}
    state["agenda"][title_id] = keep
    _save(conn, state)
    bump_epoch()
    return {"ok": True, "reason": ""}


def untable_front(conn, title_id):
    """Remove agenda[0] (the facade's `kind ''` clears the slot's front)."""
    ag = agenda(conn, title_id)
    if not ag:
        return {"ok": True, "reason": ""}
    return untable(conn, title_id, ag[0]["matter_id"])


def reorder(conn, title_id, ordered_ids):
    """Put the named matters first, in the order given; any not named keep
    their order after them. Ids that are not on the agenda are ignored.
    -> {"ok", "reason", "agenda"}."""
    state, _dirty = _load_agenda_state(conn)
    lst = state["agenda"].get(title_id) or []
    by_id = {x.get("matter_id"): x for x in lst}
    named, seen = [], set()
    for mid in ordered_ids or []:
        if mid in by_id and mid not in seen:
            named.append(by_id[mid])
            seen.add(mid)
    rest = [x for x in lst if x.get("matter_id") not in seen]
    state["agenda"][title_id] = named + rest
    _save(conn, state)
    bump_epoch()
    return {"ok": True, "reason": "", "agenda": copy.deepcopy(state["agenda"][title_id])}


def pop_settled(conn, title_id, matter_id, motion=None):
    """Drop a matter from the agenda because it was SETTLED (decreed, carried).
    Matches by matter id, and by motion identity when a motion is given (the
    same motion queued from the book under another id). True when it removed
    anything."""
    state, dirty = _load_agenda_state(conn)
    lst = state["agenda"].get(title_id) or []
    mk = motion_key(motion.get("kind", ""), motion.get("args")) if motion else None
    keep = [x for x in lst if x.get("matter_id") != matter_id
            and not (mk and motion_key(x.get("kind", ""), x.get("args")) == mk)]
    if len(keep) == len(lst):
        if dirty:
            _save(conn, state)
        return False
    state["agenda"][title_id] = keep
    _save(conn, state)
    bump_epoch()
    return True


def _same_motion(item, motion):
    return motion_key(item.get("kind", ""), item.get("args")) == motion_key(
        (motion or {}).get("kind", ""), (motion or {}).get("args"))


def settle_on_agenda(conn, motion, matter_id=""):
    """A motion was SETTLED (carried and done, rejected, decreed): it leaves
    EVERY title's agenda, matched by motion identity (and by matter id when one
    is given - the same matter queued from a book under another id). True when
    it removed anything. The one pop-on-settle door the council and the lord's
    decree both use."""
    state, dirty = _load_agenda_state(conn)
    removed = False
    for tid, lst in list(state["agenda"].items()):
        keep = [x for x in lst if not (
            (matter_id and x.get("matter_id") == matter_id)
            or (motion and _same_motion(x, motion)))]
        if len(keep) != len(lst):
            state["agenda"][tid] = keep
            removed = True
    if removed or dirty:
        _save(conn, state)
    if removed:
        bump_epoch()
    return removed


def mark_on_floor(conn, motion, floor=True, matter_id=""):
    """Record that the agenda item for `motion` is (or is no longer) on the
    table's floor: item["on_floor"]. Matched by motion identity, or by
    `matter_id` (an opening drama tabled with no chosen motion has none to
    match - bug 20261120-221001). True when an item changed."""
    state, dirty = _load_agenda_state(conn)
    changed = False
    for lst in state["agenda"].values():
        for it in lst:
            hit = ((bool(matter_id) and it.get("matter_id") == matter_id)
                   or (bool(motion) and _same_motion(it, motion)))
            if hit and bool(it.get("on_floor")) != bool(floor):
                it["on_floor"] = bool(floor)
                changed = True
    if changed or dirty:
        _save(conn, state)
    if changed:
        bump_epoch()
    return changed


def clear_floor(conn):
    """Nothing is on the floor any more (the sitting rose undecided, or the lord
    cleared the question): every agenda item's on_floor goes off. Returns how
    many were on it."""
    state, dirty = _load_agenda_state(conn)
    n = 0
    for lst in state["agenda"].values():
        for it in lst:
            if it.get("on_floor"):
                it["on_floor"] = False
                n += 1
    if n or dirty:
        _save(conn, state)
    if n:
        bump_epoch()
    return n


def carried_over(conn, title_id=None):
    """How many agenda items wait for the next sitting."""
    if title_id:
        return len(agenda(conn, title_id))
    return sum(len(v) for v in all_agendas(conn).values())


def fiscal_key_of(matter_id, title_id=""):
    """The qualified fiscal key behind a matter id ('fiscal:<title>:<key>' ->
    '<key>', e.g. 'steward_ask' or 'riot:<county>'), else ''. The title's own id
    is stripped when it is known; else the first ':' after the 'fiscal:' prefix
    ends it (title ids carry no colon)."""
    mid = str(matter_id or "")
    if not mid.startswith("fiscal:"):
        return ""
    rest = mid[len("fiscal:"):]
    if title_id and rest.startswith(title_id + ":"):
        return rest[len(title_id) + 1:]
    return rest.split(":", 1)[1] if ":" in rest else ""


def motion_of(item, title_id=""):
    """The {kind, args} an agenda item stands for - plus its fiscal_key when the
    item is a docket fiscal matter (its id is fiscal:<title>:<key>): a tabled
    steward / marshal ask must keep its officer's FOR stake in the division, and
    a carried skim_found / riot:<county> must be marked heard when it settles.
    EVERY place that builds a spec from an agenda item goes through here."""
    out = {"kind": item.get("kind", ""), "args": dict(item.get("args") or {})}
    fkey = fiscal_key_of(item.get("matter_id"), title_id)
    if fkey:
        out["fiscal_key"] = fkey
    return out


def strategic_proposal_line(spec):
    k, a = str((spec or {}).get("kind") or ""), (spec or {}).get("args") or {}
    return {"war_counsel": f"the lord's call for war counsel against {a.get('foe_name') or 'the threat'}",
            "town_relief": f"the lord's order for relief in {a.get('place_name') or 'the failing town'}",
            "order_inspection": f"the lord's order to inspect {a.get('county_name') or 'the outlying county'}",
            "ask_aid": f"the lord's request for a customary aid for {a.get('noun') or 'the occasion'}",
            "levy_subsidy": f"the crown's call for {a.get('noun') or 'a fifteenth subsidy'}",
            "spoken_order": f"the lord's spoken business: {a.get('summary') or 'council business'}"}.get(k, "")


def queue_spoken_council_item(conn, summary="", *, kind="spoken_order", args=None, officer_cid="", office="", title_id="", pid=None, day=None, source="chip"):
    """Record an explicit chip/structured-act governance order onto tomorrow's council agenda (never prose)."""
    src = str(source or "").strip().lower()
    if src not in SPOKEN_SOURCES: return {"ok": False, "reason": "Requires an explicit structured act or chip.", "matter_id": "", "title_id": "", "item": None}
    pid = pid or player_id(conn)
    tid = str(title_id or council_title_id(conn, pid) or "")
    if not tid: return {"ok": False, "reason": "The lord holds no council title.", "matter_id": "", "title_id": "", "item": None}
    k, a = str(kind or "spoken_order").strip(), dict(args or {})
    if k == "spoken_order":
        clean = " ".join(str(summary or a.get("summary") or "").split()).strip()[:140]
        if not clean: return {"ok": False, "reason": "No council business summary given.", "matter_id": "", "title_id": tid, "item": None}
        a = {"summary": clean, "office": str(office or a.get("office") or "").strip().lower(), "officer_cid": str(officer_cid or a.get("officer_cid") or ""), "source": src}
    res = table(conn, tid, "", k, a, day=day)
    item = res.get("item")
    return {"ok": bool(res.get("ok")), "reason": str(res.get("reason") or ""), "matter_id": (item or {}).get("matter_id", ""), "title_id": tid, "item": item}


def feudal_table_fact(conn, kind, args):
    a = args or {}
    return {"ask_aid": f"Customary aid: asking direct vassals and rich household purses for {a.get('noun') or 'the occasion'}.",
            "levy_subsidy": f"King's Fifteenth: levying a fifteenth across lay purses and counties over three months for {a.get('noun') or 'a lawful cause'} (church exempt)."}.get(kind, "")

def item_line(conn, item, blobs=None):
    mo = motion_of(item)
    return strategic_proposal_line(mo) or __import__("db.finance_matters", fromlist=["proposal_line"]).proposal_line(mo, blobs or {})


def agenda_lines(conn, title_id):
    """/api/council/state's agenda: [{matter_id, line, kind, on_floor}]."""
    items = agenda(conn, title_id) if title_id else []
    if not items:
        return []
    blobs = {}
    try:
        from db import council_session as cs
        blobs = cs.fiscal_blobs(conn, title_id)
    except Exception as exc:
        print(f"[matters] agenda blobs skipped: {exc}")
    return [{"matter_id": it["matter_id"], "line": item_line(conn, it, blobs),
             "kind": it["kind"], "on_floor": bool(it.get("on_floor"))}
            for it in items]


# ---------------------------------------------------------- the sitting's own
# What THIS sitting has heard. In memory, like the formal register it mirrors
# (a reload loses both together): `presented` = made the matter before the
# table; `moved` = put as a question. The agenda itself is the durable state.

_SITTING = {"presented": set(), "moved": set()}


def begin_sitting():
    _SITTING["presented"] = set()
    _SITTING["moved"] = set()


def end_sitting():
    begin_sitting()


def note_presented(matter_id):
    _SITTING["presented"].add(matter_id)


def note_moved(matter_id):
    _SITTING["presented"].add(matter_id)
    _SITTING["moved"].add(matter_id)


def next_unheard(conn, title_id, moved_only=False):
    """The first agenda item this sitting has not heard (presented as the
    matter, or - with moved_only - not yet put as a question), else None."""
    seen = _SITTING["moved"] if moved_only else _SITTING["presented"]
    advised = _advised_keys(conn, title_id)
    riding = _riding_ids(conn)
    dmap = deferred_map(conn)
    today = _today(conn)
    for it in agenda(conn, title_id):
        # a matter put off to a later sitting is not heard in this one
        # (bug 20261121 council defer: Before You's defer and the sitting's are one store)
        if int(dmap.get(it["matter_id"], 0) or 0) > today:
            continue
        # an item on the floor is being heard (and survives a reload that lost
        # the sitting's in-memory set)
        if it["matter_id"] not in seen and not it.get("on_floor")                 and not _is_advised(it, advised) and it["matter_id"] not in riding:
            return it
    return None


def _riding_ids(conn):
    """The matters whose answer rides in the lord's letter (db/matter_post.py):
    a sitting does not put them - his word is already given, on the road."""
    try:
        from db import matter_post
        return matter_post.riding_ids(conn)
    except Exception as exc:
        print(f"[matters] riding answers unread: {exc}")
        return set()


def _advised_keys(conn, title_id):
    """The keys and matter ids of the council's advice pending the lord's seal
    (db/council_recs). An item the table already weighed is not put again until
    he has answered it (Argon 10-21)."""
    try:
        from db import council_recs as _cr
        out = set()
        # ALL pending, delivered or not: the chair must not re-put an item whose
        # advice is still on its way to the lord (bug inbox 10-21 eve, Argon)
        for r in _cr.pending(conn, title_id, delivered_only=False):
            out.add(r.get("key") or "")
            out.add(r.get("matter_id") or "")
        out.discard("")
        return out
    except Exception:
        return set()


def _is_advised(it, advised):
    if not advised:
        return False
    if it.get("matter_id") in advised:
        return True
    try:
        return motion_key(it.get("kind", ""), it.get("args")) in advised
    except Exception:
        return False


def item_for_spec(conn, title_id, spec):
    """The agenda item a {kind, args} spec stands for, else None."""
    if not spec:
        return None
    for it in agenda(conn, title_id):
        if _same_motion(it, spec):
            return it
    return None


def pick_for_chair(conn, title_id, matter_spec):
    """The chair's business for the CURRENT floor matter: returns the agenda
    item matching `matter_spec` if it has not yet been moved, advised, or
    answered by letter. When `matter_spec` is None (free/advisory topic with
    no structured matter on the floor), returns None — NEVER silently steals
    an unrelated queued agenda item via next_unheard()."""
    if not matter_spec or not matter_spec.get("kind"):
        return None
    cur = item_for_spec(conn, title_id, matter_spec)
    if cur is not None and _is_advised(cur, _advised_keys(conn, title_id)):
        cur = None
    if cur is not None and cur["matter_id"] in _riding_ids(conn):
        cur = None          # his answer to it rides in a letter (db/matter_post.py)
    if cur is not None and cur["matter_id"] not in _SITTING["moved"]:
        note_presented(cur["matter_id"])
        _release_heard(conn, cur["matter_id"])
        return cur
    return None


def _release_heard(conn, matter_id):
    """A sitting that hears a matter releases its delivery hold (db/bearer.py):
    the officers are at the table. Never raises."""
    try:
        from db import bearer
        bearer.release_many(conn, [matter_id])
    except Exception as exc:
        print(f"[matters] hold release skipped: {exc}")


# ------------------------------------------------------------- deferral state

def _read_ms_row(conn):
    return _rows(conn, "MATCH (g:GameState) RETURN g.matters_state")


def load_matters_state(conn):
    """The deferral state, defaulted. A world that predates the column gets it
    here, once, outside any transaction (the diplomacy pattern)."""
    from db import council_session as _cs_ms
    def _read_raw():
        try:
            try:
                rows = _read_ms_row(conn)
            except Exception:
                from db import schema
                schema.ensure_migrations(conn)
                rows = _read_ms_row(conn)
            return rows[0][0] if rows and rows[0][0] else ""
        except Exception as exc:
            print(f"[matters] matters_state read skipped: {exc}")
            return ""
    try:
        raw = _cs_ms.memo(("matters_state_raw", id(conn)), _read_raw)
        ms = json.loads(raw) if raw else {}
    except Exception as exc:
        print(f"[matters] matters_state read skipped: {exc}")
        ms = {}
    if not isinstance(ms, dict):
        ms = {}
    out = copy.deepcopy(STATE_DEFAULT)
    if isinstance(ms.get("deferred"), dict):
        out["deferred"] = {str(k): int(v) for k, v in ms["deferred"].items()
                           if isinstance(v, (int, float))}
    if isinstance(ms.get("petitions"), list):
        out["petitions"] = ms["petitions"]
    if isinstance(ms.get("notes"), list):
        out["notes"] = [str(x) for x in ms["notes"]][-NOTES_KEEP:]
    try:
        out["gloss_dismissed_day"] = int(ms.get("gloss_dismissed_day") or 0)
    except Exception:
        out["gloss_dismissed_day"] = 0
    if "petition_window" in ms:
        try:
            out["petition_window"] = int(ms.get("petition_window") or 0)
        except Exception:
            out["petition_window"] = 0
    if isinstance(ms.get("clauses"), dict):
        out["clauses"] = {str(k): str(v) for k, v in ms["clauses"].items()
                          if str(v) in CLAUSES}
    if isinstance(ms.get("petition_rest"), dict):
        out["petition_rest"] = {str(k): int(v) for k, v in ms["petition_rest"].items()
                                if isinstance(v, (int, float))}
    # the page's daily word and the told-before-tried seed (db/daily_word.py)
    for key in ("told_seeded", "daily_word_day", "daily_word_mail_min"):
        if key in ms:
            try:
                out[key] = int(ms.get(key) or 0)
            except Exception:
                pass
    # {deed id: the choice the lord took}: a witnessed deed he has dealt with
    # (look away, tell, keep the secret, use it) leaves his docket for good.
    # A key here is WHITELISTED or the next save drops it.
    if isinstance(ms.get("witnessed"), dict):
        out["witnessed"] = {str(k): str(v) for k, v in
                            list(ms["witnessed"].items())[-WITNESSED_KEEP:]}
    # the one-night matters (deed reactions P3, db/contracts.py)
    if isinstance(ms.get("nights"), list):
        out["nights"] = [n for n in ms["nights"] if isinstance(n, dict)]
    # the delivery holds (db/bearer.py): WHITELISTED here or the next save drops it
    if isinstance(ms.get("bearer"), dict):
        out["bearer"] = ms["bearer"]
    # the answers riding in the lord's letters (db/matter_post.py): WHITELISTED
    # here or the next save drops them (and the matter's answer is lost on the road)
    if isinstance(ms.get("matter_post"), dict):
        out["matter_post"] = ms["matter_post"]
    # answers that reached their soul and did not land (matter_post.failures): same rule
    if isinstance(ms.get("matter_post_failed"), dict):
        out["matter_post_failed"] = ms["matter_post_failed"]
    # the lord's justice orders riding in his letters, and the ones that failed on arrival
    # (db/matter_post.py ORDER_KEY / ORDER_FAILED_KEY): same rule - unlisted, the next save
    # dropped the record the moment it was written and the order never landed
    for _ok in ("order_post", "order_post_failed"):
        if isinstance(ms.get(_ok), dict):
            out[_ok] = ms[_ok]
    # the towns' yearly choosing of their reeves (db/reeve_choosing.py): same rule - a key not
    # whitelisted here is dropped by the next save, and the choosing is forgotten
    if isinstance(ms.get("reeve_choices"), dict):
        out["reeve_choices"] = ms["reeve_choices"]
    # the town's rites - weddings, baptisms, funerals of its notables (db/town_rites.py): same rule
    if isinstance(ms.get("town_rites"), dict):
        out["town_rites"] = ms["town_rites"]
    # the opening days' one-visit-a-day counter (db/opening_pace.py): same rule
    if isinstance(ms.get("opening_pace"), dict):
        out["opening_pace"] = {str(k): int(v) for k, v in ms["opening_pace"].items()
                               if isinstance(v, (int, float))}
    # Day-1 opening hooks explicitly settled via council/decree (db/opening_hook.py): same rule
    if isinstance(ms.get("opening_resolved"), dict):
        out["opening_resolved"] = {str(k): str(v) for k, v in ms["opening_resolved"].items()}
    # a granted debt petition's respite (db/petitions.py; justice_engine._service_debts reads it): same rule
    if isinstance(ms.get("debt_respite"), dict):
        out["debt_respite"] = {str(k): v for k, v in ms["debt_respite"].items() if isinstance(v, dict)}
    if isinstance(ms.get("war_resolved"), dict):
        out["war_resolved"] = {str(k): int(v) for k, v in list(ms["war_resolved"].items())[-64:]
                               if isinstance(v, (int, float))}
    if isinstance(ms.get("strategic_resolved"), dict):
        out["strategic_resolved"] = {str(k): int(v) for k, v in list(ms["strategic_resolved"].items())[-64:]
                                     if isinstance(v, (int, float))}
    return out


def save_matters_state(conn, ms):
    """ONE short write, a str ('' is the empty state), never inside a txn."""
    from db import council_session as _cs_ms
    raw = json.dumps(ms) if ms else ""
    conn.execute("MATCH (g:GameState) SET g.matters_state = $s", {"s": raw})
    _cs_ms.memo_drop(("matters_state_raw", id(conn)))


def deferred_map(conn):
    return load_matters_state(conn)["deferred"]


def defer(conn, matter_id, until_day, today=None):
    """Defer a matter to `until_day` (the source's own clock keeps running; the
    docket still shows the deadline). Expired deferrals are pruned in the same
    write. -> {"ok", "reason", "until_day"}."""
    today = _today(conn) if today is None else int(today)
    until_day = int(until_day)
    if not matter_id:
        # a free topic has no id to key the store by (an "" key would defer
        # every free topic at once): it only takes the sitting's own skip
        return {"ok": False, "reason": "That has no matter to put off."}
    if until_day <= today:
        return {"ok": False, "reason": "Name a later day than today."}
    ms = load_matters_state(conn)
    ms["deferred"] = {k: v for k, v in ms["deferred"].items() if v > today}
    ms["deferred"][matter_id] = until_day
    save_matters_state(conn, ms)
    # a deferred agenda item is off the table's floor (the sitting that put it off)
    mark_on_floor(conn, None, False, matter_id=matter_id)
    bump_epoch()
    return {"ok": True, "reason": "", "until_day": until_day}


def next_sitting_day(conn, today=None):
    """The day-ordinal of the next SCHEDULED council sitting after today, or
    None - what a council Defer puts a matter off 'to the next sitting' means."""
    today = _today(conn) if today is None else int(today)
    best = None
    for (abs_min,) in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
                  "AND e.state = 'scheduled' RETURN e.abs_minute"):
        day = int(abs_min) // 1440
        if day > today and (best is None or day < best):
            best = day
    return best


def _todays_sitting_ev(conn):
    """The id of today's scheduled council sitting (before it convenes the
    register has no ev_id to read the dawn-baked matter from), else ''."""
    today = _today(conn)
    best = ""
    best_min = None
    for eid, abs_min in _rows(
            conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
                  "AND e.state = 'scheduled' RETURN e.id, e.abs_minute"):
        if int(abs_min) // 1440 == today and (best_min is None or int(abs_min) < best_min):
            best, best_min = str(eid), int(abs_min)
    return best


def sitting_matter_skipped(conn, ps, bk, deferral=True, title_id=None,
                           advised=True):
    """Is the dawn-baked sitting matter `bk` (council_session.baked_matter's
    dict) DONE or put off, so no sitting site may open or count it?  ONE helper
    for every baked_matter site (convene, the waiting agenda, the chair's
    motion, the rising, the absent sitting - bug 20261120-222930 / 221621):
    settled by its baked spec OR by its matter identity (a feud answered by a
    different motion), put off by a defer, or an opening:* drama that is no
    longer live (resolved or its feud ended by a dismissal).  `deferral=False`
    leaves the defer test to the caller (the agenda view lists deferred rows).
    L2671: advice the table already gave on it, pending the lord's seal, or his
    answer riding in a letter, skips it too, as the agenda pickers skip such an
    item (`title_id` the council title, resolved when None; `advised=False`
    leaves that to the caller - the docket's tabled mark)."""
    if not (bk or {}).get("found"):
        return False
    spec, mid = bk.get("spec"), str(bk.get("matter_id") or "")
    if spec and ps.spec_settled(spec):
        return True
    if mid and ps.matter_settled(mid):
        return True
    if advised and (spec or mid):
        try:
            tid = title_id if title_id is not None else council_title_id(conn)
            _sp = spec if isinstance(spec, dict) else {}
            if tid and _is_advised({"matter_id": mid or None,
                                    "kind": _sp.get("kind", ""),
                                    "args": _sp.get("args")},
                                   _advised_keys(conn, tid)):
                return True
            if mid and mid in _riding_ids(conn):
                return True
        except Exception as exc:
            print(f"[matters] baked matter's advice unread: {exc}")
    if deferral and mid and int(deferred_map(conn).get(mid, 0) or 0) > _today(conn):
        return True
    # put off by the council Defer THIS sitting, even with no id to key a stored
    # deferral on (bugs-1121 review Neon #3 / Carbon #1)
    if deferral and spec and ps.spec_deferred_here(spec):
        return True
    if mid == "opening:works":
        try:
            from db import opening_works
            return opening_works.live(conn) is None
        except Exception as exc:
            print(f"[matters] opening works liveness unread: {exc}")
            return False
    if mid.startswith("opening:"):
        try:
            from db import opening_hook
            return opening_hook.hook_matter_id(conn) != mid
        except Exception as exc:
            print(f"[matters] opening hook liveness unread: {exc}")
    return False


def council_agenda_items(conn, pid, title_id, ps=None):
    """THE one agenda the lord's Before You (GET /api/matters) and the council's
    'N more waiting' both read (bug 20261120-221001/221045): the tabled items
    plus today's dawn-baked sitting matter (read via the register's ev_id, else
    today's scheduled sitting before it convenes), minus what is settled, advised
    or riding.  -> [{"id", "line", "spec", "item", "on_floor", "baked",
    "deferred_until"}] in agenda order (deferred_until 0 = not deferred; a
    deferred row is still LISTED - the council's waiting count drops it)."""
    if ps is None:
        import parley_session as ps
    from db import council_session as cs
    from db import finance_matters as fm
    today = _today(conn)
    dmap = deferred_map(conn)
    out, seen = [], set()
    blobs = cs.fiscal_blobs(conn, title_id) if title_id else {}
    advised = _advised_keys(conn, title_id) if title_id else set()
    riding = _riding_ids(conn) if title_id else set()
    for it in (agenda(conn, title_id) if title_id else []):
        mid = str(it.get("matter_id") or "")
        if _is_advised(it, advised) or (mid and mid in riding):
            continue
        spec = motion_of(it, title_id)
        if (spec and ps.spec_settled(spec)) or (mid and ps.matter_settled(mid)):
            continue
        du = int(dmap.get(mid, 0) or 0)
        seen.add(mid)
        out.append({"id": mid, "line": str(item_line(conn, it, blobs) or fm.proposal_line(it, blobs) or mid),
                    "spec": spec, "item": it, "on_floor": bool(it.get("on_floor")),
                    "baked": False, "deferred_until": du if du > today else 0})
    try:
        ev_id = ps.formal_state().get("ev_id") or _todays_sitting_ev(conn)
        bk = cs.baked_matter(conn, ev_id) if ev_id else {"found": False}
        bk_spec = bk.get("spec") if bk.get("found") else None
        bk_line = str(bk.get("line") or "").strip() if bk.get("found") else ""
        bk_mid = str(bk.get("matter_id") or "").strip() if bk.get("found") else ""
        if (bk_spec and bk_line and not sitting_matter_skipped(conn, ps, bk, deferral=False,
                                                               title_id=title_id or "")
                and not (bk_mid and bk_mid in seen)
                and not any(x["spec"] and ps.same_spec(x["spec"], bk_spec) for x in out)):
            du = int(dmap.get(bk_mid, 0) or 0) if bk_mid else 0
            # bugs-1121 review (Carbon #3): the baked row is "before the table now"
            # while the register holds it on the floor
            on_floor = False
            try:
                on_floor = bool(ps.formal_is_council() and (
                    (bk_mid and ps.formal_matter_id() == bk_mid)
                    or ps.same_spec(ps.formal_standing_spec(), bk_spec)))
            except Exception:
                on_floor = False
            out.append({"id": bk_mid or "__baked__", "line": bk_line, "spec": bk_spec,
                        "item": None, "on_floor": on_floor, "baked": True,
                        "deferred_until": du if du > today else 0})
    except Exception as exc:
        print(f"[matters] baked agenda fallback skipped: {exc}")
    return out


def undefer(conn, matter_id):
    ms = load_matters_state(conn)
    if matter_id not in ms["deferred"]:
        return {"ok": False, "reason": "That matter was not put off."}
    ms["deferred"].pop(matter_id, None)
    save_matters_state(conn, ms)
    bump_epoch()
    return {"ok": True, "reason": ""}


# ------------------------------------------------------------- the council day

def council_info(conn, today=None, hour=None):
    """When the council next sits and whether one is seated (cheap: no model,
    no world context). next_day is today while the sitting is still to come."""
    if today is None or hour is None:
        today, hour = _clock(conn)
    days, end_hour = (0, 2), 11
    try:
        from db import council_session as cs
        days = tuple(cs.COUNCIL_DAYS)
        end_hour = int(cs.COUNCIL_HOUR) + (int(cs.COUNCIL_DURATION_MIN) + 59) // 60
    except Exception as exc:
        print(f"[matters] council constants skipped: {exc}")
    at_hour = None
    try:
        at_hour = int(cs.COUNCIL_HOUR)
    except Exception:
        at_hour = None
    # crime-flow A1.3: a sitting minted for TODAY and not yet ended holds the
    # day, whatever the constant says (Day 1's sitting is re-seated to 15:00).
    # Read as council_session reads it: a 'scheduled' council_sitting EventNode,
    # abs_minute = day ordinal * 1440 + minute of day.
    today_sitting = None
    try:
        now_min = int(today) * 1440 + int(hour) * 60
        for abs_min, dur in _rows(
                conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
                      "AND e.state = 'scheduled' AND e.abs_minute >= $a AND e.abs_minute < $b "
                      "RETURN e.abs_minute, e.duration_min ORDER BY e.abs_minute",
                {"a": int(today) * 1440, "b": (int(today) + 1) * 1440}):
            if now_min < int(abs_min) + int(dur or 0):
                today_sitting = int(abs_min)
                break
    except Exception as exc:
        print(f"[matters] today's sitting read skipped: {exc}")
    nxt = None
    if today_sitting is not None:
        nxt = int(today)
        at_hour = (today_sitting % 1440) // 60
    for d in range(int(today), int(today) + 8):
        if nxt is not None:
            break
        if datetime.date.fromordinal(d).weekday() in days:
            if d == today and hour >= end_hour:
                continue
            nxt = d
            break
    seated = None
    try:
        pid = player_id(conn)
        rows = _rows(conn, "MATCH (c:Character) WHERE c.council_of = $p "
                           "RETURN count(c)", {"p": pid})
        seated = bool(rows and int(rows[0][0] or 0) > 0)
    except Exception as exc:
        print(f"[matters] council seat count skipped: {exc}")
    return {"next_day": nxt, "day_name": (datetime.date.fromordinal(nxt).strftime("%A")
                                          if nxt else ""),
            "days_away": (nxt - today) if nxt else None, "seated": seated,
            "at_hour": at_hour}


def _next_council_day_after(today):
    """The first council day strictly after today, else today + 3."""
    days = (0, 2)
    try:
        from db import council_session as cs
        days = tuple(cs.COUNCIL_DAYS)
    except Exception as exc:
        print(f"[matters] council days skipped: {exc}")
    for d in range(int(today) + 1, int(today) + 8):
        if datetime.date.fromordinal(d).weekday() in days:
            return d
    return int(today) + DEFER_FALLBACK_DAYS


# ----------------------------------------------------------------- the matter

def _cap(text):
    text = str(text or "").strip()
    return text[:1].upper() + text[1:]


def _matter(id_, kind, source, line, *, about=None, proposer_cid="", title_id="", raised_day=0,
            due_day=0, cost="", motion=None, ref=None, block="", decree=None,
            answer=None, table_why=None, glyph="", source_label="", lede="",
            extra_verbs=None):
    """One docket row. Underscore keys are the adapter's verb instructions and
    are consumed (and dropped) by _finish:
      _block   every verb disabled with this reason (a charge against the lord)
      _decree  (enabled, why_not) for the decree verb
      _answer  {"choices": [...]} for an instrument's own answers
      _table_why  why `table` is disabled when the matter carries no motion
      _extra   [(verb id, enabled, why_not, {extra keys})] verbs only this
               source has (hear, release, ...)
    glyph / source_label / lede are the UI's (fixed narration of the source's
    own facts; never invented)."""
    out = {
        "id": id_, "kind": kind, "source": source, "line": line,
        "about": list(about or []), "title_id": title_id or "",
        "raised_day": int(raised_day or 0), "due_day": int(due_day or 0),
        "cost_of_ignoring": cost or "", "stakes": [], "unknown_stakes": 0,
        "verbs": [], "band": "later",
        "glyph": glyph or SOURCE_GLYPH.get(source, "scroll"),
        "source_label": source_label or SOURCE_LABEL.get(source, ""),
        "lede": lede or "",
        "motion": motion, "tabled": False, "ref": dict(ref or {}),
        "_block": block, "_decree": decree, "_answer": answer,
        "_table_why": table_why, "_extra": list(extra_verbs or []),
    }
    if proposer_cid:
        out["proposer_cid"] = str(proposer_cid)
    return out


# ------------------------------------------------------------ the stakes reader
# ONE reader (plans/matters.md B3, A3.4): the docket card's "who stands where"
# AND the council division's per-councillor stake both come from stakes_raw. It
# replaces the two private readers (council_division.supporter_cast's skim-only
# query and council_engine._supporters_of's all-crime query): both now read
# _supporters_of's set.

def _alive(conn, cid):
    from db import supports
    return supports._alive(conn, cid)


def _name_of(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (rows[0][0] if rows and rows[0][0] else "") or ""


def _deed_of_args(conn, args):
    """(deed id, case or None) for a motion's args: deed_id, else the deed of
    its case_id."""
    from db import justice_engine as je
    did = args.get("deed_id") or ""
    case = None
    if args.get("case_id"):
        case = je.case_of(conn, args["case_id"])
        if not did and case:
            did = je._deed_id_of(conn, case)
    return did, case


def _deed_stakes(conn, pid, deed_id, flip=False):
    """The souls with a stake in a deed being pressed: the wronged (the victim,
    the victim's close kin) FOR it, its living beneficiaries AGAINST, bounded
    flip=True reads it as a pardon (the sides swap). Never the doers, never the
    lord himself. Unbounded (see bound_stakes)."""
    from db import deeds, dungeon, supports
    deed = deeds.get(conn, deed_id) if deed_id else None
    if not deed:
        return []
    inv = deeds.involved(conn, deed_id)
    doers = {c for c, r in inv if r in ("actor", "partner")}
    victim = deed.get("victim_id") or ""
    skip = set(doers) | {pid or ""}
    pro, con = [], []
    if victim and victim not in skip and _alive(conn, victim):
        pro.append({"cid": victim, "why": "the wronged"})
    if victim:
        for k in sorted(dungeon._kin_ids(conn, victim)):
            if k in skip or k == victim or any(p["cid"] == k for p in pro):
                continue
            if _alive(conn, k):
                pro.append({"cid": k, "why": "kin of the wronged"})
    shared = deed.get("crime_key") in ("embezzlement", "theft")
    # those who stand with the doer (supports.stands_with): a rival glad only
    # of the victim's harm does not take the doer's side against pressing it
    for b in supports.supporters(conn, deed_id):
        if b in skip or any(p["cid"] == b for p in pro):
            continue
        spouse = shared and any(deeds._wed(conn, b, d) for d in doers)
        con.append({"cid": b, "why": "shared the takings" if spouse else "gains by it"})
    # NOT bounded here: this list is what the council's division reads, and a
    # seated councillor's stake must never be truncated away. The bound is for
    # DISPLAY only (bound_stakes: the docket card, the table's fact line).
    if flip:
        pro, con = con, pro
    return ([dict(p, side="for") for p in pro] + [dict(c, side="against") for c in con])


def _officer_stakes(conn, pid, kind, args, title_id, fiscal_key, seated):
    from db import council_division as cdiv
    from db import council_engine as ce
    from db import finance_engine as fe
    state = fe._load_state(conn)
    if kind == "dismiss_officer":
        office = args.get("office", "steward")
        officer = cdiv._officer_cid(conn, fe, state, title_id, office, seated, pid=pid)
        if not officer:
            return []
        sup = sorted(c for c in ce._supporters_of(conn, officer) if c != pid)
        # Bug 222804: no self-stake for the officer - he sits out his own
        # dismissal (council_division.subject_hands_down).
        out = []
        out.extend({"cid": c, "side": "against", "why": "gains by his keeping"}
                   for c in sup if c != officer)
        try:
            rivals = [r[0] for r in _rows(
                conn,
                "MATCH (r:Character)-[:IS_RIVAL]-(o:Character {id: $o}) "
                "WHERE coalesce(r.is_dead, false) = false "
                "RETURN DISTINCT r.id ORDER BY r.id",
                {"o": officer},
            )]
            for rc in rivals:
                if rc and rc not in (pid, officer) and all(x["cid"] != rc for x in out):
                    out.append({"cid": rc, "side": "for", "why": "wants their rival put out"})
        except Exception:
            pass
        return out
    bare = str(fiscal_key or "").split(":", 1)[0]
    if bare in ("marshal_ask", "steward_ask"):
        office = bare.split("_", 1)[0]
        officer = cdiv._officer_cid(conn, fe, state, title_id, office, seated, pid=pid)
        if officer and officer != pid:
            rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": officer}) if conn is not None else []
            gender = rows[0][0] if rows and rows[0] else ""
            why = "her own ask" if str(gender or "").strip().lower() == "female" else "his own ask"
            return [{"cid": officer, "side": "for", "why": why}]
    return []


# ---------------------------------------------- the stakes as the LORD knows them
# crime-flow A1.1: stakes_raw reads truth (the deed's real doers, its
# beneficiaries, the officer's crime supporters) and stays the NPC councillors'
# private reader. Everything the PLAYER sees (Before You "Who stands where",
# the table's fact line) reads stakes_known instead, built only from what the
# lord could know: a tale and a true deed with the same telling read alike.
_UNKNOWN_DOER_VIAS = ("saw_unknown", "told_unknown", "pieced_unknown")


def _shown_doers(conn, pid, deed_id):
    """The deed's doers as the Deeds book shows them to the lord (deeds_api
    _party_shown): the actor unless his via hides the doer and he has not
    pressed it; a partner only on a via that names the doer. Read off the
    deed's own cast (deeds.cast_of: ALLEGED_IN for a tale, INVOLVED_IN for a
    true deed) - [] when the lord does not hold the deed."""
    from db import deeds
    if not deed_id or not pid:
        return []
    via = deeds.via_of(conn, pid, deed_id)
    if not via:
        return []
    unk = via in _UNKNOWN_DOER_VIAS
    hide = unk and not deeds.is_pressed_by(conn, pid, deed_id)
    out = []
    from db import plots
    # FR13 N4: a pledged deed's hidden ringleader is never shown
    for c, r in plots.exposed_cast(deeds.get(conn, deed_id), deeds.cast_of(conn, deed_id)):
        if (r == "actor" and not hide) or (r == "partner" and not unk):
            out.append(c)
    return [c for c in dict.fromkeys(out) if c and c != pid]


def _kin_known(conn, pid, cid, skip=()):
    """[(kin cid, is_spouse)] of `cid`'s living close kin and spouses whom the
    lord can name (_known_set), by id."""
    from db import dungeon
    spouses = set(dungeon._spouses(conn, cid))
    kin = (set(dungeon._kin_ids(conn, cid)) | spouses) - {cid, pid or ""} - set(skip)
    kin = [k for k in sorted(kin) if k and _alive(conn, k)]
    known = _known_set(conn, pid, kin)
    return [(k, k in spouses) for k in kin if k in known]


def _is_female(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid}) if conn is not None else []
    return bool(rows and str(rows[0][0] or "").strip().lower().startswith("f"))


def _deed_stakes_known(conn, pid, deed_id, flip=False):
    """_deed_stakes as the lord knows it: the wronged and the wronged's kin FOR
    pressing; the doer the Deeds book shows him (tale or true deed alike) and
    that doer's kin he can name AGAINST. Never the deed's beneficiaries."""
    from db import deeds, dungeon
    deed = deeds.get(conn, deed_id) if deed_id else None
    if not deed:
        return []
    doers = _shown_doers(conn, pid, deed_id)
    victim = deed.get("victim_id") or ""
    skip = set(doers) | {pid or ""}
    pro, con = [], []
    if victim and victim not in skip and _alive(conn, victim):
        pro.append({"cid": victim, "why": "the wronged"})
    if victim:      # FR2 [14]: only kin of the wronged he can name (as the doer's kin below)
        for k, _sp in _kin_known(conn, pid, victim, skip=skip):
            if any(p["cid"] == k for p in pro):
                continue
            pro.append({"cid": k, "why": "kin of the wronged"})
    taken = {p["cid"] for p in pro} | {pid or "", victim}
    for d in doers:
        if d not in taken and _alive(conn, d):
            con.append({"cid": d, "why": "the accused"})
            taken.add(d)
    for d in doers:
        for k, _sp in _kin_known(conn, pid, d, skip=taken):
            if k not in taken:
                con.append({"cid": k, "why": "kin of the accused"})
                taken.add(k)
    if flip:
        pro, con = con, pro
    return ([dict(p, side="for") for p in pro] + [dict(c, side="against") for c in con])


def _officer_stakes_known(conn, pid, kind, args, title_id, fiscal_key, seated):
    """_officer_stakes as the lord knows it. A dismissal: AGAINST = the
    officer's living spouse and close kin whom the lord can name, never
    council_engine._supporters_of (the takers of hidden crimes). Rivals are
    dropped: no record holds what the lord knows of a rivalry. A fiscal ask
    reads as before (the asking officer is FOR: the lord sees who asked)."""
    if kind != "dismiss_officer":
        return _officer_stakes(conn, pid, kind, args, title_id, fiscal_key, seated)
    from db import council_division as cdiv
    from db import finance_engine as fe
    state = fe._load_state(conn)
    officer = cdiv._officer_cid(conn, fe, state, title_id, args.get("office", "steward"),
                                seated, pid=pid)
    if not officer:
        return []
    her = _is_female(conn, officer)
    out = []
    for k, spouse in _kin_known(conn, pid, officer):
        if spouse:
            mate = "wife" if _is_female(conn, k) else "husband"
            why = ("her " if her else "his ") + mate
        else:
            why = "kin to her" if her else "kin to him"
        out.append({"cid": k, "side": "against", "why": why})
    return out


def stakes_known(conn, pid, kind, args=None, title_id="", fiscal_key="", seated=()):
    """stakes_raw's shape, for what the PLAYER sees: press/pardon a case and
    dismiss an officer read the lord's knowledge (above); every other kind
    reads stakes_raw (its stakes are the motion's own named parties)."""
    args = dict(args or {})
    try:
        if kind in ("press_case", "pardon_case"):
            did, _case = _deed_of_args(conn, args)
            out = _deed_stakes_known(conn, pid, did, flip=(kind == "pardon_case"))
        elif kind == "dismiss_officer":
            out = _officer_stakes_known(conn, pid, kind, args, title_id, fiscal_key, seated)
        elif kind == "hush_affair":
            # FR2 [14]: the pair themselves only - the raw IS_RIVAL read named rivals he never knew of
            out = [{"cid": c, "side": "for", "why": "shields their own secret"}
                   for c in dict.fromkeys(str(x) for x in (args.get("a_id"), args.get("b_id")) if x)]
        else:
            return stakes_raw(conn, pid, kind, args, title_id, fiscal_key, seated)
    except Exception as exc:
        print(f"[matters] stakes_known {kind} skipped: {exc}")
        out = []
    return [x for x in out if x["cid"] != pid] if pid else out


def stakes_raw(conn, pid, kind, args=None, title_id="", fiscal_key="", seated=()):
    """Every stake in a motion, unfiltered by what the lord knows:
    [{"cid", "side": "for"|"against", "why"}]. `for` = wants the motion carried.
      press_case / pardon_case : the wronged and their kin want it pressed (and
                                 not pardoned); the deed's living beneficiaries
                                 want the reverse (bound_stakes bounds what is
                                 SHOWN of it, never this list);
      dismiss_officer          : the beneficiaries of the officer's crime deeds
                                 (council_engine._supporters_of) are AGAINST;
      a fiscal officer's ask   : the asking officer is FOR."""
    args = dict(args or {})
    out = []
    try:
        if kind in ("press_case", "pardon_case"):
            did, _case = _deed_of_args(conn, args)
            out = _deed_stakes(conn, pid, did, flip=(kind == "pardon_case"))
        elif kind == "dismiss_officer" or fiscal_key:
            out = _officer_stakes(conn, pid, kind, args, title_id, fiscal_key, seated)
        elif kind == "reconcile_officers":
            a_id = str(args.get("a_id") or "")
            b_id = str(args.get("b_id") or "")
            for cid_f in (a_id, b_id):
                if cid_f and cid_f != pid:
                    out.append({"cid": cid_f, "side": "against",
                                "why": "bitterly resents being forced to make peace"})
        elif kind == "hush_affair":
            parties = [str(x) for x in (args.get("a_id"), args.get("b_id")) if x and x != pid]
            for cid_p in parties:
                out.append({"cid": cid_p, "side": "for", "why": "shields their own secret"})
            if parties:
                rivals = [r[0] for r in _rows(
                    conn,
                    "MATCH (r:Character)-[:IS_RIVAL]-(p:Character) "
                    "WHERE p.id IN $ps AND coalesce(r.is_dead, false) = false "
                    "RETURN DISTINCT r.id ORDER BY r.id",
                    {"ps": parties},
                )]
                for rc in rivals:
                    if rc and rc != pid and rc not in parties:
                        out.append({"cid": rc, "side": "against",
                                    "why": "wants their rival's scandal aired"})
        elif kind in ("hush_bastard", "legitimise_bastard", "deny_bastard"):
            cid_b = str(args.get("cid") or "")
            if cid_b and cid_b != pid:
                if kind == "legitimise_bastard":
                    out.append({"cid": cid_b, "side": "for", "why": "their own acknowledgement"})
                else:
                    out.append({"cid": cid_b, "side": "against", "why": "buries their claim of blood"})
            kin = []
            for q_k in (
                "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
                "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id ORDER BY k.id",
                "MATCH (par:Character)-[:IS_PARENT_OF]->(p:Character {id: $p}), "
                "(par)-[:IS_PARENT_OF]->(s:Character) "
                "WHERE s.id <> $p AND coalesce(s.is_dead, false) = false RETURN DISTINCT s.id ORDER BY s.id",
            ):
                for (kc,) in _rows(conn, q_k, {"p": pid}):
                    if kc and kc not in (pid, cid_b) and kc not in kin:
                        kin.append(kc)
            for kc in kin:
                if kind == "legitimise_bastard":
                    out.append({"cid": kc, "side": "against", "why": "dilutes the trueborn line"})
                else:
                    out.append({"cid": kc, "side": "for", "why": "protects the trueborn line"})
        elif kind == "levy_subsidy":
            from db import subsidy; out = subsidy.councillor_resistance(conn, pid, seated)
        elif kind == "ask_aid":
            from db import feudal_dues as _fd_st, lieges as _lg_st, purse as _ps_st
            if (top_a := _lg_st.top_title(conn, pid) if pid else ""):
                wages = _fd_st._household_and_council_wages(conn, pid, top_a, _fe()._load_state(conn))
                out = [{"cid": c_a, "side": "against", "why": "stands to pay out of their own purse for the customary aid"}
                       for c_a in (sorted({str(c) for c in (seated or ()) if c and c != pid}) or sorted(wages))
                       if c_a in wages and _ps_st.balance(conn, ("char", c_a)) > _fd_st.AID_WAGE_MONTHS * int(wages[c_a])]
    except Exception as exc:
        print(f"[matters] stakes_raw {kind} skipped: {exc}")
        out = []
    # the lord is never a stake in his own table's matter
    return [x for x in out if x["cid"] != pid] if pid else out


def bound_stakes(raw):
    """The display bound: at most STAKE_BOUND souls a side, in the reader's
    order. Applied by what SHOWS stakes (the docket card, the table's fact
    line), never to the raw list the council's division reads."""
    out, n = [], {}
    for st in raw or []:
        side = st.get("side")
        if n.get(side, 0) >= STAKE_BOUND:
            continue
        n[side] = n.get(side, 0) + 1
        out.append(st)
    return out


def council_stake_side(conn, pid, title_id, spec, voter, seated=()):
    """'for' / 'against' when `voter` has a stake in the motion `spec`, else
    None. A stake votes his side unless he holds the LORD at
    supports.LORD_LOYAL_SCORE (60) or over (the existing bar). The council
    division's one door to the stakes reader."""
    from db import supports, plot_strike
    # a feigning conspirator votes with his conspiracy, before the loyalty bar below
    plot_side = plot_strike.council_plot_vote_side(conn, pid, title_id, spec, voter, seated)
    if plot_side in ("for", "against"):
        return plot_side
    # C8: a councillor sworn to unseat the lord votes as a bloc, before the loyalty bar - he shields
    # his co-plotters from a pressed case and votes against the lord's other motions. Both the
    # in-person division and the absent sitting read this door; MOTION_KINDS is untouched.
    try:
        from db import plot_depose as _pd_cs, plots as _plots_cs
        _dplot, _bloc = _pd_cs.council_bloc_for_target(conn, pid, (voter,))
        # only once RIPE (as C2's council plots): a brewing conspirator still votes as himself and
        # gives nothing away
        if _dplot and voter in _bloc and _dplot.get("state") == "ripe":
            _k = (spec or {}).get("kind", "")
            if _k == "pardon_case":
                _did, _case = _deed_of_args(conn, (spec or {}).get("args") or {})
                _members = {m["cid"] for m in _plots_cs.members_of(conn, _dplot["id"])}
                if _case and (_case.get("accused_id") or "") in _members:
                    return "for"
            return "against"
    except Exception as exc:
        print(f"[matters] depose bloc check skipped: {exc}")
    raw = stakes_raw(conn, pid, spec.get("kind", ""), spec.get("args"), title_id,
                     spec.get("fiscal_key", ""), seated)
    mine = [s for s in raw if s["cid"] == voter]
    if not mine:
        return None
    if supports._opinion(conn, voter, pid) >= supports.LORD_LOYAL_SCORE:
        return None
    # a soul on both sides (rare) takes the first named: the wronged side leads
    return mine[0]["side"]


def _known_set(conn, pid, cids):
    """Of `cids`, the ones the lord could put a name to (HAS_MET, or KNOWS_NAME)."""
    cids = [c for c in dict.fromkeys(cids) if c]
    if not cids or not pid:
        return set()
    known = set()
    for (c,) in _rows(conn, "MATCH (p:Character {id: $p})-[:HAS_MET]->(c:Character) "
                            "WHERE c.id IN $ids RETURN c.id", {"p": pid, "ids": cids}):
        known.add(c)
    for (c,) in _rows(conn, "MATCH (p:Character {id: $p})-[:KNOWS_NAME]->(c:Character) "
                            "WHERE c.id IN $ids RETURN c.id", {"p": pid, "ids": cids}):
        known.add(c)
    return known


def _stake_subject(m):
    """(kind, args, fiscal_key) the stakes reader reads for a docket matter."""
    mo = m.get("motion") or {}
    ref = m.get("ref") or {}
    kind, args = mo.get("kind", ""), dict(mo.get("args") or {})
    if m["source"] == "justice" and m["kind"] in ("grievance", "hall_case"):
        kind = "press_case"
        args = {"case_id": ref.get("case_id", ""), "deed_id": ref.get("deed_id", "")}
    return kind, args, ref.get("fiscal_key", "")


def _stakes_for(conn, matter):
    """Who stands where on this matter, as the LORD may know it: the named
    stakes [{cid, name, side, why}] of souls he has met or knows by name. The
    rest are COUNTED, never named - written to matter["unknown_stakes"] (the
    docket says "someone at court gains by it", and invents nothing)."""
    pid = player_id(conn)
    kind, args, fkey = _stake_subject(matter)
    raw = bound_stakes(stakes_known(conn, pid, kind, args, matter.get("title_id", ""), fkey))
    known = _known_set(conn, pid, [s["cid"] for s in raw])
    named, unknown = [], 0
    for s in raw:
        if s["cid"] in known:
            named.append({"cid": s["cid"], "name": _name_of(conn, s["cid"]),
                          "side": s["side"], "why": s["why"]})
        else:
            unknown += 1
    matter["unknown_stakes"] = unknown
    # THE ACCUSED AND HIS ACCUSER (user, 2026-10-19), on the docket card of a
    # PRESSED case only: a pardon's stakes run the other way (stakes_raw flips
    # them), and the council division's reader above is left as it was. Both
    # obey the card's own law - a soul the lord does not know is counted, not
    # named - and a stranger not yet found is not named at all.
    if kind == "press_case":
        from db import justice_engine as je
        did, case = _deed_of_args(conn, args)
        if case is None or case.get("state") not in ("grievance", "accused", "bound_over"):
            return named
        if je.face_pending(case):
            return named
        # the doer the Deeds book shows him, never deeds.involved (crime-flow A1.1)
        doers = _shown_doers(conn, pid, did)
        if case.get("accused_id") and case["accused_id"] not in doers:
            doers.append(case["accused_id"])
        extra = [(d, "against", "the accused") for d in dict.fromkeys(doers)]
        if case.get("accuser_id"):
            extra.append((case["accuser_id"], "for", "brought the charge"))
        raw_ids = {s["cid"] for s in raw}
        extra = [(c, side, why) for c, side, why in extra
                 if c and c != pid and c not in raw_ids and _alive(conn, c)
                 and not any(s["cid"] == c for s in named)]
        known_x = _known_set(conn, pid, [c for c, _s, _w in extra])
        for c, side, why in extra:
            if c in known_x:
                named.append({"cid": c, "name": _name_of(conn, c), "side": side, "why": why})
            else:
                matter["unknown_stakes"] = matter.get("unknown_stakes", 0) + 1
    return named


def _valid_motion(motion):
    from db import finance_sweep
    return bool(motion and (motion.get("kind") in finance_sweep.MOTION_KINDS or motion.get("kind") in STRATEGIC_MOTION_KINDS or motion.get("kind") in FEUDAL_MOTION_KINDS))


def _card_motions(m):
    """Every motion a docket card carries: ref['motions'] for a multi-motion
    card, else [m['motion']] for a single-motion card."""
    motions = (m.get("ref") or {}).get("motions")
    if motions:
        return [mo for mo in motions if isinstance(mo, dict) and mo.get("kind")]
    mo = m.get("motion")
    return [mo] if isinstance(mo, dict) and mo.get("kind") else []


def _match_card_motion(m, spec):
    """The motion dict in _card_motions(m) matching `spec` by motion identity,
    else None."""
    if not spec or not spec.get("kind"):
        return None
    for mo in _card_motions(m):
        if _same_motion(mo, spec):
            return {"kind": mo["kind"], "args": dict(mo.get("args") or {})}
    return None


# ------------------------------------------------------------------- adapters
# Each adapter is (conn, pid, ctx) -> [matter]. docket() wraps every call.

_FISCAL_COST = {
    "loan_missed": "A month past the quarter day the creditor presses his claim.",
    "loan_due": "Unpaid on the quarter day, the debt is counted missed.",
    "stalled_work": "Left unpaid three months running, the work is abandoned and all that was paid is lost.",
    "dearth": "Left hungry, the folk sicken and the county's peace frays.",
    "wreck": "Left thirty days on the shore, the folk scavenge the cargo into the county store.",
}


# The officer a fiscal matter is HIS to bring: the steward carries the chest's
# own troubles and his own ask, the marshal his. (skim_found is the steward's
# crime, so the CHANCELLOR brings the audit's finding; the county troubles are nobody's face.)
_FISCAL_OFFICER = {"loan_due": "steward", "loan_missed": "steward", "geld": "steward",
                   "arrears": "steward", "stalled_work": "steward",
                   "steward_ask": "steward", "marshal_ask": "marshal",
                   "skim_found": "chancellor"}   # the chancellor's audit finding


def _officer_cid_for(conn, pid, ctx, state, title_id, office):
    """The cid of the lord's steward / marshal, '' when the seat is empty: the
    finance snapshot's man first (what the elbow beat sends), else whoever of
    his table holds the role - finance_elbow._officer_cid's own query. Cached
    per docket pass."""
    cache = ctx.setdefault("_officer_cids", {})
    if office not in cache:
        cid = ((state.get(office) or {}).get(title_id) or {}).get("cid") or ""
        if not cid:
            from db import finance_elbow
            cid = finance_elbow._officer_cid(conn, pid, office)
        cache[office] = cid or ""
    return cache[office]


def _fiscal_about(conn, pid, ctx, state, title_id, bare):
    """[the officer's cid] for a matter that is the officer's to bring, else []."""
    if bare == "riot":
        # pressing, so it comes in person: the steward, else the marshal (db/bearer.py)
        for office in ("steward", "marshal"):
            cid = _officer_cid_for(conn, pid, ctx, state, title_id, office)
            if cid and cid != pid:
                return [cid]
        return []
    office = _FISCAL_OFFICER.get(bare)
    if not office:
        return []
    cid = _officer_cid_for(conn, pid, ctx, state, title_id, office)
    return [cid] if cid and cid != pid else []


def _adapt_finance(conn, pid, ctx):
    from db import finance_engine as fe
    from db import finance_matters as fmat
    from db import council_session as cs
    from db import finance_model as fm
    from db import econ as _econ
    title = ctx["title"]
    if not title:
        return []
    state = fe._load_state(conn)
    econ_st = _econ.load(conn)
    found = fmat.all_acute_matters(conn, state, title, cs.fiscal_blobs(conn, title["id"]),
                                   ctx["today"], include_claims=False, econ_st=econ_st)
    out = []
    loans = state.get("loans") or {}
    sched = state.get("loan_sched") or {}
    missed = state.get("loan_missed") or {}
    for entry in found:
        qkey, line, motion = entry[:3]
        motions = entry[3] if len(entry) > 3 else None
        bare = fmat._bare(qkey)
        rest = qkey.split(":", 1)[1] if ":" in qkey else ""
        due, raised, cost = 0, 0, _FISCAL_COST.get(bare, "")
        if bare == "geld":
            pend = (state.get("geld") or {}).get("pending") or {}
            raised = int(pend.get("day") or 0)
            if raised:
                due = raised + int(fm.GELD_AUTO_DAYS)
                cost = f"Unanswered, the reeve collects what he can on {_date_words(due)}."
        elif bare == "loan_missed":
            raised = int(missed.get(rest) or 0)
            from db import finance_loans
            if raised:
                due = raised + int(finance_loans.GRACE_D)
        elif bare == "loan_due":
            s = dict(loans.get(rest) or {})
            s.update(sched.get(rest) or {})
            due = int(s.get("day_due") or 0)
        valid_motions = [
            {"kind": m_["kind"], "args": dict(m_.get("args") or {})}
            for m_ in (motions or [])
            if _valid_motion(m_)
        ] if motions else []
        mot = (motion if _valid_motion(motion)
               else (valid_motions[0] if valid_motions else None))
        about = _fiscal_about(conn, pid, ctx, state, title["id"], bare)
        lede = _cap(line) + "."
        if due and bare in ("loan_due", "loan_missed"):
            lede += f" The quarter day is {_date_words(due)}."
        elif due and bare == "geld":
            lede += f" The reeve will collect what he can on {_date_words(due)}."
        ref = {"fiscal_key": bare, "qualified_key": qkey}
        if bare == "skim_found":
            # the deed this finding is the same event as: build() folds that
            # deed's own card into this one (_fold_skim_deed)
            _al = (state.get("audit_last") or {}).get(title["id"]) or {}
            ref["deed_id"] = str(_al.get("deed_id") or "")
            ref["deed_ids"] = [str(x) for x in (_al.get("deed_ids") or [])]
            ref["steward_id"] = str(_al.get("steward_id") or "")
        if valid_motions:
            ref["motions"] = valid_motions
        card = _matter(
            f"fiscal:{title['id']}:{qkey}", bare, "finance", line, about=about,
            title_id=title["id"], raised_day=raised, due_day=due, cost=cost,
            motion=mot, ref=ref,
            glyph="scales" if bare == "skim_found" else "coin", lede=lede,
            decree=(mot is not None, "" if mot else "It is the table's to talk over; "
                                                    "there is no word of yours to give."),
            table_why=None if mot else "It carries no motion the council can vote.")
        if valid_motions:
            from db import econ_edicts
            choices = []
            for m_ in valid_motions:
                c_ok, c_why = econ_edicts.choice_status(
                    conn, fe, pid, title["id"], m_,
                    econ_st=econ_st, day_ord=ctx["today"])
                choices.append({
                    "id": m_["kind"],
                    "kind": m_["kind"],
                    "args": dict(m_.get("args") or {}),
                    "label": econ_edicts.CHOICE_LABELS.get(m_["kind"], m_["kind"]),
                    "enabled": bool(c_ok),
                    "why_not": "" if c_ok else str(c_why or ""),
                })
            card["choices"] = choices
            card["_decree_choices"] = choices
            card["_table_choices"] = choices
        out.append(card)
    return out


def _audit_args(conn, pid):
    """The audit choice's args: the auditor named (the chancellor first, else the
    first of finance_sweep._auditors) - start_audit refuses an empty one."""
    try:
        from db import finance_sweep
        auds = finance_sweep._auditors(conn, pid)
        return {"auditor_cid": auds[0]["cid"]} if auds else {}
    except Exception as exc:
        print(f"[matters] auditor not named: {exc}")
        return {}


def _fold_skim_deed(matters, conn=None):
    """ONE EVENT, ONE CARD. The audit's skim finding (fiscal:<t>:skim_found) and the
    embezzlement deed it was recorded as (deed:<id>, 'What you know') are the same
    shortfall. When the finding's audit_last deed_id names a deed card in the pass,
    drop the deed card and carry its press motion onto the treasury card as a second
    choice, so the council can still press the charge. Runs in build(), where every
    adapter's cards are merged, so the docket and the council sitting both see it.
    CASES C5a (R2): the audit opened an inquiry on each found deed, and a case
    suppresses the plain deed card (_adapt_deeds' `cased`): so while the finding
    stands unheard, the inquiry's own card (case:<id>, same deed) is dropped, and
    when no deed card exists the press choice is built from audit_last's deed_id
    and steward_id (carried in the finding's ref)."""
    deed_cards = {m["id"]: m for m in matters if str(m.get("id", "")).startswith("deed:")}
    skims = [m for m in matters
             if (m.get("ref") or {}).get("fiscal_key") == "skim_found"]
    if not skims:
        return matters
    drop = set()
    inq = {}
    for m in matters:
        r_ = m.get("ref") or {}
        if m.get("kind") == "inquiry" and r_.get("deed_id"):
            inq[r_["deed_id"]] = m
    for m in skims:
        ref = m.get("ref") or {}
        did = ref.get("deed_id") or ""
        # crime-flow C3: ONE CARD PER CRIME, and it is the CASE's: when the audit's inquiry stands,
        # the finding folds onto the case card (its dismiss-the-steward choice rides there, and
        # settling the case marks the finding heard - _settle_bookkeeping), never the other way
        kase = next((inq[d_] for d_ in [did, *sorted(set(ref.get("deed_ids") or []))]
                     if d_ and d_ in inq), None)
        if kase is not None:
            _skim_onto_case(m, kase)
            drop.add(m["id"])
            continue
        dm = deed_cards.get(f"deed:{did}") if did else None
        mo = dm.get("motion") if dm else None
        if dm is None and did and ref.get("steward_id") and conn is not None:
            mo = _synth_press(conn, did, ref["steward_id"])
        if not (mo and mo.get("kind") == "press_case"):
            continue                # nothing to carry over: keep both cards
        choices = m.get("choices")
        if not isinstance(choices, list):
            # skim_found carries ONE motion (dismiss the steward) and no choice
            # list: build the list from that motion, the same shape the opening
            # adapter's steward_skim card uses, or the press choice is lost with
            # the dropped deed card (review 11-22).
            own = m.get("motion") or {}
            choices = []
            if own.get("kind"):
                own_args = dict(own.get("args") or {})
                own_choice = {
                    "id": own["kind"], "kind": own["kind"], "args": own_args,
                    "label": ("Dismiss the steward" if own["kind"] == "dismiss_officer"
                              else own["kind"]),
                    "enabled": True, "why_not": "", "armed": True}
                own_mo = {"kind": own["kind"], "args": own_args}
                if own["kind"] == "dismiss_officer":
                    # a council vote on the dismissal marks the finding heard
                    # (council_division reads spec.fiscal_key). The press choice
                    # carries none, so pressing alone leaves the card standing.
                    own_choice["fiscal_key"] = own_mo["fiscal_key"] = "skim_found"
                choices.append(own_choice)
                ref.setdefault("motions", [own_mo])
            m["choices"] = choices
            m["_decree_choices"] = choices
            m["_table_choices"] = choices
        if any(c.get("id") == "press_case" for c in choices):
            continue
        args = dict(mo.get("args") or {})
        ref.setdefault("motions", []).append(
            {"id": "press_case", "kind": "press_case", "args": args})
        choices.append({"id": "press_case", "kind": "press_case", "args": args,
                        "label": "Bring them to answer", "enabled": True,
                        "why_not": "", "armed": True})
        m["ref"] = ref
        if dm is not None:
            drop.add(dm["id"])
    return [m for m in matters if m["id"] not in drop] if drop else matters


def _brought_on_skims(conn, pid, matters):
    """crime-flow FR2 (scenario bug 2): a skim card - the audit's finding (fiscal:<t>:skim_found) or
    the opening's steward_skim card - is a brought crime like any other: while no case he knows of
    stands on its deed it carries C3's Open a case / Let it lie / Keep it quiet beside its own
    "Dismiss the steward". No crime card may lack "Open a case" while no case exists on it."""
    cards = [m for m in matters
             if m.get("kind") in ("skim_found", "opening_steward_skim")
             or (m.get("ref") or {}).get("fiscal_key") == "skim_found"]
    if not cards:
        return
    did_of = {}
    for m in cards:
        ref = m.get("ref") or {}
        did = str(ref.get("deed_id") or next(iter(sorted(ref.get("deed_ids") or [])), "") or "")
        if did:
            did_of[m["id"]] = did
    if not did_of:
        return
    cased = cased_known(conn, pid, list(did_of.values()))
    for m in cards:
        did = did_of.get(m["id"])
        if not did or did in cased or m.get("kind") == "inquiry":
            continue
        ref = m.setdefault("ref", {})
        ref["brought_deed"] = did
        have = {x[0] for x in m.get("_extra") or ()}
        m["_extra"] = list(m.get("_extra") or []) + [
            (vid, True, "", {"hint": BROUGHT_HINTS[vid]})
            for vid in ("open_case", "let_lie", "keep_quiet") if vid not in have]
        m["_brought"] = True


def _skim_onto_case(skim, card):
    """Carry a skim finding onto its inquiry's card: the dismiss-the-steward choice (with the
    finding's fiscal_key, so a council vote marks it heard), the opening's urgency, its souls."""
    own = skim.get("motion") or {}
    cref = card.setdefault("ref", {})
    cref["skim_fold"] = skim.get("title_id") or ""
    if own.get("kind") == "dismiss_officer":
        args = dict(own.get("args") or {})
        mo = {"id": "dismiss_officer", "kind": "dismiss_officer", "args": args, "fiscal_key": "skim_found"}
        motions = cref.setdefault("motions", [])
        # crime-flow E1: the case already offers putting that officer out (a soul in question holds
        # the seat): ONE choice - it takes the finding's key, so carrying it marks the finding heard
        office = str(args.get("office") or "steward").strip().lower()
        have = next((x for x in motions if x.get("kind") == "dismiss_officer"
                     and str((x.get("args") or {}).get("office") or "").lower() == office), None)
        if have is not None:
            have["fiscal_key"] = "skim_found"
            for ch in card.get("_decree_choices") or ():
                if ch.get("id") == have.get("id"):
                    ch["fiscal_key"] = "skim_found"
        elif not any(x.get("id") == "dismiss_officer" for x in motions):
            motions.append(mo)
            ch = card.get("_decree_choices")
            if isinstance(ch, list):
                ch.append({"id": "dismiss_officer", "kind": "dismiss_officer", "args": args,
                           "label": "Dismiss the steward", "enabled": True, "why_not": "",
                           "armed": True, "fiscal_key": "skim_found",
                           "course": "dismiss", "who": "the steward"})
    sref = skim.get("ref") or {}
    for k in ("opening_hook", "opening_kind", "opening_facts"):
        if k in sref:
            cref[k] = sref[k]
    if skim.get("band") == "week":
        card["band"] = "week"
    if skim.get("due_day") and not card.get("due_day"):
        card["due_day"] = skim["due_day"]
    card["about"] = list(dict.fromkeys([*(card.get("about") or []), *(skim.get("about") or [])]))


def _synth_press(conn, did, steward_id):
    """The press_case motion for a found skim whose own deed card the case
    suppressed: None when the deed is already pressed, absolved or punished, a case on it is
    already past its inquiry, any holder has pressed it, or the steward is dead."""
    try:
        import justice_api
        from db import deeds
        d = deeds.get(conn, did)
        if not d or d.get("pressed") or d.get("absolved") or d.get("punishment"):
            return None
        if any(r[0] not in ("inquiry", "lapsed") for r in _rows(
                conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d RETURN k.state ORDER BY k.id",
                {"d": did})):
            return None
        if _rows(conn, "MATCH (c:Character)-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                       "WHERE coalesce(r.pressed, false) = true RETURN c.id ORDER BY c.id", {"d": did}):
            return None
        st = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.is_dead, false)",
                   {"c": steward_id})
        if not st or st[0][0]:
            return None
        nm = deeds.viewer_namer(conn, player_id(conn))
        return {"kind": "press_case",
                "args": {"deed_id": did, "doer_id": steward_id,
                         "doer_name": nm(steward_id) or "the steward",
                         "matter": justice_api.matter_of(d.get("crime_key") or "")}}
    except Exception as exc:
        print(f"[matters] skim press not built: {exc}")
        return None


def _instrument_about(st, inst, pid):
    """The souls an instrument is: its sender, and the sender's resident envoy
    at the lord's court when one is posted here (diplomacy_state['envoys']:
    by == sender, to_cid == the lord, state posted) or the instrument's payload
    names one (envoy_cid). Bounded, never the lord."""
    sender = inst.get("from_cid") or ""
    about = [sender] if sender else []
    named = (inst.get("payload") or {}).get("envoy_cid") or ""
    if named:
        about.append(named)
    if sender:
        for eid in sorted((st.get("envoys") or {})):
            e = st["envoys"][eid]
            if (e.get("by") == sender and e.get("to_cid") == pid
                    and e.get("state") == "posted" and e.get("cid")):
                about.append(e["cid"])
    out = []
    for c in about:
        if c and c != pid and c not in out:
            out.append(c)
    return out[:3]


def _adapt_statecraft(conn, pid, ctx):
    from db import diplomacy, protection as _prot_reg
    out = []
    st = diplomacy.load_state(conn)
    for p in diplomacy.pending_for(conn, pid, known_only=True):
        iid = p["inst_id"]
        inst = st["instruments"].get(iid) or {}
        if (inst.get("payload") or {}).get("contract") or p.get("kind") == "rising_demand":
            continue        # contracts & risings have their own dedicated cards
        if p.get("kind") == "protection_offer" and _prot_reg.is_offer_stale(conn, inst):
            continue
        about = _instrument_about(st, inst, pid)
        due = 0
        if p["kind"] == "summons":
            s = diplomacy._summons_view(conn, known_only=True)
            due = int((s or {}).get("due_day") or 0)
        cost = ""
        if due:
            cost = f"The muster closes on {_date_words(due)}."
        choices = [{"id": a["id"], "label": a["label"], "enabled": True}
                   for a in p.get("answers") or []]
        frm = p.get("from_name") or ""
        who = "your liege" if p["kind"] == "summons" else frm
        out.append(_matter(
            f"inst:{iid}", p["kind"], "statecraft", p["line"], about=about,
            title_id=ctx["title_id"], raised_day=int(p.get("arrived_day") or 0),
            due_day=due, cost=cost,
            ref={"iid": iid, "from_name": frm,
                 "from_title_name": p.get("from_title_name") or ""},
            glyph="seal",
            source_label=(f"A letter from {who}" if who else "A letter"),
            lede=_cap(p["line"]),
            answer={"choices": choices},
            table_why="Not yet a council matter"))
        # an answer is tabled WITH its choice: the council advises on the lord's
        # answer, which he then carries out (answer_instrument)
        out[-1]["_table_choices"] = choices
    return out


def _case_of(conn, case_id):
    from db import justice_engine
    return justice_engine.case_of(conn, case_id)


def _hall_lede(conn, pid, case, row, nm):
    """A hall case's lede from the case's OWN facts: the charge (and against
    whom it was laid), who brought it, and when - never the matter's own line
    over again. A by-face case (the doer a stranger not yet found) says how
    many put-offs it has had and where it lapses (matters epic P6b; A2.7).
    Fixed narration; names are as the lord may use them (viewer_namer)."""
    if not case:
        return _cap(row["line"]) + "."
    from db import justice_engine as je
    import justice_api
    matter = justice_api.matter_of(case["crime"])
    who = _cap(nm(case["accused_id"]) or "someone")
    text = f"{who} stands charged with {matter}"
    victim = nm(case["victim_id"]) if case.get("victim_id") else ""
    if victim:
        text += f", against {victim}"
    text += "."
    day = int(row.get("day") or 0)
    when = f" on {_date_words(day)}" if day else ""
    accuser = case.get("accuser_id") or ""
    if accuser == pid:
        text += f" You pressed it{when}."
    elif accuser:
        text += f" {_cap(nm(accuser))} brought it{when}."
    else:
        text += f" It came before your court{when}."
    if je.face_pending(case):
        n = int((case.get("detail_obj") or {}).get("face_put_offs") or 0)
        text += (f" The stranger has not been found; it has been put off {n} "
                 f"time{'' if n == 1 else 's'}, and lapses after "
                 f"{je.FACE_PUT_OFF_MAX}.")
    return text


def _adapt_justice(conn, pid, ctx):
    import justice_api
    from db import justice_engine
    from db import justice_model as jm
    from db import diplomacy
    from db import deeds
    out, seen = [], set()
    today = ctx["today"]
    tid = ctx["title_id"]
    nm = deeds.viewer_namer(conn, pid)       # names as the lord may use them
    against_why = "This is a charge against you - the shire hears it."
    decree_why = "Justice is spoken in the hall, not decreed from the docket."

    # 1. the blood-price: owed by the lord, or to him and his kin
    for (cid_,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.crime = 'murder' AND "
                               "k.state IN ['grievance', 'accused', 'bound_over'] "
                               "RETURN k.id ORDER BY k.minted_minute, k.id"):
        case = justice_engine.case_of(conn, cid_)
        if not case:
            continue
        d = case.get("detail_obj") or {}
        if not d.get("due_day") or not d.get("wergild") or d.get("wergild_denied"):
            continue
        owes = case["accused_id"] == pid
        owed = (d.get("kin") or "") == pid
        if not (owes or owed):
            continue
        seen.add(case["id"])
        victim = diplomacy.label_of(conn, pid, case["victim_id"])
        other = diplomacy.label_of(conn, pid, case["accused_id"] if owed else d.get("kin"))
        due = int(d["due_day"])
        if owes:
            line = f"The blood-price for {victim}, which you owe to {other}"
            cost = "Unanswered, you stand before the shire."
        else:
            line = f"The blood-price for {victim}, which {other} owes you"
            cost = "If it is not paid, he stands before the shire."
        out.append(_matter(
            f"case:{case['id']}", "wergild", "justice", line,
            about=[c for c in (d.get("kin"), case["accused_id"]) if c and c != pid],
            title_id=tid, raised_day=int(case.get("minted_minute") or 0) // 1440,
            due_day=due, cost=cost, ref={"case_id": case["id"], "owes": owes},
            lede=f"{line}. It falls due on {_date_words(due)}.",
            decree=(False, decree_why), table_why="Not yet a council matter"))

    cases = justice_api._get_cases(docket_only=True)
    cases_by_id = cases.get("cases_by_id") or {}

    # 2. a charge against the lord himself: shown, never his to table or rule
    mine = [cases.get("mine")] if cases.get("mine") else []
    for r in mine + list(cases.get("against") or []):
        if not r or r["id"] in seen:
            continue
        seen.add(r["id"])
        case = cases_by_id.get(r["id"]) or justice_engine.case_of(conn, r["id"])
        due = 0
        if r.get("kind") == "grievance" or (case and case["state"] == "grievance"):
            due = int(r.get("day") or 0) + int(jm.GRIEVANCE_LAPSE_DAYS)
        out.append(_matter(
            f"case:{r['id']}", "charge_against_you", "justice", r["line"],
            about=[case["accused_id"]] if case and case["accused_id"] != pid else [],
            title_id=tid, raised_day=int(r.get("day") or 0), due_day=due,
            cost=(f"It lapses unheard on {_date_words(due)}." if due else ""),
            ref={"case_id": r["id"], "court": r.get("court") or ""},
            lede=_cap(r["line"]) + ".", block=against_why))

    # 3. the hall cases of his own court awaiting his hearing
    for group in ("heard", "read"):
        for r in cases.get(group) or []:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            case = cases_by_id.get(r["id"]) or justice_engine.case_of(conn, r["id"])
            if case and case["accused_id"] == pid:
                continue          # his own charge is the second group's
            det = (case or {}).get("detail_obj") or {}
            if det.get("chancellor_took"):
                # bf1104c W3: the chancellor has taken it (a crime touching none of the lord's
                # kin or council): his business, shown only on the Moot Roll - never a
                # Before You card, whether the sitting hears it or he reads it.
                continue
            if group == "heard" and not ((det.get("own_cause_told") and det.get("hear_next"))
                                         or det.get("judge_for_case")):
                # (WP-JUSTICE 11-29: one held from its own accused, or given to a stand-in, keeps its
                # card - its file's "Give this case to..." is a live act; its "hear" stays shut below)
                # bf1104-b (report 20261104-000809: 'apparently this already got judged at the
                # moot'): a case among the next sitting's HEARD (the most severe
                # MOOT_HEARD_PER_SITTING, justice_engine.moot_split - heard before the judge, not
                # read out) has no verb the lord can use: the card sat in Before You with every
                # verb disabled, its 'already among the matters the moot will hear' read as a
                # verdict, and it looked stale. It is on the Moot Roll and the moot takes it; it
                # leaves the docket. A READ case keeps its card ('Hear it at the moot' = hear it
                # first). (`seen` keeps the id, so no later group re-raises it.)
                continue
            elif group == "heard":
                hear = (False, "It is already among the matters the moot will hear.")
            elif det.get("hear_next"):
                hear = (False, "It is already marked to be heard first.")
            elif not case or case["state"] != "accused":
                hear = (False, "It is not yet before the moot.")
            else:
                hear = (True, "")
            out.append(_matter(
                f"case:{r['id']}", "hall_case", "justice", r["line"],
                about=[case["accused_id"]] if case else [], title_id=tid,
                raised_day=int(r.get("day") or 0),
                cost="The moot takes it on its sitting; if you do not sit, "
                     "your justice judges it.",
                ref={"case_id": r["id"], "group": group, "court": r.get("court") or ""},
                lede=_hall_lede(conn, pid, case, r, nm),
                extra_verbs=[("hear", hear[0], hear[1], {})],
                decree=(False, decree_why), table_why="Not yet a council matter"))

    # 4. a grievance nobody has pressed, on the ground he holds (not his own)
    places, counties = justice_api._player_counties(pid)
    spots = list(dict.fromkeys(list(places) + list(counties)))
    if spots:
        for (cid_,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.state = 'grievance' "
                                   "AND (k.fort_id IN $s OR k.county_id IN $s) "
                                   "AND k.accused_id <> $p AND k.accused_id <> '' "
                                   "RETURN DISTINCT k.id ORDER BY k.id",
                             {"s": spots, "p": pid}):
            if f"case:{cid_}" in {m["id"] for m in out}:
                continue
            case = justice_engine.case_of(conn, cid_)
            if not case:
                continue
            if not justice_engine.lord_told(conn, pid, case):
                continue          # nobody has told him yet (2026-10-19)
            row = justice_api._row(case)
            minted = int(case.get("minted_minute") or 0) // 1440
            due = minted + int(jm.GRIEVANCE_LAPSE_DAYS)
            deed_id = justice_engine._deed_id_of(conn, case)
            doer = diplomacy.label_of(conn, pid, case["accused_id"])
            matter_word = justice_api.matter_of(case["crime"])
            args = {"deed_id": deed_id, "case_id": case["id"],
                    "doer_id": case["accused_id"], "doer_name": doer,
                    "matter": matter_word}
            press_ok = bool(deed_id)
            choices = [
                {"id": "press", "label": "Bring him to answer", "enabled": press_ok,
                 "why_not": "" if press_ok else "There is no deed on record to press.",
                 "armed": True},
                {"id": "pardon", "label": "Pardon him", "enabled": True,
                 "why_not": "", "armed": True}]
            out.append(_matter(
                f"case:{case['id']}", "grievance", "justice", row["line"],
                about=list(dict.fromkeys(
                    c for c in (case["accused_id"], case.get("accuser_id"),
                                case.get("victim_id")) if c and c != pid)),
                title_id=tid, raised_day=minted,
                due_day=due, cost=f"It lapses unheard on {_date_words(due)}.",
                motion={"kind": "press_case", "args": args} if press_ok else None,
                ref={"case_id": case["id"], "court": case.get("court") or "",
                     "deed_id": deed_id, "doer_id": case["accused_id"],
                     "doer_name": doer, "matter": matter_word},
                lede=(f"{_cap(row['line'])}. It lapses unheard on "
                      f"{_date_words(due)}."),
                decree=(True, ""),
                table_why="There is no deed on record to put to the council."))
            out[-1]["_decree_choices"] = choices      # the decree verb only

    # 5. CASES C5a: an inquiry the lord knows of (nobody charged yet)
    try:
        out.extend(_inquiry_cards(conn, pid, ctx, nm, {m["id"] for m in out}))
    except Exception as exc:
        print(f"[matters] inquiry cards skipped: {exc}")
    return out


# the officer who fits a crime best looks first: the chancellor into money and
# paper, the marshal into blood, the spymaster into everything else
_INQUIRY_SEATS = ("spymaster", "chancellor", "marshal")
_INQUIRY_FIT = {"theft": ("chancellor", "spymaster", "marshal"),
                "embezzlement": ("chancellor", "spymaster", "marshal"),
                "murder": ("marshal", "spymaster", "chancellor"),
                "assault": ("marshal", "spymaster", "chancellor"),
                "poison": ("spymaster", "marshal", "chancellor")}
# crime-flow E1: the money crimes an audit of the chest may bear on (its deed names the treasury)
_MONEY_CRIMES = ("embezzlement", "theft")
# crime-flow E2: the motions that WORK a case (it stays open, its card stays in Before You)
CASE_WORK_KINDS = ("inquire", "audit", "search_suspect", "watch_suspect", "read_letters_suspect")


def _council_seats():
    from db import council_engine
    return council_engine.SEATS


def _case_suspects(conn, pid, case, namer, state):
    """crime-flow E1: the souls in question AS THE CASE FILE NAMES THEM - cases_api._suspects over
    the same `heard` (souls named in testimony on the case he HOLDS, and the speaker of a confess /
    an at) and `shown` (findings whose report reached him, or his own) that cases_api.case_file
    builds for an open inquiry: the lord's knowledge, never the deed's true cast. KEEP IN STEP with
    case_file. The living only; the ones he marked guilty, then suspect, first. -> [{cid, name, known}]."""
    import cases_api
    from db import case_board, deeds
    from db import officer_missions as om
    cid_ = case["id"]
    rows = deeds._rows(
        conn, "MATCH (p:Character {id: $p})-[:KNOWS_DEED]->(d:Deed) WHERE d.kind = 'testified' "
              "AND d.ref_id = $k RETURN d.id, d.facts ORDER BY d.minute, d.id", {"p": pid, "k": cid_})
    actors = {}
    if rows:
        for did, c in deeds._rows(
                conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) WHERE d.id IN $ids "
                      "AND r.role = 'actor' RETURN d.id, c.id ORDER BY d.id, c.id",
                {"ids": [r[0] for r in rows]}):
            actors.setdefault(did, c)
    heard = []
    for did, facts in rows:
        fs = [f for f in (facts or "").split(",") if f]
        heard += [v for f in fs for k, _s, v in (f.partition(":"),) if k in ("who", "doer")]
        if ("claim:confess" in fs or "claim:at" in fs) and actors.get(did):
            heard.append(actors[did])
    # a finding shows once ITS mission's report reached him (case_file's `delivered`)
    sort_ = {"search": "search", "watch": "watch", "read_letters": "letters"}
    fsort = {"item": "search", "box": "search", "letter": "search", "watch": "watch", "letters": "letters"}
    dlv, pend = [], []
    for m in om._missions(state):
        if (m.get("kind") not in ("inquire", "search", "watch", "read_letters")
                or m.get("case_id") != cid_ or m.get("owner_pid") != pid):
            continue
        key = (m.get("officer_cid"), sort_.get(m.get("kind"), "inquire"), int(m.get("started_day") or 0))
        if m.get("state") == "done" and cases_api._report_received(conn, m):
            dlv.append(key)
        elif m.get("state") in om.ACTIVE or m.get("state") == "done":
            pend.append(key)

    def delivered(f):
        o, k, d = f.get("by") or "", fsort.get(f.get("k"), "inquire"), int(f.get("d") or 0)
        return any(x[0] == o and x[1] == k and x[2] <= d for x in dlv) \
            and not any(x[0] == o and x[1] == k and x[2] <= d for x in pend)
    found = (case.get("detail_obj") or {}).get("found") or []
    shown = [f for f in found if isinstance(f, dict) and f.get("k") and f["k"] != "unmask"
             and (delivered(f) or f.get("by") == pid)]
    sus = cases_api._suspects(conn, pid, case, shown, namer, False, heard)
    marks = (case_board.board_of(conn, cid_) or {}).get("marks") or {}
    # a soul he marked guilty / suspect stays in question whatever the file lists now (WP-A A2's
    # rule: the marked, known by name, were the charge's souls before the file's list was)
    have = {s["cid"] for s in sus}
    extra = sorted(sc for sc, v in marks.items() if v in ("g", "s") and sc and sc != pid and sc not in have)
    if extra:
        namer.prefetch(extra)
        sus += [{"cid": sc, "name": namer(sc) or "someone", "known": True} for sc in extra if namer.knows(sc)]
    ids = [s["cid"] for s in sus]
    alive = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                       "AND coalesce(c.is_dead, false) = false RETURN c.id",
                                 {"ids": ids})} if ids else set()
    order = {"g": 0, "s": 1, "c": 3}
    sus = [s for s in sus if s["cid"] in alive]
    return sorted(sus, key=lambda s: order.get(marks.get(s["cid"]) or "", 2))     # stable: the file's order


def _case_audit(conn, pid, case, state, sus_ids, nm):
    """crime-flow E1: the audit choice's args on a money crime done on one of his own treasuries
    (cases_api.audit_title, as the case file's audit box reads it) - {auditor_cid,
    auditor_name, title_id (THAT chest), case_id} - the auditor the economy book would send
    (finance_sweep._auditors, the chancellor first), never a soul in question. None while an audit
    of that chest runs, or with no auditor."""
    from db import deeds, finance_sweep
    import cases_api
    d = deeds.get(conn, case.get("deed_id") or "") if case.get("deed_id") else None
    tid = cases_api.audit_title(conn, pid, d)   # FR11a N4: the case file's own rule, never ref_id
    if not tid:
        return None
    if (state.get("audit") or {}).get(tid):
        return None
    aud = next((a for a in finance_sweep._auditors(conn, pid) if a["cid"] not in sus_ids), None)
    if not aud:
        return None
    return {"auditor_cid": aud["cid"], "auditor_name": nm(aud["cid"]) or aud["name"],
            "title_id": tid, "case_id": case["id"]}


def _case_soul_orders(conn, pid, case_id, matter, sus, state, free, nm):
    """crime-flow E1: the table's search / watch / read-letters choices, one each per soul in
    question, carried by the officers the case page's orders send (a search: the marshal, else
    the spymaster, never the soul whose chamber it is; a watch and letters: the spymaster), free
    and not held; none where the order could not start (a chamber not in his keep to search, a
    watch / letters already afoot - one of each at a time). Grouped by course."""
    from db import officer_missions as om
    from db import search as _search, strongbox
    out = {"search": [], "watch": [], "letters": []}
    searchers = [c for c in (om.seat_holder(conn, pid, s) for s in om.SEARCH_SEATS) if c]
    spy = om.seat_holder(conn, pid, "spymaster")
    afoot = {m.get("kind") for m in om._missions(state) if m.get("kind") in om.SOUL_KINDS
             and m.get("state") in om.ACTIVE and m.get("owner_pid") == pid}
    ka_memo = {}        # FR7: the lord's forts and their residents read once, not once per soul (0.8 s on a Duke)
    for s in sus:
        tgt, tname = s["cid"], s["name"]
        off = next((c for c in searchers if c != tgt and free(c)), "")
        if off:
            room = strongbox.sleeping_room(conn, tgt)
            if room and _search.keep_authority(conn, pid, room, [tgt], memo=ka_memo):
                args = {"case_id": case_id, "target_cid": tgt, "target_name": tname,
                        "officer_cid": off, "officer_name": nm(off) or "your officer", "case_label": matter}
                out["search"].append({"id": f"search_{tgt}", "kind": "search_suspect", "args": args,
                                      "label": f"Search {tname}'s chamber", "enabled": True,
                                      "why_not": "", "armed": False, "course": "search", "who": tname})
        if not spy or tgt == spy or not free(spy):
            continue
        for kind, mk, course, label in (("watch_suspect", "watch", "watch", f"Have {tname} watched"),
                                        ("read_letters_suspect", "read_letters", "letters",
                                         f"Have {tname}'s letters read")):
            if mk in afoot:
                continue
            args = {"case_id": case_id, "watched_cid": tgt, "watched_name": tname,
                    "officer_cid": spy, "officer_name": nm(spy) or "your spymaster", "case_label": matter}
            out[course].append({"id": f"{mk}_{tgt}", "kind": kind, "args": args, "label": label,
                                "enabled": True, "why_not": "", "armed": False,
                                "course": course, "who": tname})
    return out["search"] + out["watch"] + out["letters"]


def settle_case_work(conn, spec, matter_id):
    """crime-flow E2: a motion that WORKS a case (CASE_WORK_KINDS) settled at the table on
    `case:<id>`: its agenda row goes, matched by the matter's id (the row may carry another of the
    card's motions, which settle_on_agenda's motion identity would miss, and the row would come back
    at the next sitting); the case itself stays open and its card in Before You - the inquiry goes
    on. Charge / close / dismiss settle as before. True when a row was removed.
    FR8a C9: ANY motion settled on `case:<id>` takes the row (not only CASE_WORK_KINDS): a carried
    dismiss_officer, or a charge / press / close turned down, leaves the inquiry open, and a row queued
    under another of the card's motions would otherwise stay on the agenda and come back unasked. The
    caller (main._settle_case_work) keeps the row of a carried motion that could not be done."""
    mid = str(matter_id or "")
    if not spec or not mid.startswith("case:"):
        return False
    _clear_case_recs(conn, mid, "lapsed")     # FR13 N11: settled by the table, the old advice goes
    return settle_on_agenda(conn, None, matter_id=mid)


def _clear_case_recs(conn, mid, status, title_id=""):
    """FR13 N11: resolve every pending council recommendation on `case:<id>` (the lord tabled,
    decreed or settled the case by another road: the advice no longer stands over the card)."""
    if not str(mid or "").startswith("case:"):
        return
    try:
        from db import council_recs as cr
        from db import word
        tid = title_id or (lord_title(conn, word.player_id(conn) or "") or {}).get("id", "")
        if not tid:
            return
        for rec in cr.pending(conn, tid, delivered_only=False):
            if rec.get("matter_id") == mid or rec.get("key") == mid:
                cr.resolve(conn, tid, rec["key"], status)
    except Exception as exc:
        print(f"[matters] case advice clear skipped: {exc}")


def _case_rec_done(conn, m, r, status):
    """FR13 N11: a case card tabled / decreed by the lord clears its pending council advice."""
    if (r or {}).get("ok") and str(m.get("id") or "").startswith("case:"):
        _clear_case_recs(conn, m["id"], status, m.get("title_id") or "")
    return r


def _inquiry_cards(conn, pid, ctx, nm, seen, only_case=None):
    """A card for each open inquiry the lord knows of (opened by him, or told
    to him: justice_engine.lord_told) on ground he holds. Facts are what the
    LORD holds - the crime's period word and the wronged - never the hidden
    doer. Choices: 'Have <officer> look into it' (motion inquire, one per
    seated officer, at most 3, none already at it) and 'Close: no fault
    found' (close_inquiry, armed: it buries the matter). While an inquire
    mission runs on the case the lede says so. `only_case` limits it to that one case (the case file)."""
    import justice_api
    from db import justice_engine as je
    from db import officer_missions as om
    places, counties = justice_api._player_counties(pid, conn)
    spots = set(places) | set(counties)
    state = om._fe()._load_state(conn)
    from db import dungeon, deeds
    # the case file's own namer (cases_api._suspects prefetches and asks knows)
    vnm = nm if (hasattr(nm, "prefetch") and hasattr(nm, "knows")) else deeds.viewer_namer(conn, pid)
    running = {}
    for mi in om._missions(state):
        if (mi.get("kind") == "inquire" and mi.get("state") in om.ACTIVE
                and mi.get("owner_pid") == pid and mi.get("case_id")):
            running.setdefault(mi["case_id"], []).append(mi.get("officer_cid") or "")
    out = []
    for case in je.open_inquiries(conn):
        cid_ = case["id"]
        if f"case:{cid_}" in seen or (only_case and cid_ != only_case):
            continue
        det = case.get("detail_obj") or {}
        mine = (det.get("inquiry") or {}).get("by") == pid
        if not mine and not (case.get("fort_id") in spots or case.get("county_id") in spots):
            continue
        # crime-flow A1.2: the covert gate the case list uses, NOT je.lord_told (its
        # deed-holding branch shows a culprit lord the inquiry into his own crime)
        import cases_api
        if not cases_api.inquiry_reached(pid, case):
            continue
        crime = case.get("crime") or ""
        matter = justice_api.matter_of(crime)
        victim = ("you" if case.get("victim_id") == pid
                  else nm(case["victim_id"]) if case.get("victim_id") else "")
        busy = [c for c in running.get(cid_, []) if c]
        lede = f"There is an inquiry into {matter}"
        # the VICTIM, worded so it can never read as a charge against him ("against you" did)
        lede += f", a wrong done to {victim}." if victim else "."
        brought = (det.get("inquiry") or {}).get("by") or case.get("accuser_id") or ""
        if brought and brought != pid:      # an inquiry someone else opened shows who brought it
            lede += f" Brought by {nm(brought) or 'someone'}."
        if busy:
            names = [nm(c) or "an officer" for c in busy]
            lede += f" {_cap(' and '.join(names))} {'is' if len(names) == 1 else 'are'} looking into it."
        elif not det.get("found"):
            lede += " No one is looking into it."
        if det.get("cold_since") and not busy:  # CASES C8: unworked for sixty days (never while a man is on it)
            import dialogue_dynamic_ext as _ddx
            lede += f" {_ddx.DYN_CASE_COLD}"
        motions, choices = [], []
        # crime-flow E1: the souls in question as the case FILE names them (the lord's knowledge),
        # the ones he marked guilty / suspect first; no officer in question is sent to look into it
        try:
            sus = _case_suspects(conn, pid, case, vnm, state)
        except Exception as exc:
            print(f"[matters] case suspects skipped: {exc}")
            sus = []
        sus_ids = {s["cid"] for s in sus}
        free = {}       # officer cid -> free for a matter (on duty, not held), read once per card

        def _free(c):
            if c not in free:
                free[c] = bool(c) and c != pid and om.on_duty(state, c, ctx["today"]) \
                    and not dungeon.edge_of(conn, c)
            return free[c]
        for seat in _INQUIRY_FIT.get(crime, _INQUIRY_SEATS):
            if len(motions) >= 3:
                break
            ocid = om.seat_holder(conn, pid, seat)
            # on duty (no matter afoot - om.active_of - not riding home), not held, not on
            # another matter, not himself in question
            if not ocid or ocid in busy or ocid in sus_ids or any(
                    mo["args"]["officer_cid"] == ocid for mo in motions) or not _free(ocid):
                continue
            oname = nm(ocid) or seat
            from db import cover_up as _cu_inq
            stance = _cu_inq.investigator_stance(conn, ocid, pid, cid_).get("stance") or ""
            mo = {"id": f"inquire_{seat}", "kind": "inquire",
                  "args": {"case_id": cid_, "officer_cid": ocid,
                           "case_label": matter, "officer_name": oname}}
            motions.append(mo)
            choices.append({"id": mo["id"], "kind": "inquire", "args": mo["args"],
                            "label": f"Have {oname} look into it", "enabled": True,
                            "why_not": "", "armed": False, "course": "inquire", "who": oname,
                            **({"stance": stance} if stance else {})})
        try:        # crime-flow E1: an audit of the chest a money crime was done on, while none runs
            au = _case_audit(conn, pid, case, state, sus_ids, nm)
        except Exception as exc:
            print(f"[matters] case audit skipped: {exc}")
            au = None
        if au:
            m_aud = {"id": "audit", "kind": "audit", "args": au}
            motions.append(m_aud)
            choices.append({"id": "audit", "kind": "audit", "args": au,
                            "label": f"Have {au['auditor_name']} audit the accounts", "enabled": True,
                            "why_not": "", "armed": False, "course": "audit", "who": au["auditor_name"]})
        try:        # he already holds the deed as proof (an audit): the press is never stranded
            # a tale's cast is its ALLEGED (cast_of), as justice_api.accusable_deeds reads it
            _d = deeds.get(conn, case.get("deed_id") or "") if case.get("deed_id") else None
            _cast = deeds.cast_of(conn, _d) if (_d and _d.get("rumour")) else \
                deeds.involved(conn, case.get("deed_id") or "")
            dids = sorted({c for c, r in _cast if r in deeds.DOER_ROLES})
            acc = [a for a in justice_api.accusable_deeds(conn, pid, dids)
                   if a["deed_id"] == case.get("deed_id") and a.get("pressable")] if dids else []
        except Exception as exc:
            print(f"[matters] inquiry press not built: {exc}")
            acc = []
        if acc:
            # crime-flow FR12: the press carries the case's id, so the tabled press is the CASE's
            # matter (matter_id_for -> case:<id>: the sitting shows this case and its courses) and,
            # carried, charges the doer on this case (finance_sweep.apply_decision) - never a second case
            m_press = {"id": "press_case", "kind": "press_case",
                       "args": {"case_id": cid_,
                                "deed_id": acc[0]["deed_id"], "doer_id": acc[0]["doer_id"],
                                "doer_name": acc[0]["doer"], "matter": acc[0]["matter"]}}
            motions.append(m_press)
            choices.append({"id": "press_case", "kind": "press_case", "args": m_press["args"],
                            "label": "Bring them to answer", "enabled": True,
                            "why_not": "", "armed": True, "course": "charge",
                            "who": acc[0]["doer"] or ""})
        # WP-A A2, widened by crime-flow E1: one charge_suspect choice per soul in question (the
        # case file's list, his marks first) - the one the press above already brings excepted
        pressed = acc[0]["doer_id"] if acc else ""
        for s in sus:
            sc, sname = s["cid"], s["name"]
            if sc == pressed:
                continue
            m_chg = {"id": f"charge_suspect_{sc}", "kind": "charge_suspect",
                     "args": {"case_id": cid_, "accused_cid": sc,
                              "accused_name": sname, "crime": crime,
                              "case_label": matter}}
            motions.append(m_chg)
            choices.append({"id": m_chg["id"], "kind": "charge_suspect",
                            "args": m_chg["args"], "label": f"Charge {sname}",
                            "enabled": True, "why_not": "", "armed": True,
                            "course": "charge", "who": sname})
        # crime-flow E1: a soul in question who holds a seat of his council may be put out of it
        # (C3's skim fold, generalised: _skim_onto_case gives the steward's its fiscal_key)
        seat_of = {}
        for seat in _council_seats():
            h = om.seat_holder(conn, pid, seat) if sus_ids else ""
            if h and h in sus_ids and h not in seat_of:
                seat_of[h] = seat
        for s in sus:
            seat = seat_of.get(s["cid"])
            if not seat:
                continue
            m_dis = {"id": f"dismiss_{seat}", "kind": "dismiss_officer",
                     "args": {"office": seat, "cid": s["cid"], "name": s["name"], "case_id": cid_}}
            motions.append(m_dis)
            choices.append({"id": m_dis["id"], "kind": "dismiss_officer", "args": m_dis["args"],
                            "label": f"Dismiss {s['name']} as {seat}", "enabled": True,
                            "why_not": "", "armed": True, "course": "dismiss",
                            "who": f"{s['name']}, your {seat}"})
        m_close = {"id": "close_inquiry", "kind": "close_inquiry",
                   "args": {"case_id": cid_, "disposition": "no_fault",
                            "case_label": matter}}
        motions.append(m_close)
        choices.append({"id": "close_inquiry", "kind": "close_inquiry",
                        "args": m_close["args"], "label": "Close: no fault found",
                        "enabled": True, "why_not": "", "armed": True, "course": "close"})
        # crime-flow E1: the orders on a soul in question (search / watch / letters) are the
        # TABLE's courses only (ref.council_choices, read by main._extract_matter_choices): from
        # Before You or the case page they are orders, which travel (matter_post.order_gate); at
        # the table the officers sit before him. The same starters the page's orders use.
        try:
            table_only = _case_soul_orders(conn, pid, cid_, matter, sus, state, _free, nm)
        except Exception as exc:
            print(f"[matters] case soul orders skipped: {exc}")
            table_only = []
        card = _matter(
            f"case:{cid_}", "inquiry", "justice", lede.rstrip("."),
            about=[c for c in (case.get("victim_id"),) if c and c != pid],
            title_id=ctx["title_id"],
            raised_day=int(case.get("minted_minute") or 0) // 1440,
            cost="Unanswered, the matter is never looked into.",
            motion={"kind": motions[0]["kind"], "args": dict(motions[0]["args"])},
            ref={"case_id": cid_, "deed_id": case.get("deed_id") or "",
                 "motions": motions, "council_choices": table_only},
            glyph="scales", source_label="An inquiry", lede=lede,
            decree=(True, ""), table_why="")
        dec_choices = list(choices)
        if crime in ("murder", "poison", "assault", "bite") and (det.get("inquiry") or {}).get("investigator") != pid:
            dec_choices.append({"id": "lead_inquiry", "kind": "lead_inquiry",
                                "args": {"case_id": cid_, "officer_cid": pid, "case_label": matter},
                                "label": "Lead the inquiry yourself", "enabled": True,
                                "why_not": "", "armed": False, "course": "inquire", "who": "yourself"})
        card["_decree_choices"] = dec_choices
        card["_table_choices"] = choices
        # crime-flow C3: unworked INQUIRY_COOL_DAYS (no man on it, nothing new found or touched)
        # it moves to "Set aside" - still there to open, never deleted
        last = max([int(case.get("minted_minute") or 0) // 1440, int(det.get("touched") or 0)]
                   + [int(f.get("d") or 0) for f in (det.get("found") or ()) if isinstance(f, dict)])
        if not busy and not only_case and int(ctx["today"]) - last >= INQUIRY_COOL_DAYS:
            card["band"] = "set_aside"
        out.append((last, card))
    out.sort(key=lambda t: (-t[0], t[1]["id"]))
    if not only_case and len(out) > DEED_MATTERS_BOUND:     # bounded like the deed cards
        print(f"[matters] inquiries: {len(out)} open inquiries known; showing the "
              f"newest {DEED_MATTERS_BOUND}")
        out = out[:DEED_MATTERS_BOUND]
    return [card for _last, card in out]


def _adapt_dungeon(conn, pid, ctx):
    from db import dungeon
    v = dungeon.view(conn, pid)
    ctx["_dungeon_view"] = v          # the sentenced adapter reads the same one
    if not v.get("ok", True):
        raise RuntimeError(v.get("reason") or "the gaoler's book is not to hand")
    out = []
    for p in v.get("prisoners") or []:
        if p.get("ransom"):
            continue          # a ransom is asked: his fate is decided, the answer awaited
        choices = [{"id": f["fate"], "label": f["label"], "enabled": bool(f["available"]),
                    "why_not": f.get("why_not") or "",
                    **({"options": f["options"]} if f.get("options") else {})}
                   for f in p.get("fates") or [] if f["fate"] not in ("cell", "house_arrest")]
        who = p.get("name") or "a prisoner"
        where_txt = "under house arrest" if p.get("place") == "house" else "in your cells"
        out.append(_matter(
            f"prisoner:{p['cid']}", "prisoner", "dungeon",
            f"{who}, held {where_txt}", about=[p["cid"]], title_id=ctx["title_id"],
            raised_day=int(p.get("since_day") or 0),
            motion={"kind": "prisoner_fate", "args": {"cid": p["cid"], "name": who}},
            ref={"cid": p["cid"], "days_held": int(p.get("days_held") or 0),
                 "worth_line": p.get("worth_line") or "", "fates": choices},
            lede=" ".join(x for x in (
                f"{who} has been held {where_txt} {int(p.get('days_held') or 0)} days.",
                str(p.get("worth_line") or "").strip()) if x),
            decree=(True, ""), answer=None))
        out[-1]["_needs"] = ["fate"]
        out[-1]["_choices"] = choices
    return out


def sentence_served(conn, cid):
    """How far a gaoled soul is into his term: {"served", "term", "until"} -
    served/term in days when the doom's own record can be found (the settled
    gaol case: detail.doom {days, minute}), else term 0 and `until` the date he
    is held to. None when he is not gaoled."""
    rows = _rows(conn, "MATCH (c:Character {id: $c}) "
                       "RETURN coalesce(c.gaoled_until_day, 0)", {"c": cid})
    until = int(rows[0][0] or 0) if rows else 0
    if until <= 0:
        return None
    out = {"served": 0, "term": 0, "until": _date_words(until), "until_day": until}
    from db import justice_engine as je
    for (kid,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.accused_id = $c "
                              "AND k.state = 'settled' "
                              "RETURN k.id ORDER BY k.minted_minute DESC, k.id", {"c": cid}):
        case = je.case_of(conn, kid)
        doom = ((case or {}).get("detail_obj") or {}).get("doom") or {}
        if doom.get("kind") == "gaol" and int(doom.get("days") or 0) > 0 \
                and int(doom.get("minute") or 0) // 1440 + int(doom["days"]) == until:
            term = int(doom["days"])
            out["term"] = term
            out["served"] = max(0, min(term, term - (until - _today(conn))))
            break
    return out


def _adapt_sentenced(conn, pid, ctx):
    """A soul serving a term in the lord's own gaol (Character.gaoled_until_day
    in the future, held in a keep of his): his to let out early. Prisoners of
    war are the dungeon adapter's, not this one's."""
    from db import dungeon
    from db.idle_engine import fort_of_room
    import justice_api
    today = ctx["today"]
    places, _counties = justice_api._player_counties(pid)
    spots = set(places)
    if not spots:
        return []
    dv = ctx.get("_dungeon_view") or dungeon.view(conn, pid)
    held = {p["cid"] for p in (dv.get("prisoners") or [])}
    out = []
    for cid, name, until in _rows(
            conn, "MATCH (c:Character) WHERE coalesce(c.gaoled_until_day, 0) > $d "
                  "AND NOT coalesce(c.is_dead, false) RETURN c.id, c.name, "
                  "c.gaoled_until_day ORDER BY c.gaoled_until_day, c.id", {"d": today}):
        if cid == pid or cid in held:
            continue
        room = _rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                           "RETURN l.id ORDER BY l.id", {"c": cid})
        fort = fort_of_room(conn, room[0][0]) if room else None
        if room and (room[0][0] in spots or fort in spots):
            who = name or "a prisoner"
            sv = sentence_served(conn, cid) or {}
            lede = f"{who} is held in your gaol until {_date_words(until)}."
            if sv.get("term"):
                lede += f" He has served {sv['served']} of {sv['term']} days."
            out.append(_matter(
                f"sentence:{cid}", "sentence", "justice", f"{who}, serving a term in your gaol",
                about=[cid], title_id=ctx["title_id"],
                cost=f"If you do nothing he walks free on {_date_words(until)}.",
                motion={"kind": "release_sentence", "args": {"cid": cid, "name": who}},
                ref={"cid": cid, "until_day": int(until)}, glyph="keys",
                source_label="The cells", lede=lede, decree="none",
                extra_verbs=[("release", True, "", {"armed": True})]))
    return out


def _adapt_military(conn, pid, ctx):
    from db import war_declare
    from db import war_engine as we
    from db import finance_matters as fmat
    # THE NARROWING (matters epic): only a claim cause the lord holds a CLAIM_ON
    # behind (cb_claim, cb_succession), unheard, is a MATTER; de jure,
    # demand-fealty and independence causes are opportunities, not business that
    # waits on him - they reach the docket only once he has tabled them.
    tabled = {x.get("matter_id") for items in ctx["agendas"].values() for x in items}
    has_claim = bool(_rows(conn, "MATCH (c:Character {id: $p})-[:CLAIM_ON]->"
                                 "(t:TitleNode) RETURN t.id ORDER BY t.id", {"p": pid}))
    if not has_claim and not any(str(t).startswith("cause:") for t in tabled):
        return []                  # no claim, nothing tabled: skip the war context
    lc = we.lawful_causes(conn)
    out = []
    for c in lc.get("causes") or []:
        if war_declare.is_heard(conn, c["cb"], c["def_top"]):
            continue
        mid = f"cause:{c['cb']}:{c['def_top']}"
        if mid not in tabled and not (c["cb"] in fmat.CLAIM_CBS and has_claim):
            continue
        indep = c["cb"] in ("cb_independence", "independence")
        row = _rows(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.name", {"t": c["def_top"]})
        name = we._strip((row[0][0] if row else c["def_top"]) or c["def_top"])
        motion = {"kind": "press_independence" if indep else "press_claim",
                  "args": {"cb": c["cb"], "def_top": c["def_top"], "def_name": name}}
        out.append(_matter(
            f"cause:{c['cb']}:{c['def_top']}", "independence" if indep else "claim",
            "military", c.get("line") or f"A cause against {name}",
            title_id=ctx["title_id"], motion=motion,
            ref={"cb": c["cb"], "def_top": c["def_top"], "def_name": name,
                 "counsel": c.get("counsel") or "", "risk": c.get("risk")},
            lede=" ".join(x for x in (
                _cap((c.get("line") or f"A cause against {name}").rstrip(".")) + ".",
                str(c.get("counsel") or "").strip()) if x),
            decree=(True, "")))
    return out


def _adapt_agenda(conn, pid, ctx):
    """Every agenda item no other adapter produced (a book-queued motion), plus
    the notes for source-backed items the source has let go."""
    from db import finance_matters as fmat
    from db import council_session as cs
    produced_ids = {m["id"] for m in ctx["matters"]}
    produced_keys = {motion_key(mo["kind"], mo.get("args"))
                     for m in ctx["matters"] for mo in _card_motions(m)}
    out = []
    for tid, items in ctx["agendas"].items():
        blobs = {}
        try:
            blobs = cs.fiscal_blobs(conn, tid)
        except Exception as exc:
            print(f"[matters] agenda blobs skipped: {exc}")
        for it in items:
            mid = it.get("matter_id") or ""
            mk = motion_key(it.get("kind", ""), it.get("args"))
            if mid in produced_ids or mk in produced_keys:
                continue
            owner = _owner_adapter(mid)
            if owner and owner in ctx["ok_adapters"]:
                # only an item the adapter COULD have produced is "gone": the
                # finance adapter scans ONE title, so a fiscal id of another
                # title was never its to produce - it stays a plain motion
                scanned = True
                if owner == "finance":
                    parts = mid.split(":")
                    scanned = bool(ctx["title_id"]) and len(parts) > 1                         and parts[1] == ctx["title_id"]
                if scanned:
                    ctx["gone"].append((tid, it))  # its source dropped it: settled elsewhere
                    continue
            motion = {"kind": it["kind"], "args": dict(it.get("args") or {})}
            line = strategic_proposal_line(motion) or fmat.proposal_line(motion, blobs)
            if not line or line == "the lord's proposal":
                summ = effect_summary(conn, motion)
                if summ:
                    line = summ[0].lower() + summ[1:] if len(summ) > 1 else summ.lower()
            out.append(_matter(
                mid, "motion", "agenda", line,
                title_id=tid, raised_day=int(it.get("tabled_day") or 0),
                motion=motion, ref={"matter_id": mid},
                glyph=GLYPH_OF_KIND.get(it["kind"], "coin"),
                lede=_cap(line) + ".",
                decree=(_valid_motion(motion), "")))
    return out


def _appeal_label(conn, pid, cid):
    from db import diplomacy
    return diplomacy.label_of(conn, pid, cid)


def _adapt_petitions(conn, pid, ctx):
    """Every open petition (plans/matters.md B6): a soul asking the lord for
    something. The store is matters_state["petitions"], read through
    petitions.open_petitions; a petition whose petitioner has died, or whose
    wrong is already before the court, or whose debt is paid, is simply not
    produced (the day pass prunes it). Its verbs are grant and refuse (armed:
    each is a word that cannot be taken back), the council's answer_petition
    through `table` with a choice, and defer; there is no decree (the lord's
    grant IS his word) and no officer to hand it to."""
    from db import petitions
    out = []
    # A lord riding abroad does not see his HOME's petitions: nobody carried them
    # to him (a petition minted while he is away posts no letter - petitions.
    # open_petition - so no bearer holds it either). Home again they appear; the
    # stand-in's settling is petitions.daily_step's and is not touched here.
    try:
        from db import regency
        if regency.lord_away(conn, pid) and not regency.under_regency(conn, pid):
            return out
    except Exception as exc:
        print(f"[matters] petitions away read skipped: {exc}")
    appeal_st = None           # the diplomacy state, read once for the appeals
    held_kinds = ()            # a child lord's regent decides the rest; the sale of land waits for him
    try:
        from db import regency_rule
        if regency_rule.rules(conn, pid):
            held_kinds = tuple(regency_rule.EXCLUDED_PETITION_KINDS)
    except Exception as exc:
        print(f"[matters] regent's petitions read skipped: {exc}")
    for p in petitions.open_petitions(conn):
        if p.get("kind") in held_kinds:
            continue                       # off the docket until his majority
        ok, _why = petitions.still_valid(conn, pid, p)
        if not ok:
            continue
        name = p.get("name") or "a petitioner"
        ask = p.get("ask") or "a favour"
        role = p.get("role") or petitions.HOUSEHOLD_WORD
        asked = int(p.get("asked_day") or 0)
        if p.get("kind") == "appeal":
            # deed reactions P3: hold firm / relent / bargain - the lord's own
            # word (no council motion), waiting as long as its contract waits.
            # P6: the leaf says where the appellant stands (they came before
            # him and said so - their stance is theirs to tell) and when the
            # match itself falls due.
            stance, why, cdue, sealed, bargains = "", "", 0, False, 0
            try:
                from db import contracts
                if appeal_st is None:
                    from db import diplomacy as _dp_a
                    appeal_st = _dp_a.load_state(conn)
                c_a = contracts.contract_of(
                    (appeal_st.get("instruments") or {}).get(p.get("contract")))
                r_a = contracts.party(c_a, p["cid"]) if c_a else None
                if r_a:
                    stance, why = r_a.get("stance") or "", r_a.get("why") or ""
                    bargains = int(r_a.get("appeal_seq") or 0)
                if c_a:
                    sealed = c_a.get("state") == contracts.SEALED
                    cdue = 0 if sealed else int(c_a.get("due_day") or 0)
            except Exception as exc:
                print(f"[matters] appeal {p['id']} stance unread: {exc}")
            out.append(_matter(
                p["id"], "appeal", "petition",
                f"{name}'s appeal against {p.get('matter') or 'the match'}",
                about=[p["cid"]], title_id=ctx["title_id"], raised_day=asked,
                due_day=cdue,
                cost="Unanswered, the match waits on it until its day passes.",
                ref={"petition_id": p["id"], "petition_kind": "appeal",
                     "cid": p["cid"], "name": name, "role": role, "ask": ask,
                     "contract": p.get("contract") or "",
                     "child": p.get("child") or "",
                     "child_name": (_appeal_label(conn, pid, p["child"])
                                    if p.get("child") else ""),
                     "target_cid": p.get("target_cid") or "",
                     "target_name": p.get("target_name") or "",
                     "stance": stance, "why": why, "sealed": sealed,
                     "appeal_seq": bargains},
                glyph="scroll", source_label="An appeal",
                lede=f"{name}, {role}, begs you {ask}.",
                decree="none", table_why="An appeal is yours alone to answer.",
                extra_verbs=[(v, True, "", {"armed": True})
                             for v in petitions.APPEAL_CHOICES]))
            continue
        due = asked + petitions.PETITION_LAPSE_DAYS
        spec = petitions.PETITION_KINDS.get(p.get("kind")) or {}
        # (the alms petition, the one grant that paid coin, is gone: bug inbox
        # 10-21 eve - so no grant waits on the chest any more)
        grant_ok, grant_why = True, ""
        choices = [{"id": "grant", "label": VERB_LABELS["grant"],
                    "enabled": grant_ok, "why_not": grant_why},
                   {"id": "refuse", "label": VERB_LABELS["refuse"],
                    "enabled": True, "why_not": ""}]
        m = _matter(
            p["id"], "petition", "petition", f"{name}'s petition: {ask}",
            about=[p["cid"]], title_id=ctx["title_id"], raised_day=asked,
            due_day=due,
            cost=(f"Unanswered, it lapses on {_date_words(due)}, "
                  f"and {name} thinks the less of you."),
            ref={"petition_id": p["id"], "petition_kind": p.get("kind") or "",
                 "cid": p["cid"], "name": name, "role": role, "ask": ask,
                 "deed_id": p.get("deed_id") or "",
                 "target_cid": p.get("target_cid") or ""},
            glyph="scroll", source_label="A petition",
            lede=f"{name}, {role}, comes to ask {ask}.",
            decree="none",
            extra_verbs=[("grant", grant_ok, grant_why, {"armed": True}),
                         ("refuse", True, "", {"armed": True})])
        m["_table_choices"] = choices      # the council advises on the lord's answer
        out.append(m)
    return out


# ------------------------------------------------- P6b: the last sources
# Sanctuary, a reported deed nobody has pressed, a feud aimed at the lord, the
# succession clause of a legitimised child. Each is a handful of bounded
# queries (it runs inside docket(), and the parley's cheap pass), never a loop
# over the world.

_HOW_KNOWN = {"saw": "saw", "told": "were told of", "heard": "heard of",
              "found": "found out", "evidence": "found out",
              "letter": "were told of", "moot": "heard of",
              "confessed": "heard of", "opening": "were told of"}


def _adapt_sanctuary(conn, pid, ctx):
    """A fugitive who has taken sanctuary in the lord's lands
    (Character.sanctuary_since_day > 0): the hue halts while he stays and on the
    fortieth day he abjures the realm. The lord's one word is a PARDON, and only
    while a case of his court (a grievance or an accused matter - what
    justice_engine.apply_doom takes) stands against him. A fugitive with nothing
    left against him (no case, no outlawry, no cry running - the very test
    crime_actions.sanctuary_pass clears the clock by) is not shown: his clock is
    about to end and a card for it would be a dead end."""
    import justice_api
    from db import crime_actions as ca
    from db import deeds
    from db import justice_engine as je
    from db.idle_engine import fort_of_room
    places, counties = justice_api._player_counties(pid)
    spots = set(places) | set(counties)
    if not spots:
        return []
    fugitives = _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.sanctuary_since_day, 0) > 0 "
              "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
              "RETURN c.id, c.sanctuary_since_day ORDER BY c.sanctuary_since_day, c.id",
        {"p": pid})
    if not fugitives:
        return []
    ids = [r[0] for r in fugitives]
    cases_of = {}
    for kid, acc, st in _rows(
            conn, "MATCH (k:CaseNode) WHERE k.accused_id IN $ids AND k.state IN "
                  "['grievance', 'accused', 'bound_over', 'tried'] "
                  "RETURN k.id, k.accused_id, k.state ORDER BY k.minted_minute, k.id",
            {"ids": ids}):
        cases_of.setdefault(acc, []).append((kid, st))
    nm = deeds.viewer_namer(conn, pid)
    out = []
    for cid, since in fugitives:
        if len(out) >= SANCTUARY_BOUND:
            print(f"[matters] sanctuary: more than {SANCTUARY_BOUND} fugitives in "
                  f"sanctuary; the rest are not shown")
            break
        node = ca._current_node(conn, cid)
        if not node:
            continue
        if not (node in spots or fort_of_room(conn, node) in spots
                or ca._county_up(conn, node) in spots):
            continue                       # not on the lord's ground
        # only the cases word has brought him (2026-10-19)
        mine = []
        for kid, st in cases_of.get(cid, []):
            _kc = je.case_of(conn, kid)
            if ((_kc or {}).get("detail_obj") or {}).get("chancellor_took"):
                continue                   # the chancellor's business (bf1104c W3)
            if je.lord_told(conn, pid, _kc):
                mine.append((kid, st))
        if not (mine or je.is_outlawed(conn, cid)
                or ca._cry_runs(conn, cid, ctx["today"])):
            continue                       # nothing stands against him: the clock ends
        pardonable = [kid for kid, st in mine if st in ("grievance", "accused")]
        who = nm(cid) or "someone"
        prow = _rows(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": node})
        place = (prow[0][0] if prow and prow[0][0] else "") or "the church"
        due = int(since) + int(ca.SANCTUARY_DAYS)
        motion, case_id, why = None, "", ""
        if pardonable:
            case_id = pardonable[0]
            case = je.case_of(conn, case_id) or {}
            motion = {"kind": "pardon_case",
                      "args": {"case_id": case_id, "name": who,
                               "matter": justice_api.matter_of(case.get("crime") or "")}}
        elif mine:
            why = "Their case is before the shire or the church; a pardon is not yours here."
        else:
            why = "No case of your court stands against them to pardon."
        choices = [{"id": "pardon", "label": "Grant a pardon", "enabled": bool(motion),
                    "why_not": why, "armed": True}]
        m = _matter(
            f"sanctuary:{cid}", "sanctuary", "justice",
            _cap(f"{who} in sanctuary at {place}"), about=[cid],
            title_id=ctx["title_id"], raised_day=int(since), due_day=due,
            cost="On the fortieth day they abjure the realm and go free of your court.",
            motion=motion,
            ref={"cid": cid, "since_day": int(since), "case_id": case_id, "place": place},
            glyph="scales", source_label="Your court",
            lede=_cap(f"{who} has taken sanctuary at {place}; the hue halts while they stay."),
            decree=(bool(motion), why),
            table_why=why or "There is no case to put to the council.")
        m["_decree_choices"] = choices
        out.append(m)
    return out


def cased_known(conn, pid, deed_ids):
    """crime-flow FR2 [4]: the deeds (of `deed_ids`) that carry a case the LORD may see - a raw CaseNode
    lookup would let a covert NPC inquiry (or a charge never told him) pull a crime off his lists, and
    so betray it. A case justice_api.case_view hides counts as no case; a grievance or lapsed one (not
    hidden, nothing to hide) still counts, as before. Shared by _adapt_deeds and main.askable_deeds."""
    import justice_api
    from db import justice_engine as je
    ids = sorted({d for d in deed_ids if d})
    if not ids:
        return set()
    out = set()
    for kid, did in _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN k.id, k.deed_id "
                                "ORDER BY k.id", {"d": ids}):
        if did in out:
            continue
        kase = je.case_of(conn, kid)
        if not kase:
            continue
        _view, hidden = justice_api.case_view(conn, pid, kase)
        if not hidden:
            out.add(did)
    return out


def _settled_shown(conn, pid, d):
    """FR11a N16: cases_api.settled_shown (a settlement by a case hidden from him is none to him);
    `d` is a known_by row, so its full deed is read for the flags."""
    import cases_api
    from db import deeds
    return cases_api.settled_shown(conn, pid, deeds.get(conn, d["id"]) or d)


def _adapt_deeds(conn, pid, ctx):
    """A deed the lord KNOWS (saw it, was told: justice_api.ACCUSE_VIAS) that he
    has not pressed and nobody has: the doer alive and not himself, no case of
    any kind on it, not answered for, within DEED_NEWS_DAYS. It never lapses
    (plan decision 4b - today's behaviour kept): it simply leaves the docket as
    old news, and the Accuse chip still presses it face to face.

    Past as Deeds D5 (R16): a PRIVATE ACT he WITNESSED (saw it, or pieced it
    together from a second sighting: deeds.ABETTABLE_KINDS) is a matter even
    with no crime key - a kiss, a brother and a sister, a private pleasure -
    and carries the witness's choices (look away, confront, tell, press, keep
    the secret, use it; press only where the law names a crime). It is
    ABOUT both doers and the wronged, so the chips offer in a talk with either
    lover or the spouse. See _witnessed_matters."""
    import justice_api
    from db import deeds
    today = ctx["today"]
    floor = (today - DEED_NEWS_DAYS) * 1440
    # FR2 [12]: belief gates nothing - a disbelieved brought crime keeps its card until he chooses
    known = deeds.known_by(conn, pid, limit=300, include_disbelieved=True)
    wit = _witnessed_matters(conn, pid, ctx, known, floor)
    witnessed_ids = {m["id"] for m in wit}
    # crime-flow C3: a brought crime he let lie (or kept quiet) left his docket for good
    handled = load_matters_state(conn).get("witnessed") or {}
    cand = [d for d in known
            if f"deed:{d['id']}" not in witnessed_ids and d["id"] not in handled
            and not _is_witnessable(d)
            and (d.get("via") in (*justice_api.ACCUSE_VIAS, "opening", *_UNKNOWN_DOER_VIAS)
                 or (d.get("via") == "did" and d.get("rumour"))) and d.get("crime_key")
            and not d.get("pressed")
            and not ((d.get("absolved") or d.get("punishment")) and _settled_shown(conn, pid, d))
            and int(d.get("minute") or 0) >= floor]
    if not cand:
        return wit
    ids = [d["id"] for d in cand]
    inv = deeds.cast_bulk(conn, ids)
    cased = cased_known(conn, pid, ids)
    picked = []
    for d in cand:
        if d["id"] in cased:
            continue                       # a case of any kind: the court's already
        if d.get("via") in _UNKNOWN_DOER_VIAS:
            # crime-flow H: no one is named to him - the card names no doer (never the true cast)
            picked.append((d, ""))
            continue
        actors = [c for c, r in inv.get(d["id"], []) if r == "actor"]
        doer = actors[0] if actors else ""
        if doer and doer != pid:
            picked.append((d, doer))
    if not picked:
        return wit
    _doers = sorted({doer for _d, doer in picked if doer})
    living = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": _doers})} if _doers else set()
    picked = [(d, doer) for d, doer in picked if not doer or doer in living]
    picked.sort(key=lambda t: (-int(t[0].get("minute") or 0), t[0]["id"]))
    if len(picked) > DEED_MATTERS_BOUND:
        print(f"[matters] deeds: {len(picked)} unpressed deeds known; showing the "
              f"newest {DEED_MATTERS_BOUND}")
        picked = picked[:DEED_MATTERS_BOUND]
    rctx = deeds.render_ctx(conn, [d for d, _doer in picked])
    nm = deeds.viewer_namer(conn, pid)
    try:        # "Open a case" needs only that the deed lies in his lands (cases_api.open_case's own rule)
        _pl, _co = justice_api._player_counties(pid, conn)
        spots = set(_pl) | set(_co)
    except Exception as exc:
        print(f"[matters] brought-crime lands read skipped: {exc}")
        spots = None
    out = []
    for d, doer in picked:
        matter_word = justice_api.matter_of(d["crime_key"])
        doer_name = nm(doer) or "someone"
        text = justice_api._clean_sentence(deeds.render_known(
            conn, pid, d, d.get("via") or "told", today * 1440, when=False,
            namer=nm, ctx=rctx)).strip().rstrip(".")
        line = _cap(text or f"{doer_name}: {matter_word}")
        how = _HOW_KNOWN.get(d.get("via") or "", "know of")
        unnamed = not doer
        motion = None if unnamed else {
            "kind": "press_case",
            "args": {"deed_id": d["id"], "doer_id": doer,
                     "doer_name": doer_name, "matter": matter_word}}
        about = [c for c in dict.fromkeys((doer, d.get("victim_id") or "")) if c and c != pid]
        # who brought it is part of what he knows (his own KNOWS_DEED source), never the doer
        # unless his knowing names him; FR6a (C7): the named-doer card carries the bearer too
        try:
            _src = _rows(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(x:Deed {id: $d}) "
                               "RETURN coalesce(r.source, '')", {"p": pid, "d": d["id"]})
            if _src and _src[0][0] and _src[0][0] != pid and _src[0][0] not in about:
                about.append(_src[0][0])
        except Exception as exc:
            print(f"[matters] brought-crime bearer read skipped: {exc}")
        m = _matter(
            f"deed:{d['id']}", "reported_deed", "justice", line, about=about,
            title_id=ctx["title_id"], raised_day=int(d.get("minute") or 0) // 1440,
            cost="Unpressed, it is never answered for.", motion=motion,
            ref={"deed_id": d["id"], "doer_id": doer, "doer_name": doer_name,
                 "matter": matter_word, "via": d.get("via") or ""},
            glyph="scales", source_label="What you know",
            lede=f"You {how} it. No one has brought it before your court.",
            decree=((False, "No one is named for it: open a case to find out who.") if unnamed
                    else (True, "")),
            table_why=("No one is named for it: open a case first." if unnamed else None))
        if not unnamed:
            m["_decree_choices"] = [{"id": "press", "label": "Bring them to answer",
                                     "enabled": True, "why_not": "", "armed": True}]
        # crime-flow C3: brought is not yet a case - Open a case / Let it lie / Keep it quiet
        ours = spots is None or d.get("fort_id") in spots or d.get("county_id") in spots
        m["_extra"] = [
            ("open_case", ours, "It lies outside your lands.", {"hint": BROUGHT_HINTS["open_case"]}),
            ("let_lie", True, "", {"hint": BROUGHT_HINTS["let_lie"]}),
            ("keep_quiet", True, "", {"hint": BROUGHT_HINTS["keep_quiet"]})]
        m["_brought"] = True
        m["lede"] = f"You {how} it. It is not yet a case."
        out.append(m)
    return wit + out


# ------------------------------------------------ the witness's matter (D5, R16)
# The lord SAW a brother with a sister, or pieced an affair together. What he
# does about it is his: six words, each a thing the NPC witness may do too
# (deed_witness) - and the lord has two more, the confrontation and the use.
WITNESS_CHOICES = (
    ("look_away", "Look away"),
    ("confront", "Confront them"),
    ("tell", "Tell the wronged"),
    ("press", "Bring them to answer"),
    ("keep_secret", "Keep their secret"),
    ("use_it", "Keep it to use against them"),
)
WITNESS_VIAS = ("saw", "pieced")


def _is_witnessable(d):
    """A deed the lord holds as a WITNESS (saw it, pieced it together) of a
    private act that shames - the kind of deed his witness choices answer."""
    from db import deeds
    return (d.get("via") in WITNESS_VIAS
            and (d.get("kind") or "") in deeds.ABETTABLE_KINDS
            and deeds.is_shameful(d))


def _witnessed_matters(conn, pid, ctx, known, floor):
    """The cards for deeds the lord witnessed (_is_witnessable): live, not
    pressed, no case, not already dealt with. An act whose affair he holds
    whole (pieced) yields to the affair."""
    from db import deed_witness, deeds
    import justice_api
    cand = [d for d in known if _is_witnessable(d)
            and not d.get("pressed") and not d.get("absolved")
            and not d.get("punishment")
            and max(int(d.get("minute") or 0), int(d.get("learned") or 0)) >= floor]
    if not cand:
        return []
    handled = load_matters_state(conn).get("witnessed") or {}
    held = {d["id"] for d in known}
    cand = [d for d in cand if d["id"] not in handled
            and not (d.get("part_of") and d["part_of"] in held)]
    if not cand:
        return []
    # ONE card per affair: when the parent, or any occurrence of it, is
    # already dealt with (handled) or cased, the whole family is done - keeping
    # an act's secret once must not bring the pieced affair back next week.
    fams = {d.get("part_of") or d["id"] for d in cand}
    done_fams = set()
    try:
        if handled:
            for did_, par_ in _rows(
                    conn, "MATCH (d:Deed) WHERE d.id IN $h "
                          "RETURN d.id, d.part_of", {"h": list(handled)}):
                done_fams.add(par_ or did_)
        for did_, par_ in _rows(
                conn, "MATCH (k:CaseNode), (d:Deed) WHERE d.id = k.deed_id "
                      "AND (d.id IN $f OR d.part_of IN $f) "
                      "RETURN DISTINCT d.id, d.part_of", {"f": sorted(fams)}):
            done_fams.add(par_ or did_)
    except Exception as exc:
        print(f"[matters] affair family check skipped: {exc}")
    cand = [d for d in cand
            if (d.get("part_of") or d["id"]) not in done_fams]
    if not cand:
        return []
    ids = [d["id"] for d in cand]
    inv = deeds.involved_bulk(conn, ids)
    cased = {r[0] for r in _rows(
        conn, "MATCH (k:CaseNode) WHERE k.deed_id IN $d RETURN DISTINCT k.deed_id",
        {"d": ids})}
    rctx = deeds.render_ctx(conn, cand)
    nm = deeds.viewer_namer(conn, pid)
    today = ctx["today"]
    out = []
    for d in sorted(cand, key=lambda x: (-int(x.get("minute") or 0), x["id"])):
        if d["id"] in cased:
            continue
        doers = [c for c, r in inv.get(d["id"], []) if r in ("actor", "partner")]
        if not doers or pid in doers:
            continue
        living = [c for c in doers if _alive(conn, c)]
        if not living:
            continue
        wronged = [c for c in deed_witness.wronged_of(conn, d, doers) if c != pid]
        about = [c for c in dict.fromkeys(list(living) + wronged) if c and c != pid]
        text = justice_api._clean_sentence(deeds.render_known(
            conn, pid, d, d.get("via") or "saw", today * 1440, when=False,
            namer=nm, ctx=rctx)).strip().rstrip(".")
        line = _cap(text or "A private matter you witnessed")
        crime = d.get("crime_key") or ""
        matter_word = justice_api.matter_of(crime) if crime else ""
        how = "pieced it together" if d.get("via") == "pieced" else "saw it"
        motion = ({"kind": "press_case",
                   "args": {"deed_id": d["id"], "doer_id": living[0],
                            "doer_name": nm(living[0]) or "someone",
                            "matter": matter_word}} if crime else None)
        m = _matter(
            f"deed:{d['id']}", "witnessed_deed", "justice", line, about=about,
            title_id=ctx["title_id"],
            raised_day=int(max(d.get("minute") or 0, d.get("learned") or 0)) // 1440,
            cost="Unspoken, it stays between you and what you saw.", motion=motion,
            ref={"deed_id": d["id"], "doer_ids": list(living),
                 "wronged_ids": list(wronged), "via": d.get("via") or "",
                 "matter": matter_word, "kind": d.get("kind") or "",
                 "doer_id": living[0], "doer_name": nm(living[0]) or "someone"},
            glyph="scales", source_label="What you know",
            lede=f"You {how}. No one knows that you did, unless you say.",
            decree=(True, ""),
            table_why="Only a crime the law names can be put to the council.")
        m["_decree_choices"] = _witness_choices(conn, pid, d, living, wronged, crime)
        out.append(m)
    return out


def _witness_choices(conn, pid, deed, doers, wronged, crime):
    """The six choices of a witnessed deed, each {id, label, enabled, why_not}
    (press armed): press only where there is a crime to press."""
    from db import deeds as deeds_mod
    pressable = bool(crime)
    npc_doers = [c for c in doers if c != pid]
    pending = {
        "confront": (bool(npc_doers), "There is no one living to face."),
        "tell": (bool(wronged), "It wrongs no one you could tell."),
        "press": (pressable, "It is no crime the law can name here."),
        "keep_secret": ((deed.get("kind") or "") in deeds_mod.ABETTABLE_KINDS,
                        "There is no secret here to keep."),
    }
    out = []
    for cid_, label in WITNESS_CHOICES:
        ok, why = pending.get(cid_, (True, ""))
        c = {"id": cid_, "label": label, "enabled": bool(ok),
             "why_not": "" if ok else why, "armed": cid_ == "press"}
        out.append(c)
    return out


def _mark_witnessed(conn, deed_id, choice):
    """The lord has dealt with this witnessed deed: it leaves his docket."""
    ms = load_matters_state(conn)
    w = dict(ms.get("witnessed") or {})
    w.pop(deed_id, None)
    w[deed_id] = choice
    ms["witnessed"] = dict(list(w.items())[-WITNESSED_KEEP:])
    save_matters_state(conn, ms)
    bump_epoch()


def _act_witnessed(conn, pid, m, args, verb_obj=None):
    """The lord's choice about a deed he witnessed: look_away (it leaves his
    docket), confront (names the doer to face - the talk is the client's to
    open; the matter stands), tell (the wronged learn it 'told' from him),
    press (deeds.press, the Accuse door), keep_secret (he becomes an abettor:
    deeds.abet - the pair warm to him, and answer-with-them if it is pressed),
    use_it (a line in his journal; no MemoryNode of his own beyond it)."""
    from db import deed_witness, deeds
    ref = m["ref"]
    did = ref["deed_id"]
    choice = str(args.get("choice") or "")
    if not choice:
        return _fail("Choose what you do.", needs=["choice"])
    pick = next((c for c in (verb_obj or {}).get("choices") or []
                 if c["id"] == choice), None)
    if pick is None:
        return _fail("That is not a thing you may do about it.")
    if not pick.get("enabled", True):
        return _fail(pick.get("why_not") or "That cannot be done.")
    deed = deeds.get(conn, did)
    if not deed:
        return _fail("That matter is already settled.", settled=True)
    now = _now_abs_of(conn)
    doers = [c for c in ref.get("doer_ids") or [] if _alive(conn, c)]
    nm = deeds.viewer_namer(conn, pid)
    if choice == "look_away":
        _mark_witnessed(conn, did, choice)
        return {"ok": True, "reason": "",
                "lines": ["You look away. What you saw stays with you."],
                "choice": choice}
    if choice == "confront":
        want = str(args.get("cid") or "")
        who = want if want in doers else (doers[0] if doers else "")
        if not who:
            return _fail("There is no one living to face.")
        return {"ok": True, "reason": "", "choice": choice,
                "lines": [f"You mean to have it out with {nm(who) or 'them'}."],
                "confront": {"cid": who, "name": nm(who) or "someone",
                             "deed_id": did,
                             "reason": deed_witness.plain(conn, deed, doers)}}
    if choice == "tell":
        told = []
        for w in deed_witness.wronged_of(conn, deed):
            if w != pid and deeds.learn(conn, w, did, "told", now, queue=False):
                told.append(w)
        _mark_witnessed(conn, did, choice)
        names = ", ".join(nm(w) or "someone" for w in told)
        return {"ok": True, "reason": "", "choice": choice, "told": told,
                "lines": [f"You tell {names}." if names else
                          "They knew it already."]}
    if choice == "press":
        # the decree carries its witnesses as the council's motion does
        _pa = dict((m.get("motion") or {}).get("args") or {})
        _pa.setdefault("deed_id", did)
        if doers:
            _pa.setdefault("doer_id", doers[0])
        _eargs = dict(enrich_press_spec(conn, pid, {"kind": "press_case",
                                                    "args": _pa}).get("args") or {})
        case_id = deeds.press(conn, pid, did,
                              witnesses=_eargs.get("witnesses") or [])
        if not case_id:
            return _fail("There is nothing to press.")
        after_press(conn, pid, case_id, _eargs, {})
        _settle_bookkeeping(conn, m)
        return {"ok": True, "reason": "", "choice": choice, "case_id": case_id,
                "lines": [f"{ref.get('doer_name') or 'They'} will answer for it."]}
    if choice == "keep_secret":
        comp = deeds.abet(conn, pid, did, now)
        if not comp:
            return _fail("There is no secret here to keep.")
        _mark_witnessed(conn, did, choice)
        return {"ok": True, "reason": "", "choice": choice, "deed_id": comp,
                "lines": ["You give them your silence. They will not forget it - "
                          "nor you, if it comes out."]}
    if choice == "use_it":
        from db import death_narrative
        phrase = _witness_phrase(conn, pid, deed, nm, now)
        death_narrative._journal(
            conn, pid, f"I know this and mean to keep it by me: {phrase}. "
                       f"It may yet be of use.",
            about_id=doers[0] if doers else None, dedup_key=f"leverage_{did}")
        try:
            conn.execute("MATCH (x:MemoryNode {id: $i}) SET x.deed_id = $d",
                         {"i": f"mem_j_{pid}_leverage_{did}", "d": did})
        except Exception as exc:
            print(f"[matters] leverage memory not linked: {exc}")
        try:
            # the hold enters the Intrigue ledger (C7): the lord may squeeze, by word or by letter
            from db import blackmail
            blackmail.hold_leverage(conn, pid, did, doers, now, live=None)
        except Exception as exc:
            print(f"[matters] leverage not held: {exc}")
        _mark_witnessed(conn, did, choice)
        return {"ok": True, "reason": "", "choice": choice,
                "lines": ["You set it down in your journal, to keep."]}
    return _fail("That cannot be done with this matter.")


def _now_abs_of(conn):
    try:
        from db import drama_engine as de
        return int(de.now_abs(conn))
    except Exception:
        return 0


# ------------------------------------------- a pressed case's witnesses and court
# Bug inbox 10-30 ("is the deed attached to the motion, or is the motion just a
# string which won't actually get actioned?"; user yes, OPEN_ITEMS): a carried
# press_case IS the motion, and it carries the souls the lord's case rests on.
# They are found the way the LORD found the deed - back along the tellers' own
# KNOWS_DEED source/sources from him - never from the global list of who saw
# it (a secret eyewitness who told nobody is nobody's witness). The court is
# the one routing rule's (justice_engine.court_for); only the lord's moot has a
# sitting to name.

WITNESS_WALK_DEPTH = 4
UNNAMED_INFORMANT = "an unnamed informant"
# what each standing is worth to the court: an eyewitness and the proof in
# hand count whole (justice_engine.eyewitness_count), hearsay half (proof_of)
_STANDING_RANK = {"saw": 0, "evidence": 1, "was told": 2}
_COURT_WORDS = {"hall": "your moot", "shire": "the shire court",
                "church": "the church court"}


def standing_of_via(via):
    """A witness's standing from his OWN way of knowing: saw / evidence /
    'was told' (every other way - told, worldgen, letter, pieced, confessed)."""
    v = str(via or "")
    if v == "saw":
        return "saw"
    if v == "evidence":
        return "evidence"
    return "was told"


def _kd_edge(conn, cid, did):
    """(via, source, sources[], hops) of cid's KNOWS_DEED on did, or None."""
    from db import deeds
    if deeds.has_word_cols(conn):
        rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->"
                           "(d:Deed {id: $d}) RETURN coalesce(r.via, ''), "
                           "coalesce(r.source, ''), coalesce(r.sources, ''), "
                           "coalesce(r.hops, 0)", {"c": cid, "d": did})
        if not rows:
            return None
        via, src, srcs, hops = rows[0]
        ups = [x for x in [src] + str(srcs or "").split(",") if x]
        return via or "", list(dict.fromkeys(ups)), int(hops or 0)
    via = deeds.via_of(conn, cid, did)
    return (via, [], 0) if via else None


def _delivered_found(conn, pid, case):
    """The case's witness / origin findings whose report has REACHED the lord (his own finds at
    once) - the case file's per-mission delivery rule (cases_api, C6b). Fail-soft: []."""
    det = (case or {}).get("detail_obj") or {}
    found = [f for f in det.get("found") or () if isinstance(f, dict) and f.get("k") in ("witness", "witness_unknown", "origin")]
    if not found:
        return []
    try:
        import cases_api
        from db import officer_missions as om
        ms = [m for m in om._missions(om._fe()._load_state(conn)) if m.get("kind") == "inquire"
              and m.get("case_id") == case.get("id") and m.get("owner_pid") == pid]
        dlv, pend = [], []
        for m in ms:
            key = (m.get("officer_cid"), int(m.get("started_day") or 0))
            if m.get("state") == "done" and cases_api._report_received(conn, m):
                dlv.append(key)
            elif m.get("state") in om.ACTIVE or m.get("state") == "done":
                pend.append(key)
    except Exception as exc:
        print(f"[matters] delivered findings skipped: {exc}")
        return []

    def _ok(f):
        o, d = f.get("by") or "", int(f.get("d") or 0)
        if o == pid:
            return True
        return any(x[0] == o and x[1] <= d for x in dlv) and not any(x[0] == o and x[1] <= d for x in pend)
    return [f for f in found if _ok(f)]


def press_witnesses(conn, pid, did, accused_id="", case=None):
    """[{cid, standing, hops}] the lord's case on `did` rests on, closest to the
    deed first (saw, evidence, then 'was told' by fewest tellings). FR11c N8: ONLY
    souls the lord holds - his own KNOWS_DEED source(s) (deeds_api.spoke_of_it's
    reading) and an existing case's accuser, standing by the way each told it; a
    `saw` testimony recorded on the case he holds; a delivered witness / origin
    finding; detail.sworn. Never a walk up NPCs' private KNOWS_DEED chains (that
    named eyewitnesses he never found, and told a true deed from a tale). Never
    the lord, a doer of it, the accused, the dead, or his own seated spymaster
    unless the spymaster saw it himself."""
    if not pid or not did:
        return []
    from db import deeds, deed_witness
    # FR13 N2: the doers the lord is SHOWN, never the true cast (a tale and a true deed alike)
    actors = set(_shown_doers(conn, pid, did))
    if accused_id:
        actors.add(accused_id)
    try:
        from db import officer_missions as om
        spy = om.seat_holder(conn, pid, "spymaster") or ""
    except Exception:
        spy = ""
    found = {}                      # cid -> (via, hops, depth)
    me = _kd_edge(conn, pid, did)
    direct = list(me[1] if me else [])
    acc = (case or {}).get("accuser_id") or ""
    if acc and acc != pid:
        direct.append(acc)
    for cid in dict.fromkeys(direct):
        if not cid or cid == pid:
            continue
        edge = _kd_edge(conn, cid, did)
        if edge is None:
            continue                # he does not know it: no witness
        found[cid] = (edge[0], edge[2], 1)
    held = (case or {}).get("id") or ""
    if held:
        try:
            from db import case_board
            for _d, a, fs in case_board._testimony_rows(conn, pid, held):
                if a and a != pid and "claim:saw" in fs and a not in found:
                    found[a] = ("saw", 0, 1)
        except Exception as exc:
            print(f"[matters] case testimony for witnesses skipped: {exc}")
        for f in _delivered_found(conn, pid, case):
            w = ((f.get("r") or "") if f["k"] in ("witness", "witness_unknown")
                 else next(iter(f.get("c") or ()), ""))
            if w and w != pid and w not in found:
                found[w] = ("saw", 0, 1)
    out = []
    for cid, (via, hops, depth) in found.items():
        # FR13 N2: a soul whose own via is 'did' (a tale's maker or a true doer alike) stands as one
        # who SAW it - never skipped for it (the lord cannot tell the two apart)
        if cid in actors or not deed_witness.is_alive(conn, cid):
            continue
        if spy and cid == spy and via not in ("saw", "did"):
            continue
        out.append({"cid": cid, "standing": "saw" if via == "did" else standing_of_via(via),
                    "hops": int(hops), "_d": depth})
    out.sort(key=lambda w: (_STANDING_RANK[w["standing"]], w["hops"], -w["_d"],
                            w["cid"]))
    for w in out:
        w.pop("_d", None)
    # cases C5h: the moot hears the lord's sworn witnesses first and never a cracked one, so the
    # "summoned to speak" line names the souls it will really call
    det = (case or {}).get("detail_obj") or {}
    cracked = set(det.get("cracked") or ())
    sworn = [s_.get("cid") for s_ in det.get("sworn") or ()
             if isinstance(s_, dict) and s_.get("cid") and s_["cid"] not in cracked
             and s_["cid"] not in actors and s_["cid"] != pid and deed_witness.is_alive(conn, s_["cid"])]
    if cracked or sworn:
        have = {w["cid"]: w for w in out}
        head = [have.get(c) or {"cid": c, "standing": "saw", "hops": 0} for c in dict.fromkeys(sworn)]
        out = head + [w for w in out if w["cid"] not in cracked and w["cid"] not in sworn]
    return out


def _press_target(conn, args):
    """(deed, did, accused_id, case) behind a press_case's args."""
    from db import deeds
    from db import justice_engine as je
    a = dict(args or {})
    did = a.get("deed_id") or ""
    case = je.case_of(conn, a["case_id"]) if a.get("case_id") else None
    if not did and case:
        did = je._deed_id_of(conn, case)
    deed = deeds.get(conn, did) if did else None
    accused = a.get("doer_id") or (case or {}).get("accused_id") or ""
    if not accused and deed:
        accused = next((c for c, r in deeds.cast_of(conn, deed) if r == "actor"), "")
    if case is None and did:
        row = _rows(conn, "MATCH (k:CaseNode) WHERE k.deed_id = $d "
                          "RETURN k.id ORDER BY k.id", {"d": did})
        case = je.case_of(conn, row[0][0]) if row else None
    return deed, did, accused, case


def court_and_day(conn, pid, deed, accused, now_min=None):
    """(court, sitting_day) a pressed deed goes before: the one routing rule
    (justice_engine.court_for); the lord's moot names its next OPEN regular
    sitting (moot_session.next_open_sitting_day - never an extraordinary
    one). The shire names the quarter day that will HEAR it by its docket's
    own cutoff (shire_session.hearing_day: a sitting already open or risen is
    passed over). The church court is named WITHOUT a day (0): a Sunday's
    consistory takes only cases minted before eleven, so the text says 'the
    next Sunday' instead."""
    from db import justice_engine as je
    county = (deed or {}).get("county_id") or ""
    court = je.court_for(conn, accused, (deed or {}).get("crime_key") or None,
                         deed_id=(deed or {}).get("id") or "", county_id=county)
    now = int(now_min if now_min is not None else _now_abs_of(conn))
    day = 0
    try:
        if court == "hall":
            from db import moot_session as ms
            fort = ms.seat_fort_of_county(conn, county) if county else None
            day = ms.next_open_sitting_day(conn, fort, now) if fort else 0
        elif court == "shire":
            from db import shire_session as ss
            day = ss.hearing_day(conn, now, county)
    except Exception as exc:
        print(f"[matters] the sitting day was not read: {exc}")
    return court, int(day or 0)


def enrich_press_spec(conn, pid, spec, now_min=None):
    """A press_case spec with its derived execution keys filled from the graph
    as it stands NOW: args['witnesses'] ([{cid, standing, hops}]), args['court']
    and args['sitting_day']. Those keys never change the motion's identity
    (DERIVED_ARG_KEYS). Any other spec, or a press that cannot be read, comes
    back as given (a copy). Never raises."""
    if not spec or spec.get("kind") != "press_case":
        return dict(spec) if spec else spec
    out = dict(spec)
    args = dict(spec.get("args") or {})
    try:
        deed, did, accused, case = _press_target(conn, args)
        if did and deed:
            args["witnesses"] = press_witnesses(conn, pid, did, accused, case)
            court, day = court_and_day(conn, pid, deed, accused, now_min)
            args["court"] = court
            args["sitting_day"] = day
    except Exception as exc:
        print(f"[matters] the press was not enriched: {exc}")
    out["args"] = args
    return out


def _loc_name_of(conn, loc_id, fallback="the county"):
    if not loc_id or conn is None:
        return fallback
    try:
        rows = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name ORDER BY l.id LIMIT 1",
                     {"id": str(loc_id)})
        if rows and rows[0][0]:
            return str(rows[0][0])
    except Exception:
        pass
    return fallback


def _fmt_coin(pence):
    pence = max(0, int(pence or 0))
    try:
        from db import finance_model as fm
        return fm.fmt_lsd(pence)
    except Exception:
        pounds, rem = divmod(pence, 240)
        shillings, d = divmod(rem, 12)
        parts = []
        if pounds:
            parts.append(f"£{pounds}")
        if shillings:
            parts.append(f"{shillings}s")
        if d or not parts:
            parts.append(f"{d}d")
        return " ".join(parts)


_PRISONER_EFFECT_WORDS = {
    "release": "Release {who} from the cells without ransom",
    "ransom": "Hold {who} for ransom",
    "execute": "Put {who} to death",
    "sacrifice": "Give {who} to the gods in sacrifice",
    "concubine": "Take {who} as your concubine",
    "conversion": "Require {who} to take your faith",
    "torture": "Put {who} to the question in the cells",
    "price": "Offer {who} freedom at your price",
    "banish": "Banish {who} from your lands",
    "recruit": "Offer {who} a place in your service",
}


def _work_does_clause(conn, wkey, args):
    """'; <what it does>' for a works motion: the first of finance_works.work_benefits, its head only
    (bugs/triaged/20261120-120256-it-would-be-good-to-list-the-benefits-of), so the council strip says
    what the lord would be paying for. '' when nothing is known; never raises."""
    try:
        from db import finance_works as fw
        lines = fw.work_benefits(wkey, conn, args.get("county_id"), fw._get_econ_for_needs(conn),
                                 place_id=args.get("place_id"), site_id=args.get("site_id"))
        head = str(lines[0]).split(":")[0].strip() if lines else ""
        return f"; {head[0].lower()}{head[1:]}" if head and not head[0].isdigit() else (f"; {head}" if head else "")
    except Exception:
        return ""


def effect_summary(conn, spec):
    """Universal plain, truthful English summary of what carrying or decreeing
    `spec` ({kind, args}) will ACTUALLY do in the game world. Covers every
    motion in `finance_sweep.MOTION_KINDS`. Returns '' for None / advisory
    topics; never raises."""
    if not spec or not isinstance(spec, dict) or not spec.get("kind"):
        return ""
    kind = str(spec.get("kind") or "").strip()
    args = dict(spec.get("args") or {})
    try:
        if kind == "start_work":
            from db import finance_matters as fmat, finance_works as fw
            wkey = str(args.get("key") or "")
            wname = fmat._work_name(wkey)
            wtitle = wname[0].upper() + wname[1:] if wname else "Work"
            place = (str(args.get("place_name") or "")
                     or (_loc_name_of(conn, args.get("place_id"), "") if args.get("place_id") else "")
                     or _loc_name_of(conn, args.get("county_id"), "the county"))
            wspec = fw.WORKS.get(wkey) or {}
            weeks = int(wspec.get("weeks") or 0)
            paid_by = str(args.get("paid_by") or "lord")
            split = fw.cost_split(wkey, paid_by) if wkey in fw.WORKS else None
            bits = []
            if split is not None:
                lord_d, burg_d = int(split[0]), int(split[1])
                if paid_by == "burgesses":
                    bits.append(f"paid by the town ({_fmt_coin(burg_d)})")
                elif paid_by == "shared":
                    bits.append(f"costs {_fmt_coin(lord_d)} from your chest, {_fmt_coin(burg_d)} from the town")
                elif lord_d > 0:
                    bits.append(f"costs {_fmt_coin(lord_d)}")
            elif int(wspec.get("cost_d") or 0) > 0:
                bits.append(f"costs {_fmt_coin(int(wspec['cost_d']))}")
            if weeks > 0:
                bits.append(f"{weeks} {'week' if weeks == 1 else 'weeks'}")
            tail = f" ({', '.join(bits)})" if bits else ""
            return f"Begin the {wtitle} at {place}{tail}{_work_does_clause(conn, wkey, args)}"

        if kind == "abandon_work":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Abandon the current construction works at {county}"

        if kind == "build_walls":
            from db import finance_works as fw
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            wspec = fw.WORKS.get("walls") or {}
            bits = []
            if int(wspec.get("cost_d") or 0) > 0:
                bits.append(f"costs {_fmt_coin(int(wspec['cost_d']))}")
            if int(wspec.get("weeks") or 0) > 0:
                bits.append(f"{int(wspec['weeks'])} weeks")
            tail = f" ({', '.join(bits)})" if bits else ""
            return f"Begin raising fortification walls at {county}{tail}{_work_does_clause(conn, 'walls', args)}"

        if kind == "take_loan":
            cred = str(args.get("creditor_kind") or args.get("kind") or "a creditor").replace("_", " ")
            amt = int(args.get("principal_d") or 0)
            if amt > 0:
                return f"Borrow {_fmt_coin(amt)} from {cred}"
            return f"Take a loan from {cred}"

        if kind == "repay_loan":
            amt = int(args.get("pence") or 0)
            if amt > 0:
                return f"Pay {_fmt_coin(amt)} from the chest toward the standing loan"
            return "Repay the standing loan from the chest"

        if kind == "set_tax":
            rate = str(args.get("rate") or "customary")
            return f"Set the county render rate to {rate}"

        if kind == "set_policy":
            parts = []
            if args.get("table"):
                parts.append(f"household table to {args['table']}")
            if args.get("alms"):
                parts.append(f"alms to {args['alms']}")
            if args.get("repairs"):
                parts.append(f"repairs to {args['repairs']}")
            if args.get("focus"):
                parts.append(f"steward's focus to {args['focus']}")
            if parts:
                return "Set " + ", ".join(parts)
            return "Change the household's keeping policy"

        if kind == "raise_retinue":
            if "n" in args:
                n = int(args["n"])
                return f"Set the hall's sworn retinue to {n} {'man' if n == 1 else 'men'}"
            by = int(args.get("by", 1))
            return f"Hire {by} additional sworn {'man' if by == 1 else 'men'} into the hall's retinue"

        if kind == "set_drill":
            lvl = str(args.get("level") or "none")
            return f"Set the retinue's drill level to {lvl}"

        if kind == "patrol_road":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            n = max(1, int(args.get("patrol", 1)))
            return f"Assign {n} sworn {'man' if n == 1 else 'men'} to patrol the roads of {county}"

        if kind == "hunt_road":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            n = max(1, int(args.get("patrol", 1)))
            return f"Send {n} sworn {'man' if n == 1 else 'men'} to hunt bandits on the roads of {county}"

        if kind == "sponsor_train":
            good = str(args.get("good") or "goods").replace("_", " ")
            return f"Sponsor a merchant train carrying {good} at the chest's expense"

        if kind == "escort_train":
            men = max(1, int(args.get("men", 1)))
            return f"Assign {men} sworn {'man' if men == 1 else 'men'} to escort the merchant train"

        if kind == "tallage":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Levy an extraordinary tallage on {county} (brings coin at the cost of unrest)"

        if kind == "pay_geld":
            amt_s = ""
            if conn is not None:
                try:
                    from db import finance_engine as fe
                    pend = (fe._load_state(conn).get("geld") or {}).get("pending") or {}
                    if int(pend.get("amount") or 0) > 0:
                        amt_s = f" ({_fmt_coin(int(pend['amount']))})"
                except Exception:
                    pass
            return f"Pay the king's geld{amt_s} from the chest"

        if kind == "audit":
            aud = args.get("auditor_cid")
            if aud and conn is not None:
                nm = _name_of(conn, aud)
                if nm:
                    return f"Order {nm} to audit the county accounts"
            return "Order an audit of the county accounts"

        if kind == "dismiss_officer":
            office = str(args.get("office") or "steward").strip().lower()
            who = str(args.get("name") or "")
            if not who and conn is not None:
                try:
                    from db import officer_missions as om
                    pid = player_id(conn)
                    cid = om.seat_holder(conn, pid, office) if pid else ""
                    if cid:
                        who = _name_of(conn, cid) or ""
                except Exception:
                    pass
            if who:
                return f"Dismiss {who} as {office.capitalize()}"
            return f"Dismiss the {office.capitalize()} from the council"

        if kind == "ask_licence":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Petition your liege for a market charter licence at {county}"

        if kind == "press_claim":
            who = str(args.get("def_name") or "your rival")
            return f"Approve pressing your claim against {who} (authorises declaring war)"

        if kind == "press_independence":
            who = str(args.get("def_name") or "your liege")
            return f"Approve renouncing your oath to {who} (authorises a war of independence)"

        if kind == "prisoner_fate":
            who = (str(args.get("name") or "")
                   or (_name_of(conn, args.get("cid")) if (conn is not None and args.get("cid")) else "")
                   or "the prisoner")
            fate = str(args.get("fate") or "")
            tmpl = _PRISONER_EFFECT_WORDS.get(fate)
            if tmpl:
                return tmpl.format(who=who)
            return f"Pass judgement on {who} in the cells"

        if kind == "press_case":
            pid = player_id(conn) if conn is not None else None
            if conn is not None and pid:
                pe = press_effect(conn, pid, {"kind": "press_case", "args": args}, _include_summary=False)
                pl = press_effect_line(pe, done=False)
                if pl:
                    return pl.rstrip(".")
            who = str(args.get("doer_name") or "the accused")
            mat = str(args.get("matter") or "the charge")
            return f"Bring {who} before the court to answer for {mat}"

        if kind == "inquire":
            who = str(args.get("officer_name") or "an officer")
            what = str(args.get("case_label") or "the matter")
            return f"Send {who} to look into {what}"

        if kind == "close_inquiry":
            what = str(args.get("case_label") or "the matter")
            return (f"Close the inquiry into {what} with no fault found; "
                    "no one is charged")

        if kind == "search_suspect":     # crime-flow E1
            who = str(args.get("officer_name") or "your officer")
            whose = str(args.get("target_name") or "that soul")
            return (f"Send {who} to search {whose}'s chamber; what is found "
                    "goes into the case, reported the next day")

        if kind in ("watch_suspect", "read_letters_suspect"):
            from db import officer_missions as _om_ef
            who = str(args.get("officer_name") or "your spymaster")
            whom = str(args.get("watched_name") or "them")
            mk = "watch" if kind == "watch_suspect" else "read_letters"
            days = int(_om_ef.MISSION_KINDS[mk]["days"])
            if kind == "watch_suspect":
                return f"Have {who} watch {whom} for {days} days and report what is seen"
            return f"Have {who} copy {whom}'s letters to you for {days} days"

        if kind == "charge_suspect":
            who = str(args.get("accused_name") or "the suspect")
            what = str(args.get("case_label") or "the matter")
            return f"Charge {who} with {what} and bring them before the court"

        if kind == "pardon_case":
            who = str(args.get("name") or "the accused")
            mat = str(args.get("matter") or "the charge")
            return f"Pardon {who} of {mat} and close the case"

        if kind == "release_sentence":
            who = str(args.get("name") or "the prisoner")
            return f"Release {who} from gaol before their sentence ends"

        if kind == "answer_instrument":
            from db import finance_matters as fmat
            who = str(args.get("from_name") or "the sender")
            thing = fmat._INST_THING.get(args.get("kind"), "letter")
            choice = fmat._INST_CHOICE.get(args.get("choice"), "answer it")
            return f"Answer {who}'s {thing} ({choice})"

        if kind == "answer_petition":
            who = str(args.get("name") or "the petitioner")
            verb = "Refuse" if args.get("choice") == "refuse" else "Grant"
            ask = str(args.get("ask") or "the petition").strip()
            return f"{verb} {who}'s petition ({ask})"

        if kind == "settle_feud":
            who = str(args.get("name") or "the feuder")
            return f"Command an end to {who}'s quarrel with you"

        if kind == "succession_clause":
            who = str(args.get("name") or "the child")
            how = ("by age alongside trueborn kin" if args.get("clause") == "full"
                   else "behind every trueborn sibling")
            return f"Set {who} to stand in the succession {how}"

        if kind == "post_handoff":
            inc = str(args.get("incoming_name") or "the nominee")
            outg = str(args.get("outgoing_name") or "the current holder")
            post = str(args.get("post_words") or "the office")
            return f"Seat {inc} as {post} in place of {outg}"

        if kind == "econ_open_barn":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Open the castle barns to feed the folk of {county}"

        if kind == "econ_buy_grain":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Buy emergency grain from the chest for {county}"

        if kind == "econ_forbid_export":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Forbid exporting grain and food out of {county}"

        if kind == "econ_assize":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Set an assize fixing bread prices in {county}"

        if kind == "econ_remit":
            county = _loc_name_of(conn, args.get("county_id"), "the county")
            return f"Remit {county}'s render in kind to ease the dearth"

        if kind == "econ_claim_wreck":
            return "Claim the wrecked cog's cargo for the hall"

        if kind == "econ_return_wreck":
            return "Restore the wrecked cog's cargo to its merchants"

        if kind == "reconcile_officers":
            a_nm = str(args.get("a_name") or (_name_of(conn, args.get("a_id")) if conn is not None else "") or "the first officer")
            b_nm = str(args.get("b_name") or (_name_of(conn, args.get("b_id")) if conn is not None else "") or "the second officer")
            return f"Command {a_nm} and {b_nm} to reconcile and end their rivalry"

        if kind == "hush_bastard":
            who = str(args.get("name") or (_name_of(conn, args.get("cid")) if conn is not None else "") or "the claimant")
            pence = int(args.get("pence") or 0)
            if pence > 0:
                return f"Pay {_fmt_coin(pence)} to hush {who}'s claim of blood and keep it buried"
            return f"Command silence to hush {who}'s claim of blood"

        if kind == "legitimise_bastard":
            who = str(args.get("name") or (_name_of(conn, args.get("cid")) if conn is not None else "") or "the claimant")
            return f"Acknowledge and legitimise {who} as blood of the house"

        if kind == "deny_bastard":
            who = str(args.get("name") or (_name_of(conn, args.get("cid")) if conn is not None else "") or "the claimant")
            return f"Publicly deny {who}'s claim of blood and cast them out"

        if kind == "hush_affair":
            names = [
                str(args.get(nk) or (_name_of(conn, args.get(ik)) if (conn is not None and args.get(ik)) else ""))
                for nk, ik in (("a_name", "a_id"), ("b_name", "b_id"))
            ]
            names = [n for n in names if n]
            who = " and ".join(names) if names else "the hall scandal"
            return f"Command silence over {who} and close the scandal without charges"

        if kind == "buy_cargo":
            if args.get("refuse"):
                return "Turn the outland merchant captain away without buying the winter stores"
            units = int(float(args.get("units") or 16))
            good = str(args.get("good") or "grain_sack")
            unit_d = int(args.get("unit_d") or 0)
            if unit_d <= 0:
                try:
                    from db import cogs as _cogs
                    unit_d = max(1, int(_cogs._lifeline_unit_d(good)))
                except Exception:
                    unit_d = 20
            county = str(args.get("county_name") or _loc_name_of(conn, args.get("county_id"), "the county"))
            return f"Buy {units} sacks of winter grain for {county} (costs {_fmt_coin(units * unit_d)})"

        return f"Carry out {kind.replace('_', ' ')}"
    except Exception as exc:
        print(f"[matters] effect_summary {kind} skipped: {exc}")
        return ""


def press_effect(conn, pid, spec, _include_summary=True):
    """What carrying a motion will really do, for the lord's eye and the
    chair's (no omniscience: witnesses the lord could not name are
    UNNAMED_INFORMANT). {binding: False} for a free question (no spec);
    {binding: True, kind, summary} for any structured motion; a press_case adds
    {accused, court, court_words, day, date, witnesses: [{name, standing}]}."""
    if not spec or not spec.get("kind"):
        return {"binding": False}
    out = {"binding": True, "kind": spec["kind"]}
    if _include_summary:
        out["summary"] = effect_summary(conn, spec)
    if spec["kind"] != "press_case":
        return out
    args = dict(spec.get("args") or {})
    if "witnesses" not in args or "court" not in args:
        args = dict(enrich_press_spec(conn, pid, spec).get("args") or {})
    ws = list(args.get("witnesses") or [])
    known = _known_set(conn, pid, [w.get("cid") for w in ws])
    names = {}
    if known:
        for cid, nm in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids "
                                   "RETURN c.id, c.name", {"ids": sorted(known)}):
            names[cid] = nm or ""
    court = args.get("court") or ""
    day = int(args.get("sitting_day") or 0)
    # Only the lord's moot SUMMONS (moot_session._witnesses_of, its first
    # WITNESS_CAP of the case's witnesses); the shire and the church court
    # weigh the same souls' word as it stands on the record (proof_of).
    try:
        from db import moot_session as ms
        cap = int(ms.WITNESS_CAP)
    except Exception:
        cap = 6
    lord_saw = False
    try:
        _deed, did, _acc, _case = _press_target(conn, args)
        lord_saw = bool(did) and (_kd_edge(conn, pid, did) or ("",))[0] == "saw"
    except Exception:
        pass
    out.update({
        "accused": args.get("doer_name") or "the accused",
        "matter": args.get("matter") or "",
        "court": court, "court_words": _COURT_WORDS.get(court, "the court"),
        "day": day, "date": _date_words(day) if day else "",
        "quarter": _quarter_of(day) if court == "shire" else "",
        "lord_saw": lord_saw,
        "witnesses": [{"name": (names.get(w.get("cid")) or UNNAMED_INFORMANT),
                       "standing": w.get("standing") or "was told",
                       "summoned": court == "hall" and i < cap}
                      for i, w in enumerate(ws)]})
    return out


def after_press(conn, pid, case_id, eargs, res):
    """A press_case was DONE (finance_sweep.apply_decision): the case's own
    court decides (deeds.press routed it); the lord's moot's next open sitting
    is seeded (idempotent - the calendar would mint it anyway) and the result
    gains {court, sitting_day, date, witnesses, effect_line} - the fixed record
    of what was done, which the council's minutes keep. Never raises."""
    try:
        from db import justice_engine as je
        kase = je.case_of(conn, case_id) or {}
        court = kase.get("court") or eargs.get("court") or ""
        day = int(eargs.get("sitting_day") or 0)
        if court != eargs.get("court"):
            deed = _press_target(conn, eargs)[0]
            court, day = court_and_day(conn, pid, deed, kase.get("accused_id") or "")
        if court == "hall" and day:
            from db import moot_session as ms
            fort = ms.seat_fort_of_county(conn, kase.get("county_id") or "")
            if fort:
                ms.seed_day(conn, fort, day)
        spec = {"kind": "press_case",
                "args": dict(eargs, court=court, sitting_day=day)}
        eff = press_effect(conn, pid, spec)
        res.update({"court": court, "sitting_day": day,
                    "date": _date_words(day) if day else "",
                    "quarter": _quarter_of(day) if court == "shire" else "",
                    "witnesses": list(eargs.get("witnesses") or []),
                    "effect_line": press_effect_line(eff, done=True)})
    except Exception as exc:
        print(f"[matters] the press's sitting was not recorded: {exc}")
    return res


def _quarter_of(day):
    try:
        from db import shire_session as ss
        return ss.quarter_name(day) if day else ""
    except Exception:
        return ""


def _standing_words(standing):
    return {"saw": "who saw it", "evidence": "who holds the proof"}.get(
        standing, "who was told of it")


def press_effect_line(eff, done=False):
    """One fixed fact sentence of what a carried press_case does ('' for any
    other effect): the court and when, and who is summoned with their standing.
    `done`: the record of it once done ('It brings ...'), else what carrying
    it would do ('Carried, it brings ...'). Narration and model FACTS, never a
    soul's voice."""
    if not eff or not eff.get("binding") or not eff.get("court"):
        return ""
    who, court, date = eff.get("accused") or "the accused", eff["court"], eff.get("date")
    lead = "It" if done else "Carried, it"
    if court == "hall":
        line = (f"{lead} brings {who} before the lord's moot"
                + (f" at its sitting on {date}" if date else " at its next sitting"))
    elif court == "shire":
        line = (f"{lead} binds {who} over to the shire court"
                + (f" on {eff.get('quarter') or 'the quarter-day'}, {date}" if date
                   else " at the next quarter-day"))
    else:
        line = (f"{lead} refers {who} to the church court"
                + (f" on Sunday, {date}" if date else " on the next Sunday"))
    ws = eff.get("witnesses") or []
    called = [w for w in ws if w.get("summoned")]
    rest = [w for w in ws if not w.get("summoned")]

    def _ls(group):
        return ", ".join(f"{w['name']} ({_standing_words(w['standing'])})"
                         for w in group)
    if called:
        line += "; summoned to speak: " + _ls(called)
    if rest:
        line += ("; also on the record: " if called
                 else "; the charge rests on the word of: ") + _ls(rest)
    if not ws:
        line += ("; the lord saw it himself" if eff.get("lord_saw")
                 else "; no witness is named, only the lord's own word")
    return line + "."


def _witness_phrase(conn, pid, deed, nm, now):
    """The deed in the lord's own words, after the renderer's lead."""
    from db import deeds
    import justice_api
    line = justice_api._clean_sentence(deeds.render_known(
        conn, pid, deed, deed.get("via") or "saw", now, when=False, namer=nm))
    line = line.strip().rstrip(".")
    for lead in sorted(deeds._VIA_LEAD.values(), key=len, reverse=True):
        if line.startswith(lead + " "):
            line = line[len(lead) + 1:]
            break
    return line or "a private matter"


def _feud_cause(conn, pid, th):
    """The cause a feud against the lord is borne for: the thread's own detail
    when it names one; else the blood-price he refused the feuder (a murder
    case against him with wergild_denied and the feuder its kin); else the door
    he turned them from (the only other way a feud is aimed at him)."""
    det = th.get("detail_obj") or {}
    own = str(det.get("cause") or (det.get("flags") or {}).get("cause") or "").strip()
    if own:
        return own
    from db import justice_engine as je
    for (kid,) in _rows(conn, "MATCH (k:CaseNode) WHERE k.accused_id = $p AND "
                              "k.crime = 'murder' RETURN k.id ORDER BY k.minted_minute, k.id",
                        {"p": pid}):
        d = (je.case_of(conn, kid) or {}).get("detail_obj") or {}
        if d.get("wergild_denied") and d.get("kin") == th["subject_id"]:
            return "you refused them the blood-price"
    return "you turned them from your door"


def _adapt_feuds(conn, pid, ctx):
    """A drama thread of template 'feud' aimed at the lord, still running, that
    he KNOWS of. The honest mark of knowing is drama_engine.knows - an
    event_seen pin (a beat staged in his presence, or he was told) or the
    target's own analytic hearing once the beat has spread far enough - read on
    each beat of the thread. A feud nobody has shown him is not his matter yet."""
    from db import deeds, plots
    from db import drama_engine as de
    ths = [
        de._plot_to_thread_ev(p)
        for p in plots.plots_targeting(
            conn, pid, kind="undermine", aim="feud", active_only=True
        )
    ]
    seen_ids = {t["id"] for t in ths}
    for r in _rows(
        conn, "MATCH (e:EventNode) WHERE e.type = 'drama_thread' AND "
              "e.template_key = 'feud' AND e.state = 'active' AND e.target_id = $p "
              "RETURN e.id, e.template_key, e.subject_id, e.target_id, e.state, "
              "e.juiciness, e.abs_minute, e.duration_min, e.rumor_t0, e.is_public, "
              "e.room_id, e.room_name, e.detail, e.created_date, e.type "
              "ORDER BY e.created_date, e.id", {"p": pid}):
        if r[0] not in seen_ids:
            ths.append(de._row_to_ev(r))
            seen_ids.add(r[0])
    ths.sort(key=lambda t: (t.get("created_date") or de.date_of_abs(0), t["id"]))
    if not ths:
        return []
    now = int(de.now_abs(conn))
    living = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "coalesce(c.is_dead, false) = false RETURN c.id",
        {"ids": sorted({t["subject_id"] for t in ths if t["subject_id"]})})}
    nm = deeds.viewer_namer(conn, pid)
    resolve_at = int((de.THREAD_TEMPLATES.get("feud") or {}).get("resolve_at") or 0)
    out = []
    for th in ths:
        if not th["subject_id"] or th["subject_id"] not in living:
            continue
        if not any(de.knows(conn, pid, bev, now)
                   for bev in de._load_thread_beats(conn, th["id"])):
            continue                       # nothing of it has reached him
        name = nm(th["subject_id"]) or "someone"
        created = th["created_date"]
        due = (created.toordinal() + resolve_at) if created else 0
        if due:
            due = max(due, ctx["today"])
        cause = _feud_cause(conn, pid, th)
        m = _matter(
            f"feud:{th['id']}", "feud", "drama", _cap(f"{name}'s grudge against you"),
            about=[th["subject_id"]], title_id=ctx["title_id"],
            raised_day=created.toordinal() if created else 0, due_day=due,
            cost="Left alone, the quarrel runs its course.",
            motion={"kind": "settle_feud",
                    "args": {"thread_id": th["id"], "name": name}},
            ref={"thread_id": th["id"], "cid": th["subject_id"], "name": name},
            glyph="scales", source_label="Your household",
            lede=_cap(f"{name} has borne you ill will since {cause}."),
            decree=(True, ""))
        m["_decree_choices"] = [{"id": "peace", "label": "Command the peace",
                                 "enabled": True, "why_not": "", "armed": True}]
        out.append(m)
    return out


def _lord_kids(conn, pid):
    """The lord's children: [(cid, name, dob, birth_status, is_dead)], by id."""
    return _rows(
        conn, "MATCH (p:Character {id: $p})-[:IS_PARENT_OF]->(k:Character) "
              "RETURN DISTINCT k.id, k.name, k.dob, coalesce(k.birth_status, 'legitimate'), "
              "coalesce(k.is_dead, false) ORDER BY k.id", {"p": pid})


def _eldest_first(kids):
    """cids of `kids` ([(cid, name, dob, ...)]), the eldest first, no dob last."""
    return [k[0] for k in sorted(
        kids, key=lambda k: (k[2] is None, k[2] or datetime.date.max, k[0]))]


def succession_siblings(conn, pid, cid):
    """The lord's living TRUEBORN children, `cid` excepted, eldest first (the
    souls a legitimised child's place in the succession is set against)."""
    return _eldest_first([k for k in _lord_kids(conn, pid)
                          if k[0] != cid and not k[4] and k[3] == "legitimate"])


def _adapt_succession(conn, pid, ctx):
    """A LEGITIMISED child of the lord (Character.birth_status 'legitimized',
    which the church's petition sets) whose succession clause is undecided -
    and only where there is something to decide: at least one living trueborn
    sibling. Undecided, they stand by age. One query for the lord's children."""
    if not ctx["title_id"]:
        return []                          # no title, nothing to inherit
    kids = _lord_kids(conn, pid)
    legit = [k for k in kids if k[3] == "legitimized" and not k[4]]
    if not legit:
        return []
    trueborn = [k for k in kids if k[3] == "legitimate" and not k[4]]
    if not trueborn:
        return []
    decided = load_matters_state(conn).get("clauses") or {}
    out = []
    for cid, name, _dob, _bs, _dead in legit:
        if cid in decided:
            continue
        who = (name or "").strip() or "the child"
        choices = [{"id": "full", "label": "By age", "enabled": True, "why_not": ""},
                   {"id": "beaufort", "label": "Behind the trueborn", "enabled": True,
                    "why_not": ""}]
        m = _matter(
            f"succession:{cid}", "succession", "succession",
            _cap(f"whether {who} stands in the succession"), about=[cid],
            title_id=ctx["title_id"], cost="Undecided, they stand by age.",
            ref={"cid": cid, "name": who, "trueborn": len(trueborn)},
            glyph="crown", source_label="The succession",
            lede=_cap(f"{who} is legitimised. Whether they stand by age, or behind "
                      f"every trueborn sibling, is not yet decided."),
            decree=(True, ""))
        m["_decree_choices"] = choices
        m["_table_choices"] = choices
        out.append(m)
    return out


def _loc_id_of(conn, cid):
    if not cid:
        return ""
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
        "RETURN l.id ORDER BY l.id LIMIT 1",
        {"c": cid},
    )
    return (rows[0][0] if rows and rows[0][0] else "") or ""


def _adapt_paternity(conn, pid, ctx):
    """P4b: The player's paternity decisions as matters (db/paternity.py)."""
    from db import paternity
    decs = paternity.decisions_for(conn, pid)
    if not decs:
        return []
    p_loc = None
    out = []
    for d in decs:
        kind = d.get("kind") or ""
        deed_id = d.get("deed_id") or ""
        child = d.get("child") or ""
        other = d.get("other") or ""
        who = (_name_of(conn, child) or "").strip() or "the child" if child else "the child"
        if kind == "tell_husband":
            husband = (_name_of(conn, other) or "").strip() or "your husband"
            line = (f"{who} is not {husband}'s" if child
                    else f"the child you carry is not {husband}'s")
            lede = (f"{_cap(husband)} believes the child is his. You may tell him to his face, "
                    "or set it in a letter — or keep it to yourself.")
            if p_loc is None:
                p_loc = _loc_id_of(conn, pid)
            same_room = bool(other and p_loc and p_loc == _loc_id_of(conn, other))
            choices = [
                {"id": "told", "label": "Tell him now", "enabled": same_room,
                 "why_not": "" if same_room else "He is not here. Tell him when you meet, or write to him."},
                {"id": "kept_secret", "label": "Keep it to yourself", "enabled": True, "why_not": ""},
            ]
        elif kind == "name_father":
            line = f"whether to name {who}'s father"
            lede = f"No one knows who fathered {who}. You could name him — or leave it unsaid."
            choices = [
                {"id": "named", "label": "Name him", "enabled": True, "why_not": ""},
                {"id": "kept_secret", "label": "Leave it unsaid", "enabled": True, "why_not": ""},
            ]
        elif kind == "own_or_deny":
            line = f"{who} is not yours"
            lede = (f"You know {who} was not fathered by you. You may raise the child as your own "
                    "and see the talk quieted — or deny the child before your household.")
            choices = [
                {"id": "owned", "label": "Raise the child as mine", "enabled": True, "why_not": ""},
                {"id": "denied", "label": "Deny the child", "enabled": True, "why_not": ""},
            ]
        elif kind == "acknowledge":
            line = f"whether to acknowledge {who}"
            lede = (f"{who} is yours by blood, and the world does not know it. "
                    "You may own the child as your bastard — or let it lie.")
            choices = [
                {"id": "acknowledged", "label": "Acknowledge the child", "enabled": True, "why_not": ""},
                {"id": "unacknowledged", "label": "Let it lie", "enabled": True, "why_not": ""},
            ]
        else:
            continue
        about = [c for c in (other, child) if c]
        m = _matter(
            f"paternity:{kind}:{deed_id}", "paternity", "paternity", line,
            about=about, title_id=ctx["title_id"], raised_day=ctx["today"],
            ref={"decision": kind, "deed_id": deed_id, "child": child, "other": other},
            glyph="crown", source_label="Your blood", lede=lede,
            decree=(True, ""), table_why="This is yours alone to decide.")
        m["band"] = "week"
        m["_decree_choices"] = choices
        out.append(m)
    return out


def _adapt_faith_policy(conn, pid, ctx):
    """NEWLY WON LAND (conversion V1, db/faith_policy.py): a county that came to the lord whose
    official faith is not his own waits on his word - tolerate it, encourage his faith, or enforce
    it. Until he answers it stays on tolerate. His own word, so no council motion: the decree
    carries the three choices. The wording is fixed UI text."""
    if not ctx["title_id"]:
        return []
    from db import faith_policy
    out = []
    for ask in faith_policy.open_asks(conn, pid):
        county = ask["county"]
        choices = [{"id": "tolerate", "label": "Tolerate it", "enabled": True, "why_not": ""},
                   {"id": "encourage", "label": "Encourage your faith", "enabled": True, "why_not": ""},
                   {"id": "enforce", "label": "Enforce your faith", "enabled": True, "why_not": ""}]
        line = f"{county} keeps {ask['official_name']}: tolerate it, encourage your faith, or enforce it"
        m = _matter(
            f"faithpol:{ask['title_id']}", "faith_policy", "faith_policy", _cap(line),
            title_id=ctx["title_id"], raised_day=ask["day"],
            cost="Until you answer, the county is tolerated as it is.",
            ref={"title_id": ask["title_id"], "county_id": ask["county_id"], "county": county},
            glyph="crown", source_label="Your new land",
            lede=_cap(f"{county} is yours now, and its folk keep {ask['official_name']}. "
                      "Whether they are left to it, encouraged toward your faith, or made to "
                      "take it, is yours to say."),
            decree=(True, ""), table_why="This is yours to decide.")
        m["_decree_choices"] = choices
        out.append(m)
    return out


def _adapt_contracts(conn, pid, ctx):
    """A MATCH IN THE MAKING (deed reactions P3, db/contracts.py): the lord's
    proposal or one made to him, while it waits on answers; a sealed one whose
    souls of his own side have not yet been told; a lapsed one for a few days
    (the fact). `about` is every soul of his side not yet told, so the talk
    offers the telling when one of them stands before him. Verbs: answer (a
    proposal made to him), tell (face to face), envoy (his chancellor or
    herald rides). No council motion - an arrangement is the lord's own."""
    from db import contracts
    out = []
    for cd in contracts.cards(conn, pid, ctx["today"]):
        extra = []
        if cd["tell"]:
            extra.append(("tell", True, "", {"choices": cd["tell"],
                                             "needs": ["choice"]}))
        if cd["envoy"]:
            ok = any(c.get("enabled") for c in cd["envoy"])
            extra.append(("envoy", ok, "" if ok else (
                cd["envoy"][0].get("why_not") or "No envoy of yours is free."),
                {"choices": cd["envoy"], "needs": ["choice"]}))
        for ov in cd.get("own") or []:
            # its own label ("Appeal to Leofric") - the docket names whom
            extra.append((ov["id"], bool(ov.get("enabled")), "",
                          {"armed": True, "label": ov.get("label") or VERB_LABELS[ov["id"]]}))
        if cd.get("can_withdraw"):
            extra.append(("withdraw_offer", True, "", {"armed": False}))
        due = cd["due_day"]
        ck = cd.get("kind", "betrothal")
        c_label = {
            "concubinage": "the concubinage",
            "fosterage": "the fosterage",
            "service": "the service",
            "conversion": "the asking",
        }.get(ck, "the match")
        considering = bool(cd.get("considering"))
        c_due = int(cd.get("consider_due_day") or 0)
        outgoing_wait = (cd["state"] == "open" and not cd["answer"] and not cd["tell"]
                         and not cd["envoy"] and not (cd.get("own") or []))
        cost_txt = (f"Asked for time to think; an answer is expected by {_date_words(c_due)}."
                    if considering and c_due
                    else (f"Unsettled, it lapses on {_date_words(due)}." if due else ""))
        m = _matter(
            f"contract:{cd['iid']}", "contract", "contract", cd["line"],
            about=cd["about"], title_id=ctx["title_id"],
            raised_day=cd["raised_day"], due_day=due,
            cost=cost_txt,
            ref={"iid": cd["iid"], "kind": ck, "state": cd["state"], "parties": cd["parties"],
                 "ended_day": cd["ended_day"],
                 "considering": considering, "consider_due_day": c_due,
                 "outgoing_wait": outgoing_wait,
                 # the two to be promised and who made it (the docket's leaf,
                 # deed reactions P6); `own` = a match made FOR the lord
                 "pair": cd.get("pair") or [], "from_cid": cd.get("from_cid") or "",
                 "own": bool(cd.get("own")) or any(
                     p.get("cid") == pid and p.get("role") in ("subject", "guardian")
                     for p in cd["parties"]),
                 # which soul of a talk each verb may be raised with
                 # (for_members / resolve_chip): the answer with the
                 # proposer or his envoy, the telling with the untold
                 "chip_scope": cd.get("scope") or {}},
            glyph="seal", source_label=_cap(c_label),
            lede=_cap(cd["line"]) + ".", decree="none",
            answer=({"choices": cd["answer"]} if cd["answer"] else None),
            table_why=f"{_cap(c_label)} is yours to arrange.", extra_verbs=extra)
        if cd["state"] == "lapsed":
            m["ref"]["lapsed"] = True
        out.append(m)
    return out


def _adapt_nights(conn, pid, ctx):
    """The ONE-NIGHT matter (deed reactions P3, the user's design): after a
    bed with one who is not his lover, will there be another night? The
    other's answer is already given and not shown; both yes makes lovers."""
    from db import contracts
    out = []
    for nd in contracts.night_cards(conn, pid, ctx["today"]):
        line = f"The night with {nd['name']}"
        out.append(_matter(
            nd["id"], "one_night", "night", line, about=[nd["other"]],
            title_id=ctx["title_id"], raised_day=nd["day"], due_day=nd["due_day"],
            cost="Left unanswered, it was once and no more.",
            ref={"night_id": nd["id"], "cid": nd["other"], "name": nd["name"]},
            glyph="scroll", source_label="A night", lede=line + ".",
            decree="none", table_why="This is no council's business.",
            extra_verbs=[(v, True, "", {}) for v in contracts.NIGHT_CHOICES]))
    return out


def _player_in_room(conn, pid, room_id):
    """True when `pid` currently stands in `room_id` (checks the live room map
    first, falling back to LOCATED_IN when no live room entry is set)."""
    if not pid or not room_id:
        return False
    try:
        import tick_engine
        locs = tick_engine._get_locations() or {}
        live = locs.get(pid)
        if live == room_id:
            return True
        if live:
            trow = _rows(conn, "MATCH (l:LocationNode {id: $i}) RETURN l.type", {"i": live})
            if trow and trow[0][0] == "Room":
                return False
    except Exception:
        pass
    rows = _rows(
        conn,
        "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode {id: $r}) "
        "RETURN l.id",
        {"p": pid, "r": room_id},
    )
    return bool(rows)


def _ceremony_dub_allowed(conn, pid, ref):
    """Edge Guard 9: 'dub' on `knight_ceremony:{event_id}` is allowed ONLY when
    the player stands in `ref.room_id` and the EventNode is 'open'."""
    if not isinstance(ref, dict):
        return False
    ev_id = ref.get("event_id") or ""
    room_id = ref.get("room_id") or ""
    if not ev_id or not room_id:
        return False
    rows = _rows(
        conn,
        "MATCH (e:EventNode {id: $id}) RETURN e.state, e.room_id, e.abs_minute",
        {"id": ev_id},
    )
    if not rows:
        return False
    in_hall = _player_in_room(conn, pid, rows[0][1] or room_id)
    from db import knights_make as _km_dub
    eff_state = _km_dub.ceremony_effective_state(
        conn, ev_id, rows[0][0], rows[0][2], in_hall=in_hall
    )
    return eff_state == "open" and in_hall


def _adapt_knights(conn, pid, ctx):
    """Knights P2/K5m matters: dubbing ceremonies (`knight_ceremony:{event_id}`),
    squires at 21 (`knight_squire:{cid}`), battle-worthy men (`knight_raise:{cid}`),
    hedge-knight offers (`knight_offer:{cid}`), and Marshal suggestions
    (`knight_commend:{cid}`, `knight_hedge:{cid}`, `knight_post:{cid}:{duty}`,
    `knight_retire:{cid}`)."""
    from db import knights_make
    out = []
    for cd in knights_make.matter_cards(conn, pid, ctx["today"],
                                        player_in_room_fn=_player_in_room):
        m = _matter(
            cd["id"], cd["kind"], "knights", cd["line"],
            about=cd.get("about") or [],
            proposer_cid=cd.get("proposer_cid") or (cd.get("ref") or {}).get("proposer_cid") or "",
            title_id=ctx["title_id"],
            raised_day=cd.get("raised_day", ctx["today"]),
            due_day=cd.get("due_day", 0),
            cost=cd.get("cost", ""),
            ref=cd.get("ref") or {},
            glyph="sword",
            source_label="Your knights",
            lede=cd.get("lede") or (_cap(cd["line"]) + "."),
            decree="none",
            table_why="The making of a knight is yours alone.",
            extra_verbs=cd.get("extra_verbs") or [],
        )
        out.append(m)
    return out


def _adapt_spies(conn, pid, ctx):
    """C6a: the spymaster's own docket cards (db/spy_staff.py): his suggestion of a
    soul for the staff, and a finished task asking leave to go on. spy_staff
    returns the cards (key, kind, verbs, subject_cid, ...); an agent's card
    exists only once his report was DELIVERED (awaiting_ready) - speed of word.
    The words here are fixed narration of those facts; verbs ride as 4-tuples."""
    from db import spy_staff
    out = []
    for cd in spy_staff.matter_cards(conn, pid, ctx["today"]):
        who = _label_of(conn, pid, cd.get("subject_cid") or "")
        sm = cd.get("proposer_cid") or ""
        if cd["kind"] == "spy_suggest":
            # bf1104-b: an officer who recommends a soul NAMES him (true name, station, why) - the
            # fogged 'a name unknown to you' made the spymaster's own letter read as nonsense.
            from db import diplomacy
            nm = cd.get("subject_name") or diplomacy._name(conn, cd.get("subject_cid") or "") or who
            st_ = str(cd.get("station") or "").strip().lower()
            where = f"a {st_} of your hall" if st_ else "of your hall"
            why = "to watch and listen for you"
            if cd.get("skill_word"):
                where += f", known as {cd['skill_word']}"
            line = (f"{_label_of(conn, pid, sm) if sm else 'Your spymaster'} would take "
                    f"{nm}, {where}, into the spy staff, {why}")
            cost = "Unanswered, the matter lapses."
        else:
            from db import diplomacy
            task = spy_staff.TASKS.get(cd.get("task") or "", {}).get("label", "his task").lower()
            court = diplomacy._title_name(conn, cd.get("target_tid") or "") or "that court"
            line = f"{who} has finished his errand at {court} ({task}) and awaits your word"
            cost = "Unanswered, he keeps watch where he is."
        verbs = []
        for vd in cd.get("verbs") or []:
            vid = vd["id"] if isinstance(vd, dict) else str(vd)
            if vid in VERB_LABELS:
                verbs.append((vid, True, "", {"armed": vid == "spy_stand_down"}))
        m = _matter(
            cd["key"], cd["kind"], "spies", line,
            about=[sm] if sm else [], proposer_cid=sm, title_id=ctx["title_id"],
            raised_day=cd.get("day", ctx["today"]), cost=cost,
            ref={k: cd[k] for k in ("agent_id", "subject_cid", "target_tid", "task")
                 if cd.get(k)},
            glyph="seal", source_label="Your spymaster", lede=_cap(line) + ".", decree="none",
            table_why="The spymaster's staff answers to you alone.",
            extra_verbs=verbs)
        out.append(m)
    return out


def _adapt_envoys(conn, pid, ctx):
    """C6b: the chancellor's envoy suggestion (diplomacy_state chancellor_envoy.open;
    it exists only once he has tabled it), and an envoy whose finished task awaits
    the lord's leave - ONLY once the report that says so was DELIVERED (the
    carriers item is committed: read or heard). No card for news the lord has
    not received."""
    from db import diplomacy
    out = []
    try:
        st = diplomacy.load_state(conn)
    except Exception as exc:
        print(f"[matters] envoys skipped: {exc}")
        return out
    sug = (st.get("chancellor_envoy") or {}).get("open")
    if isinstance(sug, dict) and sug.get("candidate_cid") and _alive(conn, sug["candidate_cid"]):
        chan = sug.get("chancellor_cid") or ""
        # bf1104-b: the chancellor NAMES whom he recommends: true name, station, and what for.
        who = diplomacy._name(conn, sug["candidate_cid"]) or "a soul of your hall"
        court = diplomacy._title_name(conn, sug.get("target_tid") or "") or "that court"
        line = (f"{_label_of(conn, pid, chan) if chan else 'Your chancellor'} would send "
                f"{who}, {diplomacy.station_phrase(conn, sug['candidate_cid'])}, "
                f"{diplomacy.envoy_purpose(sug.get('task'), court)}")
        # the card never offers a verb its door will refuse (a candidate who has since taken a
        # council seat, been posted, or become an attendant): disabled, with the door's own reason
        offer_ok, offer_why = True, ""
        try:
            from db import offer_eligibility
            el = offer_eligibility.one(conn, pid, sug["candidate_cid"], "household_service",
                                       detail={"post": "envoy"})
            if not el.get("ok"):
                offer_ok = False
                offer_why = _cap(el.get("reason") or "He cannot be asked now") + "."
        except Exception as exc:
            print(f"[matters] envoy eligibility read skipped: {exc}")
        out.append(_matter(
            f"envoy_suggest:{sug['id']}", "envoy_suggest", "envoys", line,
            about=[chan] if chan else [], proposer_cid=chan, title_id=ctx["title_id"],
            raised_day=int(sug.get("created_day") or ctx["today"]),
            due_day=int(sug.get("expires_day") or 0),
            cost="Unanswered, the suggestion lapses.",
            ref={"suggestion_id": sug["id"], "candidate_cid": sug["candidate_cid"],
                 "target_tid": sug.get("target_tid") or "", "chancellor_cid": chan},
            glyph="seal", source_label="Your chancellor", lede=_cap(line) + ".",
            decree="none", table_why="The posting of an envoy is yours alone.",
            extra_verbs=[("envoy_offer", offer_ok, offer_why, {}), ("envoy_decline", True, "", {})]))
    waiting = {e["id"]: e for e in diplomacy.envoys_of(conn, pid, st)
               if e.get("awaiting_continue")}
    if waiting:
        from db import carriers
        delivered = set()
        for it in carriers.items(conn):
            tr = (it.get("payload") or {}).get("task_result") or {}
            if tr.get("await_continue") and it.get("state") == "committed"                     and tr.get("envoy_id") in waiting:
                delivered.add(tr["envoy_id"])
        for eid in sorted(delivered):
            e = waiting[eid]
            who = _label_of(conn, pid, e["cid"])
            court = diplomacy._title_name(conn, e.get("to_top") or "") or "that court"
            line = f"{who}, your envoy at {court}, has finished his errand and asks your leave"
            gift = (e.get("task") == "carry_gifts")
            out.append(_matter(
                f"envoy_continue:{eid}", "envoy_continue", "envoys", line,
                about=[e["cid"]], proposer_cid=e["cid"], title_id=ctx["title_id"],
                raised_day=int(e.get("awaiting_since") or ctx["today"]),
                due_day=int(e.get("await_until") or 0),
                cost="Unanswered, he keeps to polite court presence.",
                ref={"envoy_id": eid, "task": e.get("task") or ""},
                glyph="seal", source_label="Your envoy", lede=_cap(line) + ".",
                decree="none", table_why="An envoy answers to his lord alone.",
                extra_verbs=[("envoy_continue", not gift,
                              "A gift must be named again on the Envoys page.", {}),
                             ("envoy_polite", True, "", {})]))
    return out


def _adapt_handoffs(conn, pid, ctx):
    """C6b: a filled post offered to another soul (household_roles.stage_handoff).
    Nothing has moved: the card puts the motion to the table (motion
    post_handoff), or the lord lets the holder keep the post. The incumbent and
    the offered soul are named as the lord knows them."""
    from db import household_roles
    out = []
    for h in household_roles.open_handoffs(conn, pid):
        if not (_alive(conn, h["outgoing_cid"]) and _alive(conn, h["incoming_cid"])):
            household_roles.close_handoff(conn, h["id"], "withdrawn", ctx["today"])
            continue
        outg = _label_of(conn, pid, h["outgoing_cid"])
        inc = _label_of(conn, pid, h["incoming_cid"])
        label = str((h.get("post_detail") or {}).get("label") or "the post").strip()
        post_words = ("the " + label[:1].lower() + label[1:]) if label != "the post" else label
        line = f"Seat {inc} as {post_words} in place of {outg} - bring it before the council"
        m = _matter(
            f"handoff:{h['id']}", "post_handoff", "household", line,
            about=[h["outgoing_cid"], h["incoming_cid"]], title_id=ctx["title_id"],
            raised_day=int(h.get("accepted_day") or ctx["today"]),
            cost=f"Left standing, {inc} waits on a post that is still {outg}'s.",
            motion={"kind": "post_handoff",
                    "args": {"handoff_id": h["id"], "incoming_name": inc,
                             "outgoing_name": outg, "post_words": post_words}},
            ref={"handoff_id": h["id"], "outgoing_cid": h["outgoing_cid"],
                 "incoming_cid": h["incoming_cid"], "post_key": h.get("post_key") or ""},
            glyph="seal", source_label="Your household", lede=_cap(line) + ".",
            decree=(True, "") if ctx["council"].get("seated") is False
            else (False, "The council is to weigh it first."),
            extra_verbs=[("withdraw_handoff", True, "",
                          {"label": VERB_LABELS["withdraw_handoff"].format(outgoing=outg),
                           "armed": True})])
        out.append(m)
    return out


def _adapt_blackmail(conn, pid, ctx):
    """A BLACKMAIL DEMAND ON THE LORD that came by LETTER and has been READ (C7,
    db/blackmail.py): comply or refuse, his own act. blackmail.open_demands_on
    returns only status 'open' - a walk-up, a letter on the road or one still
    sealed is never here (speed of word, no omniscience; a letter demand opens
    only when post_api.read_letter breaks the seal). A demand put face to face is
    answered in the talk by its bespoke chips, never here (and the adapter is in
    _PARLEY_SKIP, so a talk with the blackmailer does not offer these twice).
    Verbs: comply (disabled with why_cannot when he cannot pay) and refuse; a
    demand is no council matter and no officer's."""
    from db import blackmail
    out = []
    for bm in blackmail.open_demands_on(conn, pid):
        if bm.get("via") != "letter":
            continue
        who = bm["from_name"] or "Someone"
        kind = bm["demand_kind"]
        short = {"coin": f"{int(bm['amount'])} pence", "vote": "your voice in council",
                 "silence": "your silence", "favour": "a favour"}.get(kind, "a price")
        due = int(bm.get("due_day") or 0)
        m = _matter(
            bm["matter_id"], "blackmail", "blackmail", f"{who} demands {short} for silence",
            about=[bm["from_cid"]], proposer_cid=bm["from_cid"], title_id=ctx["title_id"],
            raised_day=ctx["today"], due_day=due,
            cost="Left unanswered past the day, they mean to make what they know public.",
            ref={"bm_id": bm["id"], "from_cid": bm["from_cid"], "via": bm["via"],
                 "demand_kind": kind, "amount": int(bm["amount"]), "extort_n": int(bm["extort_n"])},
            glyph="dagger", source_label="Word from afar", lede=bm["terms"], decree="none",
            table_why="This is not a matter for the council board.",
            extra_verbs=[("comply", bool(bm["can_comply"]), bm["why_cannot"] or "You cannot meet it.",
                          {"armed": True}),
                         ("refuse", True, "", {"armed": True})])
        out.append(m)
    return out


_INVITE_HOW = {"letter": "The word came in a sealed letter.",
               "knock": "The word was brought to you in confidence.",
               "parley": "It was put to you face to face."}


def _label_of(conn, pid, cid):
    from db import diplomacy
    return diplomacy.label_of(conn, pid, cid)


def _adapt_council_turning(conn, pid, ctx):
    """THE COUNCIL HAS TURNED (C8, db/plot_depose.py): a RIPE council-aim depose plot against the
    lord whose ultimatum stands (plot_depose.ripe_council_turning_at - ultimatum_day set by the
    strike, no outcome yet). It reaches the docket only once the ultimatum is laid before him, so
    it is no omniscient notice. His own answer by chip: yield_crown or defy_council
    (plot_depose.answer_council_turning); no table, no officer, no deferral. `about` is the
    claimant only, so a talk with the bloc offers nothing (also in _PARLEY_SKIP)."""
    from db import plot_depose as pd
    ripe = pd.ripe_council_turning_at(conn, "", pid, ctx["today"])
    if not ripe:
        return []
    claimant = ripe["claimant_cid"]
    bloc = [c for c in ripe["member_cids"] if c and c != pid]
    who = _label_of(conn, pid, claimant) if claimant else "another"
    names = [n for n in (_label_of(conn, pid, c) for c in bloc) if n]
    m = _matter(
        f"council_turning:{ripe['plot_id']}", "council_turning", "council_turning",
        _cap(f"Your council would put {who} in your place"),
        about=[claimant] if claimant else [], title_id=ripe["title_id"] or ctx["title_id"],
        raised_day=ripe["ultimatum_day"], due_day=0,
        cost="Left unanswered, the council goes on without you.",
        ref={"plot_id": ripe["plot_id"], "claimant_cid": claimant, "bloc_cids": bloc,
             "bloc_names": names, "leader_id": ripe["leader_id"]},
        glyph="crown", source_label="Your council",
        lede=_cap(("Your council has turned: " + ", ".join(names) + ".") if names
                  else "Your council has turned against you."),
        decree="none", table_why="The council is the party to this, not its judge.",
        extra_verbs=[("yield_crown", True, "", {"armed": True}),
                     ("defy_council", True, "", {"armed": True})])
    return [m]


def _adapt_rising(conn, pid, ctx):
    """A RISING ON THE LORD'S SEAT (OI-2281, db/risings.active_player_rising):
    an unlanded claimant or popular revolt with a timed deadline; answered by
    chip (crush_rising / concede_rising / yield_crown)."""
    try:
        from db import risings
        fn = getattr(risings, "active_player_rising", None)
        r = fn(conn) if fn else None
    except Exception as exc:
        print(f"[matters] rising skipped: {exc}")
        return []
    if not r:
        return []
    rk_kind = str(r.get("kind") or "claimant")
    rid = str(r.get("id") or "active")
    mid = rid if rid.startswith("rising:") else f"rising:{rid}"
    cid = str(r.get("claimant_id") or "")
    who = (_label_of(conn, pid, cid) if cid else "") or str(r.get("claimant_name") or "A claimant")
    tname, cname = str(r.get("title_name") or "your seat"), str(r.get("county_name") or r.get("title_name") or "your county")
    line = (_cap(f"{who} rises to claim {tname}") if rk_kind == "claimant"
            else _cap(f"The folk of {cname} are in open revolt"))
    cost = ("Left unanswered, the claimant takes the seat unopposed." if rk_kind == "claimant"
            else "Left unanswered, the mob ravages the county and stores.")
    verbs = [(v, True, "", {"armed": v in ("yield_crown", "crush_rising")})
             for v in (r.get("verbs") or ("crush_rising", "concede_rising")) if v in VERB_LABELS]
    m = _matter(
        mid, f"rising_{rk_kind}", "rising", line,
        about=[cid] if cid else [], title_id=str(r.get("title_id") or ctx["title_id"]),
        raised_day=int(r.get("opened_day") or ctx["today"]),
        due_day=int(r.get("deadline_day") or 0), cost=cost,
        ref={"rising_id": rid, "rising_kind": rk_kind, "title_id": str(r.get("title_id") or ""),
             "title_name": tname, "county_id": str(r.get("county_id") or ""), "county_name": cname,
             "claimant_id": cid, "claimant_name": who,
             "pressure": int(r.get("pressure") or 0), "unrest": int(r.get("unrest") or 0)},
        glyph="crown" if rk_kind == "claimant" else "sword", source_label="A rising",
        lede=_cap(str(r.get("summary") or "")), decree="none",
        table_why="A rising must be met at once by your own word.", extra_verbs=verbs)
    m["band"] = "week"
    return [m]


def _adapt_intrigue(conn, pid, ctx):
    """A PLOT INVITATION the lord has HEARD (C5, db/plot_schemes.py): a leader's
    proposal to join or back a scheme against a third soul, once it has reached
    him - a knock delivered, or the letter's seal BROKEN. A riding, sealed or
    unread invitation is not here (speed of word: invites[pid].state is
    'awaiting' only after the seal is broken). `about` is the LEADER only, never
    the target, so the talk with the victim offers nothing. Verbs: answer
    (join / back / refuse / report - plot_schemes.answer_invitation) and the
    put-off; a conspiracy is no council matter and no officer's."""
    from db import plot_schemes as ps
    from db import plots
    out = []
    for p in ps._active_rows(conn, plots.ACTIVE_STATES):
        inv = (ps._detail(p).get("invites") or {}).get(pid)
        if not inv or inv.get("state") != "awaiting":
            continue
        leader, target = str(p["leader_id"]), str(p["target_id"])
        if not leader or leader == pid or not _alive(conn, leader):
            continue
        role = str(inv.get("role") or "supporter")
        aim = ps.AIM_LABELS.get((p["kind"], p["aim"]), "")
        job = dict(ps.JOBS_FOR_AIM.get((p["kind"], p["aim"]), ())).get(str(inv.get("job") or ""), "")
        who = _label_of(conn, pid, leader)
        tgt = _label_of(conn, pid, target)
        aim_s = f" ({aim.lower()})" if aim else ""
        if role == "recruit":
            ask = f"{who} would have you join a scheme against {tgt}{aim_s}" + (
                f", taking this part: {job.lower()}." if job else ".")
        else:
            ask = f"{who} would have you lend your name, quietly, to a scheme against {tgt}{aim_s}."
        lede = f"{ask} {_INVITE_HOW.get(str(inv.get('via') or ''), '')}".strip()
        choices = ([{"id": "join", "label": "Join", "enabled": True, "why_not": ""}] if role == "recruit" else []) + [
            {"id": "back", "label": "Back it", "enabled": True, "why_not": ""},
            {"id": "refuse", "label": "Refuse", "enabled": True, "why_not": ""},
            {"id": "report", "label": "Inform on them", "enabled": True, "why_not": ""}]
        invited_day = int(inv.get("invited_min") or 0) // 1440
        m = _matter(
            f"plot_invite:{p['id']}", "plot_invite", "intrigue", f"{who} sounds you out against {tgt}",
            about=[leader], proposer_cid=leader, title_id=ctx["title_id"],
            raised_day=invited_day or ctx["today"],
            due_day=(invited_day + ps.LAPSE_AWAITING_DAYS) if invited_day else 0,
            ref={"plot_id": p["id"], "leader_id": leader, "target_id": target, "kind": p["kind"], "aim": p["aim"],
                 "offered_role": role, "offered_job": str(inv.get("job") or ""), "via": str(inv.get("via") or ""),
                 "letter_id": str(inv.get("letter_id") or ""), "chip_scope": {"answer": [leader]}},
            glyph="seal", source_label="A quiet word", lede=lede, decree="none",
            answer={"choices": choices}, table_why="A conspiracy is not a council's matter.")
        out.append(m)
    return out


def _adapt_visits(conn, pid, ctx):
    """A VISIT the lord owes an answer to (visits epic, phase 3a; db/visits.py):
    an incoming Visit (someone asks to come to HIS keep: receive / not now /
    another time) or an incoming Invite (someone bids HIM to theirs: I will
    come / decline / another time). Only a visit still 'proposed' whose
    proposer is the other end is produced - his own proposals owe him nothing.

    No omniscience: a proposal that came by LETTER is held (db/bearer.py) until
    the lord opens that letter - the hold lives in the docket VIEW, so this
    adapter produces the card regardless. The card is data only: who, the
    purpose, the proposed day and the length of stay. The yes verb is disabled
    (with the reason) when the day cannot be met from the traveller's end; the
    answer travels by letter to the proposer like any other (matter_post) and
    lands on delivery. due_day is the last day the road leaves him to answer -
    the day pass lapses the visit after it."""
    from db import visits
    out = []
    today = ctx["today"]
    for v in visits.live_for(conn, pid):
        if v["state"] != "proposed":
            continue
        prop = visits.proposer_cid(v)
        if not prop or prop == pid or visits.answerer_cid(v) != pid:
            continue
        player_host = v["host"] == pid
        arrive = int(v.get("arrive_day") or 0)
        stay = int(v.get("stay_days") or 0)
        road = int(v.get("road") or 0)
        purpose = v.get("purpose") or "friendship"
        plabel = visits.PURPOSE_LABELS.get(purpose, purpose)
        who = _label_of(conn, pid, prop)
        cand_days = (arrive, arrive + 7, arrive + 14, arrive + 28, arrive + 56)
        verdicts = visits.verdict_many(conn, v["guest"], v["host"], cand_days,
                                       purpose, stay, ignore_id=v["id"])
        ok, why = verdicts[0]
        yes_id, no_id = ("receive", "not_now") if player_host else ("will_come", "decline")
        choices = [
            {"id": str(d), "label": _date_words(d), "enabled": True, "why_not": ""}
            for d, (ok_d, _w) in zip(cand_days[1:], verdicts[1:]) if ok_d
        ]
        verbs = [(yes_id, ok, visits.reason_text(why), {"armed": True}),
                 ("another_time", True, "", {"needs": ["arrive_day"], "choices": choices}),
                 (no_id, True, "", {"armed": True})]
        line = (f"{who} asks to visit you" if player_host
                else f"{who} invites you to visit")
        m = _matter(
            visits.matter_id(v["id"]),
            "visit_proposal" if player_host else "visit_invite", "visit",
            f"{line} on {_date_words(arrive)}",
            about=[prop], proposer_cid=prop, title_id=ctx["title_id"],
            raised_day=today, due_day=max(0, arrive - road),
            cost=(f"Unanswered, it lapses on {_date_words(arrive - road)}, "
                  f"and {who} may think the less of you."),
            ref={"visit_id": v["id"], "with_cid": prop, "purpose": purpose,
                 "purpose_label": plabel, "arrive_day": arrive, "stay_days": stay,
                 "depart_day": arrive + stay, "road_days": road,
                 "host_is_lord": player_host, "round": int(v.get("round") or 0)},
            glyph="seal", source_label="A visit" if player_host else "An invitation",
            lede=f"{plabel}: arriving {_date_words(arrive)}, staying {stay} days.",
            decree="none", table_why="A visit is yours alone to answer.",
            extra_verbs=verbs)
        out.append(m)
    return out


def _adapt_reeve_choices(conn, pid, ctx):
    """A TOWN'S CHOOSING of its reeve, awaiting the lord (Living Towns, db/reeve_choosing.py): at
    Michaelmas each place of his seat county chose its head for the year (the choice stands at
    once) and the head wrote to tell him. The card is a VIEW over matters_state['reeve_choices']
    (one store): open while the lord has neither confirmed nor overruled it and the 30 days are
    not out; the day pass lapses it, and then the town's choice stands. Its verbs are
    confirm_reeve and overrule_reeve (choices: another soul of the place, or the old head kept);
    its letter holds it out of the docket view until he has read it (db/bearer.py: HELD_KINDS).
    Fixed narration only: the words of the choosing are the head's, in his letter."""
    from db import reeve_choosing as rch
    out = []
    for sid, e in rch.open_entries(conn):
        p = rch.card_parts(conn, pid, sid, e)
        if not p:
            continue
        verbs = [("confirm_reeve", True, "",
                  {"label": p["confirm_label"]} if p.get("confirm_label") else {}),
                 ("overrule_reeve", bool(p["choices"]), p["why_not"],
                  {"needs": ["choice"], "choices": p["choices"], "armed": True,
                   **({"label": p["overrule_label"]} if p.get("overrule_label") else {})})]
        out.append(_matter(
            rch.matter_id(sid, e["year"]), "reeve_choice", "choosing", p["line"],
            about=p["about"], proposer_cid=p["proposer"], title_id=ctx["title_id"],
            raised_day=int(e.get("day") or 0), due_day=int(e.get("day") or 0) + rch.DUE_DAYS,
            cost=p.get("cost") or "Unanswered, the town's choice stands.",
            ref={"sid": sid, "year": int(e["year"]), "chosen": e.get("chosen") or "",
                 "sitting": e.get("sitting") or "", "choosing_kind": e.get("kind") or "",
                 "place_name": p["place"], "style": p["style"]},
            glyph="seal", source_label="The town's choosing", lede=p["lede"],
            decree="none", table_why="A town's choosing is yours alone to answer.",
            extra_verbs=verbs))
    return out


def _adapt_village_court(conn, pid, ctx):
    """A VILLAGE'S MANOR COURT with the lord at it (Living Towns P8, db/village_life.py): while a
    sitting is open and the lord stands on the village's ground (his live location), each matter
    before the court is a card in his docket; what he does not rule by the close the reeve rules.
    The card is a VIEW over the sitting's EventNode (one store). Fixed narration only."""
    from db import village_life as vl
    out = []
    for ev, m in vl.open_cards(conn, pid):
        p = vl.card_parts(conn, ev, m)
        verbs = [(v, True, "", {"armed": True}) for v in p["verbs"]]
        close_day = (ev["start"] + vl.COURT_MIN) // 1440
        out.append(_matter(
            vl.matter_id(ev["id"], m["i"]), "hallmote", "hallmote", p["line"],
            about=[m["claimant"], m["respondent"]], proposer_cid=ev["reeve"] or "",
            title_id=ctx["title_id"], raised_day=int(ev["start"] // 1440), due_day=int(close_day),
            cost="Unanswered, the reeve rules by the custom of the village.",
            ref={"ev": ev["id"], "i": int(m["i"]), "village": ev["village"],
                 "village_name": p["village"], "matter_kind": m["kind"]},
            glyph="scales", source_label="The manor court", lede=p["lede"],
            decree="none", table_why="The manor court is yours to answer here and now.",
            extra_verbs=verbs))
    return out


def _dismissible_office(seat):
    """Normalize a seat title to a valid council_engine.SEATS key, or '' when
    that role cannot be dismissed through dismiss_officer (e.g. Physician,
    Seneschal). Maps faith clergy court titles to 'chaplain'."""
    s = str(seat or "").strip().lower()
    if not s:
        return ""
    try:
        from db import council_engine as _ce
        valid_seats = set(_ce.SEATS)
    except Exception:
        valid_seats = {"chancellor", "marshal", "steward", "spymaster", "chaplain", "captain"}
    if s in valid_seats:
        return s
    clergy_titles = {"court chaplain", "chaplain"}
    try:
        from db.religion_catalog import CATALOG
        for entry in CATALOG.values():
            ct = (entry.get("clergy") or {}).get("court")
            if ct:
                clergy_titles.add(str(ct).strip().lower())
    except Exception:
        pass
    if s in clergy_titles and "chaplain" in valid_seats:
        return "chaplain"
    return ""


def _adapt_opening_hook_kind(conn, pid, ctx):
    """Unify the Day-1 opening hook with the Matters docket (council-intro-rethink).

    Runs LAST in ADAPTERS so it inspects ctx["matters"] first:
    - When the hook's native mechanism already emitted a card (skim_found,
      sanctuary, wreck, geld, liberty petition, reported_deed, banditry),
      elevates that card to Urgent ('week') and enriches its choices without
      EVER creating a duplicate card.
    - When the hook has no native card (feud, father_bastard, cargo offer,
      non-criminal exposed, or fallback), emits a first-class Urgent-band
      Matter card (`opening:<kind>`) with concrete multi-choice motions.
    - Auto-clears dynamically as soon as opening_hook.live_hook(conn) is None.
    """
    from db import opening_hook as _oh
    hook = _oh.live_hook(conn)
    if not hook:
        return []
    kind = hook["kind"]
    meta = dict(hook.get("meta") or {})
    cast = list(hook.get("cast") or [])
    cast_ids = [c["id"] for c in cast if c.get("id")]
    deed_ids = list(hook.get("deed_ids") or [])
    matter_id = hook.get("matter_id") or f"opening:{kind}"
    title_id = ctx.get("title_id") or str(meta.get("title_id") or "")
    today = int(ctx.get("today") or 0)
    due = today + 3 if today else 0
    hook_line = str(hook["issue"] or hook.get("title") or "a matter before the council")
    facts = list(hook.get("facts") or [])
    lede = " ".join(facts[:2]) if facts else (_cap(hook_line).rstrip(".") + ".")

    def _find_native():
        for m in ctx["matters"]:
            if m["id"] == matter_id:
                return m
        if kind == "steward_skim":
            for m in ctx["matters"]:
                if m["source"] == "finance" and m["kind"] == "skim_found":
                    return m
        elif kind == "sanctuary" and cast_ids:
            for m in ctx["matters"]:
                if m["kind"] == "sanctuary" and (m.get("ref") or {}).get("cid") == cast_ids[0]:
                    return m
        elif kind == "wreck_or_cargo" and meta.get("variant") == "wreck":
            for m in ctx["matters"]:
                if m["source"] == "finance" and m["kind"] == "wreck":
                    return m
        elif kind == "liege_or_charter":
            if meta.get("variant") == "geld":
                for m in ctx["matters"]:
                    if m["source"] == "finance" and m["kind"] == "geld":
                        return m
            else:
                pet_id = str(meta.get("petition_id") or "")
                for m in ctx["matters"]:
                    if m["source"] == "petition" and (not pet_id or m["id"] == pet_id):
                        if (m.get("ref") or {}).get("petition_kind") == "liberty":
                            return m
        elif kind == "exposed" and deed_ids:
            for m in ctx["matters"]:
                if m["id"] == f"deed:{deed_ids[0]}":
                    return m
        elif kind == "border_raid":
            cty = str(meta.get("county_id") or "")
            for m in ctx["matters"]:
                if m["source"] == "finance" and m["kind"] == "banditry":
                    if not cty or m["id"].endswith(f":{cty}"):
                        return m
        return None

    native = _find_native()
    if native is not None:
        native["band"] = "week"
        if not native.get("due_day") and due:
            native["due_day"] = due
        native["ref"]["opening_hook"] = True
        native["ref"]["opening_kind"] = kind
        native["ref"]["opening_facts"] = facts
        if kind == "exposed" and native["kind"] == "reported_deed" and native.get("motion"):
            a_id = cast_ids[0] if len(cast_ids) >= 1 else ""
            b_id = cast_ids[1] if len(cast_ids) >= 2 else ""
            a_nm = str(meta.get("a_name") or (_name_of(conn, a_id) if a_id else ""))
            b_nm = str(meta.get("b_name") or (_name_of(conn, b_id) if b_id else ""))
            press_mo = {"id": "press", "kind": native["motion"]["kind"],
                        "args": dict(native["motion"].get("args") or {})}
            hush_mo = {"id": "hush_affair", "kind": "hush_affair",
                       "args": {"a_id": a_id, "b_id": b_id, "a_name": a_nm, "b_name": b_nm,
                                "deed_id": deed_ids[0] if deed_ids else ""}}
            native["ref"]["motions"] = [press_mo, hush_mo]
            choices = [
                {"id": "press", "kind": press_mo["kind"], "args": press_mo["args"],
                 "label": "Press the charge in court", "enabled": True, "why_not": "", "armed": True},
                {"id": "hush_affair", "kind": "hush_affair", "args": hush_mo["args"],
                 "label": "Hush the scandal", "enabled": True, "why_not": "", "armed": True},
            ]
            native["choices"] = choices
            native["_decree_choices"] = choices
        elif kind == "border_raid" and native["kind"] == "banditry" and native.get("motion"):
            cty = str(meta.get("county_id") or (native["motion"].get("args") or {}).get("county_id") or "")
            patrol_mo = {"id": "patrol_road", "kind": "patrol_road",
                         "args": {"county_id": cty, "patrol": 1}}
            ret_mo = {"id": "raise_retinue", "kind": "raise_retinue", "args": {"by": 1}}
            native["ref"]["motions"] = [patrol_mo, ret_mo]
            choices = [
                {"id": "patrol_road", "kind": "patrol_road", "args": patrol_mo["args"],
                 "label": "Send sworn men to patrol the roads", "enabled": True, "why_not": ""},
                {"id": "raise_retinue", "kind": "raise_retinue", "args": ret_mo["args"],
                 "label": "Raise another sworn man for the hall", "enabled": True, "why_not": ""},
            ]
            native["choices"] = choices
            native["_decree_choices"] = choices
        elif native["source"] == "petition" and native.get("kind") == "petition":
            pref = native.get("ref") or {}
            pid_pet = str(pref.get("petition_id") or native["id"])
            p_name = str(pref.get("name") or "the petitioner")
            p_ask = str(pref.get("ask") or "the petition")
            m_grant = {"id": "grant", "kind": "answer_petition",
                       "args": {"petition_id": pid_pet, "choice": "grant",
                                "name": p_name, "ask": p_ask}}
            m_refuse = {"id": "refuse", "kind": "answer_petition",
                        "args": {"petition_id": pid_pet, "choice": "refuse",
                                 "name": p_name, "ask": p_ask}}
            native["ref"]["motions"] = [m_grant, m_refuse]
            if not native.get("motion"):
                native["motion"] = {"kind": m_grant["kind"], "args": dict(m_grant["args"])}
            choices = [
                {"id": "grant", "kind": "answer_petition", "args": m_grant["args"],
                 "label": VERB_LABELS["grant"], "enabled": True, "why_not": "", "armed": True},
                {"id": "refuse", "kind": "answer_petition", "args": m_refuse["args"],
                 "label": VERB_LABELS["refuse"], "enabled": True, "why_not": "", "armed": True},
            ]
            native["choices"] = choices
        return []

    # Build first-class Urgent Matter card for hooks without an active native card
    motions_spec = []
    choices = []
    cost_line = "Unanswered, the matter hangs over the hall and divides the council."
    glyph = "seal"

    if kind == "feud" and len(cast_ids) >= 2:
        glyph = "scales"
        a_id, b_id = cast_ids[0], cast_ids[1]
        a_nm = str(meta.get("a_name") or _name_of(conn, a_id) or "the first officer")
        b_nm = str(meta.get("b_name") or _name_of(conn, b_id) or "the second officer")
        sa = str(meta.get("a_seat") or "officer")
        sb = str(meta.get("b_seat") or "officer")
        off_a = _dismissible_office(sa)
        off_b = _dismissible_office(sb)
        m_rec = {"id": "reconcile_officers", "kind": "reconcile_officers",
                 "args": {"a_id": a_id, "b_id": b_id, "a_name": a_nm, "b_name": b_nm}}
        motions_spec = [m_rec]
        choices = [
            {"id": "reconcile_officers", "kind": m_rec["kind"], "args": m_rec["args"],
             "label": f"Command {a_nm} and {b_nm} to reconcile", "enabled": True, "why_not": "", "armed": True},
        ]
        if off_a:
            m_da = {"id": "dismiss_a", "kind": "dismiss_officer",
                    "args": {"office": off_a, "name": a_nm}}
            motions_spec.append(m_da)
            choices.append({
                "id": "dismiss_a", "kind": m_da["kind"], "args": m_da["args"],
                "label": f"Dismiss {a_nm} as {sa}", "enabled": True, "why_not": "", "armed": True,
            })
        if off_b:
            m_db = {"id": "dismiss_b", "kind": "dismiss_officer",
                    "args": {"office": off_b, "name": b_nm}}
            motions_spec.append(m_db)
            choices.append({
                "id": "dismiss_b", "kind": m_db["kind"], "args": m_db["args"],
                "label": f"Dismiss {b_nm} as {sb}", "enabled": True, "why_not": "", "armed": True,
            })
        if "steward" in (off_a, off_b):
            m_aud = {"id": "audit", "kind": "audit", "args": _audit_args(conn, pid)}
            motions_spec.append(m_aud)
            choices.append({
                "id": "audit", "kind": "audit", "args": m_aud["args"],
                "label": "Order an audit of the accounts", "enabled": True, "why_not": "",
            })
        cost_line = f"Unsettled, the feud between {a_nm} and {b_nm} poisons every division at the board."

    elif kind == "father_bastard" and cast_ids:
        glyph = "crown"
        cid_b = cast_ids[0]
        b_nm = str(meta.get("bastard_name") or _name_of(conn, cid_b) or "the claimant")
        father_id = str(meta.get("father_id") or "")
        hush_d = int(meta.get("hush_pence") or 240)
        m_hush = {"id": "hush_bastard", "kind": "hush_bastard",
                  "args": {"cid": cid_b, "name": b_nm, "pence": hush_d}}
        m_leg = {"id": "legitimise_bastard", "kind": "legitimise_bastard",
                 "args": {"cid": cid_b, "name": b_nm, "father_id": father_id}}
        m_deny = {"id": "deny_bastard", "kind": "deny_bastard",
                  "args": {"cid": cid_b, "name": b_nm}}
        motions_spec = [m_hush, m_leg, m_deny]
        choices = [
            {"id": "hush_bastard", "kind": m_hush["kind"], "args": m_hush["args"],
             "label": f"Hide & hush ({_fmt_coin(hush_d)})", "enabled": True, "why_not": "", "armed": True},
            {"id": "legitimise_bastard", "kind": m_leg["kind"], "args": m_leg["args"],
             "label": f"Acknowledge & legitimise {b_nm}", "enabled": True, "why_not": "", "armed": True},
            {"id": "deny_bastard", "kind": m_deny["kind"], "args": m_deny["args"],
             "label": f"Deny {b_nm} & cast out", "enabled": True, "why_not": "", "armed": True},
        ]
        cost_line = f"Unanswered, rumours of {b_nm}'s claim spread through the court."

    elif kind == "exposed":
        glyph = "seal"
        a_id = cast_ids[0] if len(cast_ids) >= 1 else ""
        b_id = cast_ids[1] if len(cast_ids) >= 2 else ""
        a_nm = str(meta.get("a_name") or (_name_of(conn, a_id) if a_id else ""))
        b_nm = str(meta.get("b_name") or (_name_of(conn, b_id) if b_id else ""))
        m_hush = {"id": "hush_affair", "kind": "hush_affair",
                  "args": {"a_id": a_id, "b_id": b_id, "a_name": a_nm, "b_name": b_nm,
                           "deed_id": deed_ids[0] if deed_ids else ""}}
        motions_spec = [m_hush]
        choices = [
            {"id": "hush_affair", "kind": "hush_affair", "args": m_hush["args"],
             "label": "Hush the scandal", "enabled": True, "why_not": "", "armed": True},
        ]
        seen_dis = set()
        for s_key, nm_val in (("a_seat", a_nm), ("b_seat", b_nm)):
            st_seat = str(meta.get(s_key) or "").strip()
            off = _dismissible_office(st_seat)
            if off and off not in seen_dis:
                seen_dis.add(off)
                m_dis = {"id": f"dismiss_{off}", "kind": "dismiss_officer",
                         "args": {"office": off, "name": nm_val}}
                motions_spec.append(m_dis)
                choices.append({
                    "id": m_dis["id"], "kind": "dismiss_officer", "args": m_dis["args"],
                    "label": f"Dismiss {nm_val} as {st_seat}", "enabled": True, "why_not": "", "armed": True,
                })
        cost_line = "Unanswered, the hall's whispers deepen into open scandal."

    elif kind == "wreck_or_cargo":
        glyph = "coin"
        if meta.get("variant") == "wreck":
            wid = str(meta.get("wreck_id") or "")
            if wid:
                m_cl = {"id": "econ_claim_wreck", "kind": "econ_claim_wreck",
                        "args": {"wreck_id": wid}}
                m_rt = {"id": "econ_return_wreck", "kind": "econ_return_wreck",
                        "args": {"wreck_id": wid}}
                motions_spec = [m_cl, m_rt]
                choices = [
                    {"id": "econ_claim_wreck", "kind": m_cl["kind"], "args": m_cl["args"],
                     "label": "Claim the wrecked cargo for the hall", "enabled": True, "why_not": "", "armed": True},
                    {"id": "econ_return_wreck", "kind": m_rt["kind"], "args": m_rt["args"],
                     "label": "Restore the wrecked cargo to its merchants", "enabled": True, "why_not": ""},
                ]
                cost_line = "Unanswered, the salvaged cargo vanishes off the shingle."
        else:
            oid = str(meta.get("offer_id") or "")
            cty_id = str(meta.get("county_id") or "")
            cty_nm = str(meta.get("county_name") or "the county")
            good = str(meta.get("good") or "grain_sack")
            units = int(float(meta.get("units") or 16))
            unit_d = int(meta.get("unit_d") or 0)
            if unit_d <= 0:
                try:
                    from db import cogs as _cogs
                    unit_d = max(1, int(_cogs._lifeline_unit_d(good)))
                except Exception:
                    unit_d = 20
            m_buy = {"id": "buy_cargo", "kind": "buy_cargo",
                     "args": {"offer_id": oid, "county_id": cty_id, "county_name": cty_nm,
                              "good": good, "units": units, "unit_d": unit_d, "refuse": False}}
            m_ref = {"id": "refuse_cargo", "kind": "buy_cargo",
                     "args": {"offer_id": oid, "county_id": cty_id, "county_name": cty_nm,
                              "refuse": True}}
            motions_spec = [m_buy, m_ref]
            choices = [
                {"id": "buy_cargo", "kind": "buy_cargo", "args": m_buy["args"],
                 "label": f"Buy winter stores ({_fmt_coin(units * unit_d)})",
                 "enabled": True, "why_not": "", "armed": True},
                {"id": "refuse_cargo", "kind": "buy_cargo", "args": m_ref["args"],
                 "label": "Turn the merchant away", "enabled": True, "why_not": ""},
            ]
            cost_line = "Unanswered, the merchant sails on to another port."

    elif kind == "border_raid":
        glyph = "sword"
        cty_id = str(meta.get("county_id") or "")
        m_pat = {"id": "patrol_road", "kind": "patrol_road",
                 "args": {"county_id": cty_id, "patrol": 1}}
        m_ret = {"id": "raise_retinue", "kind": "raise_retinue", "args": {"by": 1}}
        motions_spec = [m_pat, m_ret]
        choices = [
            {"id": "patrol_road", "kind": "patrol_road", "args": m_pat["args"],
             "label": "Send sworn men to patrol the roads", "enabled": True, "why_not": ""},
            {"id": "raise_retinue", "kind": "raise_retinue", "args": m_ret["args"],
             "label": "Raise another sworn man for the hall", "enabled": True, "why_not": ""},
        ]
        cost_line = "Unanswered, the roads remain unsafe and unrest climbs."

    elif kind == "steward_skim":
        glyph = "scales"
        st_nm = str(meta.get("steward_name") or (_name_of(conn, cast_ids[0]) if cast_ids else "the steward"))
        m_dis = {"id": "dismiss_officer", "kind": "dismiss_officer",
                 "args": {"office": "steward", "name": st_nm}}
        m_aud = {"id": "audit", "kind": "audit", "args": _audit_args(conn, pid)}
        motions_spec = [m_dis, m_aud]
        choices = [
            {"id": "dismiss_officer", "kind": "dismiss_officer", "args": m_dis["args"],
             "label": f"Dismiss {st_nm} as Steward", "enabled": True, "why_not": "", "armed": True},
            {"id": "audit", "kind": "audit", "args": m_aud["args"],
             "label": "Order a formal audit of the accounts", "enabled": True, "why_not": ""},
        ]
        cost_line = "Unanswered, coin keeps leaking from the chest."

    if not motions_spec:
        return []

    first_mo = {"kind": motions_spec[0]["kind"], "args": dict(motions_spec[0].get("args") or {})}
    card = _matter(
        f"opening:{kind}", f"opening_{kind}", "opening", hook_line,
        about=cast_ids, title_id=title_id, raised_day=today, due_day=due,
        cost=cost_line, motion=first_mo,
        ref={"opening_hook": True, "opening_kind": kind, "motions": motions_spec,
             "deed_ids": deed_ids, "meta": meta, "opening_facts": facts},
        glyph=glyph, source_label="Before your council", lede=lede,
        decree=(True, ""),
    )
    card["band"] = "week"
    card["choices"] = choices
    card["_decree_choices"] = choices
    return [card]


_OPENING_WORKS_CACHE = [None]


def _opening_works_sig(conn, pid, today, rec, st_cid, st_nm):
    """Exact state signature for `_adapt_opening_works` so pulse #1 doesn't run
    `opening_works.facts` + `work_alternatives_line` twice (between
    `council_session._opening_works_matter` and `matters.pulse_summary`) while
    never serving stale data after any work/gold/finance/econ/steward/day change."""
    try:
        import hashlib
        import kuzu_stmt_cache as _ksc
        from db import econ as _ec_ow, foreman as _fm_ow, opening_works as _ow
        if not _ksc._installed[0]:
            return None
        sc = (getattr(conn, "__dict__", None) or {}).get("_sov_stmt_cache")
        if sc is not None and sc.tx is not None:
            return None
        if _ec_ow.live_get(conn, "fin") is not None or _ec_ow.live_get(conn, "econ") is not None:
            return None
        have_d, top_tid = _ow.chest(conn, pid, rec.get("title_id") or "", rec.get("county_id") or "")
        r = _rows(conn, "MATCH (g:GameState) RETURN g.finance_state, g.econ_state")
        fin_s, econ_s = (str(r[0][0] or ""), str(r[0][1] or "")) if r else ("", "")
        rec_t = tuple(sorted((str(k), v) for k, v in rec.items()))
        return (id(conn), pid, today, _EPOCH, _ksc.loc_blob_gen(), rec_t, st_cid, st_nm,
                have_d, top_tid, int(_fm_ow.skill_of(conn, pid) or 0),
                hashlib.blake2b(fin_s.encode("utf-8"), digest_size=16).digest(),
                hashlib.blake2b(econ_s.encode("utf-8"), digest_size=16).digest())
    except Exception:
        return None


def _adapt_opening_works(conn, pid, ctx):
    """Crime-flow W1: the steward's Day-1 proposal to build (db/opening_works.py),
    the steward_ask card's own shape (decree / table / hand it to the Steward /
    defer), Urgent, led by Before You. Stamped the first time it is asked on
    Day 1; clears by itself once the work is under way or built."""
    from db import opening_works as _ow
    from db import finance_matters as fmat
    from db import council_session as cs
    today = int(ctx.get("today") or 0)
    try:
        _ow.ensure(conn, pid, today)
    except Exception as exc:
        print(f"[matters] opening works stamp skipped: {exc}")
    rec = _ow.live(conn, pid)
    if not rec:
        return []
    st_cid, _st_nm = _ow.steward(conn, pid)
    sig = _opening_works_sig(conn, pid, today, rec, st_cid, _st_nm)
    if sig is not None:
        _ow_hit = _OPENING_WORKS_CACHE[0]
        if _ow_hit is not None and _ow_hit[0] == sig:
            return copy.deepcopy(_ow_hit[1])
    st = _ow.status(conn, pid, rec)
    if st is None:
        return []
    if st["short"]:
        return _opening_works_short(conn, pid, ctx, rec, st, st_cid)
    mot = _ow.motion(rec)
    blobs = {}
    try:
        blobs = cs.fiscal_blobs(conn, rec["title_id"])
    except Exception as exc:
        print(f"[matters] opening works blobs skipped: {exc}")
    line = fmat._goal_line("the steward", mot, blobs)
    facts = _ow.facts(conn, pid, rec)
    card = _matter(
        _ow.MATTER_ID, "steward_ask", "finance", line,
        about=[st_cid] if st_cid else [], proposer_cid=st_cid,
        title_id=rec["title_id"], raised_day=int(rec.get("day") or today),
        motion=mot,
        ref={"opening_hook": True, "opening_works": True, "opening_kind": "works",
             "fiscal_key": "steward_ask", "qualified_key": "steward_ask",
             "opening_facts": facts},
        glyph="coin", lede=" ".join(facts) or (_cap(line) + "."),
        decree=(True, ""))
    card["band"] = "week"
    out = [card]
    if sig is not None:
        _OPENING_WORKS_CACHE[0] = (sig, copy.deepcopy(out))
    return out


def _opening_works_short(conn, pid, ctx, rec, st, st_cid):
    """Crime-flow B3 (user 12-01): the Day-1 backup when the chest cannot meet
    the work's first instalment - the steward asks how the coin is to be found.
    Same id and kind as the building proposal; its choices are ONLY the real
    levers open now (opening_works.levers), each its own motion with its cost
    in the label. Once a lever has brought the coin, the next build finds the
    work startable and the card is the building proposal again."""
    from db import opening_works as _ow
    from db import finance_model as fm
    from db import finance_matters as fmat
    from db import council_session as cs
    today = int(ctx.get("today") or 0)
    facts = _ow.facts(conn, pid, rec)
    if rec.get("key"):
        blobs = {}
        try:
            blobs = cs.fiscal_blobs(conn, rec["title_id"])
        except Exception as exc:
            print(f"[matters] opening works blobs skipped: {exc}")
        county = fmat._name(blobs.get(rec.get("county_id"))) if blobs else "the county"
        what = fmat.work_phrase(_ow.motion(rec)["args"], county)
        line = (f"the steward's word that the chest is {fm.fmt_lsd(st['short_d'])} short of the "
                f"first instalment for {what}")
    else:
        line = "the steward's question of how the chest is to be filled"
    levers = st["levers"]
    if not levers and not rec.get("key"):
        return []                  # nothing to begin and nothing to do: no card
    motions = [{"id": lv["id"], "kind": lv["kind"], "args": dict(lv["args"])} for lv in levers]
    choices = [{"id": lv["id"], "kind": lv["kind"], "args": dict(lv["args"]),
                "label": lv["label"], "enabled": True, "why_not": ""} for lv in levers]
    first = ({"kind": motions[0]["kind"], "args": dict(motions[0]["args"])} if motions else None)
    ref = {"opening_hook": True, "opening_works": True, "opening_kind": "works",
           "opening_short": True, "fiscal_key": "steward_ask", "qualified_key": "steward_ask",
           "opening_facts": facts}
    if motions:
        ref["motions"] = motions
    card = _matter(
        _ow.MATTER_ID, "steward_ask", "finance", line,
        about=[st_cid] if st_cid else [], proposer_cid=st_cid,
        title_id=rec.get("title_id") or "", raised_day=int(rec.get("day") or today),
        motion=first, ref=ref, glyph="coin",
        lede=" ".join(facts) or (_cap(line) + "."),
        decree=(bool(first), "" if first else "No lender has coin to lend, and no levy or "
                                              "saving is open just now."),
        table_why=None if first else "No lever is open just now.")
    card["band"] = "week"
    if choices:
        card["choices"] = choices
        card["_decree_choices"] = choices
        card["_table_choices"] = choices
    return [card]


def _adapt_opening_hook(conn, pid, ctx):
    """The opening's cards: the Day-1 works proposal, then the hook (dark until
    its discoverer's walk-up surfaces it, opening_hook.issue_surfaced_day)."""
    out = []
    try:
        out.extend(_adapt_opening_works(conn, pid, ctx))
    except Exception as exc:
        print(f"[matters] opening works card skipped: {exc}")
    return out + list(_adapt_opening_hook_kind(conn, pid, ctx) or [])


def _adapt_raid_rebuilds(conn, pid, ctx):
    """Burnt houses in the lord's towns/villages awaiting timber (db/raid_burn.py):
    one docket card per affected place with un-ruled burnt plots."""
    if not pid:
        return []
    from db import econ, manpower, raid_burn, town_growth as tg, town_plots
    tids = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE t.tier = 'Count' RETURN t.id ORDER BY t.id", {"p": pid})]
    counties = {cid: tid for tid in tids if (cid := manpower.county_of_title(conn, tid))}
    if not counties:
        return []
    rows = _rows(
        conn, "MATCH (c:LocationNode)-[:CONTAINS]->(s:LocationNode) "
        "WHERE c.id IN $cs AND s.type IN ['Settlement', 'Village'] "
        "RETURN c.id, s.id, s.name, s.blob ORDER BY s.id", {"cs": sorted(counties)})
    econ_st, out, seen = None, [], set()
    for cid, sid, sname, raw in rows:
        if not sid or sid in seen or not raw or f'"{tg.BLOB_REBUILD}"' not in raw:
            continue
        seen.add(sid)
        with town_plots._guard():
            all_pending = raid_burn.pending_timber(conn, sid)
        waiting = [p for p in all_pending if not p.get("ruling")]
        if not waiting:
            continue
        if econ_st is None:
            econ_st = econ.load(conn)
        stock = raid_burn._timber_stock(econ_st, cid)
        houses = len(waiting)
        souls = sum(int(p.get("souls") or 0) for p in waiting)
        gaps = [max(0.0, float(p.get("need") or 0.0) - float(p.get("have") or 0.0)) for p in waiting]
        # raid_burn._grant_into iterates all un-timbered plots in sorted plot order and stops at the first shortfall.
        first_gap = max(0.0, float(all_pending[0].get("need") or 0.0) - float(all_pending[0].get("have") or 0.0))
        need, can_grant = round(sum(gaps), 2), stock + 1e-9 >= first_gap
        place = str(sname or sid)
        h_txt = "1 burnt house" if houses == 1 else f"{houses} burnt houses"
        s_txt = f" ({souls} souls)" if souls else ""
        try:
            rb = (json.loads(raw).get(tg.BLOB_REBUILD) or {})
        except Exception:
            rb = {}
        starts = [int((rb.get(str(p["plot"])) or {}).get("start") or 0) for p in waiting]
        raised = min((d for d in starts if d > 0), default=ctx["today"])
        verbs = [("grant_timber", can_grant,
                  "" if can_grant else "Your county stores do not hold enough timber yet.", {"armed": True}),
                 ("refuse_timber", True, "", {"armed": True})]
        m = _matter(
            f"rebuild:{sid}", "raid_rebuild", "rebuild", f"Grant timber for {h_txt} in {place}",
            title_id=counties.get(cid, ctx["title_id"]), raised_day=raised, due_day=0,
            cost="Refusing leaves them to rebuild slowly and stirs unrest in the county.",
            ref={"settlement_id": sid, "place_name": place, "county_id": cid,
                 "houses": houses, "need": need, "stock": stock},
            glyph="coin", source_label="Rebuilding",
            lede=(f"Raiders left {h_txt}{s_txt} in {place} awaiting timber to rebuild "
                  f"({need:g} loads needed; {stock:g} in county stores)."),
            decree="none", table_why="Granting timber from your county stores is yours alone to decide.",
            extra_verbs=verbs)
        m["band"] = "week"
        out.append(m)
    return out


_THREAT_SIGNS = {"chest": "filling their war chest", "drill": "drilling their levies",
                 "companies": "hiring companies", "envoys": "seeking allies", "arms_bought": "buying arms"}


def _adapt_war_council(conn, pid, ctx):
    if not pid: return []
    from db import finance_engine as fe, finance_military as fm, host_orders as ho, poi_reports as pr, purse, sites, war_engine as we, war_leaguer as wl
    today = int(ctx["today"] or 0)
    resolved, open_ids, out = (load_matters_state(conn).get("war_resolved") or {}), {m["id"] for m in ctx["matters"]}, []
    want = lambda mid: mid not in open_ids and int(resolved.get(mid) or 0) <= today
    def _wcard(mid, kind, line, lede, cost, ref, verbs, *, tid="", day=0, glyph="sword"):
        open_ids.add(mid)
        m = _matter(mid, kind, "military", line, title_id=tid or ctx["title_id"], raised_day=day or today, cost=cost, ref=ref, glyph=glyph, source_label="The war council", lede=lede, decree="none", table_why="War orders are yours to command directly.", extra_verbs=verbs)
        m["band"] = "week"; out.append(m)
    try:
        from db import war_warning as _ww
        threats = _ww.active_threat_matters(conn, pid, today) or []
    except ImportError:
        threats = []
    except Exception as exc:
        print(f"[matters] war_threat_warning skipped: {exc}"); threats = []
    for t in threats:
        atop = str(t.get("attacker_top") or "")
        if not atop or not want(mid := f"war_threat_warning:{atop}"): continue
        aname, lvl = str(t.get("attacker_name") or atop), str(t.get("level") or "signs")
        tname, trel = str(t.get("target_name") or ""), str(t.get("target_rel") or "")
        signs, cw = [str(x) for x in (t.get("signs") or []) if x], str(t.get("cause_word") or "")
        line = (f"{aname} is preparing war upon {'your lands' if trel in ('self', 'you') or not tname else tname}"
                if lvl == "sure" else f"War preparations reported in {aname}")
        stxt = ", ".join(_THREAT_SIGNS.get(s, s) for s in signs)
        lede = ((f"Cause: {cw}. " if cw else "") + (f"Signs: {stxt}." if stxt else "Their banners are making ready."))
        can_w = bool(lvl == "sure" and t.get("can_warn"))
        why_w = "" if can_w else (str(t.get("warn_why") or "") or ("Firm word of their aim is needed before sending a warning." if lvl != "sure" else "A warning cannot be sent now."))
        _wcard(mid, "war_threat_warning", line, lede, "Left unanswered, their banners may cross the border before your walls are ready.",
               {"attacker_top": atop, "attacker_name": aname, "attacker_ruler_id": str(t.get("attacker_ruler_id") or ""),
                "attacker_ruler_name": str(t.get("attacker_ruler_name") or ""), "level": lvl,
                "target_top": str(t.get("target_top") or ""), "target_name": tname, "target_rel": trel,
                "signs": signs, "cause_word": cw, "source": str(t.get("source") or ""), "warning_out": t.get("warning_out")},
               [("war_warn_rival", can_w, why_w, {"armed": True}), ("war_prep_defence", True, "", {}), ("dismiss_threat", True, "", {})])
    my_wars = [(w, s) for w in we.active_wars(conn) if w.get("status") in ("herald", "raging") and (s := we.player_war_side(conn, w))]
    if not my_wars: return out
    ptitles, econ_st = set(we._player_and_titles(conn)[1] or ()), pr._econ_ro(conn)
    pforts, held_c = {f for t in ptitles if (f := we._county_fort(conn, t))}, set(sites.counties_held(conn, pid))
    border_c = ({str(r[0]) for r in we._rows(conn, "MATCH (c:LocationNode)-[:BORDERS]-(a:LocationNode) WHERE c.id IN $ids AND a.type = 'County' RETURN DISTINCT a.id", {"ids": sorted(held_c)})} - held_c) if held_c else set()
    for w, side in my_wars:
        wid, det, bel = w["id"], we._det(w.get("detail")), we._player_belligerent(conn, w)
        sg, hosts = det.get("siege") or {}, we._hosts_of(conn, wid) or {}
        my_h, foe_side = hosts.get(side), ("defender" if side == "attacker" else "attacker")
        fh = hosts.get(foe_side)
        if sg.get("invest_day") and not sg.get("fallen_day") and (sg.get("target_title") in ptitles or w.get("goal_title") in ptitles or sg.get("target_loc") in pforts) and want(mid := f"war_siege_home:{wid}:{sg.get('target_loc') or sg.get('target_title') or w['goal_title']}"):
            place, can_rel = we._strip(sg.get("target_name") or det.get("goal_name") or "your holding"), bool(bel == "defender" and my_h and my_h.get("state") != "disbanded" and int(my_h.get("banners") or 0) > 0)
            _wcard(mid, "war_siege_home", f"Siege at {place}: relief or parley", f"Enemy banners sit before {place}.", "Unrelieved, the walls fall to storm or hunger.", {"war_id": wid, "place": place}, [("war_relieve", can_rel, "" if can_rel else "No defending host stands ready to march.", {"armed": True}), ("war_herald", True, "", {"armed": True})], day=int(sg.get("invest_day") or today))
        if fh and fh.get("state") in ("camped", "marching", "besieging") and int(fh.get("banners") or 0) > 0:
            f_cid, oa = str(ho.host_county_live(conn, fh, day_ord=today) or ""), ho.effective_order(fh, today)
            near = bool(f_cid and (f_cid in held_c or f_cid in border_c))
            marching_at_us = (fh.get("state") in ("marching", "besieging")
                              and (oa.get("target_title") in ptitles or oa.get("target_loc") in pforts
                                   or (foe_side == "attacker" and w.get("goal_title") in ptitles)))
            if near or marching_at_us:
                f_loc, foe_nm, src_rep = str(fh.get("loc_id") or we._fort_in_county(conn, f_cid) or f_cid), we._strip(det.get("atk_name" if foe_side == "attacker" else "def_name") or "the enemy"), ("marshal" if (f_cid and f_cid in held_c) else "scout")
                if ctx.get("write") and not ctx.get("light"):
                    try: pr.record_war_sighting(conn, pid, f_loc, src_rep, "host", f"Host of {foe_nm} sighted {'in your county' if src_rep == 'marshal' else 'approaching your realm'}.", day_ord=today, war_id=wid, county_id=f_cid, label=f"Host of {foe_nm}", status="contested", extra={"host_id": fh["id"]})
                    except Exception: pass
                if want(mid := f"war_host_approach:{wid}:{fh['id']}"):
                    can_h = bool(bel == side and my_h and my_h.get("state") != "disbanded")
                    _wcard(mid, "war_host_approach", f"Hostile host of {foe_nm} approaching", f"Scouts report the host of {foe_nm} moving against your lands.", "Unprepared walls invite a swift siege.", {"war_id": wid, "host_id": fh["id"], "loc_id": f_loc, "county_id": f_cid, "source": src_rep, "foe": foe_nm}, [("war_muster_defence", True, "", {"armed": True}), ("war_hold_defensive", can_h, "" if can_h else "No field host stands under your command.", {"armed": True})])
        if my_h and my_h.get("state") in ("camped", "marching", "besieging") and int(my_h.get("banners") or 0) > 0:
            low = (int(((econ_st.get("hosts") or {}).get(my_h["id"]) or {}).get("hungry_weeks") or 0) > 0 or (my_h.get("state") == "besieging" and sg.get("invest_day") and not sg.get("fallen_day") and int(sg.get("camp_food_pd") or 0) < max(1, int(my_h.get("banners") or 1)) * 3))
            if low and not any(isinstance(c, dict) and c.get("war_id") == wid for c in (econ_st.get("supply_carts") or {}).values()) and want(mid := f"war_host_supply:{wid}:{my_h['id']}"):
                can_s, s_why, _ = wl.supply_camp_status(conn, w, my_h, sg, today, econ_st=econ_st)
                _wcard(mid, "war_host_supply", "Friendly host short on supplies in the field", "Your host in the field is running short of grain and ale.", "Hungry banners lose morale and melt away.", {"war_id": wid, "host_id": my_h["id"], "side": side}, [("war_send_supply", can_s, "" if can_s else s_why, {"armed": True}), ("war_recall_host", bel == side, "" if bel == side else "Only the war leader may recall the host.", {"armed": True})])
    fst = fe._load_state(conn)
    for tid in sorted(ptitles):
        if not (comps := [c for c in fm._companies(fst, tid) if int(c.get("size") or 0) > 0]): continue
        bill = sum(fm.company_wage(c, fm._company_has_stables(conn, tid, c)) for c in comps)
        tg = int(purse.balance(conn, (purse.TITLE, tid)))
        if tg < bill and want(mid := f"war_chest_empty:{tid}"):
            need, pg = max(1, bill - tg), int(purse.balance(conn, (purse.CHAR, pid)))
            _wcard(mid, "war_chest_empty", f"War chest too low for active companies ({tg}d/{bill}d)", f"The county chest holds {tg}d against {bill}d in monthly company wages.", "Unpaid companies fall into arrears and desert.", {"title_id": tid, "need": need, "company_id": comps[-1].get("id", "")}, [("war_fund_chest", pg >= need, "" if pg >= need else "Your privy purse cannot cover the shortfall.", {"armed": True}), ("war_disband_company", True, "", {"armed": True})], tid=tid, glyph="coin")
    return out

def _act_war_council(conn, pid, m, verb, today):
    from db import dungeon, finance_military as fm, host_orders as ho, poi_reports as pr, purse, siege_parley, war_engine as we, war_leaguer as wl
    if pid and dungeon.edge_of(conn, pid):
        return _fail("You cannot issue war council orders while held captive.")
    ref, mid = (m.get("ref") or {}), m["id"]; wid = str(ref.get("war_id") or "")
    def _cool(days):
        ms = load_matters_state(conn); ms["war_resolved"] = {**(ms.get("war_resolved") or {}), mid: int(today) + int(days)}; save_matters_state(conn, ms); bump_epoch()
    if verb in ("war_relieve", "war_hold_defensive"):
        r = ho.issue(conn, wid, "relieve" if verb == "war_relieve" else "hold", stance="avoid" if verb == "war_hold_defensive" else None, force_immediate=True)
        if not r.get("ok"): return _fail(r.get("reason") or "Could not issue host order.")
        _cool(7); return {"ok": True, "reason": "", "lines": [r.get("line") or "Orders sent to your host."]}
    if verb == "war_herald":
        r = siege_parley.send_siege_herald(conn, pid, wid, "request_parley")
        if not r.get("ok"): return _fail(r.get("reason") or "The herald could not reach the lines.")
        _cool(1); return {"ok": True, "reason": "", "lines": [r.get("line") or "A white-flag herald rides to the lines."]}
    if verb == "war_muster_defence":
        if ref.get("loc_id") or ref.get("county_id"): pr.record_war_sighting(conn, pid, ref.get("loc_id") or ref.get("county_id"), ref.get("source") or "marshal", "host", f"Host of {ref.get('foe') or 'the enemy'} tracked against your lands.", day_ord=today, war_id=wid, county_id=ref.get("county_id") or "", status="contested", extra={"host_id": ref.get("host_id") or ""})
        if (war := next((w for w in we.active_wars(conn) if w["id"] == wid), None)):
            det = we._det(war.get("detail"))
            if not det.get("siege"): det.setdefault("leaguer_prep", {})["levy_in"] = {"day": today}; wl._set_det(conn, war, det)
            elif we._player_belligerent(conn, war): ho.issue(conn, wid, "hold", stance="seek", force_immediate=True)
        _cool(7); return {"ok": True, "reason": "", "lines": ["The levies are called inside the walls and watches doubled."]}
    if verb in ("war_send_supply", "war_recall_host"):
        if not (war := next((w for w in we.active_wars(conn) if w["id"] == wid), None)): return _fail("That war is no longer raging.")
        if verb == "war_send_supply":
            det = we._det(war.get("detail")); sg = det.get("siege") or {}
            rec, why = wl.dispatch_player_supply_cart(conn, war, (we._hosts_of(conn, wid) or {}).get(ref.get("side") or "attacker"), sg, today)
            if not rec: return _fail(why or "Could not dispatch a supply train.")
            if sg.get("invest_day"): det["siege"] = sg; wl._set_det(conn, war, det)
            bump_epoch(); return {"ok": True, "reason": "", "lines": [f"Supply train dispatched ({rec['grain_sacks']:g} grain, {rec['ale_casks']:g} ale)."]}
        r = ho.issue(conn, wid, "withdraw", force_immediate=True)
        if not r.get("ok"): return _fail(r.get("reason") or "Could not recall the host.")
        if we._player_belligerent(conn, war) == "attacker": we._lift_siege(conn, war, today)
        _cool(7); return {"ok": True, "reason": "", "lines": [r.get("line") or "Your host is recalled home."]}
    if verb == "war_fund_chest":
        tid, need = str(ref.get("title_id") or ""), max(1, int(ref.get("need") or 0))
        if (moved := purse.transfer(conn, (purse.CHAR, pid), (purse.TITLE, tid), need, why="war_chest_funding")) < need: return _fail("Your privy purse cannot cover the shortfall.")
        bump_epoch(); return {"ok": True, "reason": "", "lines": [f"Transferred {moved}d from your privy purse into the war chest."]}
    if verb == "war_disband_company":
        r = fm.disband_company(conn, pid, str(ref.get("title_id") or ""), str(ref.get("company_id") or ""))
        if not r.get("ok"): return _fail(r.get("line") or "Could not disband the company.")
        bump_epoch(); return {"ok": True, "reason": "", "lines": [r.get("line") or "Company disbanded."]}
    if verb == "war_warn_rival":
        from db import regency
        if regency.under_regency(conn, pid): return _fail("The regent holds the seal.")
        try:
            from db import war_warning as _ww
        except ImportError:
            return _fail("Warnings cannot be sent yet.")
        r = _ww.send_warning(conn, pid, str(ref.get("attacker_top") or ""), "letter", today)
        if not r.get("ok"): return _fail(str(r.get("msg") or r.get("reason") or "Could not send a warning."))
        _cool(30); return {"ok": True, "reason": "", "lines": [str(r.get("msg") or f"A formal warning rides to {ref.get('attacker_name') or 'their court'}.")]}
    if verb == "war_prep_defence":
        _cool(30); return {"ok": True, "reason": "", "lines": [f"Border watches are doubled and your garrison stands alert against {ref.get('attacker_name') or 'their host'}."]}
    if verb == "dismiss_threat":
        _cool(30); return {"ok": True, "reason": "", "lines": ["The report is set aside for now."]}
    return _fail("That cannot be done with this matter.")


def _adapt_council_check(conn, pid, ctx):
    out, now_m = [], _now_abs_of(conn)
    for eid, abs_min, rname, raw in _rows(conn, "MATCH (e:EventNode) WHERE e.type = 'council_sitting' AND e.state = 'scheduled' RETURN e.id, e.abs_minute, e.room_name, e.detail ORDER BY e.abs_minute, e.id"):
        ec = (json.loads(raw or "{}") if raw else {}).get("empty_check")
        if not isinstance(ec, dict) or ec.get("state") != "pending" or int(abs_min or 0) <= now_m: continue
        from db import council_session as cs
        d_ord = int(abs_min) // 1440
        m = _matter(f"council_check:{eid}", "council_check", "council_check", f"Empty council sitting on {_date_words(d_ord)} {cs.clock_words(abs_min)}", title_id=ctx["title_id"], raised_day=int(ec.get("asked_abs") or now_m) // 1440, due_day=d_ord, cost="Left unanswered, the sitting remains on the calendar as called.", ref={"ev_id": eid, "room_name": rname or "", "letter_id": ec.get("letter_id") or ""}, about=[ec["by"]] if ec.get("by") else [], proposer_cid=ec.get("by") or "", glyph="seal", source_label="The council", lede="No actionable business or fresh officer reports stand on the agenda; the chancellor asks whether to stand the sitting down.", decree="none", table_why="Whether to hold or stand down the sitting is yours to say.", extra_verbs=[("cancel_sitting", True, "", {}), ("hold_sitting", True, "", {})])
        m["band"] = "week"; out.append(m)
    return out

def _adapt_strategic_motions(conn, pid, ctx):
    if not pid: return []
    today, resolved, out, threats = int(ctx["today"] or 0), (load_matters_state(conn).get("strategic_resolved") or {}), [], []
    want = lambda mid: int(resolved.get(mid) or 0) <= today
    scard = lambda mid, k, ln, ld, mo, gl, tid="": out.append(_matter(mid, k, "strategic", ln, title_id=tid or ctx["title_id"], raised_day=today, motion=mo, ref=mo["args"], glyph=gl, source_label="Strategic counsel", lede=ld))
    try:
        from db import war_engine as we, war_warning as ww
        wars = [(w, s) for w in we.active_wars(conn) if w.get("status") in ("herald", "raging") and (s := we.player_war_side(conn, w))]
        threats = [t for t in (ww.threats_for_player(conn, pid, today) or ()) if t.get("level") in ("sure", "signs")]
        if wars and want(mid := f"strategic:war_counsel:{wars[0][0]['id']}"):
            foe = we._strip(we._det(wars[0][0].get("detail")).get("def_name" if wars[0][1] == "attacker" else "atk_name") or "the enemy")
            scard(mid, "war_counsel", f"Hold war counsel on the war with {foe}", f"Open war stands with {foe}; the marshal asks the board to set war counsel.", {"kind": "war_counsel", "args": {"war_id": wars[0][0]["id"], "foe_name": foe, "level": "war"}}, "sword")
        elif not wars and threats and (atop := str(threats[0].get("attacker_top") or "")) and want(mid := f"strategic:war_counsel:{atop}"):
            foe = str(threats[0].get("attacker_name") or atop)
            scard(mid, "war_counsel", f"Hold war counsel on threat from {foe}", f"{foe} shows {threats[0]['level']} of war; table war counsel with the marshal.", {"kind": "war_counsel", "args": {"attacker_top": atop, "foe_name": foe, "level": threats[0]["level"]}}, "sword")
    except Exception: pass
    try:
        from db import finance_facts as ff, poi_reports as pr, town_growth as tg
        st, counties, mine_rep = _fe()._load_state(conn), ff._held_counties(conn, pid), ((pr.load_reports(conn) or {}).get(str(pid)) or {})
        tg_towns = (st.get(tg.KEY) or {}).get("towns") or {}
        seat_cid = (pr.seat_county_of(conn, pid) if callable(getattr(pr, "seat_county_of", None)) else "") or (counties[0][1] if counties else "")
        c_meta = mine_rep.get("_counties") if isinstance(mine_rep.get("_counties"), dict) else {}
        def _truthful_rep(e): return isinstance(e, dict) and not e.get("softened")
        for _tid, cid, cname, _b in counties:
            for sid, sname, sraw in _rows(conn, "MATCH (c:LocationNode {id: $c})-[:CONTAINS]->(s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] RETURN s.id, s.name, s.blob ORDER BY s.id", {"c": cid}):
                frec, trec = ((json.loads(sraw or "{}") if sraw else {}).get(tg.BLOB_FORTUNE) or {}), (tg_towns.get(sid) or {})
                if (frec.get("state") or trec.get("state")) != tg.FORTUNE_FAILING: continue
                rs, nw = set(frec.get("reasons") or ()) | set(trec.get("reasons") or ()), (trec.get("news") or {})
                tag = "burnt_quarter" if ("burnt_quarter" in rs or nw.get("burnt")) else ("camp" if ("camp" in rs or nw.get("camp")) else "")
                known_out = _truthful_rep(mine_rep.get(sid)) or _truthful_rep(c_meta.get(cid)) or _truthful_rep(mine_rep.get(cid))
                if tag and (cid == seat_cid or known_out) and want(mid := f"strategic:town_relief:{sid}"):
                    place = str(sname or sid); scard(mid, "town_relief", f"Order town relief for {place}", f"{place} is failing ({tag.replace('_', ' ')}); put relief before the council.", {"kind": "town_relief", "args": {"settlement_id": sid, "place_name": place, "county_id": cid, "reason": tag}}, "coin", _tid)
        stale_c = (pr.stale_outlying_counties(conn, pid, today_ord=today) or []) if callable(getattr(pr, "stale_outlying_counties", None)) else [{"county_id": cid, "county_name": cname} for _t, cid, cname, _b in counties if cid != seat_cid and today - int((mine_rep.get(cid) if isinstance(mine_rep.get(cid), dict) else {}).get("day") or 0) > 45]
        if not stale_c and threats and counties:
            s_row = next((c for c in counties if c[1] == seat_cid), counties[0])
            stale_c = [{"county_id": s_row[1], "county_name": s_row[2], "border_tense": True}]
        for sc in stale_c[:2]:
            if (cid := str(sc.get("county_id") or "")) and want(mid := f"strategic:order_inspection:{cid}"):
                cname, off = str(sc.get("county_name") or cid), ("marshal" if sc.get("border_tense") else "chancellor")
                scard(mid, "order_inspection", f"Send councillor to inspect {cname}", f"Dispatch the {off} to inspect {cname}.", {"kind": "order_inspection", "args": {"county_id": cid, "county_name": cname, "office": off}}, "seal")
    except Exception: pass
    return out

def apply_feudal_motion(conn, pid, title_id, kind, args, by="council"):
    a, today, fe = dict(args or {}), _today(conn), _fe()
    if kind == "ask_aid":
        from db import feudal_dues as fd, finance_model as fm
        r = fd.ask_aid(conn, pid, str(a.get("occasion") or ""), str(a.get("key") or ""), today)
        if not r.get("ok"): return {"ok": False, "reason": str(r.get("reason") or "The customary aid cannot be asked now."), "lines": []}
        line = f"Customary aid levied for {a.get('noun') or 'the occasion'}: {fm.fmt_lsd(int(r.get('total_d') or 0))} raised."
        settle_on_agenda(conn, {"kind": kind, "args": a}, f"feudal_aid:{a.get('key') or ''}"); bump_epoch()
        return {"ok": True, "reason": "", "lines": [line], "effect_line": line, "total_d": int(r.get("total_d") or 0)}
    if kind == "levy_subsidy":
        from db import subsidy
        st = fe._load_state(conn)
        r = subsidy.ask(conn, pid, a.get("cause") or None, today, st)
        if not r.get("ok"): return {"ok": False, "reason": str(r.get("reason") or "The subsidy cannot be levied now."), "lines": []}
        fe._save_state(conn, st)
        line = f"King's Fifteenth proclaimed ({a.get('noun') or 'a fifteenth for the realm'}); collection runs over three months."
        settle_on_agenda(conn, {"kind": kind, "args": a}, f"feudal_subsidy:{r.get('cause') or a.get('cause') or ''}"); bump_epoch()
        return {"ok": True, "reason": "", "lines": [line], "effect_line": line, "cause": r.get("cause") or ""}
    return {"ok": False, "reason": "no_such_motion", "lines": []}


def _adapt_feudal(conn, pid, ctx):
    if not pid: return []
    from db import feudal_dues as fd, finance_model as fm, subsidy
    st, today, tid, out = _fe()._load_state(conn), int(ctx["today"] or 0), ctx["title_id"], []
    for r in fd.player_reliefs_due(conn, pid, state=st):
        who = _label_of(conn, pid, r["heir_cid"])
        out.append(_matter(f"relief:{r['title_id']}", "feudal_relief", "feudal", f"Inheritance relief owed by {who} ({r['title_name']})",
                           about=[r["heir_cid"]], title_id=tid or r["liege_tid"], raised_day=r["since"] or today,
                           cost="Collecting holds the 12-month schedule; forgiving wins the heir's goodwill.", ref=r, glyph="coin",
                           lede=f"{who} owes {fm.fmt_lsd(r['owed_d'])} in relief on {r['title_name']} ({fm.fmt_lsd(r['inst_d'])}/month).",
                           decree="none", table_why="Relief is yours to collect or forgive directly.",
                           extra_verbs=[("collect_relief", True, "", {}), ("forgive_relief", True, "", {"armed": True})]))
    for occ in fd.player_aid_occasions(conn, pid, today, state=st):
        mo = {"kind": "ask_aid", "args": {"occasion": occ["occasion"], "key": occ["key"], "subject_cid": occ["subject_cid"], "noun": occ["noun"]}}
        out.append(_matter(f"feudal_aid:{occ['key']}", "ask_aid", "feudal", f"Ask customary aid for {occ['noun']}",
                           about=[occ["subject_cid"]] if occ["subject_cid"] and occ["subject_cid"] != pid else [],
                           title_id=tid or occ["title_id"], raised_day=occ["day"] or today,
                           cost="Takes a tenth above reserve from direct vassals and rich household purses.", motion=mo, ref=mo["args"], glyph="coin",
                           lede=f"Custom grants a one-time aid for {occ['noun']}; put it to council, decree it, or spare your vassals.",
                           extra_verbs=[("spare_vassals", True, "", {})]))
    if (sub := subsidy.player_open_cause(conn, pid, today, state=st)):
        mo = {"kind": "levy_subsidy", "args": {"cause": sub["cause"], "kind": sub["kind"], "noun": sub["noun"], "top": sub["top"]}}
        out.append(_matter(f"feudal_subsidy:{sub['cause']}", "levy_subsidy", "feudal", f"Levy a King's Fifteenth ({sub['noun']})",
                           title_id=tid or sub["top"], raised_day=today,
                           cost="Collected over three months across lay purses and counties; unrest rises and rich payers resent it.",
                           motion=mo, ref=mo["args"], glyph="crown",
                           lede=f"Lawful cause stands for {sub['noun']}; put the fifteenth to your council or decree it."))
    return out


def _choice_card(mid, kind, src, line, ctx, *, about=None, raised=0, due=0, ref=None, gl="scroll", sl="", lede="", choices=()):
    chs = [{"id": c["id"], "label": c["label"], "enabled": bool(c.get("enabled", True)), "why_not": str(c.get("why_not") or "")} for c in (choices or ()) if isinstance(c, dict) and c.get("id")]
    return _matter(mid, kind, src, line, about=about, title_id=ctx["title_id"], raised_day=raised or ctx["today"], due_day=due, ref=ref, glyph=gl, source_label=sl, lede=lede, decree="none", answer={"choices": chs}, table_why="This matter is yours to settle directly.")

def _adapt_wards(conn, pid, ctx):
    if not pid: return []
    from db import kin_abroad as ka
    return [_choice_card(w["id"], w["kind"], "wards", w["line"], ctx, about=w.get("about"), raised=w.get("raised_day") or 0, due=w.get("due_day") or 0, ref=w.get("ref"), gl=w.get("glyph") or "seal", sl=w.get("source_label") or "Wards & fosterage", lede=w.get("lede") or "", choices=w.get("choices")) for w in (ka.pending_ward_matters(conn, pid, ctx["today"]) or ())]

def _adapt_countryside(conn, pid, ctx):
    if not pid: return []
    today, out = int(ctx["today"] or 0), []
    from db import construction_jobs as cj, laundry_engine as le, outlaw_sites as os_m, witch_social as ws
    for fn, gl, sl in ((os_m.pending_site_matters, "sword", "The countryside"), (cj.pending_injury_matters, "coin", "Your works"), (le.pending_stall_matters, "seal", "Your household"), (ws.pending_poppet_matters, "dagger", "Your household")):
        try:
            for r in (fn(conn, pid, today) or ()):
                out.append(_choice_card(r["id"], r["kind"], "countryside", r.get("title") or r.get("line") or r["id"], ctx, about=r.get("about"), raised=r.get("raised_day") or today, ref=r, gl=gl, sl=sl, lede=r.get("summary") or "", choices=r.get("choices")))
        except Exception as exc: print(f"[matters] countryside source skipped: {exc}")
    return out

def _act_countryside(conn, pid, m, ch, args, today):
    kind, ref = m.get("kind") or "", m.get("ref") or {}
    if not ch: return _fail("Choose an answer.", needs=["choice"])
    if kind == "outlaw_site":
        from db import outlaw_sites as os_m
        import mainref; lm = mainref.live_main()
        r = os_m.resolve_site_matter(conn, pid, str(ref.get("site_id") or ""), ch, day_ord=today, pence=int(args.get("pence") or 20), mode=str(args.get("mode") or "extort"), locations=(getattr(lm, "character_locations", None) if lm else None))
        if not r.get("ok"): return _fail(str(r.get("reason") or "That outlaw site could not be settled."))
        bump_epoch(); return {**r, "ok": True, "reason": "", "lines": [str(r.get("message") or f"Action taken at {ref.get('site_name') or 'the outlaw site'}.")]}
    if kind == "work_injury":
        from db import construction_jobs as cj
        r = cj.resolve_injury(conn, pid, str(ref.get("site_id") or ""), ch, county_id=str(ref.get("county_id") or ""))
        if not r.get("ok"): return _fail(str(r.get("reason") or "That work-site injury is already settled."))
        bump_epoch(); return {**r, "ok": True, "reason": "", "lines": [f"Paid {r.get('paid_d', 0)}d for care." if ch == "care" else "You ordered the works pressed on."]}
    if kind == "laundry_stall":
        if ch == "defer":
            r = defer(conn, m["id"], _next_council_day_after(today), today)
            return {"ok": r["ok"], "reason": r["reason"], "lines": ["The laundry stall is set aside for now."] if r["ok"] else []}
        if ch != "hire_laundress": return _fail("Invalid choice for laundry stall.")
        from db import household_generator as hg, station_jobs as sj
        fid, sroom = str(ref.get("fort_id") or ""), str(ref.get("station_room") or "")
        cid = hg.hire_replacement(conn, fid, "laundress", f"laundry_stall|{fid}|{sroom}|{today}", as_of_date=datetime.date.fromordinal(today) if today > 0 else None, force=True)
        if not cid: return _fail("No laundress could be hired for this keep.")
        data = sj._load_all(conn)
        for qk, st in data.items():
            if isinstance(st, dict) and st.get("kind") == "laundry" and sj.base_station_id(qk) == sroom:
                st["stalled"], st["stall_reason"] = False, ""
                for it in (st.get("items") or ()): it["state"] = "queued"; it.pop("stalled_min", None)
        sj._save_all(conn, data); bump_epoch(); return {"ok": True, "reason": "", "hired_cid": cid, "lines": [f"The Steward hires {_name_of(conn, cid) or 'a laundress'} for the keep laundry."]}
    if kind == "hex_poppet":
        from db import witch_social as ws
        r = ws.resolve_poppet_matter(conn, pid, str(ref.get("item_id") or ""), ch, day_ord=today, now_min=_now_abs_of(conn))
        if not r.get("ok"): return _fail(str(r.get("reason") or "That poppet matter is already settled."))
        bump_epoch(); return {**r, "ok": True, "reason": "", "lines": [{"burn": "The wax poppet is consigned to the hearth.", "open_inquiry": "An inquiry is opened into who planted the poppet."}.get(ch, "The wax poppet is locked away as evidence.")]}
    return _fail("That cannot be done with this matter.")


def apply_strategic_motion(conn, pid, title_id, kind, args, by="council"):
    if kind in FEUDAL_MOTION_KINDS:
        return apply_feudal_motion(conn, pid, title_id, kind, args, by=by)
    a, today, ms, fe = dict(args or {}), _today(conn), load_matters_state(conn), _fe()
    st = fe._load_state(conn)
    if kind == "war_counsel": mid, cd, line = f"strategic:war_counsel:{a.get('war_id') or a.get('attacker_top') or 'realm'}", 14, f"War counsel settled against {a.get('foe_name') or 'the threat'}; watches and levies stand ready."
    elif kind == "town_relief":
        mid, cd, line = f"strategic:town_relief:{a.get('settlement_id') or ''}", 30, f"Relief ordered for {a.get('place_name') or 'the town'}; county stores and hands set to work."
        if title_id and title_id in (st.get("unrest") or {}): st["unrest"][title_id] = max(0, int(st["unrest"][title_id] or 0) - 3)
    elif kind == "order_inspection":
        cid, cname, off = str(a.get("county_id") or ""), str(a.get("county_name") or "the county"), str(a.get("office") or "chancellor")
        mid, cd, line = f"strategic:order_inspection:{cid}", 14, f"Inspection of {cname} ordered."
        try:
            from db import council_inspections as ci
        except ImportError:
            ci = None
        if ci is not None:
            ik = {"marshal": "border_recon", "steward": "inspect_county", "chaplain": "pastoral_visitation"}.get(off, "circuit_eyre")
            res = ci.start_inspection(conn, pid, ik, cid, day_ord=today, state=st)
            if not (isinstance(res, dict) and res.get("ok")):
                return {"ok": False, "reason": str((res or {}).get("reason") or (res or {}).get("line") or "Could not dispatch officer for inspection."), "lines": []}
            line = str(res.get("line") or f"Dispatched {off} ({ik.replace('_', ' ')}) to {cname}.")
    else: return {"ok": False, "reason": "no_such_motion"}
    ms.setdefault("strategic_resolved", {})[mid] = today + cd; save_matters_state(conn, ms)
    try: from db import finance_sweep as fsw; fsw.push_tiding(st, line); fe._save_state(conn, st)
    except Exception: pass
    bump_epoch(); return {"ok": True, "reason": "", "lines": [line], "effect_line": line}


def _owner_adapter(matter_id):
    """The adapter that owns a source-backed matter id ('' for a free motion)."""
    head = (matter_id or "").split(":", 1)[0]
    return {"fiscal": "finance", "inst": "statecraft", "case": "justice",
            "prisoner": "dungeon", "cause": "military",
            "war_siege_home": "war_council", "war_host_approach": "war_council",
            "war_host_supply": "war_council", "war_chest_empty": "war_council",
            "war_threat_warning": "war_council", "rising": "rising",
            "sentence": "sentenced", "petition": "petitions",
            "sanctuary": "sanctuary", "deed": "deeds", "feud": "feuds",
            "succession": "succession", "contract": "contracts",
            "night": "nights", "knight": "knights", "plot_invite": "intrigue",
            "knight_ceremony": "knights", "knight_squire": "knights",
            "knight_raise": "knights", "knight_offer": "knights",
            "knight_commend": "knights", "knight_hedge": "knights",
            "knight_post": "knights", "knight_retire": "knights",
            "spy_suggest": "spies", "spy_continue": "spies",
            "envoy_suggest": "envoys", "envoy_continue": "envoys",
            "handoff": "household", "blackmail": "blackmail",
            "council_turning": "council_turning",
            "faithpol": "faith_policy", "visit": "visits",
            "paternity": "paternity",
            "reeve_choice": "reeve_choices",
            "hallmote": "village_court",
            "rebuild": "raid_rebuilds",
            "council_check": "council_check",
            "strategic": "strategic",
            "relief": "feudal", "feudal_aid": "feudal", "feudal_subsidy": "feudal",
            "ward_grad": "wards", "ward_hostage": "wards", "outlaw_site": "countryside", "work_injury": "countryside", "laundry_stall": "countryside", "hex_poppet": "countryside",
            "opening": "opening"}.get(head, "")


ADAPTERS = (("finance", _adapt_finance), ("statecraft", _adapt_statecraft),
            ("justice", _adapt_justice), ("dungeon", _adapt_dungeon),
            ("sentenced", _adapt_sentenced), ("petitions", _adapt_petitions),
            ("sanctuary", _adapt_sanctuary), ("deeds", _adapt_deeds),
            ("feuds", _adapt_feuds), ("succession", _adapt_succession),
            ("paternity", _adapt_paternity),
            ("contracts", _adapt_contracts), ("nights", _adapt_nights),
            ("knights", _adapt_knights), ("spies", _adapt_spies),
            ("envoys", _adapt_envoys), ("household", _adapt_handoffs),
            ("intrigue", _adapt_intrigue), ("blackmail", _adapt_blackmail),
            ("council_turning", _adapt_council_turning), ("rising", _adapt_rising), ("faith_policy", _adapt_faith_policy),
            ("military", _adapt_military), ("war_council", _adapt_war_council), ("visits", _adapt_visits),
            ("reeve_choices", _adapt_reeve_choices),
            ("village_court", _adapt_village_court),
            ("raid_rebuilds", _adapt_raid_rebuilds),
            ("council_check", _adapt_council_check),
            ("strategic", _adapt_strategic_motions),
            ("feudal", _adapt_feudal), ("wards", _adapt_wards), ("countryside", _adapt_countryside),
            ("opening", _adapt_opening_hook))


# -------------------------------------------------------------- the docket

def _verb(vid, enabled=True, why="", **extra):
    label = extra.pop("label", None) or VERB_LABELS[vid]
    v = {"id": vid, "label": label, "enabled": bool(enabled),
         "why_not": "" if enabled else (why or "It may not be done now.")}
    v.update(extra)
    return v


# The motions an OFFICER may decide for the lord (v1: money and the retinue
# only - the plan's "delegate ... fiscal motions"). Everything else is the
# lord's own word: a pardon, a prisoner's fate, a war, a letter's answer.
DELEGABLE_KINDS = ("start_work", "abandon_work", "take_loan", "repay_loan",
                   "set_tax", "set_policy", "tallage", "pay_geld", "audit",
                   "sponsor_train", "escort_train", "ask_licence", "raise_retinue",
                   "set_drill", "patrol_road", "hunt_road", "build_walls")
# Irreversible decrees: the UI arms them (a two-step chip with its answer inline).
ARMED_KINDS = ("prisoner_fate", "dismiss_officer", "press_case", "pardon_case",
               "release_sentence", "answer_instrument", "settle_feud",
               "succession_clause", "post_handoff",
               "reconcile_officers", "hush_bastard", "legitimise_bastard",
               "deny_bastard", "hush_affair", "buy_cargo", "close_inquiry",
               "charge_suspect")
# a matter whose decree carries no motion of its own (the clause is the lord's
# word at the moment he chooses it) is armed by its kind
ARMED_MATTER_KINDS = ("prisoner", "succession", "paternity")


def _seat_officer(conn, ctx, seat):
    """(cid, name) of the officer of a seat, '' when it sits empty. Cached per
    docket pass."""
    cache = ctx.setdefault("_seats", {})
    if seat not in cache:
        cid = ""
        try:
            from db import officer_missions as om
            cid = om.seat_holder(conn, ctx.get("pid"), seat)
        except Exception as exc:
            print(f"[matters] seat {seat} read skipped: {exc}")
        cache[seat] = (cid, _name_of(conn, cid) if cid else "")
    return cache[seat]


def _band_of(m, ctx):
    until = ctx["deferred"].get(m["id"])
    if until and until > ctx["today"]:
        return "set_aside"
    due = int(m.get("due_day") or 0)
    if not due:
        return m.get("band") or "later"
    left = due - ctx["today"]
    return "week" if left <= DUE_SOON_DAYS else ("month" if left <= 31 else "later")


def _finish(conn, m, ctx):
    """Turn an adapter's instructions into the verb list, then drop them."""
    block = m.pop("_block", "")
    dec = m.pop("_decree", None)
    ans = m.pop("_answer", None)
    table_why = m.pop("_table_why", None)
    needs = m.pop("_needs", None)
    choices = m.pop("_choices", None)
    dec_choices = m.pop("_decree_choices", None)
    table_choices = m.pop("_table_choices", None)
    extra = m.pop("_extra", None) or []
    baked = m.pop("_baked", False)
    verbs = []
    if ans is not None:
        verbs.append(_verb("answer", not block, block,
                           choices=ans.get("choices") or [], armed=True))
    if dec != "none" and (dec is not None or m["motion"] or block):
        ok, why = (dec if dec is not None else (bool(m["motion"]), ""))
        v = _verb("decree", ok and not block, block or why)
        if needs:
            v["needs"] = needs
            v["choices"] = choices or []
        if dec_choices:
            v["needs"] = ["choice"]
            v["choices"] = dec_choices
        if (m["motion"] or {}).get("kind") in ARMED_KINDS or m["kind"] in ARMED_MATTER_KINDS:
            v["armed"] = True
        verbs.append(v)
    for vid, ok, why, more in extra:
        verbs.append(_verb(vid, ok and not block, block or why, **more))
    # table / untable
    if m["tabled"]:
        verbs.append(_verb("table", False, "It is already on the agenda."))
        if baked:
            # UI text, not spoken text.
            verbs.append(_verb("untable", False,
                               "Today's sitting matter cannot be taken off the agenda."))
        else:
            verbs.append(_verb("untable", not block, block))
    else:
        if block:
            why = block
        elif table_choices is None and not m["motion"]:
            why = table_why or "Not yet a council matter"
        elif ctx["council"].get("seated") is False:
            why = "No council sits - appoint one in the Council window."
        else:
            why = ""
        v = _verb("table", not why, why)
        if needs:
            v["needs"] = needs
            v["choices"] = choices or []
        if table_choices is not None:
            v["needs"] = ["choice"]
            v["choices"] = table_choices
        verbs.append(v)
    # hand it to the officer of the seat it belongs to (fiscal motions only)
    mo = m["motion"] or {}
    if block:
        verbs.append(_verb("delegate", False, block, label="Hand it to the officer"))
    elif (m.get("ref") or {}).get("opening_short"):
        # crime-flow B3: how the coin is found (a loan, a levy, the render) is the
        # lord's own choice - handing it off would borrow from the first lender unasked
        verbs.append(_verb("delegate", False,
                           "How the coin is found is yours to choose.",
                           label="Hand it to the officer"))
    elif mo.get("kind") in DELEGABLE_KINDS:
        from db import council_division as cdiv
        seat = cdiv.MOTION_SEAT.get(mo["kind"], "steward")
        cid, nm = _seat_officer(conn, ctx, seat)
        verbs.append(_verb(
            "delegate", bool(cid), f"No {seat} sits at your table.",
            label=VERB_LABELS["delegate"].format(seat=seat.capitalize()),
            seat=seat, officer=nm))
    else:
        verbs.append(_verb("delegate", False, "This is yours to decide.",
                           label="Hand it to the officer"))
    # defer / undefer
    until = ctx["deferred"].get(m["id"])
    if until and until > ctx["today"]:
        m["deferred_until"] = int(until)
        verbs.append(_verb("undefer", not block, block))
    else:
        verbs.append(_verb("defer", not block, block))
    rec = m.pop("_rec", None)
    if rec:
        verbs = _rec_verbs(rec, verbs, block, keep_own=m.get("kind") == "inquiry")
    if m.pop("_brought", False):
        verbs = _order_brought(verbs, keep_decree=m.get("kind") != "reported_deed")
    m["verbs"] = verbs
    m["band"] = _band_of(m, ctx)
    return m


def _order_brought(verbs, keep_decree=False):
    """A brought crime's verbs (crime-flow C3): Open a case, Put it to the council, Straight to
    the moot (the old decree), Let it lie, Keep it quiet - each with its plain hint - then the rest.
    `keep_decree`: a skim card's decree is its own (Dismiss the steward), not the moot."""
    for v in verbs:
        if v["id"] == "decree" and not keep_decree:
            v["label"] = "Straight to the moot (skip the council)"
        if v["id"] in BROUGHT_HINTS and not v.get("hint"):
            v["hint"] = BROUGHT_HINTS[v["id"]]
    rank = {vid: i for i, vid in enumerate(BROUGHT_ORDER)}
    return sorted(verbs, key=lambda v: rank.get(v["id"], len(rank)))


# ------------------------------------------------- the council's advice (D2)
# While the lord was away the table weighed matters and filed RECOMMENDATIONS
# (council_recs). A recommendation is an OVERLAY on the matter's own card (never
# a second card): a carried one offers Seal / Refuse, a rejected one Overrule /
# Let it stand, a tied one keeps the card's own verbs and shows the tally. Only a
# free motion no adapter has a card for gets a standalone card.

def _rec_tally(rec):
    t = {"for": 0, "against": 0, "abstain": 0}
    for v in (rec.get("votes") or {}).values():
        if v in t:
            t[v] += 1
    return t


def _rec_view(conn, pid, rec, nm):
    """The card's `council_rec` block: the tally and the voters' names as the
    lord may use them (viewer_namer), and when the council advised."""
    t = _rec_tally(rec)
    voters = []
    for cid in sorted((rec.get("votes") or {}), key=lambda c: (rec["votes"][c], c)):
        voters.append({"name": nm(cid) or "a councillor", "vote": rec["votes"][cid],
                       "reason": str((rec.get("reasons") or {}).get(cid) or "")})
    day = int(rec.get("sat_abs") or 0) // 1440
    when = _date_words(day) if day else ""
    verdict = rec.get("verdict")
    say = {"carried": "The council would carry it",
           "rejected": "The council would not have it",
           "tied": "The council could not agree"}.get(verdict, "The council advised")
    line = f"{say}: {t['for']} for, {t['against']} against" + (
        f", {t['abstain']} abstaining" if t["abstain"] else "") + (
        " - the table even, the chair's casting vote decided it"
        if rec.get("casting") else "") + "."
    return {"key": rec["key"], "verdict": verdict, "tally": t, "voters": voters,
            "advised_day": day, "advised": ("the council advised, " + when) if when else
            "the council advised", "line": line, "by": rec.get("by") or ""}


def _rec_verbs(rec, verbs, block, keep_own=False):
    """The verbs a recommendation puts on its card. Carried / rejected REPLACE
    the card's decision verbs (the only housekeeping kept is putting it off);
    tied keeps the card exactly as it was. keep_own (crime-flow FR12): a case's
    card weighs ONE of its courses at an absent table; the advice goes first and
    the case's own verbs stay (Put it to the council with every course), or the
    lord could not charge on his own case until he answered the advice."""
    verdict = rec.get("verdict")
    # FR13 N11: on a case card only the table / untable and defer / undefer stay (Overrule / Let it
    # stand already decide the advised course; the card's table still offers every course)
    keep = ([v for v in verbs if v["id"] in ("table", "untable", "defer", "undefer")] if keep_own
            else [v for v in verbs if v["id"] in ("defer", "undefer")])
    if verdict == "carried":
        return [_verb("seal", not block, block, armed=True),
                _verb("rec_refuse", not block, block)] + keep
    if verdict == "rejected":
        return [_verb("overrule", not block, block, armed=True),
                _verb("let_stand", not block, block)] + keep
    return verbs


def _rec_souls(rec):
    """The souls a council recommendation is the business of: the chair who put
    it, the mover, the officer who weighed it (non-empty, deduped, in that order)."""
    out = []
    for k in ("chair_id", "mover_id", "officer_cid"):
        c = str(rec.get(k) or "")
        if c and c not in out:
            out.append(c)
    return out


def _rec_souls_onto(card, rec):
    """Put the rec's souls into the card's `about` (resolve_chip and _lead_member
    gate on it, so a Seal with the Chair would otherwise be 'not theirs to speak
    to') and record them as ref.rec_souls: for_members offers the rec ONLY in a
    talk with one of THEM, never an incidental soul the card merely names (bug
    inbox 10-21 eve)."""
    souls = _rec_souls(rec)
    for c in souls:
        if c not in card["about"]:
            card["about"].append(c)
    card["ref"]["rec_souls"] = souls


def _apply_recs(conn, pid, ctx, write):
    """Lay each pending recommendation of the lord's title over its card.
    A rec whose source no longer produces the matter (settled elsewhere, the
    prisoner gone, the source's own deadline passed) LAPSES - written only on a
    write pass, as everywhere else in build(); the read path just leaves it out.
    A free motion with no card of its own gets a standalone one."""
    tid = ctx.get("title_id")
    if not tid:
        return
    from db import council_recs as cr
    # only advice the lord has HEARD (bug inbox 10-21 eve: no omniscience)
    recs = cr.pending(conn, tid)
    if not recs:
        return
    riding = _riding_ids(conn)
    nm = None
    by_id = {m["id"]: m for m in ctx["matters"]}
    by_key = {}
    for m in ctx["matters"]:
        for mo in _card_motions(m):
            by_key.setdefault(motion_key(mo["kind"], mo.get("args")), m)

    def lapse(rec):
        if write:
            cr.resolve(conn, tid, rec["key"], "lapsed")

    for rec in recs:
        mo = rec.get("motion") or {}
        card = by_id.get(rec.get("matter_id") or "") or by_id.get(rec["key"])
        if card is None and mo.get("kind"):
            card = by_key.get(motion_key(mo["kind"], mo.get("args")))
        if nm is None:
            from db import deeds
            nm = deeds.viewer_namer(conn, pid)
        if card is not None:
            if card.get("_rec") is None:
                matched_mo = _match_card_motion(card, mo)
                if matched_mo is not None:
                    card["motion"] = matched_mo
                card["_rec"] = rec
                card["council_rec"] = _rec_view(conn, pid, rec, nm)
                if len(_card_motions(card)) > 1 and mo.get("kind"):
                    # FR13 N11: a card of several courses names WHICH one the council weighed
                    try:
                        from db import finance_matters as fmat
                        what = fmat.proposal_line({"kind": mo["kind"], "args": dict(mo.get("args") or {})}, {})
                        if what and what != "the lord's proposal":
                            card["council_rec"]["line"] = (f"The council weighed: {what}. "
                                                           + card["council_rec"]["line"])
                    except Exception as exc:
                        print(f"[matters] advised course line skipped: {exc}")
                card["ref"]["rec_key"] = rec["key"]
                _rec_souls_onto(card, rec)
            continue
        owner = _owner_adapter(rec.get("matter_id") or "")
        if owner:
            if owner in ctx["ok_adapters"]:
                lapse(rec)            # its source let it go: settled elsewhere
            continue
        mid_rec = rec.get("matter_id") or f"council:{rec['key']}"
        day = int(rec.get("sat_abs") or 0) // 1440
        if day and ctx["today"] - day > REC_STANDALONE_LAPSE_DAYS and mid_rec not in riding:
            lapse(rec)
            continue
        motion = ({"kind": mo["kind"], "args": dict(mo.get("args") or {})}
                  if _valid_motion(mo) else None)
        line = str(mo.get("line") or "a matter the council weighed")
        card = _matter(
            rec.get("matter_id") or f"council:{rec['key']}", "motion", "council", line,
            title_id=tid, raised_day=day, motion=motion,
            ref={"rec_key": rec["key"]}, glyph=GLYPH_OF_KIND.get(mo.get("kind"), "seal"),
            lede=_cap(line).rstrip(".") + ".", decree="none")
        card["_rec"] = rec
        card["council_rec"] = _rec_view(conn, pid, rec, nm)
        _rec_souls_onto(card, rec)
        by_id[card["id"]] = card
        ctx["matters"].append(card)


def build(conn, pid=None, write=False, skip=(), light=False):
    """read_memo scope around _build (council_session.read_memo: the lord's title
    and seat are read once per pass)."""
    from db import council_session as cs
    with cs.read_memo():
        return _build(conn, pid, write, skip, light)


def _build(conn, pid=None, write=False, skip=(), light=False):
    """The whole docket pass: (matters, notes, ctx). notes are the lines for
    agenda items that left because their source settled them elsewhere.
    write=False (the pulse's read path) NEVER writes: such an item is simply
    left out. write=True (view, act) pops it and keeps a one-time note in
    matters_state['notes'].
    skip: adapter names left out of the pass (for_members skips 'military',
    whose lawful_causes builds a world context); light: leave out the stakes
    reader, which a surface that offers only verbs has no use for."""
    pid = pid or player_id(conn)
    today, hour = _clock(conn)
    title = lord_title(conn, pid)
    agendas = all_agendas(conn)
    ctx = {"today": today, "hour": hour, "title": title, "pid": pid,
           "title_id": (title or {}).get("id", ""), "agendas": agendas, "light": bool(light), "write": bool(write),
           "council": council_info(conn, today, hour), "ok_adapters": set(),
           "matters": [], "gone": [], "deferred": deferred_map(conn)}
    for name, fn in ADAPTERS:
        if name in skip:
            continue
        try:
            got = fn(conn, pid, ctx) or []
            ctx["ok_adapters"].add(name)
            ctx["matters"].extend(got)
        except Exception as exc:
            print(f"[matters] {name} skipped: {exc}")
    try:
        ctx["matters"].extend(_adapt_agenda(conn, pid, ctx))
    except Exception as exc:
        print(f"[matters] agenda skipped: {exc}")
    ctx["matters"] = _fold_skim_deed(ctx["matters"], conn)
    try:
        _brought_on_skims(conn, pid, ctx["matters"])
    except Exception as exc:
        print(f"[matters] skim card's case choices skipped: {exc}")
    try:
        _apply_recs(conn, pid, ctx, write)
    except Exception as exc:
        print(f"[matters] council advice skipped: {exc}")
    # an item whose source let it go leaves the agenda, with a note
    notes = []
    if ctx["gone"]:
        if write:
            from db import finance_matters as fmat
            from db import council_session as cs
            for tid, it in ctx["gone"]:
                try:
                    if pop_settled(conn, tid, it["matter_id"]):
                        motion = {"kind": it["kind"], "args": it.get("args") or {}}
                        try:
                            blobs = cs.fiscal_blobs(conn, tid)
                        except Exception as exc:
                            print(f"[matters] note blobs skipped: {exc}")
                            blobs = {}
                        notes.append("A matter on the agenda was settled elsewhere: "
                                     f"{fmat.proposal_line(motion, blobs)}.")
                except Exception as exc:
                    print(f"[matters] settled-elsewhere drop skipped: {exc}")
            if notes:
                ms = load_matters_state(conn)
                ms["notes"] = (ms.get("notes") or []) + notes
                ms["notes"] = ms["notes"][-NOTES_KEEP:]
                save_matters_state(conn, ms)
            ctx["agendas"] = all_agendas(conn)
        else:
            drop = {(tid, it["matter_id"]) for tid, it in ctx["gone"]}
            ctx["agendas"] = {
                tid: [x for x in items if (tid, x.get("matter_id")) not in drop]
                for tid, items in ctx["agendas"].items()}
    ids = {}
    keys = {}
    for tid, items in ctx["agendas"].items():
        for it in items:
            ids[it["matter_id"]] = it
            keys[motion_key(it["kind"], it.get("args"))] = it
    # bugs-1121 review (Carbon #3): today's un-skipped dawn-baked sitting matter
    # is already on the agenda (agenda_view lists it), so its card reads tabled
    bk_mid, bk_spec = "", None
    try:
        import parley_session as _ps_bk
        from db import council_session as _cs_bk
        _tid_bk = council_title_id(conn, pid)
        _ev_bk = _ps_bk.formal_state().get("ev_id") or (_todays_sitting_ev(conn) if _tid_bk else "")
        _bk = _cs_bk.baked_matter(conn, _ev_bk) if _ev_bk else {"found": False}
        if _bk.get("found") and _bk.get("spec") and not sitting_matter_skipped(
                conn, _ps_bk, _bk, deferral=False, advised=False):
            bk_mid, bk_spec = str(_bk.get("matter_id") or ""), _bk["spec"]
    except Exception as exc:
        print(f"[matters] baked tabled mark skipped: {exc}")
    seen_ids, final = set(), []
    for m in ctx["matters"]:
        if m["id"] in seen_ids:
            continue            # one id, one card
        seen_ids.add(m["id"])
        it = ids.get(m["id"])
        if it is None:
            for mo in _card_motions(m):
                it = keys.get(motion_key(mo["kind"], mo.get("args")))
                if it is not None:
                    break
        m["tabled"] = bool(it) or m["source"] == "agenda"
        if bk_spec and not m["tabled"]:
            try:
                import parley_session as _ps_bk2
                if (bk_mid and m["id"] == bk_mid) or any(
                        _ps_bk2.same_spec(mo, bk_spec) for mo in _card_motions(m)):
                    m["tabled"] = True
                    # review Neon diff2 #4: a dawn-baked card is no agenda item, so
                    # _finish gives it no live "untable" (act() would fail it).
                    m["_baked"] = True
            except Exception:
                pass
        if it:
            matched_mo = _match_card_motion(m, it)
            if matched_mo is not None:
                m["motion"] = matched_mo
            m["ref"]["tabled_day"] = int(it.get("tabled_day") or 0)
            m["ref"]["agenda_id"] = it["matter_id"]
            m["ref"]["on_floor"] = bool(it.get("on_floor"))
        if light:
            m["stakes"] = []
        else:
            try:
                m["stakes"] = _stakes_for(conn, m)
            except Exception as exc:
                print(f"[matters] stakes skipped for {m['id']}: {exc}")
                m["stakes"] = []
        final.append(_finish(conn, m, ctx))
    final.sort(key=lambda m: (m["due_day"] == 0, m["due_day"], m["raised_day"], m["id"]))
    # AN ANSWER ON THE ROAD (db/matter_post.py, bug inbox 11-04): a matter whose
    # answer rides in the lord's letter has every verb disabled until it lands
    # (no second answer by chip or book); every matter says who a decision on
    # it must reach by letter (letter_to)
    try:
        from db import matter_post
        matter_post.decorate(conn, pid, final, write=write, light=light)
    except Exception as exc:
        print(f"[matters] answers on the road unread: {exc}")
    ctx["matters"] = final
    return final, notes, ctx


def prune_agenda(conn, pid=None):
    """Drop the agenda items whose source settled them in another window (a
    letter answered, a prisoner decided, the moot): build(write=True) pops them
    and keeps a one-time note for Before You. The council calls this before the
    table reads the agenda (convene, the absent table), so a sitting never puts
    a matter that is no longer one. Light (no stakes). Returns the notes
    written; never raises - a table that cannot prune still sits."""
    try:
        owners = {_owner_adapter(it.get("matter_id") or "")
                  for items in all_agendas(conn).values() for it in items}
        owners.discard("")
        if not owners:
            return []
        skip = tuple(name for name, _fn in ADAPTERS if name not in owners)
        return build(conn, pid, write=True, skip=skip, light=True)[1]
    except Exception as exc:
        print(f"[matters] agenda prune skipped: {exc}")
        return []


def docket(conn, pid=None, write=False):
    """Every open matter the lord has been told of, due day first (0 last),
    then oldest first. A matter deferred to a future day is RETURNED with
    deferred_until set - the surface decides whether to hide it. A matter held
    for its bearer (db/bearer.py: its officer's letter unopened) is left out:
    the gate lives in this VIEW alone - build() and the engines see all."""
    from db import bearer
    return bearer.visible(conn, build(conn, pid, write)[0])


def agenda_view(conn, ctx_agendas):
    """The agenda flattened for the wire, each item with its title."""
    out = []
    # bug 20261120-221001 + bugs-1121 review (Carbon #3): the council title's rows
    # come from council_agenda_items - the ONE agenda the council counts (settled,
    # advised and riding items dropped, the dawn-baked sitting matter included, a
    # deferred row carrying deferred_until); other titles keep their raw agenda
    ctid = ""
    rows = None
    try:
        ctid = council_title_id(conn)
        if ctid:
            rows = council_agenda_items(conn, player_id(conn), ctid)
    except Exception as exc:
        print(f"[matters] council agenda view skipped: {exc}")
        rows = None
    for tid, items in ctx_agendas.items():
        if rows is not None and tid == ctid:
            continue
        for it in items:
            row = dict(it)
            row["title_id"] = tid
            out.append(row)
    if rows is not None:
        for r in rows:
            if r["baked"]:
                spec = r["spec"] or {}
                out.append({"matter_id": r["id"], "kind": spec.get("kind", ""),
                            "args": dict(spec.get("args") or {}), "line": r["line"],
                            "title_id": ctid, "on_floor": r["on_floor"], "baked": True,
                            "deferred_until": r["deferred_until"]})
            elif r["item"]:
                row = dict(r["item"])
                row["title_id"] = ctid
                row["on_floor"] = r["on_floor"]
                if r["deferred_until"]:
                    row["deferred_until"] = r["deferred_until"]
                out.append(row)
    return out


def view(conn, pid=None):
    """The GET /api/matters payload."""
    from db import council_session as cs
    with cs.read_memo():
        return _view(conn, pid)


def _view(conn, pid=None):
    matters, _new, ctx = build(conn, pid, write=True)
    # the officers' digests are written for what is new, THEN the held cards
    # are left out of the lord's view (db/bearer.py)
    try:
        from db import bearer
        bearer.sweep(conn, pid or player_id(conn), matters, ctx["today"])
        matters = bearer.visible(conn, matters)
    except Exception as exc:
        print(f"[matters] delivery holds skipped: {exc}")
    # the notes (this pass's and any an act left unseen) are shown ONCE
    ms = load_matters_state(conn)
    notes = list(ms.get("notes") or [])
    if notes:
        ms["notes"] = []
        save_matters_state(conn, ms)
    # a child lord's docket SHOWS what his regent decided (regency_rule), as decided, never as
    # asks: only what has gone to him in the regent's digest (the list is empty otherwise)
    decided = []
    try:
        from db import regency_rule
        decided = regency_rule.recent(conn)
    except Exception as exc:
        print(f"[matters] regent's decisions unread: {exc}")
    return {"matters": matters, "agenda": agenda_view(conn, ctx["agendas"]),
            "council": ctx["council"], "notes": notes, "today": ctx["today"],
            "aims": lord_aims(conn, pid), "regent_decided": decided}


def lord_aims(conn, pid=None):
    """The lord's own ambitions (matters epic P7): the `goals` the forge wrote
    on his Character and his own voice reads ("Ambitions, known to you
    alone"), never shown to the player before. Strings only, at most three."""
    try:
        pid = pid or player_id(conn)
        rows = _rows(conn, "MATCH (c:Character {id: $p}) RETURN c.goals", {"p": pid})
        goals = rows[0][0] if rows else None
        return [str(g).strip() for g in (goals or []) if str(g or "").strip()][:3]
    except Exception as exc:
        print(f"[matters] aims unread: {exc}")
        return []


# ------------------------------------------------------------------- the act

def _act_c6(conn, pid, m, verb, args, today):
    """The C6 cards' own verbs (spies, envoys, a handed-off post). None = not one
    of ours (the generic verbs fall through). A refusal reads as a plain reason,
    a success bumps the docket's epoch."""
    src = m["source"]
    if src == "spies" and verb in ("appoint_spy", "let_it_go", "spy_continue",
                                   "spy_watch", "spy_stand_down"):
        from db import spy_staff
        r = spy_staff.act_matter(conn, pid, m, verb, args, today)
    elif src == "envoys" and verb in ("envoy_offer", "envoy_decline"):
        r = _act_envoy_suggestion(conn, pid, m, verb, today, args)
    elif src == "envoys" and verb in ("envoy_continue", "envoy_polite"):
        from db import diplomacy
        r = diplomacy.continue_envoy_task(
            conn, pid, m["ref"]["envoy_id"], verb == "envoy_continue", day_ord=today)
    elif src == "household" and verb == "withdraw_handoff":
        r = _act_withdraw_handoff(conn, pid, m, today)
    else:
        return None
    if r.get("ok"):
        bump_epoch()
    lines = list(r.get("lines") or [])
    if r.get("line") and not lines:
        lines = [r["line"]]
    return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "", "lines": lines}


def _act_envoy_suggestion(conn, pid, m, verb, today, args=None):
    """The chancellor's suggestion: 'offer' asks the soul through the one 'Offer a
    post' door (face to face when he is in the lord's keep, else by letter - the
    answer, and the posting, come at the speed of word); 'decline' stamps the
    cooldowns. The suggestion closes once the offer was MADE."""
    from db import diplomacy
    ref = m["ref"]
    if verb == "envoy_decline":
        return diplomacy.decline_envoy_suggestion(conn, pid, today)
    return diplomacy.accept_envoy_suggestion(conn, pid, today, suggestion_id=ref["suggestion_id"],
                                             by_letter=bool((args or {}).get("by_post")))


def _act_withdraw_handoff(conn, pid, m, today):
    """The lord lets the holder keep the post: the offer made to the other soul is
    withdrawn - he was promised a post, then drawn back (-8 to his regard)."""
    from db import household_roles
    ref = m["ref"]
    if not household_roles.close_handoff(conn, ref["handoff_id"], "withdrawn", today):
        return {"ok": False, "reason": "That is already settled.", "lines": []}
    try:
        from db import finance_engine as fe
        fe._bump_opinion(conn, ref["incoming_cid"], pid, -8)
    except Exception as exc:
        print(f"[matters] handoff withdrawal regard skipped: {exc}")
    try:
        settle_on_agenda(conn, m.get("motion"), m.get("id") or "")
    except Exception as exc:
        print(f"[matters] handoff agenda settle skipped: {exc}")
    return {"ok": True, "reason": "",
            "lines": [f"{_label_of(conn, pid, ref['outgoing_cid'])} keeps the post."]}


def _fail(reason, **extra):
    out = {"ok": False, "reason": reason, "lines": []}
    out.update(extra)
    return out


def _human(reason):
    """A module's coded reason ('no_such_motion', 'missing_arg:x') in words."""
    r = str(reason or "").strip()
    if not r:
        return "It could not be done."
    if r == "failed":
        return "It could not be done."
    return (r[:1].upper() + r[1:]).replace("_", " ").rstrip(".") + "."


def _verb_of(m, vid):
    return next((v for v in m["verbs"] if v["id"] == vid), None)


def _settle_bookkeeping(conn, m):
    """After a matter was decreed: it leaves every agenda it was on, and a
    fiscal matter's key is marked heard (the council's own bookkeeping)."""
    try:
        for tid in list(all_agendas(conn)) + [m.get("title_id") or ""]:
            if tid:
                pop_settled(conn, tid, m["id"], m.get("motion"))
                for mo in (m.get("ref") or {}).get("motions") or []:
                    pop_settled(conn, tid, m["id"], mo)
    except Exception as exc:
        print(f"[matters] agenda pop skipped: {exc}")
    # DECREED FROM THE DOCKET WHILE IT STANDS ON THE FLOOR: the sitting still
    # holds the question, and a division that carried it would carry it out a
    # SECOND time (a debt paid twice). The word is done: mark the register's
    # motion applied (the same guard the table's own carrying sets).
    try:
        import parley_session as ps
        # the question on the floor, else the one just counted (settle_motion
        # clears the floor's spec; the lord's overrule of the count reads
        # last_counted's, so its applied flag must be set there too)
        spec = ps.formal_motion_spec() or (ps.formal_last_counted() or {}).get("spec")
        if ps.formal_is_council() and spec and _match_card_motion(m, spec) is not None:
            ps.mark_applied()
    except Exception as exc:
        print(f"[matters] floor guard skipped: {exc}")
    if m["source"] == "finance":
        try:
            from db import finance_matters as fmat
            fe = _fe()
            state = fe._load_state(conn)
            if not _skim_pressed_steward_seated(conn, state, m):
                fmat.mark_heard(state, m["title_id"], m["ref"].get("fiscal_key", ""))
            fe._save_state(conn, state)
        except Exception as exc:
            print(f"[matters] mark_heard skipped: {exc}")
    elif (m.get("ref") or {}).get("skim_fold"):
        # crime-flow C3: the skim finding folded onto its case (_fold_skim_deed): settling the case
        # marks the finding heard once the steward no longer holds his office (dismissed from this
        # card or elsewhere); while he sits it stays unheard, and its card - dismiss him - comes back
        try:
            from db import finance_matters as fmat
            fe = _fe()
            state = fe._load_state(conn)
            tid = m["ref"]["skim_fold"]
            sid = (((state.get("audit_last") or {}).get(tid) or {}).get("steward_id") or "")
            roles = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sid}) if sid else []
            if not (roles and "Steward" in (roles[0][0] or [])):
                fmat.mark_heard(state, tid, "skim_found")
                fe._save_state(conn, state)
        except Exception as exc:
            print(f"[matters] skim fold mark_heard skipped: {exc}")
    bump_epoch()


def _skim_pressed_steward_seated(conn, state, m):
    """The folded skim card (_fold_skim_deed) was answered by PRESSING the
    charge while the steward still holds his office: the finding stays
    unheard, so the card stands with its other answer - dismiss him - (the
    pressed deed now has a case and folds in no press choice). Without this,
    pressing first marked the finding heard and the dismissal was lost with a
    thief still on the council (Carbon diff review 11-22). Once he is
    dismissed, the finding is heard as before."""
    try:
        ref = m.get("ref") or {}
        if ref.get("fiscal_key") != "skim_found" or not ref.get("deed_id"):
            return False
        rec = ((state.get("audit_last") or {}).get(m.get("title_id") or "") or {})
        sid = rec.get("steward_id") or ""
        if not sid:
            return False
        pressed = _rows(conn, "MATCH (c:Character)-[k:KNOWS_DEED]->(d:Deed {id: $d}) "
                              "WHERE coalesce(k.pressed, false) = true RETURN c.id",
                        {"d": ref["deed_id"]})
        if not pressed:
            return False
        roles = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": sid})
        return bool(roles) and "Steward" in (roles[0][0] or [])
    except Exception as exc:
        print(f"[matters] skim press check skipped: {exc}")
        return False


def _resolve_verb(m, verb):
    """The card's verb a request names: its own, or the yes / no a card of
    another shape answers to (an instrument's answer, a knight's or a spy's
    own verbs). None when the card has no such verb."""
    v = _verb_of(m, verb)
    if v is None and verb == "decree" and m["source"] in ("statecraft", "contract", "intrigue", "wards", "countryside"):
        v = _verb_of(m, "answer")           # an instrument is answered, by decree or by word
    if v is None and m["source"] == "knights":
        if verb in ("grant", "decree"):
            v = (_verb_of(m, "reschedule") or _verb_of(m, "take_service")
                 or _verb_of(m, "send_on_patrol") or _verb_of(m, "assign_escort")
                 or _verb_of(m, "retire_honourably"))
        elif verb == "refuse":
            v = _verb_of(m, "let_it_go") or _verb_of(m, "send_off")
    if v is None and m["source"] in ("spies", "envoys"):
        # grant / decree / refuse as the card's own yes and no
        if verb in ("grant", "decree"):
            v = (_verb_of(m, "appoint_spy") or _verb_of(m, "spy_continue")
                 or _verb_of(m, "envoy_offer") or _verb_of(m, "envoy_continue"))
        elif verb == "refuse":
            v = (_verb_of(m, "let_it_go") or _verb_of(m, "spy_stand_down")
                 or _verb_of(m, "envoy_decline") or _verb_of(m, "envoy_polite"))
    return v


def act(conn, pid, matter_id, verb, args=None, skip=(), light=False, by_letter=False):
    """POST /api/matters/act. Re-validated against a FRESH docket every time:
    a matter its source no longer produces is 'already settled'. Every refusal
    is ok:false with a reason a player can read. skip / light go to build():
    the parley chip passes its own (_PARLEY_SKIP, light) so a chat turn does not
    rebuild the military world context and the stakes the chip never reads.
    by_letter (the Matters window's door, matters_api): a DECISION on a matter
    whose person is not before the lord is not taken here - it returns
    {ok: False, reason: 'by_letter' | 'by_pending', letter_to, prefill} and the
    answer goes in a letter (db/matter_post.py). The parley chip and a letter
    landing call act() without it. args['note']: the lord's words riding in a
    self-dispatching kind's own letter (blackmail, a plot invitation)."""
    args = dict(args or {})
    pid = pid or player_id(conn)
    if verb == "reorder":
        title = lord_title(conn, pid)
        if not title:
            return _fail("You hold no seat for a council.")
        r = reorder(conn, args.get("title_id") or title["id"],
                    [str(x) for x in (args.get("ids") or [])])
        return {"ok": True, "reason": "", "lines": [], "agenda": r["agenda"]}
    if verb not in VERB_LABELS:
        return _fail("There is no such thing to do with a matter.")
    matters, _notes, ctx = build(conn, pid, write=True, skip=skip, light=light)
    m = next((x for x in matters if x["id"] == matter_id), None)
    if m is None:
        return _fail("That matter is already settled.", settled=True)
    v = _resolve_verb(m, verb)
    if v is None:
        return _fail({"untable": "That matter is not on the agenda.",
                      "undefer": "That matter was not put off."}.get(
                          verb, "That cannot be done with this matter."))
    if not v["enabled"]:
        return _fail(v["why_not"] or "That cannot be done with this matter.")
    if by_letter and v["id"] != "withdraw_offer":
        # the Matters window does not change the world unseen: a decision for
        # a soul not before the lord rides in a letter (db/matter_post.py)
        try:
            from db import matter_post
            g = matter_post.gate(conn, pid, m, v["id"], args)
        except Exception as exc:
            print(f"[matters] letter gate skipped for {matter_id}: {exc}")
            g = None
        if g is not None:
            return g
    today = ctx["today"]

    if verb in REC_VERBS:
        return _act_rec(conn, pid, m, verb)

    if verb == "untable":
        card_keys = {motion_key(mo["kind"], mo.get("args")) for mo in _card_motions(m)}
        if not any(matter_id == it["matter_id"]
                   or motion_key(it["kind"], it.get("args")) in card_keys
                   for items in ctx["agendas"].values() for it in items):
            return _fail("That matter is not on the agenda.")
        done = False
        for tid, items in ctx["agendas"].items():
            for it in items:
                if (it["matter_id"] == matter_id
                        or motion_key(it["kind"], it.get("args")) in card_keys):
                    done = untable(conn, tid, it["matter_id"])["ok"] or done
        return {"ok": done, "reason": "" if done else "That matter is not on the agenda.",
                "lines": ["It is taken off the agenda."] if done else []}

    if verb == "defer":
        until = args.get("until_day")
        until = int(until) if until not in (None, "") else _next_council_day_after(today)
        r = defer(conn, matter_id, until, today)
        return {"ok": r["ok"], "reason": r["reason"], "lines":
                ([f"Put off until {_date_words(until)}."] if r["ok"] else []),
                "until_day": r.get("until_day")}

    if verb == "undefer":
        r = undefer(conn, matter_id)
        return {"ok": r["ok"], "reason": r["reason"], "lines": []}

    if m["source"] == "council_check" and verb in ("cancel_sitting", "hold_sitting"):
        from db import council_session as cs
        ev_id = (m.get("ref") or {}).get("ev_id") or ""
        return (cs.cancel_sitting if verb == "cancel_sitting" else cs.hold_sitting)(conn, ev_id, by_cid=pid)
    if m["source"] == "feudal" and verb in ("collect_relief", "forgive_relief", "spare_vassals"):
        from db import feudal_dues as fd, finance_model as fm
        ref, tn = m.get("ref") or {}, (m.get("ref") or {}).get("title_name") or "the holding"
        if verb == "collect_relief":
            r = fd.collect_relief(conn, str(ref.get("title_id") or ""), today)
            if not r.get("ok"): return _fail(str(r.get("reason") or "That relief is already settled."), settled=True)
            bump_epoch()
            line = f"Collected {fm.fmt_lsd(r['paid_d'])} toward {tn}'s relief" + (f"; {fm.fmt_lsd(r['owed_d'])} remains on the schedule." if r["owed_d"] else "; the relief is paid in full.")
            return {"ok": True, "reason": "", "lines": [line], "paid_d": r["paid_d"], "owed_d": r["owed_d"]}
        if verb == "forgive_relief":
            r = fd.forgive_relief(conn, str(ref.get("title_id") or ""), today)
            if not r.get("ok"): return _fail("That relief is already settled.", settled=True)
            bump_epoch(); return {"ok": True, "reason": "", "lines": [f"You forgive the remaining {fm.fmt_lsd(r['forgiven_d'])} relief on {tn}."], "forgiven_d": r["forgiven_d"]}
        r = fd.decline_aid(conn, pid, str(ref.get("occasion") or ""), str(ref.get("key") or ""), today)
        if not r.get("ok"): return _fail("That customary aid is already settled.", settled=True)
        _settle_bookkeeping(conn, m); return {"ok": True, "reason": "", "lines": [f"You spare your vassals the customary aid for {ref.get('noun') or 'the occasion'}."]}
    if m["source"] == "wards" and verb in ("answer", "decree"):
        from db import kin_abroad as ka
        ch = str(args.get("choice") or "")
        if not ch: return _fail("Choose an answer.", needs=["choice"])
        r = ka.resolve_ward_matter(conn, pid, matter_id, ch, today)
        return {**r, "ok": True, "reason": "", "lines": list(r.get("lines") or [])} if (r.get("ok") and (bump_epoch() or True)) else _fail(str(r.get("reason") or "That ward matter is already settled."))
    if m["source"] == "countryside" and verb in ("answer", "decree"): return _act_countryside(conn, pid, m, str(args.get("choice") or ""), args, today)
    if m["source"] == "choosing" and verb in ("confirm_reeve", "overrule_reeve"):
        from db import reeve_choosing
        r = reeve_choosing.answer(conn, pid, m, verb, args)
        if r.get("ok"):
            bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or [])}
    if m["source"] == "hallmote" and verb in ("hm_for", "hm_against", "hm_pay", "hm_respite"):
        from db import village_life
        r = village_life.answer(conn, pid, m["ref"], verb)
        if r.get("ok"):
            bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or [])}
    if m["source"] == "rebuild" and verb in ("grant_timber", "refuse_timber"):
        from db import raid_burn, town_plots
        ref = m.get("ref") or {}
        sid, place = ref.get("settlement_id") or "", ref.get("place_name") or "the place"
        with town_plots._guard():
            r = (raid_burn.grant_timber(conn, pid, sid) if verb == "grant_timber"
                 else raid_burn.refuse_timber(conn, pid, sid))
        if r.get("ok"):
            bump_epoch()
            n = int(r.get("houses") or 0)
            hw = "1 house" if n == 1 else f"{n} houses"
            line = (f"Timber granted for {hw} in {place} ({r.get('timber', 0):g} loads)."
                    if verb == "grant_timber"
                    else f"Timber refused for {hw} in {place}; the county grows restless.")
            return {"ok": True, "reason": "", "lines": [line]}
        why = {"short_timber": "Your county stores do not hold enough timber.",
               "not_yours": "That county is not yours to grant timber from.",
               "nothing_to_grant": "No burnt houses await timber there.",
               "nothing_to_refuse": "No burnt houses await a ruling there.",
               "no_plots": "That place has no burnt plots."}.get(r.get("reason") or "")
        return _fail(why or "That could not be done.")
    if m["source"] == "military" and verb in ("war_relieve", "war_herald", "war_muster_defence",
                                              "war_hold_defensive", "war_send_supply", "war_recall_host",
                                              "war_fund_chest", "war_disband_company",
                                              "war_warn_rival", "war_prep_defence", "dismiss_threat"):
        return _act_war_council(conn, pid, m, verb, today)
    if m["source"] == "visit" and verb in VISIT_VERBS:
        return _act_visit(conn, pid, m, verb, args)
    if m["source"] == "contract" and verb in ("answer", "decree", "tell", "envoy",
                                              "consent", "appeal", "withdraw_offer"):
        return _act_contract(conn, pid, m, verb, args)
    if m["source"] == "intrigue" and verb in ("answer", "decree"):
        # a plot invitation is answered through the one door (join / back /
        # refuse / report); the seal's chip choice rides in args["choice"]
        from db import plot_schemes
        # the lord's own words, when he answered by letter, ride in the reply
        r = plot_schemes.answer_invitation(conn, m["ref"]["plot_id"], pid,
                                           str(args.get("choice") or ""), channel="auto",
                                           reply_body=str(args.get("note") or ""))
        if r.get("ok"):
            bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or [])}
    if m["source"] == "blackmail" and verb in ("comply", "refuse"):
        from db import blackmail
        r = blackmail.settle_response(conn, m["ref"]["bm_id"], verb, _now_abs_of(conn),
                                      note=str(args.get("note") or ""))
        bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": [r["narration"]] if r.get("narration") else [],
                "status": r.get("status", "")}
    if m["source"] == "council_turning" and verb in ("yield_crown", "defy_council"):
        from db import plot_depose
        r = plot_depose.answer_council_turning(conn, pid, m["ref"]["plot_id"], verb)
        bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or []), "outcome": r.get("outcome", ""),
                "succession": r.get("succession"), "game_over": r.get("game_over")}
    if m["source"] == "rising" and verb in ("crush_rising", "concede_rising", "yield_crown"):
        from db import risings
        fn = getattr(risings, "answer_player_rising", None)
        if fn is None:
            return _fail("Risings cannot be answered yet.")
        r = fn(conn, pid, verb, today)
        if r.get("ok"):
            bump_epoch()
        msg = str(r.get("msg") or "")
        return {"ok": bool(r.get("ok")), "reason": "" if r.get("ok") else (msg or "That could not be done."),
                "lines": [msg] if msg else list(r.get("lines") or []),
                "outcome": str(r.get("outcome") or ""),
                "succession": r.get("succession"), "game_over": r.get("game_over"),
                "moved": bool(r.get("moved"))}
    if m["source"] == "night" and verb in ("again", "once_was_enough"):
        from db import contracts
        r = contracts.answer_night(conn, m["ref"]["night_id"], pid, verb)
        if r.get("ok"):
            bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or [])}
    if m["source"] == "knights" and verb in ("dub", "reschedule", "let_it_go",
                                              "take_service", "send_off",
                                              "send_on_patrol", "assign_escort",
                                              "retire_honourably", "grant",
                                              "refuse", "decree"):
        from db import knights_make
        r = knights_make.act_matter(conn, pid, m, v["id"] if v else verb, args, today)
        if r.get("ok"):
            bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or []),
                # the dubbing's homage kneel, for the client to rise him after
                **({"kneel": r["kneel"]} if r.get("kneel") else {})}
    if m["source"] in ("spies", "envoys", "household") and v and verb != "table":
        r = _act_c6(conn, pid, m, v["id"], args, today)
        if r is not None:
            return r
    if verb in ("open_case", "let_lie", "keep_quiet") and (
            m.get("kind") == "reported_deed" or (m.get("ref") or {}).get("brought_deed")):
        return _act_brought(conn, pid, m, verb, today)
    if verb == "table":
        return _case_rec_done(conn, m, _act_table(conn, pid, m, args, today, v), "retabled")
    if verb in ("grant", "refuse", "hold_firm", "relent", "bargain"):
        return _act_petition(conn, pid, m, verb)
    if verb in ("decree", "answer", "release"):
        return _case_rec_done(conn, m, _act_decree(conn, pid, m, "decree" if verb == "release" else verb,
                                                   args, v), "lapsed")
    if verb == "hear":
        return _act_hear(conn, m)
    if verb == "delegate":
        return _act_delegate(conn, pid, m, today)
    return _fail("That cannot be done with this matter.")


def _act_brought(conn, pid, m, verb, today):
    """A crime brought to the lord (crime-flow C3): open a case on it (cases_api.open_case: his
    own lands, belief-blind; the card folds into the case's own), let it lie (it leaves Before
    You; the deed stays in the book and the wronged keep their own roads to press it), or keep it
    quiet (he asks the bearer and the wronged to hold their tongues - the hush the other askers
    write, hush_how 'asked', no roll: word_spread.lapse_hushes breaks it when regard sours - then
    as let it lie)."""
    did = (m.get("ref") or {}).get("brought_deed") or (m.get("ref") or {}).get("deed_id") or ""
    if not did:
        return _fail("That matter is already settled.", settled=True)
    if verb == "open_case":
        try:
            import cases_api
            r = cases_api.open_case(conn, pid, did, minute=_now_abs_of(conn))
        except Exception as exc:
            print(f"[matters] open_case failed for {did}: {exc}")
            return _fail("No case can be opened on it now.")
        if not r.get("ok"):
            return _fail(r.get("reason") or "No case can be opened on it.")
        if not (m.get("ref") or {}).get("brought_deed"):
            # a skim card is NOT settled by opening its case: the finding stands and folds onto the
            # case's own card (_fold_skim_deed), its Dismiss the steward with it
            _settle_bookkeeping(conn, m)
        bump_epoch()
        return {"ok": True, "reason": "", "case_id": r.get("case_id") or "",
                "lines": ["It is a case already: it stands in your hand." if r.get("existing")
                          else "You open a case on it. Whom to send to look into it is yours to choose."]}
    lines = []
    if verb == "keep_quiet":
        from db import deeds
        asked = []
        try:
            src = _rows(conn, "MATCH (c:Character {id: $p})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                              "RETURN coalesce(r.source, '')", {"p": pid, "d": did})
            d = deeds.get(conn, did) or {}
            souls = [c for c in dict.fromkeys(((src[0][0] if src else "") or "",
                                               d.get("victim_id") or "")) if c and c != pid]
            alive = {r_[0] for r_ in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = false "
                      "RETURN c.id", {"ids": souls})} if souls else set()
            if deeds.has_word_cols(conn):
                for c in souls:
                    if c not in alive:
                        continue
                    hit = _rows(conn, "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                                      "SET r.hushed_by = $by, r.hush_day = $day, r.hush_how = 'asked' "
                                      "RETURN c.id", {"c": c, "d": did, "by": pid, "day": int(today)})
                    if hit:
                        asked.append(c)
        except Exception as exc:
            print(f"[matters] keep_quiet hush skipped for {did}: {exc}")
        names = [_label_of(conn, pid, c) for c in asked]
        lines.append(f"You ask {' and '.join(names)} to say nothing more of it." if names
                     else "There is no one to ask to keep it quiet; you let it lie.")
    _mark_witnessed(conn, did, verb)
    _settle_bookkeeping(conn, m)
    if verb == "let_lie":
        lines.append("You let it lie. It stays in the Deeds book.")
    return {"ok": True, "reason": "", "lines": lines}


def _act_visit(conn, pid, m, verb, args):
    """The lord's word on a visit proposed to him (db/visits.py): agree, decline,
    or ask for another day - in which case the proposer answers AGAIN at once
    (visits.apply_npc_answer: the same rule he answered the lord's own
    proposals by). Reached face to face (parley chip) or when the lord's letter
    lands on the proposer (matter_post.on_delivered), never from the book. The
    day is re-judged here: a visit that has become impossible since the card
    was drawn is refused, in words."""
    from db import visits
    vid = (m.get("ref") or {}).get("visit_id") or ""
    v = visits.get(conn, vid)
    if v is None or v["state"] != "proposed" or visits.answerer_cid(v) != pid:
        return _fail("That visit is already settled.", settled=True)
    guest, host = v["guest"], v["host"]
    purpose = v.get("purpose") or ""
    stay = int(v.get("stay_days") or visits.DEFAULT_STAY_DAYS)
    arrive = int(v["arrive_day"])
    other = visits.proposer_cid(v)
    nm = _label_of(conn, pid, other)
    lord_is_host = host == pid
    if verb in ("receive", "will_come"):
        ok, why = visits.verdict(conn, guest, host, arrive, purpose, stay, ignore_id=vid)
        if not ok:
            return _fail(visits.reason_text(why))
        visits.record_last(conn, vid, pid, "yes")
        if not visits.agree(conn, vid):
            return _fail("That visit is already settled.", settled=True)
        bump_epoch()
        return {"ok": True, "reason": "", "lines": [
            (f"You will receive {nm} on {_date_words(arrive)}." if lord_is_host
             else f"You will go to {nm} on {_date_words(arrive)}.")]}
    if verb in ("not_now", "decline"):
        visits.record_last(conn, vid, pid, "no")
        if not visits.decline(conn, vid):
            return _fail("That visit is already settled.", settled=True)
        bump_epoch()
        return {"ok": True, "reason": "", "lines": [
            (f"You send word to {nm} that it cannot be now." if lord_is_host
             else f"You send word to {nm} that you cannot come.")]}
    # another_time: a day of his own naming (a date picker's arrive_day, or a
    # choice the card offered)
    raw = args.get("arrive_day") if args.get("arrive_day") not in (None, "") else args.get("choice")
    try:
        day = int(raw)
    except (TypeError, ValueError):
        return _fail("Name the day you would have it.")
    ok, why = visits.verdict(conn, guest, host, day, purpose, stay, ignore_id=vid)
    if not ok:
        return _fail(visits.reason_text(why))
    if day < visits.earliest_arrive(conn, guest, host, pid):
        return _fail(visits.reason_text("too_soon"))
    visits.record_last(conn, vid, pid, "another_time", day)
    visits.counter(conn, vid, day, pid)
    lines = [f"You ask {nm} for {_date_words(day)} instead."]
    r = visits.apply_npc_answer(conn, vid, sync=True)       # the lord's own act: he is waiting
    if r:
        if r["answer"] == "yes":
            lines.append(f"{nm} agrees: {_date_words(day)}.")
        elif r["answer"] == "no":
            lines.append(f"{nm} cannot, and the visit is off.")
        else:
            lines.append(f"{nm} proposes {_date_words(r['arrive_day'])} instead.")
    bump_epoch()
    return {"ok": True, "reason": "", "lines": lines}


def _act_rec(conn, pid, m, verb):
    """Seal / Refuse the council's carried advice, Overrule / Let stand its
    rejection (the council sits without you, D2). The fresh docket act() just
    built already proved the source still produces the matter (a prisoner gone,
    a case settled elsewhere: the rec would have lapsed, the card with it); what
    is re-validated here is the rest - the officer who weighed it, and whether
    the deed can still be done (coin, work already begun) - and a rec that no
    longer holds LAPSES with the reason in plain words. Idempotent: a second
    Seal finds it dealt with."""
    from db import council_recs as cr
    from db import council_division as cdiv
    tid = m.get("title_id") or ""
    key = (m.get("ref") or {}).get("rec_key") or (m.get("council_rec") or {}).get("key") or ""
    rec = cr.get(conn, tid, key) if (tid and key) else None
    if not rec or rec.get("status") != "pending":
        return _fail("The council's advice on that is already dealt with.", settled=True)
    verdict = rec.get("verdict")
    if verb in ("seal", "rec_refuse") and verdict != "carried":
        return _fail("That is not a thing to do with the council's advice here.")
    if verb in ("overrule", "let_stand") and verdict != "rejected":
        return _fail("That is not a thing to do with the council's advice here.")
    mo = rec.get("motion") or {}
    spec = {"kind": mo.get("kind") or "", "args": dict(mo.get("args") or {}),
            "fiscal_key": mo.get("fiscal_key") or (m.get("ref") or {}).get("fiscal_key", "")}
    seated = list(rec.get("seated") or [])
    real = _valid_motion(spec)
    line = _matter_text(m)

    def lapsed(why):
        cr.resolve(conn, tid, key, "lapsed")
        bump_epoch()
        return _fail(f"The council's advice no longer holds: {why}", lapsed=True)

    if verb in ("rec_refuse", "let_stand"):
        try:
            cdiv.settle_fiscal_ex(conn, pid, tid, spec, False, "council", seated=seated)
        except Exception as exc:
            print(f"[matters] council advice settle skipped: {exc}")
        cr.resolve(conn, tid, key, "refused")
        bump_epoch()
        text = (f"You refuse it; the council's advice is set aside: {line}." if verb == "rec_refuse"
                else f"You let the council's refusal stand: {line}.")
        return {"ok": True, "reason": "", "lines": [text], "carried": False}

    # seal / overrule: the deed itself
    if not real:
        cr.resolve(conn, tid, key, "sealed")
        try:
            settle_on_agenda(conn, spec if spec["kind"] else None, m.get("id") or "")
        except Exception as exc:
            print(f"[matters] council advice agenda settle skipped: {exc}")
        bump_epoch()
        text = ("You set your seal to the council's advice" if verb == "seal"
                else "You overrule the council") + f": {line}. The doing of it is yours."
        return {"ok": True, "reason": "", "lines": [text], "carried": True}
    if verb == "seal" and rec.get("officer_cid"):
        seat = cdiv.MOTION_SEAT.get(spec["kind"])
        if seat:
            fe = _fe()
            now = cdiv._officer_cid(conn, fe, fe._load_state(conn), tid, seat, seated, pid=pid)
            if now and now != rec["officer_cid"]:
                return lapsed(f"another now holds the {seat}'s seat.")
    if verb == "seal":
        r = cdiv.settle_fiscal_ex(conn, pid, tid, spec, True, "council", seated=seated)
    else:
        r = cdiv.settle_fiscal_ex(conn, pid, tid, spec, True, "decree", against=True,
                                  seated=seated)
    if not r.get("ok"):
        return lapsed(_human(r.get("reason")).rstrip(".") + ".")
    cr.resolve(conn, tid, key, "sealed")
    bump_epoch()
    text = (f"Sealed, as the council advised: {line}." if verb == "seal"
            else f"You overrule the council, and it is done: {line}.")
    return {"ok": True, "reason": "", "lines": [text], "carried": True}


def _act_hear(conn, m):
    """Mark a hall case to be heard FIRST at the next moot (the marker
    moot_docket already sorts on); the moot, not the docket, hears it."""
    from db import justice_engine as je
    case = je.case_of(conn, m["ref"]["case_id"])
    if not case or case["state"] != "accused":
        return _fail("That case is not before the moot.")
    det = case.get("detail_obj") or {}
    det["hear_next"] = True
    case["detail_obj"] = det
    je._save_case_detail(conn, case)
    bump_epoch()
    return {"ok": True, "reason": "", "lines": ["It will be heard first at the next moot."]}


def _act_delegate(conn, pid, m, today):
    """HAND IT TO THE OFFICER of the seat the motion belongs to (fiscal motions
    only, v1). He decides by his own stake if he has one in it (the same stakes
    reader the council votes by), else by a keyed die that carries at 0.6; a
    carried decision is APPLIED through the council's one settle door and TOLD
    (a tiding on the Council's page). Always the officer's word, never silent."""
    from db import council_division as cdiv
    from db import drama_engine as de
    from db import finance_sweep as fsw
    mo = m["motion"] or {}
    seat = cdiv.MOTION_SEAT.get(mo.get("kind"), "steward")
    cid, name = _seat_officer(conn, {"pid": pid}, seat)
    if not cid:
        return _fail(f"No {seat} sits at your table.")
    fkey = m["ref"].get("fiscal_key", "")
    raw = stakes_raw(conn, pid, mo["kind"], mo.get("args"), m["title_id"], fkey)
    mine = next((s for s in raw if s["cid"] == cid), None)
    if (m.get("ref") or {}).get("opening_works"):
        carries = True                 # his own Day-1 proposal, handed back to him: he sees to it
    elif mine:
        carries = mine["side"] == "for"
    else:
        carries = de.h01(f"delegate|{m['id']}|{today}") < 0.6
    spec = {"kind": mo["kind"], "args": dict(mo.get("args") or {}), "fiscal_key": fkey}
    r = cdiv.settle_fiscal_ex(conn, pid, m["title_id"], spec, carries, "officer")
    who = f"The {seat}" + (f", {name}," if name else ",")
    line_of = _matter_text(m)
    # the officer's own pronoun (a steward may be a woman - bug inbox 10-31)
    him = "him"
    try:
        g_row = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.gender", {"c": cid})
        if g_row and str(g_row[0][0] or "").upper().startswith("F"):
            him = "her"
    except Exception as exc:
        print(f"[matters] delegate gender read skipped: {exc}")
    if carries and r["ok"]:
        text = f"{who} saw to it as you handed it {him}: {line_of}."
    elif carries:
        text = (f"{who} meant to see to it as you handed it {him}, but it could "
                f"not be done: {line_of} ({r['reason']}).")
    else:
        text = f"{who} would not do it as you handed it {him}: {line_of}."
    try:
        fe = _fe()
        state = fe._load_state(conn)
        if not carries and fkey in ("steward_ask", "marshal_ask"):
            # his own ask, handed back to him and refused: it is answered - it
            # does not stand in the docket to be handed on again this month
            from db import finance_matters as fmat
            fmat.mark_heard(state, m["title_id"], fkey)
        fsw.push_tiding(state, text)
        fe._save_state(conn, state)
    except Exception as exc:
        print(f"[matters] delegate tiding skipped: {exc}")
    bump_epoch()
    if carries and not r["ok"]:
        return {"ok": False, "reason": _human(r["reason"]), "lines": [text]}
    return {"ok": True, "reason": "", "lines": [text], "carried": bool(carries)}


def _matter_text(m):
    return str(m.get("line") or "the matter").rstrip(".")


def _choice_motion(m, choice):
    """The motion a decree's CHOICE stands for, or None. A grievance is pressed
    or pardoned; the instrument's answers and a prisoner's fates have their own
    doors."""
    ref = m["ref"]
    if m["kind"] == "grievance":
        if choice == "press":
            return m["motion"]
        if choice == "pardon":
            return {"kind": "pardon_case",
                    "args": {"case_id": ref.get("case_id", ""),
                             "name": ref.get("doer_name", ""),
                             "matter": ref.get("matter", "")}}
    if (ref or {}).get("motions"):
        for mo in ref["motions"]:
            if mo.get("id") == choice or mo.get("kind") in (choice, f"econ_{choice}"):
                _cm = {"kind": mo["kind"], "args": dict(mo.get("args") or {})}
                if mo.get("fiscal_key"):
                    _cm["fiscal_key"] = mo["fiscal_key"]   # (the skim card's heard-guard reads it)
                return _cm
    if m.get("source") == "petition" and m.get("kind") == "petition" and choice in ("grant", "refuse"):
        return {"kind": "answer_petition",
                "args": {"petition_id": (ref or {}).get("petition_id") or m.get("id", ""),
                         "choice": choice,
                         "name": (ref or {}).get("name", ""),
                         "ask": (ref or {}).get("ask", "")}}
    # the P6b sources: one word each, carrying the motion the adapter built
    # (a sanctuary's pardon, a reported deed pressed, a feud's peace)
    only = {"sanctuary": "pardon", "reported_deed": "press", "feud": "peace"}
    if m["kind"] in only:
        return m["motion"] if choice == only[m["kind"]] else None
    if m["kind"] == "succession" and choice in CLAUSES:
        return {"kind": "succession_clause",
                "args": {"cid": ref.get("cid", ""), "clause": choice,
                         "name": ref.get("name", "")}}
    return None


def _act_petition(conn, pid, m, verb):
    """GRANT or REFUSE a petition: petitions.answer, the one door the council's
    answer_petition motion uses too. A word given leaves every agenda it was on."""
    from db import petitions
    r = petitions.answer(conn, pid, m["ref"]["petition_id"], verb)
    if r.get("ok"):
        _settle_bookkeeping(conn, m)
    return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
            "lines": list(r.get("lines") or [])}


def _act_contract(conn, pid, m, verb, args):
    """A match contract's verb (deed reactions P3): the lord's answer to a
    proposal made to him, telling one of his own side face to face, or
    sending his chancellor / herald (db/contracts.act)."""
    from db import contracts
    r = contracts.act(conn, pid, m["ref"]["iid"], verb, args)
    if r.get("ok"):
        bump_epoch()
    out = {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
           "lines": list(r.get("lines") or [])}
    if r.get("needs"):
        out["needs"] = r["needs"]
    return out


def _prisoner_fate(m, args):
    """(fate, error) a docket prisoner's decree / table names: `fate`, else
    `choice` (the chips and an older client send choice). A fate whose choice
    carries `options` (the priced ransom) is never decreed from the docket
    without its argument - the price is set in the Prisoners window, never
    guessed here."""
    fate = str(args.get("fate") or args.get("choice") or "")
    if not fate:
        return "", None
    pick = next((c for c in (m.get("ref") or {}).get("fates") or []
                 if c.get("id") == fate), None)
    if pick and pick.get("options") and args.get("arg") in (None, ""):
        return fate, "Set the price in the Prisoners window."
    return fate, None


def _act_table(conn, pid, m, args, today, verb=None):
    title_id = m["title_id"] or (lord_title(conn, pid) or {}).get("id", "")
    if m["source"] == "petition":
        choice = str(args.get("choice") or "")
        picks = {c["id"]: c for c in (verb or {}).get("choices") or []}
        if not choice:
            return _fail("Choose the answer to put to the council.", needs=["choice"])
        if choice not in picks:
            return _fail("A petition is granted or refused.")
        if not picks[choice].get("enabled", True):
            return _fail(picks[choice].get("why_not") or "That cannot be done.")
        ref = m["ref"]
        r = table(conn, title_id, m["id"], "answer_petition",
                  {"petition_id": ref["petition_id"], "choice": choice,
                   "name": ref.get("name", ""), "ask": ref.get("ask", ""),
                   "role": ref.get("role", "")}, today)
        return {"ok": r["ok"], "reason": r["reason"],
                "lines": ["The matter is set down for the council's next sitting."]
                if r["ok"] else []}
    if m["source"] == "succession":
        choice = str(args.get("choice") or "")
        picks = {c["id"]: c for c in (verb or {}).get("choices") or []}
        if not choice:
            return _fail("Choose the clause to put to the council.", needs=["choice"])
        if choice not in picks:
            return _fail("That is not a clause the succession takes.")
        ref = m["ref"]
        r = table(conn, title_id, m["id"], "succession_clause",
                  {"cid": ref["cid"], "clause": choice, "name": ref.get("name", "")},
                  today)
        return {"ok": r["ok"], "reason": r["reason"],
                "lines": ["The matter is set down for the council's next sitting."]
                if r["ok"] else []}
    if m["source"] == "statecraft":
        choice = str(args.get("choice") or "")
        valid = [c["id"] for c in (verb or {}).get("choices") or []]
        if not choice:
            return _fail("Choose the answer to put to the council.", needs=["choice"])
        if choice not in valid:
            return _fail("That is not an answer this letter takes.")
        r = table(conn, title_id, m["id"], "answer_instrument",
                  {"iid": m["ref"]["iid"], "choice": choice, "kind": m["kind"],
                   "from_name": m["ref"].get("from_name", "")}, today)
        return {"ok": r["ok"], "reason": r["reason"],
                "lines": ["The matter is set down for the council's next sitting."]
                if r["ok"] else []}
    if m["kind"] == "prisoner":
        fate, bad = _prisoner_fate(m, args)
        if not fate:
            return _fail("Name the fate to put to the council.", needs=["fate"])
        if bad:
            return _fail(bad)
        from db import dungeon
        r = dungeon.queue_council(conn, pid, m["ref"]["cid"], fate, args.get("arg"))
        bump_epoch()
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": list(r.get("lines") or [])}
    if (m["source"] in ("finance", "opening") or (m.get("ref") or {}).get("motions")) and (verb or {}).get("choices"):
        choice = str(args.get("choice") or "")
        picks = {c["id"]: c for c in (verb or {}).get("choices") or []}
        if not choice:
            return _fail("Choose the motion to put to the council.", needs=["choice"])
        pick = picks.get(choice) or picks.get(f"econ_{choice}")
        if pick is None:
            return _fail("That is not a motion this matter takes.")
        if not pick.get("enabled", True):
            return _fail(pick.get("why_not") or "That cannot be done.")
        motion = _choice_motion(m, pick["id"]) or m["motion"]
        r = table(conn, title_id, m["id"], motion["kind"], motion["args"], today)
        return {"ok": r["ok"], "reason": r["reason"],
                "lines": ["The matter is set down for the council's next sitting."]
                if r["ok"] else []}
    motion = m["motion"]
    r = table(conn, title_id, m["id"], motion["kind"], motion["args"], today)
    return {"ok": r["ok"], "reason": r["reason"],
            "lines": ["The matter is set down for the council's next sitting."]
            if r["ok"] else []}


def _act_decree(conn, pid, m, verb, args, verb_obj=None):
    src = m["source"]
    if m["kind"] == "witnessed_deed" and verb == "decree":
        return _act_witnessed(conn, pid, m, args, verb_obj)
    if src == "statecraft":
        from db import diplomacy, protection as _prot_reg  # noqa: F401
        choice = str(args.get("choice") or "")
        if not choice:
            return _fail("Choose an answer.", needs=["choice"])
        r = diplomacy.answer(conn, m["ref"]["iid"], choice)
        if r.get("ok"):
            _settle_bookkeeping(conn, m)      # a tabled answer leaves the agenda
        return {"ok": bool(r.get("ok")), "reason": _human(r.get("reason")) if not r.get("ok") else "",
                "lines": list(r.get("lines") or [])}
    if verb == "answer":
        return _fail("This matter takes no answer.")
    if m["kind"] == "paternity":
        from db import paternity
        ref = m.get("ref") or {}
        choice = str(args.get("choice") or "")
        if not choice:
            return _fail("Choose what you do.", needs=["choice"])
        choices = (
            (verb_obj or {}).get("choices")
            or m.get("_decree_choices")
            or next((v.get("choices") for v in (m.get("verbs") or []) if v.get("id") == "decree"), None)
            or []
        )
        pick = next((c for c in choices if c["id"] == choice), None)
        if pick is None:
            return _fail("That is not a thing you may do about it.")
        if not pick.get("enabled", True):
            return _fail(pick.get("why_not") or "That cannot be done.")
        now_minute = _now_abs_of(conn)
        r = paternity.apply(conn, pid, ref["decision"], choice, now_minute,
                            deed_id=ref.get("deed_id") or "")
        if not r.get("ok"):
            return _fail("That matter is already settled.", settled=True)
        _settle_bookkeeping(conn, m)
        msg = f"{pick.get('label') or choice}."
        return {"ok": True, "reason": "", "message": msg, "lines": [msg], "choice": choice}
    if m["kind"] == "faith_policy":
        choice = str(args.get("choice") or "")
        if choice not in ("tolerate", "encourage", "enforce"):
            return _fail("Choose how the county is to be treated.", needs=["choice"])
        from db import faith_policy, regency
        if regency.under_regency(conn, pid):
            return _fail("The regent holds the seal.")
        r = faith_policy.set_policy(conn, m["ref"]["title_id"], choice, pid, _today(conn))
        if r.get("ok"):
            _settle_bookkeeping(conn, m)
        how = {"tolerate": "tolerated", "encourage": "encouraged toward your faith",
               "enforce": "made to take your faith"}[choice]
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "",
                "lines": ([f"{m['ref'].get('county') or 'The county'} is to be {how}."]
                          if r.get("ok") else [])}
    if m["kind"] == "prisoner":
        fate, bad = _prisoner_fate(m, args)
        if not fate:
            return _fail("Name the fate you decree.", needs=["fate"])
        if bad:
            return _fail(bad)
        from db import dungeon
        r = dungeon.act(conn, {"cid": m["ref"]["cid"], "fate": fate,
                               "arg": args.get("arg"), "arg2": args.get("arg2")})
        if r.get("ok"):
            _settle_bookkeeping(conn, m)
        return {"ok": bool(r.get("ok")), "reason": "" if r.get("ok") else _human(r.get("reason")),
                "lines": list(r.get("lines") or [])}
    motion = m["motion"]
    if (verb_obj or {}).get("choices"):
        # a grievance (press or pardon) and the P6b sources: the decree names its
        # choice, and the choice names the motion
        choice = str(args.get("choice") or "")
        if not choice:
            return _fail("Choose what you decree.", needs=["choice"])
        pick = next((c for c in verb_obj["choices"]
                     if c["id"] in (choice, f"econ_{choice}")), None)
        if pick is None:
            return _fail("That is not a thing you may decree here.")
        if not pick.get("enabled", True):
            return _fail(pick.get("why_not") or "That cannot be done.")
        if m["kind"] == "inquiry" and pick["id"] == "lead_inquiry":
            from db import cover_up as _cu_ld
            r_ld = _cu_ld.assign_investigator(conn, pid, (m.get("ref") or {}).get("case_id") or "", pid, now_min=_now_abs_of(conn))
            if not r_ld.get("ok"): return _fail(r_ld.get("reason") or "That cannot be done.")
            bump_epoch()
            return {"ok": True, "reason": "", "lines": ["You take the inquiry into your own hands."]}
        motion = _choice_motion(m, pick["id"])
    if not _valid_motion(motion):
        return _fail("There is no word of yours to give on it.")
    if (motion or {}).get("kind") in STRATEGIC_MOTION_KINDS or (motion or {}).get("kind") in FEUDAL_MOTION_KINDS:
        r = apply_strategic_motion(conn, pid, m["title_id"], motion["kind"], motion.get("args") or {}, by="decree")
        if r.get("ok"): _settle_bookkeeping(conn, m)
        return {"ok": bool(r.get("ok")), "reason": r.get("reason") or "", "lines": list(r.get("lines") or [])}
    from db import finance_sweep
    fe = _fe()
    r = finance_sweep.apply_decision(conn, fe, pid, m["title_id"], motion, by="decree")
    if r.get("ok"):
        extra, mk = [], (motion or {}).get("kind")
        if mk == "close_inquiry":
            from db import cover_up as _cu_br
            extra = list((_cu_br.on_inquiry_buried(conn, pid, (motion.get("args") or {}).get("case_id") or "",
                                                   disposition=(motion.get("args") or {}).get("disposition") or "no_fault",
                                                   now_min=_now_abs_of(conn)) or {}).get("lines") or [])
        elif mk == "inquire":
            from db import case_trail as _ct_in, cover_up as _cu_in, justice_engine as _je_in
            _ci = (motion.get("args") or {}).get("case_id") or ""
            _ka = _je_in.case_of(conn, _ci) if _ci else None
            if _ka and _ct_in.trail_of(conn, _ka.get("deed_id") or "").get("spec") == "found_slain":
                _cu_in.assign_investigator(conn, pid, _ci, (motion.get("args") or {}).get("officer_cid") or "", now_min=_now_abs_of(conn), deferred=True)
        _settle_bookkeeping(conn, m)
        return {"ok": True, "reason": "", "lines": (list(r.get("lines") or []) or _decree_lines(conn, m, motion, r)) + extra}
    return {"ok": False, "reason": _human(r.get("reason") or r.get("error")), "lines": []}


def _decree_lines(conn, m, motion, res):
    """What the lord is told when he decrees one of the P6b matters (UI
    narration, fixed). A grievance's decree has told him nothing before and
    still does not."""
    ref = m.get("ref") or {}
    kind = m["kind"]
    if kind == "reported_deed":
        court = ""
        if res.get("case_id"):
            from db import justice_engine as je
            court = (je.case_of(conn, res["case_id"]) or {}).get("court") or ""
        before = {"shire": "the shire court", "church": "the church court"}.get(
            court, "your moot")
        when = (f" on {res['quarter']}, {res['date']}" if res.get("date") and res.get("quarter")
                else f" on {res['date']}" if res.get("date") else "")
        return [f"{ref.get('doer_name') or 'They'} will answer for it before {before}{when}."]
    if kind == "sanctuary":
        margs = (motion or {}).get("args") or {}
        return [_cap(f"{margs.get('name') or 'the fugitive'} is pardoned of "
                     f"{margs.get('matter') or 'the charge'}.")]
    if kind == "feud":
        return [f"You command the peace; {ref.get('name') or 'they'} lays the quarrel down."]
    if kind == "succession":
        clause = ((motion or {}).get("args") or {}).get("clause")
        return [f"{ref.get('name') or 'The child'} will stand in the succession "
                f"{'by age' if clause == 'full' else 'behind every trueborn sibling'}."]
    if m.get("source") == "opening" or (res or {}).get("effect_line"):
        el = str((res or {}).get("effect_line") or effect_summary(conn, motion) or "").strip()
        if el:
            return [el.rstrip(".") + "."]
    return []


# ------------------------------------------------- the P6b motions' apply bodies
# apply_decision (finance_sweep) calls these two; the carried motion and the
# lord's decree are the same word through the same door.

def settle_feud(conn, pid, thread_id):
    """The lord commands the peace (motion kind settle_feud): the feud thread is
    resolved (detail.flags.outcome 'lord_peace', state 'culminated'), its beats
    that have not yet been staged are cancelled (a future 'scheduled' beat goes
    'stale'; one live right now is let finish), and the feuder's regard of the
    lord moves FEUD_PEACE_REGARD once (the lord took notice). The thread must
    still be running and aimed at THE LORD: commanded twice, the second is
    refused as already settled. drama_engine has no resolve path of its own for
    a feud - its culmination writes flags.outcome and the state, which this does
    by the lord's word instead of the day's."""
    from db import drama_engine as de
    th = de._load_thread_or_plot_ev(conn, thread_id)
    if not th or th.get("type") != "drama_thread" or th.get("template_key") != "feud":
        return {"ok": False, "reason": "no such quarrel"}
    if th["target_id"] != pid:
        return {"ok": False, "reason": "that quarrel is not with you"}
    if th["state"] != "active":
        return {"ok": False, "reason": "the quarrel is already settled"}
    now = int(de.now_abs(conn))
    beats = de._load_thread_beats(conn, th["id"])
    for bev in beats:
        if bev["state"] == "scheduled":
            # EVERY scheduled beat goes stale, not only a future one: an overdue
            # beat still 'scheduled' (the pulse had not reached it) would fire
            # after the lord commanded the peace.
            de._set_state(conn, bev, "stale")
    flags = th["detail_obj"].setdefault("flags", {})
    flags["cancel_after"] = len(beats) - 1 if beats else -1
    flags["outcome"] = "lord_peace"
    flags["culmination_fired"] = True
    flags["culminated"] = True
    de._save_detail(conn, th)
    de._set_state(conn, th, "culminated")
    de._bump_edge(conn, th["subject_id"], pid, "OPINION_OF", FEUD_PEACE_REGARD)
    bump_epoch()
    return {"ok": True, "thread_id": th["id"], "feuder": th["subject_id"]}


def set_succession_clause(conn, pid, cid, clause):
    """Rule the clause of a LEGITIMISED child of the lord (motion kind
    succession_clause): 'full' - they stand by age - or 'beaufort' - behind every
    trueborn sibling. Recorded once in matters_state["clauses"] (never a column;
    death_engine._kids_of / order_heirs read it), the HEIR_TO ranks of every
    title the lord holds or is heir to are rewritten at once, and the displaced
    side takes a grievance: 'full' - the first trueborn sibling who ranks behind
    the child in the title's own order, and that sibling's living mother, take
    -10 of the lord (nobody, when none ranks behind him); 'beaufort' - the
    child's own opinion of him -10 (drama_engine's _bump_edge). Refused when the child is dead, not legitimised, has no
    trueborn sibling to be set against, or the clause is already ruled."""
    if clause not in CLAUSES:
        return {"ok": False, "reason": "no such clause"}
    row = next((k for k in _lord_kids(conn, pid) if k[0] == cid), None)
    if not row or row[4]:
        return {"ok": False, "reason": "no such child stands to be ruled on"}
    if row[3] != "legitimized":
        return {"ok": False, "reason": "the child is not legitimised"}
    ms = load_matters_state(conn)
    if cid in (ms.get("clauses") or {}):
        return {"ok": False, "reason": "the clause is already ruled"}
    sibs = succession_siblings(conn, pid, cid)
    if not sibs:
        return {"ok": False, "reason": "no trueborn sibling stands to be set against"}
    # 'full': who the child actually DISPLACES, read BEFORE the ruling is stored
    # (the law's order with the child standing by age): the first trueborn
    # sibling who ranks behind him, and that sibling's living mother. Nobody
    # ranked behind him (he was already last, or the law keeps the trueborn
    # ahead) -> nobody is wronged.
    wronged_all = [cid]
    if clause == "full":
        wronged_all = _displaced_by(conn, pid, cid, sibs)
    ms.setdefault("clauses", {})[cid] = clause
    save_matters_state(conn, ms)
    from db import drama_engine as de
    for w in wronged_all:
        de._bump_edge(conn, w, pid, "OPINION_OF", CLAUSE_GRIEVANCE)
    wronged = wronged_all[0] if wronged_all else ""
    refreshed = 0
    try:
        from db import death_engine
        death_engine.ensure_schema(conn)
        # every title whose line the lord's children stand in: those he holds,
        # and those he is himself heir to (his own children stand in his place)
        tids = sorted({t[0] for t in _rows(
            conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id", {"p": pid})}
                      | {t[0] for t in _rows(
            conn, "MATCH (p:Character {id: $p})-[:HEIR_TO]->(t:TitleNode) "
                  "RETURN t.id ORDER BY t.id", {"p": pid})})
        for tid in tids:
            refreshed += 1 if death_engine.refresh_heirs(conn, tid) else 0
    except Exception as exc:
        print(f"[matters] succession heirs refresh skipped: {exc}")
    bump_epoch()
    return {"ok": True, "clause": clause, "cid": cid, "wronged": wronged,
            "wronged_all": wronged_all, "titles_refreshed": refreshed}


def _first(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _displaced_by(conn, pid, cid, sibs):
    """[cid, ...] a legitimised child 'full' ruling displaces: the first living
    trueborn sibling who ranks BEHIND the child in the lord's title's own
    succession order (order_heirs with its law), then that sibling's living
    mother (never the lord). [] when no trueborn sibling ranks behind him."""
    from db import death_engine
    title = council_title(conn, pid)
    tid = (title or {}).get("id") or ""
    if not tid:
        row = _first(conn, "MATCH (p:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode) "
                           "RETURN t.id ORDER BY t.id", {"p": pid})
        tid = row[0] if row else ""
    law = ""
    if tid:
        row = _first(conn, "MATCH (t:TitleNode {id: $t}) RETURN t.succession_law", {"t": tid})
        law = (row[0] if row else "") or ""
    ordered = [k["cid"] for k in death_engine.order_heirs(
        death_engine._kids_of(conn, pid), law)]
    if cid not in ordered:
        return []
    behind = [c for c in ordered[ordered.index(cid) + 1:] if c in set(sibs)]
    if not behind:
        return []
    out = [behind[0]]
    for par in death_engine._parents_of(conn, behind[0]):
        if par == pid:
            continue
        row = _first(conn, "MATCH (c:Character {id: $c}) "
                           "WHERE coalesce(c.is_dead, false) = false AND c.gender = 'Female' "
                           "RETURN c.id", {"c": par})
        if row:
            out.append(row[0])
    return out


# ------------------------------------------------------------ the pulse summary

_EPOCH = 0
_SUMMARY = {"key": None, "val": None}


def bump_epoch():
    """Invalidate the pulse summary: called by every write this module makes
    (an act, the agenda, a deferral) so the lord's own act is never answered
    with a stale count."""
    global _EPOCH
    _EPOCH += 1
    _OPENING_WORKS_CACHE[0] = None
    return _EPOCH


def epoch():
    return _EPOCH


_DOCKET = {"key": None, "val": None}
_RAW = {"key": None, "val": None}
_SWEPT = {"key": None}


def raw_docket(conn, pid=None):
    """The docket UNFILTERED (held cards included), cached on (conn, pid, day,
    hour, epoch): what the council, the sweep and the engines read."""
    pid = pid or player_id(conn)
    day, hour = _clock(conn)
    key = (id(conn), pid, day, hour, _EPOCH)
    if _RAW["key"] == key:
        return _RAW["val"]
    val = build(conn, pid, False)[0]
    key = (id(conn), pid, day, hour, _EPOCH)     # AFTER the read: a bump during it
    _RAW["key"] = key
    _RAW["val"] = val
    return val


def cached_docket(conn, pid=None):
    """The docket the lord sees, cached on (conn, pid, day, hour, epoch) - the
    sitting's state endpoint is polled every turn and must not rebuild it each
    time; any write that matters bumps the epoch (a hold or release too)."""
    pid = pid or player_id(conn)
    day, hour = _clock(conn)
    from db import bearer
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())
    if _DOCKET["key"] == key:
        return _DOCKET["val"]
    val = bearer.visible(conn, raw_docket(conn, pid))
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())     # AFTER the read: a bump during it
    _DOCKET["key"] = key
    _DOCKET["val"] = val
    return val


def refresh_holds(conn, pid=None):
    """Register what is newly minted for its bearer (db/bearer.sweep): the
    pulse's half, once per (day, hour, epoch). A write, so it is never part of
    summary() or docket(); pulse_summary and view() call it first."""
    pid = pid or player_id(conn)
    day, hour = _clock(conn)
    key = (id(conn), pid, day, hour, _EPOCH)
    if _SWEPT["key"] == key:
        return 0
    from db import bearer
    made = bearer.sweep(conn, pid, raw_docket(conn, pid), day)
    _SWEPT["key"] = (id(conn), pid, day, hour, _EPOCH)
    return made


def card_for(conn, spec, pid=None, title_id=""):
    """The matter dict (the docket's own, with its verbs) of what is before the
    table: the docket matter whose motion identity or derived id is `spec`'s;
    else a card made from the agenda item behind it; else None. For
    /api/council/state's matter_card."""
    if not spec or not spec.get("kind"):
        return None
    mid = matter_id_for(spec["kind"], spec.get("args"))
    for m in raw_docket(conn, pid):      # the table sees held cards: its officers are in the room
        if m["id"] == mid or _match_card_motion(m, spec) is not None                 or (m["ref"].get("agenda_id") or "") == mid:
            # a sitting that takes a matter has heard it: its hold ends (a council
            # convened before the officer's letter was read, the baked matter)
            _release_heard(conn, m["id"])
            return m
    return None


# ------------------------------------------------------- matters in a parley
# Matters epic P5 (plans/matters.md B7 point 4): the matters that ARE a soul of
# the talk, offered as a chip group (GET /api/parley/matters) and carried out by
# the `matter` chip token (main._deed_chips -> resolve_chip -> act). NEVER the
# whole docket pass: the military adapter (lawful_causes builds a world context)
# is skipped and the stakes reader is left out - a parley offers verbs, and it
# is asked after every turn.

PARLEY_MATTERS_MAX = 6
# Agenda housekeeping belongs to the Before You book, not to a talk.
_HOUSEKEEPING_VERBS = ("untable", "undefer", "reorder")
_PARLEY_SKIP = ("military", "blackmail", "council_turning", "rising")   # blackmail: a demand in a talk has its own chips (ruling c7.1 A)
_PARLEY_BARRED_FATES = ("execute", "sacrifice")
_MEMBERS = {"key": None, "val": None}


def _member_docket(conn, pid, fresh=False):
    """The docket's cheap pass (every adapter but the military one, no stakes),
    cached on (conn, pid, day, hour, epoch) like cached_docket: it is asked
    after every turn of a talk and any write that matters bumps the epoch. A
    chip taken (resolve_chip) always reads FRESH. Never writes."""
    pid = pid or player_id(conn)
    day, hour = _clock(conn)
    from db import bearer
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())
    if not fresh and _MEMBERS["key"] == key:
        return _MEMBERS["val"]
    # a talk is no formal sitting: a card still held for its bearer (its officer's
    # letter unopened) is not offered as a chip in the officer's own talk
    val = bearer.visible(conn, build(conn, pid, write=False, skip=_PARLEY_SKIP,
                                     light=True)[0])
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())     # AFTER the read: a bump during it
    _MEMBERS["key"] = key
    _MEMBERS["val"] = val
    return val


def _chip_verbs(m):
    """The matter's own verbs as a chip group offers them: the housekeeping
    verbs dropped, enabled first (stable otherwise), and a choice carrying
    `options` (a prisoner's release for a price: fealty, ceding a title,
    renouncing a claim) flattened into one concrete sub-chip per option -
    a verb left with none is shown disabled with its reason, never offered."""
    out = []
    for v in m.get("verbs") or []:
        if v["id"] in _HOUSEKEEPING_VERBS:
            continue
        v = copy.deepcopy(v)
        if v.get("choices"):
            flat = []
            for c in v["choices"]:
                if c.get("options"):
                    for opt in c["options"]:
                        arg = str(opt.get("arg") or opt.get("id") or "")
                        cid_ = (f"{c['id']}:{arg}"
                                if arg and not arg.startswith(f"{c['id']}:")
                                else (arg or c["id"]))
                        flat.append({
                            "id": cid_,
                            "label": str(opt.get("label") or c.get("label") or cid_),
                            "enabled": bool(c.get("enabled", True) and opt.get("enabled", True)),
                            "why_not": str(opt.get("why_not") or c.get("why_not") or ""),
                        })
                else:
                    flat.append(c)
            v["choices"] = flat
            if m.get("kind") == "prisoner" and v["id"] == "decree":
                # the dungeon refuses a kill while words pass between lord and
                # prisoner (dungeon.PARLEY_REFUSAL), and the chip group is only
                # ever offered in that talk: a decree of death is not on the chip
                v["choices"] = [c for c in v["choices"]
                                if c.get("id") not in _PARLEY_BARRED_FATES]
            if not v["choices"]:
                v["enabled"] = False
                v["why_not"] = v.get("why_not") or "It needs terms only the book can set."
        out.append(v)
    out.sort(key=lambda v: not v["enabled"])
    return out


def _lead_member(m, members):
    """The first soul of the matter's `about` who is in the talk, else its
    `proposer_cid` if in the talk, else None."""
    for c in m.get("about") or []:
        if c in members:
            return c
    prop = str(m.get("proposer_cid") or (m.get("ref") or {}).get("proposer_cid") or "")
    if prop and prop in members:
        return prop
    return None


def _scoped(m, verbs, cid):
    """The verbs a matter may raise with THIS soul of a talk: a verb its
    `ref.chip_scope` names is offered only to the souls listed for it (a
    match's answer to its proposer or his envoy, its telling to the untold -
    deed reactions P3); every other verb as before."""
    scope = (m.get("ref") or {}).get("chip_scope") or {}
    if not scope:
        return verbs
    return [v for v in verbs if v["id"] not in scope or cid in (scope.get(v["id"]) or [])]


def _talk_choices(m, verbs, cid):
    """A match's verbs as a TALK with `cid` offers them (deed reactions P6).
    The telling tells the soul of the talk (resolve_chip names them), so it
    carries no list of names - a chip "Tell them › Aldred" in a talk with
    Edith would tell Edith. An envoy's errand is the errand of the envoy in
    the talk: only his choices, each named by whom he would ride to."""
    if m.get("source") not in ("contract", "knights"):
        return verbs
    if m.get("source") == "knights":
        return verbs
    out = []
    for v in verbs:
        if v["id"] == "tell":
            v = {k: x for k, x in v.items() if k not in ("choices", "needs")}
            v["label"] = "Tell them of the match"
        elif v["id"] == "envoy" and v.get("choices"):
            mine = [dict(c) for c in v["choices"]
                    if str(c.get("id") or "").startswith(f"{cid}|")]
            if not mine:
                continue
            for c in mine:
                lab = str(c.get("label") or "")
                c["label"] = lab.split(" to ", 1)[1] if " to " in lab else lab
            v = dict(v, choices=mine, label="Ride to tell them",
                     enabled=any(c.get("enabled", True) for c in mine))
            if not v["enabled"]:
                v["why_not"] = mine[0].get("why_not") or v.get("why_not") or ""
        out.append(v)
    return out


def _hear_of_council(conn, pid, members):
    """A councillor who sat the table reaches the lord in a talk before the
    page's word or the minutes: he has heard the advice from her mouth, so her
    undelivered recs enter the docket now (bug inbox 10-21 eve, Argon). Never
    raises; writes only when there is something to flip."""
    try:
        tid = (lord_title(conn, pid) or {}).get("id", "")
        if not tid:
            return
        from db import council_recs as cr
        for r in cr.undelivered(conn, tid):
            if members & set(r.get("seated") or []):
                cr.mark_delivered(conn, tid, r["key"])
    except Exception as exc:
        print(f"[matters] council advice not heard in the talk: {exc}")


def _hear_of_reeve(conn, pid, members):
    """A head of a town who stands before the lord in a talk has told him of his town's choosing
    by his own mouth, whether or not the letter has been opened (render day, 1 October, two days
    after Michaelmas: the lord goes straight to the hall): the choosing's card joins the docket
    now (bearer hold released) so the chips are there. Never raises."""
    try:
        from db import reeve_choosing
        reeve_choosing.hear_in_person(conn, members)
    except Exception as exc:
        print(f"[matters] reeve choosing not heard in the talk: {exc}")


# the card kinds whose case /api/cases/{id}/file may answer for. A wergild / grievance card's case is in
# state `grievance`: the file serves it too (cases_api.FILE_STATES) when the lord knows it, else 404 as ever.
_FILE_KINDS = ("inquiry", "charge_against_you", "wergild", "grievance", "hall_case")   # hall_case: crime-flow A1.6


def case_rows(conn, pid, member_ids, listed_ids=()):
    """The lord's known open cases as parley matter rows (cases C5e-1): a crime against him, or a talk
    with a witness / the spymaster, lists no card through for_members, yet the case file must be
    reachable. One cases_api.known_cases read (his own lands / opened by him / told him); a case
    already listed (its `case:<id>` card, or a card whose ref names it) is skipped. A row carries no
    docket verbs - the file page has its own choices. -> [row] shaped as _matter_window_row's."""
    pid = pid or player_id(conn)
    members = sorted(c for c in (member_ids or []) if c and c != pid)
    if not members:
        return []
    from db import diplomacy
    import cases_api
    listed = set(listed_ids or ())
    out = []
    for k in cases_api.known_cases(conn, pid):
        if f"case:{k['case_id']}" in listed or k["case_id"] in listed:
            continue
        line = k["label"]
        cid = members[0]
        out.append({"id": f"case:{k['case_id']}", "line": line, "cid": cid,
                    "name": diplomacy.label_of(conn, pid, cid), "verbs": [], "full": line,
                    "source": "the case file", "asks": {"cid": cid, "name": diplomacy.label_of(conn, pid, cid)},
                    "vote": None, "is_rec": False, "ask": "", "kind": "inquiry",
                    "ref": {"case_id": k["case_id"]}})
        if len(out) >= 6:
            break
    return out


def _matter_window_row(conn, pid, m, cid, verbs, members, diplomacy):
    """One parley matter as the client's matter WINDOW wants it (bug inbox
    10-21 eve): the chip fields {id, line, cid, name, verbs} unchanged, plus
      full   the matter's whole line (the card's lede, else its line)
      source the source label ("the council", "a petition" ...)
      asks   {cid, name} - who brings it to him (a council rec: its mover if in
             the talk, else the chair / officer in the talk; else the soul of the talk)
      vote   the council's advice {verdict, line, tally, voters, advised} or None
      is_rec True for a council recommendation."""
    asker = cid
    prop = str(m.get("proposer_cid") or (m.get("ref") or {}).get("proposer_cid") or "")
    if prop and prop in members:
        asker = prop
    rec = m.get("council_rec")
    if rec:
        for c in (m.get("ref") or {}).get("rec_souls") or []:
            if c in members:
                asker = c
                break
    ref = m.get("ref") or {}
    # a card with a case behind it: the client opens its file - but only a state /file answers for
    case_ref = ({"case_id": str(ref["case_id"])} if ref.get("case_id")
                and str(m.get("kind") or "") in _FILE_KINDS else None)
    return {"id": m["id"], "line": m["line"], "cid": cid, "kind": str(m.get("kind") or ""),
            "ref": case_ref,
            "name": diplomacy.label_of(conn, pid, cid), "verbs": verbs,
            "full": str(m.get("lede") or m["line"]), "source": m.get("source_label") or "",
            "asks": {"cid": asker, "name": diplomacy.label_of(conn, pid, asker)},
            "vote": ({k: rec.get(k) for k in ("key", "verdict", "line", "tally", "voters", "advised")}
                     if rec else None),
            "is_rec": bool(rec), "ask": str(ref.get("ask") or "")}


def for_members(conn, pid, member_ids, fresh=False, include_set_aside=False):
    """The matters whose `about` holds a soul of this talk, as the parley's chip
    group wants them (client ParleyMatter): [{id, line, cid, name, verbs}] -
    cid = the soul of the talk the matter is about, name = his name as the lord
    knows it (diplomacy.label_of, the docket's own gate), verbs = the matter's
    own, enabled first, the agenda housekeeping dropped. A matter with no verb
    the lord can take now is not offered (a chip that opens onto nothing is a
    dead end - the docket shows it, with its reason). A matter the lord put off
    is not offered again until its day (include_set_aside for the chip taken).
    At most PARLEY_MATTERS_MAX, docket order (soonest due first)."""
    pid = pid or player_id(conn)
    members = {c for c in (member_ids or []) if c and c != pid}
    if not members:
        return []
    from db import diplomacy
    _hear_of_council(conn, pid, members)
    _hear_of_reeve(conn, pid, members)
    out = []
    for m in _member_docket(conn, pid, fresh):
        souls = (m.get("ref") or {}).get("rec_souls")
        # a council recommendation is offered only in a talk with its chair /
        # mover / officer, never with an incidental soul in `about` (bug inbox
        # 10-21 eve)
        cid = _lead_member(m, members if souls is None else members & set(souls))
        if cid is None:
            continue
        if not include_set_aside and m.get("band") == "set_aside":
            continue
        verbs = _chip_verbs(m)
        if (m.get("ref") or {}).get("chip_scope"):
            # the soul of the talk this matter has a verb for (the proposer
            # rather than the untold daughter standing beside him)
            for c in m.get("about") or []:
                if c in members and any(v["enabled"] and v["id"] != "defer"
                                        for v in _scoped(m, verbs, c)):
                    cid = c
                    break
            verbs = _talk_choices(m, _scoped(m, verbs, cid), cid)
        elif m.get("source") == "knights":
            verbs = _talk_choices(m, verbs, cid)
            if m.get("kind") == "knight_ceremony" and not _ceremony_dub_allowed(conn, pid, m.get("ref") or {}):
                for v in verbs:
                    if v.get("id") == "dub":
                        v["enabled"] = False
                        v["why_not"] = "Enter the Great Hall at the appointed hour to dub him."
        # a matter whose only enabled verb is the put-off is a dead end of a chip
        # (the docket shows it, with its reason)
        if not any(v["enabled"] and v["id"] != "defer" for v in verbs):
            continue
        out.append(_matter_window_row(conn, pid, m, cid, verbs, members, diplomacy))
        if len(out) >= PARLEY_MATTERS_MAX:
            break
    return out


def resolve_chip(conn, pid, member_cid, matter_id, verb, choice=None):
    """Read a `matter` chip against a FRESH docket before it acts: the matter
    must still stand and must be about the soul the chip names; the verb must be
    one the talk offers. -> {"ok": False, "reason"} (a sentence a player reads),
    or {"ok": True, "verb", "args", "line", "cid", "name", "choice_label"} where
    args is what act() takes ({"choice": id}, and "fate" for a verb that needs
    one - a prisoner's). The choice_label is the chosen choice's label ('' when
    the verb has no choices); nothing here writes."""
    pid = pid or player_id(conn)
    verb = str(verb or "")
    if verb not in VERB_LABELS or verb in _HOUSEKEEPING_VERBS:
        return {"ok": False, "reason": "That is not a thing to do with a matter in a talk."}
    m = next((x for x in _member_docket(conn, pid, fresh=True)
              if x["id"] == str(matter_id or "")), None)
    if m is None:
        return {"ok": False, "reason": "That matter is already settled."}
    if m.get("on_road"):
        # answered by letter and the letter still rides (db/matter_post.py): no
        # second, perhaps contrary, word in a talk before the first has landed
        return {"ok": False, "reason": "Your answer to that is already on the road."}
    prop = str(m.get("proposer_cid") or (m.get("ref") or {}).get("proposer_cid") or "")
    if member_cid not in (m.get("about") or []) and (not prop or member_cid != prop):
        return {"ok": False, "reason": "That matter is not theirs to speak to."}
    _rs = (m.get("ref") or {}).get("rec_souls")
    if _rs is not None and member_cid not in _rs:
        return {"ok": False, "reason": "That matter is not theirs to speak to."}
    v = _verb_of(m, verb)
    if v is None and verb == "decree" and m["source"] in ("statecraft", "contract", "intrigue"):
        v = _verb_of(m, "answer")          # act() reads it the same way
    if v is None and m["source"] == "knights":
        if verb in ("grant", "decree"):
            v = (_verb_of(m, "reschedule") or _verb_of(m, "take_service")
                 or _verb_of(m, "send_on_patrol") or _verb_of(m, "assign_escort")
                 or _verb_of(m, "retire_honourably"))
        elif verb == "refuse":
            v = _verb_of(m, "let_it_go") or _verb_of(m, "send_off")
    if v is not None and not _scoped(m, [v], member_cid):
        return {"ok": False, "reason": "That matter is not theirs to speak to."}
    if m.get("source") == "knights":
        if v is None or not v.get("enabled"):
            return {"ok": False, "reason": (v or {}).get("why_not") or "That cannot be done now."}
        if verb == "dub" and m.get("kind") == "knight_ceremony" and not _ceremony_dub_allowed(conn, pid, m.get("ref") or {}):
            return {"ok": False, "reason": "Enter the Great Hall at the appointed hour to dub him."}
    args, label = {}, ""
    choice = str(choice or "")
    if v is not None and v.get("choices") and choice:
        args["choice"] = choice
        if ":" in choice:
            p_id, _, opt_arg = choice.partition(":")
            if "fate" in (v.get("needs") or []):
                args["fate"] = p_id
            if opt_arg:
                args["arg"] = opt_arg
        elif "fate" in (v.get("needs") or []):
            args["fate"] = choice

        chip_v = next((cv for cv in _chip_verbs(m) if cv.get("id") == v.get("id")), None)
        choices_pool = (chip_v.get("choices") if chip_v else None) or v.get("choices") or []
        pick = next((c for c in choices_pool if c.get("id") == choice), None)
        if pick is None and ":" in choice:
            p_id, _, opt_arg = choice.partition(":")
            for c in v.get("choices") or []:
                if c.get("id") == p_id:
                    opt_pick = next((opt for opt in (c.get("options") or [])
                                     if str(opt.get("arg") or opt.get("id") or "") == opt_arg), None)
                    pick = opt_pick or c
                    break
        label = str((pick or {}).get("label") or "")
    if verb == "tell" and m.get("source") == "contract":
        # telling a match in a talk tells the soul of the talk (deed
        # reactions P3) - the chip names them, whatever choice it carried
        args["cid"] = member_cid
    from db import diplomacy
    return {"ok": True, "verb": verb, "args": args, "line": m["line"],
            "cid": member_cid, "name": diplomacy.label_of(conn, pid, member_cid),
            "choice_label": label, "ask": str((m.get("ref") or {}).get("ask") or "")}


def _summarise(matters, today):
    waiting = [m for m in matters if m["kind"] != "sentence"
               and not m["tabled"] and not (m.get("deferred_until") or 0) > today
               and not m.get("on_road")        # his answer is in the post: not waiting on him
               and not (m.get("source") == "contract" and (m.get("ref") or {}).get("outgoing_wait"))]
    soon = [m for m in waiting if m["due_day"] and m["due_day"] - today <= DUE_SOON_DAYS]
    return {"count": len(waiting), "due_soon": len(soon),
            "top_line": waiting[0]["line"] if waiting else ""}


def summary(conn, pid=None):
    """{count, due_soon, top_line} for the pulse. Cached on (conn, pid, day,
    hour, epoch): the SAME object comes back until one of them moves. Matters
    on the agenda wait on the council, not on the lord, and so do deferred
    ones; neither counts."""
    pid = pid or player_id(conn)
    day, hour = _clock(conn)
    from db import bearer
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())
    if _SUMMARY["key"] == key:
        return _SUMMARY["val"]
    matters = cached_docket(conn, pid)
    val = _summarise(matters, day)
    key = (id(conn), pid, day, hour, _EPOCH, bearer.epoch())     # AFTER the read, never stale
    _SUMMARY["key"] = key
    _SUMMARY["val"] = val
    return val


def pulse_summary(conn, pid=None):
    """summary() for the idle pulse: a failure prints and returns None, so a
    broken adapter can never cost the lord his pulse."""
    try:
        try:
            refresh_holds(conn, pid)
        except Exception as exc:
            print(f"[matters] delivery holds skipped: {exc}")
        return summary(conn, pid)
    except Exception as exc:
        print(f"[matters] pulse summary skipped: {exc}")
        return None
