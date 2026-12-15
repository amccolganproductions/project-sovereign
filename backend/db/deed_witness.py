"""
deed_witness.py - what a soul DOES about a deed it knows (Crimes &
Punishment C3: pressing and grievance).

deeds.witness_choice rolls ONE keyed die (stake, station, fear, fondness,
nature) and answers press | tell | confront | leverage | silent. This module
EXECUTES the answer - mechanically, no model call decides anything:

  press     the witness brings the deed before the court: deeds.press moves
            its case to 'accused' (minted now if the law names the deed a
            crime and it had no case); the moot hears only the pressed. A
            church-forum wrong is pressed to the church court (C4), where
            the county church head dooms it on Sunday (C6, db/church_court).
  tell      carried to those it wounds - the betrayed spouse, the wronged
            party - who learn it 'told' (their hearts move: deeds.react); and,
            where it is a crime in the PLAYER's county and the player is no
            party to it, to the lord through the word door (db/word.py: a
            servant's mouth or a letter, never a toast).
  confront  a BURST-IN (live bubble only): the witness has it out with the
            doer in a tone='confront' background scene - the lines are the
            model's, as every scene's are. A doer in a background talk is
            drawn out of it first; a doer in the PLAYER's parley is left
            alone here (that path belongs to the hearing); with no shared
            room nothing happens.
  leverage  a memory: the witness holds it, and may use it later (blackmail
            is a later chapter) - nothing else yet.
  abet      the witness KEEPS THE DOERS' SECRET (Past as Deeds D5): one
            complicity deed (deeds.abet); the pair warm to them; if the
            affair is ever pressed the abettor answers with them.
  silent    nothing.

THE PLAYER IS NEVER ASKED. A deed the player SAW is his own (a matter with
choices, db/matters). A deed the player did stays his own too (the catch lanes
handle his crimes) - EXCEPT a private act (deeds.ABETTABLE_KINDS: the lover
a servant walks in on): the NPC who saw it may tell the wronged, hold it as
leverage, keep it secret, or say nothing - never press it, never burst in.

The same executor serves two callers: the idle engine's urgent witness lane
(live=<scene context>, the player's own bubble) and the overnight roll
(live=None, the rest of the world). Kuzu laws hold: every STRING column is
written, every LIMIT has an ORDER BY, no correlated EXISTS.
"""
from db import deeds

_PLOT_SECRET_KINDS = ("plot_begun", "conspired", "pledged", "sold_secret")


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


# ---------------------------------------------------------------------------
# Who, and what was done - fixed NARRATION (data, never a spoken line)
# ---------------------------------------------------------------------------

def is_player(conn, cid):
    if not cid:
        return False
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN 'Player' IN c.roles",
               {"c": cid})
    return bool(row and row[0])


def is_alive(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.is_dead, false)", {"c": cid})
    return bool(row) and not bool(row[0])


def doers_of(conn, deed_id, deed=None, inv=None):
    """The deed's doers (actor first, then partners), by role then id. A plot
    deed names only whom it EXPOSES (plots.exposed_doers_of_deed: a pledge
    exposes the supporter, never the ringleader - C3 ring compartmentalisation)."""
    inv = deeds.involved(conn, deed_id) if inv is None else inv
    d = deed if deed is not None else (deeds.get(conn, deed_id) if deed_id else None)
    if d and (d.get("kind") or "") in _PLOT_SECRET_KINDS:
        from db import plots
        return plots.exposed_doers_of_deed(conn, d, inv)
    actors = [c for c, r in inv if r == "actor"]
    others = [c for c, r in inv if r in ("partner", "turner", "plotter")]
    return actors + [c for c in others if c not in actors]


def spouses_of(conn, cid):
    """The living souls wed to `cid`, by id."""
    return [r[0] for r in _rows(
        conn, "MATCH (x:Character {id: $c})-[:MARRIED_TO]-(y:Character) "
              "WHERE NOT coalesce(y.is_dead, false) "
              "RETURN DISTINCT y.id ORDER BY y.id", {"c": cid})]


def wronged_of(conn, deed, doers=None):
    """The living souls a deed WRONGS and who are not its doers: the betrayed
    spouses of an affair's doers (married_other) and the deed's victim. Never
    the player's own deed's player. By id order, deduped."""
    if doers is None:
        doers = doers_of(conn, deed["id"])
    out = []
    if "married_other" in (deed.get("facts") or []):
        for d in doers:
            for sp in spouses_of(conn, d):
                if sp not in doers and sp not in out:
                    out.append(sp)
    victim = deed.get("victim_id") or ""
    if victim and victim not in doers and victim not in out \
            and is_alive(conn, victim):
        out.append(victim)
    return out


def describe(deed, conn=None, doers=None):
    """What was done, as one third-person clause naming the doers by name
    SLOT (word.tok) - fixed narration for the word door's facts and the
    confront scene's 'wrong at issue' (render() fills true names for the
    teller's side). No LLM, no example line: a sentence assembled from the
    deed's own fields."""
    from db import word
    kind = deed.get("kind") or ""
    facts = deed.get("facts") or []
    if doers is None:
        doers = doers_of(conn, deed["id"]) if conn is not None else []
    a = word.tok(doers[0]) if doers else "someone"
    b = word.tok(doers[1]) if len(doers) > 1 else ""
    v = word.tok(deed.get("victim_id")) if deed.get("victim_id") else ""
    tail = []
    if "married_other" in facts:
        tail.append("though one of them is wed to another")
    if "kin" in facts:
        tail.append("and they are close kin")
    if "minor" in facts:
        tail.append("and one of them is a child")
    tail_s = (", " + " ".join(tail)) if tail else ""
    if kind == "intimacy" and b:
        return f"{a} lay with {b}{tail_s}"
    if kind == "tenderness" and b:
        return f"{a} showed {b} a lover's tenderness{tail_s}"
    if kind == "self_pleasure":
        return f"{a} took a private pleasure"
    if kind == "complicity":
        return f"{a} keeps a secret for {b or 'another'}"
    if kind == "theft":
        return f"{a} took what was not theirs" + (f" from {v}" if v else "")
    if kind == "embezzlement":
        return f"{a} took coin that was not theirs to take"
    if kind == "cheating":
        return f"{a} won at dice with loaded dice"
    if kind == "murder" and v:
        return f"{a} killed {v}"
    if kind == "poison" and v:
        return f"{a} poisoned {v}"
    if kind == "bite" and v:
        return f"{a} drank blood from {v}"
    if kind in ("assault",) and v:
        return f"{a} struck {v}"
    if kind == "housebreak":
        return f"{a} picked a lock and broke into a room that was not theirs"
    if kind == "trespass":
        return f"{a} walked unbidden into a private room"
    if kind == "perjury":
        return f"{a} swore falsely before the court"
    if kind == "bribery":
        return f"{a} offered coin to an officer of the law to look away"
    # CASES epic kinds (C5g-C6c): the word door's facts for each (fixed narration, past tense)
    if kind == "slander":
        return f"{a} spread a false tale" + (f" against {v}" if v else "")
    if kind == "false_witness":
        if "lord" in facts:
            return f"{a} lied when questioned and took it back when pressed"
        return f"{a} swore falsely" + (f" against {v}" if v else "") + " and took it back before the court"
    if kind == "suborned":
        if "refused" in facts:
            return f"{a} tried to buy a false oath"
        return f"{a} bought {b}'s word" if b else f"{a} bought a word"
    if kind == "bound_over":
        return f"{a} was bound over to answer a charge"
    if kind == "unjust_arrest":
        return f"{a} had {v or 'someone'} seized without lawful cause"
    if kind == "unlawful_search":
        return (f"{a} searched {v}'s chamber without cause" if v
                else f"{a} searched a chamber without cause")
    if kind == "defied_summons":
        return f"{a} refused the lord's summons"
    if kind == "plot_begun":
        return (f"{a} plotted in secret against {v}" if v
                else f"{a} plotted in secret")
    if kind == "conspired":
        if b:
            return (f"{a} and {b} plotted together against {v}" if v
                    else f"{a} and {b} plotted together")
        return (f"{a} plotted in secret against {v}" if v
                else f"{a} plotted in secret")
    if kind == "pledged":
        return (f"{a} pledged support to a plot against {v}" if v
                else f"{a} pledged support to a plot")
    if kind == "informed":
        return (f"{a} informed on {v}'s plot" if v
                else f"{a} informed on a plot")
    if kind == "sold_secret":
        return (f"{a} sold what they knew of {v}'s house" if v
                else f"{a} sold what they knew of a house")
    if kind == "opened_gate":
        return (f"{a} unbarred {v}'s gate to the besiegers" if v
                else f"{a} unbarred a gate to the besiegers")
    if kind == "informer_service":
        return (f"{a} sold word out of {v}'s hall" if v
                else f"{a} sold word out of his lord's hall")
    if kind == "spy_defected":
        return (f"{a} turned coat against {v}" if v
                else f"{a} turned coat in secret service")
    if kind == "kin_informant":
        return (f"{a} carried word out of {v}'s house" if v
                else f"{a} carried word out of a host's house")
    if kind == "envoy_defected":
        return (f"{a} turned coat from {v}'s embassy" if v
                else f"{a} turned coat from his embassy")
    if kind == "office_handed_off":
        return f"{a} handed an office to another"
    if kind == "extorted":
        return (f"{a} held a secret over {v} to press a demand" if v
                else f"{a} held a secret over another to press a demand")
    return f"{a} did a wrong ({kind or 'deed'})"


def plain(conn, deed, doers=None):
    """describe(), with the true names filled in."""
    from db import word
    return word.render(conn, describe(deed, conn, doers))


# ---------------------------------------------------------------------------
# The queue gate - is this an NPC witness of an NPC deed, in the player's bubble
# ---------------------------------------------------------------------------

def worth_queuing(conn, witness, deed_id):
    """True when `witness` (who has just SEEN deed_id) should be queued for a
    witness turn: an NPC, alive, not a doer, standing in the player's own
    bubble; the deed shameful and done by NPCs only. Cheap by design - it
    runs inside deeds.learn."""
    if not witness or is_player(conn, witness) or not is_alive(conn, witness):
        return False
    deed = deeds.get(conn, deed_id)
    if not deed or deed.get("rumour") or not deeds.is_shameful(deed):
        return False
    if deeds.has_word_cols(conn):
        r = _one(conn,
                 "MATCH (c:Character {id: $c})-[r:KNOWS_DEED]->(d:Deed {id: $d}) "
                 "RETURN coalesce(r.via, ''), coalesce(r.belief, ''), coalesce(r.hushed_by, '')",
                 {"c": witness, "d": deed["id"]})
        if r and (r[2] or deeds.belief_of(r[0], r[1]) in ("heard", "disbelieved")):
            return False
    doers = doers_of(conn, deed_id)
    if not doers or witness in doers:
        return False
    if any(is_player(conn, d) for d in doers) \
            and (deed.get("kind") or "") not in (*deeds.ABETTABLE_KINDS, *_PLOT_SECRET_KINDS):
        return False        # his crimes have their own catch lanes
    from db import word
    pid = word._player(conn)
    if not pid or (pid == deed.get("victim_id")
                   and (deed.get("kind") or "") not in _PLOT_SECRET_KINDS):
        return False
    try:
        from db import post_engine
        here = post_engine.place_of_char(conn, witness)
        there = word.lord_place(conn, pid)
    except Exception:
        return False
    return bool(here) and here == there


# ---------------------------------------------------------------------------
# The county the lord rules - where a reported crime is HIS to hear
# ---------------------------------------------------------------------------

def player_county(conn):
    """The county the player's seat stands in ('' when he has none)."""
    try:
        from db import word
        from db import justice_engine as je
        pid = word._player(conn)
        seat = word.seat_of(conn, pid) if pid else None
        return je.county_of(conn, seat) if seat else ""
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# The five choices
# ---------------------------------------------------------------------------

def _tell(conn, witness, deed, doers, minute, live, *, player_id=None,
          sctx=None):
    """Carry the deed to those it wounds, and to the lord when it is a crime
    in his county. Returns {'told': [cids], 'lord': ev_id|None}."""
    from db import word
    told = []
    recipients = []
    # The BETRAYED are told: only a deed that wrongs a marriage (an affair,
    # deeds.stake_of's 'betrayed') has a spouse to carry it to.
    recipients = [r for r in wronged_of(conn, deed, doers) if r != witness]
    pid = word._player(conn) if player_id is None else player_id
    lord_is_party = False
    for r in recipients:
        if r == pid:
            lord_is_party = True          # the word door tells HIM (below)
            continue
        if deeds.learn(conn, r, deed["id"], "told", minute, queue=False,
                       sctx=sctx):
            told.append(r)
    lord_ev = None
    in_county = bool(deed.get("crime_key")) and bool(deed.get("county_id")) \
        and deed.get("county_id") == player_county(conn)
    is_plot_secret = (deed.get("kind") or "") in _PLOT_SECRET_KINDS
    deed_fort = (deed.get("fort_id") or "").strip()
    victim_id = (deed.get("victim_id") or "").strip()
    player_places = (
        {p for p in (word.seat_of(conn, pid), word.lord_place(conn, pid)) if p}
        if pid and is_plot_secret else set()
    )
    plot_for_lord = bool(
        pid and is_plot_secret and (
            (deed_fort and deed_fort in player_places)
            or (victim_id and victim_id != pid
                and deeds._kin(conn, pid, victim_id))
            or (bool(deed.get("county_id"))
                and deed.get("county_id") == player_county(conn))
        )
    )
    # NPC PARITY: a secret plot found in an NPC lord's own keep is carried to
    # HIM as it would be to the player (he then answers it off-screen:
    # dungeon.npc_ruler_counterplay, below). Never the player, the witness or
    # a doer.
    if is_plot_secret and deed_fort:
        try:
            from db import household_roles
            npc_lord = household_roles.lord_of_keep(conn, deed_fort)
        except Exception as exc:
            print(f"[deeds] keep's lord unread: {exc}")
            npc_lord = None
        if (npc_lord and npc_lord not in (pid, witness)
                and npc_lord not in doers and npc_lord not in told
                and deeds.learn(conn, npc_lord, deed["id"], "told", minute,
                                queue=False, sctx=sctx)):
            told.append(npc_lord)
    if pid and not any(d == pid for d in doers) \
            and (in_county or lord_is_party or plot_for_lord):
        try:
            facts = [f"{word.tok(witness)} has come forward to say that "
                     f"{describe(deed, conn, doers)}."]
            subjects = [witness] + list(doers)
            origin = deed.get("place_id") or deed.get("fort_id") or ""
            # A secret plot's word is URGENT, and a live witness's is HOUSEHOLD
            # (told at his seat, a letter if he is away past AWAY_LETTER_MIN):
            # HERE lapses in six hours and never turns into a letter.
            if live is not None:
                lord_ev = word.send_word(
                    conn, facts=facts, subjects=subjects, origin_id=origin,
                    scope=word.HOUSEHOLD if is_plot_secret else word.HERE,
                    kind="deed_report", bearer=witness,
                    at_minute=int(minute), deed_id=deed["id"],
                    urgent=is_plot_secret)
            else:
                lord_ev = word.send_word(
                    conn, facts=facts, subjects=subjects, origin_id=origin,
                    scope="auto", kind="deed_report", sender=witness,
                    at_minute=int(minute), deed_id=deed["id"],
                    urgent=is_plot_secret)
        except Exception as exc:
            print(f"[deeds] report to the lord skipped: {exc}")
    if is_plot_secret and (deed.get("ref_id") or "").strip():
        from db import dungeon
        for r in told:
            deeds._record_plot_informed(
                conn, deed, witness, r, minute=int(minute), doers=doers,
                teach_recipient=True)
            # An NPC ruler so warned answers off-screen (dungeon, C3 part 3).
            counter = getattr(dungeon, "npc_ruler_counterplay", None)                 if r != pid else None
            if counter:
                try:
                    counter(conn, r, deed["id"], minute=int(minute))
                except Exception as exc:
                    print(f"[deeds] ruler counterplay skipped: {exc}")
    return {"told": told, "lord": lord_ev}


def _leverage(conn, witness, deed, doers, minute, live=None):
    """The witness keeps what they know, and holds real leverage over the doers
    (Epic C7): a memory, plus a hold on each living adult doer
    (blackmail.hold_leverage - in the player's keep, with a model, the witness
    decides on the mind lane whether to press a demand today)."""
    from db import blackmail, memory_gen
    line = (f"I know what I saw: {plain(conn, deed, doers)}. I keep it to "
            f"myself, and I may yet find a use for it.")
    mid = memory_gen.write_moment(conn, witness, line, 6, int(minute),
                                  about_id=doers[0] if doers else None)
    try:
        held = blackmail.hold_leverage(conn, witness, deed["id"], doers,
                                       int(minute), live=live)
    except Exception as exc:
        print(f"[deed_witness] leverage hold skipped: {exc}")
        held = []
    return {"memory": mid, "leverage": held}


def _abet(conn, witness, deed, minute):
    """Keep the doers' secret: deeds.abet mints the complicity deed and the
    pair learn it (their glad reaction, once)."""
    return {"complicity": deeds.abet(conn, witness, deed["id"], minute)}


def _confront(conn, witness, deed, doers, minute, live):
    """A burst-in. Needs the live bubble (`live`); returns
    {'confronted': bool, 'why': str, 'defer': bool}."""
    if live is None:
        return {"confronted": False, "why": "off-screen"}
    from db import npc_scene
    from db import idle_engine as ie
    locations = live.get("locations") or {}
    roster = live.get("roster") or []
    fort_id = live.get("fort_id")
    now_min = int(live.get("now_min") or minute)
    # the doer: the first of the doers still standing and not the player's
    in_parley = set(getattr(ie._main_live(), "active_parley_members", None)
                    or ())
    doer = next((d for d in doers if is_alive(conn, d)
                 and not is_player(conn, d)), None)
    if not doer:
        return {"confronted": False, "why": "no doer"}
    if doer in in_parley or witness in in_parley:
        # The lord is talking to them: that path is the hearing's, not this
        # lane's (listed in the C3 report).
        return {"confronted": False, "why": "in the player's parley"}
    room = locations.get(witness)
    if not room or locations.get(doer) != room:
        return {"confronted": False, "why": "not in one room"}
    sc = npc_scene.live()
    if sc:
        cast = npc_scene.member_cids(sc)
        if witness in cast:
            return {"confronted": False, "why": "already in a talk with them"
                    if doer in cast else "the witness is in another talk",
                    "defer": doer not in cast}
        if doer in cast:
            # Draw the doer out of the talk they are in. A talk of three or
            # more goes on without them ... but the keep holds ONE
            # background scene at a time, so the burst-in ends that talk too.
            left = npc_scene.leave(conn, doer, "a witness bursts in on them")
            if (not left) or npc_scene.live():
                npc_scene.close("a witness bursts in")
        else:
            return {"confronted": False, "why": "the keep converses",
                    "defer": True}
    by_cid = {m["cid"]: m for m in roster}

    def _member(cid):
        m = by_cid.get(cid)
        if m:
            return {"cid": cid, "name": m.get("name") or "someone"}
        row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                   {"c": cid})
        return {"cid": cid, "name": (row[0] if row else None) or "someone"}

    opened = npc_scene.open_scene(
        conn, fort_id, _member(witness), _member(doer), room, now_min,
        reason=plain(conn, deed, doers), tone="confront",
        locations=locations, no_date=True)
    return {"confronted": bool(opened),
            "why": "" if opened else "the scene would not open",
            "defer": False}


def _plot_against_own_house(conn, witness, deed):
    """A secret plot deed whose target is the witness's household lord (or
    that lord's close kin)."""
    if (deed.get("kind") or "") not in _PLOT_SECRET_KINDS:
        return False
    victim = (deed.get("victim_id") or "").strip()
    if not victim:
        return False
    from db import lieges
    lord = lieges.ruler_of_subject(conn, witness)
    return bool(lord) and (lord == victim or deeds._kin(conn, lord, victim))


def resolve(conn, witness, deed_id, minute, *, live=None, choice=None,
            deed=None, doers=None, via=None, player_id=None, sctx=None):
    """Roll (deeds.witness_choice, one keyed die) and EXECUTE what a witness
    does about a deed. `live` is the idle engine's bubble context
    ({fort_id, locations, roster, now_min}) or None for the overnight roll.
    Returns {'choice': ..., ...} plus the choice's own result keys; a
    'defer' key asks the caller to try again shortly (confront could not
    open yet)."""
    ctx_ok = bool(sctx and sctx.get("id") == deed_id)
    if deed is None:
        deed = (sctx.get("deed") if ctx_ok else None) or deeds.get(conn, deed_id)
    out = {"choice": None, "deed_id": deed_id}
    if not deed:
        return out
    if doers is None:
        doers = doers_of(
            conn, deed_id, deed=deed,
            inv=(sctx["inv"] if (ctx_ok and "inv" in sctx) else None))
    if player_id is None:
        of_player = any(is_player(conn, d) for d in doers)
        witness_is_player = is_player(conn, witness)
    else:
        of_player = bool(player_id) and (player_id in doers)
        witness_is_player = bool(player_id) and (witness == player_id)
    if not doers or witness_is_player or witness in doers \
            or (of_player and (deed.get("kind") or "")
                not in (*deeds.ABETTABLE_KINDS, *_PLOT_SECRET_KINDS)):
        out["choice"] = "silent"
        out["why"] = "the player's, or a doer's own"
        return out
    # A private act of the PLAYER'S seen by an NPC: tell, leverage, abet or
    # silence - never a press, never a burst-in on the lord.
    forbid = ("press", "confront") if of_player else ()
    # C3 ruling c3.0 (A): a secret plot against the witness's OWN lord or his
    # kin is TOLD to that lord (the urgent word), never pressed behind his
    # back; against anyone else the witness may still press it at court.
    if not forbid and _plot_against_own_house(conn, witness, deed):
        forbid = ("press",)
    pick = choice or deeds.witness_choice(conn, witness, deed, forbid=forbid,
                                          sctx=sctx)
    if pick in forbid:
        pick = "silent"
    # A face seen and not named can be PRESSED (deeds.press, by_face) - the
    # same die, the same odds - but not told, confronted or held over a
    # head the witness cannot name: those picks fall to silence.
    if pick != "press" and (
            deeds.via_of(conn, witness, deed_id) if via is None else via
    ) == "saw_unknown":
        pick = "silent"
    # A church-forum wrong (adultery, fornication, incest under a strict
    # faith) is pressed to the CHURCH court (justice_engine.court_for sends
    # it there since C4; the county church head sits for it on Sundays, C6).
    # Only a forum that is neither the secular courts' nor the church's - the
    # county faith keeps none - leaves the witness telling.
    if pick == "press" and (deed.get("forum") or "secular") \
            not in ("secular", "church"):
        pick = "tell"
    out["choice"] = pick
    if pick == "press":
        out["case_id"] = deeds.press(conn, witness, deed_id, minute)
    elif pick == "tell":
        out.update(_tell(conn, witness, deed, doers, minute, live,
                         player_id=player_id, sctx=sctx))
    elif pick == "confront":
        out.update(_confront(conn, witness, deed, doers, minute, live))
    elif pick == "leverage":
        out.update(_leverage(conn, witness, deed, doers, minute, live=live))
    elif pick == "abet":
        out.update(_abet(conn, witness, deed, minute))
    return out
