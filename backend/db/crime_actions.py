"""
crime_actions.py — the player's red hand (justice epic M2).

The sneak epic taught the world to SEE; this module gives the player the
wrongs worth seeing: the cutpurse's lift, the picked lock, the planted
token. sneak_state stays perception-only — every verb here rolls its own
keyed dice (15-minute buckets, the challenge module's anti-save-scum
discipline) and hands any witnessing to the machinery that already
exists: catch_sneaker mints the caught event, the doom book mints the
case, the witness-reaction pass decides what the seeing means.

Every function returns an {ok, ...} envelope for the API — failures are
fiction ("the purse is empty"), never HTTP errors.
"""
import json
import zlib

from db import justice_model as jm
from db import sneak_state
from db import door_locks
from db import purse


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, q, p=None):
    r = _rows(conn, q, p)
    return r[0] if r else None


def _bucket(now_min):
    return int(now_min) // 15


def _char(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                     "coalesce(c.gold, 0), c.visible_traits, "
                     "c.hidden_traits", {"id": cid})
    if not row:
        return None
    return {"cid": cid, "name": row[0] or "someone", "gold": int(row[1]),
            "traits": list(row[2] or []) + list(row[3] or [])}


def _fort_of_room(conn, room_id):
    """The Fortification at or above a node (Room, Structure, grounds, or
    estate Hamlet) through the one resolver (db/location_chain, non-strict:
    the grounds ARE the fort's jurisdiction — on-foot P3.6)."""
    from db import location_chain
    return location_chain.fort_of_location(conn, room_id)


def _player_traits(conn, pid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                     "c.visible_traits, c.hidden_traits", {"id": pid})
    t = " ".join(str(x).lower()
                 for x in (list(row[0] or []) + list(row[1] or []))) if row \
        else ""
    return t


# ---------------------------------------------------------------------------
# Assault (Crimes & Punishment C4) — the ONE recording door for a blow
# ---------------------------------------------------------------------------

# A push, push_away and shove are ONE act (canonical verb `shove`; the others
# stay accepted - saved data and model output still say them) and record NO
# deed: a shove in anger is just a shove (user, 2026-10-21). A SLAP is a
# SLIGHT - an insult that stings the slapped and is remembered - not an
# assault. Only a real blow (punch, kick, a wound, a swing) is an assault.
SHOVE_VERBS = ("shove", "push", "push_away")
SLAP_VERBS = ("slap",)
LIGHT_BLOW_VERBS = SHOVE_VERBS + SLAP_VERBS


def record_assault(conn, actor_id, victim_id, room_id, now_min, *,
                   locations=None, facts=(), verb="", witnesses=None):
    """Record an 'assault' deed (deeds.KINDS: violence, crime 'assault') for
    a blow, a wound short of death, or a swing that missed - the ONE door
    every lane uses (parley_turn._settle_violence for the typed line and the
    right-click Draw steel's survivors, the player's mean-verb chips in
    main.py, the NPC strike bracket in parley_turn). NO CASE is minted: the
    deed is on the book and a case comes only when somebody PRESSES it
    (deeds.press).

    Who saw: `witnesses` when the caller knows; else every awake soul who
    could perceive the room (eyeshot.who_sees, `locations` required) - the
    victim always knows. `facts`: 'wound' / 'attempt' / 'lethal' as the site
    knows. A push/shove records NO deed (returns None); a slap records a
    'slight' (the slapped soul in role 'offended', among the witnesses so
    deeds._react_regard makes them grieve), never a crime.

    Never raises; returns the deed id or None."""
    try:
        if not actor_id or not victim_id or actor_id == victim_id:
            return None
        if verb in SHOVE_VERBS:
            return None
        facts = [f for f in (facts or ()) if f]
        seers = witnesses
        if seers is None:
            seers = []
            if room_id and locations:
                from db import eyeshot
                seers = [w["cid"] for w in
                         eyeshot.who_sees(conn, room_id, actor_id, locations,
                                          int(now_min))]
        seers = [c for c in dict.fromkeys(list(seers) + [victim_id])
                 if c and c != actor_id]
        from db import deeds
        try:
            # the lord a GUEST who strikes his host: the host's verdict of the
            # visit reads it (visits.on_guest_slight; a no-op for anyone else)
            from db import visits as _visits_gs
            _visits_gs.on_guest_slight(conn, actor_id, victim_id,
                                       "slap" if verb in SLAP_VERBS else "blow",
                                       int(now_min))
        except Exception as exc:
            print(f"[deeds] guest slight not noted: {exc}")
        from db import justice_engine as _je_ra
        _cty_ra = _je_ra.county_of(conn, "", room_id=room_id or "") if room_id else ""
        if verb in SLAP_VERBS:
            # the slapped holds the catalogue role 'offended' (its regard rule
            # reads it) - not also 'victim', or they would stand on it twice
            return deeds.record(
                conn, "slight", actor_id,
                roles={victim_id: "offended"},
                place_id=room_id or "", county_id=_cty_ra, minute=int(now_min),
                facts=["what:a slap"], witnesses=seers)
        return deeds.record(
            conn, "assault", actor_id, victim_id=victim_id,
            place_id=room_id or "", county_id=_cty_ra, minute=int(now_min),
            facts=facts, witnesses=seers)
    except Exception as exc:
        print(f"[deeds] assault deed skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# Bribery of an officer (Crimes & Punishment C4) — the ONE recording door
# ---------------------------------------------------------------------------

# The role keys (household_generator.role_key_of) of the law's officers. The
# catalogue has no reeve, justice or judge role, so the keys the code does
# use stand in: the watch, the marshal and gaoler, the steward and the
# chancellor/seneschal who run a lord's justice. (reeve/justice/judge stay
# listed for the day those roles are dealt.)
OFFICER_ROLE_KEYS = ("guard", "guard_sergeant", "marshal", "gaoler",
                     "steward", "chancellor", "seneschal", "reeve",
                     "justice", "judge")


def is_officer(conn, target):
    """Does this soul (a character dict, or a cid) hold an office of the law?"""
    try:
        from db.household_generator import role_key_of
        roles = (target or {}).get("roles") if isinstance(target, dict) else None
        if not roles:
            cid = (target or {}).get("id") if isinstance(target, dict) \
                else target
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles",
                       {"c": cid}) if cid else None
            roles = list(row[0] or []) if row else []
        return role_key_of(roles) in OFFICER_ROLE_KEYS
    except Exception:
        return False


def record_bribery(conn, briber_id, officer, room_id, now_min):
    """A FAILED bribe offered to an officer of the law (parley_turn's bribery
    settle): a 'bribery' deed (deeds.KINDS: theft family, crime 'bribery'),
    actor the briber, no victim, the officer the one who SAW it. A deed, no
    case. Nothing is recorded when the target holds no office. Never raises;
    returns the deed id or None."""
    try:
        oid = (officer or {}).get("id")
        if not briber_id or not oid or briber_id == oid \
                or not is_officer(conn, officer):
            return None
        from db import deeds
        return deeds.record(
            conn, "bribery", briber_id, place_id=room_id or "",
            minute=int(now_min), witnesses=[oid])
    except Exception as exc:
        print(f"[deeds] bribery deed skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# A wrong against a child (Crimes & Punishment C4) — the ONE recording door
# ---------------------------------------------------------------------------

def record_child_wrong(conn, actor_id, target_id, now_min=None, *,
                       room_id="", locations=None, tender=False):
    """A romantic or intimate ATTEMPT on a child, refused by the minor fence
    (contact_engine.romance_barred, which bars everyone under 16 and every
    soul of unknown age). The CRIME is the user's narrower line - a target of
    deeds.CHILD_CRIME_AGE (12) or under, by an actor who is no child
    themself; 13-15 is DEFERRED (nothing is recorded: the user decided) and
    an unknown age records nothing. The fence still refuses the act; this
    puts the attempt on the book: an 'intimacy' deed with facts ['minor',
    'attempt'], which deeds.law_of names child_wrong under every faith. The
    child is the VICTIM (so the parents' stake reads), the room's awake eyes
    are the witnesses (the child is not asked to press). NO CASE is minted -
    it is pressed or it is not. One deed per pair per game hour
    (deeds.intimacy_id), so a fence met by two doors records once, and it
    converges with the deed of a real act the same hour.

    `tender=True` is for the stroke / caress fallbacks: the fence reads those
    as ROMANTIC touches, but a mother's hand on her child's hair is not an
    attempt, so a close kinsman of the child (deeds._kin: parent, child,
    sibling, spouse) records nothing for a tender touch. A kiss or an offer
    of the bed is recorded whoever offers it.

    Never raises; returns the deed id, or None (no crime, or failed soft)."""
    try:
        if not actor_id or not target_id or actor_id == target_id:
            return None
        from db import deeds
        t_age = deeds.age_now(conn, target_id)
        if t_age is None or t_age > deeds.CHILD_CRIME_AGE:
            return None
        a_age = deeds.age_now(conn, actor_id)
        if a_age is not None and a_age <= deeds.CHILD_CRIME_AGE:
            return None            # a child's play with a child is no crime
        if tender and deeds._kin(conn, actor_id, target_id):
            return None
        if now_min is None:
            now_min = deeds._now(conn)
        now_min = int(now_min)
        room_id = room_id or (locations or {}).get(actor_id) or ""
        if not room_id:
            row = _one(conn, "MATCH (c:Character {id: $c})-[:LOCATED_IN]->"
                             "(l:LocationNode) RETURN l.id ORDER BY l.id "
                             "LIMIT 1", {"c": actor_id})
            room_id = row[0] if row else ""
        seers = []
        if room_id and locations:
            from db import eyeshot
            seers = [w["cid"] for w in
                     eyeshot.who_sees(conn, room_id, actor_id, locations,
                                      now_min) if w["cid"] != target_id]
        return deeds.record(
            conn, "intimacy", actor_id, victim_id=target_id,
            place_id=room_id, minute=now_min, facts=["minor", "attempt"],
            witnesses=seers,
            deed_id=deeds.intimacy_id("intimacy", actor_id, target_id,
                                      room_id, now_min))
    except Exception as exc:
        print(f"[deeds] child-wrong deed skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# The hue and cry (M2) — LIVE-ONLY state, the door_locks._door_grants
# pattern: catch-up owes nothing; a long Wait outlasts the cry (escape).
# ---------------------------------------------------------------------------

_hue = {}  # quarry_cid -> {"until", "fort", "event_id", "raised_by"}


def raise_hue(conn, quarry_cid, fort_id, event_id, raised_by, now_min):
    """The cry goes up. One live record per quarry; re-raising extends.

    A hue raised IN THE ACT is pressing by nature (Crimes & Punishment C3):
    the case of the deed it was raised for, a 'grievance' so far, goes to
    'accused' and the one who raised it stands as its accuser."""
    _hue[quarry_cid] = {"until": int(now_min) + jm.HUE_MINUTES,
                        "fort": fort_id or "", "event_id": event_id or "",
                        "raised_by": raised_by or ""}
    if event_id and conn is not None:
        try:
            from db import justice_engine as je
            case = je.case_of(conn, f"case_{event_id}")
            if case and case["state"] == "grievance" \
                    and case["accused_id"] == quarry_cid:
                props = {"state": "accused"}
                if not case.get("accuser_id") and raised_by:
                    props["accuser_id"] = raised_by
                je._set_case(conn, case["id"], **props)
                try:
                    from db import deeds
                    row = je._one(conn, "MATCH (k:CaseNode {id: $id}) "
                                        "RETURN k.deed_id",
                                  {"id": case["id"]})
                    if row and row[0] and raised_by:
                        deeds.learn(conn, raised_by, row[0], "saw",
                                    int(now_min), pressed=True, feel=False)
                except Exception as exc:
                    print(f"[justice] hue press mark skipped: {exc}")
        except Exception as exc:
            print(f"[justice] hue press skipped: {exc}")
    return _hue[quarry_cid]


def hue_on(quarry_cid, now_min, conn=None):
    rec = _hue.get(quarry_cid)
    if not rec:
        return None
    if rec["until"] < int(now_min):
        _hue.pop(quarry_cid, None)  # the cry died down — away clean
        # 'absconded' means FLED. When the arm of the law was watching
        # (on_pump saw him every pulse) and he never left the room he was
        # first seen in, the cry only LAPSED - the case stays as it was and
        # no writ, no tithing fine, falls on a man who never ran. Off-screen
        # (nobody watched) the cry running out is still taken for a flight.
        if rec.get("watched") and not rec.get("moved"):
            return None
        # …clean of the CHASE (M5): an identified runner's case is marked
        # absconded — the shire's next sitting speaks the wolf's head —
        # and the tithing pays for the man they could not hold.
        if conn is not None and rec.get("event_id"):
            try:
                from db import justice_engine as je
                case = je.case_of(conn, f"case_{rec['event_id']}")
                # A soul under the church's roof did not RUN (C8): the cry
                # broke against the door, and the forty days have their own
                # reckoning (sanctuary_pass) - no writ for a man who stood
                # in sanctuary, no tithing fine for the man they would not
                # follow in.
                if case and case["accused_id"] \
                        and sanctuary_since(conn, case["accused_id"]) > 0:
                    return None
                if case and case["accused_id"] \
                        and case["state"] in ("grievance", "accused",
                                              "bound_over"):
                    detail = case.get("detail_obj") or {}
                    detail["absconded"] = True
                    case["detail_obj"] = detail
                    je._save_case_detail(conn, case)
                    if case["state"] != "bound_over":
                        je._set_case(conn, case["id"], state="bound_over")
                        if case.get("court") == "shire":   # the noble's mark (idempotent per case)
                            je.bind_over(conn, case["id"], case["accused_id"],
                                         case.get("accuser_id") or "", int(now_min), bound_by="")
                    tithing_fine(conn, case["accused_id"],
                                 rec.get("fort") or "", int(now_min), None)
            except Exception as exc:
                print(f"[justice] abscond mark skipped: {exc}")
        return None
    return rec


def clear_hue(quarry_cid):
    _hue.pop(quarry_cid, None)


def outlaw_standing_hue(conn, quarry_cid, fort_id, now_min):
    """The wolf's head IS the hue (M5): an outlawed soul inside any
    fort's walls is hunted on sight — a cry that renews itself as long
    as they stand under a roof the law reaches. Sanctuary still holds;
    a pardon (inlaw) ends it."""
    if not fort_id:
        return False
    try:
        from db import justice_engine as je
        if not je.is_outlawed(conn, quarry_cid):
            return False
    except Exception:
        return False
    _hue[quarry_cid] = {"until": int(now_min) + jm.HUE_MINUTES,
                        "fort": fort_id, "event_id": "", "raised_by": ""}
    return True


HUE_GUARD_KEYS = ("guard", "guard_sergeant", "marshal", "gaoler")


def _is_hue_guard(member):
    """Seizing hands during a hue: castle garrison role keys plus town watch /
    prison roles intentionally omitted from household ROLE_SYNONYMS."""
    return (bool(member)
            and ((member.get("role_key") or "") in HUE_GUARD_KEYS
                 or sneak_state.is_town_watch(member)))

# Sanctuary (M5, C8): the hue halts at the church door - the law of God
# outranks the law of men - but only for the old span. Past forty days the
# church shelters no one: an NPC abjures the realm (sanctuary_pass), and the
# cry rises again for the player (who, being noble, is bound over on his
# pledges when it takes him).
SANCTUARY_DAYS = 40
_SACRED_WORDS = ("chapel", "church", "cathedral", "monastery", "abbey", "priory",
                 "shrine", "hermitage", "mosque", "synagogue", "temple", "hof", "sisterhouse", "mikveh", "afhus", "afhús")


def _sacred_struct(blob_raw, sname=""):
    try: blob = json.loads(blob_raw) if isinstance(blob_raw, str) and blob_raw else (blob_raw if isinstance(blob_raw, dict) else {})
    except Exception: blob = {}
    if blob.get("religious_plan") or blob.get("charter_category") == "Religious": return True
    tag = f"{blob.get('kind') or ''} {blob.get('charter_subcategory') or ''}".lower()
    return any(w in tag for w in _SACRED_WORDS) or (not tag.strip() and any(w in (sname or "").lower() for w in _SACRED_WORDS))


def is_sacred(conn, node_id):
    """Is this place under a sacred roof (sanctuary room role, sacred name, or parent sacred Structure)?"""
    if not node_id: return False
    try:
        name, role = sneak_state._room_facts(conn, node_id)
        if (role or "").lower() in jm.SANCTUARY_ROLES or any(w in (name or "").lower() for w in _SACRED_WORDS):
            return True
        row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.blob, coalesce(l.name, '')", {"id": node_id})
        if not row: return False
        if row[0] == "Structure": return _sacred_struct(row[1], row[2])
        if row[0] == "Room":
            up = _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' "
                            "RETURN s.blob, coalesce(s.name, '') ORDER BY s.id LIMIT 1", {"id": node_id})
            return bool(up and _sacred_struct(up[0], up[1]))
        return False
    except Exception:
        return False


def sanctuary_since(conn, cid):
    """The day this soul took sanctuary (0 = none, -1 = the forty days are
    run). 0 on a world that has not been migrated yet."""
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.sanctuary_since_day, 0)",
                   {"id": cid})
        return int(row[0] or 0) if row else 0
    except Exception:
        return 0


def _set_sanctuary(conn, cid, day):
    prior = sanctuary_since(conn, cid)
    try:
        conn.execute("MATCH (c:Character {id: $id}) "
                     "SET c.sanctuary_since_day = $d",
                     {"id": cid, "d": int(day)})
    except Exception as exc:
        print(f"[justice] sanctuary mark skipped: {exc}")
        return False
    if int(day) > 0 and prior <= 0:
        try:
            from db import justice_engine as je
            home = _current_node(conn, cid)
            county = _county_up(conn, home) if home else ""
            cases = [k for k in je.open_cases(conn)
                     if k.get("accused_id") == cid
                     and k["state"] in ("accused", "bound_over", "tried")]
            je._court_word(
                conn, cases[0] if cases else
                {"fort_id": "", "accused_id": cid, "victim_id": ""},
                county, int(day),
                f"{je._tok(cid)} has taken sanctuary; "
                f"the hue halts for forty days.")
        except Exception as exc:
            print(f"[justice] word of sanctuary skipped: {exc}")
    return True


def sanctuary_holds(conn, quarry_cid, now_min):
    """Does the church shelter this quarry from the cry RIGHT NOW? The clock
    starts the first time the hue meets the door (stored on the soul, so it
    survives a save and a long Wait). Within SANCTUARY_DAYS: yes. Past it, or
    once the days were declared run (-1): no. A world without the column
    keeps the old, unbounded sanctuary rather than none."""
    day = int(now_min) // 1440
    since = sanctuary_since(conn, quarry_cid)
    if since < 0:
        return False
    if since == 0:
        return _set_sanctuary(conn, quarry_cid, day) or True
    return day - since < SANCTUARY_DAYS


def hue_pursuit_check(conn, quarry_cid, room_id, locations, now_min,
                      events_out, reach_rooms=None):
    """Called on each room refresh while the hue runs: is a pursuer in the
    quarry's room? A guardly soul seizes; a commoner blocks the way with a
    shout (feed only). Keyed per 15-min bucket — no refresh-scumming.

    `reach_rooms` (C8, the NPC pass): further rooms whose souls also count as
    within reach of the quarry - the ones next door. The sanctuary test is on
    `room_id` alone. A guard who RAISED the cry is a pursuer like any other
    guard (only a non-guard crier is left out - he shouted and stepped
    aside)."""
    rec = hue_on(quarry_cid, now_min, conn=conn)
    if not rec:
        return None
    # sanctuary (M5): the hue halts at the church door - the law of God
    # outranks the law of men, for SANCTUARY_DAYS, and the pursuers know it
    if is_sacred(conn, room_id) and sanctuary_holds(conn, quarry_cid, now_min):
        events_out.insert(0, "The cry breaks against the sanctuary door "
                             "like water. Sanctuary holds — for now.")
        return None
    pursuers = []
    try:
        from db import earshot as _ear_hue
        _street_e = _ear_hue.street_of(room_id) if not reach_rooms else None
        if _street_e is not None and quarry_cid == _street_e.pid:
            # (on-foot P3.6) On a scoped street, seizing hands are those at_hand
            # (within HEARD_M / in the talk, drawn bailey included — never a
            # guard 250 m off on the same town node).
            cands = [m for m in sneak_state.glance_roster(conn, locations, room_id)
                     if _ear_hue.at_hand(room_id, m["cid"], locations)]
        else:
            rooms = {room_id} | set(reach_rooms or ())
            cands = sneak_state.roster_for_rooms(conn, locations, rooms)
        for m in cands:
            if m["cid"] == quarry_cid:
                continue
            if m["cid"] == rec.get("raised_by") and not _is_hue_guard(m):
                continue
            pursuers.append(m)
    except Exception:
        return None
    if not pursuers:
        return None
    guard = next((m for m in pursuers if _is_hue_guard(m)), None)
    if guard:
        base_chance = 0.7
        wf = 1.0
        try:
            from db import captain as _cap_mod
            from db import knights as _kn_mod
            fort = (rec.get("fort") if isinstance(rec, dict) else None) or _fort_of_room(conn, room_id)
            if fort and _kn_mod.is_player_fort(conn, fort):
                wf = float(_cap_mod.watch_factor(conn, fort) or 1.0)
            else:
                wf = 1.0
        except Exception:
            wf = 1.0
        if base_chance <= 0:
            chance = 0.0
        else:
            chance = (base_chance / wf) if wf > 0 else base_chance
            chance = max(0.25, min(0.95, chance))
        if h01(f"hue|{quarry_cid}|{_bucket(now_min)}") < chance:
            return {"seized_by": guard, "rec": rec}
    who = (guard or pursuers[0]).get("shown_name") or \
        (guard or pursuers[0]).get("name") or "Someone"
    events_out.insert(0, f"{who} takes up the cry — doors open ahead of "
                         f"you. The hue runs on.")
    return None


GAOL_HOLD_MIN = 480   # an escorted prisoner's hold in the cell: the order
                      # ledger's ceiling (order_engine.MAX_MINUTES); the
                      # durable term is Character.gaoled_until_day


def seize(conn, quarry_cid, fort_id, event_id, now_min, events_out, *,
          locations=None, guard_cid=None):
    """Cornered: the cry has run its quarry down. The CASE goes to the court
    of the ACCUSED (court_for).

    A NOBLE (the player included) is RELEASED ON HIS PLEDGES - mainprise: a
    man of rank was not held for months, his sureties answered for his
    appearance (the orchestrator's decision, 2026-10-11). The case is bound
    over to the shire (or the church court) and he goes free: no cell, no
    pre-trial term. Only a COMMONER is taken to the cell, and waits there for
    the lord's next weekly moot.

    How the commoner GETS to the cell. Given `locations` (the live map: the
    arm-of-the-law pass in the player's bubble) he is ESCORTED - he and the
    seizing guard walk, or are placed at the building's threshold when the
    gaol stands in another structure (walk-only law, db/idle_engine.send_to)
    - never teleported under the player's eyes. Without it (nobody is
    watching: the old callers, off-screen) he is re-parented to the County
    Gaol at once: a KEPT PLACEMENT, because no one sees it and the live map
    holds no one to walk."""
    from db import justice_engine as je
    clear_hue(quarry_cid)
    if sanctuary_since(conn, quarry_cid):
        _set_sanctuary(conn, quarry_cid, 0)    # the law has hold of him now
    d_ord = max(1, int(now_min) // 1440)
    held_days = jm.GAOL_PRETRIAL_MAX_D
    case_id = None
    court = je.court_for(conn, quarry_cid)
    if event_id:
        case = je.case_of(conn, f"case_{event_id}")
        if case and case["state"] in ("grievance", "accused"):
            court = je.court_for(conn, case["accused_id"], case["crime"],
                                 deed_id=je._deed_id_of(conn, case),
                                 county_id=case.get("county_id") or "")
            # the moot's docket is the ACCUSED; the shire's is the BOUND
            je._set_case(conn, case["id"], court=court,
                         state="bound_over" if court == "shire"
                         else "accused")
            case_id = case["id"]
            if court == "shire":        # the noble's mark: the bound_over deed (idempotent per case)
                je.bind_over(conn, case_id, case["accused_id"],
                             case.get("accuser_id") or "", int(now_min), bound_by="")
    is_player = _is_player(conn, quarry_cid)
    if je._is_noble(conn, quarry_cid):
        # MAINPRISE: bound over on his pledges, free to go (see above).
        label = {"shire": "the shire", "church": "the church court"}.get(
            court, "the moot")
        events_out.insert(0, f"The cry has run you down; you are bound over "
                             f"to answer before {label}, on your pledges."
                          if is_player else
                          f"The cry runs its quarry down; they are bound "
                          f"over to answer before {label}, on their "
                          f"pledges.")
        return {"ok": True, "case_id": case_id, "county_gaol": False,
                "pledged": True, "court": court, "escorted": False,
                "held_until": None}
    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.gaoled_until_day = $d",
                 {"id": quarry_cid, "d": d_ord + held_days})
    gaol_row = None
    if fort_id:
        gaol_row = _one(conn,
                        "MATCH (county:LocationNode)-[:CONTAINS]->"
                        "(f:LocationNode {id: $fid}), (county)-[:CONTAINS]->"
                        "(s:LocationNode)-[:CONTAINS]->(g:LocationNode) "
                        "WHERE g.name CONTAINS 'Gaol' "
                        "RETURN g.id ORDER BY g.id LIMIT 1", {"fid": fort_id})
    escorted = None
    if locations is not None and locations.get(quarry_cid):
        # Inside the live bubble: walk him there (or to the threshold).
        try:
            escorted = _escort_to_gaol(
                conn, fort_id, quarry_cid, guard_cid, locations, now_min,
                gaol_row[0] if gaol_row else None)
        except Exception as exc:
            print(f"[justice] escort to the cells failed: {exc}")
            escorted = None
    elif gaol_row:
        # KEPT PLACEMENT: nobody is watching (off the live map), so the
        # re-parent stays as it was - there is no walk to witness.
        place_in_gaol(conn, quarry_cid, gaol_row[0])
    sits = "the shire sits" if court == "shire" else "the moot sits"
    events_out.insert(0, f"Hands close on your arms — the cry has run you "
                         f"down. The cells, until {sits}."
                      if is_player else
                      f"The cry runs its quarry down; the cells hold them "
                      f"for {'the shire' if court == 'shire' else 'the moot'}.")
    return {"ok": True, "case_id": case_id, "pledged": False, "court": court,
            "county_gaol": bool(gaol_row), "held_until": d_ord + held_days,
            "escorted": bool(escorted and escorted.get("how") in
                             ("walk", "placed", "already")),
            "escort": escorted}


def place_in_gaol(conn, cid, gaol_id):
    """Anchor a soul in the County Gaol (the graph's LOCATED_IN): the kept
    placement - nobody is watching, or the walk to the threshold is over."""
    try:
        from db import infant_care as _ic_gaol
        _ic_gaol.settle_carried(conn, cid, reason="gaoled")
    except Exception as exc:
        print(f"[justice] gaol infant settle skipped: {exc}")
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), "
                 "(l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": gaol_id})


def _lockup_rooms(conn, fort_id):
    """A fort's lock-up rooms as [(id, name, role)] sorted by id: the gaol
    (blob room_role 'gaol' - since the cell block, the gaol PASSAGE) and the
    cells off it (room_role 'cell', castle_grammar/cells.py). A castle built
    before the cell block has the one gaol room and no cell."""
    out = []
    if not fort_id:
        return out
    import json
    for rid, name, blob in _rows(
            conn, "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->"
                  "(s:LocationNode)-[:CONTAINS]->(r:LocationNode) "
                  "WHERE r.type = 'Room' RETURN r.id, r.name, r.blob "
                  "ORDER BY r.id", {"f": fort_id}):
        try:
            b = json.loads(blob) if isinstance(blob, str) and blob \
                else (blob or {})
        except ValueError:
            b = {}
        role = b.get("room_role") if isinstance(b, dict) else None
        if role in door_locks.GAOL_ROLES:
            out.append((rid, name or ("the gaol" if role == "gaol"
                                      else "a cell"), role))
    return out


def _cell_rooms(conn, fort_id):
    """Every room that holds a prisoner - the gaol and its cells - as
    [(id, name)] sorted by id (tick_engine's gaol round reads the same
    blob roles)."""
    return [(rid, name) for rid, name, _role in _lockup_rooms(conn, fort_id)]


CELL_CAP_NOBLE = 1
CELL_CAP_COMMONER = 3
GAOL_PASSAGE_CAP = 4
MIN_KEEP_CAP = 6


def pick_cell(conn, fort_id, cid, locations=None):
    """THE CELL FOR A NEW PRISONER (the cell block, Realm Statecraft 2.4):
    (room_id, name), or None when the fort has no lock-up at all.

      * one already holding him keeps him;
      * an EMPTY cell first (lowest id);
      * a noble never shares: no empty cell, and he goes to the gaol
        passage itself, under the gaoler's eye;
      * a commoner may share, with commoners only, the least crowded;
      * every cell taken (or a noble in each): the gaol passage.
    A castle with no cell (built before the cell block) answers its one gaol
    room, exactly as the escort always chose it.

    Who is in a room: the live map (`locations`, room-level truth) and any
    LOCATED_IN edge anchored on the room itself (the kept placement)."""
    held = {r for r, _n in _cell_rooms(conn, fort_id)}   # the one list
    rooms = [x for x in _lockup_rooms(conn, fort_id) if x[0] in held]
    if not rooms:
        return None
    cells = [(r, n) for r, n, role in rooms if role == "cell"]
    passages = [(r, n) for r, n, role in rooms if role == "gaol"]
    if not cells:
        return passages[0]
    ids = {r for r, _n, _role in rooms}
    here = (locations or {}).get(cid)
    if here in ids:
        return next((r, n) for r, n, _role in rooms if r == here)
    inside = {r: set() for r, _n in cells}
    for other, rm in (locations or {}).items():
        if rm in inside and other != cid:
            inside[rm].add(other)
    for other, rm in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE l.id IN $ids RETURN c.id, l.id",
            {"ids": sorted(inside)}):
        if other != cid and rm in inside:
            inside[rm].add(other)
    empty = [(r, n) for r, n in cells if not inside[r]]
    if empty:
        return empty[0]
    everyone = sorted({o for occ in inside.values() for o in occ})
    nobles = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids "
              "AND coalesce(c.is_noble, false) RETURN c.id",
        {"ids": everyone + [cid]})}
    if cid not in nobles:
        shared = sorted(((len(inside[r]), r, n) for r, n in cells
                         if not (inside[r] & nobles)
                         and len(inside[r]) < CELL_CAP_COMMONER))
        if shared:
            return shared[0][1], shared[0][2]
    if passages:
        return passages[0]
    return min(((len(inside[r]), r, n) for r, n in cells))[1:]


def grant_way_in(conn, cid, cell_id, now_min):
    """The keeper's grant for an escort INTO a cell: the cell itself and the
    gaol passage before it (a cell of the cell block is two locked doors in
    from the guard room; the gaol of an older castle is one). Live-only, the
    door_locks._door_grants pattern."""
    door_locks._grant(cid, cell_id, now_min)
    try:
        from db import sneak_state as _ss
        if (_ss._room_facts(conn, cell_id)[1] or "") != "cell":
            return
        for r in sorted(_ss._adjacent_rooms(conn, cell_id) or []):
            if r != cell_id and (_ss._room_facts(conn, r)[1] or "") == "gaol":
                door_locks._grant(cid, r, now_min)
    except Exception as exc:
        print(f"[justice] the passage grant for {cid} skipped: {exc}")


def _cell_door(conn, cell_id):
    """The room the escort stops in: the guard room the lock-up opens from
    (beyond the gaol passage, for a cell of the cell block), else the first
    room outside the lock-up next to it. The gaol gate is locked against a
    man with no key, so the guard hands his prisoner over at the gate and
    goes no further."""
    from db import sneak_state as _ss
    seen, frontier, outside = {cell_id}, [cell_id], []
    for _hop in range(3):
        nxt = []
        for room in frontier:
            for r in sorted(_ss._adjacent_rooms(conn, room) or []):
                if r in seen:
                    continue
                seen.add(r)
                role = _ss._room_facts(conn, r)[1] or ""
                if role == "guard_room":
                    return r
                if role in door_locks.GAOL_ROLES:
                    nxt.append(r)
                else:
                    outside.append(r)
        frontier = nxt
    return outside[0] if outside else None


def _escort_to_gaol(conn, fort_id, quarry_cid, guard_cid, locations, now_min,
                    gaol_struct):
    """Walk (never teleport) a seized commoner to the gaol inside the
    player's live bubble, through idle_engine.send_to - the ONE door for
    sending a soul to a room, which walks inside the player's structure and
    places beyond its threshold. Returns {"how": walk|placed|already|held|
    none, ...}.

    A castle CELL in the quarry's own fort comes first: he walks to it, the
    keeper's grant opens the gate for him once, the lock turns behind him
    (door_locks), and an order holds him there (the castle pass would
    otherwise march him back to his rota). Failing a cell, the County Gaol
    structure: he walks to the building's threshold, leaves the live map
    there, and is anchored in the gaol when he arrives (the cross-structure
    kept placement). The seizing guard walks as far as the gate / the
    threshold and goes back to his post."""
    from db import idle_engine as ie
    from db import order_engine as oe
    q_room = locations.get(quarry_cid)
    fort = fort_id or ie.fort_of_room(conn, q_room) or ""
    q = _char(conn, quarry_cid) or {"name": "someone"}
    stage = ie.stage_structure(conn, locations)
    out = {"how": "none", "room": None}
    with ie._PUMP_LOCK:
        # The cell block: an empty cell first, a noble never sharing, the
        # gaol passage when every cell is taken (pick_cell); a castle built
        # before the cell block answers its one gaol room, as ever.
        cell = pick_cell(conn, fort, quarry_cid, locations)
        if cell:
            cell_id, cell_name = cell
            grant_way_in(conn, quarry_cid, cell_id, now_min)
            how = ie.send_to(conn, fort, quarry_cid, q["name"], cell_id,
                             cell_name, locations, now_min,
                             why="escorted to the cells", stage=stage)
            out.update({"how": how, "room": cell_id})
            if how in ("walk", "placed", "already"):
                try:
                    oe.give_order(conn, quarry_cid, "goto", cell_id,
                                  cell_name, GAOL_HOLD_MIN, now_min,
                                  by_cid=None, origin="gaoled")
                except Exception as exc:
                    print(f"[justice] cell hold skipped: {exc}")
            gate = _cell_door(conn, cell_id) if guard_cid else None
        elif gaol_struct:
            how = ie.send_to(conn, fort, quarry_cid, q["name"], None, "",
                             locations, now_min,
                             why="escorted to the gaol", stage=stage)
            out.update({"how": how, "room": gaol_struct})
            if how == "walk":
                # arrival (idle_engine._advance_gotos, leave_building with
                # no final room) anchors him in the gaol
                ((ie._notes.get(quarry_cid) or {}).get("goto") or {})[
                    "reparent_to"] = gaol_struct
            elif how == "placed":
                place_in_gaol(conn, quarry_cid, gaol_struct)
            gate = (ie._nearest_threshold(conn, stage, q_room)
                    if guard_cid and stage and how == "walk" else None)
        else:
            return out
        if guard_cid:
            try:
                oe.clear(conn, guard_cid)       # the chase is over
            except Exception:
                pass
            if gate and locations.get(guard_cid) not in (None, gate):
                g = _char(conn, guard_cid) or {"name": "the guard"}
                out["guard"] = ie.send_to(
                    conn, fort, guard_cid, g["name"], gate, "", locations,
                    now_min, why="escorting a prisoner", stage=stage)
    return out


def _is_player(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
               {"id": cid})
    return bool(row and "Player" in (row[0] or []))


# ---------------------------------------------------------------------------
# The arm of the law (Crimes & Punishment C8): the hue for NPC quarries
# ---------------------------------------------------------------------------
# The player's own hue is checked on each /api/room refresh (main.py). A hue
# raised against an NPC (raise_hue is actor-agnostic) is answered here, once
# per idle pulse - idle_engine._pump calls on_pump beside the errand and door
# engines, so it runs wherever the player's fort bubble is alive and nowhere
# else (off-screen, the cry simply runs out and the case is marked absconded,
# as ever: nobody is watching and nothing walks).
#
#   * A guard in the quarry's room, or in a room next door, seizes on the
#     SAME keyed roll the player's hue uses (hue_pursuit_check).
#   * A guard further off WALKS to the quarry's room - idle_engine.send_to,
#     the one door for sending a soul to a room (it walks inside the player's
#     building and places beyond its threshold), held there by a short order
#     as the council's summons is (order_engine.give_order is the HOLD,
#     send_to the LEGS) - and seizes on arrival. If the quarry moves, the
#     guard is re-sent.
#   * Sanctuary halts it, exactly as for the player.

HUE_ORDER_MIN = 20       # the hold under a guard answering the cry
_chasers = {}            # quarry_cid -> {"guard", "room"}: who is coming


def _room_name(conn, room_id):
    row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
               {"id": room_id})
    return (row[0] if row else "") or ""


def _seize_line(conn, guard, quarry_cid, res, player_id):
    """The one fixed line the player reads when he is in the room."""
    from db import idle_engine as ie
    g = ie._seeker_shown_name(conn, guard["cid"],
                              guard.get("name") or "The watch", player_id)
    qrow = _char(conn, quarry_cid) or {"name": "someone"}
    q = ie._seeker_shown_name(conn, quarry_cid, qrow["name"], player_id)
    if res.get("pledged"):
        return (f"{g} lays hands on {q}: the cry is ended, and they are "
                f"bound over to answer, on their pledges.")
    return f"{g} runs {q} down and marches them off to the cells."


def _live_chaser(q, room, locations, conn=None, now_min=None):
    """The guard already coming for this quarry, if his walk is still good.
    His walk is good only while the HOLD under him runs: the 20-minute 'hue'
    order that sends him (HUE_ORDER_MIN). Once it has lapsed (he arrived
    and the keyed roll failed, the quarry left, he wandered off) or another
    hand's word replaced it, he is NOT coming - and a stale entry here once
    made _answer_npc_hue say 'already on the way' for the whole 90 minutes
    of the cry, so a noble the roll spared was never answered again."""
    ch = _chasers.get(q)
    if ch and ch["guard"] in locations:
        if conn is None or now_min is None:
            return ch
        from db import order_engine as oe
        order = oe.active_order(conn, ch["guard"], now_min)
        if order and order.get("origin") == "hue":
            return ch
    _chasers.pop(q, None)
    return None


def _pick_guard(conn, roster, locations, quarry_cid, room, near_cids, now_min):
    """The nearest eligible guard of the bubble (BFS door-distance, then id).
    Eligible: awake, not mid-talk, not under another hand's order, on the
    live map. One in a different structure ranks after every one that can
    walk (send_to places him beyond the threshold)."""
    from db import idle_engine as ie
    from db import order_engine as oe
    dist = ie._room_dists(conn, room)
    hour = (int(now_min) % 1440) // 60
    try:
        from db import drama_engine as de
        day_key = de.date_of_abs(int(now_min)).isoformat()
    except Exception:
        day_key = ""
    talking = ie._parley_members()
    best = None
    for m in roster:
        cid = m.get("cid")
        if not cid or cid == quarry_cid or cid in near_cids \
                or not _is_hue_guard(m):
            continue
        where = locations.get(cid)
        if not where or cid in talking:
            continue
        if ie._is_asleep(m, hour, day_key):
            continue
        order = oe.active_order(conn, cid, now_min)
        if order and order.get("origin") not in ("hue", "gaoled") \
                and (order.get("by") or "") != cid:
            continue            # the lord's (or the council's) word stands
        key = (dist.get(where, 99), cid)
        if best is None or key < best[0]:
            best = (key, m)
    return best[1] if best else None


def _send_guard(conn, fort_id, guard, room, locations, now_min):
    """Send (or re-send) a guard toward the quarry's room. Returns send_to's
    verdict."""
    from db import idle_engine as ie
    from db import order_engine as oe
    rname = _room_name(conn, room)
    with ie._PUMP_LOCK:
        how = ie.send_to(conn, fort_id, guard["cid"], guard.get("name") or "",
                         room, rname, locations, now_min,
                         why="answering the hue and cry")
        if how in ("walk", "placed", "already"):
            try:
                oe.give_order(conn, guard["cid"], "goto", room, rname,
                              HUE_ORDER_MIN, now_min, by_cid=None,
                              origin="hue")
            except Exception as exc:
                print(f"[justice] hue hold skipped: {exc}")
    return how


def _answer_npc_hue(conn, fort_id, quarry_cid, room, rec, locations, roster,
                    player_id, events_out, now_min):
    from db import sneak_state as ss
    reach = set(ss._adjacent_rooms(conn, room))
    hit = hue_pursuit_check(conn, quarry_cid, room, locations, now_min, [],
                            reach_rooms=reach)
    if hit:
        guard = hit["seized_by"]
        res = seize(conn, quarry_cid, rec.get("fort") or fort_id,
                    rec.get("event_id") or "", now_min, [],
                    locations=locations, guard_cid=guard["cid"])
        _chasers.pop(quarry_cid, None)
        if player_id and locations.get(player_id) == room:
            events_out.append(_seize_line(conn, guard, quarry_cid, res,
                                          player_id))
        return res
    if is_sacred(conn, room):
        return None             # halted at the door (sanctuary), or no guard
    near = {m["cid"] for m in ss.roster_for_rooms(conn, locations,
                                                  {room} | reach)
            if _is_hue_guard(m)
            and m["cid"] != quarry_cid}
    if near:
        return None             # a guard is at hand; the bucket's roll failed
    ch = _live_chaser(quarry_cid, room, locations, conn, now_min)
    if ch and ch["room"] == room:
        return None             # already on the way
    guard = None
    if ch:                      # the quarry moved: re-send the same guard
        guard = next((m for m in roster if m.get("cid") == ch["guard"]), None)
    if guard is None:
        guard = _pick_guard(conn, roster, locations, quarry_cid, room, near,
                            now_min)
    if guard is None:
        return None
    how = _send_guard(conn, fort_id, guard, room, locations, now_min)
    if how in ("walk", "placed", "already"):
        _chasers[quarry_cid] = {"guard": guard["cid"], "room": room}
    return how


def on_pump(conn, fort_id, locations, roster, player_id, events_out, now_min):
    """The arm of the law, once per idle pulse: answer every live hue that
    runs against an NPC in the bubble (the player's own is main.py's)."""
    if not _hue and not _chasers:
        return
    for q in sorted(_hue):
        if q == player_id:
            continue
        room = locations.get(q)
        if not room:
            continue
        rec = hue_on(q, now_min, conn=conn)
        if not rec:
            _chasers.pop(q, None)
            continue
        rec["watched"] = True                  # seen by the law, every pulse
        if rec.setdefault("seen_room", room) != room:
            rec["moved"] = True                # he did leave the room
        try:
            _answer_npc_hue(conn, fort_id, q, room, rec, locations, roster,
                            player_id, events_out, now_min)
        except Exception as exc:
            print(f"[justice] hue answer for {q} skipped: {exc}")
    for q in [k for k in _chasers if k not in _hue]:
        _chasers.pop(q, None)


# ---------------------------------------------------------------------------
# Sanctuary on the old clock (Crimes & Punishment C8)
# ---------------------------------------------------------------------------
# The hue halts at the church door (hue_pursuit_check) - for SANCTUARY_DAYS.
# The day the cry first met the door is stored on the soul
# (Character.sanctuary_since_day). The daily pass (tick_engine.run_day_passes)
# reads the clock. An NPC with a matter still standing against them (an open
# case, or the wolf's head) when the forty days run out ABJURES THE REALM -
# the old oath: to leave by the road the king's officer sets, bare-headed, a
# cross in the hand, and never come back; with nothing left against them the
# clock just ends (their rota walks them in and out of the church, so their
# position off-screen is not a fact to test). The player, who is where the
# map says he is, is told the forty days are run and the cry rises again - if
# he has left the church the clock simply ends (he is noble: when the cry
# takes him he is bound over on his pledges).

def _current_node(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                     "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
               {"id": cid})
    return row[0] if row else None


def _county_up(conn, node_id, hops=4):
    """The County containing this node, walking CONTAINS up a few hops."""
    from db import justice_engine as je
    cur = node_id
    for _ in range(hops):
        if not cur:
            return ""
        c = je.county_of(conn, cur)
        if c:
            return c
        up = _one(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                        "(l:LocationNode {id: $id}) RETURN p.id "
                        "ORDER BY p.id LIMIT 1", {"id": cur})
        cur = up[0] if up else None
    return ""


def banish(conn, cid, d_ord, home_node=None, dest=None):
    """Put a soul out of the county: severed from hearth, post and bed, and
    parked in a settlement of ANOTHER county (a LEDGER soul, not a walker -
    the fort bubble owes nothing for the parked), the way declare_outlaw
    parks an outlaw but WITHOUT the wolf's head: a banished man is not
    hunted, he is only gone. Returns the settlement id, or None when the
    world has no other county to send him to (he is then only severed).

    THE ONE banishment door (sanctuary's abjuration here, the court's
    'banish' doom in punishments): `dest` is the place chosen by the caller
    (the court sends a man to the NEAREST other county's town); without one
    a keyed settlement abroad is picked."""
    home_node = home_node or _current_node(conn, cid)
    home_county = _county_up(conn, home_node) if home_node else ""
    was_knight = False
    old_home_fort = None
    try:
        from db import knights as _kn_pre
        _kn_pre._ensure_home_col(conn)
        krow = _one(
            conn,
            "MATCH (c:Character {id: $id}) RETURN c.roles, coalesce(c.home_id, '')",
            {"id": cid},
        )
        if krow:
            was_knight = "Household Knight" in (krow[0] or [])
            if krow[1]:
                old_home_fort = _kn_pre.fort_of_node(conn, krow[1])
    except Exception:
        was_knight = False
    fort = None
    try:
        from db import post_engine as _pe
        fort = _pe.place_of_char(conn, cid)
    except Exception:
        fort = None
    if not fort and old_home_fort:
        fort = old_home_fort
    # a post goes with the man (a replacement is queued for the morning)
    try:
        from db import drama_engine as de
        if fort:
            de.apply_dismissal(conn, fort, cid, int(d_ord) * 1440,
                               f"abjure|{cid}", move_home=False)
    except Exception as exc:
        print(f"[justice] abjuration dismissal skipped: {exc}")
    if not dest:
        setts = [r[0] for r in _rows(
            conn, "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', "
                  "'Village'] RETURN s.id ORDER BY s.id")]
        abroad = [s for s in setts
                  if _county_up(conn, s) not in ("", home_county)]
        dest = abroad[int(h01(f"abjure|{cid}|{d_ord}") * len(abroad))
                      % len(abroad)] if abroad else None
    try:
        from db import infant_care as _ic_bn
        _ic_bn.settle_carried(conn, cid, reason="banished")
    except Exception as exc:
        print(f"[justice] banish infant settle skipped: {exc}")
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                 "(:LocationNode) DELETE r", {"id": cid})
    try:
        from db import workplace as _wp
        _wp.clear_workplace(conn, cid)
    except Exception as exc:
        print(f"[justice] banish workplace clear skipped: {exc}")
    conn.execute("MATCH (c:Character {id: $id}) SET c.gaoled_until_day = 0",
                 {"id": cid})
    # Banishment is recorded nowhere else: a guest put out of the host's county
    # must not stay on as a guest. The visits day pass breaks the visit.
    try:
        from db import visits as _visits_bn
        _visits_bn.on_banished(conn, cid, home_county)
    except Exception as exc:
        print(f"[justice] banished guest's visit not flagged: {exc}")
    if dest:
        conn.execute("MATCH (c:Character {id: $id}), "
                     "(l:LocationNode {id: $l}) "
                     "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "l": dest})
        # the durable address goes too: home_id is the address that
        # survives a repointed anchor, and a banished man has no home here
        try:
            conn.execute("MATCH (c:Character {id: $id}) SET c.home_id = $h",
                         {"id": cid, "h": dest})
        except Exception:
            pass
    if was_knight:
        try:
            from db import knights as _knights
            _knights.on_leave(
                conn, cid, new_home=(dest or None), strip_roles=True,
                fort_id=(old_home_fort or fort), was_knight=True,
            )
        except Exception as exc:
            print(f"[justice] banish knight cleanup skipped: {exc}")
    return dest


def abjure(conn, cid, d_ord, events=None):
    """An NPC who outstayed sanctuary swears the oath and goes: every open
    case against them is settled 'abjured', they are banished, and the lord
    hears of it when it was his people. Returns True when it was done."""
    from db import justice_engine as je
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                     "coalesce(c.is_dead, false)", {"id": cid})
    if not row or row[1]:
        return False
    home = _current_node(conn, cid)
    county = _county_up(conn, home) if home else ""
    cases = [k for k in je.open_cases(conn)
             if k.get("accused_id") == cid
             and k["state"] in ("accused", "bound_over", "tried")]
    for k in cases:
        try:
            je._settle(conn, k, "abjured", d_ord,
                       {"sanctuary_days": SANCTUARY_DAYS}, by="church")
        except Exception as exc:
            print(f"[justice] abjured case {k.get('id')} not settled: {exc}")
    banish(conn, cid, d_ord, home_node=home)
    _set_sanctuary(conn, cid, 0)
    try:
        je._court_word(
            conn, cases[0] if cases else
            {"fort_id": "", "accused_id": cid, "victim_id": ""},
            county, d_ord,
            f"{je._tok(cid)} took sanctuary and stayed forty days, and "
            f"has now abjured the realm: gone by the road the king's "
            f"officer set, bare-headed, a cross in the hand, to return "
            f"no more.")
    except Exception as exc:
        print(f"[justice] word of the abjuration skipped: {exc}")
    # No toast (2026-10-27): the abjuration reaches the lord through
    # je._court_word above, never as a banner.
    return True


def _cry_runs(conn, cid, d_ord):
    """Is a hue and cry still running against this soul? A fugitive the cry
    drove to the church door may have no minted case at all (a hue raised on
    sight), yet the cry IS the matter standing against him: tick_engine runs
    the day passes on every /api/tick, so without this the first tick after
    the door cleared the clock the door had just started."""
    rec = _hue.get(cid)
    if not rec:
        return False
    now = int(d_ord) * 1440
    try:
        from db import drama_engine as de
        now = max(now, int(de.now_abs(conn)))
    except Exception:
        pass
    return int(rec.get("until") or 0) >= now


def sanctuary_pass(conn, d_ord, events):
    """Daily (tick_engine.run_day_passes): read every soul's sanctuary clock.
    Idempotent - N daily passes == one N-day jump (a finished clock is
    cleared)."""
    try:
        rows = _rows(conn, "MATCH (c:Character) WHERE "
                           "coalesce(c.sanctuary_since_day, 0) > 0 "
                           "RETURN c.id, c.sanctuary_since_day, "
                           "coalesce(c.is_dead, false), 'Player' IN c.roles "
                           "ORDER BY c.id")
    except Exception:
        return 0                 # an unmigrated world has no clocks
    done = 0
    from db import justice_engine as je
    for cid, since, dead, is_player in rows:
        if dead:
            _set_sanctuary(conn, cid, 0)
            continue
        if is_player:
            # the player's place is the truth of the map: out of the church
            # the clock simply ends (the cry will find him as it would any
            # man in the open).
            if not is_sacred(conn, _current_node(conn, cid)):
                _set_sanctuary(conn, cid, 0)
                continue
        elif not (je.is_outlawed(conn, cid) or _cry_runs(conn, cid, d_ord) or any(
                k.get("accused_id") == cid and k["state"] in
                ("accused", "bound_over", "tried")
                for k in je.open_cases(conn))):
            # An NPC's rota walks them out of the church and back; their
            # position off-screen is the oracle's, not a fact to test. What
            # keeps the clock alive is the MATTER: with nothing left against
            # them (settled, lapsed, pardoned) there is nothing to abjure.
            _set_sanctuary(conn, cid, 0)
            continue
        if int(d_ord) - int(since) < SANCTUARY_DAYS:
            continue
        if is_player:
            _sanctuary_over_for_player(conn, cid, d_ord, events)
        else:
            abjure(conn, cid, d_ord, events)
        done += 1
    return done


def _sanctuary_over_for_player(conn, cid, d_ord, events):
    """Forty days: the church shelters the lord no longer, and the cry
    resumes. He is told (fixed narration); the hue is raised again on the
    matter that drove him in, so the next room refresh finds it live."""
    _set_sanctuary(conn, cid, -1)
    event_id = ""
    try:
        from db import justice_engine as je
        for k in je.open_cases(conn):
            if k.get("accused_id") == cid and k.get("event_id") \
                    and k["state"] in ("accused", "bound_over"):
                event_id = k["event_id"]
    except Exception:
        pass
    now = int(d_ord) * 1440
    try:
        from db import drama_engine as de
        now = max(now, int(de.now_abs(conn)))
    except Exception:
        pass
    fort = _fort_of_room(conn, _current_node(conn, cid)) or ""
    raise_hue(conn, cid, fort, event_id, "", now)
    if events is not None:
        events.append("The forty days of sanctuary are run. The sanctuary can "
                      "shelter you no longer, and the hue and cry rises "
                      "again.")


def tithing_fine(conn, absconder_cid, fort_id, now_min, events_out):
    """Frankpledge: when their man outruns the cry, the tithing pays.
    Deterministic h01 bucket of settlement commoners stands surety; the
    fine lands on the lord of the soke (keyed ledger entry when the lord
    is the player)."""
    from db import justice_engine as je
    d_ord = max(1, int(now_min) // 1440)
    lord_cid, lord_title, lord_is_player = je._soke_lord(conn, fort_id)
    if not lord_cid:
        return {"ok": False, "reason": "no lord holds this soke"}
    if lord_is_player and lord_title:
        je._fine_to_title(conn, lord_title, jm.TITHING_FINE,
                          f"tithing_{absconder_cid}_{d_ord}", d_ord,
                          "the tithing's fine — their man outran the cry")
    else:
        je._add_gold(conn, lord_cid, jm.TITHING_FINE)
    # By mouth, not a toast (2026-09-23): when the fine is the lord's own,
    # his steward brings him word of it (the ledger keeps the sum). Another
    # lord's soke is not his to hear of.
    if lord_is_player:
        try:
            from db import word
            word.send_word(
                conn, facts=[f"The tithing has answered for "
                             f"{word.tok(absconder_cid)}, who outran the hue "
                             f"and cry: ten shillings against their surety, "
                             f"into the lord's coffers."],
                subjects=[absconder_cid], origin_id=fort_id,
                scope=word.HOUSEHOLD, kind="tithing_fine",
                bearer=word.steward_of(conn, word.place_of(conn, fort_id)),
                at_minute=int(now_min))
        except Exception as exc:
            print(f"[crime] word of the tithing fine skipped: {exc}")
    return {"ok": True, "fine_d": jm.TITHING_FINE}


def _journal_feed(events_out, line):
    if events_out is not None:
        events_out.insert(0, line)


# ---------------------------------------------------------------------------
# The cutpurse
# ---------------------------------------------------------------------------

def _mark_is_shape(player_id, target_cid):
    """Is the mark a shape in the player's dark room (room lighting epic)?
    Then no line he reads may name them (code review B12). Main's own test,
    reached the mainref way; False headless."""
    try:
        import mainref
        M = mainref.live_main()
        # IDENTITY (doors WP4): a mark whose voice he knows is named.
        return bool(M is not None and M.identity_masked(player_id, target_cid))
    except Exception:
        return False


# Substantial unseen pickpocket lift -> victim discovers missing coin without telepathy
PICKPOCKET_LOSS_MIN_D = 24
PICKPOCKET_LOSS_FRAC = 0.25


def pickpocket(conn, player_id, target_cid, room_id, locations, now_min,
               events_out):
    """A hand into the mark's scrip. The coin moves on the ATTEMPT (the
    lift is quick); being felt or being seen is what costs — the mark's
    own keyed notice roll, then every bystander's glance."""
    is_player = _is_player(conn, player_id)
    mark = _char(conn, target_cid)
    if not mark:
        return {"ok": False, "reason": "no such soul within reach"}
    shape = _mark_is_shape(player_id, target_cid) if is_player else False
    if mark["gold"] <= 0:
        _whose = "Their" if shape else f"{mark['name']}'s"
        return {"ok": False,
                "reason": f"{_whose} purse hangs slack — "
                          f"nothing worth the risk"}
    # Under cover of the DARK (room lighting epic): civil dusk to civil dawn
    # for this date, not a fixed ten o'clock.
    import world_clock
    at_night = world_clock.is_dark_at(int(now_min))
    sneaking = False
    try:
        sneaking = sneak_state.is_sneaking(conn, player_id)
    except Exception:
        pass

    frac = jm.PICKPOCKET_FRAC_MIN + h01(
        f"cut|{player_id}|{target_cid}|{_bucket(now_min)}") \
        * jm.PICKPOCKET_FRAC_SPAN
    take = max(1, int(mark["gold"] * frac))
    purse.pay(conn, target_cid, take, to=(purse.CHAR, player_id),
              why="pickpocket")

    fort_id = _fort_of_room(conn, room_id)
    felt = h01(f"felt|{player_id}|{target_cid}|{_bucket(now_min)}") < \
        jm.pickpocket_notice_p(mark["traits"], sneaking, at_night)
    caught_ev = None
    if felt:
        observer = {"cid": target_cid, "name": mark["name"]}
        if shape:
            observer["shown_name"] = "Someone"  # the feed's who; see above
        try:
            caught_ev, _rec = sneak_state.catch_sneaker(
                conn, fort_id, player_id, "someone", observer, room_id,
                now_min, events_out, kind="stealing",
                item_id=f"purse_{target_cid}", locations=locations)
        except Exception as exc:
            print(f"[crime] mark-notice mint skipped: {exc}")
    if not caught_ev:
        # The mark felt nothing — only other eyes around the room still glance.
        try:
            _byst = {k: v for k, v in (locations or {}).items() if k != target_cid}
            caught_ev = sneak_state.theft_witness_check(
                conn, fort_id, _byst, player_id, room_id,
                f"purse_{target_cid}", now_min, events_out)
        except Exception as exc:
            print(f"[crime] bystander glance skipped: {exc}")
    if not caught_ev and is_player:
        _whose = "their" if shape else f"{mark['name']}'s"
        _journal_feed(events_out, f"Your fingers close on {_whose} "
                                  f"purse-strings — and come away heavier. "
                                  f"Nobody stirs.")
    _pp_did, _noticed_loss = "", False
    try:
        from db import deeds as _dd_pp
        _pp_did = _dd_pp.live_id("theft", [player_id], int(now_min), room_id or "")
        if not caught_ev:
            _pp_did = _dd_pp.record(
                conn, "theft", player_id, victim_id=target_cid, place_id=room_id or "",
                fort_id=fort_id or "", minute=int(now_min), origin="play",
                ref_id=f"purse_{target_cid}", facts=[f"pence:{int(take)}"]) or ""
            if _pp_did:
                from db import case_trail as _ct_pp
                _rc = [c for c, r in (locations or {}).items() if r == room_id and c not in (player_id, target_cid)]
                _ok_c = (not sneaking) and len(_rc) >= 2
                _ct_pp.lay(conn, _pp_did, "cutpurse", place=fort_id or "", room=room_id or "", minute=int(now_min),
                           present=(_rc + [player_id, target_cid]) if _ok_c else [], keep=[player_id, target_cid] if _ok_c else [])
                if take >= PICKPOCKET_LOSS_MIN_D or (take >= 12 and frac >= PICKPOCKET_LOSS_FRAC):
                    _ts = " ".join(str(x).lower() for x in (mark["traits"] or []))
                    _pm = min(0.85, 0.40 + (0.25 if take >= 60 else 0.0) + (0.15 if frac >= PICKPOCKET_LOSS_FRAC else 0.0)
                              + (0.15 if any(k in _ts for k in ("greedy", "shrewd", "paranoi")) else 0.0))
                    if h01(f"miss|{player_id}|{target_cid}|{_bucket(now_min)}") < _pm:
                        _dd_pp.learn(conn, target_cid, _pp_did, "pieced_unknown", int(now_min), queue=False)
                        _noticed_loss = True
    except Exception as exc:
        print(f"[crime] unseen pickpocket deed skipped: {exc}")
    esc_fight, masked = False, False
    if felt:
        _asleep = False
        try:
            import datetime as _dt_pp
            _dk = _dt_pp.date.fromordinal(max(1, int(now_min) // 1440)).isoformat()
            _asleep = bool(sneak_state._observer_state(
                _member(conn, target_cid), (int(now_min) % 1440) // 60, _dk).get("asleep"))
        except Exception:
            _asleep = False
        if not _asleep:
            esc_fight = True
            masked = not bool(identifies_biter(
                conn, target_cid, player_id, room_id=room_id,
                now_min=now_min, brief_glance=True))
    return {"ok": True, "taken_d": take, "seen": bool(caught_ev),
            "felt": bool(felt), "escalate_fight": bool(esc_fight),
            "crime_kind": "theft" if esc_fight else "",
            "stake": "pickpocket" if esc_fight else "",
            "masked": bool(masked), "deed_id": _pp_did or "",
            "victim_noticed_loss": bool(_noticed_loss)}


# ---------------------------------------------------------------------------
# The picked lock
# ---------------------------------------------------------------------------

def pick_lock(conn, player_id, room_id, locations, now_min, events_out):
    """Work a barred door's lock. Worldgen has written lock_dc on the way
    in since the first towns rose — this verb finally spends it. Success
    is a timed grant (the door_locks pattern, live-only); failure is
    NOISE, and noise draws feet."""
    is_player = _is_player(conn, player_id)
    # A thrown bolt has no keyhole (The Stage M2): picking is for LOCKS.
    try:
        from db import door_state as _ds_overlay
        _from = locations.get(player_id) if locations else None
        if _from and _ds_overlay.bolted_against(conn, _from, room_id,
                                                int(now_min)):
            return {"ok": False,
                    "reason": "no lock to pick — it is barred, not locked"}
    except Exception:
        pass
    # THE DOOR LAW: a lock belongs to ONE door (door_locks.has_lock), and a
    # key-holder's unlocked lock is no lock at all. Asked of the door the
    # picker actually stands at when that is known; the room-wide read below
    # remains the dc (and the fallback when nobody says where he stands).
    _from_l = locations.get(player_id) if locations else None
    _pair = False
    if _from_l and _from_l != room_id:
        try:
            _g = door_locks._geo(conn, _from_l)
            _gt = door_locks._geo(conn, room_id)
            if (_g is not None and room_id in _g["nbrs"]) \
                    or (_gt is not None and _from_l in _gt["nbrs"]):
                if not door_locks.lock_engaged(conn, _from_l, room_id):
                    return {"ok": False, "reason": "that door is not locked"}
                _pair = True
        except Exception:
            pass
    if _pair:
        # The lock is stamped on one direction of the pair only — read it
        # either way, so a lock can be picked from inside the cell too.
        lk = _one(conn,
                  "MATCH (a:LocationNode {id: $fid})-[r:CONNECTS_TO]-"
                  "(b:LocationNode {id: $rid}) "
                  "WHERE coalesce(r.locked, false) "
                  "RETURN coalesce(r.lock_dc, 12) ORDER BY r.lock_dc "
                  "LIMIT 1", {"fid": _from_l, "rid": room_id})
    else:
        lk = _one(conn,
                  "MATCH (a:LocationNode)-[r:CONNECTS_TO]->"
                  "(b:LocationNode {id: $rid}) "
                  "WHERE coalesce(r.locked, false) "
                  "RETURN coalesce(r.lock_dc, 12) ORDER BY r.lock_dc "
                  "LIMIT 1", {"rid": room_id})
    if not lk:
        return {"ok": False, "reason": "that door is not locked"}
    dc = int(lk[0])
    t = _player_traits(conn, player_id)
    nimble = any(k in t for k in ("nimble", "athlet", "lithe", "quick"))
    clumsy = any(k in t for k in ("clumsy", "lame", "frail"))
    p = jm.lockpick_p(dc, nimble=nimble, clumsy=clumsy)
    opened = h01(f"pick|{player_id}|{room_id}|{_bucket(now_min)}") < p

    if opened:
        door_locks._grant(player_id, room_id, int(now_min))
        try:
            _r_row = door_locks._room_row(conn, room_id)
            _blob = (_r_row or {}).get("blob") or {}
            _owners = [c for c in (_blob.get("owner_cids") or []) if c]
            _own_room = (player_id in _owners)
            if not _own_room and _one(conn,
                                      "MATCH (c:Character {id: $cid})-[:SLEEPS_AT]->(r:LocationNode {id: $rid}) "
                                      "RETURN c.id ORDER BY c.id LIMIT 1",
                                      {"cid": player_id, "rid": room_id}):
                _own_room = True
            if not _own_room:
                from db import deeds
                _hb = deeds.record(conn, "housebreak", player_id,
                                   place_id=room_id,
                                   fort_id=_fort_of_room(conn, room_id) or "",
                                   minute=now_min)
                try:
                    # the eyes are in the room the picker STANDS in, never behind the door he is
                    # at (Neon/Carbon C3 diff review); `room` stays the door's room
                    if _hb:
                        from db import case_trail, eyeshot, key_deeds as _kd
                        # no known standing room (off-screen / on the road): the
                        # trail is still laid, with no eyes and no roster
                        _by = {w["cid"]: w for w in eyeshot.who_sees(
                            conn, _from_l, player_id, locations or {}, now_min,
                            include_player=True)
                            if w["cid"] != player_id and not w.get("asleep")} \
                            if _from_l else {}
                        _wit = []
                        _sneak = _kd.is_sneaking_now(conn, player_id)
                        if not _sneak and _from_l:
                            # a sneaker's catch roll is the sneak engine's own path
                            _wit = [(c, "saw" if _by[c].get("identifies") else "saw_unknown")
                                    for c in case_trail.pick(
                                        _hb, list(_by), _kd.trail_eye_chance(conn, _from_l, now_min),
                                        cap=2)]
                        case_trail.lay(conn, _hb, "pick_lock",
                                       place=_fort_of_room(conn, room_id) or "",
                                       room=room_id, minute=now_min,
                                       # a sneaker is never on the roster (it would name him)
                                       # (and no live roster at all: one naming
                                       # only the picker would spoil the case)
                                       present=(list(_by) + ([] if _sneak else [player_id]))
                                       if _from_l else [],
                                       keep=[] if (_sneak or not _from_l) else [player_id],
                                       means={"kind": "forced", "id": room_id}, witnesses=_wit)
                except Exception as _tx:
                    print(f"[crime] pick_lock trail skipped: {_tx}")
        except Exception as exc:
            print(f"[deeds] housebreak deed skipped: {exc}")
        if is_player:
            _journal_feed(events_out, "The lock gives with a small, guilty click. "
                                      "The way stands open — for a while.")
        return {"ok": True, "opened": True, "dc": dc}

    # The rattle: someone beyond the door (or next door) may come looking.
    fort_id = _fort_of_room(conn, room_id)
    heard = h01(f"rattle|{player_id}|{room_id}|{_bucket(now_min)}") < \
        jm.LOCK_NOISE_P
    if heard and fort_id:
        near = None
        try:
            adj = set(sneak_state._adjacent_rooms(conn, room_id)) | {room_id}
            for m in sneak_state.roster_for_rooms(conn, locations, adj):
                if m["cid"] != player_id:
                    near = m
                    break
        except Exception:
            near = None
        if near:
            try:
                sneak_state.catch_sneaker(
                    conn, fort_id, player_id, "someone", near, room_id,
                    now_min, events_out, kind="sneaking")
            except Exception as exc:
                print(f"[crime] rattle catch skipped: {exc}")
            return {"ok": True, "opened": False, "dc": dc, "heard": True}
    if is_player:
        _journal_feed(events_out, "The pick slips — metal on metal, loud in the "
                                  "quiet. The lock holds.")
    return {"ok": True, "opened": False, "dc": dc, "heard": bool(heard)}


# ---------------------------------------------------------------------------
# The blood-price (M4): murder — through the ONE kill gate, never around it
# ---------------------------------------------------------------------------

def _stamp_bloodstain(conn, actor_id, now_min):
    """Stamp fresh blood on worn garments (wardrobe Slice 1 hook, fail-soft)."""
    if not actor_id:
        return None
    try:
        from db import wardrobe as _wdr
        fn = getattr(_wdr, "stain_worn_garment", None)
        return fn(conn, actor_id, "blood", int(now_min)) if callable(fn) else None
    except Exception as exc:
        print(f"[crime] garment bloodstain skipped: {exc}")
        return None


def _catch_sneaker(conn, fort_id, actor_id, actor_name, obs, room_id,
                   now_min, events_out, *, kind, weapon=None, **kw):
    """Fail-soft wrapper passing `weapon` to sneak_state.catch_sneaker when supported."""
    if weapon is not None:
        try:
            return sneak_state.catch_sneaker(
                conn, fort_id, actor_id, actor_name, obs, room_id,
                now_min, events_out, kind=kind, weapon=weapon, **kw)
        except TypeError:
            pass
    return sneak_state.catch_sneaker(
        conn, fort_id, actor_id, actor_name, obs, room_id,
        now_min, events_out, kind=kind, **kw)


def _room_seers(conn, actor_id, target_id, room_id, locations, now_min, key):
    """Bystanders in `room_id` (player included) whose glance lands on the deed."""
    bystanders = [m for m in sneak_state.glance_roster(conn, locations, room_id)
                  if m["cid"] not in (actor_id, target_id)]
    pid = _player_id(conn)
    if pid and pid not in (actor_id, target_id) and (locations or {}).get(pid) == room_id \
            and not any(m["cid"] == pid for m in bystanders):
        bystanders.append(sneak_state._player_member(conn, pid))
    return _bite_seers(conn, actor_id, bystanders, room_id, now_min, key)


def murder(conn, player_id, target_cid, room_id, locations, now_min,
           events_out, blocked=None, weapon="blade", open_fight: bool = False):
    """Draw steel. The deed goes through death_engine.kill (the one gate);
    the TRUTH — who did it — is stored on the death event whether or not
    anyone saw (the poison-plot discipline). A witness to murder never
    looks away: the rumor clock starts at once and a stern soul raises
    the hue. Unwitnessed and unrecognized = the perfect crime: the body
    is found, the case mints against nobody."""
    from db import death_engine
    from db import justice_engine as je

    # ANY ACTOR (Crimes & Punishment C2b: NPC parity - the fighting and
    # assassination epics will call this for a soul's hand). The journal
    # lines below are the PLAYER'S eyes; an NPC's killing reaches the world
    # through the kill gate, the case and the hue, never his journal.
    is_player = _is_player(conn, player_id)
    mark = _char(conn, target_cid)
    if not mark:
        return {"ok": False, "reason": "no such soul within reach"}
    if (not is_player and _is_player(conn, target_cid)
            and weapon != "bite" and not open_fight):
        # The lord's death is game over (death_engine.kill): not a thing a
        # soul's hand may do until the epics that own it decide how.
        # Epic A (The Heir): an NPC vampire's killing bite may now kill the
        # player; Epic B (The Fight): open_fight=True lifts the seal for an
        # open fight; hidden killing stays sealed for epic C.
        return {"ok": False, "reason": "the lord is beyond a soul's blade "
                                       "until the fighting is built"}
    if blocked and target_cid in blocked:
        return {"ok": False,
                "reason": "not before the company — the scene holds "
                          "their life in it"}
    fort_id = _fort_of_room(conn, room_id)

    # the wolf's head (M5): an outlaw's blood is LAWFUL — no case, no
    # witness drama, no court will ask after it
    if je.is_outlawed(conn, target_cid):
        res = death_engine.kill(conn, target_cid, "slain_outlaw",
                                at_minute=int(now_min),
                                locations=locations,
                                events_out=events_out,
                                blocked=blocked or set(),
                                killer_cid=player_id)
        if res is None:
            return {"ok": False, "reason": "they are beyond your blade"}
        if res.get("deferred"):
            return {"ok": True, "deferred": True, "lawful": True}
        _stamp_bloodstain(conn, player_id, now_min)
        if is_player:
            _journal_feed(events_out,
                          f"The wolf's head falls. {mark['name']} stood "
                          f"outside the law; no court will ask after this "
                          f"blood.")
        return {"ok": True, "dead": target_cid, "lawful": True,
                "seen": False, "identified": False, "case_id": None}

    # the kin who will demand the blood-price — read BEFORE the blade
    # falls: the death itself severs marriages, and a post-mortem walk
    # would miss the widow
    kin_before = je.eldest_kin(conn, target_cid) or ""

    # every eye in the room gets its glance BEFORE the body falls
    witness_ev, witnessed_by, slay_seers, slay_ident = None, None, [], {}
    actor_name = (_char(conn, player_id) or {}).get("name") or "someone"
    try:
        slay_seers = _room_seers(conn, player_id, target_cid, room_id,
                                 locations, now_min, "slay")
        slay_ident = {o["cid"]: _identifies(
            conn, o["cid"], player_id, room_id=room_id, now_min=now_min,
            brief_glance=True) for o in slay_seers}
        slay_seers.sort(key=lambda o: not slay_ident.get(o["cid"]))
        for obs in slay_seers:
            ev, _rec = _catch_sneaker(
                conn, fort_id, player_id, actor_name, obs, room_id,
                now_min, events_out, kind="slaying",
                victim_id=target_cid, weapon=weapon)
            if ev and witness_ev is None:
                witness_ev, witnessed_by = ev, obs
            elif witness_ev and not obs.get("is_placeholder"):
                _eyewitness_line(conn, witness_ev, obs, player_id, actor_name,
                                 bool(slay_ident.get(obs["cid"])), room_id,
                                 now_min, kind="slaying", weapon=weapon)
    except Exception as exc:
        print(f"[crime] slaying witness pass skipped: {exc}")

    res = death_engine.kill(conn, target_cid, "slain",
                            at_minute=int(now_min), locations=locations,
                            events_out=events_out,
                            blocked=blocked or set(),
                            killer_cid=player_id)
    if res is None:
        return {"ok": False, "reason": "they are beyond your blade"}
    if res.get("deferred"):
        return {"ok": True, "deferred": True}
    _stamp_bloodstain(conn, player_id, now_min)

    # Stamp weapon='bite' onto the murder Deed and teach every witness beyond the first.
    try:
        from db import deeds as _dd_m
        _mdid = _dd_m.death_id(target_cid)
        if weapon == "bite":
            _mrow = _one(conn, "MATCH (d:Deed {id: $d}) RETURN coalesce(d.facts, '')",
                         {"d": _mdid})
            if _mrow is not None:
                _mf = [f for f in str(_mrow[0] or "").split(",") if f]
                if "bite" not in _mf:
                    _mf.append("bite")
                    conn.execute("MATCH (d:Deed {id: $d}) SET d.facts = $f",
                                 {"d": _mdid, "f": ",".join(_mf)})
        for obs in slay_seers:
            if witnessed_by and obs["cid"] == witnessed_by["cid"]:
                continue
            _dd_m.learn(conn, obs["cid"], _mdid,
                        "saw" if slay_ident.get(obs["cid"]) else "saw_unknown",
                        int(now_min))
    except Exception as exc:
        print(f"[crime] murder deed patch skipped: {exc}")

    # the TRUTH stays on the death event, seen or unseen
    identified = bool(witnessed_by and slay_ident.get(witnessed_by["cid"]))
    try:
        drow = _one(conn,
                    "MATCH (e:EventNode) WHERE e.template_key = "
                    "'death_slain' AND e.subject_id = $c "
                    "RETURN e.id, e.detail ORDER BY e.abs_minute DESC "
                    "LIMIT 1", {"c": target_cid})
        if drow:
            import json as _pj
            det = {}
            try:
                det = _pj.loads(drow[1] or "{}") or {}
            except Exception:
                det = {}
            det["true_cause"] = {"killer": player_id,
                                 "witnessed": bool(witness_ev),
                                 "identified": bool(identified),
                                 "minute": int(now_min)}
            if weapon == "bite":
                det["true_cause"]["means"] = "bite"
                det["means"] = "bite"
            conn.execute("MATCH (e:EventNode {id: $id}) "
                         "SET e.detail = $d",
                         {"id": drow[0], "d": _pj.dumps(det)})
            death_ev = drow[0]
        else:
            death_ev = f"slain_{target_cid}_{int(now_min)}"
    except Exception as exc:
        print(f"[crime] true-cause patch skipped: {exc}")
        death_ev = f"slain_{target_cid}_{int(now_min)}"

    # the case: a named killer answers in wergild before the shire; an
    # unknown one is a slaying the county remembers against nobody
    case_id = None
    try:
        case_id = je.mint_murder_case(
            conn, death_ev, player_id if identified else "",
            target_cid, fort_id or "", int(now_min),
            accuser=(witnessed_by or {}).get("cid", ""),
            kin=kin_before, room_id=room_id or "")
    except Exception as exc:
        print(f"[crime] murder case skipped: {exc}")

    if witness_ev:
        # nobody looks away from murder: the witness TALKS now, and a
        # stern soul raises the hue on the spot
        try:
            from db import drama_engine as de
            de._set_state(conn, {"id": witness_ev}, "rumor",
                          rumor_t0=int(now_min))
        except Exception:
            pass
        crier = next((o for o in slay_seers if o.get("role_key") in (
                "guard", "guard_sergeant", "marshal", "gaoler")
                or o.get("stern")), None)
        if crier:
            raise_hue(conn, player_id, fort_id or "", witness_ev,
                      crier["cid"], int(now_min))
            if is_player:
                _journal_feed(events_out,
                              "MURDER! The cry tears through the walls — "
                              "the hue is raised against you.")
    else:
        if is_player:
            _journal_feed(events_out,
                          f"{mark['name']} folds without a sound. "
                          f"No eye found your face.")
        # Unseen murder (player or NPC alike): open a real found_slain inquiry with
        # authentic proximity, bloodstain, and quarrel trail clues (zero truth oracle).
        _fs_case = ""
        try:
            from db import case_trail, deeds as _dd_c8, word as _w_c8
            _pl = (_w_c8.place_of(conn, room_id) if room_id else None) or fort_id or ""
            _prox = _murder_proximity(conn, room_id, locations, exclude=(target_cid,))
            _fs_case = case_trail.found_slain(
                conn, target_cid, player_id, place=_pl, room=room_id,
                county=_dd_c8.county_of_place(conn, _pl or room_id), minute=int(now_min),
                present=_prox, means="bite" if weapon == "bite" else "blade")
            if not _fs_case and is_player and weapon == "bite":
                case_trail.lay(conn, _dd_c8.death_id(target_cid), "found_slain",
                               place=_pl, room=room_id, minute=int(now_min),
                               means={"kind": "bite"})
            if _fs_case and not case_id:
                case_id = _fs_case
        except Exception as exc:
            print(f"[crime] found-slain skipped: {exc}")
    return {"ok": True, "dead": target_cid, "seen": bool(witness_ev),
            "identified": bool(identified), "case_id": case_id,
            "witnesses": [o["cid"] for o in slay_seers]}


def _murder_proximity(conn, room_id, locations, exclude=()):
    """Living souls in `room_id` plus adjacent keep rooms (chamber proximity, zero oracle)."""
    excl = set(exclude or ())
    out = [c for c, r in sorted((locations or {}).items()) if r == room_id and c and c not in excl]
    if room_id and len(out) < 3:
        try:
            adj = sorted({r[0] for r in _rows(conn, "MATCH (r:LocationNode {id: $rid})-[:CONNECTS_TO]-(a:LocationNode) WHERE a.type = 'Room' RETURN a.id ORDER BY a.id", {"rid": room_id}) if r[0]})
            if adj:
                aset = set(adj)
                out.extend(c for c, r in sorted((locations or {}).items()) if r in aset and c and c not in excl and c not in out)
                if len(out) < 3:
                    out.extend(r[0] for r in _rows(conn, "MATCH (c:Character)-[:LOCATED_IN]->(a:LocationNode) WHERE a.id IN $adj AND coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id", {"adj": adj}) if r[0] and r[0] not in excl and r[0] not in out)
        except Exception as exc:
            print(f"[crime] proximity scan skipped: {exc}")
    if not out: return []
    dead = {r[0] for r in _rows(conn, "MATCH (c:Character) WHERE c.id IN $ids AND coalesce(c.is_dead, false) = true RETURN c.id", {"ids": out})}
    return [c for c in out if c not in dead]


# ---------------------------------------------------------------------------
# Drawing steel ROLLS (the user, 2026-10-04) — the parley's own resolver
# ---------------------------------------------------------------------------

# The fear past which a mark who lived through the blade runs and cries the
# hue rather than standing to face the lord — the witness understudy's own
# look-away line (main.generate_witness_reaction: fear >= 25), and never on
# the lord's own ground (the hue law: no cry against the lord of the house
# under his own roof). The violence resolver has no "flight" band of its
# own; this is the one place the mark's feet are decided.
MURDER_FLIGHT_FEAR = 25


def murder_mark_asleep(conn, player_id, target_cid, room_id, now_min,
                       locations=None):
    """Is the mark ASLEEP — the throat the blade takes without a contest?
    bite_is_automatic's asleep test (challenge._mod_violence: the schedule
    oracle AND the body lying, read off the server's own stores) WITHOUT its
    "nobody else in the room awake" clause: a sleeping man does not fight
    back whoever else is watching. (Watchers still get their glance, inside
    murder().) Fail-soft False — an unknown sleeper is diced."""
    try:
        from db import challenge as _chal_m
        locations = _bite_locations(conn, room_id, locations)
        cards = ()
        try:
            from db import temp_traits_engine as _tte_m
            cards = {str(c.get("trait")) for c in
                     _tte_m.get_active_temp_traits(conn, target_cid,
                                                   int(now_min))}
        except Exception:
            cards = ()
        _m, parts, auto = _chal_m._mod_violence(
            conn, {"id": player_id}, {"id": target_cid},
            {"room": room_id, "locations": locations}, int(now_min), cards)
        return bool(auto) or any(p.get("name") == "target asleep"
                                 for p in parts or ())
    except Exception as exc:
        print(f"[crime] sleeper read skipped: {exc}")
        return False


def attempt_murder(conn, player_id, target_cid, room_id, locations, now_min,
                   events_out, *, blocked=None, m=None, salt="menu"):
    """The right-click Draw steel, ROLLED (the user, 2026-10-04): an AWAKE
    mark gets the same Violence dice the parley's Attempt > Violence > To
    kill rolls — challenge.attempt_verdict("violence", "kill") into
    challenge.roll_challenge, the one resolver — and what a band DID is the
    parley's own settle (parley_turn._settle_violence), never a second one.

      success          murder() above, unchanged (the witness glance, the
                       true cause, the case, the hue)
      partial_success  the mark lives with the grave wound the settle gives a
                       lethal stroke that lands short (health, fright, the
                       Wounded card)
      a failure        untouched; the settle's own memory — they know what
                       was tried (the sting of a full failure is inside
                       roll_challenge: violence is in challenge._HOSTILE)

    A SLEEPING mark (murder_mark_asleep) stays the automatic kill — murder()
    with no dice. An outlaw's blood stays lawful on a kill (murder()'s own
    branch); the dice still stand between the blade and an awake outlaw.

    NO CASE IS MINTED FOR A MARK WHO LIVES — the settle puts an 'assault'
    DEED on the book (Crimes & Punishment C4: record_assault), and a case
    comes only if someone presses it. The mark
    knows, and the caller opens the confrontation on the spot: `flight` says
    a fearful mark (MURDER_FLIGHT_FEAR) off the lord's own ground runs and
    raises the hue instead.

    `m` is the live main module (_settle_violence reads its location and
    mood stores); None asks mainref.

    -> murder()'s dict on a kill (plus band / roll / asleep), else
       {"ok": True, "alive": True, "dead": None, "band", "roll", "wounded",
        "contact", "flight", "fort", "own_castle"}; a refusal is murder()'s
       {"ok": False, "reason"}."""
    from db import challenge as _chal_k
    mark = _char(conn, target_cid)
    if not mark:
        return {"ok": False, "reason": "no such soul within reach"}
    if not _is_player(conn, player_id) and _is_player(conn, target_cid):
        # Any ACTOR may be named here (C2b), but a soul's hand on the lord is
        # the fight engine's (db/fight.py, an OPEN fight he can answer) — never
        # this path, whose asleep-and-alone branch is a hidden killing (sealed
        # for epic C). So no open_fight here (Epic B review).
        return {"ok": False, "reason": "the lord is beyond a soul's blade "
                                       "until the fighting is built"}
    if blocked and target_cid in blocked:
        return {"ok": False,
                "reason": "not before the company — the scene holds "
                          "their life in it"}
    locations = _bite_locations(conn, room_id, locations)
    if murder_mark_asleep(conn, player_id, target_cid, room_id, now_min,
                          locations=locations):
        res = dict(murder(conn, player_id, target_cid, room_id, locations,
                          now_min, events_out, blocked=blocked) or {})
        res.update(asleep=True, band="success", roll=None)
        print(f"[crime] draw steel on a sleeper ({target_cid}): no contest")
        return res
    cls = _chal_k.attempt_verdict("violence", "kill")
    actor = _dice_char(conn, player_id)
    target = _dice_char(conn, target_cid)
    ctx = {"now_abs": int(now_min), "salt": f"kill|{salt or ''}",
           "speaker_is_actor": False, "apply": True, "room": room_id,
           "locations": locations, "sess": None}
    rres = _chal_k.roll_challenge(conn, actor, target, "violence",
                                  cls["tier"], ctx=ctx)
    band = rres.get("band") or "full_failure"
    roll = None
    if not rres.get("auto_success"):
        roll = {"ctype": "violence", "tier": rres.get("tier"),
                "roll": rres.get("roll"), "mod": rres.get("mod"),
                "dc": rres.get("dc"), "band": band,
                "breakdown": list(rres.get("breakdown") or [])}
    print(f"[crime] draw steel: {actor.get('name')} at "
          f"{target.get('name')} ({cls['tier']}): "
          + ("automatic success" if rres.get("auto_success") else
             f"roll {rres.get('roll')}{int(rres.get('mod') or 0):+d} vs dc "
             f"{rres.get('dc')} -> {band}"))
    if band == "success":
        res = dict(murder(conn, player_id, target_cid, room_id, locations,
                          now_min, events_out, blocked=blocked) or {})
        res.update(asleep=False, band=band, roll=roll)
        return res
    # The mark lives: the parley's own settle decides what the blade did.
    vout = []
    try:
        import parley_turn as _pt_k
        if m is None:
            import mainref
            m = mainref.live_main()
        _pt_k._settle_violence(m, conn, actor, target, cls, rres, None,
                               "murder", now_min=int(now_min), out=vout)
    except Exception as exc:
        print(f"[crime] failed-kill settle skipped: {exc}")
    fort_id = _fort_of_room(conn, room_id)
    own_castle = False
    try:
        own_castle = bool(fort_id) and sneak_state._is_home_fort(
            conn, player_id, fort_id)
    except Exception:
        own_castle = False
    fear = 0
    try:
        fear = int(_chal_k._rel(conn, target_cid, player_id).get("fear")
                   or 0)
    except Exception:
        fear = 0
    flight = fear >= MURDER_FLIGHT_FEAR and not own_castle
    masked = not bool(identifies_biter(
        conn, target_cid, player_id, room_id=room_id,
        now_min=now_min, brief_glance=True))
    print(f"[crime] {mark['name']} lives ({band}); "
          f"{'flees, crying the hue' if flight else 'stands and confronts'}"
          f" (fear {fear}{', own ground' if own_castle else ''})")
    return {"ok": True, "alive": True, "dead": None, "band": band,
            "roll": roll, "wounded": band == "partial_success",
            "contact": (vout[0].get("contact") if vout else None),
            "flight": bool(flight), "fort": fort_id or "",
            "own_castle": bool(own_castle), "asleep": False,
            "escalate_fight": True, "crime_kind": "murder",
            "stake": "kill", "masked": bool(masked)}


# ---------------------------------------------------------------------------
# The bite (vampires V3/V5, R10, R15) — the ONE bite resolution
# ---------------------------------------------------------------------------

BITE_KINDS = ("drain", "kill", "turn")
BITE_DRAIN_THIRST = 70      # what a drain gives the biter (and takes from a
                            # vampire victim's own thirst)
BITE_TURN_THIRST = 40
SHARE_DONOR_COST = 35       # willing vampire-to-vampire blood share (lossy)
SHARE_RECIPIENT_GAIN = 30
SHARE_DONOR_FLOOR = 55      # donor refuses to share below this thirst level
BITE_HEALTH_COST = 15
BITE_HEALTH_FLOOR = 10      # parley_turn._WOUND_HEALTH_FLOOR: a drain is never
                            # itself a death — murder is the one death gate
BITE_DRAINED_MINUTES = 1440  # one day
BITE_WOUND_SOURCE = "bite"  # temp_traits_engine.NO_FATALITY_SOURCES exempts it
BITE_FACT_CLAIM = "Vampire"  # the KNOWS_FACT quote that names the secret
                             # (familiarity.disclosed_items shows it only so)

# ORCHESTRATOR TEXT (the words are the user's, 2026-09-29) — the Wounded
# card's detail on every bite.
BITE_WOUND_DETAIL = "a bite at the throat"

# ORCHESTRATOR TEXT — the victim's long_term memory, no LLM. Plain factual
# placeholders. {biter} is the biter's name, or how an unknowing victim would
# describe them.
BITE_MEMORY_AWAKE = {
    "drain": "{biter} set their teeth in my throat and drank from me. I "
             "lived, weak and cold, and I know now what they are.",
    "turn": "{biter} set their teeth in my throat and drank from me, and I "
            "woke with their thirst in me.",
}
BITE_MEMORY_ASLEEP = {
    "drain": "I woke weak and cold with a torn throat, and I do not know "
             "who did it.",
    "turn": "I woke with a torn throat and a thirst for blood that was "
            "never mine, and I do not know who did it.",
}
BITE_MEMORY_WILLING = "I gave {biter} my throat and let them drink from me."
# The BITER's own memory (the live run of 2026-09-29: a vampire that had fed
# had no memory of it, and went on as though starving). {victim} is the
# name the biter knows them by; {where} the room.
BITE_MEMORY_BITER = {
    "drain": "I fed on {victim} in the {where}, and left them living.",
    "turn": "I fed on {victim} in the {where}, and left my blood in them.",
    "kill": "I fed on {victim} in the {where} until there was nothing left.",
    "willing": "{victim} gave me their throat in the {where}, and I drank.",
}

# Feed narration (player-facing, not a soul's voice).
BITE_FEED_BITER = {
    "drain": "You drink from {name} until the thirst lets you go.",
    "turn": "You drink from {name} and leave your blood in them; they will "
            "wake as you are.",
}
BITE_FEED_VICTIM = "{biter} bites into your throat."
BITE_FEED_HUE = "The cry goes up against you."

# The Drained card (soul.TEMP_TRAIT_DESCRIPTIONS_YOU wires it): a day of
# blood lost.
DRAINED_DESC_YOU = ("Drained (You have lost blood: you are cold, pale and "
                    "light-headed, slow to rise and quick to tire.)")


def _bite_locations(conn, room_id, locations):
    """Who stands where. The live map when a caller hands it, else the live
    main's, else the graph's LOCATED_IN for this one room (headless)."""
    if locations is not None:
        return locations
    try:
        import mainref
        M = mainref.live_main()
        live = getattr(M, "character_locations", None) if M is not None \
            else None
        if live is not None:
            return live
    except Exception:
        pass
    try:
        return {r[0]: room_id for r in _rows(
            conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode "
                  "{id: $r}) RETURN c.id ORDER BY c.id", {"r": room_id})}
    except Exception:
        return {}


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def _member(conn, cid):
    """A roster-style member for one soul (the player's own shape for him)."""
    if _is_player(conn, cid):
        return sneak_state._player_member(conn, cid)
    got = sneak_state.roster_for_rooms(conn, {cid: "_"}, {"_"})
    return got[0] if got else {"cid": cid, "name": "someone",
                               "role_key": None, "traits": set()}


def _needs_call(fn, *args, **kwargs):
    """needs.<fn> by name (builder B's thirst). Missing = a warning."""
    try:
        from db import needs as _needs
        getattr(_needs, fn)(*args, **kwargs)
        return True
    except (ImportError, AttributeError) as exc:
        print(f"[bite] needs.{fn} unavailable: {exc}")
    except Exception as exc:
        print(f"[bite] needs.{fn} failed: {exc}")
    return False


def _bite_memory(conn, cid, about_cid, mid, summary, now_min):
    """One long_term line on the bitten — parley_turn._violence_memory's
    shape (deterministic id, ABOUT_CHARACTER when the biter is known)."""
    try:
        if _one(conn, "MATCH (m:MemoryNode {id: $id}) RETURN m.id",
                {"id": mid}):
            return
        import datetime as _dt
        day = _dt.date.fromordinal(max(1, int(now_min) // 1440))
        conn.execute(
            "CREATE (m:MemoryNode {id: $id, subjective_summary: $s, "
            "memory_type: 'long_term', current_date: $d, current_time: $t, "
            "importance: 9, emotional_resonance: 9, moments: '', deed_id: ''})",
            {"id": mid, "s": (summary or "").replace('"', "'")[:220],
             "d": day, "t": int(now_min) % 1440})
        conn.execute("MATCH (c:Character {id: $c}), (m:MemoryNode {id: $m}) "
                     "CREATE (c)-[:HAS_MEMORY]->(m)", {"c": cid, "m": mid})
        if about_cid:
            conn.execute("MATCH (m:MemoryNode {id: $m}), "
                         "(a:Character {id: $a}) "
                         "CREATE (m)-[:ABOUT_CHARACTER]->(a)",
                         {"m": mid, "a": about_cid})
    except Exception as exc:
        print(f"[bite] victim memory skipped: {exc}")


def _biter_memory(conn, biter_id, target_id, kind, room_id, now_min):
    """The BITER's own long_term line (no LLM) after a landed bite — the
    victim memory's shape (_bite_memory: idempotent id, HAS_MEMORY,
    ABOUT_CHARACTER when the biter knows who they fed on). BITE_MEMORY_BITER
    keyed by kind ("willing" for a willing bite); {victim} is the name the
    biter knows them by, else how they look; {where} the room's name."""
    try:
        text = BITE_MEMORY_BITER.get(kind)
        if not text:
            return
        from db import name_knowledge as _nk
        trow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                    {"id": target_id})
        known = bool(_nk.knows_name(conn, biter_id, target_id))
        victim = ((trow[0] if trow else None) or "someone") if known else \
            sneak_state.apparent_descriptor(conn, target_id)
        where = (sneak_state._room_facts(conn, room_id)[0] or "").strip()
        if where[:4].lower() == "the ":
            where = where[4:]           # "in the {where}", never "the The"
        _bite_memory(conn, biter_id, target_id if known else "",
                     f"mem_biter_{biter_id}_{target_id}_{int(now_min)}",
                     text.format(victim=victim, where=where or "dark"),
                     now_min)
    except Exception as exc:
        print(f"[bite] biter memory skipped: {exc}")


def _expose_vampire(conn, biter_id, knower_id, now_min, *, via="saw"):
    """The knower now knows the biter is a vampire: unified onto the vampire's
    `concealment` Deed (`KNOWS_DEED`, lazily minted if turned in play), while
    keeping `secret_store.known_to` and `KNOWS_FACT` updated as facade so
    handshake.knows_vampire, prompts, and DeedsPanel never drift apart."""
    if not knower_id or knower_id == biter_id:
        return False
    via = via if via in ("saw", "told", "confessed", "evidence") else "saw"
    deed_ok = False
    try:
        from db import deeds as _dd_v
        from db import vampire as _vamp
        crows = _rows(
            conn,
            "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
            "WHERE r.role = 'actor' AND d.kind = 'concealment' "
            "RETURN d.id, coalesce(d.ref_id, ''), coalesce(r.text, ''), "
            "coalesce(d.crime_key, ''), coalesce(d.county_id, '') ORDER BY d.id",
            {"c": biter_id})
        hit = next((r for r in crows if str(r[1] or "").strip().casefold() == "vampire"), None)
        county = _dd_v._home_county(conn, biter_id) or ""
        if hit:
            vamp_did, _ref, rtext, ckey, d_cty = hit
            if not (rtext or "").strip():
                _dd_v._set_words(conn, biter_id, vamp_did, _vamp.VAMPIRE_SECRET_TEXT, 0)
            if not (ckey or "").strip() and (d_cty or county):
                _dd_v._relaw(conn, vamp_did, d_cty or county)
        else:
            vamp_did = _dd_v.record(
                conn, "concealment", biter_id, county_id=county,
                minute=int(now_min), ongoing=True, ref_id=_vamp.VAMPIRE,
                origin="play",
                deed_id=_dd_v._secret_deed_id(biter_id, {"kind": _vamp.VAMPIRE}, 0))
            if vamp_did:
                _dd_v._set_words(conn, biter_id, vamp_did, _vamp.VAMPIRE_SECRET_TEXT, 0)
        if vamp_did:
            _dd_v.learn(conn, knower_id, vamp_did, via, int(now_min))
            deed_ok = True
    except Exception as exc:
        print(f"[bite] vampire deed exposure skipped: {exc}")
    ok = False
    try:
        from db import secret_store as _ss
        from db import vampire as _vamp
        ok = _ss.add_knower_and_write(
            conn, biter_id, _vamp.VAMPIRE, knower_id,
            text_if_missing=_vamp.VAMPIRE_SECRET_TEXT) is not None
    except Exception as exc:
        print(f"[bite] secret knower skipped: {exc}")
    try:
        from db import familiarity as _fam
        _fam.ensure_fact(conn, knower_id, biter_id, "hidden_trait",
                         via="witnessed" if via == "saw" else "told",
                         minute=int(now_min), claim=BITE_FACT_CLAIM)
    except Exception as exc:
        print(f"[bite] KNOWS_FACT skipped: {exc}")
    return bool(ok or deed_ok)


def _witness_identifies(conn, observer_cid, actor_cid, *, room_id=None,
                        now_min=None, brief_glance=False, escorted=False):
    try:
        return bool(sneak_state.witness_identifies(
            conn, observer_cid, actor_cid, room_id=room_id, now_min=now_min,
            brief_glance=brief_glance, escorted=escorted))
    except TypeError:
        return bool(sneak_state.witness_identifies(conn, observer_cid, actor_cid))


def _obscured_by_light_or_hood(conn, observer_cid, actor_cid, room_id,
                               now_min, brief_glance=False, escorted=False,
                               ambush_behind=False):
    if escorted or not room_id:
        return False
    try:
        lvl = sneak_state.room_level_for(
            conn, room_id, int(now_min or 0), observer_cid=observer_cid)
        if lvl in ("dark", "pitch"):
            return not bool(sneak_state._player_beacon(conn, actor_cid))
        if lvl == "dim" or ambush_behind:
            wh = getattr(sneak_state, "wears_hood", None)
            return bool(callable(wh) and wh(conn, actor_cid))
    except Exception:
        pass
    return False


def _identifies(conn, observer_cid, biter_id, *, room_id=None, now_min=None,
                brief_glance=False, escorted=False):
    """Does this witness know the biter's face (sneak_state.witness_identifies
    — catch_sneaker's own `identified` test)? Fails open as it does."""
    try:
        from db import name_knowledge as _nk_m
        if _nk_m.is_masked(observer_cid, biter_id):
            return False        # an unseen biter (V9): masked from them
        if _nk_m.voiced_known(observer_cid, biter_id):
            return True         # ...known since by the voice (V9)
    except Exception:
        pass
    try:
        return _witness_identifies(
            conn, observer_cid, biter_id, room_id=room_id, now_min=now_min,
            brief_glance=brief_glance, escorted=escorted)
    except Exception:
        return True


def identifies_biter(conn, victim_id, biter_id, *, unseen=None,
                     room_id=None, now_min=None, brief_glance=False,
                     escorted=False):
    """Does the BITTEN know who bit them (V9, plus darkness & hood symmetry)?
    The existing sight rules:
      * a mask on the pair -> no; voiced_known -> yes;
      * a biter hidden from them (`unseen`) -> no;
      * sneak_state.witness_identifies(..., room_id, now_min, brief_glance,
        escorted) -> honors pitch/dark/dim+hood symmetrically;
      * the PLAYER biter as this soul already sees him (perceived_player),
        only when not concealed by darkness or hood.
    Fail-soft False: when in doubt the victim does not know."""
    if not victim_id or not biter_id or victim_id == biter_id:
        return False
    try:
        from db import name_knowledge as _nk_i
        if _nk_i.is_masked(victim_id, biter_id):
            return False
        if _nk_i.voiced_known(victim_id, biter_id):
            return True         # known by the voice in the bite's own talk
    except Exception:
        pass
    if unseen is None:
        try:
            unseen = bool(sneak_state.hidden_from(conn, victim_id, biter_id))
        except Exception:
            unseen = False
    if unseen:
        return False
    try:
        if _witness_identifies(
                conn, victim_id, biter_id, room_id=room_id, now_min=now_min,
                brief_glance=brief_glance, escorted=escorted):
            return True
    except Exception:
        return False
    if _obscured_by_light_or_hood(conn, victim_id, biter_id, room_id, now_min,
                                  brief_glance=brief_glance, escorted=escorted):
        return False
    try:
        if _is_player(conn, biter_id):
            from db import name_knowledge as _nk_p
            return bool(_nk_p.perceived_player(
                conn, victim_id, {"id": biter_id, "name": ""}).get("known"))
    except Exception:
        return False
    return False


def _eyewitness_line(conn, ev_id, obs, biter_id, biter_name, known, room_id,
                     now_min, *, kind="biting", weapon=None):
    """The caught event's eyewitness memory for a bystander after the first
    (catch_sneaker mints one event per actor per minute, and writes the line
    for its first observer only). The same line, the same shape
    (drama_engine._witness_memory, id per witness); the actor named only for
    one who knows the face, the event's ABOUT only then."""
    try:
        from db import drama_engine as _de_ew
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.juiciness, "
                         "e.room_name", {"id": ev_id})
        spec = sneak_state._CAUGHT_KINDS.get(kind) or sneak_state._CAUGHT_KINDS["biting"]
        juicy = int(row[0]) if row and row[0] is not None else spec["j_home"]
        room_name = (row[1] if row else "") or ""
        a_name = biter_name if known else \
            sneak_state.apparent_descriptor(conn, biter_id)
        ev = {"id": ev_id, "abs_minute": int(now_min), "juiciness": juicy,
              "subject_id": biter_id if known else "", "target_id": "",
              "room_id": room_id}
        tmpl = ("I saw {a} at someone's throat in the {room}, draining the life out of them."
                if (kind == "slaying" and weapon == "bite") else spec["memory"])
        _de_ew._witness_memory(conn, ev, obs, tmpl.format(
            a=a_name, room=room_name or "corridors"))
    except Exception as exc:
        print(f"[bite] eyewitness line skipped for {obs.get('cid')}: {exc}")


def _bite_seers(conn, biter_id, bystanders, room_id, now_min, key):
    """Every bystander whose glance lands on the deed (murder's sight roll;
    `key` = 'slay' for a killing bite, so murder's own witness is always among
    these)."""
    seers = []
    hour = (int(now_min) % 1440) // 60
    day_key = ""
    try:
        import datetime as _dt
        day_key = _dt.date.fromordinal(max(1, int(now_min) // 1440)) \
            .isoformat()
    except Exception:
        pass
    traits = sneak_state._traits_of(conn, biter_id)
    for obs in sorted(bystanders, key=lambda m: m["cid"]):
        try:
            state = sneak_state._observer_state(obs, hour, day_key)
            p = sneak_state.sight_chance(
                state, traits, hour, entry=True,
                room_level=sneak_state.room_level_for(
                    conn, room_id, int(now_min), state, obs["cid"]))
            if h01(f"{key}|{obs['cid']}|{biter_id}|{now_min}") < p:
                seers.append(obs)
        except Exception as exc:
            print(f"[bite] glance skipped for {obs.get('cid')}: {exc}")
    return seers


def bite(conn, biter_id, target_id, kind, room_id, now_min, events_out,
         blocked=None, willing=False, locations=None, victim_asleep=None):
    """A vampire's bite — THE one resolution (player and NPC, parley, room
    menu, idle feed, the consensual offer). kind: drain | kill | turn.

    Forcing (the result's `kind` is the one that happened):
      * willing                      -> drain (R6)
      * the target is a vampire      -> drain; their thirst drops by what
                                        was taken
    Effects: drain -> biter thirst +70; an unwilling MORTAL victim loses 15
    health (floor 10) and is Drained for a day. kill -> biter thirst 100, the
    victim dies through `murder` (the ONE death gate — its own witnesses,
    hue and murder case). turn -> biter thirst +40, the victim through
    vampire.make_vampire(fresh=True). EVERY bite leaves the victim Wounded 3
    days, source 'bite' (R15). An unwilling bite is seen by the room's
    bystanders and the conscious victim (catch_sneaker 'biting'); each seer
    who KNOWS THE BITER'S FACE learns the Vampire secret (the rest remember
    the deed, not who), and a seen or victim-named bite is a 'bite' case —
    minted on a face-knowing witness when there is one. A willing bite
    exposes the secret to the partner only. The biter remembers every landed
    bite (BITE_MEMORY_BITER).

    `locations` / `victim_asleep` are optional: the live map and the schedule
    oracle answer when they are not given.

    Returns {"ok", "kind", "died", "turned", "witnesses", "reason", ...}.
    """
    from db import vampire as _vamp

    def _fail(reason, k=kind):
        return {"ok": False, "kind": k, "died": False, "turned": False,
                "witnesses": [], "reason": reason}

    if kind not in BITE_KINDS:
        return _fail("no such bite")
    if not biter_id or not target_id or biter_id == target_id:
        return _fail("no throat within reach")
    brow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                      "c.hidden_traits, coalesce(c.is_dead, false)",
                {"id": biter_id})
    trow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name, "
                      "c.hidden_traits, coalesce(c.is_dead, false)",
                {"id": target_id})
    if not brow or bool(brow[2]):
        return _fail("no such biter")
    if not trow or bool(trow[2]):
        return _fail("no such soul within reach")
    if not _vamp.is_vampire(brow[1]):
        return _fail("only a vampire can feed")
    biter_name = brow[0] or "someone"
    target_name = trow[0] or "someone"
    target_vampire = _vamp.is_vampire(trow[1])
    biter_is_player = _is_player(conn, biter_id)
    target_is_player = _is_player(conn, target_id)

    asked = kind
    reason = ""
    if willing:
        kind = "drain"
    if target_vampire:
        kind = "drain"
    if kind != asked and not reason:
        reason = f"{asked} forced to {kind}"

    locations = _bite_locations(conn, room_id, locations)
    from db import earshot as _ear_b    # (P1c review) a town street: the lord's earshot
    if locations.get(target_id) is not None \
            and not _ear_b.at_hand(room_id, target_id, locations):
        return _fail("they are not within reach", kind)
    if kind == "kill" and blocked and target_id in blocked:
        return _fail("not before the company — the scene holds their life "
                     "in it", kind)
    donor_lvl = None
    if target_vampire:
        try:
            from db import needs as _needs
            donor_lvl = _needs.thirst_level(conn, target_id, int(now_min))
        except Exception as exc:
            print(f"[bite] donor thirst read skipped: {exc}")
        if willing and (donor_lvl is None or donor_lvl < SHARE_DONOR_FLOOR):
            return _fail("not enough blood to spare", kind)
    fort_id = _fort_of_room(conn, room_id)

    # Awake or asleep — the schedule oracle's word unless the caller knows.
    if willing:
        victim_asleep = False  # a neck is offered awake
    elif victim_asleep is None:
        try:
            hour = (int(now_min) % 1440) // 60
            import datetime as _dt
            day_key = _dt.date.fromordinal(
                max(1, int(now_min) // 1440)).isoformat()
            victim_asleep = bool(sneak_state._observer_state(
                _member(conn, target_id), hour, day_key).get("asleep"))
        except Exception:
            victim_asleep = False
    awake = not victim_asleep

    # Every eye in the room glances BEFORE the deed (willing feeding included).
    seers = []
    try:
        seers = _room_seers(conn, biter_id, target_id, room_id, locations,
                            now_min, "slay" if kind == "kill" else "bite")
    except Exception as exc:
        print(f"[bite] witness pass skipped: {exc}")

    out = {"ok": True, "kind": kind, "died": False, "turned": False,
           "witnesses": [], "reason": reason, "willing": bool(willing),
           "asleep": bool(victim_asleep), "case_id": None, "seen": False}

    # --- KILL: through the one death gate, never around it ----------------
    if kind == "kill":
        mres = murder(conn, biter_id, target_id, room_id, locations,
                      now_min, events_out, blocked=blocked, weapon="bite")
        if not mres.get("ok"):
            return _fail(mres.get("reason") or "the bite did not land", kind)
        _needs_call("feed", conn, biter_id, 100, int(now_min), kind="kill")
        out["died"] = not mres.get("deferred")
        out["deferred"] = bool(mres.get("deferred"))
        out["case_id"] = mres.get("case_id")
        out["seen"] = bool(mres.get("seen"))
        # murder minted the event, the case and the hue; the bite adds only
        # what murder cannot know — that the killer is a vampire. Only a
        # seer who KNOWS the face learns WHOSE secret it is (as below).
        knew = []
        for obs in seers:
            if _identifies(conn, obs["cid"], biter_id, room_id=room_id,
                           now_min=now_min, brief_glance=True):
                _expose_vampire(conn, biter_id, obs["cid"], now_min, via="saw")
                knew.append(obs["cid"])
        out["witnesses"] = [o["cid"] for o in seers]
        out["knowers"] = knew
        _biter_memory(conn, biter_id, target_id, "kill", room_id, now_min)
        if out["deferred"]:
            try:
                from db import conditions as _cond_b
                _cond_b.add(conn, target_id, "wound", 1, int(now_min),
                            source=BITE_WOUND_SOURCE,
                            detail=BITE_WOUND_DETAIL,
                            by=biter_id, hp_cost=0)
            except Exception as exc:
                print(f"[bite] Wounded skipped: {exc}")
        print(f"[bite] {biter_id} KILLED {target_id} "
              f"(seen={out['seen']}, seers={len(seers)}, knew={len(knew)})")
        return out

    # Compute victim identification BEFORE make_vampire so turned_by / sire_cid
    # never leaks a masked, dark, or hooded biter's identity.
    known = False
    if awake:
        known = identifies_biter(
            conn, target_id, biter_id, room_id=room_id,
            now_min=now_min, brief_glance=not willing)

    # --- DRAIN / TURN --------------------------------------------------------
    if kind == "drain":
        if target_vampire and willing:
            _needs_call("feed", conn, target_id, -SHARE_DONOR_COST,
                        int(now_min), kind=kind)
            _needs_call("feed", conn, biter_id, SHARE_RECIPIENT_GAIN,
                        int(now_min), kind=kind)
        elif target_vampire:
            taken = (max(0, min(BITE_DRAIN_THIRST, int(donor_lvl)))
                     if donor_lvl is not None else BITE_DRAIN_THIRST)
            _needs_call("feed", conn, biter_id, taken, int(now_min),
                        kind=kind)
            _needs_call("feed", conn, target_id, -taken, int(now_min),
                        kind=kind)
        else:
            _needs_call("feed", conn, biter_id, BITE_DRAIN_THIRST, int(now_min),
                        kind=kind)
        if not target_vampire and not willing:
            try:
                conn.execute(
                    "MATCH (c:Character {id: $c}) SET c.health = "
                    "CASE WHEN coalesce(c.health, 100) - $cost < $fl THEN $fl "
                    "ELSE coalesce(c.health, 100) - $cost END",
                    {"c": target_id, "cost": BITE_HEALTH_COST,
                     "fl": BITE_HEALTH_FLOOR})
            except Exception as exc:
                print(f"[bite] health skipped: {exc}")
            try:
                from db import temp_traits_engine as _tte
                _tte.add_temp_trait(conn, target_id, "Drained",
                                    BITE_DRAINED_MINUTES, int(now_min),
                                    source=BITE_WOUND_SOURCE)
            except Exception as exc:
                print(f"[bite] Drained skipped: {exc}")
    else:  # turn
        _needs_call("feed", conn, biter_id, BITE_TURN_THIRST, int(now_min),
                    kind=kind)
        try:
            import inspect as _insp
            _know_sire = awake and known
            _mv_kw = {"fresh": True,
                      "turned_by": biter_name if _know_sire else None}
            _params = _insp.signature(_vamp.make_vampire).parameters
            _has_varkw = any(
                p.kind == _insp.Parameter.VAR_KEYWORD for p in _params.values())
            if "sire_cid" in _params or _has_varkw:
                _mv_kw["sire_cid"] = biter_id if _know_sire else None
            if "true_sire_cid" in _params or _has_varkw:
                _mv_kw["true_sire_cid"] = biter_id
            _vamp.make_vampire(conn, target_id, int(now_min), **_mv_kw)
            out["turned"] = True
        except Exception as exc:
            print(f"[bite] turning failed: {exc}")
        if out["turned"]:
            _expose_vampire(conn, target_id, biter_id, int(now_min), via="saw")

    if not willing:
        _stamp_bloodstain(conn, biter_id, now_min)

    # Light Sev-1 throat-mark on every bite except willing vampire-to-vampire
    # blood-sharing (no bedrest or combat penalty; still visible unless covered).
    if not (willing and target_vampire):
        try:
            from db import conditions as _cond_b
            _cond_b.add(conn, target_id, "wound", 1, int(now_min),
                        source=BITE_WOUND_SOURCE, detail=BITE_WOUND_DETAIL,
                        by=biter_id, hp_cost=0)
        except Exception as exc:
            print(f"[bite] Wounded skipped: {exc}")

    # The bitten remember (no LLM): awake names the biter if identified, asleep
    # wakes marked and knows nothing of who.
    who = biter_name if known else \
        sneak_state.apparent_descriptor(conn, biter_id)
    if willing:
        mem = BITE_MEMORY_WILLING.format(biter=who)
    elif awake:
        mem = BITE_MEMORY_AWAKE[kind].format(biter=who)
    else:
        mem = BITE_MEMORY_ASLEEP[kind]
    _bite_memory(conn, target_id, biter_id if (awake and known) else "",
                 f"mem_bite_{target_id}_{int(now_min)}", mem, now_min)
    # ...and so does the biter (every landed bite; "willing" for the offered
    # throat).
    _biter_memory(conn, biter_id, target_id, "willing" if willing else kind,
                  room_id, now_min)

    # The bite is a DEED (catalogue kind 'bite'): unwilling records a crime
    # deed with victim_id; willing records a secret non-crime deed with
    # partner_ids=[target_id] and facts=["willing", "secret"].
    bite_did = None
    try:
        from db import deeds as _deeds
        if willing:
            bite_did = _deeds.record(
                conn, "bite", biter_id, partner_ids=[target_id],
                place_id=room_id or "", minute=int(now_min),
                crime_key=None,
                facts=(["willing", "secret", "blood_share"]
                       if target_vampire else ["willing", "secret"]))
        else:
            bite_did = _deeds.record(
                conn, "bite", biter_id, victim_id=target_id,
                place_id=room_id or "", minute=int(now_min),
                facts=["turned"] if out["turned"] else [])
    except Exception as exc:
        print(f"[bite] bite deed skipped: {exc}")

    # --- who knows now -------------------------------------------------------
    if willing:
        # Partner + any bystanders who identify each vampire learn their
        # Vampire secret and the willing-bite deed; still NO case and NO hue.
        _expose_vampire(conn, biter_id, target_id, now_min, via="saw")
        if target_vampire:
            _expose_vampire(conn, target_id, biter_id, now_min, via="saw")
        unmasked = []
        for obs in seers:
            id_biter = _identifies(conn, obs["cid"], biter_id, room_id=room_id,
                                   now_min=now_min, brief_glance=True)
            if id_biter:
                _expose_vampire(conn, biter_id, obs["cid"], now_min, via="saw")
                unmasked.append(obs["cid"])
            if target_vampire and _identifies(
                    conn, obs["cid"], target_id, room_id=room_id,
                    now_min=now_min, brief_glance=True):
                _expose_vampire(conn, target_id, obs["cid"], now_min, via="saw")
            if bite_did:
                try:
                    _deeds.learn(conn, obs["cid"], bite_did,
                                 "saw" if id_biter else "saw_unknown",
                                 int(now_min))
                except Exception as exc:
                    print(f"[bite] willing witness deed skipped: {exc}")
        out["witnesses"] = [target_id] + [o["cid"] for o in seers]
        out["knowers"] = list(dict.fromkeys([target_id] + unmasked))
        out["seen"] = bool(seers)
    else:
        witnesses = list(seers)
        if awake:
            vm = dict(_member(conn, target_id))
            # The victim's memory is the bite's own line above; the caught
            # event's generic eyewitness line is for bystanders. catch_sneaker
            # writes it only for a non-placeholder observer.
            vm["is_placeholder"] = True
            vm["_victim"] = True
            witnesses.append(vm)
        # WHO KNOWS THE FACE (the live run of 2026-09-29: seven witnesses
        # learned the Vampire secret while the case was minted moot for want
        # of an identified biter). Only a witness who identifies the biter
        # learns WHOSE secret it is; the rest remember the deed, not who.
        # Those who know the face go first, so the caught event and the case
        # are minted on a witness who can name the biter when there is one —
        # the secret and the case agree.
        ident = {o["cid"]: _identifies(conn, o["cid"], biter_id,
                                       room_id=room_id, now_min=now_min,
                                       brief_glance=True)
                 for o in witnesses}
        if awake:
            ident[target_id] = known      # the victim's own sight (V9 mask)
        # The deed's eyewitnesses: one who could not tell the face knows only
        # that SOMEONE drank (saw_unknown) - never the biter's name.
        if bite_did:
            for obs in witnesses:
                try:
                    _deeds.learn(conn, obs["cid"], bite_did,
                                 "saw" if ident.get(obs["cid"]) else "saw_unknown",
                                 int(now_min))
                except Exception as exc:
                    print(f"[bite] witness of the deed skipped: {exc}")
        witnesses.sort(key=lambda o: not ident.get(o["cid"]))
        first_ev, first_obs = None, None
        for obs in witnesses:
            try:
                ev, _rec = sneak_state.catch_sneaker(
                    conn, fort_id, biter_id, biter_name, obs, room_id,
                    now_min, events_out, kind="biting")
            except Exception as exc:
                print(f"[bite] caught mint skipped: {exc}")
                ev = None
            if ev and first_ev is None:
                first_ev, first_obs = ev, obs
            elif first_ev and not obs.get("is_placeholder"):
                # catch_sneaker mints ONE event per biter per minute, so only
                # its first observer got the eyewitness line; every other
                # bystander remembers the same deed (named only if known).
                _eyewitness_line(conn, first_ev, obs, biter_id, biter_name,
                                 bool(ident.get(obs["cid"])), room_id,
                                 now_min)
            if ident.get(obs["cid"]):
                _expose_vampire(conn, biter_id, obs["cid"], now_min, via="saw")
        out["witnesses"] = [o["cid"] for o in witnesses]
        out["knowers"] = [o["cid"] for o in witnesses
                          if ident.get(o["cid"])]
        out["seen"] = bool(first_ev)
        if first_ev:
            identified = bool(ident.get(first_obs["cid"]))
            # The case — the doom book's one mint. Blood waits for the shire
            # (justice_engine._try_case); the shire's blood doom reads
            # detail.wergild/kin, so the bite's bot is seeded there, paid to
            # the victim, or a bite would be doomed at a full wergild.
            try:
                spec = jm.spec_or_none("bite")
                if spec is None:
                    print("[justice] refused to mint unknown crime 'bite'")
                    out["case_id"] = None
                else:
                    from db import justice_engine as je
                    out["case_id"] = je.mint_case(
                        conn, first_ev, "bite",
                        accused_id=biter_id if identified else "",
                        accuser_id=first_obs["cid"], victim_id=target_id,
                        fort_id=fort_id or "",
                        county_id=je.county_of(conn, fort_id, room_id=room_id or ""),
                        minted_minute=int(now_min),
                        detail={"identified": identified, "bite": kind,
                                "wergild": int(spec["bot"]),
                                "kin": target_id},
                        deed_id=bite_did or "")
            except Exception as exc:
                print(f"[bite] bite case skipped: {exc}")
            # nobody looks away from a drinking of blood: the witness talks
            # now, and a stern soul raises the hue (murder's rule)
            try:
                from db import drama_engine as de
                de._set_state(conn, {"id": first_ev}, "rumor",
                              rumor_t0=int(now_min))
            except Exception:
                pass
            if not first_obs.get("_victim") and (
                    first_obs.get("role_key") in (
                        "guard", "guard_sergeant", "marshal", "gaoler")
                    or first_obs.get("stern")):
                raise_hue(conn, biter_id, fort_id or "", first_ev,
                          first_obs["cid"], int(now_min))
                if biter_is_player:
                    _journal_feed(events_out, BITE_FEED_HUE)

    if biter_is_player:
        shown = "them" if _mark_is_shape(biter_id, target_id) else target_name
        _journal_feed(events_out, BITE_FEED_BITER[kind].format(name=shown))
    elif target_is_player and awake:
        _journal_feed(events_out, BITE_FEED_VICTIM.format(biter=who))
    print(f"[bite] {biter_id} -> {target_id}: {kind} (asked {asked}, "
          f"willing={bool(willing)}, asleep={bool(victim_asleep)}, "
          f"witnesses={len(out['witnesses'])}, "
          f"knew={len(out.get('knowers') or [])}, case={out['case_id']})")
    return out


# ---------------------------------------------------------------------------
# V9 — every unwilling bite ROLLS (plans/vampires.md V9, the user 2026-09-29)
# ---------------------------------------------------------------------------
# The dice are the parley Attempt's own: challenge.roll_challenge, ctype
# "bite", the stake's tier (BITE_STAKES — drain average / turn hard / kill
# very hard), the violence read of who is bitten and how they lie, the bite's
# own mods, and the sleeper with nobody awake an AUTOMATIC success. The band
# decides the effect, and `bite` above stays the ONE resolution of a bite
# that lands:
#   success          the chosen kind
#   partial success  a drain only (the teeth were in, but not for long)
#   partial failure  no bite: the victim remembers the attempt (named only
#   full failure     if they identify the biter), roll_challenge's hostile
#                    sting on a full failure (violence's own), and the biter
#                    is barred from any unwilling bite for a day
#                    (vampire.stamp_bite_failure).
# The player's parley Attempt settles through parley_turn._settle_bite (its
# failure half calls bite_missed below); every other route calls
# attempt_bite. Willing bites (offer_neck / ask_drink) never come here.

# ORCHESTRATOR TEXT — placeholder. The refusal while the failure cooldown
# stands ({h} whole hours left).
BITE_BARRED_REASON = "your last bite failed; you cannot try again for {h} hours"
# ORCHESTRATOR TEXT — placeholder. The refusal of the room menu's direct
# path when the throat can be parleyed (the client opens the parley).
BITE_NEEDS_PARLEY = "they are awake; it must be done face to face"

_DICE_FIELDS = ("c.name, c.health, c.military_strength, c.visible_traits, "
                "c.hidden_traits, c.physical_traits, c.stress, c.roles, "
                "c.gold")


def _dice_char(conn, cid):
    """The fields roll_challenge's might / violence / bite reads take, for a
    soul the caller holds no dict of (the idle engine, the room menu)."""
    rec = {"id": cid, "name": "someone"}
    try:
        row = _one(conn, f"MATCH (c:Character {{id: $id}}) RETURN "
                         f"{_DICE_FIELDS}", {"id": cid})
    except Exception:
        row = None
    if row:
        (rec["name"], rec["health"], rec["military_strength"],
         rec["visible_traits"], rec["hidden_traits"], rec["physical_traits"],
         rec["stress"], rec["roles"], rec["gold"]) = row
        rec["name"] = rec["name"] or "someone"
        for k in ("visible_traits", "hidden_traits", "physical_traits",
                  "roles"):
            rec[k] = list(rec.get(k) or [])
    return rec


def bite_barred_hours(conn, biter_id, now_min):
    """Legacy cooldown reader — 24h bite lockout retired (failed attempts
    now escalate into Stage-2 fight.py instead)."""
    return 0


def bite_missed(conn, biter_id, target_id, band, now_min, *, unseen=None,
                room_id=None):
    """A bite whose dice FAILED (partial or full failure): nothing is
    bitten. The one it was tried on remembers it — BITE_FAILED_MEMORY (a
    full failure) or BITE_MISSED_MEMORY (a partial one), parley_turn's own
    lines — naming the biter only when they identify them
    (identifies_biter), else as the eye saw them. No 24h lockout is stamped
    (callers escalate to Stage-2 fight.py). No case, no exposure: no blood
    was drawn.
    -> {"identified", "barred_until"}"""
    import parley_turn as _pt_bm
    known = identifies_biter(
        conn, target_id, biter_id, unseen=unseen, room_id=room_id,
        now_min=now_min, brief_glance=True)
    if known:
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                   {"id": biter_id})
        who = (row[0] if row else None) or "someone"
    else:
        who = sneak_state.apparent_descriptor(conn, biter_id)
    text = (_pt_bm.BITE_FAILED_MEMORY if band == "full_failure"
            else _pt_bm.BITE_MISSED_MEMORY).format(actor=who)
    _bite_memory(conn, target_id, biter_id if known else "",
                 f"mem_bite_{target_id}_{int(now_min)}", text, now_min)
    print(f"[bite] {biter_id} -> {target_id}: {band}, nothing bitten "
          f"(knew={bool(known)})")
    return {"identified": bool(known), "barred_until": None}


def bite_is_automatic(conn, biter_id, target_id, room_id, now_min,
                      locations=None):
    """Would a bite here be the AUTOMATIC success — the target asleep and
    nobody else in the room awake (challenge._mod_violence's `auto`, never
    on a vampire target: challenge._mod_bite)? The room menu's direct path
    is kept for that case only; anyone else is bitten in a parley."""
    try:
        from db import challenge as _chal_a
        locations = _bite_locations(conn, room_id, locations)
        actor = {"id": biter_id}
        target = {"id": target_id}
        cards = ()
        try:
            from db import temp_traits_engine as _tte_a
            cards = {str(c.get("trait")) for c in
                     _tte_a.get_active_temp_traits(conn, target_id,
                                                   int(now_min))}
        except Exception:
            cards = ()
        _m, parts, auto = _chal_a._mod_violence(
            conn, actor, target, {"room": room_id, "locations": locations},
            int(now_min), cards)
        if not auto:
            return False
        _bm, _bp, blocks = _chal_a._mod_bite(conn, actor, target, parts)
        return not blocks
    except Exception as exc:
        print(f"[bite] sleeper read skipped: {exc}")
        return False


def attempt_bite(conn, biter_id, target_id, kind, room_id, now_min,
                 events_out, *, blocked=None, locations=None,
                 victim_asleep=None, sess=None, salt="", apply_sting=True,
                 unseen=None):
    """An UNWILLING bite, rolled (V9) — the idle engine's feed (model-chosen,
    forced, the stalk's arrival), an NPC's in-parley `bite` act, and the room
    menu's sleeper path all come through here. The band decides (see the
    section note); a bite that lands is `bite` above, the ONE resolution.

    Refused before any dice while the biter's failure cooldown stands
    (`barred`, `hours`), or when the target is not in the room.
    `apply_sting` False keeps the hostile sting off the PLAYER (his feelings
    are his to play — _npc_attempt's own rule).

    -> {"ok" (a bite landed), "rolled", "barred", "hours", "band", "auto",
        "roll" (the wire's dice, None when automatic or not rolled), "kind"
        (what happened), "result" (bite()'s dict when one was asked for),
        "identified" (a miss: did the victim know who), "reason"}"""
    from db import challenge as _chal_ab
    kind = kind if kind in BITE_KINDS else "drain"
    out = {"ok": False, "rolled": False, "barred": False, "hours": 0,
           "band": None, "auto": False, "roll": None, "kind": kind,
           "result": None, "identified": None, "reason": "",
           "escalate_fight": False, "crime_kind": "", "stake": "",
           "masked": False}
    locations = _bite_locations(conn, room_id, locations)
    from db import earshot as _ear_ab   # (P1c review) a town street: the lord's earshot
    if not room_id or not _ear_ab.at_hand(room_id, target_id, locations):
        out["reason"] = "they are not within reach"
        return out
    cls = _chal_ab.attempt_verdict("bite", kind)
    actor = _dice_char(conn, biter_id)
    target = _dice_char(conn, target_id)
    ctx = {"now_abs": int(now_min), "salt": f"bite|{kind}|{salt or ''}",
           "speaker_is_actor": False, "apply": bool(apply_sting),
           "room": room_id, "locations": locations, "sess": sess}
    res = _chal_ab.roll_challenge(conn, actor, target, "bite", cls["tier"],
                                  ctx=ctx)
    band = res.get("band") or "full_failure"
    out.update(rolled=True, band=band, auto=bool(res.get("auto_success")))
    if not res.get("auto_success"):
        out["roll"] = {"ctype": "bite", "tier": res.get("tier"),
                       "roll": res.get("roll"), "mod": res.get("mod"),
                       "dc": res.get("dc"), "band": band,
                       "breakdown": list(res.get("breakdown") or [])}
    print(f"[bite] {actor.get('name')} tries to bite {target.get('name')} "
          f"({kind}, {cls['tier']}): "
          + ("automatic success (asleep, nobody awake)"
             if res.get("auto_success") else
             f"roll {res.get('roll')}{int(res.get('mod') or 0):+d} vs dc "
             f"{res.get('dc')} -> {band}"))
    if band in ("success", "partial_success"):
        asked = kind if band == "success" else "drain"
        bres = dict(bite(conn, biter_id, target_id, asked, room_id, now_min,
                         events_out, blocked=blocked, willing=False,
                         locations=locations,
                         victim_asleep=victim_asleep) or {})
        out.update(ok=bool(bres.get("ok")), result=bres,
                   kind=bres.get("kind") or asked,
                   reason=bres.get("reason") or "")
        return out
    miss = bite_missed(conn, biter_id, target_id, band, now_min,
                       unseen=unseen, room_id=room_id)
    esc = not bool(victim_asleep)
    out.update(identified=miss.get("identified"),
               reason="the bite did not land",
               escalate_fight=esc,
               crime_kind="bite" if esc else "",
               stake=kind if esc else "",
               masked=not bool(miss.get("identified")) if esc else False)
    return out


# ---------------------------------------------------------------------------
# The planted token
# ---------------------------------------------------------------------------

def plant_item(conn, player_id, item_id, target_cid, room_id, locations,
               now_min, events_out):
    """Slip a thing of yours into another soul's keeping. The TRUTH is
    stored on the item (planted_by — the poison-plot discipline); whatever
    court later reads the item reads a lie unless the truth surfaces.
    From outside, a hand slipping into a scrip looks like a hand in a
    scrip: the same glance dice as theft."""
    is_player = _is_player(conn, player_id)
    import json as _pj
    owned = _one(conn, "MATCH (c:Character {id: $c})-[:OWNS_ITEM]->"
                       "(i:ItemNode {id: $i}) RETURN i.name",
                 {"c": player_id, "i": item_id})
    if not owned:
        return {"ok": False, "reason": "you do not carry that"}
    mark = _char(conn, target_cid)
    if not mark:
        return {"ok": False, "reason": "no such soul within reach"}

    braw = _one(conn, "MATCH (i:ItemNode {id: $i}) RETURN i.blob",
                {"i": item_id})
    try:
        blob = _pj.loads(braw[0] or "{}") if braw else {}
    except Exception:
        blob = {}
    # A GARMENT may be planted only when it is CARRIED on the person and not
    # on the planter's back (clothes-values review decision 1): a coat in a
    # chest is not in your sleeve. Planting hands its carriage to the mark.
    from db import outfit_store as _ostore
    if _ostore.is_garment(blob):
        from db import wardrobe as _wardrobe
        if blob.get("kept") != _ostore.CARRIED or \
                item_id in _wardrobe.worn_item_ids(conn, player_id):
            return {"ok": False, "reason": "you do not carry that"}
        blob["carrier"] = target_cid
    blob["planted_by"] = player_id
    blob["planted_minute"] = int(now_min)
    try:
        conn.execute("MATCH (i:ItemNode {id: $i}) SET i.blob = $b",
                     {"i": item_id, "b": _pj.dumps(blob)})
    except Exception as exc:
        print(f"[crime] plant blob skipped (no blob column?): {exc}")

    conn.execute("MATCH (c:Character {id: $c})-[r:OWNS_ITEM]->"
                 "(i:ItemNode {id: $i}) DELETE r",
                 {"c": player_id, "i": item_id})
    conn.execute("MATCH (c:Character {id: $c}), (i:ItemNode {id: $i}) "
                 "CREATE (c)-[:OWNS_ITEM]->(i)",
                 {"c": target_cid, "i": item_id})

    fort_id = _fort_of_room(conn, room_id)
    caught_ev = None
    # THE MARK FEELS A PLANT TOO (action surfaces, 2026-10-04). Only the
    # bystanders' glance was rolled here; the pickpocket's own `felt` roll on
    # the MARK was never copied, and no comment recorded a reason — a gap.
    # The same probability and modifiers (justice_model.pickpocket_notice_p:
    # the mark's traits, the skulk, the dark), its own seed key. A felt hand
    # is caught as a hand in their scrip: the mark reads ATTEMPTED THEFT (the
    # catch names the purse, never what was left — they do not learn it),
    # and the item STAYS planted. The catch is the pickpocket's own: the
    # same catch_sneaker kind, the same witness-reaction / confront path.
    shape = _mark_is_shape(player_id, target_cid) if is_player else False
    import world_clock
    at_night = world_clock.is_dark_at(int(now_min))
    sneaking = False
    try:
        sneaking = sneak_state.is_sneaking(conn, player_id)
    except Exception:
        pass
    felt = h01(f"plant-felt|{player_id}|{target_cid}|{_bucket(now_min)}") <         jm.pickpocket_notice_p(mark["traits"], sneaking, at_night)
    if felt:
        observer = {"cid": target_cid, "name": mark["name"]}
        if shape:
            observer["shown_name"] = "Someone"  # see pickpocket
        try:
            caught_ev, _rec = sneak_state.catch_sneaker(
                conn, fort_id, player_id, "someone", observer, room_id,
                now_min, events_out, kind="stealing",
                item_id=f"purse_{target_cid}", locations=locations)
        except Exception as exc:
            print(f"[crime] plant mark-notice mint skipped: {exc}")
    if not caught_ev:
        try:
            caught_ev = sneak_state.theft_witness_check(
                conn, fort_id, locations, player_id, room_id, item_id,
                now_min, events_out)
        except Exception as exc:
            print(f"[crime] plant glance skipped: {exc}")
    if not caught_ev and is_player:
        _journal_feed(events_out, f"The {owned[0] or 'token'} leaves your "
                                  f"sleeve and settles among "
                                  f"{mark['name']}'s things. Nobody stirs.")
    return {"ok": True, "seen": bool(caught_ev), "felt": bool(felt)}
