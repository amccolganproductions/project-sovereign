"""
Context-gated player verbs (P7 D4).

The server decides WHEN a verb exists; the client only renders what it is
handed; the LLM never sees the menu. A chosen verb resolves MECHANICALLY
first (keyed hashes + traits + evidence), and the dialogue model receives a
one-line outcome directive to perform. Under SOVEREIGN_NO_LLM the canned
line ships instead. Gates are re-validated at act time: a stale chip gets a
canned deflection turn, never an error.
"""
from db import drama_engine as de

VERB_LABELS = {
    "confront": "Confront",
    "reveal": "Reveal",
    "dismiss": "Dismiss from service",
    "gaol": "Send to the cells",
    "blackmail": "Blackmail",
    "spread": "Spread the word",
    "quash": "Quash the rumor",
    "answer_call": "Answer the call — the banners ride",
    "beg_off": "Pay the scutage instead",
    "refuse": "Refuse the summons",
    "war_news": "Ask for news of the war",
    "ask_around": "Ask for news",
    # The hall moot (justice M1): the lord's dooms over an open case. The
    # hundred is folded into the moot (C5a): a judge may also acquit, speak
    # the blood-price, hang - or bind the matter over to the SHIRE.
    "doom_bot": "Doom: bot to the wronged",
    "doom_wite": "Doom: a wite to the hall",
    "doom_gaol": "Doom: the cells",
    "doom_wergild": "Doom: the blood-price",
    "doom_hang": "Doom: the rope",
    # C9, punishments that mark (a commoner's body; any station's banishment)
    "doom_stocks": "Doom: the stocks",
    "doom_flog": "Doom: the lash",
    "doom_brand": "Doom: the brand",
    "doom_banish": "Doom: banishment",
    # the judge's rope waits for the dawn; until then he may still pardon
    "pardon_condemned": "Pardon the condemned",
    "send_to_shire": "Bind over to the shire",
    "acquit": "Acquit the accused",
    "pardon": "Pardon the matter",
    # The shire court (justice M3/C5a): the accused player canvasses helpers.
    "ask_oath": "Ask them to swear with you before the shire",
    # The blood-price (justice M4): answer the kin's demand.
    "pay_wergild": "Pay the blood-price",
    "deny_wergild": "Refuse the blood-price",
    # The lord's moot (C5a): the ruler names a justice to judge in his stead,
    # or takes the chair back.
    "appoint_justice": "Appoint as justice",
    "dismiss_justice": "Dismiss the justice",
}

# The summons answers lead — a herald in the yard is not kept waiting;
# an open case before the lord comes next (the moot outranks gossip);
# a man gathering oaths for his own neck asks before he gossips.
_ORDER = ["answer_call", "beg_off", "refuse", "pardon_condemned",
          "doom_bot", "doom_wite", "doom_gaol", "doom_wergild", "doom_hang",
          "doom_stocks", "doom_flog", "doom_brand", "doom_banish",
          "send_to_shire", "pardon", "acquit",
          "pay_wergild", "deny_wergild", "ask_oath",
          "appoint_justice", "dismiss_justice",
          "confront", "dismiss", "gaol",
          "blackmail", "reveal", "quash", "spread", "war_news", "ask_around"]

# doom verb -> the justice engine's doom key
_DOOM_VERBS = {"doom_bot": "bot", "doom_wite": "wite", "doom_gaol": "gaol",
               "doom_wergild": "wergild", "doom_hang": "hang",
               "doom_stocks": "stocks", "doom_flog": "flog",
               "doom_brand": "brand", "doom_banish": "banish",
               "send_to_shire": "bind_over", "pardon": "pardon",
               "acquit": "acquit"}

# WORDS ARM — ALL OF THEM, IN A PARLEY (The Stage M5; widened by the action
# surfaces epic, 2026-10-04). A drama verb never fires on click — it ARMS the
# player's next line: the intent chip rides ChatRequest.intent, the
# mechanics resolve here exactly as a click would, and the performer answers
# the player's ACTUAL words with the decided outcome. The old split ("body
# fires": spread the word, the gaol order, the summons answers resolved on
# the click) is gone — the Matters tab arms every verb, and only WHEN the
# resolver runs moved (at Send, inside main._armed_intent_turn). The
# resolver is unchanged, and /api/drama/act still resolves any verb on the
# spot for a caller outside the parley's Send.
ARMED_VERBS = set(VERB_LABELS)

# The player answers his liege's call to the soul who brought it or keeps
# his war: the marshal, the steward, or (later) the herald himself.
_SUMMONS_ANSWER_VERBS = ("answer_call", "beg_off", "refuse")
_SUMMONS_ROLES = ("marshal", "steward", "herald", "guard_sergeant")


def _war_talk_live(conn):
    """Is there a war the hearth would know of? Reuses the dialogue
    context gate (matured raging wars only); silent on pre-war worlds."""
    try:
        from db import war_engine
        return bool(war_engine.context_block(conn, brief=True))
    except Exception:
        return False


def _summons_answerable(conn, npc_id):
    """A live, unanswered summons AND this NPC is fit to take the answer."""
    try:
        from db import war_engine
        from db.household_generator import role_key_of
        s = war_engine.summons_state(conn, known_only=True)
        if not s or s.get("answer"):
            return False
        if s.get("days_left", 0) <= 0:
            return False
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                   {"id": npc_id})
        return bool(row) and role_key_of(row[0] or []) in _SUMMONS_ROLES
    except Exception:
        return False


MAX_CHIPS = 4  # and at most ONE chip per verb — the juiciest rumor wins

# STATECRAFT AT THE TALK DISTANCE (Realm Statecraft wave 3, 3.4). Face to
# face with one who can bind his house - the ruler himself, his resident
# envoy at the lord's court, or the chancellor of a visiting embassy - the
# Matters drawer gains a Statecraft group. These are NOT armed words and NOT
# in VERB_LABELS (ARMED_VERBS is built from it): each chip opens the Rulers
# window's form for that house with via 'present' (sealed at once, the verdict
# read into the talk as narration), or answers that house's instrument
# awaiting the lord. No spoken line is written here - the NPC's own words
# stay the model's. They ride AFTER the drama chips, outside MAX_CHIPS, so
# the summons and the moot are never crowded out.
STATECRAFT_VERBS = ("sc_match", "sc_alliance", "sc_answer")
_SC_KINDS = ("match_offer", "alliance_offer", "call_to_arms",
             "ransom_demand", "price_demand", "war_warning", "war_warning_reply",
             "rising_demand", "kings_peace", "kings_peace_reply")
# A call to arms, like the summons, may be answered to the soul who keeps the
# lord's war at home as well as to the caller's own man.
_SC_CALL_ROLES = _SUMMONS_ROLES


def binder_house(conn, player_id, npc_id):
    """(ruler_cid, realm_top, how) when `npc_id` can bind a house other than
    the lord's own, else (None, None, None). `how`: 'ruler' (he rules it),
    'envoy' (its resident envoy, at the lord's court), 'embassy' (its
    chancellor, here on an embassy)."""
    try:
        from db import alliances, diplomacy
    except Exception:
        return None, None, None
    if not npc_id or npc_id == player_id:
        return None, None, None
    mine = alliances.top_of(conn, player_id) if player_id else ""
    mine = alliances.realm_key(conn, mine) if mine else ""
    top = alliances.top_of(conn, npc_id)
    if top:
        key = alliances.realm_key(conn, top)
        if key and key != mine:
            return npc_id, key, "ruler"
    today = diplomacy._today(conn)
    st = diplomacy.load_state(conn)
    for eid in sorted((st.get("envoys") or {})):
        e = st["envoys"][eid]
        if (e.get("cid") == npc_id and e.get("to_cid") == player_id
                and e.get("state") == "posted"
                and today >= int(e.get("arrive_day") or 0)
                and e.get("by") and e.get("by") != player_id):
            key = alliances.realm_key(conn, e.get("by_top") or
                                      alliances.top_of(conn, e["by"]))
            if key and key != mine:
                return e["by"], key, "envoy"
    try:
        from db import finance_engine as fe
        ms = (fe._load_state(conn) or {}).get("missions") or []
    except Exception:
        ms = []
    for m in ms:
        if (m.get("kind") == "embassy" and m.get("officer_cid") == npc_id
                and m.get("target_cid") == player_id and m.get("state") == "running"
                and int(m.get("arrive_day") or 0) <= today
                and m.get("owner_pid") and m.get("owner_pid") != player_id):
            key = alliances.realm_key(conn, alliances.top_of(conn, m["owner_pid"]))
            if key and key != mine:
                return m["owner_pid"], key, "embassy"
    return None, None, None


def statecraft_chips(conn, player_id, npc_id):
    """The Statecraft group for this talk: Propose a match / Offer alliance
    when the soul can bind his house, and the answers awaiting the lord from
    that house (a match or an alliance offered), or a call to arms answered
    to the marshal or steward as the summons is. Each chip: {verb, label,
    event_id '', group 'statecraft', armed False, form, house, inst_id?,
    choice?, line?}."""
    out = []
    try:
        from db import alliances, diplomacy
    except Exception:
        return out
    ruler, key, how = binder_house(conn, player_id, npc_id)

    def chip(verb, label, form, **extra):
        d = {"verb": verb, "label": label, "event_id": "", "warn": None,
             "armed": False, "group": "statecraft", "form": form,
             "house": key or "", "how": how or ""}
        d.update(extra)
        out.append(d)

    if ruler and key:
        chip("sc_match", "Propose a match", "match")
        mine = alliances.top_of(conn, player_id)
        if mine and not alliances.allied(conn, alliances.realm_key(conn, mine), key):
            chip("sc_alliance", "Offer alliance", "alliance")
    pend = (diplomacy.pending_for(conn, player_id, known_only=True)
            if player_id else [])
    st = diplomacy.load_state(conn) if pend else {"instruments": {}}
    role = None
    for p in pend:
        if p.get("kind") not in _SC_KINDS:
            continue
        inst = st["instruments"].get(p["inst_id"]) or {}
        frm = inst.get("from_cid")
        fit = bool((ruler and frm == ruler) or (frm and frm == npc_id))
        if not fit and p["kind"] == "call_to_arms":
            if role is None:
                try:
                    from db.household_generator import role_key_of
                    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                               {"id": npc_id})
                    role = role_key_of(row[0] or []) if row else ""
                except Exception:
                    role = ""
            fit = role in _SC_CALL_ROLES
        if not fit:
            continue
        for a in p.get("answers") or []:
            chip("sc_answer", a["label"], "answer", inst_id=p["inst_id"],
                 choice=a["id"], kind=p["kind"], line=p.get("line") or "")
    return out


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _traits_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.visible_traits, c.hidden_traits",
               {"id": cid})
    return set((row[0] or []) + (row[1] or [])) if row else set()


def _short(ev, limit=42):
    txt = de.render_text(ev, "rumor")
    return txt if len(txt) <= limit else txt[: limit - 1] + "…"


def _load_event(conn, ev_id):
    row = _one(conn,
               "MATCH (e:EventNode {id: $id}) RETURN e.id, e.template_key, "
               "e.subject_id, e.target_id, e.state, e.juiciness, e.abs_minute, "
               "e.duration_min, e.rumor_t0, e.is_public, e.room_id, e.room_name, "
               "e.detail, e.created_date, e.type", {"id": ev_id})
    if not row:
        return de._load_thread_or_plot_ev(conn, ev_id)
    ev = de._row_to_ev(row)
    frow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id", {"id": ev_id})
    ev["fort_id"] = frow[0] if frow else ""
    return ev


def _player_proof(conn, player_id, ev):
    """Proven enough to act as lord: you saw it, you hold the evidence, or
    the whole hall already calls it scandal."""
    if ev["state"] == "scandal":
        return True
    pin = de.event_seen(conn, player_id, ev["id"], detail=True)
    if pin and pin.get("source") in ("eyewitness", "evidence"):
        return True
    item = (ev["detail_obj"].get("evidence") or {}).get("item")
    if item and _one(conn,
                     "MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->(i:ItemNode {id: $i}) RETURN r LIMIT 1",
                     {"c": player_id, "i": item}):
        return True
    return False


def _npc_is_household(conn, npc_id, fort_id):
    from db.household_generator import role_key_of
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": npc_id})
    if not row or not role_key_of(row[0] or []):
        return False
    inside = _one(conn,
                  "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
                  "<-[:LOCATED_IN]-(c:Character {id: $c}) "
                  "WHERE b.type = 'Structure' RETURN c.id",
                  {"f": fort_id, "c": npc_id})
    return bool(inside)


def available_verbs(conn, player_id, npc_id, fort_id):
    """The chips for THIS conversation, right now. Gates flip mid-parley —
    callers recompute per turn."""
    if not (player_id and npc_id and fort_id) or player_id == npc_id:
        return []
    now_min = de.now_abs(conn)
    my_rumors = de.player_rumors(conn, player_id, now_min)
    # Lord-of-the-house: the highest seat, OR any titled resident under this
    # roof (the player's castle can double as the King's seat — both wield
    # household justice here).
    am_lord = _lordship(conn, player_id, fort_id)
    _ev_cache = {}

    def _ev_of(r):
        if r["event_id"] not in _ev_cache:
            _ev_cache[r["event_id"]] = _load_event(conn, r["event_id"])
        return _ev_cache[r["event_id"]]

    out = []

    def add(verb, ev, label=None, warn=None):
        if len(out) >= MAX_CHIPS:
            return
        if any(o["verb"] == verb and o["event_id"] == (ev["event_id"] if ev else "")
               for o in out):
            return
        out.append({
            "verb": verb,
            "label": label or VERB_LABELS[verb],
            "event_id": ev["event_id"] if ev else "",
            "warn": warn,
            "armed": verb in ARMED_VERBS,
        })

    fresh = [r for r in my_rumors if r["state"] != "stale" and _ev_of(r)]
    fresh.sort(key=lambda r: -_ev_of(r)["juiciness"])

    ctx = {"am_lord": am_lord, "now_min": now_min}
    answerable = _summons_answerable(conn, npc_id)
    hall_case = _hall_case(conn, npc_id, fort_id, am_lord, player_id)
    for verb in _ORDER:
        if len(out) >= MAX_CHIPS:
            break
        if verb in _SUMMONS_ANSWER_VERBS:
            # The liege's call, answered to the soul who carries it (war M5).
            if answerable:
                add(verb, None)
            continue
        if verb in _DOOM_VERBS:
            # The hall moot (justice M1): the accused stands before the
            # lord — the CASE is the anchor and the proof, no rumor needed.
            if hall_case and verb in _case_dooms(hall_case, conn):
                add(verb, {"event_id": hall_case["id"]},
                    label=f"{VERB_LABELS[verb]} — the "
                          f"{_case_word(hall_case)}")
            continue
        if verb == "pardon_condemned":
            # C9 / OI-1070: rope, staged stocks/pillory, or staged flogging the player may pardon
            # (own judgement anywhere, or county-lord prerogative in directly held counties).
            info = _pardon_case_info(conn, player_id, npc_id, now_min=now_min)
            if info:
                add(verb, {"event_id": info["case"]["id"]},
                    label=_PARDON_LABELS.get(info["prop_kind"], VERB_LABELS[verb]))
            continue
        if verb == "ask_oath":
            # The shire court (justice M3, C5a): the accused player gathers
            # oath-helpers face to face before the court sits.
            my_case = _my_bound_case(conn, player_id)
            if my_case and npc_id not in (my_case.get("accuser_id"),
                                          my_case.get("victim_id")):
                detail = my_case.get("detail_obj") or {}
                if npc_id not in (detail.get("oaths_sworn") or []) \
                        and npc_id not in (detail.get("oaths_refused") or []):
                    add(verb, {"event_id": my_case["id"]})
            continue
        if verb in ("appoint_justice", "dismiss_justice"):
            if _justice_chip_ok(conn, verb, player_id, npc_id, fort_id):
                add(verb, None)
            continue
        if verb in ("pay_wergild", "deny_wergild"):
            # The blood-price (justice M4): the demanding kin stands before
            # you — pay, or refuse and let the shire (or the feud) answer.
            my_case = _my_bound_case(conn, player_id)
            if (my_case and my_case["crime"] == "murder"
                    and (my_case.get("detail_obj") or {}).get("kin")
                    == npc_id
                    and not (my_case.get("detail_obj") or {})
                    .get("wergild_denied")):
                add(verb, {"event_id": my_case["id"]})
            continue
        if verb == "war_news":
            # Wartime only (war epic M2b): everyone hears the hearth-talk,
            # so the chip needs no rumor and no particular role.
            if _war_talk_live(conn):
                add(verb, None)
            continue
        if verb == "ask_around":
            if not out:
                from db.household_generator import role_key_of
                row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                           {"id": npc_id})
                if row and role_key_of(row[0] or []):
                    add(verb, None)
            continue
        # One chip per verb: the juiciest qualifying rumor claims it.
        for r in fresh:
            ev = _ev_of(r)
            if _verb_allowed(conn, verb, player_id, npc_id, ev, fort_id, ctx):
                label = (f"Confront: {_short(ev, 30)}" if verb == "confront"
                         else f"Reveal: {_short(ev, 30)}" if verb == "reveal"
                         else None)
                warn = "others may be within earshot" if verb == "blackmail" else None
                add(verb, r, label=label, warn=warn)
                break
    # The Statecraft group (wave 3, 3.4): its own run, after the cap.
    try:
        out.extend(statecraft_chips(conn, player_id, npc_id))
    except Exception as exc:
        print(f"[drama] statecraft chips skipped: {exc}")
    return out


_NOTICE_TYPES = frozenset(("council_sitting", "moot_sitting", "shire_sitting",
                           "word", "life_event"))


def _verb_allowed(conn, verb, player_id, npc_id, ev, fort_id, ctx):
    """The ONE gate predicate — chips suggest with it, /api/drama/act
    validates the actual requested event with it."""
    if not ev:
        return False
    # A schedule notice or a piece of news is not a deed or a rumour: the
    # council_sitting event carries the chair as subject_id, and the parley
    # offered "Confront: The council gathers in the Co..." on him (crime-flow
    # A2 item 3). No verb acts on a notice.
    if (str(ev.get("type") or "") in _NOTICE_TYPES
            or str(ev.get("template_key") or "") in _NOTICE_TYPES):
        return False
    now_min = ctx["now_min"]
    am_lord = ctx["am_lord"]
    about_npc = npc_id in (ev["subject_id"], ev["target_id"])
    about_you = player_id in (ev["subject_id"], ev["target_id"])
    flags = ev["detail_obj"].get("flags", {})

    if flags.get("valet") or flags.get("valet_routine"):
        # The morning routine (valet epic) is duty, not matter for the law:
        # nobody confronts, gaols, or blackmails their own page over
        # washing water — and it happens EVERY day.
        return False

    if verb == "confront":
        return about_npc and not flags.get("confessed")
    if verb in ("dismiss", "gaol"):
        return (about_npc and am_lord and npc_id == ev["subject_id"]
                and _npc_is_household(conn, npc_id, fort_id)
                and _player_proof(conn, player_id, ev)
                and not flags.get(f"{verb}_done"))
    if verb == "blackmail":
        # Epic C7: rumour blackmail on an EventNode is retired; blackmail lives on known
        # secret deeds (KNOWS_DEED -> db/blackmail.py, the parley chips and letters).
        return False
    if verb == "reveal":
        if about_npc:
            return False
        for party in (ev["subject_id"], ev["target_id"]):
            if not party:
                continue
            sp = de._spouse_of(conn, party)
            if sp and sp["cid"] == npc_id and not de.knows(conn, npc_id, ev, now_min):
                return True
        return False
    if verb == "quash":
        return (about_you and de.knows(conn, npc_id, ev, now_min)
                and not flags.get("quashed"))
    if verb == "spread":
        return (not about_you and ev["juiciness"] >= 4
                and not de.knows(conn, npc_id, ev, now_min))
    return False


def _justice_chip_ok(conn, verb, player_id, npc_id, fort_id):
    """The gate for 'Appoint as justice' / 'Dismiss the justice' (the lord's
    moot, C5a): the player is the RULER of the county whose moot sits at this
    keep, and the soul before him is, for the appointment, an adult officer
    or noble of his court (council_session.attendees - the same bar a council
    seat is held to) who is not already the justice; for the dismissal, the
    justice himself."""
    try:
        from db import moot_session as ms
        seat = ms.seat_of(conn, fort_id)
        if not seat or not seat["is_player"] or seat["ruler_id"] != player_id:
            return False
        current = ms.justice_of_ruler(conn, player_id)
        if verb == "dismiss_justice":
            return bool(current) and current == npc_id
        if current == npc_id:
            return False
        from db import council_session as cs
        seated, _excused = cs.attendees(conn, fort_id, player_id)
        return any(m.get("cid") == npc_id for m in seated)
    except Exception:
        return False


def _resolve_justice(conn, player, npc, verb, fort_id):
    """Appoint or dismiss the justice. The directive is the performer's;
    the words are the model's (no canned speech - the moot's rule)."""
    from db import moot_session as ms
    npc_id = npc["id"]
    if not _justice_chip_ok(conn, verb, player["id"], npc_id, fort_id):
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The moment has passed - deflect gracefully; "
                          "whatever was meant, it no longer stands."),
            "canned_action": f"*{npc['name']} waits.*",
            "canned_speech": "",
        }
    if verb == "appoint_justice":
        res = ms.appoint_justice(conn, player["id"], npc_id)
        if not res.get("ok"):
            return {"ok": False, "whisper": False, "applied": "nothing",
                    "directive": ("The appointment cannot stand: "
                                  f"{res.get('reason', 'it is too late')} - "
                                  "deflect gracefully."),
                    "canned_action": f"*{npc['name']} waits.*",
                    "canned_speech": ""}
        return {"ok": True, "whisper": False, "applied": "justice_appointed",
                "directive": ("The lord names you his JUSTICE: from now you "
                              "sit in judgement at his weekly moot in his "
                              "stead, and the doom is yours to speak. React "
                              "per your nature - pride, dread, or ambition."),
                "canned_action": f"*{npc['name']} bows low.*",
                "canned_speech": ""}
    res = ms.dismiss_justice(conn, player["id"])
    return {"ok": bool(res.get("ok")), "whisper": False,
            "applied": "justice_dismissed",
            "directive": ("The lord takes the justice's chair from you: he "
                          "will judge at his own moot again. React per your "
                          "nature - relief, stung pride, or cold acceptance."),
            "canned_action": f"*{npc['name']} straightens.*",
            "canned_speech": ""}


def _pardon_form(npc):
    """(directive, narration, speech) of a pardon - the matter's, and the
    condemned's (C9): the same words either way."""
    return (
        "The lord PARDONS the matter, before the hall. React per your "
        "nature — gratitude, disbelief, or wet eyes; you will not "
        "forget this.",
        f"*{npc['name']} sways, then steadies.*",
        "My lord… I will not forget this. By all I hold dear, "
        "I will not.")


_PARDON_LABELS = {
    "stocks": "Pardon — release from the stocks",
    "pillory": "Pardon — release from the pillory",
    "flog": "Pardon — remit the lash",
    "hang": "Pardon the condemned",
}


def _resolve_pardon_condemned(conn, player, npc, now_min, case_id=None):
    """Pardon a waiting rope or staged stocks/pillory/flogging (C9 / OI-1070)."""
    from db import justice_engine
    info = _pardon_case_info(conn, player["id"], npc["id"],
                             now_min=now_min, case_id=case_id)
    case = info["case"] if info else None
    res = justice_engine.apply_doom(conn, case, "pardon", by="lord",
                                    at_abs=now_min) if case else {"ok": False}
    if not res.get("ok"):
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The moment has passed — deflect gracefully; "
                          "the matter no longer stands."),
            "canned_action": f"*{npc['name']} waits.*",
            "canned_speech": "",
        }
    directive, action, speech = _pardon_form(npc)
    pkind = (info or {}).get("prop_kind") or "hang"
    mem = {
        "stocks": f"I pardoned {npc['name']} and released them from the stocks.",
        "pillory": f"I pardoned {npc['name']} and released them from the pillory.",
        "flog": f"I pardoned {npc['name']} and remitted the lash.",
    }.get(pkind, f"I pardoned {npc['name']} before the dawn, and the rope was not carried out.")
    try:
        import player_api
        player_api._write_player_memory(
            player["id"], mem, about_id=npc["id"],
            dedup_key=f"{case['id']}_pardon_condemned")
    except Exception:
        pass
    return {"ok": True, "whisper": False, "applied": "doom_pardon",
            "directive": directive, "canned_action": action,
            "canned_speech": speech}


def _my_bound_case(conn, player_id):
    try:
        from db import justice_engine
        return justice_engine.player_bound_case(conn, player_id)
    except Exception:
        return None


MARKET_CRIMES = ("forestalling", "false_measure", "smuggling")


def _hall_case(conn, npc_id, fort_id, am_lord, player_id=None):
    """The open case against this soul awaiting the lord's word, if the
    player JUDGES this fort's court (justice M1; the ONE judge test since
    2026-10-11 - moot_session.judge_of, the appointed justice else the
    ruler - the same test _resolve_doom asks, so the chips never offer a
    doom the act then refuses)."""
    if not am_lord:
        return None
    try:
        from db import justice_engine
        from db import moot_session
        if not player_id or moot_session.judge_of(conn, fort_id) != player_id:
            return None
        case = justice_engine.open_hall_case(conn, npc_id, fort_id)
        if case:
            return case
        cid = justice_engine.county_of(conn, fort_id)
        if cid:
            for c in justice_engine.open_cases(conn, county_id=cid):
                if (c["accused_id"] == npc_id and c["court"] == "hall"
                        and c["crime"] in MARKET_CRIMES
                        and c["state"] in justice_engine.DOCKET_STATES
                        and justice_engine.lord_told(conn, player_id, c)):
                    return c
        return None
    except Exception:
        return None


def _case_dooms(case, conn=None):
    try:
        from db import justice_engine
        return justice_engine.dooms_for(case, conn)
    except Exception:
        return []


def _pardon_case_info(conn, player_id, npc_id, now_min=None, case_id=None):
    try:
        from db import punishments
        return punishments.pardonable_for(conn, player_id, npc_id,
                                          now_min=now_min, case_id=case_id)
    except Exception:
        return None


def _condemned_case(conn, player_id, npc_id, now_min=None):
    """The condemned or staged-punishment case the player may still pardon."""
    info = _pardon_case_info(conn, player_id, npc_id, now_min=now_min)
    return info["case"] if info else None


def _case_word(case):
    try:
        from db import justice_model as jm
        return jm.case_word(case["crime"])
    except Exception:
        return "matter"


def _lordship(conn, player_id, fort_id):
    lord = de._fort_lord(conn, fort_id)
    if lord and lord["cid"] == player_id:
        return True
    titled = _one(conn,
                  "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) RETURN t.id LIMIT 1",
                  {"id": player_id})
    if not titled:
        return False
    bed = _one(conn,
               "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) RETURN r.id",
               {"id": player_id})
    if not bed:
        return False
    return bool(_one(
        conn,
        "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(b:LocationNode)"
        "-[:CONTAINS]->(r:LocationNode {id: $r}) RETURN r.id",
        {"f": fort_id, "r": bed[0]}))


def _append_curve_anchor(conn, ev, now_min, slope_mult):
    s_now = de.spread(ev, now_min)
    curve = ev["detail_obj"].setdefault("curve", [])
    curve.append({"t": int(now_min), "s": round(s_now, 4), "slope_mult": slope_mult})
    de._save_detail(conn, ev)
    de.bump_pin_epoch()


def resolve_verb(conn, player, npc, verb, event_id, fort_id, room_npc_ids=None):
    """Mechanics first. Returns a dict the endpoint turns into a ChatTurn:
    {ok, directive, canned_speech, canned_action, whisper, applied}."""
    now_min = de.now_abs(conn)
    npc_id = npc["id"]

    # The Statecraft group (wave 3, 3.4) is never a spoken verb: its chips open
    # the Rulers window's forms or post an answer to /api/statecraft/act. A
    # stale POST of one here changes nothing and voices nothing.
    if verb in STATECRAFT_VERBS:
        return {"ok": False, "directive": "", "canned_speech": "",
                "canned_action": "", "whisper": False,
                "applied": "statecraft_elsewhere"}

    # The hall moot (justice M1): dooms ride the CASE, not a rumor — the
    # case's own state is the gate, re-validated here at act time.
    if verb in _DOOM_VERBS:
        return _resolve_doom(conn, player, npc, verb, event_id, fort_id,
                             now_min)

    # C9 / OI-1070: waiting rope or staged stocks/pillory/flogging pardon.
    if verb == "pardon_condemned":
        return _resolve_pardon_condemned(conn, player, npc, now_min, case_id=event_id)

    # The lord's moot (C5a): name or unname the justice.
    if verb in ("appoint_justice", "dismiss_justice"):
        return _resolve_justice(conn, player, npc, verb, fort_id)

    # The shire court (justice M3, C5a): the accused player asks this soul to
    # swear with him. The keyed answer is the court's own — recorded now.
    if verb == "ask_oath":
        return _resolve_ask_oath(conn, player, npc, event_id)

    # The blood-price (justice M4): pay the kin or send them to the shire.
    if verb in ("pay_wergild", "deny_wergild"):
        return _resolve_wergild(conn, player, npc, verb, event_id, now_min)

    # Re-validate the REQUESTED event against the shared gate predicate —
    # chips are suggestions; the act is judged on its own facts.
    live = None
    if verb == "ask_around":
        live = True
    elif verb == "war_news":
        live = _war_talk_live(conn)
    elif verb in _SUMMONS_ANSWER_VERBS:
        live = _summons_answerable(conn, npc_id)
    elif event_id:
        ev_check = _load_event(conn, event_id)
        player_knows = de.event_seen(conn, player["id"], event_id)
        if ev_check and player_knows:
            ctx = {"am_lord": _lordship(conn, player["id"], fort_id),
                   "now_min": now_min}
            live = _verb_allowed(conn, verb, player["id"], npc_id, ev_check,
                                 fort_id, ctx)
    if not live:
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The moment has passed — deflect gracefully; "
                          "whatever they meant to press, it no longer lands."),
            "canned_action": f"*{npc['name']} spreads their hands.*",
            "canned_speech": "My lord, I know nothing of what you mean — the moment has passed.",
        }

    ev = _load_event(conn, event_id) if event_id else None
    traits = _traits_of(conn, npc_id)
    pools = None

    if verb in _SUMMONS_ANSWER_VERBS:
        # The answer is the player's to give — the ledger honors it exactly
        # (war epic M5); the marshal merely acknowledges what was decided.
        from db import war_engine
        res = war_engine.player_answer(conn, verb)
        if not res.get("ok"):
            return {
                "ok": False, "whisper": False, "applied": "nothing",
                "directive": (f"Explain, in your station, why the answer "
                              f"cannot stand: {res.get('reason', 'it is too late')}."),
                "canned_action": f"*{npc['name']} inclines their head.*",
                "canned_speech": f"My lord — {res.get('reason', 'the moment has passed')}.",
            }
        said = " ".join(res.get("lines", [])) or "It is decided."
        directive = {
            "answer_call": ("Take the lord's word to answer the liege's "
                            "call as an order to muster: grave, dutiful, "
                            "already counting the men."),
            "beg_off": ("Take the lord's choice to pay the scutage rather "
                        "than send men: relieved, or quietly judging, per "
                        "your character — the coin spares the ploughs."),
            "refuse": ("Take the lord's refusal of the liege's summons as "
                       "what it is — dangerous. React with worry, warning, "
                       "or grim loyalty, per your character."),
        }[verb]
        return {
            "ok": True, "whisper": False, "applied": f"summons_{verb}",
            "directive": f"{directive} What was decided: {said}",
            "canned_action": f"*{npc['name']} straightens.*",
            "canned_speech": said,
        }

    if verb == "war_news":
        # No dice: the war is what it is. The LLM performs what common talk
        # holds; the fact line comes straight off the ledger (M2b texture).
        try:
            from db import war_engine
            block = war_engine.context_block(conn) or ""
        except Exception:
            block = ""
        facts = [ln.strip("* ").strip() for ln in block.splitlines()[1:]
                 if ln.strip()]
        fact = (facts[0] if facts
                else "No war worth the name, whatever the hearth says.")
        more = f" And besides: {facts[1]}" if len(facts) > 1 else ""
        return {
            "ok": True, "whisper": False, "applied": "war_news",
            "directive": (f"Share what common talk holds of the war, in your "
                          f"own words and station: {fact}{more} Speak only "
                          f"what such a person would plausibly have heard; "
                          f"add one small human detail (prices, a cousin "
                          f"levied, fewer men at the plough)."),
            "canned_action": f"*{npc['name']} glances toward the fire.*",
            "canned_speech": fact,
        }

    if verb == "confront":
        p = 0.35
        if ev and _player_proof(conn, player["id"], ev):
            p += 0.35
        p += 0.20 if "Honest" in traits else 0.0
        p += 0.15 if "Craven" in traits else 0.0
        p -= 0.20 if "Deceitful" in traits else 0.0
        p -= 0.10 if "Arrogant" in traits else 0.0
        admits = de.h01(f"{event_id}|{npc_id}|confront") < max(0.05, min(0.95, p))
        if ev:
            ev["detail_obj"].setdefault("flags", {})["confessed"] = bool(admits)
            de._save_detail(conn, ev)
            de.mark_event_seen(conn, npc_id, ev["id"], now_min, source=player["id"])
        if admits:
            return {"ok": True, "whisper": False, "applied": "confession",
                    "directive": ("You are confronted with the truth and you BREAK: "
                                  "admit it, in your own manner — shame, defiance, "
                                  "or tears, per your nature. Do not deny it."),
                    "canned_action": f"*{npc['name']}'s composure cracks.*",
                    "canned_speech": "…Yes. Yes, it is true. I have no defence, it is true."}
        return {"ok": True, "whisper": False, "applied": "denial",
                "directive": ("You are confronted but you DENY everything, coldly "
                              "or desperately per your nature. Admit nothing."),
                "canned_action": f"*{npc['name']} goes very still.*",
                "canned_speech": "Whoever fed you that poison is no friend of yours, my lord."}

    if verb in ("dismiss", "gaol"):
        applied = verb
        if ev:
            ev["detail_obj"].setdefault("flags", {})[f"{verb}_done"] = True
            de._save_detail(conn, ev)
            if ev.get("thread_id"):
                th = de._load_thread_or_plot_ev(conn, ev["thread_id"])
                if th and th["state"] == "active":
                    # The player's justice IS the exposure — suppress the
                    # automatic consequence and apply the chosen one.
                    th["detail_obj"].setdefault("flags", {}).update(
                        exposure_fired=True, exposed_at=int(now_min),
                        exposed_by="player")
                    de._save_detail(conn, th)
                    de._set_state(conn, th, "exposed")
        carrier = de._load_thread_or_plot_ev(conn, ev["thread_id"]) if (ev and ev.get("thread_id")) else ev
        if verb == "gaol" and carrier:
            de.apply_gaol(conn, fort_id, carrier, npc_id, now_min, pools)
            de.apply_dismissal(conn, fort_id, npc_id, now_min,
                               f"verb|{event_id}", move_home=False)
            speech = "The cells, then. As my lord commands."
            action = f"*The color drains from {npc['name']}'s face as the watch is called.*"
            directive = ("You are being sent to the castle gaol, right now, "
                         "before witnesses. React per your nature — beg, go "
                         "silent, or curse — but you cannot stop it.")
        else:
            de.apply_dismissal(conn, fort_id, npc_id, now_min, f"verb|{event_id}",
                               move_home=True)
            speech = "Then I am dismissed. May this house remember who served it."
            action = f"*{npc['name']} unfastens their livery with shaking hands.*"
            directive = ("You are dismissed from the household's service, "
                         "publicly and finally. React per your nature; "
                         "you will leave for the town before nightfall.")
        return {"ok": True, "whisper": False, "applied": applied,
                "directive": directive, "canned_action": action,
                "canned_speech": speech}

    if verb == "blackmail":
        # Epic C7: rumour blackmail on an EventNode is retired - nothing writes
        # EventNode.detail["blackmail"] or flags["blackmailed"] any more.
        return {"ok": False, "whisper": False, "applied": "nothing", "directive": "",
                "canned_action": "", "canned_speech": "",
                "error": "Blackmail now acts on known deeds in parley or by letter."}

    if verb == "reveal":
        if ev:
            de.mark_event_seen(conn, npc_id, ev["id"], now_min, source=player["id"])
            for party in (ev["subject_id"], ev["target_id"]):
                sp = de._spouse_of(conn, party) if party else None
                if sp and sp["cid"] == npc_id:
                    other = ev["target_id"] if party == ev["subject_id"] else ev["subject_id"]
                    if other:
                        de._ensure_flag_edge(conn, npc_id, other, "IS_RIVAL")
                    de._bump_edge(conn, npc_id, party, "OPINION_OF", -35)
                    crow = de._char_row(conn, npc_id)
                    if crow:
                        de._set_char(conn, npc_id, stress=min(100, crow["stress"] + 15))
        return {"ok": True, "whisper": True, "applied": "reveal",
                "directive": ("You have just been told a thing that wounds you to "
                              "the bone. React as YOU would — grief, fury, or "
                              "terrible quiet. The teller watched your face change."),
                "canned_action": f"*Something behind {npc['name']}'s eyes goes out.*",
                "canned_speech": "(whispers) …Say it again. Slowly. And may it go hard with you if it is a lie."}

    if verb == "quash":
        if ev:
            _append_curve_anchor(conn, ev, now_min, 0.45)
            ev["detail_obj"].setdefault("flags", {})["quashed"] = True
            de._save_detail(conn, ev)
        return {"ok": True, "whisper": True, "applied": "quash",
                "directive": ("Your lord asks you to help bury a rumor that "
                              "touches them. Agree, loyally or greedily per your "
                              "nature — you will talk it down where you can."),
                "canned_action": f"*{npc['name']} nods slowly.*",
                "canned_speech": "(whispers) Consider it a dead thing, my lord. Tongues can be… redirected."}

    if verb == "spread":
        if ev:
            _append_curve_anchor(conn, ev, now_min, 1.6)
            de.mark_event_seen(conn, npc_id, ev["id"], now_min, source=player["id"],
                               distorted=de.voices_distorted(player["id"], ev))
        return {"ok": True, "whisper": True, "applied": "spread",
                "directive": ("Your lord has just handed you a delicious rumor to "
                              "pass along. Receive it per your nature — relish, "
                              "duty, or reluctance — you WILL repeat it."),
                "canned_action": f"*{npc['name']} leans in, eyes bright.*",
                "canned_speech": "(whispers) You may rely on me, my lord. A tale like that walks on its own legs."}

    if verb == "ask_around":
        best = None
        for e2 in de._active_events(conn):
            if e2["fort_id"] != fort_id:
                continue
            if npc_id in (e2["subject_id"], e2["target_id"]):
                continue
            if not de.knows(conn, npc_id, e2, now_min):
                continue
            if de.event_seen(conn, player["id"], e2["id"]):
                continue
            if best is None or e2["juiciness"] > best["juiciness"]:
                best = e2
        if not best:
            return {"ok": True, "whisper": False, "applied": "no_news",
                    "directive": ("You are asked for news and have nothing worth "
                                  "telling — say so in your own way."),
                    "canned_action": f"*{npc['name']} shrugs.*",
                    "canned_speech": "Nothing new under this roof, my lord — the pot boils, the watch turns."}
        variant = "distorted" if de._pin_says_distorted(conn, npc_id, best) else "rumor"
        line = de.render_text(best, variant)
        de.mark_event_seen(conn, player["id"], best["id"], now_min, source=npc_id,
                           distorted=(variant == "distorted"))
        try:
            import player_api
            player_api._write_player_memory(player["id"], f"Told to me: {line}",
                                            dedup_key=f"{best['id']}_told")
        except Exception:
            pass
        return {"ok": True, "whisper": True, "applied": "told_news",
                "directive": (f"You are asked for news and you share this, in your "
                              f"own words and register: \"{line}\""),
                "canned_action": f"*{npc['name']} glances over their shoulder first.*",
                "canned_speech": f"(whispers) Since you ask… they say {line}."}

    return {"ok": False, "whisper": False, "applied": "nothing",
            "directive": "Deflect politely.", "canned_action": "",
            "canned_speech": "I could not say, my lord."}


def _resolve_ask_oath(conn, player, npc, case_id):
    """Will you swear with me before the shire? The justice engine rolls
    the court's own keyed die and records the answer on the case."""
    from db import justice_engine
    npc_id = npc["id"]
    case = justice_engine.case_of(conn, case_id) if case_id else None
    if not case or case["accused_id"] != player["id"] \
            or case["state"] != "bound_over":
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The matter is no longer before the court — "
                          "deflect gracefully."),
            "canned_action": f"*{npc['name']} tilts their head.*",
            "canned_speech": "Swear to what, my lord? The matter is done "
                             "with, as I hear it.",
        }
    res = justice_engine.canvass_oath(conn, case, npc_id)
    if not res.get("ok"):
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": (f"You cannot be asked to swear: "
                          f"{res.get('reason', 'it cannot be')} — say so."),
            "canned_action": f"*{npc['name']} steps back.*",
            "canned_speech": f"My lord — {res.get('reason', 'it cannot be')}.",
        }
    tally = f"({res['sworn']} of {res['needed']} oaths stand.)"
    try:
        import player_api
        player_api._write_player_memory(
            player["id"],
            (f"{npc['name']} will swear with me before the shire. {tally}"
             if res["swears"] else
             f"{npc['name']} would not swear with me. {tally}"),
            about_id=npc_id, dedup_key=f"{case['id']}_oath_{npc_id}")
    except Exception:
        pass
    if res["swears"]:
        return {"ok": True, "whisper": True, "applied": "oath_sworn",
                "directive": ("You are asked to stand as oath-helper when "
                              "the shire sits, and you AGREE — solemnly, "
                              "warmly, or grudgingly per your nature. Your "
                              "oath is now pledged; you will swear."),
                "canned_action": f"*{npc['name']} takes your forearm in "
                                 f"the old grip.*",
                "canned_speech": "(whispers) I will swear. Before the reeve and "
                                 "all who stand here, I will swear."}
    return {"ok": True, "whisper": True, "applied": "oath_refused",
            "directive": ("You are asked to swear as oath-helper before "
                          "the shire and you REFUSE — fearfully, coldly, "
                          "or with real regret, per your nature. Nothing "
                          "will move you; your neck is your own."),
            "canned_action": f"*{npc['name']} looks anywhere but at you.*",
            "canned_speech": "(whispers) Do not ask me that. My lord. "
                             "Please — do not ask me that."}


def _resolve_wergild(conn, player, npc, verb, case_id, now_min):
    """The kin's demand, answered face to face. Pay and the matter dies;
    refuse and it stands for the shire — or the feud."""
    from db import justice_engine
    from db import justice_model as jm
    npc_id = npc["id"]
    case = justice_engine.case_of(conn, case_id) if case_id else None
    live = (case and case["crime"] == "murder"
            and case["accused_id"] == player["id"]
            and (case.get("detail_obj") or {}).get("kin") == npc_id
            and case["state"] in ("grievance", "bound_over"))
    if not live:
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The matter is not yours to answer, or is "
                          "already answered — deflect gracefully."),
            "canned_action": f"*{npc['name']} watches you in silence.*",
            "canned_speech": "The blood-price is not spoken of twice, "
                             "my lord.",
        }
    if verb == "pay_wergild":
        res = justice_engine.pay_wergild(conn, case, player["id"],
                                         at_abs=now_min)
        if not res.get("ok"):
            return {"ok": False, "whisper": False, "applied": "nothing",
                    "directive": f"It cannot be paid: {res.get('reason')}.",
                    "canned_action": f"*{npc['name']} waits.*",
                    "canned_speech": f"My lord — {res.get('reason')}."}
        try:
            import player_api
            player_api._write_player_memory(
                player["id"],
                (f"I paid the blood-price to {npc['name']}: "
                 f"{res['paid']}d down"
                 + (f", {res['owed']}d standing as debt" if res["owed"]
                    else "") + ". The matter is dead."),
                about_id=npc_id, dedup_key=f"{case['id']}_wergild")
        except Exception:
            pass
        return {"ok": True, "whisper": False, "applied": "wergild_paid",
                "directive": ("The one who killed your kin PAYS the "
                              "blood-price into your hands, before "
                              "witnesses. Take it per your nature — cold "
                              "formality, grief, or relief that the feud "
                              "dies here. The matter is settled in law."),
                "canned_action": f"*{npc['name']} counts the silver with "
                                 f"a steady hand and wet eyes.*",
                "canned_speech": "It is taken. On my life, the matter "
                                 "is dead between our houses."}
    res = justice_engine.deny_wergild(conn, case, at_abs=now_min)
    feud_line = res.get("feud")
    try:
        import player_api
        player_api._write_player_memory(
            player["id"],
            f"I refused {npc['name']} the blood-price. The shire will "
            f"hear it" + (" — and their eyes promised worse." if feud_line
                          else "."),
            about_id=npc_id, dedup_key=f"{case['id']}_denied")
    except Exception:
        pass
    return {"ok": True, "whisper": False, "applied": "wergild_denied",
            "directive": ("You demanded the blood-price for your kin and "
                          "are REFUSED to your face. React per your nature "
                          "— cold fury, grief, or a quiet promise; the "
                          "shire will hear it now"
                          + (", and your house may not wait for the "
                             "shire." if feud_line else ".")),
            "canned_action": f"*Something old and hard settles behind "
                             f"{npc['name']}'s eyes.*",
            "canned_speech": "Then the shire will speak where you would "
                             "not. And my house remembers, my lord."}


def _resolve_doom(conn, player, npc, verb, case_id, fort_id, now_min):
    """The lord speaks a doom in his own hall. Mechanics land through the
    justice engine's ONE choke point; the accused PERFORMS the doom."""
    from db import justice_engine, moot_session
    npc_id = npc["id"]
    case = justice_engine.case_of(conn, case_id) if case_id else None
    live = (case and case["accused_id"] == npc_id
            and case["state"] in justice_engine.DOCKET_STATES
            and case["court"] == "hall"
            and _lordship(conn, player["id"], fort_id)
            and moot_session.judge_of(conn, fort_id) == player["id"]
            and verb in _case_dooms(case, conn))
    if not live:
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": ("The matter is no longer before your court — "
                          "deflect gracefully."),
            "canned_action": f"*{npc['name']} bows their head.*",
            "canned_speech": "The matter is settled, my lord — or beyond "
                             "this hall's reach.",
        }
    res = justice_engine.apply_doom(conn, case, _DOOM_VERBS[verb],
                                    by="lord", at_abs=now_min)
    if not res.get("ok"):
        return {
            "ok": False, "whisper": False, "applied": "nothing",
            "directive": (f"The doom cannot be given: "
                          f"{res.get('reason', 'the moment has passed')} — "
                          f"deflect gracefully."),
            "canned_action": f"*{npc['name']} waits.*",
            "canned_speech": f"My lord — {res.get('reason', 'it cannot be')}.",
        }
    if conn is not None:
        try:
            from db import town_court as _tc_rd
            _dkey = _DOOM_VERBS[verb]
            _locs, _room, _ev_id = {}, "", ""
            try:
                import parley_session as _ps_rd
                if _ps_rd.formal_is_court():
                    _ev_id = (_ps_rd.formal_state() or {}).get("ev_id") or ""
                    _room = _ps_rd.formal_room() or ""
            except Exception:
                pass
            try:
                import tick_engine as _te_rd
                _locs = dict(_te_rd._get_locations() or {})
            except Exception:
                _locs = {}
            if not _room:
                _room = str(_locs.get(player["id"]) or "")
            if not _room:
                _rr = conn.execute("MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": player["id"]})
                if _rr.has_next(): _room = str(_rr.get_next()[0] or "")
            if not _locs and _room:
                _lr = conn.execute("MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode {id: $r}) WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"r": _room})
                while _lr.has_next(): _locs[str(_lr.get_next()[0])] = _room
            _pres = [c for c, r in _locs.items() if _room and r == _room]
            _is_thin = (_dkey not in justice_engine.THIN_PROOF_EXEMPT
                        and justice_engine.is_thin_proof(conn, player["id"], case, present_ids=_pres))
            justice_engine.thin_proof_doom(conn, case, _dkey, player["id"], _pres, now_min, any_accuser=True)
            _ev_id = _ev_id or moot_session.event_id(fort_id or case.get("fort_id") or "keep", max(1, int(now_min or 0) // 1440))
            _tc_rd.witness_judgement(conn, _ev_id, case, _dkey, player["id"], now_min, _locs, _room, thin_proof=_is_thin)
        except Exception as _e_rd:
            print(f"[drama_actions] thin-proof doom hook skipped: {_e_rd}")
    import moot_prompts as mp_doom
    word = res.get("word", "matter")
    # A doom given in his own hall is the work of his station, and the
    # purpose bar is exactly that. Only a doom that LANDED counts — the
    # refusal branches above have already returned.
    try:
        from db import needs as _needs_dm
        _needs_dm.fill(conn, player["id"], now_min,
                       why="a doom given in his own hall", purpose=15)
    except Exception as _e_dm:
        print(f"[needs] doom purpose skipped: {_e_dm}")
    try:
        import player_api
        player_api._write_player_memory(
            player["id"],
            f"I gave my doom in the matter of the {word}: "
            f"{VERB_LABELS[verb].lower()}.",
            about_id=npc_id, dedup_key=f"{case['id']}_doom")
    except Exception:
        pass
    forms = {
        "doom_bot": (
            f"The lord dooms you to pay bot to the one you wronged"
            + (f" — and {res['owed']}d of it stands as debt against you"
               if res.get("owed") else "")
            + ". You cannot refuse the lord in his own hall — react per "
              "your nature: shame, relief, or swallowed anger.",
            f"*{npc['name']} counts the pence out slowly.*",
            "Bot to the wronged, then. It is… just, my lord."),
        "doom_wite": (
            "The lord dooms you to pay a wite to the hall for the broken "
            "peace. You cannot refuse — react per your nature.",
            f"*{npc['name']}'s jaw tightens as the sum is named.*",
            "The wite. As my lord dooms."),
        "doom_gaol": (
            f"The lord dooms you to {res.get('days', 3)} nights in the "
            "cells, before witnesses, right now. React per your nature — "
            "beg, go silent, or curse — but you cannot stop it.",
            f"*The color drains from {npc['name']}'s face as the watch "
            f"is called.*",
            "The cells. May my lord be merciful when the nights count."),
        "send_to_shire": (
            "The lord will not doom you under this roof: you are bound "
            "over to stand before the shire. React per your nature — the "
            "shire's dooms are harder to charm.",
            f"*{npc['name']} goes very still.*",
            "The shire, then. Before the reeve and the whole shire."),
        # The moot's own dooms (C5a). Directive and narration only - the
        # soul's words are the model's; no canned speech is added.
        "doom_wergild": (
            "The lord dooms you to pay the blood-price to the kin of the "
            "dead"
            + (f" — and {res['owed']}d of it stands as debt against you"
               if res.get("owed") else "")
            + ". You cannot refuse the lord in his own hall — react per "
              "your nature.",
            f"*{npc['name']} stands very still as the price is named.*",
            ""),
        "doom_hang": (
            "The lord dooms you to the rope, before witnesses, right now. "
            "You cannot stop it — react per your nature.",
            f"*The color leaves {npc['name']}'s face entirely.*",
            ""),
        "acquit": (
            "The lord ACQUITS you of the charge, before the hall: you are "
            "free to go. React per your nature.",
            f"*{npc['name']} lets out a long breath.*",
            ""),
        "pardon": _pardon_form(npc),
        # C9, punishments that mark. The directive is moot_prompts' own
        # (DOOM_DIRECTIVE over DOOM_WORDS) - the same words the moot's chip
        # speaks; the narration is fixed; the soul's words are the model's.
        "doom_stocks": (
            mp_doom.doom_directive("stocks"),
            f"*{npc['name']} is led out to the green and set in the stocks.*",
            ""),
        "doom_flog": (
            mp_doom.doom_directive("flog"),
            f"*{npc['name']} is bared to the waist and the lash is brought.*",
            ""),
        "doom_brand": (
            mp_doom.doom_directive("brand"),
            f"*The iron is brought hot, and {npc['name']} is held fast.*",
            ""),
        "doom_banish": (
            mp_doom.doom_directive("banish"),
            f"*{npc['name']} is told to be gone from the county by nightfall.*",
            ""),
    }
    directive, action, speech = forms[verb]
    return {"ok": True, "whisper": False, "applied": f"doom_{res['doom']}",
            "directive": directive, "canned_action": action,
            "canned_speech": speech}


# ---------------------------------------------------------------------------
# REPAY - a debt or a fine paid face to face (the player's `repay` chip)
# ---------------------------------------------------------------------------
# What the lord OWES, kept as OWES_DEBT edges to the creditor: his LOANS (kind
# 'loan:*', finance_loans - paid from his TREASURY, not his purse) and the
# JUDGMENT debts the courts leave when a purse could not bear a doom at once
# (justice_engine._owe: bot to the wronged, wite to the lord of the hall,
# wergild to the kin, penance to the church - paid from his PURSE). A fine the
# purse covers is taken the day it is doomed and is never owed; only the
# remainder stands as a debt, so that remainder is all there is to repay.

# The word a judgment debt's `kind` goes by in the chip's label.
_FINE_WORDS = {"bot": "Bot owed to the wronged", "wite": "Wite owed to the hall",
               "wergild": "Wergild owed to the kin",
               "penance": "Penance owed to the holy house"}


def owed_by_player(conn, player_id, creditor_cids=None):
    """What the lord owes, by creditor -> {creditor_cid: [{debt_key, kind:
    "loan"|"fine", label, owed_d}]} (pence, ints; the client formats). With
    `creditor_cids`, only those creditors (the souls in the talk). Loans whose
    record is gone from finance_state are skipped, as the Debts view skips
    them (finance_loans.view)."""
    from db import finance_loans as fl
    from db import finance_model as fm
    want = set(creditor_cids) if creditor_cids is not None else None
    state = None
    out = {}
    for b_id, b_name, pence, key, kind, _opened in fl._loan_edges(conn, player_id):
        if want is not None and b_id not in want:
            continue
        pence = int(pence or 0)
        if pence <= 0:
            continue
        kind = str(kind or "")
        if kind.startswith("loan:"):
            if state is None:
                state = fl._defaults(fl._fe()._load_state(conn))
            if not state["loans"].get(key):
                continue
            row = {"debt_key": key, "kind": "loan",
                   "label": f"Loan from {b_name} ({kind[5:]})", "owed_d": pence}
        else:
            row = {"debt_key": key, "kind": "fine",
                   "label": _FINE_WORDS.get(kind, "A fine owed"), "owed_d": pence}
        out.setdefault(b_id, []).append(row)
    return out


def repay_debt(conn, player_id, creditor_cid, debt_key, amount):
    """The `repay` chip: pay `amount` pence of one debt to its creditor, who
    stands before him. Never more than is owed (the sum is cut to the debt);
    a partial payment is a payment. A LOAN is paid from the treasury of the
    title it was struck on (finance_loans.repay - the lord's seal, not his
    pocket); a FINE from his purse (justice_engine.pay_judgment). A creditor
    does not refuse payment: nothing is asked of him. Refused (nothing moves)
    when the debt is not owed to THIS soul, the sum is nothing, or the coin is
    not there. -> {ok, reason, paid, owed_d, cleared, kind, label}."""
    try:
        want = max(0, int(amount))
    except (TypeError, ValueError):
        want = 0
    mine = (owed_by_player(conn, player_id, [creditor_cid])
            .get(creditor_cid) or [])
    row = next((d for d in mine if d["debt_key"] == str(debt_key or "")), None)
    if row is None:
        return {"ok": False, "reason": "you owe them no such thing",
                "paid": 0, "owed_d": 0, "cleared": False,
                "kind": "", "label": ""}
    base = {"kind": row["kind"], "label": row["label"]}
    if want <= 0:
        return {**base, "ok": False, "reason": "no such sum", "paid": 0,
                "owed_d": row["owed_d"], "cleared": False}
    pay = min(want, row["owed_d"])
    if row["kind"] == "loan":
        from db import finance_loans as fl
        state = fl._defaults(fl._fe()._load_state(conn))
        title_id = (state["loans"].get(row["debt_key"]) or {}).get("title_id")
        res = fl.repay(conn, player_id, title_id, row["debt_key"], pay)
    else:
        from db import justice_engine as je
        res = je.pay_judgment(conn, player_id, creditor_cid,
                              row["debt_key"], pay)
    return {**base, "ok": bool(res.get("ok")),
            "reason": res.get("reason") or "",
            "paid": int(res.get("paid") or 0),
            "owed_d": int(res.get("owed_d") or 0),
            "cleared": bool(res.get("cleared"))}
