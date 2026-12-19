"""
matter_post - a matter answered BY LETTER (bug inbox 11-04, bf1104 WP-A).

The user: answering a matter from the Matters window must not change the world
instantly and invisibly. The answer goes in a letter to the matter's person and
takes effect when that letter ARRIVES. In a parley the matter is answered face
to face (main.py's 'matter' chip -> matters.act, untouched).

THREE ROUTES for a decision verb on a matter (`plan`):
  * DIRECT - acts at once as it always did: housekeeping (table, untable,
    reorder, defer, undefer, hear, delegate, the council-rec verbs), a matter
    with no person to write to ('' addressee: justice is spoken in the hall, a
    vacant officer seat, the lord's own seat), a contract (it has its own letter
    path), a council showdown, the summons, the steward's 'confront', and any
    matter whose addressee stands in the lord's room (face to face).
  * SELF - kinds that ALREADY put their own answer on the road inside
    matters.act (blackmail -> its reply letter, a plot invitation -> its
    plot_reply letter, a spy's / an envoy's order -> its instrument). They act
    AT ONCE when the letter is sealed and the lord's words ride in THAT kind's
    own letter (a 'note' arg); deferring them would mint a second letter and let
    their own clocks lapse while the first rode.
  * DEFERRED - everything else with an addressee: on seal a record is kept in
    matters_state['matter_post'][matter_id] (one small JSON, written outside
    any transaction) and the letter carries `matter_answers`. While it rides
    the matter is ON THE ROAD: every verb is disabled (matters.build), the
    parley chip refuses it, sittings pass it over, and its own lapse clocks are
    frozen (petitions, knights, the envoy suggestion, the geld). When the
    letter reaches its addressee (post_engine._made_known_to) the record is
    dropped and matters.act runs the recorded verb exactly as the instant path
    would; a letter returned, purloined or lost drops the record and the matter
    is back on the docket.
  * statecraft answers ('by_pending'): the instrument already has its own
    answer-by-letter with a line beneath the seal (LetterPanel.openPending,
    diplomacy.answer note) - the Matters window routes there.

Nothing here speaks for anyone: the prefill is a fixed line from the verb's
label in the lord's own first person, his to edit.
"""

LOG = "[matter-post]"
STATE_KEY = "matter_post"
MAX_ANSWERS = 5           # answers one letter may carry (all to the same soul)
RECORDS_BOUND = 64        # a safety bound on the riding map, never a cap in play
FAILED_KEY = "matter_post_failed"   # matter id -> {to_name, reason, day}: an answer that did not land
FAILED_BOUND = 32         # safety bound, never a cap in play
FAILED_DAYS = 14          # how long an open matter shows that its answer did not land
ORDER_KEY, ORDER_FAILED_KEY = "order_post", "order_post_failed"
_MISSION_ORDERS = ("look_into", "inquire", "watch", "read_letters", "search")
_COURT_SEATS = ("chancellor", "steward", "marshal")
ORDER_KINDS = {
    "accuse":       {"seats": _COURT_SEATS, "id": "deed_id", "subject": "doer_id", "req": ("deed_id", "doer_id"), "opt": ()},
    "charge":       {"seats": _COURT_SEATS, "id": "case_id", "subject": "accused_cid", "req": ("case_id", "accused_cid"), "opt": ("crime",)},
    "withdraw":     {"seats": _COURT_SEATS, "id": "case_id", "subject": "", "req": ("case_id",), "opt": ()},
    "look_into":    {"seats": ("spymaster",), "id": "deed_id", "subject": "", "req": ("deed_id",), "opt": ()},
    "inquire":      {"officer": "officer_cid", "id": "case_id", "subject": "", "req": ("case_id", "officer_cid"), "opt": ()},
    "watch":        {"seats": ("spymaster",), "id": "cid", "subject": "cid", "req": ("cid",), "opt": ("case_id",)},
    "read_letters": {"seats": ("spymaster",), "id": "cid", "subject": "cid", "req": ("cid",), "opt": ("case_id",)},
    "search":       {"officer": "officer_cid", "id": "target_cid", "subject": "target_cid", "req": ("officer_cid", "target_cid"), "opt": ("case_id",)},
    "cry":          {"herald": True, "id": "deed_id", "subject": "", "req": ("deed_id", "place_id"), "opt": ()},
    # a claim of his laid before his council from abroad (cases_api.post_bring): the council's officer carries it
    "council":      {"seats": _COURT_SEATS, "id": "deed_id", "subject": "", "req": ("deed_id",), "opt": ()},
    # crime-flow G2: name a soul his justice (`dismiss`: take the chair back) when they are not before him. The note
    # goes to THEM - they carry their own appointment - and the moot's gate is asked again when it lands (_appoint_refusal)
    "appoint":      {"self": True, "officer": "cid", "id": "cid", "subject": "", "req": ("cid",), "opt": ("dismiss",)},
    # FR6a: "go over the rolls" (finance_api.post_audit) travels too: the note goes to the auditor the lord names
    # (finance_audit.start_audit takes any soul but the steward), and the seven days start when it ARRIVES
    "audit":        {"self": True, "officer": "auditor_cid", "id": "title_id", "subject": "", "req": ("title_id", "auditor_cid"), "opt": ()},
    "officer_batch": {"seats": ("steward", "marshal"), "seat_arg": "officer", "id": "batch_id", "subject": "", "req": ("batch_id", "officer"), "opt": ("title_id", "ops_json")},
    "ask_licence":  {"self": True, "officer": "to_cid", "id": "county_id", "subject": "", "req": ("title_id", "county_id", "to_cid"), "opt": ()},
    "petition_charter": {"self": True, "officer": "liege_cid", "id": "duchy_tid", "subject": "", "req": ("duchy_tid", "liege_cid"), "opt": ()},
    "governor":     {"self": True, "officer": "cid", "id": "tid", "subject": "", "req": ("tid", "cid"), "opt": ("recall",)},
    "prisoner_fate": {"seats": ("captain", "marshal", "steward", "chancellor"), "id": "cid", "subject": "cid", "req": ("cid", "fate"), "opt": ("arg", "arg2")},
    "council_seat": {"self": True, "officer": "cid", "id": "seat", "subject": "", "req": ("seat", "cid"), "opt": ("dismiss",)},
    "council_mission": {"self": True, "officer": "officer_cid", "id": "mkey", "subject": "", "req": ("mkey", "officer_cid"), "opt": ("kind", "target_tid", "mission_id")},
}

# verbs that never travel (bookkeeping of the lord's own book, or a hand-off)
HOUSEKEEPING = ("reorder", "table", "untable", "defer", "undefer", "hear",
                "delegate",
                # FR8a C2: the brought-crime verbs (matters._brought_on_skims puts them on a skim card,
                # source 'finance'): the lord's own case book - open it, let it lie, keep it quiet - never
                # an answer to carry to the chancellor
                "open_case", "let_lie", "keep_quiet")
# the council's advice verbs: travel to the council's officer (by page in keep, else letter),
# and a minutes letter that carries the advice offers them (matters_on_letter, bf1104d)
_REC_VERBS = ("seal", "rec_refuse", "overrule", "let_stand")
# kinds whose own act sends their answer on the road (route SELF)
SELF_SOURCES = ("blackmail", "intrigue", "statecraft", "contract", "rising")
SELF_KINDS = ("spy_continue", "envoy_continue", "war_threat_warning")
# sources that always act at once (their own door, or no one to write to)
DIRECT_SOURCES = ("council_turning", "justice", "dungeon",
                  "military", "agenda", "council", "succession",
                  "faith_policy", "drama", "household")

# fiscal kinds -> the officer a decision on them must reach (Argon 11-04: the
# chancellor, never the steward, for the audit finding - he is its subject)
_FISCAL_SEATS = {"marshal_ask": ("marshal",), "skim_found": ("chancellor",),
                 "riot": ("marshal", "steward"), "banditry": ("marshal", "steward"),
                 "unrest": ("marshal", "steward")}
_FISCAL_DEFAULT = ("steward",)

# the lord's own first-person line for a verb (fixed narration, his to edit)
_PREFILL = {
    "grant": "I grant what you ask.",
    "refuse": "I refuse.",
    "hold_firm": "I hold firm.",
    "relent": "I relent.",
    "bargain": "I would bargain.",
    "again": "I would have another night.",
    "once_was_enough": "Once was enough.",
    "dub": "Let the knight be made.",
    "reschedule": "Set a new day for it.",
    "let_it_go": "Let it go.",
    "take_service": "I take the knight into my service.",
    "send_off": "Send the knight away.",
    "send_on_patrol": "Send the knight out on patrol.",
    "assign_escort": "Set the knight to guard the train.",
    "retire_honourably": "Stand the knight down with honour.",
    "appoint_spy": "Take the one you name into the staff.",
    "spy_continue": "Go on with your task.",
    "spy_watch": "Keep watch instead.",
    "spy_stand_down": "Come home.",
    "envoy_offer": "Offer the envoy's post to the one you name.",
    "envoy_decline": "Not this one.",
    "envoy_continue": "Press on.",
    "envoy_polite": "Keep court, and no more.",
    "comply": "I will meet your demand.",
    # visits epic: the lord's plain answer on a proposed visit (his to edit)
    "receive": "I will receive you.",
    "not_now": "I cannot receive you at this time.",
    "another_time": "Let it be another day.",
    "will_come": "I will come.",
    "decline": "I cannot come.",
    "seal": "I set my seal to the council's advice.",
    "rec_refuse": "I set the council's advice aside.",
    "overrule": "I overrule the council, and it shall be done.",
    "let_stand": "I let the council's refusal stand.",
    "confirm_reeve": "I confirm the town's choice.", "overrule_reeve": "I overrule the choosing and name another.",
    "crush_rising": "I will not yield; put down this rising.", "concede_rising": "I concede your terms for the peace of the shire.",
    "yield_crown": "I yield the seat.", "war_warn_rival": "Stand down your preparations for war.", "consent": "I give my consent.",
    "appeal": "I appeal to you to reconsider.", "spy_order": "See to this task at once.", "kin_continue": "Press on with what you have begun.",
    "kin_ask": "I ask a service of you where you sit.", "blackmail_demand": "Meet my terms, or what I know goes abroad.",
}
_CHOICE_PREFILL = {
    "join": "I will join you.", "back": "I will back it.", "refuse": "I refuse.", "report": "I write to warn you of a scheme against you.",
    "answer_call": "My banners answer your call; I ride myself.", "send_banners": "My banners ride to your standard; I hold my own hall.",
    "beg_off": "I send scutage in place of my banners.", "accept": "I accept your terms.", "decline": "I must decline.",
    "pay": "I send the silver you named.", "spurn": "I spurn your offer.", "expose": "I write to expose a traitor in your house.",
    "grant": "I grant your asking.", "obey": "I will obey the King's peace.", "defy": "I defy it openly.",
    "stand_down": "I stand down and pledge a year's truce.", "deny": "I deny any design for war.", "counter_ransom": "I offer a counter-ransom for my freedom.",
}


def _mt():
    from db import matters
    return matters


def _pe():
    from db import post_engine
    return post_engine


# ------------------------------------------------------------------ the record

def records(conn, ms=None):
    """{matter id: record} of the answers on the road. ONE read."""
    ms = ms if ms is not None else _mt().load_matters_state(conn)
    raw = ms.get(STATE_KEY)
    return {str(k): dict(v) for k, v in raw.items()
            if isinstance(v, dict)} if isinstance(raw, dict) else {}


def _save_records(conn, recs):
    """One short write of matters_state, never inside a transaction."""
    mt = _mt()
    ms = mt.load_matters_state(conn)
    if len(recs) > RECORDS_BOUND:
        keep = sorted(recs, key=lambda k: int(recs[k].get("sealed_min") or 0))[-RECORDS_BOUND:]
        print(f"{LOG} bound hit: {len(recs) - len(keep)} oldest records dropped")
        recs = {k: recs[k] for k in keep}
    ms[STATE_KEY] = recs
    mt.save_matters_state(conn, ms)
    try:
        mt.bump_epoch()
    except Exception:
        pass


def failures(conn, ms=None):
    """{matter id: {to_name, reason, day}} of the answers that reached their
    soul and did NOT land (the matter was back on the docket in silence)."""
    ms = ms if ms is not None else _mt().load_matters_state(conn)
    raw = ms.get(FAILED_KEY)
    return {str(k): dict(v) for k, v in raw.items()
            if isinstance(v, dict)} if isinstance(raw, dict) else {}


def _save_failures(conn, fails):
    """One short write of matters_state, never inside a transaction."""
    mt = _mt()
    if len(fails) > FAILED_BOUND:
        keep = sorted(fails, key=lambda k: int(fails[k].get("day") or 0))[-FAILED_BOUND:]
        fails = {k: fails[k] for k in keep}
    ms = mt.load_matters_state(conn)
    ms[FAILED_KEY] = fails
    mt.save_matters_state(conn, ms)
    try:
        mt.bump_epoch()
    except Exception:
        pass


def drop(conn, matter_id, why=""):
    """Forget the answer riding for this matter (it is back on the docket)."""
    recs = records(conn)
    if str(matter_id) not in recs:
        return False
    recs.pop(str(matter_id), None)
    _save_records(conn, recs)
    if why:
        print(f"{LOG} {matter_id} back on the docket: {why}")
    return True


def riding_ids(conn):
    """The set of matter ids (and the agenda ids they stand on) whose answer is
    on the road. Cheap: one read of matters_state."""
    out = set()
    try:
        for mid, r in records(conn).items():
            out.add(mid)
            if r.get("agenda_id"):
                out.add(str(r["agenda_id"]))
    except Exception as exc:
        print(f"{LOG} riding read skipped: {exc}")
    return out


def kind_riding(conn, kind):
    """Is an answer to a matter of this kind on the road (the geld)?"""
    try:
        return any(r.get("kind") == kind for r in records(conn).values())
    except Exception:
        return False


# ------------------------------------------------------------- the addressee

def _seat(conn, pid, seats, cache=None):
    """The first living holder of one of `seats` on the lord's council, never
    the lord himself; '' when every seat is empty."""
    from db import officer_missions as om
    for seat in seats:
        key = f"seat|{seat}"
        if cache is not None and key in cache:
            cid = cache[key]
        else:
            try:
                cid = om.seat_holder(conn, pid, seat) or ""
            except Exception as exc:
                print(f"{LOG} seat {seat} read skipped: {exc}")
                cid = ""
            if cache is not None:
                cache[key] = cid
        if cid and cid != pid:
            return cid
    return ""


def addressee(conn, pid, m, cache=None, verb="", args=None):
    """The soul a decision on this matter must REACH, '' when none (act as
    always)."""
    src = m.get("source") or ""
    kind = m.get("kind") or ""
    ref = m.get("ref") or {}
    if src in DIRECT_SOURCES and not (src == "military" and verb == "war_warn_rival"):
        return ""
    cid = ""
    if src == "petition":
        cid = str(ref.get("cid") or "")
    elif src == "night":
        cid = str(ref.get("cid") or "")
    elif src == "knights":
        if kind in ("knight_offer", "knight_guest_right"):
            cid = str(ref.get("cid") or "")
        else:
            cid = str(ref.get("proposer_cid") or m.get("proposer_cid") or "") \
                or _seat(conn, pid, ("marshal",), cache)
    elif src == "spies":
        if kind == "spy_continue":
            cid = str(ref.get("subject_cid") or "")
        else:
            cid = str(m.get("proposer_cid") or "") or _seat(conn, pid, ("spymaster",), cache)
    elif src == "envoys":
        if kind == "envoy_continue":
            cid = str((m.get("about") or [""])[0] or "")
        else:
            cid = str(ref.get("chancellor_cid") or m.get("proposer_cid") or "") \
                or _seat(conn, pid, ("chancellor",), cache)
    elif src == "finance":
        cid = _seat(conn, pid, _FISCAL_SEATS.get(kind, _FISCAL_DEFAULT), cache)
    elif src == "blackmail":
        cid = str(ref.get("from_cid") or "")
    elif src == "intrigue":
        cid = str(ref.get("target_id") or "") if str((args or {}).get("choice") or "") == "report" \
            else str(ref.get("leader_id") or "")
    elif src == "visit":
        cid = str(ref.get("with_cid") or "")
    elif src == "statecraft":
        iid = str(ref.get("iid") or "")
        if kind == "summons" or iid.startswith("summons:"):
            from db import war_engine as we; cid = str((we.summons_state(conn) or {}).get("from_cid") or "")
        else: cid = _inst_sender(conn, iid)
    elif src == "contract":
        cid = _inst_sender(conn, ref.get("iid") or "") or str(ref.get("from_cid") or "")
        if not cid or cid == pid:
            cid = next((str(p.get("cid") or "") for p in (ref.get("parties") or []) if isinstance(p, dict) and p.get("cid") and p.get("cid") != pid), "")
    elif src == "rising": cid = str(ref.get("claimant_id") or "")
    elif src == "choosing": cid = str(ref.get("chosen") or m.get("proposer_cid") or "")
    elif src == "military" and verb == "war_warn_rival": cid = str(ref.get("attacker_ruler_id") or "")
    if not cid or cid == pid:
        return ""
    try:
        if not _mt()._alive(conn, cid):
            return ""
    except Exception:
        pass
    return cid


def _rec_addressee(conn, pid, m, cache=None):
    from db import council_division as cdiv
    mo_kind = str((m.get("motion") or {}).get("kind") or "")
    cid = _seat(conn, pid, (cdiv.MOTION_SEAT[mo_kind],), cache) if mo_kind in cdiv.MOTION_SEAT else ""
    if not cid and m.get("source") == "finance":
        cid = _seat(conn, pid, _FISCAL_SEATS.get(m.get("kind") or "", _FISCAL_DEFAULT), cache)
    mt = _mt()
    cid = cid or next((str(c) for c in (m.get("ref") or {}).get("rec_souls") or ()
                       if c and c != pid and mt._alive(conn, c)), "")
    return cid if (cid and cid != pid and mt._alive(conn, cid)) else ""


def _inst_sender(conn, iid):
    if not iid:
        return ""
    try:
        from db import diplomacy
        inst = (diplomacy.load_state(conn).get("instruments") or {}).get(iid) or {}
        return str(inst.get("from_cid") or "")
    except Exception as exc:
        print(f"{LOG} instrument sender unread: {exc}")
        return ""


def _room_of(conn, cid, locs=None):
    """Where a soul stands: the live room map first, else LOCATED_IN."""
    if not cid:
        return ""
    if locs is None:
        try:
            import tick_engine
            locs = (tick_engine._get_locations() or {}) if tick_engine._get_locations else {}
        except Exception:
            locs = {}
    if locs.get(cid):
        return str(locs[cid])
    try:
        rows = _mt()._rows(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->(l:LocationNode) "
                                 "RETURN l.id ORDER BY l.id LIMIT 1", {"c": cid})
        return str(rows[0][0]) if rows and rows[0][0] else ""
    except Exception:
        return ""


def _riders(conn, cache=None):
    """{cid: which party} of everyone on the road: every member of a v2 journey (one key per journey) and
    a herald out on a cry (his own key). A rider's recorded room is the one he LEFT, so it proves nothing.
    A party HALTED for the night (journey state 'at_stop', journey_runtime) stands in real rooms (an inn, a camp):
    it is not riding, so face_to_face reads its rooms and a note may be sealed from the halt town's post."""
    if cache is not None and "_riders" in cache:
        return cache["_riders"]
    out = {}
    try:
        import tick_engine
        from db.journey_runtime import party_cids
        for i, j in enumerate(tick_engine._load_journeys() or []):
            if isinstance(j, dict) and j.get("v") == 2 and j.get("state") != "at_stop":
                for c in party_cids(j):
                    out.setdefault(c, f"journey|{i}")
    except Exception:
        pass
    try:
        from db import herald
        for c in herald.riding_cids(conn):
            out.setdefault(c, f"herald|{c}")
    except Exception:
        pass
    if cache is not None:
        cache["_riders"] = out
    return out


def face_to_face(conn, pid, cid, locs=None, cache=None):
    """Does the addressee stand in the lord's room now? Never from the road (Neon review, orders travel):
    when exactly one of the two is riding they are not face to face whatever room is on record, and
    when both ride they are only when they ride in the same party."""
    rid = _riders(conn, cache)
    if pid in rid or cid in rid:
        return rid.get(pid) is not None and rid.get(pid) == rid.get(cid)
    here = _room_of(conn, pid, locs)
    return bool(here) and here == _room_of(conn, cid, locs)


def _travels(m, verb):
    """Would this verb on this matter travel at all (before the addressee)?"""
    if verb in HOUSEKEEPING:
        return False
    if verb in _REC_VERBS and m.get("council_rec"):
        return True
    src, kind = m.get("source") or "", m.get("kind") or ""
    if src == "military": return verb == "war_warn_rival"
    if src == "contract": return verb in ("answer", "decree", "consent", "appeal", "hold_firm", "relent", "bargain")
    if src == "choosing": return verb in ("confirm_reeve", "overrule_reeve")
    if src == "rising": return bool((m.get("ref") or {}).get("claimant_id"))
    if src in DIRECT_SOURCES:
        return False
    if src == "knights" and kind == "knight_ceremony" and verb == "dub":
        return False        # the sword is laid in the hall at the hour, in person
    return True


# justice stays in DIRECT_SOURCES (a hearing, a pardon, wergild, a sentence, a sanctuary are the lord's own word in
# his hall); only its motions that ISSUE AN ORDER to the court travel, to the officer who would carry that order
_JUSTICE_PRESS = ("grievance", "reported_deed", "witnessed_deed")
def _justice_order(m, verb, args):
    """(order kind, its args) when this decision on a justice matter lays a charge before the court, else None."""
    if (m.get("source") or "") != "justice" or verb in HOUSEKEEPING: return None
    kind, ref, ch = m.get("kind") or "", m.get("ref") or {}, str((args or {}).get("choice") or "")
    if kind in _JUSTICE_PRESS:
        if ch == "press" and ref.get("deed_id") and ref.get("doer_id"):
            return "accuse", {"deed_id": str(ref["deed_id"]), "doer_id": str(ref["doer_id"])}
        return None
    if kind != "inquiry" or not ch: return None
    mo = next((x for x in ref.get("motions") or [] if x.get("id") == ch or ch.startswith(f"{x.get('id')}:")), None) or {}
    a = mo.get("args") or {}
    if mo.get("kind") == "press_case" and a.get("deed_id") and a.get("doer_id"):
        return "accuse", {"deed_id": str(a["deed_id"]), "doer_id": str(a["doer_id"])}
    if mo.get("kind") == "charge_suspect" and a.get("case_id") and a.get("accused_cid"):
        return "charge", {"case_id": str(a["case_id"]), "accused_cid": str(a["accused_cid"])}
    if mo.get("kind") == "inquire" and a.get("case_id") and a.get("officer_cid"):     # sets an officer to the inquiry
        return "inquire", {"case_id": str(a["case_id"]), "officer_cid": str(a["officer_cid"])}
    return None
def _justice_carrier(conn, pid, jo, cache=None):
    """The court officer who carries a docket motion's charge, as order_gate picks him: '' when none is free and he is
    at home (his hall's court speaks it itself, so justice never deadlocks)."""
    skipped = []
    cid = _order_carrier(conn, pid, jo[0], jo[1], cache, skipped)
    if not cid and skipped and not _at_home(conn, pid): cid = skipped[0]
    return cid
def docket_orders(conn):
    """{order key: {kind, args, to, letter_id}} of the docket's own order motions whose letter still rides (a press, a
    charge, an inquiry laid from the Matters window): the orders lane reads them beside its own map so neither door
    can seal the same order twice, nor a second errand for an officer who already has one on the road."""
    out = {}
    try:
        for mid, r in records(conn).items():
            k = str(r.get("order_key") or "")
            if k and k.count(":") >= 2 and not _letter_gone(conn, r):
                out[k] = {"kind": k.split(":")[1], "args": dict(r.get("order_args") or {}), "to": r.get("to_cid") or "",
                          "letter_id": r.get("letter_id") or "", "docket": mid}
    except Exception as exc:
        print(f"{LOG} docket orders unread: {exc}")
    return out
def all_riding_orders(conn):
    """The orders lane's live map with the docket's riding order motions beside it (never saved: seal_orders writes
    the lane's own map only)."""
    return {**docket_orders(conn), **live_riding_orders(conn)}
_BRING_KINDS = ("accuse", "council")
def bring_riding(conn, pid, deed_id, recs=None, namer=None):
    """{kind, to_name} of an order that brings this deed before a court or the council and still rides (any doer),
    else None: a claim is not brought twice while the first bringing is on the road (cases_api.post_bring)."""
    recs = all_riding_orders(conn) if recs is None else recs
    r = next((r for r in sorted(recs.values(), key=lambda x: int(x.get("sealed_min") or 0))
              if r.get("kind") in _BRING_KINDS and str((r.get("args") or {}).get("deed_id") or "") == deed_id), None)
    if r is None and _legacy_docket_press(conn, deed_id): r = {"kind": "accuse", "to": records(conn)[f"deed:{deed_id}"].get("to_cid") or ""}
    if r is None: return None
    if namer is None:
        from db import deeds
        namer = deeds.viewer_namer(conn, pid)
    return {"kind": str(r.get("kind") or ""), "to_name": _order_name(namer, str(r.get("to") or ""))}
def _legacy_docket_press(conn, deed_id):
    """A deed card's press sealed before its record carried an order key (an old save) still rides."""
    r = records(conn).get(f"deed:{deed_id}")
    return bool(r) and not r.get("order_key") and not _letter_gone(conn, r)
def _justice_refusal(conn, pid, jo, cache=None, locs=None):
    """'' or why a docket motion that lays an order (jo = (kind, args)) cannot go now: order_gate's refusals hold for
    it whichever door it is pressed from (Neon/Carbon rev1: from abroad with no one to carry it the docket acted at
    once, and an order riding from the Deeds book could be sealed again from the docket)."""
    why = order_block(conn, pid)
    if why: return why
    from db import deeds
    namer, recs = deeds.viewer_namer(conn, pid), all_riding_orders(conn)
    held = _riding_rec(recs, order_key(jo[0], jo[1]))
    if held is not None:
        return f"That order is already on its way to {_order_name(namer, str(held.get('to') or ''))}."
    skipped = []
    cid = _order_carrier(conn, pid, jo[0], jo[1], cache, skipped)
    home = _at_home(conn, pid, locs)
    if not cid:
        if not skipped:
            return "" if home else "There is no one to carry that order."
        if home:        # in his own hall the court speaks its charges itself (justice never deadlocks); an errand waits
            return "" if ORDER_KINDS[jo[0]].get("seats") == _COURT_SEATS else \
                f"{_cap1(_order_name(namer, skipped[0]))} is away; the order must wait."
        cid = skipped[0]
    if jo[0] in _MISSION_ORDERS:
        if _mission_busy(recs, cid):
            return f"{_cap1(_order_name(namer, cid))} already has an order of yours on the road."
        if not home and face_to_face(conn, pid, cid, locs, cache):
            return f"{_cap1(_order_name(namer, cid))} is away from your keep with you; the order must wait."
    return ""


def route(conn, pid, m, verb, args=None, cache=None, locs=None, ignore_room=False):
    """-> ('direct', '') | ('self', cid) | ('deferred', cid) | ('pending', cid)."""
    args = args or {}
    jo = _justice_order(m, verb, args)
    if jo is not None:
        cid = _justice_carrier(conn, pid, jo, cache)
        if not cid or (not ignore_room and face_to_face(conn, pid, cid, locs, cache)):
            return "direct", ""
        return "deferred", cid
    if not _travels(m, verb):
        return "direct", ""
    src = m.get("source") or ""
    is_rec = verb in _REC_VERBS and bool(m.get("council_rec"))
    cid = _rec_addressee(conn, pid, m, cache) if is_rec else addressee(conn, pid, m, cache, verb=verb, args=args)
    if not cid:
        return "direct", ""
    souls = (cid,) + (tuple((m.get("ref") or {}).get("rec_souls") or ()) if is_rec else ())
    if not ignore_room and any(c and c != pid and _mt()._alive(conn, c) and face_to_face(conn, pid, c, locs, cache) for c in souls):
        return "direct", ""
    if not is_rec and (src in SELF_SOURCES or (m.get("kind") or "") in SELF_KINDS):
        return "self", cid
    return "deferred", cid


def _label(conn, pid, cid):
    try:
        return _mt()._label_of(conn, pid, cid)
    except Exception:
        return "a name unknown to you"


def prefill(m, verb, args=None):
    """The lord's own plain line for this answer (fixed narration, editable)."""
    args = args or {}
    choice = str(args.get("choice") or "")
    if verb in ("answer", "decree") and choice:
        if choice in _CHOICE_PREFILL:
            return _CHOICE_PREFILL[choice]
        v = next((x for x in m.get("verbs") or [] if x.get("id") == verb), None) or {}
        lab = next((str(c.get("label") or "") for c in v.get("choices") or []
                    if c.get("id") == choice), "")
        if lab:
            return f"My word on it: {lab[:1].lower() + lab[1:]}."
    if verb == "grant" and m.get("source") == "petition":
        return "I grant your petition."
    if verb in _PREFILL:
        return _PREFILL[verb]
    if verb == "decree":
        return "Let it be done."
    try:
        lab = _mt().VERB_LABELS.get(verb) or verb
    except Exception:
        lab = verb
    return f"My answer: {str(lab).lower()}."


# --------------------------------------------------------- the docket's view

def _letter_gone(conn, rec):
    """Why a recorded letter can no longer carry its answer, '' when it rides."""
    lid = rec.get("letter_id") or ""
    if not lid:
        return "it has no letter"
    if lid.startswith(PAGE_LID):        # crime-flow C2.5: carried by the lord's page, not a letter
        from db import errand_engine
        return "" if errand_engine.errand_live(lid[len(PAGE_LID):]) else "the page did not bring it"
    letter = _pe().load_letter(conn, lid)
    if letter is None:
        return "its letter is lost"
    if letter.get("returned"):
        return "its letter came back"
    if letter.get("state") in ("purloined", "lost", "ignored"):
        return f"its letter was {letter.get('state')}"
    if letter.get("state") in ("read", "replied"):
        return "its letter was read without the word landing"
    return ""


def _answer_failed(mid, fails, today):
    """{to_name, reason, day} while an open matter's answer reached its soul and
    did not land, and it is under FAILED_DAYS old; else None."""
    f = fails.get(mid)
    if not f:
        return None
    if today and int(f.get("day") or 0) and today - int(f["day"]) > FAILED_DAYS:
        return None
    return {"to_name": f.get("to_name") or "", "reason": f.get("reason") or "",
            "day": int(f.get("day") or 0)}


def decorate(conn, pid, matters, write=False, light=False):
    """matters.build's last step: every matter gains `on_road` (its answer in
    the post: every verb disabled) and `letter_to` ({cid, name} of the soul a
    decision must reach by letter, None when it acts at once). A record whose
    letter is gone is dropped (write) or ignored (read path). Never raises."""
    try:
        recs = records(conn)
    except Exception as exc:
        print(f"{LOG} records unread: {exc}")
        recs = {}
    stale = []
    today = 0
    try:
        fails = failures(conn)
    except Exception as exc:
        print(f"{LOG} failures unread: {exc}")
        fails = {}
    if fails:
        try:
            today = _mt()._clock(conn)[0]
        except Exception:
            today = 0
    for m in matters:
        rec = recs.get(m["id"])
        if rec is not None:
            why = _letter_gone(conn, rec)
            if why:
                stale.append((m["id"], why))
                rec = None
        if rec is not None:
            if not today:
                try:
                    today = _mt()._clock(conn)[0]
                except Exception:
                    today = 0
            lid = rec.get("letter_id") or ""
            name = _label(conn, pid, rec.get("to_cid") or "")
            letter = {} if lid.startswith(PAGE_LID) else (_pe().load_letter(conn, lid) or {})
            eta = int(letter.get("eta_day") or 0)
            days_left = max(0, eta - today) if eta and today else 0
            afar = bool(letter.get("to_place")) and letter.get("to_place") != letter.get("from_place")
            if lid.startswith(PAGE_LID):
                why = f"Your page is carrying your answer to {name}."
            elif not afar:
                why = f"Your answer is in the post to {name}."
            elif days_left:
                why = f"Your answer rides to {name} ({days_left} day{'s' if days_left != 1 else ''})."
            else:
                why = f"Your answer rides to {name}."
            m["on_road"] = {"to_cid": rec.get("to_cid") or "", "to_name": name,
                            "letter_id": rec.get("letter_id") or "",
                            "verb": rec.get("verb") or "", "choice": rec.get("choice") or "",
                            "sealed_day": int(rec.get("sealed_min") or 0) // 1440,
                            "days_left": days_left}
            for v in m.get("verbs") or []:
                v["enabled"] = False
                v["why_not"] = why
            m["letter_to"] = None
            m["answer_failed"] = None
            continue
        m["on_road"] = None
        m["letter_to"] = None
        m["answer_failed"] = _answer_failed(m["id"], fails, today)
    if not light:
        cache, locs = {}, None
        try:
            import tick_engine
            locs = (tick_engine._get_locations() or {}) if tick_engine._get_locations else {}
        except Exception:
            locs = {}
        for m in matters:
            if m.get("on_road"):
                continue
            try:
                # the first decision verb tells whether the matter travels
                dv = next((v["id"] for v in m.get("verbs") or []
                           if v["id"] not in HOUSEKEEPING), "")
                if not dv:
                    continue
                how, cid = route(conn, pid, m, dv, None, cache, locs)
                if how != "direct":
                    m["letter_to"] = {"cid": cid, "name": _label(conn, pid, cid),
                                      "route": how}
            except Exception as exc:
                print(f"{LOG} letter_to for {m.get('id')} skipped: {exc}")
    if write and not light and fails:
        # a failure for a matter that is gone (answered, lapsed) or past its days is dropped
        try:
            live = {m["id"] for m in matters}
            keep = {k: v for k, v in fails.items()
                    if k in live and _answer_failed(k, fails, today)}
            if len(keep) != len(fails):
                _save_failures(conn, keep)
        except Exception as exc:
            print(f"{LOG} stale failures not dropped: {exc}")
    if stale and write:
        for mid, why in stale:
            recs.pop(mid, None)
            print(f"{LOG} {mid} back on the docket: {why}")
        try:
            _save_records(conn, recs)
        except Exception as exc:
            print(f"{LOG} stale records not dropped: {exc}")


# ------------------------------------------------------------ the act's gate

def gate(conn, pid, m, verb, args):
    """matters.act's gate for the Matters window: None to act at once, else the
    by_letter / by_pending refusal the client turns into the composer."""
    jo = _justice_order(m, verb, args)
    if jo is not None:      # a charge laid before the court is an order: the orders lane's refusals hold for it
        why = _justice_refusal(conn, pid, jo)
        if why:
            return {"ok": False, "reason": why, "lines": []}
    how, cid = route(conn, pid, m, verb, args)
    if how == "direct":
        return None
    allow_cap = _is_captive_matter(conn, pid, m, cid)
    if how in ("deferred", "self") and pid in _riders(conn):
        return {"ok": False, "reason": _ON_THE_ROAD if jo is not None else _ON_THE_ROAD_ANSWER, "lines": []}
    if how in ("deferred", "self") and not allow_cap and not _has_post(conn, pid):
        return {"ok": False, "reason": _NO_POST_ANSWER, "lines": []}
    page_why = ""
    if jo is not None and how == "deferred":
        # FR6a (PLAN §11 Q2): an officer elsewhere in the SAME keep gets the order by the page at once, as
        # /api/justice/orders does (order_gate -> _by_page); when the page cannot go (abed, the officer at the
        # council board) the letter is offered with that reason. Same room stays direct; away stays a letter.
        clean = _clean_order_args(jo[0], jo[1])
        if clean is not None:
            from db import deeds
            paged, page_why = _by_page(conn, pid, jo[0], clean, order_key(jo[0], clean), cid,
                                       deeds.viewer_namer(conn, pid))
            if paged is not None:
                return {**paged, "lines": [paged["line"]]}
    elif jo is None and how == "deferred" and verb in _REC_VERBS and m.get("council_rec"):
        paged, page_why = _by_page(conn, pid, "", {}, "", cid, None, matter=(m, verb, args))
        if paged is not None:
            return {**paged, "lines": [paged["line"]]}
    to = {"cid": cid, "name": _label(conn, pid, cid)}
    return {"ok": False, "reason": "by_letter", "letter_to": to, "route": how, "matter_id": m["id"], "verb": verb,
            "why": page_why, "choice": str((args or {}).get("choice") or ""), "args": dict(args or {}),
            "prefill": prefill(m, verb, args), "label": m.get("line") or verb,
            "in_reply_to": _matter_reply_to(conn, m), "allow_captive_reply": allow_cap, "lines": []}

def _is_my_captor(conn, pid, cid):
    try:
        from db import dungeon
        e = dungeon.edge_of(conn, pid) if (pid and cid) else None
        ctop = (e[0] if isinstance(e, tuple) else (e.get("captor_top") or "")) if e else ""
        r = _mt()._rows(conn, "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN h.id ORDER BY h.id LIMIT 1", {"t": ctop}) if ctop else []
        return bool(r and str(r[0][0]) == str(cid))
    except Exception: return False

def _is_captive_matter(conn, pid, m, cid):
    return m.get("source") == "statecraft" and m.get("kind") in ("price_demand", "ransom_demand") and _is_my_captor(conn, pid, cid)

def _matter_reply_to(conn, m):
    ref = m.get("ref") or {}
    if ref.get("letter_id"): return str(ref["letter_id"])
    iid = str(ref.get("iid") or "")
    if iid.startswith("summons:"):
        from db import war_engine as we; return str((we.summons_state(conn) or {}).get("letter") or "")
    if iid:
        from db import diplomacy; return str(((diplomacy.load_state(conn).get("instruments") or {}).get(iid) or {}).get("letter_id") or "")
    return ""

def is_captive_reply(conn, pid, recipient_cid, answers):
    if not (pid and recipient_cid and answers) or not _is_my_captor(conn, pid, recipient_cid): return False
    from db import diplomacy as dp; insts = dp.load_state(conn).get("instruments") or {}
    for a in answers:
        mid = str((a or {}).get("matter_id") or "")
        iid = mid.split(":", 2)[2] if mid.startswith("gate:statecraft:") else (mid.split(":", 1)[1] if mid.startswith("inst:") else "")
        inst = insts.get(iid) or {}
        if (inst.get("state") != "arrived" or inst.get("to_cid") != pid
                or inst.get("kind") not in ("price_demand", "ransom_demand") or inst.get("from_cid") != recipient_cid):
            return False
    return True

def _resolve_gate(conn, pid, source, ref_id, choice, target_cid="", args=None):
    src, ref, ch, a, mt = str(source or ""), str(ref_id or ""), str(choice or ""), dict(args or {}), _mt()
    def _ok(to_cid, verb, pref, lab, *, mid="", reply="", cap=False, iid="", kind="", mint=True, out_a=None):
        return True, "", {"to_cid": to_cid, "route": "self", "mint_letter": mint, "matter_id": mid or f"gate:{src}:{ref}",
                          "verb": verb, "choice": ch, "args": a if out_a is None else out_a, "prefill": pref, "label": lab,
                          "in_reply_to": reply, "allow_captive_reply": cap, "inst_id": iid, "kind": kind or src, "source": src, "ref_id": ref}
    if src == "statecraft":
        from db import diplomacy as dp
        if ref.startswith(dp.SUMMONS_PREFIX):
            s = dp._summons_view(conn)
            if not s or dp.SUMMONS_PREFIX + s["war_id"] != ref: return False, "No such summons stands.", {}
            return (False, "There is no such answer.", {}) if ch not in dp.SUMMONS_LABELS else _ok(
                s.get("from_cid") or "", "answer", _CHOICE_PREFILL.get(ch, dp.SUMMONS_LABELS[ch]), f"Summons: {dp.SUMMONS_LABELS[ch]}", reply=s.get("letter") or "", iid=ref, kind="summons")
        inst = (dp.load_state(conn).get("instruments") or {}).get(ref)
        if not inst or inst.get("to_cid") != pid or inst.get("state") != "arrived": return False, "That letter is already answered or no longer stands.", {}
        ans = {x["id"]: x["label"] for x in dp.answers_of(inst)}
        if ch not in ans: return False, "There is no such answer.", {}
        to_cid = str(inst.get("from_cid") or "")
        if inst.get("kind") == "rising_demand" and (not to_cid or to_cid == pid or not mt._alive(conn, to_cid)): return True, "", {"direct": True}
        return _ok(to_cid, "answer", _CHOICE_PREFILL.get(ch, f"My word on it: {ans[ch].lower()}."), ans[ch], reply=str(inst.get("letter_id") or ""),
                   cap=inst.get("kind") in ("price_demand", "ransom_demand") and _is_my_captor(conn, pid, to_cid), iid=ref, kind=inst.get("kind") or "")
    if src == "betray":
        lt = _pe().load_letter(conn, ref); of = (lt or {}).get("betray_offer") or {}
        if not of or (lt or {}).get("recipient_cid") != pid or (lt or {}).get("betray_answered"): return False, "That offer is no longer open.", {}
        return (False, "There is no such answer.", {}) if ch not in ("pay", "spurn", "expose") else _ok(
            str(of.get("target_cid") or "") if ch == "expose" else str(of.get("seller_cid") or ""), "answer", _CHOICE_PREFILL[ch],
            {"pay": "Pay for the secrets", "spurn": "Spurn the offer", "expose": "Expose the traitor"}[ch], reply="" if ch == "expose" else ref)
    if src == "intrigue":
        import json as _j; from db import plots; p = plots.get_plot(conn, ref)
        det = p.get("detail") if isinstance((p or {}).get("detail"), dict) else (_j.loads((p or {}).get("detail") or "{}") if p else {})
        inv = ((det or {}).get("invites") or {}).get(pid) if p else None
        if not p or p.get("state") not in plots.ACTIVE_STATES or not inv or inv.get("state") != "awaiting": return False, "There is nothing to answer.", {}
        if ch not in ("join", "back", "refuse", "report") or (ch == "join" and inv.get("role") != "recruit"): return False, "That answer cannot be given.", {}
        return _ok(str(p.get("target_id") or "") if ch == "report" else str(p.get("leader_id") or ""), "answer", _CHOICE_PREFILL[ch],
                   {"join": "Join the scheme", "back": "Back the scheme", "refuse": "Refuse", "report": "Warn of the scheme"}[ch],
                   mid=f"plot_invite:{ref}", reply="" if ch == "report" else str(inv.get("letter_id") or ""), kind="plot_invite", mint=False)
    if src == "tourney":
        from db import diplomacy as dp, tournaments
        if ch not in ("accept", "decline"): return False, "Accept or decline.", {}
        inst = next((i for i in (dp.load_state(conn).get("instruments") or {}).values() if i.get("kind") == "tourney_invite"
                     and i.get("to_cid") == pid and i.get("state") == "arrived" and (i.get("id") == ref or (i.get("payload") or {}).get("tourney_id") == ref)), None)
        if inst: return _resolve_gate(conn, pid, "statecraft", inst["id"], ch, target_cid, a)
        rec = (tournaments._load(conn).get("tourneys") or {}).get(ref)
        if not rec or rec.get("done") or not tournaments._elig(conn, pid): return False, "That tournament invitation is no longer open.", {}
        host = str(rec.get("host_cid") or "")
        return (True, "", {"direct": True}) if (not host or host == pid) else _ok(host, "answer", _CHOICE_PREFILL[ch], f"Tournament: {ch.title()}", kind="tourney_invite")
    if src == "envoy_continue":
        from db import diplomacy as dp; st = dp.load_state(conn); e = dp._envoys(st).get(ref)
        return (False, "Your envoy awaits no word.", {}) if (not e or e.get("by") != pid or not e.get("awaiting_continue") or not dp.report_heard(conn, e.get("report_id"), st)) else _ok(str(e.get("cid") or ""), src, _PREFILL.get("envoy_polite" if ch == "polite" else src, "Press on."), "Answer envoy")
    if src in ("spy_continue", "spy_order", "spy_stand_down"):
        from db import finance_engine as fe, spy_staff; ag = spy_staff._agents(spy_staff._ensure(fe._load_state(conn))).get(ref)
        return (False, "That agent is not abroad to receive orders.", {}) if (not ag or ag.get("owner_pid") != pid or ag.get("state") not in ("running", "awaiting_orders", "travelling")) else _ok(str(ag.get("cid") or ""), src, _PREFILL.get("spy_stand_down" if (src == "spy_stand_down" or ch == "stand_down") else src, "Go on with your task."), "Orders to agent")
    if src in ("kin_continue", "kin_ask"):
        from db import diplomacy as dp, kin_abroad; rec = kin_abroad._kin_state(dp.load_state(conn))["recs"].get(ref)
        return (False, "Your kinswoman awaits no such word.", {}) if (not rec or (src == "kin_continue" and (rec.get("home_ruler") != pid or not rec.get("awaiting_continue")))) else _ok(ref, src, _PREFILL.get(src, "I ask a service of you."), "Letter to kin abroad")
    if src == "blackmail_demand":
        from db import blackmail; tcid = str(target_cid or a.get("target_cid") or "")
        dem = str(a.get("demand") or ch.split(":", 1)[0]); sd = {**a, "deed_id": ref, "demand": dem}
        ok_b, why_b = blackmail.validate_letter_demand(conn, pid, tcid, sd)
        return (False, why_b or "That demand cannot be sent.", {}) if not ok_b else _ok(tcid, src, _PREFILL[src], f"Demand: {dem}", out_a={**sd, "target_cid": tcid})
    return False, "Unknown letter answer source.", {}

def answer_gate(conn, pid, source, ref_id, choice, target_cid="", args=None):
    ok, why, sp = _resolve_gate(conn, pid, source, ref_id, choice, target_cid, args)
    if not ok: return {"ok": False, "reason": why}
    to_cid = sp.get("to_cid") or ""
    if sp.get("direct") or not to_cid or to_cid == pid or not _mt()._alive(conn, to_cid) or face_to_face(conn, pid, to_cid): return {"ok": True, "direct": True}
    if pid in _riders(conn): return {"ok": False, "reason": _ON_THE_ROAD_ANSWER}
    if not sp.get("allow_captive_reply") and not _has_post(conn, pid): return {"ok": False, "reason": _NO_POST_ANSWER}
    return {"ok": False, "reason": "by_letter", "route": sp["route"], "letter_to": {"cid": to_cid, "name": _label(conn, pid, to_cid)},
            "matter_id": sp["matter_id"], "verb": sp["verb"], "choice": sp["choice"], "args": sp["args"], "prefill": sp["prefill"],
            "label": sp["label"], "in_reply_to": sp["in_reply_to"], "allow_captive_reply": bool(sp.get("allow_captive_reply"))}


# ------------------------------------------------------ the letter's answers

def check_answers(conn, pid, recipient_cid, answers):
    """Validate the answers a letter would carry. -> (ok, reason, rows) where
    rows = [{matter_id, verb, choice, args, route, kind, agenda_id, prefill,
    line}]. Every answer must stand on an open matter not already on the road,
    name an enabled verb, and travel to THIS recipient (the room is ignored:
    the letter is going anyway)."""
    if not answers:
        return True, "", []
    if len(answers) > MAX_ANSWERS:
        return False, f"A letter carries at most {MAX_ANSWERS} answers.", []
    if pid in _riders(conn):
        return False, _ON_THE_ROAD_ANSWER, []
    if not is_captive_reply(conn, pid, recipient_cid, answers) and not _has_post(conn, pid):
        return False, _NO_POST_ANSWER, []
    mt = _mt()
    need_docket = any(not str((a or {}).get("matter_id") or "").startswith("gate:") for a in answers if isinstance(a, dict))
    need_mil = any(str((a or {}).get("matter_id") or "").startswith(("cause:", "war_threat_warning:")) for a in answers if isinstance(a, dict))
    by_id = ({x["id"]: x for x in mt.build(conn, pid, write=False, skip=() if need_mil else ("military",), light=True)[0]}
             if need_docket else {})
    seen, rows = set(), []
    for a in answers:
        a = a if isinstance(a, dict) else {}
        mid = str(a.get("matter_id") or "")
        verb = str(a.get("verb") or "")
        args = dict(a.get("args") or {})
        choice = str(a.get("choice") or args.get("choice") or "")
        if choice:
            args["choice"] = choice
        if not mid or mid in seen:
            return False, "That answer cannot be sealed.", []
        seen.add(mid)
        if mid.startswith("gate:") or (mid.startswith("inst:") and mid not in by_id):
            g_src, g_ref = (mid.split(":", 2)[1], mid.split(":", 2)[2]) if mid.startswith("gate:") else ("statecraft", mid.split(":", 1)[1])
            ok_g, why_g, sp = _resolve_gate(conn, pid, g_src, g_ref, choice, recipient_cid, args)
            if not ok_g: return False, why_g, []
            if sp.get("direct") or sp.get("to_cid") != recipient_cid:
                return False, f"That answer must go to {_label(conn, pid, sp.get('to_cid') or '')}.", []
            rows.append({**sp, "matter_id": mid, "agenda_id": "", "line": sp["label"], "order_key": "", "order_args": {}})
            continue
        m = by_id.get(mid)
        if m is None:
            return False, "That matter is already settled.", []
        if m.get("on_road"):
            to_nm = m["on_road"].get("to_name") or ""
            return False, (f"Your answer already rides to {to_nm}." if to_nm
                           else "Your answer is already on the road."), []
        v = mt._resolve_verb(m, verb)
        if v is None or not v.get("enabled"):
            return False, (v or {}).get("why_not") or "That cannot be done with this matter.", []
        if v.get("choices") and "choice" in (v.get("needs") or []) and not choice \
                and verb in ("decree", "answer"):
            return False, "Choose your answer first.", []
        if choice and v.get("choices"):
            pick = next((c for c in v["choices"] if str(c.get("id")) == choice
                         or choice.startswith(f"{c.get('id')}:")), None)
            if pick is None:
                return False, "There is no such answer.", []
            if pick.get("enabled") is False:
                return False, pick.get("why_not") or "That answer cannot be given now.", []
        jo = _justice_order(m, verb, args)
        if jo is not None:      # the gate's order checks hold at the seal too (the cells, a regent, a duplicate)
            why = _justice_refusal(conn, pid, jo)
            if why:
                return False, why, []
            jk = order_key(jo[0], jo[1])
            if any(r.get("order_key") == jk for r in rows):
                return False, "That order cannot be sealed twice.", []
        how, cid = route(conn, pid, m, verb, args, ignore_room=True)
        if how not in ("deferred", "self"):
            return False, "That is not a matter to answer by letter.", []
        if cid != recipient_cid:
            return False, f"That answer must go to {_label(conn, pid, cid)}.", []
        src_m = m.get("source") or ""
        rows.append({"matter_id": mid, "verb": verb, "choice": choice, "args": args, "route": how, "kind": m.get("kind") or "",
                     "source": src_m, "inst_id": str((m.get("ref") or {}).get("iid") or ""), "in_reply_to": _matter_reply_to(conn, m),
                     "mint_letter": not (how == "self" and src_m in ("blackmail", "intrigue")),
                     "allow_captive_reply": _is_captive_matter(conn, pid, m, cid), "ref": dict(m.get("ref") or {}),
                     "agenda_id": str((m.get("ref") or {}).get("agenda_id") or ""), "prefill": prefill(m, verb, args),
                     "line": m.get("line") or "", "order_key": order_key(jo[0], jo[1]) if jo else "", "order_args": dict(jo[1]) if jo else {}})
    return True, "", rows


def seal_deferred(conn, letter, rows, now_min):
    """Record the deferred answers riding on this (already minted) letter and
    mark them on its blob. -> how many were recorded."""
    rows = [r for r in rows if r.get("route") == "deferred"]
    if not rows or letter is None:
        return 0
    recs = records(conn)
    fails = failures(conn)
    cleared = [r["matter_id"] for r in rows if r["matter_id"] in fails]
    for mid in cleared:
        fails.pop(mid, None)       # answered again: the old failure is no longer news
    for r in rows:
        recs[r["matter_id"]] = {"verb": r["verb"], "choice": r["choice"],
                                "args": r["args"], "letter_id": letter["id"],
                                "to_cid": letter.get("recipient_cid") or "",
                                "sealed_min": int(now_min), "kind": r["kind"],
                                "agenda_id": r["agenda_id"]}
        if r.get("order_key"):      # a docket order motion: the orders lane sees it riding (docket_orders)
            recs[r["matter_id"]].update(order_key=r["order_key"], order_args=dict(r.get("order_args") or {}))
    kept = [a for a in (letter.get("matter_answers") or []) if isinstance(a, dict) and a.get("order")]   # orders sealed first (post_api)
    letter["matter_answers"] = [{"matter_id": r["matter_id"], "verb": r["verb"],
                                 "choice": r["choice"], "line": r["line"]} for r in rows] + kept
    _pe().save_letter(conn, letter)
    _save_records(conn, recs)
    if cleared:
        _save_failures(conn, fails)
    for r in rows:
        print(f"{LOG} {r['matter_id']} {r['verb']} sealed to {letter.get('recipient_cid')} "
              f"in {letter['id']}")
    return len(rows)


def _envoy_args(args, ch):
    arg = dict(args.get("arg") or {}) if isinstance(args.get("arg"), dict) else {}
    if args.get("gift_d") is not None: arg.setdefault("gift_d", int(args["gift_d"]))
    if args.get("gift_from") in ("title", "purse"): arg.setdefault("gift_from", args["gift_from"])
    if args.get("ours_cid"): arg.setdefault("ours", str(args["ours_cid"]))
    if args.get("theirs_cid"): arg.setdefault("theirs", str(args["theirs_cid"]))
    tgt = str(args.get("target_cid") or args.get("task_target") or "")
    nt = "improve_relations" if ch == "polite" else str(args.get("next_task") or args.get("task") or ("" if ch in ("continue", "task") else ch) or "improve_relations")
    cont = bool(args["continue_task"]) if args.get("continue_task") is not None else (ch == "continue")
    return cont, nt, tgt, arg


def act_self(conn, pid, rows, note, reply_letter_id=""):
    """The SELF answers act at once; player prose rides in `reply_letter_id` (or
    each self-minting kind's own letter). -> [{matter_id, ok, reason, lines}]."""
    mt, pe, out, rlid = _mt(), _pe(), [], str(reply_letter_id or "")
    for r in rows:
        if r.get("route") != "self": continue
        args, body_txt = dict(r.get("args") or {}), note or r.get("prefill") or ""
        args["note"] = body_txt
        mid, src, verb, ch, rid = r["matter_id"], r.get("source") or "", r.get("verb") or "", r.get("choice") or "", r.get("ref_id") or ""
        try:
            if src == "statecraft" or (src == "contract" and verb in ("answer", "decree") and r.get("inst_id")):
                from db import diplomacy as dp
                res = dp.answer(conn, r.get("inst_id") or mid.split(":", 2)[-1], ch, note=body_txt, reply_letter_id=rlid)
                if res.get("ok"): mt.bump_epoch()
            elif src == "betray":
                from db import plot_betray
                res = plot_betray.answer_betray_offer(conn, pid, rid, ch, body=body_txt, now=pe._now_abs(conn), purse_choice=str(args.get("purse") or "privy"), reply_letter_id=rlid)
                if res.get("ok"): res.setdefault("lines", [f"Your reply ({res.get('outcome') or ch}) is sealed."])
            elif src == "tourney":
                from db import tournaments; res = tournaments.answer_invite(conn, pid, rid, ch == "accept")
                if res.get("ok"): res.setdefault("lines", ["Your reply to the tournament invitation is sealed."])
            elif src == "envoy_continue" and mid.startswith("gate:"):
                from db import diplomacy as dp; cont, nt, tgt, ea = _envoy_args(args, ch)
                res = dp.continue_envoy_task(conn, pid, rid, cont, next_task=nt, target_cid=tgt, arg=ea)
            elif src in ("spy_continue", "spy_order", "spy_stand_down") and mid.startswith("gate:"):
                from db import spy_staff
                res = (spy_staff.stand_down_agent(conn, pid, rid) if (src == "spy_stand_down" or ch == "stand_down") else spy_staff.order_agent(conn, pid, rid, str(args.get("task") or ch or "watch_court"), task_target_cid=str(args.get("task_target_cid") or ""), task_sub=str(args.get("task_sub") or ""), task_target=str(args.get("task_target") or "")))
                if res.get("ok"): res.setdefault("lines", ["Your orders ride to your agent."])
            elif src in ("kin_continue", "kin_ask"):
                from db import kin_abroad; cont, nt, tgt, ea = _envoy_args(args, ch)
                kmode = str(args.get("mode") or (ch if ch in ("envoy_task", "spy_work") else "envoy_task"))
                ktask = str(args.get("task") or ("" if ch in ("envoy_task", "spy_work") else ch) or "")
                res = (kin_abroad.continue_kin_task(conn, pid, rid, cont, next_task=nt, target_cid=tgt, arg=ea) if src == "kin_continue" else kin_abroad.ask_kin_abroad(conn, pid, rid, kmode, task=ktask, target_cid=tgt, arg=ea))
            elif src == "blackmail_demand":
                from db import blackmail
                res = blackmail.open_demand_from_spec(conn, pid, str(args.get("target_cid") or ""), args, via="letter", now_min=pe._now_abs(conn), status="in_flight")
                if res.get("ok") and rlid:
                    rec = res["demand"]; lt = pe.load_letter(conn, rlid)
                    if lt is not None: lt.update({"intent": "demand", "blackmail_demand": rec["id"], "blackmail_deed_id": rec["deed_id"]}); pe.save_letter(conn, lt)
                    blackmail._store(conn, rec, letter_id=rlid); res = {"ok": True, "bm_id": rec["id"], "letter_id": rlid, "lines": ["Your demand is sealed."]}
            elif verb == "war_warn_rival":
                from db import war_warning; today = int(mt._today(conn))
                res = war_warning.send_warning(conn, pid, str((r.get("ref") or {}).get("attacker_top") or ""), "letter", today, note=body_txt, reply_letter_id=rlid)
                if res.get("ok"):
                    ms = mt.load_matters_state(conn); ms["war_resolved"] = {**(ms.get("war_resolved") or {}), mid: today + 30}; mt.save_matters_state(conn, ms); mt.bump_epoch()
            elif src == "intrigue" and ch == "report":
                before = {l["id"] for l in pe.all_letters(conn) if l.get("sender_cid") == pid}; res = mt.act(conn, pid, mid, verb, args)
                if res.get("ok") and body_txt:
                    for nl in pe.all_letters(conn):
                        if nl["id"] not in before and nl.get("sender_cid") == pid and nl.get("plot_warning") and not nl.get("body"):
                            nl["body"] = body_txt; pe.save_letter(conn, nl); break
            else: res = mt.act(conn, pid, mid, verb, args)
        except Exception as exc:
            print(f"{LOG} {mid} {verb} failed: {exc}")
            res = {"ok": False, "reason": "It could not be done.", "lines": []}
        if res.get("ok") and (r.get("kind") in SELF_KINDS or src in ("envoy_continue", "spy_continue", "spy_order")):
            _note_on_order(conn, r, body_txt)
        print(f"{LOG} {mid} {verb} sent: {'ok' if res.get('ok') else res.get('reason')}")
        item = {"matter_id": mid, "ok": bool(res.get("ok")), "reason": res.get("reason") or "", "lines": list(res.get("lines") or [])}
        for k in ("succession", "game_over", "moved"):
            if res.get(k) is not None: item[k] = res[k]
        out.append(item)
    return out


NOTE_MAX = 600      # the lord's words kept on an order that mints no prose letter


def _note_on_order(conn, row, note):
    """A spy's or an envoy's order mints no prose letter: the lord's words are
    kept ON the order (the spy's order instrument, the envoy's pending task).
    Never raises."""
    note = " ".join(str(note or "").split())[:NOTE_MAX]
    if not note:
        return
    mid = str(row.get("matter_id") or "")
    oid = str(row.get("ref_id") or (mid.split(":", 1)[1] if ":" in mid else ""))
    try:
        from db import diplomacy
        if row.get("kind") in ("spy_continue", "spy_order"):
            from db import finance_engine as fe
            from db import spy_staff
            agent = spy_staff._agents(spy_staff._ensure(fe._load_state(conn))).get(oid) or {}
            iid = agent.get("order_inst") or ""
            if iid:
                diplomacy.edit_instrument(
                    conn, iid, lambda inst, _st: inst.setdefault("payload", {}).__setitem__("note", note))
        elif row.get("kind") == "envoy_continue":
            def _fn(st):
                e = diplomacy._envoys(st).get(oid)
                if isinstance(e, dict):
                    e["order_note"] = note
            diplomacy.edit(conn, _fn)
    except Exception as exc:
        print(f"{LOG} the order's note not kept: {exc}")


# ------------------------------------------------------ the letter lands

def on_delivered(conn, letter, reader_cid, now_min):
    """post_engine._made_known_to: the letter reached a reader. Only its own
    addressee, and only a letter not turned back, lands the answers it carries:
    each record is dropped FIRST (an on-road matter's verbs are disabled) and
    matters.act runs the recorded verb. A refusal leaves the matter back on the
    docket. Never raises."""
    answers = letter.get("matter_answers") or []
    if not answers or not reader_cid or reader_cid != letter.get("recipient_cid") \
            or letter.get("returned"):
        return 0
    recs = records(conn)
    mine = [a for a in answers if isinstance(a, dict) and not a.get("order")
            and (recs.get(str(a.get("matter_id") or "")) or {}).get("letter_id") == letter.get("id")]
    orders = [a for a in answers if isinstance(a, dict) and a.get("order")]
    if not mine:
        if not orders:
            return 0
        ol, oc = _deliver_orders(conn, _mt().player_id(conn), letter, orders, reader_cid, now_min)
        if oc:
            try:
                _pe().save_letter(conn, letter)
            except Exception as exc:
                print(f"{LOG} landed marks not saved: {exc}")
        return ol
    # the record holds the verb and args as sealed; the blob only says what rides
    held = [(a, recs.pop(str(a["matter_id"]))) for a in mine]
    _save_records(conn, recs)
    mt = _mt()
    pid = mt.player_id(conn)
    landed = 0
    failed = {}
    for a, rec in held:
        mid = str(a["matter_id"])
        verb = str(rec.get("verb") or a.get("verb") or "")
        args = dict(rec.get("args") or {})
        if rec.get("choice"):
            args.setdefault("choice", rec["choice"])
        if verb == "envoy_offer":
            args["by_post"] = True   # OPEN_ITEMS L1821: the offer goes by letter, not face to face
        try:
            res = mt.act(conn, pid, mid, verb, args, skip=() if mid.startswith("cause:") else ("military",), light=True)
        except Exception as exc:
            print(f"{LOG} {mid} {verb} failed: {exc}")
            res = {"ok": False, "reason": str(exc)}
        if res.get("ok"):
            landed += 1
            a["landed"] = True
            print(f"{LOG} {mid} {verb} landed with {reader_cid}")
        else:
            a["landed"] = False
            a["failed"] = str(res.get("reason") or "")[:200]
            failed[mid] = a["failed"]
            print(f"{LOG} {mid} {verb} failed: {res.get('reason')}")
    if failed:
        # the lord must not be left in silence: the open matter says its answer did not land
        # (decorate -> matter.answer_failed). Written here, outside any transaction.
        try:
            day = int(mt._clock(conn)[0])
            nm = _label(conn, pid, reader_cid)
            fails = failures(conn)
            for mid, why in failed.items():
                fails[mid] = {"to_name": nm, "reason": why, "day": day}
            _save_failures(conn, fails)
        except Exception as exc:
            print(f"{LOG} failure not kept: {exc}")
    if orders:
        landed += _deliver_orders(conn, pid, letter, orders, reader_cid, now_min)[0]
    try:
        _pe().save_letter(conn, letter)
    except Exception as exc:
        print(f"{LOG} landed marks not saved: {exc}")
    return landed


def on_letter_lost(conn, letter, why):
    """A letter that will never reach its addressee (returned, purloined): its
    answers are back on the docket. Never raises."""
    try:
        answers = letter.get("matter_answers") or []
        if not answers:
            return 0
        recs = records(conn)
        gone = [str(a.get("matter_id") or "") for a in answers if isinstance(a, dict) and not a.get("order")
                and (recs.get(str(a.get("matter_id") or "")) or {}).get("letter_id") == letter.get("id")]
        if gone:
            for mid in gone:
                recs.pop(mid, None)
                print(f"{LOG} {mid} back on the docket: the letter was {why}")
            _save_records(conn, recs)
        return len(gone) + _drop_orders_for_letter(conn, letter, answers, why)
    except Exception as exc:
        print(f"{LOG} lost-letter recovery skipped: {exc}")
        return 0


# ------------------------------------------------------ the letter's view

def matters_for(conn, pid, cid):
    """The open, not-on-road matters whose answer by letter goes to `cid`
    (the composer's 'Matters to answer'): [{id, line, kind, source, verbs,
    letter_to}]. Verbs are the matter's own (enabled/why_not)."""
    mt = _mt()
    out = []
    try:
        from db import bearer
        # bf1107 F-LETTER-2 (user 11-06 'letters take ~5 s'): the composer reads only id, line, lede,
        # kind, source, due_day, verbs - never the STAKES, the costliest per-card read in build():
        # light=True leaves them out (and a surface that lists verbs has no use for them).
        ms = bearer.visible(conn, mt.build(conn, pid, write=False, skip=("military",),
                                           light=True)[0])
    except Exception as exc:
        print(f"{LOG} matters for {cid} skipped: {exc}")
        return out
    cache = {}
    for m in ms:
        if m.get("on_road"):
            continue
        dv = next((v["id"] for v in m.get("verbs") or [] if v["id"] not in HOUSEKEEPING), "")
        if not dv:
            continue
        how, to = route(conn, pid, m, dv, None, cache, ignore_room=True)
        if how in ("deferred", "self") and to == cid:
            out.append(_row(conn, pid, m, to, how))
    return out


def _row(conn, pid, m, to, how):
    return {"id": m["id"], "line": m.get("line") or "", "lede": m.get("lede") or "",
            "kind": m.get("kind") or "", "source": m.get("source") or "",
            "source_label": m.get("source_label") or "",
            "due_day": int(m.get("due_day") or 0),
            "verbs": [v for v in m.get("verbs") or [] if v["id"] not in HOUSEKEEPING],
            "letter_to": {"cid": to, "name": _label(conn, pid, to), "route": how}}


def matters_on_letter(conn, pid, letter):
    """The open matters an incoming letter carries (letter['matter_ids']):
    [{id, line, verbs, letter_to, on_road}], the ones still standing only."""
    ids = [str(x) for x in (letter.get("matter_ids") or []) if x]
    if not ids:
        return []
    mt = _mt()
    try:
        ms = mt.build(conn, pid, write=False, skip=("military",))[0]
    except Exception as exc:
        print(f"{LOG} letter matters skipped: {exc}")
        return []
    by_id = {m["id"]: m for m in ms}
    # the chair's minutes name the council's ADVICE (council:<rec key>), whatever card
    # it overlays (bf1104d)
    by_rec = {f"council:{(m.get('ref') or {}).get('rec_key')}": m for m in ms
              if (m.get("ref") or {}).get("rec_key")}
    minutes = (letter.get("form") or {}).get("kind") == "minutes"
    out = []
    cache = {}
    for mid in ids:
        m = by_id.get(mid) or by_rec.get(mid)
        if m is None:
            continue
        if minutes:
            # the minutes offer the council's own verbs, and only while its advice
            # stands: once refused or let stand, the card's raw verbs (grant, decree)
            # are Before You's, never the minutes' (Argon on bf1104d)
            if not m.get("council_rec"):
                continue
            out.append({"id": m["id"], "line": m.get("line") or "", "lede": m.get("lede") or "",
                        "kind": m.get("kind") or "", "source": m.get("source") or "",
                        "source_label": m.get("source_label") or "",
                        "due_day": int(m.get("due_day") or 0),
                        "verbs": [v for v in m.get("verbs") or [] if v["id"] in _REC_VERBS],
                        "letter_to": None, "on_road": m.get("on_road")})
            continue
        dv = next((v["id"] for v in m.get("verbs") or [] if v["id"] not in HOUSEKEEPING), "")
        how, to = (route(conn, pid, m, dv, None, cache, ignore_room=True) if dv
                   else ("direct", ""))
        row = _row(conn, pid, m, to, how) if to else {
            "id": m["id"], "line": m.get("line") or "", "lede": m.get("lede") or "",
            "kind": m.get("kind") or "", "source": m.get("source") or "",
            "source_label": m.get("source_label") or "",
            "due_day": int(m.get("due_day") or 0),
            # the council's advice keeps its own verbs (seal / refuse, overrule /
            # let it stand): the minutes letter offers them, acting at once
            # (bf1104d, user 11-04)
            "verbs": [v for v in m.get("verbs") or []
                      if v["id"] not in HOUSEKEEPING
                      or (m.get("council_rec") and v["id"] in _REC_VERBS)],
            "letter_to": None}
        row["on_road"] = m.get("on_road")
        out.append(row)
    return out


def stamp_letter(conn, letter_id, matter_ids):
    """An incoming letter that carries matters keeps their ids (kept after
    reading: the hold release does not touch them). Never raises."""
    try:
        if not letter_id or not matter_ids:
            return False
        pe = _pe()
        letter = pe.load_letter(conn, letter_id)
        if letter is None:
            return False
        have = [str(x) for x in (letter.get("matter_ids") or [])]
        add = [str(x) for x in matter_ids if x and str(x) not in have]
        if not add:
            return False
        letter["matter_ids"] = have + add
        pe.save_letter(conn, letter)
        return True
    except Exception as exc:
        print(f"{LOG} letter matter ids not stamped: {exc}")
        return False


# ------------------------------------------------------ the orders lane (P8a)

def order_key(kind, args):
    spec = ORDER_KINDS.get(kind)
    tid = str((args or {}).get(spec["id"]) or "").strip() if spec else ""
    if tid and kind == "accuse":
        # per (deed, doer): on a plot deed one riding accusal must not shut the chip for every other conspirator.
        # Saves from before 11-29 hold `order:accuse:<deed>`; _riding_rec / _key_forms read both shapes.
        doer = str((args or {}).get("doer_id") or "").strip()
        return f"order:accuse:{tid}:{doer}" if doer else f"order:accuse:{tid}"
    return f"order:{kind}:{tid}" if tid else ""
def _key_forms(key):
    """A key and the pre-11-29 shape it replaced (an accusal keyed by its deed alone)."""
    parts = (key or "").split(":")
    return [key, ":".join(parts[:3])] if len(parts) == 4 and parts[1] == "accuse" else [key]
def _riding_rec(recs, key):
    """The riding record this order key names, whichever shape its key was saved under (an old save's accusal is
    matched by its kind and args, which always held the doer)."""
    if key in recs: return recs[key]
    if not key.startswith("order:accuse:"): return None
    return next((r for r in recs.values() if r.get("kind") == "accuse"
                 and order_key("accuse", r.get("args") or {}) == key), None)

def _clean_order_args(kind, args):
    spec = ORDER_KINDS.get(kind)
    if not spec or not isinstance(args, dict): return None
    if kind == "officer_batch":
        import json, zlib; args = dict(args)
        if not args.get("ops_json") and isinstance(args.get("ops"), list): args["ops_json"] = json.dumps(args["ops"], separators=(",", ":"))
        args.setdefault("batch_id", f"ob_{zlib.crc32(str(args.get('ops_json') or '').encode()) & 0xFFFFFFFF:08x}")
    out = {k: str(args.get(k) or "").strip() for k in spec["req"]}
    if not all(out.values()): return None
    out.update({k: str(args.get(k) or "").strip() for k in spec["opt"] if str(args.get(k) or "").strip()})
    return out
def _omap(conn, key, ms=None):
    raw = (ms if ms is not None else _mt().load_matters_state(conn)).get(key)
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, dict)} if isinstance(raw, dict) else {}
def _save_omap(conn, key, data, bound, sort_k):
    mt = _mt()
    if len(data) > bound:
        data = {k: data[k] for k in sorted(data, key=lambda k: int(data[k].get(sort_k) or 0))[-bound:]}
    ms = mt.load_matters_state(conn)
    ms[key] = data
    mt.save_matters_state(conn, ms)
    try: mt.bump_epoch()
    except Exception: pass
def riding_orders(conn, ms=None): return _omap(conn, ORDER_KEY, ms)
def live_riding_orders(conn, ms=None):
    """The orders whose letter still rides: a record whose letter is gone (lost, returned, purloined, read
    without landing) is ignored here as decorate ignores a matter's, so no order is stuck on the road for ever.
    The gate, the sealing, the book's maps and accusable_deeds read THIS; the arrival and the loss read the raw map."""
    return {k: r for k, r in riding_orders(conn, ms).items() if not _letter_gone(conn, r)}
def order_failures(conn, ms=None): return _omap(conn, ORDER_FAILED_KEY, ms)
def clear_order_failure(conn, key):
    try:
        fails = order_failures(conn) if key else {}
        if not key or not [k for k in _key_forms(key) if fails.pop(k, None) is not None]: return False
        _save_omap(conn, ORDER_FAILED_KEY, fails, FAILED_BOUND, "day")
        return True
    except Exception as exc:
        print(f"{LOG} clear order failure skipped: {exc}")
        return False
def _order_name(namer, cid):
    try:
        if not cid or (hasattr(namer, "knows") and not namer.knows(cid)): return "someone"
        return (namer(cid) or "").strip() or "someone"
    except Exception: return "someone"
def _in_cells(conn, cid):
    try:
        from db import dungeon
        return bool(cid and dungeon.edge_of(conn, cid))
    except Exception: return False
def _at_home(conn, pid, locs=None):
    """In his own hall: the keep holding his bed, or any place he himself holds (his other seats), and not on the road."""
    try:
        from db import word
        if pid in _riders(conn): return False
        here, seat = word.lord_place(conn, pid, locs), word.seat_of(conn, pid)
        if not here: return False
        if here == seat: return True
        import justice_api
        return here in (justice_api._player_counties(pid, conn)[0] or ())
    except Exception: return False
def _away_fn(conn, cache=None, pid=""):
    """-> f(cid): is that officer abroad (on the road, an envoy, away in a host / visit / sitting, or sent on a
    mission that takes him from the keep)? The predicates the herald's `_free` and the council's `abroad_why` use."""
    if cache is not None and "_away" in cache: return cache["_away"]
    try:
        from db import herald, diplomacy, officer_missions as om
        rid = _riders(conn, cache)      # one who rides in the LORD'S OWN party is with him, not away from him
        with_lord = {c for c, k in rid.items() if pid in rid and rid[pid] == k}
        gone = (set(rid) | set(diplomacy.envoy_cids(conn)) | set(herald.away_set(conn))) - with_lord
        st = om._fe()._load_state(conn)
        fn = lambda cid: cid in gone or not om.at_home_watching(st, cid)
    except Exception as exc:
        print(f"{LOG} who is away unread: {exc}")
        fn = lambda cid: False
    if cache is not None: cache["_away"] = fn
    return fn
def order_waits(conn, letter, reader_cid):
    """post_engine._collect: a letter that carries ORDERS is not collected from the bed of its officer while he is
    away: the order keeps riding until he is home (a dead or returned letter is handled before this is asked)."""
    try:
        if not reader_cid or not any(isinstance(a, dict) and a.get("order") for a in (letter.get("matter_answers") or [])): return False
        return bool(_away_fn(conn, None, _mt().player_id(conn))(reader_cid)) and not _waited_too_long(conn, letter)
    except Exception: return False
def _waited_too_long(conn, letter):
    """An order letter has waited on an abroad officer more than FAILED_DAYS past its arrival day: it waits no longer
    (an officer abroad for ever must not keep the order riding and its chip shut). _deliver_orders then fails it."""
    try:
        since = int(letter.get("eta_day") or 0) or int(letter.get("sent_minute") or 0) // 1440
        return bool(since) and int(_mt()._clock(conn)[0]) - since > FAILED_DAYS
    except Exception: return False
def order_block(conn, pid):
    """'' or why no order of his goes out at all: a regent holds his seal (a minor; a captive), or he is in the cells."""
    try:
        from db import contracts
        why = contracts._regency_refusal(conn, pid)
        if why: return why
    except Exception as exc:
        print(f"{LOG} regency unread: {exc}")
    return "You are held in the cells; no order of yours goes out." if _in_cells(conn, pid) else ""
def _holds_order_seat(conn, pid, kind, cid):
    spec = ORDER_KINDS.get(kind) or {}
    if spec.get("self"): return True        # the note is to the soul it names (appoint): no seat carries it
    if spec.get("herald"):
        from db import herald
        return herald.herald_of(conn, pid) == cid
    from db import officer_missions as om
    if spec.get("seats"): return any(om.seat_holder(conn, pid, s) == cid for s in spec["seats"])
    return bool(om._officer_holds(conn, pid, "inquire", cid)) if kind == "inquire" else (
        kind == "search" and any(om.seat_holder(conn, pid, s) == cid for s in om.SEARCH_SEATS))
def _order_carrier(conn, pid, kind, args, cache=None, skipped=None):
    """The officer who would carry it NOW: seated, alive, free, not the soul it is against, and not abroad (an
    away officer is skipped down the chain; his cid goes to `skipped` so the gate can say so)."""
    spec = ORDER_KINDS.get(kind)
    if not spec or not pid: return ""
    subj = str((args or {}).get(spec["subject"]) or "") if spec.get("subject") else ""
    away = _away_fn(conn, cache, pid)
    if spec.get("seats"):
        s_arg = str((args or {}).get(spec["seat_arg"]) or "").strip() if spec.get("seat_arg") else ""
        seats = (s_arg,) if s_arg in spec["seats"] else spec["seats"]
        for s in seats:
            cid = _seat(conn, pid, (s,), cache)
            if cid and cid != pid and cid != subj and not _in_cells(conn, cid):
                if away(cid):
                    if skipped is not None: skipped.append(cid)
                    continue
                return cid
        return ""
    if spec.get("herald"):
        from db import herald
        cid = herald.herald_of(conn, pid) or ""
    else:
        cid = str((args or {}).get(spec.get("officer") or "") or "").strip()
    if not cid or cid == pid or cid == subj or _in_cells(conn, cid): return ""
    if not (spec.get("herald") or _holds_order_seat(conn, pid, kind, cid)): return ""
    if away(cid):
        if skipped is not None: skipped.append(cid)
        return ""
    return cid
def _carrier_arrival_error(conn, pid, kind, args, reader_cid):
    spec = ORDER_KINDS.get(kind)
    if not spec: return "That order is not recognised."
    if not _mt()._alive(conn, reader_cid): return "The officer is dead."
    if _in_cells(conn, reader_cid): return "The officer is held in the cells."
    subj = str((args or {}).get(spec["subject"]) or "") if spec.get("subject") else ""
    if subj and reader_cid == subj: return "The officer cannot carry an order against themself."
    if not _holds_order_seat(conn, pid, kind, reader_cid):
        return "No longer your herald." if spec.get("herald") else "The officer no longer holds the seat."
    return ""
def _lord_knows_deed(conn, pid, deed_id):
    return bool(pid and deed_id and _mt()._rows(
        conn, "MATCH (c:Character {id: $c})-[:KNOWS_DEED]->(d:Deed {id: $d}) RETURN d.id", {"c": pid, "d": deed_id}))
def _known_case(conn, pid, case_id, namer=None, own_accuser=False, own_inquiry=False):
    if not pid or not case_id: return None
    try:
        import justice_api
        from db import deeds, justice_engine as je
        if justice_api._conn is None: justice_api.configure(conn)
        case = je.case_of(conn, case_id)
        if not case: return None
        if own_accuser and case.get("accuser_id") == pid: return case
        import cases_api
        if own_inquiry and cases_api.lord_owns_case(case, pid): return case   # a withdrawn (lapsed) one is still his to charge
        return justice_api.case_view(conn, pid, case, namer=namer or deeds.viewer_namer(conn, pid))[0]
    except Exception: return None
def _order_case_label(conn, pid, case_id, namer, crime=""):
    import justice_api
    k = _known_case(conn, pid, case_id, namer, own_inquiry=True)
    use_crime = crime or (k.get("crime") if k else "") or ""
    if not use_crime: return "the matter"
    lbl, vic = justice_api.matter_of(use_crime), (k.get("victim_id") if k else "") or ""
    return f"{lbl}, a wrong done to {_order_name(namer, vic)}" if (not crime and vic and vic != pid) else lbl
def order_prefill(conn, pid, kind, args, namer=None):
    args = args or {}
    if kind == "appoint":       # written to the soul it names
        return ("You are my justice no longer: I take back the chair at my moot." if args.get("dismiss")
                else "I name you my justice: sit in judgement at my moot in my stead.")
    from db import deeds
    namer = namer or deeds.viewer_namer(conn, pid)
    nm = lambda k: _order_name(namer, str(args.get(k) or ""))
    if kind == "audit": return "Go over the rolls of my treasury, and tell me what you find."
    if kind == "look_into": return "Look into this for me, and tell me what you find."
    if kind == "council": return "Lay this before my council at its next sitting."
    if kind == "watch": return f"Have {nm('cid')} watched, and tell me what you see."
    if kind == "read_letters": return f"Have {nm('cid')}'s letters copied to me."
    if kind == "search": return f"Search {nm('target_cid')}'s chamber, and bring me what you find."
    if kind == "inquire": return f"Take up the inquiry into {_order_case_label(conn, pid, str(args.get('case_id') or ''), namer)}."
    if kind == "charge":
        lbl = _order_case_label(conn, pid, str(args.get("case_id") or ""), namer, str(args.get("crime") or ""))
        return f"Charge {nm('accused_cid')} with {lbl}, and bring them before my court."
    if kind == "withdraw":
        k = _known_case(conn, pid, str(args.get("case_id") or ""), namer, own_accuser=True)
        acc = str((k or {}).get("accused_id") or "")
        if (k or {}).get("state") == "inquiry":     # crime-flow E7: an inquiry is CLOSED, not a charge withdrawn
            lbl = _order_case_label(conn, pid, str(args.get("case_id") or ""), namer)
            return f"Close the inquiry into {lbl}: no fault is found, and no one is charged. Let it rest."
        if not acc: return "I withdraw what I brought before the court. Let it rest."     # an inquiry names no one
        return f"I withdraw the charge against {_order_name(namer, acc)}. Let it rest."
    if kind == "accuse":
        import justice_api
        did = str(args.get("deed_id") or "")
        d = deeds.get(conn, did) if (did and _lord_knows_deed(conn, pid, did)) else None
        ck = deeds.effective_crime_key(d) if d else ""
        return f"Lay it before my court: {justice_api.matter_of(ck)}, against {nm('doer_id')}."
    if kind == "cry":
        pl = str(args.get("place_id") or "")
        row = _mt()._rows(conn, "MATCH (l:LocationNode {id: $l}) RETURN l.name", {"l": pl}) if pl else []
        return f"Have it cried at {(row[0][0] if row and row[0] and row[0][0] else '') or 'the place'}."
    return {"officer_batch": "Carry out the orders set down under my seal.",
            "ask_licence": "I ask leave under the crown's seal to charter a market in my shire.",
            "petition_charter": "I petition for the ducal charter, and send the customary gift.",
            "governor": "Come home from your county charge." if args.get("recall") else "Ride forth and govern that county in my name.",
            "prisoner_fate": f"See my word carried out in the cells: {args.get('fate') or 'attend to the prisoner'}.",
            "council_seat": (f"You are dismissed from your seat as {args.get('seat') or 'councillor'}." if args.get("dismiss") else f"Take your seat on my council as {args.get('seat') or 'councillor'}."),
            "council_mission": "Break off your errand and return." if args.get("mission_id") else "Set about this charge for my council at once."}.get(kind, "")
def justice_fort(conn, pid, locs=None):
    """crime-flow G2: the keep whose moot the lord's justice sits in - the one he stands in when he rules its moot,
    else the one his bed is in, else the first of his counties' seats. '' when he rules no moot."""
    try:
        from db import dungeon, moot_session as ms, post_engine
        import justice_api
        mine = lambda f: bool(f) and (ms.seat_of(conn, f) or {}).get("ruler_id") == pid
        for f in (dungeon._fort_of_here(conn, pid, locs), post_engine.place_of_char(conn, pid)):
            if mine(f): return f
        for county in sorted(justice_api._player_counties(pid, conn)[1] or ()):
            f = ms.seat_fort_of_county(conn, county)
            if mine(f): return f
    except Exception as exc:
        print(f"{LOG} justice's moot unread: {exc}")
    return ""
def _appoint_refusal(conn, pid, clean, locs=None):
    """'' or why naming (or dismissing) this justice cannot be done now: the drama chip's own gate
    (drama_actions._justice_chip_ok) at the lord's own moot (justice_fort), asked before a note is offered,
    when one is sealed, and again when it lands."""
    try:
        from db import drama_actions
        dismiss = bool(clean.get("dismiss"))
        fort = justice_fort(conn, pid, locs)
        if not fort: return "You hold no moot for a justice to sit in."
        if drama_actions._justice_chip_ok(conn, "dismiss_justice" if dismiss else "appoint_justice", pid, clean["cid"], fort):
            return ""
        return "They are not your justice." if dismiss else "They cannot be named your justice now."
    except Exception as exc:
        print(f"{LOG} justice check skipped: {exc}")
        return "It cannot be done just now."
_OUTSIDE_LANDS = "that matter lies outside your lands"
def _audit_refusal(conn, pid, clean):
    """'' or finance_audit.start_audit's own refusal, asked before the note is offered and again as it lands
    (writes nothing): the seal not his, an audit of that title already afoot, the steward asked to audit himself."""
    try:
        from db import finance_audit as fa
        tid, aud = clean["title_id"], clean["auditor_cid"]
        if not _mt()._rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->(t:TitleNode {id: $t}) RETURN t.id",
                           {"p": pid, "t": tid}):
            return "That seal is not yours."
        st = fa._fe()._load_state(conn)
        if tid in (st.get("audit") or {}): return "The rolls are already being gone over."
        if ((st.get("steward") or {}).get(tid) or {}).get("cid") == aud: return "A steward does not audit himself."
    except Exception as exc:
        print(f"{LOG} audit check skipped: {exc}")
    return ""
def _own_lands_refusal(conn, pid, kind, clean, cid, st, day):
    """The engine's own-lands refusal, asked before a note is offered: look_into mirrors deeds_api.look_into (an open
    inquiry on that deed he may see (case_view) runs the inquire ground test; none -> no refusal);
    inquire -> the test officer_missions.start_inquiry makes on arrival."""
    try:
        from db import justice_engine as je
        import justice_api
        if kind == "look_into":
            did = clean["deed_id"]
            case = justice_api._case_of_deed(conn, did)
            # FR4 [1]: as deeds_api.look_into - an uncased deed (or a case he may not see, case_view)
            # is looked into the old way, wherever it lies; only a KNOWN inquiry case runs the lands test
            if case: case = justice_api.case_view(conn, pid, case)[0]
            if not case or case.get("state") != "inquiry": return ""
        else:
            case = je.case_of(conn, clean["case_id"])
        if case and case.get("state") == "inquiry" and (case.get("detail_obj") or {}).get("inquiry", {}).get("by") != pid:
            places, counties = justice_api._player_counties(pid, conn)
            if not ({case.get("fort_id"), case.get("county_id")} & (set(places) | set(counties))): return "That matter lies outside your lands."
    except Exception as exc:
        print(f"{LOG} own-lands check skipped: {exc}")
    return ""
def _dry_refusal(conn, pid, kind, clean, cid, namer, from_skipped=False):
    """'' or the engine's OWN plain refusal for an order that could not be carried out as things stand (asked before a
    letter is offered, writes nothing): the officer already busy (officer_missions.active_of / on_duty, as start_search
    / start_inquiry / _start_soul_mission ask), a soul already watched or read, a search with no chamber in his keep
    (strongbox.sleeping_room, search.keep_authority), a herald already out (herald.riding / _free). When `from_skipped`
    is True (lord away, officer abroad), refusals about WHERE the officer is or that he is not yet back are skipped so
    the note seals and waits without leaking his whereabouts. accuse / charge / withdraw have their own dry checks."""
    try:
        nm = _cap1(_order_name(namer, cid))
        if kind == "appoint": return _appoint_refusal(conn, pid, clean)
        if kind == "audit": return _audit_refusal(conn, pid, clean)
        if kind == "cry":
            from db import herald
            ok, why = herald._free(conn, cid)
            if not ok and not (from_skipped and why in ("your herald is abroad as an envoy", "your herald is away on the road")):
                return why[:1].upper() + why[1:] + "."
            return "Your herald is already out on a cry." if herald.riding(conn, cid) else ""
        if kind not in _MISSION_ORDERS: return ""
        from db import officer_missions as om
        if kind == "search":
            from db import strongbox, search as _search
            tgt = clean["target_cid"]
            room = strongbox.sleeping_room(conn, tgt)
            if not room or not _mt()._alive(conn, tgt): return "There is no chamber of his to search."
            if not _search.keep_authority(conn, pid, room, [tgt]): return "That chamber is not in your keep to search."
        st = om._fe()._load_state(conn)
        day = int(om._today(conn))
        if kind in ("look_into", "inquire"):
            why = _own_lands_refusal(conn, pid, kind, clean, cid, st, day)
            if why: return why
        if kind in ("watch", "read_letters") and any(x.get("state") in om.ACTIVE and x.get("kind") == kind
                                                       and x.get("owner_pid") == pid for x in om._missions(st)):
            return "One of those is already afoot; let it run its course."
        if kind == "inquire" and any(x.get("state") in om.ACTIVE and x.get("kind") == "inquire" and x.get("officer_cid") == cid
                                     and x.get("case_id") == clean["case_id"] for x in om._missions(st)):
            return f"{nm} is already looking into that matter."
        if om.active_of(st, cid): return f"{nm} is already about another matter."
        if not from_skipped and not om.on_duty(st, cid, day): return f"{nm} is still on the road home."
    except Exception as exc:
        print(f"{LOG} dry order check skipped: {exc}")
    return ""
_ON_THE_ROAD = "You are on the road; no post leaves it. The order must wait until you are in a hall."
_NO_POST_HERE = "No post leaves this place. The order must wait until you are in a hall."
_NO_POST_ANSWER = "No post leaves this place. The answer must wait until you are in a hall."
_ON_THE_ROAD_ANSWER = "You are on the road; no post leaves it. The answer must wait until you are in a hall."
def _has_post(conn, pid, locs=None):
    """Does he stand in a place a post leaves from? Not in open country (a hunt, a riverbank, a ruin): word.lord_place
    resolves no fort / settlement / village there, and a note sealed 'from his seat' would land that night."""
    try:
        from db import word
        if word.lord_place(conn, pid, locs): return True
        # refuse only what is PROVABLY open country: he stands in a known room that belongs to no place. A lord
        # whose room is not known at all (between scenes; a probe that set none) is not refused (case_charge_probe)
        return not _room_of(conn, pid, locs)
    except Exception: return True
def _mission_busy(recs, cid): return any(r.get("kind") in _MISSION_ORDERS and r.get("to") == cid for r in recs.values())
def _cap1(s): return s[:1].upper() + s[1:]
def order_gate(conn, pid, kind, args, locs=None):
    from fastapi import HTTPException
    from db import deeds
    clean = _clean_order_args(kind, args)
    if clean is None: return None
    blk = order_block(conn, pid)
    if blk: raise HTTPException(status_code=409, detail=blk)
    key, namer, recs = order_key(kind, clean), deeds.viewer_namer(conn, pid), all_riding_orders(conn)
    held = _riding_rec(recs, key)      # the docket's own riding press / charge / inquiry is in `recs` (docket_orders)
    if held is not None:
        raise HTTPException(status_code=409, detail=f"That order is already on its way to {_order_name(namer, str(held.get('to') or ''))}.")
    if kind == "accuse" and _legacy_docket_press(conn, clean["deed_id"]):    # a docket press sealed before 11-29 rides
        raise HTTPException(status_code=409, detail="Your word on that is already on the road.")
    skipped, from_skipped = [], False
    cid = _order_carrier(conn, pid, kind, clean, skipped=skipped)
    if not cid:
        home = _at_home(conn, pid, locs)
        if not skipped:
            if home: return None
            raise HTTPException(status_code=409, detail="There is no one to carry that order.")
        # FR8a C6: an order whose subject IS its reader (appoint, audit) to a soul away goes by letter, as the
        # dossier / finance page offers it ("by letter"), never "must wait"
        if home and not (ORDER_KINDS[kind].get("self") or kind == "officer_batch"):        # in his own hall the court speaks its orders itself (justice never deadlocks); the rest wait
            if ORDER_KINDS[kind].get("seats") == _COURT_SEATS: return None
            raise HTTPException(status_code=409, detail=f"{_cap1(_order_name(namer, skipped[0]))} is away; the order must wait.")
        cid, from_skipped = skipped[0], True    # from another keep he cannot know where his officer is today: the note is sealed and WAITS
    if kind in _MISSION_ORDERS and _mission_busy(recs, cid):
        raise HTTPException(status_code=409, detail=f"{_cap1(_order_name(namer, cid))} already has an order of yours on the road.")
    rid = _riders(conn)
    if (kind in _MISSION_ORDERS or kind == "cry") and pid in rid and rid.get(pid) == rid.get(cid):
        raise HTTPException(status_code=409, detail=f"{_cap1(_order_name(namer, cid))} is on the road with you; the order must wait.")
    if face_to_face(conn, pid, cid, locs):
        # an errand or a cry is done from his keep: with the officer beside him in another hall it cannot start now
        # (the same refusal as a companion on the road), and no letter is offered to a man standing at his elbow
        if (kind in _MISSION_ORDERS or kind == "cry") and not _at_home(conn, pid, locs):
            raise HTTPException(status_code=409, detail=f"{_cap1(_order_name(namer, cid))} is away from your keep with you; the order must wait.")
        return None
    if pid in rid:        # no post leaves the road, and a note sealed on it would land at home in no time
        raise HTTPException(status_code=409, detail=_ON_THE_ROAD)
    if not _has_post(conn, pid, locs): raise HTTPException(status_code=409, detail=_NO_POST_HERE)
    why = _dry_refusal(conn, pid, kind, clean, cid, namer, from_skipped=from_skipped)      # never offer a letter for an order that cannot be done
    if why: raise HTTPException(status_code=409, detail=why)
    paged, page_why = (None, "") if from_skipped else _by_page(conn, pid, kind, clean, key, cid, namer, locs)
    if paged is not None:
        return paged        # C2.5: the page walks it to him in this keep; the client shows the one line
    return {"ok": False, "reason": "by_letter", "route": "by_letter", "why": page_why,
            "letter_to": {"cid": cid, "name": _order_name(namer, cid)},
            "prefill": order_prefill(conn, pid, kind, clean, namer=namer), "order": {"key": key, "kind": kind, "args": clean}}
def order_gate_env(conn, pid, kind, args):
    from fastapi import HTTPException
    try: g = order_gate(conn, pid, kind, args)
    except HTTPException as exc: return {"ok": False, "reason": str(exc.detail), "error": str(exc.detail), "lines": []}
    return {**g, "lines": [g["line"]] if g.get("line") else []} if g is not None else None
PAGE_LID = "page:"     # a riding order the lord's page carries: letter_id = PAGE_LID + errand id


def _by_page(conn, pid, kind, clean, key, cid, namer, locs=None, matter=None):
    """crime-flow C2.5 (PLAN §11 Q2): an officer elsewhere in the SAME keep gets the order (or
    council_rec answer) by the lord's page at once. -> (result or None, why)."""
    try:
        from db import errand_engine, post_engine
        if errand_engine._conn is None:
            errand_engine.configure(conn)
        rid = _riders(conn)
        if pid in rid or cid in rid or not _at_home(conn, pid, locs) \
                or post_engine.place_of_char(conn, pid) != post_engine.place_of_char(conn, cid):
            return None, ""
        cc, why = errand_engine.page_for_order(cid)
        if cc is None:
            return None, why
        room = _room_of(conn, cid, locs)
        if matter is not None:
            m, verb, args = matter
            choice = str((args or {}).get("choice") or "")
            rec = errand_engine.start_matter(cc, cid, {"matter_id": m["id"], "verb": verb, "choice": choice})
            recs = records(conn)
            recs[m["id"]] = {"verb": verb, "choice": choice, "args": dict(args or {}), "letter_id": PAGE_LID + rec["id"],
                             "to_cid": cid, "sealed_min": int(cc["now_min"]), "kind": m.get("kind") or "",
                             "agenda_id": str((m.get("ref") or {}).get("agenda_id") or "")}
            _save_records(conn, recs)
            fails = failures(conn)
            if fails.pop(m["id"], None) is not None: _save_failures(conn, fails)
            off_nm, extra = _label(conn, pid, cid), {}
        else:
            rec = errand_engine.start_order(cc, cid, {"key": key, "kind": kind, "args": dict(clean)})
            recs = riding_orders(conn)
            recs[key] = {"kind": kind, "args": dict(clean), "letter_id": PAGE_LID + rec["id"], "to": cid,
                         "to_name": _order_name(namer, cid), "sealed_min": int(cc["now_min"])}
            _save_omap(conn, ORDER_KEY, recs, RECORDS_BOUND, "sealed_min")
            clear_order_failure(conn, key)
            off_nm, extra = _order_name(namer, cid), {"order": {"key": key, "kind": kind, "args": clean}}
        page_nm, place = rec["actor_name"] or "Your page", (errand_engine._room_name(conn, room) or "") if room else ""
        line = f"{page_nm} takes it to {off_nm}" + (f" in {place}" if place else "") + "."
        return {"ok": True, "reason": "by_page", "route": "by_page", "line": line, "bearer_name": page_nm,
                "officer_name": off_nm, "officer_place": place, "why": "", **extra}, ""
    except Exception as exc:
        print(f"{LOG} page carriage skipped: {exc}")
        return None, ""


def page_order_arrived(conn, rec, now_min):
    """The page has handed the sealed order to its officer (errand_engine._step_hunt): act it as a letter's
    order acts on arrival (_carrier_arrival_error, then _exec_order); a refusal is recorded as a failure."""
    order = rec.get("order") or {}
    key, lid = str(order.get("key") or ""), PAGE_LID + str(rec.get("id") or "")
    orecs = riding_orders(conn)
    held = orecs.get(key)
    if not held or held.get("letter_id") != lid:
        return False                    # superseded or already gone
    orecs.pop(key, None)
    _save_omap(conn, ORDER_KEY, orecs, RECORDS_BOUND, "sealed_min")
    pid, reader = str(rec.get("principal") or ""), str(rec.get("target") or "")
    kind, args = str(held.get("kind") or ""), dict(held.get("args") or {})
    err = _carrier_arrival_error(conn, pid, kind, args, reader)
    try: res = {"ok": False, "reason": err} if err else _exec_order(conn, pid, reader, kind, args, now_min)
    except Exception as exc: res = {"ok": False, "reason": str(exc)}
    if (res or {}).get("ok"):
        try: _mt().bump_epoch()
        except Exception: pass
        return True
    _record_failure(conn, pid, key, kind, args, reader, str((res or {}).get("reason") or "It could not be carried out."))
    return False


def page_order_failed(conn, rec, why):
    """The page never reached the officer (not found; the day ran out): the order is dropped and its failure shown."""
    order = rec.get("order") or {}
    key, lid = str(order.get("key") or ""), PAGE_LID + str(rec.get("id") or "")
    orecs = riding_orders(conn)
    held = orecs.get(key)
    if not held or held.get("letter_id") != lid:
        return False
    orecs.pop(key, None)
    _save_omap(conn, ORDER_KEY, orecs, RECORDS_BOUND, "sealed_min")
    if held.get("kind") == "officer_batch" and (bid := str((held.get("args") or {}).get("batch_id") or "")):
        from db import officer_proposals as op; bs = op.load_batches(conn)
        if (bs.get(bid) or {}).get("status") == "in_transit": bs.pop(bid, None); op.save_batches(conn, bs)
    _record_failure(conn, str(rec.get("principal") or ""), key, str(held.get("kind") or ""),
                    dict(held.get("args") or {}), str(rec.get("target") or ""), why)
    return True


def _record_failure(conn, pid, key, kind, args, reader, why):
    from db import deeds
    ofails = order_failures(conn)
    ofails[key] = {"kind": kind, "to": reader, "to_name": _order_name(deeds.viewer_namer(conn, pid), reader),
                   "reason": why[:200], "day": int(_mt()._clock(conn)[0]),
                   **({"case_id": str(args["case_id"])} if args.get("case_id") else {}),
                   **({"deed_id": str(args["deed_id"])} if kind == "accuse" and args.get("deed_id") else {})}
    _save_omap(conn, ORDER_FAILED_KEY, ofails, FAILED_BOUND, "day")


def _fail_matter(conn, pid, mid, reader, why):
    fails = failures(conn)
    fails[mid] = {"to_name": _label(conn, pid, reader), "reason": str(why or "It could not be carried out.")[:200], "day": int(_mt()._clock(conn)[0])}
    _save_failures(conn, fails)


def page_matter_arrived(conn, rec, now_min):
    if not page_matter_failed(conn, rec, None):
        return False
    mid, held = str((rec.get("matter") or {}).get("matter_id") or ""), rec["_held"]
    pid, args = str(rec.get("principal") or ""), dict(held.get("args") or {})
    if held.get("choice"):
        args.setdefault("choice", held["choice"])
    try:
        res = _mt().act(conn, pid, mid, str(held.get("verb") or ""), args, skip=() if mid.startswith("cause:") else ("military",), light=True)
    except Exception as exc:
        res = {"ok": False, "reason": str(exc)}
    if (res or {}).get("ok"):
        return True
    _fail_matter(conn, pid, mid, str(rec.get("target") or ""), (res or {}).get("reason"))
    return False


def page_matter_failed(conn, rec, why):
    mid, lid = str((rec.get("matter") or {}).get("matter_id") or ""), PAGE_LID + str(rec.get("id") or "")
    recs = records(conn)
    held = recs.get(mid)
    if not held or held.get("letter_id") != lid:
        return False
    recs.pop(mid, None)
    _save_records(conn, recs)
    rec["_held"] = held
    if why is not None:
        _fail_matter(conn, str(rec.get("principal") or ""), mid, str(rec.get("target") or ""), why)
    return True


def _order_known_ok(conn, pid, kind, clean, namer):
    if kind in ("accuse", "look_into", "council"): return _lord_knows_deed(conn, pid, clean["deed_id"])
    if kind == "cry":
        from db import herald
        return herald._knows(conn, pid, clean["deed_id"])
    if kind in ("charge", "withdraw", "inquire"):
        return _known_case(conn, pid, clean["case_id"], namer, own_accuser=(kind == "withdraw"),
                           own_inquiry=(kind == "charge")) is not None
    if kind == "appoint": return not _appoint_refusal(conn, pid, clean)
    if kind == "audit": return not _audit_refusal(conn, pid, clean)
    return (not clean.get("case_id")) or _known_case(conn, pid, clean["case_id"], namer) is not None
def check_orders(conn, pid, recipient_cid, orders):
    if not orders: return True, "", []
    if len(orders) > MAX_ANSWERS: return False, f"A letter carries at most {MAX_ANSWERS} orders.", []
    from db import deeds
    namer, recs, cache, seen, rows, m_seen = deeds.viewer_namer(conn, pid), all_riding_orders(conn), {}, set(), [], False
    blk = order_block(conn, pid)
    if blk: return False, blk, []
    if pid in _riders(conn, cache): return False, _ON_THE_ROAD, []
    if not _has_post(conn, pid): return False, _NO_POST_HERE, []
    for o in orders:
        o = o if isinstance(o, dict) else {}
        kind, clean = str(o.get("kind") or ""), _clean_order_args(str(o.get("kind") or ""), o.get("args") or o)
        key, given = (order_key(kind, clean) if clean is not None else ""), str(o.get("key") or "")
        if kind == "officer_batch" and given and f"order:{given}" == key: given = key
        if not key or (given and given != key) or key in seen or not _order_known_ok(conn, pid, kind, clean, namer):
            return False, "That order cannot be sealed.", []
        held = _riding_rec(recs, key)
        if held is not None:
            return False, f"That order is already on its way to {_order_name(namer, str(held.get('to') or ''))}.", []
        if kind == "accuse" and _legacy_docket_press(conn, clean["deed_id"]):
            return False, "Your word on that is already on the road.", []
        skipped, from_skipped = [], False
        cid = _order_carrier(conn, pid, kind, clean, cache, skipped)
        if not cid and skipped and (not _at_home(conn, pid) or ORDER_KINDS[kind].get("self") or kind == "officer_batch"):
            cid, from_skipped = skipped[0], True        # abroad himself (or order to an away soul) it seals and waits (order_gate)
        if not cid:
            if skipped: return False, f"{_cap1(_order_name(namer, skipped[0]))} is away; the order must wait.", []
            return False, "There is no one to carry that order.", []
        if cid != recipient_cid: return False, f"That order must go to {_order_name(namer, cid)}.", []
        why = _dry_refusal(conn, pid, kind, clean, cid, namer, from_skipped=from_skipped)
        if why: return False, why, []
        if kind in _MISSION_ORDERS:
            if m_seen:      # two errands in ONE letter: nothing is on the road yet, so say what is true
                return False, (f"One letter can carry one errand for {_order_name(namer, cid)}. "
                               "Send the other when this one is done."), []
            if _mission_busy(recs, cid):
                return False, f"{_cap1(_order_name(namer, cid))} already has an order of yours on the road.", []
            m_seen = True
        seen.add(key)
        rows.append({"key": key, "kind": kind, "args": clean, "to": cid, "to_name": _order_name(namer, cid),
                     "prefill": order_prefill(conn, pid, kind, clean, namer=namer)})
    return True, "", rows
def seal_orders(conn, letter, rows, now_min):
    if not rows or letter is None: return 0
    recs, fails, to_cid = live_riding_orders(conn), order_failures(conn), letter.get("recipient_cid") or ""
    cleared = [k for r in rows for k in _key_forms(r["key"]) if fails.pop(k, None) is not None]
    existing = [dict(a) for a in (letter.get("matter_answers") or []) if isinstance(a, dict)]
    for r in rows:
        recs[r["key"]] = {"kind": r["kind"], "args": dict(r.get("args") or {}), "letter_id": letter["id"],
                          "to": to_cid or r.get("to") or "", "to_name": r.get("to_name") or "", "sealed_min": int(now_min)}
        existing.append({"matter_id": r["key"], "verb": r["kind"], "choice": "",
                         "line": r.get("prefill") or "", "order": True, "kind": r["kind"], "key": r["key"]})
    letter["matter_answers"] = existing
    _pe().save_letter(conn, letter)
    _save_omap(conn, ORDER_KEY, recs, RECORDS_BOUND, "sealed_min")
    if cleared: _save_omap(conn, ORDER_FAILED_KEY, fails, FAILED_BOUND, "day")
    return len(rows)
def _exec_order(conn, pid, reader_cid, kind, args, now_min, letter=None):
    day, mn, g = (int(now_min) // 1440 if now_min else None), (int(now_min) if now_min else None), lambda k: str(args.get(k) or "")
    if kind == "officer_batch": from db import officer_proposals as op; return op.settle_arrived_batch(conn, pid, reader_cid, args, now_min, letter=letter)
    if kind == "ask_licence": from db import finance_engine as fe, finance_sweep as fsw; return fsw.apply_decision(conn, fe, pid, g("title_id"), {"kind": "ask_licence", "args": {"county_id": g("county_id")}}, by="decree")
    if kind in ("petition_charter", "governor"): import military_api as ma; return ma.do_act(conn, ma.MilitaryActBody(action="petition_charter" if kind == "petition_charter" else ("recall_governor" if g("recall") else "appoint_governor"), duchy_tid=g("duchy_tid"), tid=g("tid"), cid=g("cid")), _direct=True)
    if kind == "prisoner_fate": from db import dungeon; return dungeon.act(conn, {"cid": g("cid"), "fate": g("fate"), "arg": g("arg") or None, "arg2": g("arg2") or None})
    if kind == "council_seat": from db import council_engine as ce; return ce.dismiss_officer(conn, pid, g("seat")) if g("dismiss") else ce.appoint(conn, pid, g("seat"), g("cid"))
    if kind == "council_mission": from db import officer_missions as om, war_engine as we; return om.cancel_mission(conn, pid, g("mission_id"), day) if g("mission_id") else om.start_mission(conn, pid, we._player_war_title(conn)[1], g("kind"), g("officer_cid"), g("target_tid"), day)
    if kind in ("accuse", "charge", "look_into"):
        import justice_api
        if justice_api._conn is None: justice_api.configure(conn)
        if kind == "accuse": return justice_api.accuse(conn, pid, g("doer_id"), g("deed_id"), minute=mn)
        if kind == "charge":
            import cases_api
            return cases_api.charge_case(conn, pid, g("case_id"), g("accused_cid"), g("crime"))
        import deeds_api
        return deeds_api.look_into(conn, pid, g("deed_id"), day_ord=day)
    if kind == "council":
        import cases_api
        return cases_api.bring_to_council(conn, pid, g("deed_id"), mn)
    if kind == "withdraw":
        from db import justice_engine as je
        res = je.withdraw_press(conn, g("case_id"), pid)
        if res.get("ok"): _mt().bump_epoch()
        return res
    if kind == "cry":
        from db import herald
        return herald.proclaim(conn, reader_cid, g("deed_id"), g("place_id"), now_min=mn)
    if kind == "appoint":       # asked again on arrival: the court may have changed while it rode
        why = _appoint_refusal(conn, pid, args)
        if why: return {"ok": False, "reason": why}
        from db import moot_session as ms
        res = ms.dismiss_justice(conn, pid) if g("dismiss") else ms.appoint_justice(conn, pid, g("cid"))
        if res.get("ok"): _mt().bump_epoch()      # who judges the moot is on the docket's cards
        return res
    if kind == "audit":         # the seven days start now, when the note reaches the auditor
        from db import finance_audit
        res = finance_audit.start_audit(conn, pid, g("title_id"), g("auditor_cid"), day_ord=day)
        if res.get("ok"): _mt().bump_epoch()
        return res
    from db import officer_missions as om
    if kind == "inquire": return om.start_inquiry(conn, pid, g("case_id"), g("officer_cid"), day_ord=day)
    if kind == "watch": return om.start_watch(conn, pid, g("cid"), case_id=g("case_id"), day_ord=day)
    if kind == "read_letters": return om.start_read_letters(conn, pid, g("cid"), case_id=g("case_id"), day_ord=day)
    if kind == "search": return om.start_search(conn, pid, g("officer_cid"), g("target_cid"), g("case_id"), day_ord=day)
    return {"ok": False, "reason": "unknown order"}
def _deliver_orders(conn, pid, letter, order_entries, reader_cid, now_min):
    landed = 0
    try:
        orecs, lid = riding_orders(conn), letter.get("id")
        held = [(a, k, orecs.pop(k)) for a in order_entries
                for k in (str(a.get("key") or a.get("matter_id") or ""),)
                if lid and k in orecs and orecs[k].get("letter_id") == lid
                and (not orecs[k].get("to") or orecs[k].get("to") == reader_cid)]
        if not held or order_waits(conn, letter, reader_cid): return 0, False    # an officer abroad reads nothing: it keeps riding
        _save_omap(conn, ORDER_KEY, orecs, RECORDS_BOUND, "sealed_min")
        failed = {}
        # it stopped waiting (_waited_too_long) with the officer still abroad: it is not done from abroad, it failed
        stale = _waited_too_long(conn, letter) and bool(_away_fn(conn, None, pid)(reader_cid))
        for a, key, rec in held:
            kind, args = str(rec.get("kind") or a.get("kind") or ""), dict(rec.get("args") or {})
            err = "The officer was abroad too long to carry it out." if stale else _carrier_arrival_error(conn, pid, kind, args, reader_cid)
            try: res = {"ok": False, "reason": err} if err else _exec_order(conn, pid, reader_cid, kind, args, now_min, letter=letter)
            except Exception as exc: res = {"ok": False, "reason": str(exc)}
            if (res or {}).get("ok"): landed, a["landed"] = landed + 1, True
            else:
                why = str((res or {}).get("reason") or "It could not be carried out.")[:200]
                a["landed"], a["failed"], failed[key] = False, why, (kind, why, str(args.get("case_id") or ""), str(args.get("deed_id") or "") if kind == "accuse" else "")
        if failed:
            from db import deeds
            day, nm, ofails = int(_mt()._clock(conn)[0]), _order_name(deeds.viewer_namer(conn, pid), reader_cid), order_failures(conn)
            for key, (okind, why, cid_opt, did_opt) in failed.items():
                ofails[key] = {"kind": okind, "to": reader_cid, "to_name": nm, "reason": why, "day": day, **({"case_id": cid_opt} if cid_opt else {}),
                               **({"deed_id": did_opt} if did_opt else {})}     # an accusal's key names its doer too
            _save_omap(conn, ORDER_FAILED_KEY, ofails, FAILED_BOUND, "day")
        return landed, True
    except Exception as exc:
        print(f"{LOG} order delivery skipped: {exc}")
        return landed, False
def _drop_orders_for_letter(conn, letter, answers, why):
    orecs, lid = riding_orders(conn), letter.get("id")
    ogone = list(dict.fromkeys(
        k for a in answers if isinstance(a, dict) and a.get("order")
        for k in (str(a.get("key") or a.get("matter_id") or ""),)
        if lid and (orecs.get(k) or {}).get("letter_id") == lid))
    if not ogone: return 0
    for key in ogone: orecs.pop(key, None)
    _save_omap(conn, ORDER_KEY, orecs, RECORDS_BOUND, "sealed_min")
    return len(ogone)
_SOUL_ORDERS = ("watch", "read_letters", "search")
def order_book(conn, pid, namer=None, today=0):
    """EVERY live riding order and every unexpired failure, read ONCE per request: {deed_r, case_r, soul_r,
    deed_f, case_f, soul_f}, each id -> [{kind, to_name[, reason][, cid]}]. Riding is oldest first, failed newest
    first. A per-soul order (watch / read_letters / search) is listed under its soul AND, with the soul's `cid`, under
    the case it carries. Names come from the lord's own namer."""
    bk = {k: {} for k in ("deed_r", "case_r", "soul_r", "deed_f", "case_f", "soul_f")}
    add = lambda m, k, v: m.setdefault(str(k), []).append(v) if k else None
    try:
        ms = _mt().load_matters_state(conn)
        orecs, ofails = live_riding_orders(conn, ms), order_failures(conn, ms)
        if not orecs and not ofails: return bk
        from db import deeds
        namer = namer or deeds.viewer_namer(conn, pid)
        for r in sorted(orecs.values(), key=lambda x: int(x.get("sealed_min") or 0)):
            args, kind = r.get("args") or {}, str(r.get("kind") or "")
            to_nm = _order_name(namer, str(r["to"])) if r.get("to") else (str(r.get("to_name") or "") or "someone")
            val = {"kind": kind, "to_name": to_nm, **({"doer_id": str(args["doer_id"])} if kind == "accuse" and args.get("doer_id") else {})}
            soul = str(args.get("target_cid" if kind == "search" else "cid") or "") if kind in _SOUL_ORDERS else ""
            add(bk["deed_r"], args.get("deed_id"), val)
            add(bk["case_r"], args.get("case_id"), {**val, **({"cid": soul} if soul else {})})
            add(bk["soul_r"], soul, val)
        for key, f in sorted(ofails.items(), key=lambda kv: -int(kv[1].get("day") or 0)):
            if today and int(f.get("day") or 0) and today - int(f["day"]) > FAILED_DAYS: continue
            parts = key.split(":", 2)
            kind, tid = str(f.get("kind") or (parts[1] if len(parts) == 3 else "")), (parts[2] if len(parts) == 3 else "")
            if kind == "accuse" and f.get("deed_id"): tid = str(f["deed_id"])     # order:accuse:<deed>:<doer>
            to_nm = _order_name(namer, str(f["to"])) if f.get("to") else (str(f.get("to_name") or "") or "someone")
            val = {"kind": kind, "to_name": to_nm, "reason": str(f.get("reason") or "")}
            soul = tid if kind in _SOUL_ORDERS else ""
            if kind in ("accuse", "look_into", "cry", "council") and tid: add(bk["deed_f"], tid, val)
            elif kind in ("charge", "withdraw", "inquire") and tid: add(bk["case_f"], tid, val)
            elif f.get("case_id"): add(bk["case_f"], f["case_id"], {**val, **({"cid": soul} if soul else {})})
            add(bk["soul_f"], soul, val)
    except Exception as exc:
        print(f"{LOG} order book skipped: {exc}")
    return bk
def _plain(rows): return [{k: v for k, v in x.items() if k != "cid"} for x in rows]
def lists_for_deed(bk, deed_id, case_id=""):
    """(ridings, orders_failed) for one deed's row: orders about the deed, then about its known case."""
    whole = lambda rows: [x for x in rows if not x.get("cid")]     # a per-soul order stays on its soul's own row
    return (_plain(bk["deed_r"].get(deed_id, []) + (whole(bk["case_r"].get(case_id, [])) if case_id else [])),
            _plain(bk["deed_f"].get(deed_id, []) + (whole(bk["case_f"].get(case_id, [])) if case_id else [])))
def deed_order_maps(conn, pid, namer=None, today=0):
    """The first order of each, by deed and by case: (riding by deed, riding by case, failed by deed, failed by case)."""
    bk = order_book(conn, pid, namer, today)
    first = lambda m: {k: _plain(v)[0] for k, v in m.items() if v}
    return first(bk["deed_r"]), first(bk["case_r"]), first(bk["deed_f"]), first(bk["case_f"])
