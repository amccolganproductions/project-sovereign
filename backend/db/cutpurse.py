"""cutpurse.py - the cut purse on a market day or a fair day (Living Towns, night run 2026-11-12).

In the crowd on the town's street, on a market day or a day of the fair, now and then a STRANGER
(a fair stranger, or a soul of another place standing in the street: never a townsman) cuts a
townsman's purse. This module owns the RULE; the idle engine's town pump calls `step` once a tick
(one call site: idle_engine._pump_town, next to the town's eyes - the same pump that owns the
town's witness lane and the lord's location).

Nothing is stored here. Everything is a keyed die of (town, day, half-hour) and the world's own
stores:
  - THE COIN moves by purse.transfer victim -> thief (a real payee), a few pence to a shilling,
    never more than the victim carries (partial: the real limit is the purse, no constant cap on
    the world). Caught, the thief's holding of it goes back by purse.transfer to the victim.
  - THE DEED is the existing `theft` deed (deeds.record, id deed_cut_<town>_<ord>_<slot>: the
    id is the idempotence, so a restart or a second pulse never cuts twice). WHO SAW it is the
    deed's KNOWS_DEED edge: the crowd's eyes (a keyed die each, at most MAX_EYES), the market
    warden (the town's reeve, when he stands in the street), the lord if he stands in the street.
    The victim finds his loss LATER (a keyed delay, NOTICE_MIN..NOTICE_MIN+NOTICE_SPREAD minutes):
    `step` teaches him then ("saw" if he saw the face, "saw_unknown" if not) - that edge is the
    fact he holds, the one the talk prompts already read; no prompt text is added.
  - THE COURT: a victim who saw the face PRESSES it (deeds.press -> a case against the thief at
    this town: town_court's docket already hears a case done in the town). No second docket.
  - THE WARDEN: a thief whose face was seen, with the warden in the street, is caught on a keyed
    die: the case is minted by the warden, the stocks staged on the green (public_justice.stage:
    the existing spectacle, at noon on the next market day) and the case settled; the coin goes
    back. A thief not caught leaves with the coin when the strangers leave.
  - THE LORD sees it only if he stands in the street at that moment (a keyed die: he may look
    elsewhere): a fixed narration line to events_out and he is taught the deed ("saw"). A theft
    he did not see reaches him only by the court docket, a soul telling him in talk, or the
    stocks' own word. Never a toast.
THE LORD IS NEVER THE VICTIM in this slice (his COIN is never cut). His KEY RING is the one thing
taken from him, in its own slice (db/key_deeds.ring_cut, called from `step` on the same day, hour
and crowd gates; inn-arrival W2c). No theft off a market/fair day, in a storm, before 09:00
or after 16:30, or where the crowd is thin (CROWD_MIN souls in the street).
"""
import datetime
import zlib

HOUR_FROM, HOUR_TO = 9, 17          # the market's busy hours (a cut at the half-hour slot inside them)
SLOT_MIN = 30                       # one die a half hour, a town
P_SLOT = 0.20                       # ~2-3 a market day in a crowded town: rare
CROWD_MIN = 8                       # souls in the street for a crowd to hide a hand in
PURSE_MIN = 6                       # pence a townsman must carry to be worth cutting
TAKE_MIN, TAKE_MAX = 3, 12          # pence taken: a few pence to a shilling (capped by the purse)
SCAN_MAX = 30                       # souls asked "stranger? townsman?" for one cut (a bound on reads)
MAX_EYES = 3                        # crowd witnesses at most
P_EYE = 0.07                        # per soul of the crowd
P_WARDEN_EYE = 0.30                 # the warden is watching the stalls
P_LORD_EYE = 0.60                   # the lord in the street may look elsewhere
P_FACE = 0.35                       # the victim, finding it, knows whose hand it was
P_CATCH = 0.60                      # the warden, with a face seen, lays hold
NOTICE_MIN, NOTICE_SPREAD = 20, 100
LOOKBACK_SLOTS = 14                 # the victim notices within a few hours: look back this far

_DONE = {}                          # (sid, ord, slot) -> True: this slot's die was rolled this run
_CHECKED = {}                       # sid -> last abs minute `step` ran (one pass a quarter hour)
# (sid, ord, slot) -> True: the LORD'S RING die of this slot was rolled with him in the street.
# Its own latch, never _DONE's (FX-A): _DONE latches on the slot's first tick wherever he stands,
# so a lord indoors at 10:00 who stepped into the market at 10:01 was safe the whole half hour.
_RING_DONE = {}


def reset_memo():
    _DONE.clear()
    _CHECKED.clear()
    _RING_DONE.clear()


def _h01(key):
    return (zlib.crc32(str(key).encode("utf-8")) % 100_000) / 100_000.0


def _rows(conn, q, p=None):
    r = conn.execute(q, p or {})
    out = []
    while r.has_next():
        out.append(r.get_next())
    return out


def deed_id(sid, ord_, slot):
    return f"deed_cut_{sid}_{int(ord_)}_{int(slot)}"


def _is_stranger(conn, cid, sid, roles, noble):
    """A stranger to the town: a soul of good-standing NO (benign ordinary folk only, nobles, rulers,
    clergy, staying merchants are never cutpurses) and from elsewhere - a fair stranger, or a soul
    whose home place is another."""
    from db import town_fair
    if not town_fair._benign(roles, noble):
        return False
    v = town_fair.VISITING.get(cid)
    if v and v.get("sid") == sid:
        return True
    from db import post_engine
    home = post_engine.place_of_char(conn, cid)
    return bool(home) and home != sid


def _soul(conn, cid):
    r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN c.roles, coalesce(c.is_noble, false), c.name, "
                    "coalesce(c.is_dead, false)", {"c": cid})
    return r[0] if r else None


def _warden(conn, sid, locations):
    """The market warden standing in the street now: the town's reeve (the soul whose day is
    'Overseeing the market'), or None."""
    try:
        from db import reeves
        r = reeves.reeve_of(conn, sid, create=False)
    except Exception:
        return None
    if not r:
        return None
    loc = locations.get(r)
    if loc == sid:
        return r
    try:
        import move_engine
        return r if move_engine.on_grounds(loc, sid) else None
    except Exception:
        return None


def _wet(conn, sid, minute):
    try:
        from db import schedule_model as sm
        return sm._wet(conn, None, sid, minute)
    except Exception:
        return 0


def day_ok(conn, sid, g_date):
    """Is it a market day or a day of the fair? (the cheap day gate)"""
    from db import town_fair
    dk = town_fair.day_kind(conn, sid, g_date)
    return bool(dk["market"] or dk["fair"] is not None)


def _name(conn, cid):
    s = _soul(conn, cid)
    return (s[2] if s else None) or "a townsman"


def cut(conn, sid, thief, victim, take, minute, ord_, slot, locations, player_id, events_out):
    """Do the cut: the coin, the deed, the eyes, the warden's hand. Returns a dict (the probe reads
    it): {"deed", "took", "seen_by", "caught", "lord_saw"}, or None if the deed already stood or
    the coin did not move."""
    from db import deeds, purse
    did = deed_id(sid, ord_, slot)
    if deeds.get(conn, did):
        return None
    took = purse.transfer(conn, ("char", victim), ("char", thief), take,
                          f"cut purse {sid} {ord_}", partial=True)
    if took <= 0:
        return None
    rec = deeds.record(conn, "theft", thief, victim_id=victim, place_id=sid, fort_id=sid,
                       minute=minute, origin="market", deed_id=did,
                       facts=("purse",), text=f"{took} pence cut from a purse in the market crowd")
    if not rec:
        # the deed would not stand: give the coin back (no coin without its deed)
        purse.transfer(conn, ("char", thief), ("char", victim), took, "cut purse undone", partial=True)
        return None
    out = {"deed": did, "took": took, "seen_by": [], "caught": False, "lord_saw": False,
           "warden": None}
    # who saw it: the crowd's eyes, the warden, the lord
    try:
        import move_engine as _me_cp
    except Exception:
        _me_cp = None
    crowd = sorted(c for c, r in locations.items()
                   if (r == sid or (_me_cp is not None and _me_cp.on_grounds(r, sid)))
                   and c not in (thief, victim, player_id))
    eyes = []
    warden = _warden(conn, sid, locations)
    out["warden"] = warden
    for c in crowd:
        if len(eyes) >= MAX_EYES:
            break
        if c == warden:
            continue
        if _h01(f"{did}|eye|{c}") < P_EYE:
            eyes.append(c)
    if warden and _h01(f"{did}|wardeneye") < P_WARDEN_EYE:
        eyes.append(warden)
    for w in eyes:
        # the face is seen: they KNOW whose hand (a stranger's face, but a face)
        if deeds.learn(conn, w, did, "saw", minute, queue=False):
            out["seen_by"].append(w)
    if player_id and locations.get(player_id) == sid and _h01(f"{did}|lord") < P_LORD_EYE:
        out["lord_saw"] = True
        deeds.learn(conn, player_id, did, "saw", minute, queue=False)
        if events_out is not None:
            # fixed narration (not a soul's voice): the lord watched it happen
            events_out.append(f"In the press of the market, a stranger's hand slips to "
                              f"{_name(conn, victim)}'s belt and a purse is cut.")
    try:
        from db import case_trail
        case_trail.lay(conn, did, "cutpurse", place=sid, minute=minute,
                       present=[c for c, r in locations.items()
                                if r == sid or (_me_cp is not None and _me_cp.on_grounds(r, sid))],
                       keep=[thief, victim, *eyes,
                             *([player_id] if out["lord_saw"] else []),
                             *([warden] if warden and warden in eyes else [])])
    except Exception as exc:
        print(f"[cutpurse] trail skipped: {exc}")
    # the warden lays hold of a seen thief
    if warden and eyes:
        if _h01(f"{did}|catch") < P_CATCH:
            out["caught"] = _catch(conn, sid, did, warden, thief, victim, took, minute)
    return out


def _catch(conn, sid, did, warden, thief, victim, took, minute):
    """The warden takes the thief: coin back to the victim, the case minted by the warden and the
    stocks staged on the green (public_justice's own spectacle). True when the coin went back."""
    from db import deeds, purse
    back = purse.transfer(conn, ("char", thief), ("char", victim), took, f"cut purse returned {did}",
                          partial=True)
    deeds.learn(conn, victim, did, "told", minute, queue=False)
    try:
        # the warden knows the face before he presses (a crowd eye may have been the only one who
        # saw it): press needs a knower, and queue=False keeps an idle witness turn from being
        # queued for him
        deeds.learn(conn, warden, did, "saw", minute, queue=False)
        cid_case = deeds.press(conn, warden, did, minute)
        if cid_case:
            from db import justice_engine as je
            from db import public_justice as pj
            case = je.case_of(conn, cid_case)
            if case:
                # the WARDEN's is the doom (the town's own officer), not the county lord's: else
                # _judge_of falls to the lord, tell_lord (he knows his own dooms) says nothing and
                # the crowd's regard of the stocks lands on the player
                if case.get("detail_obj") is None:
                    case["detail_obj"] = {}
                case["detail_obj"]["judged_by"] = warden
                staged = pj.stage(conn, case, "stocks", minute, "moot")
                if staged:
                    je._settle(conn, case, "stocks", int(minute) // 1440, by="moot")
    except Exception as exc:
        print(f"[cutpurse] the stocks for {did} skipped: {exc}")
    return back > 0


def notice(conn, sid, now_min, ord_, locations):
    """The victims of today's cuts who have found their loss by now learn it: 'saw' when they saw
    the face, 'saw_unknown' when not; one who saw the face and was not made whole PRESSES it at the
    town court. Returns the count taught."""
    from db import deeds
    n = 0
    cur_slot = (int(now_min) % 1440) // SLOT_MIN
    for slot in range(max(0, cur_slot - LOOKBACK_SLOTS), cur_slot + 1):
        did = deed_id(sid, ord_, slot)
        if (sid, ord_, slot, "n") in _DONE:
            continue
        d = deeds.get(conn, did)
        if not d:
            continue
        victim = d.get("victim_id") or ""
        due = (slot * SLOT_MIN) + NOTICE_MIN + int(_h01(f"{did}|delay") * NOTICE_SPREAD)
        if (int(now_min) % 1440) < due:
            continue
        _DONE[(sid, ord_, slot, "n")] = True
        if not victim or deeds.via_of(conn, victim, did):
            continue
        face = _h01(f"{did}|face") < P_FACE
        if deeds.learn(conn, victim, did, "saw" if face else "saw_unknown", now_min, queue=False):
            n += 1
            if face:
                try:
                    deeds.press(conn, victim, did, now_min)
                except Exception as exc:
                    print(f"[cutpurse] {did} not pressed: {exc}")
    return n


def step(conn, sid, locations, player_id, now_min, events_out=None, g_date=None):
    """Once a tick: let the victims of earlier cuts find their loss, and roll this half-hour's die.
    Cheap when it is not a market or fair day (one memoised day read). Returns the cut dict or None."""
    now_min = int(now_min)
    if g_date is None:
        g_date = datetime.date.fromordinal(max(1, now_min // 1440))
    if not day_ok(conn, sid, g_date):
        return None
    ord_ = g_date.toordinal()
    minute_of_day = now_min % 1440
    try:
        notice(conn, sid, now_min, ord_, locations or {})
    except Exception as exc:
        print(f"[cutpurse] noticing skipped: {exc}")
    if not (HOUR_FROM * 60 <= minute_of_day < HOUR_TO * 60):
        return None
    slot = minute_of_day // SLOT_MIN
    # THE LORD'S RING (inn-arrival W2c): the slice in which he IS the victim - his key ring, never
    # his coin, on its own keyed die (db/key_deeds.ring_cut: he stands in the crowd, no retinue at
    # his side). He is not told; he finds it gone when he next reaches for a key. Latched by
    # _RING_DONE only once he STANDS IN THE STREET (FX-A): indoors the slot is still open to him.
    if player_id and (locations or {}).get(player_id) == sid \
            and (sid, ord_, slot) not in _RING_DONE:
        _RING_DONE[(sid, ord_, slot)] = True
        try:
            from db import key_deeds
            key_deeds.ring_cut(conn, sid, locations or {}, player_id, now_min, ord_, slot)
        except Exception as exc:
            print(f"[cutpurse] the ring slice skipped: {exc}")
        try:
            from db import book_espionage
            book_espionage.cutpurse_book_lift(conn, sid, locations or {}, player_id, now_min, ord_, slot)
        except Exception as exc:
            print(f"[cutpurse] the book slice skipped: {exc}")
    if (sid, ord_, slot) in _DONE:
        return None
    _DONE[(sid, ord_, slot)] = True
    key = f"cut|{sid}|{ord_}|{slot}"
    if _h01(key) >= P_SLOT:
        return None
    if _wet(conn, sid, minute_of_day) >= 2:
        return None
    locations = locations or {}
    try:
        import move_engine as _me_cp
    except Exception:
        _me_cp = None
    crowd = sorted(c for c, r in locations.items()
                   if (r == sid or (_me_cp is not None and _me_cp.on_grounds(r, sid)))
                   and c != player_id)
    if len(crowd) < CROWD_MIN:
        return None
    ranked = sorted(crowd, key=lambda c: _h01(f"{key}|who|{c}"))[:SCAN_MAX]
    thief = None
    victim = None
    for c in ranked:
        s = _soul(conn, c)
        if not s or s[3]:
            continue
        if thief is None and _is_stranger(conn, c, sid, s[0], s[1]):
            thief = c
            continue
        if victim is None:
            from db import purse, town_fair
            if (not _is_stranger(conn, c, sid, s[0], s[1]) and town_fair._benign(s[0], s[1])
                    and purse.balance(conn, ("char", c)) >= PURSE_MIN):
                victim = c
        if thief and victim:
            break
    if not (thief and victim):
        return None
    from db import purse
    take = min(TAKE_MIN + int(_h01(f"{key}|take") * (TAKE_MAX - TAKE_MIN + 1)),
               purse.balance(conn, ("char", victim)))
    return cut(conn, sid, thief, victim, take, now_min, ord_, slot, locations, player_id, events_out)
