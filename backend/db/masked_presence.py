"""Who else is standing here that you know only by their livery.

THE PROBLEM THIS SOLVES
-----------------------
A castle room holds more bodies than it holds SHEETS. Common staff live as
LOD placeholders — a page, a handmaid, a physician — real souls in the graph
with a room, a duty and a wisp, but no enriched character sheet until someone
speaks to them. `/api/room` has always shown them: the player sees five
figures about the solar and can right-click any of them.

The dialogue prompt did not. `fetch_characters` and
`get_known_facts_about_others` both filter `is_placeholder = false`, so the
soul the player was talking to was told about the two or three MATERIALIZED
people in the room and nobody else. Ask a lady-in-waiting who is in the room
with her, and she would honestly answer "no one, my lord" while five servants
stood at her elbow — and her own handmaid was invisible to her until the
player happened to click on the girl and mint her a sheet.

So this module is the ONE door for "the bodies in this room you know only by
livery and work". The room payload and the dialogue prompt read the same
answer, which is the whole point: the player and the people he talks to must
be looking at the same room.

WHAT A MASKED PRESENCE IS NOT
-----------------------------
Not a dossier. No name, no age, no feelings, no memories — a placeholder has
none of those written yet, and minting them here would drag world-generation
into every dialogue turn. A masked presence is a descriptor and a duty: "a
handmaid, at the wash". That is exactly what an eye in the room gets.
"""

# The container roles every household soul carries. They say where someone
# belongs, never what they ARE — so a handmaid whose roles read
# ['Resident', 'Household', 'Handmaid'] must never be introduced as a
# "Resident" (she was, and the lady she served called her "a lady of this
# house" to the lord's face).
CONTAINER_ROLES = ("Resident", "Household", "Player", "Liege", "Shadow")


_UNSET = object()


_GENERIC_STATION_ROLES = frozenset({
    "courtier", "concubine", "commoner", "noble", "guest", "visitor",
    "paramour", "lover",
})


def _office_rank(role_str):
    """Return office precedence (smaller = higher office) or None if not an office."""
    low = str(role_str or "").strip().lower()
    if not low:
        return None
    if low == "regent":
        return -1
    try:
        from db import council_session as _cs
        best = None
        if set(low.replace("-", " ").split()) & _cs._court_clergy_words():
            best = 2
        for word, w in _cs.OFFICE_PRECEDENCE:
            if word in low and (best is None or w < best):
                best = w
        return best
    except Exception:
        return None


def station_role(roles, fallback="servant", *, title_tier=_UNSET, conn=None,
                 cid=None):
    """The role that says what a person IS — their station, not their bracket.

    Kuzu keeps roles in insertion order, and the container roles are written
    first, so `roles[0]` is almost always the useless one. Every consumer of
    a role list wants this instead.

    Ruler / King / Duke / Count are stamped when a title is taken and never
    removed when it is lost, so a deposed duke still carries them. The title
    answers (lieges.TITLE_ROLE_WORDS): pass `title_tier` (the soul's derived
    top tier, None for the landless; lieges.top_tiers_of batches it) and the
    title words are skipped unless he truly holds one. Without it, but with
    `conn` and `cid`, the tier is derived here (one query, only when the
    roles carry a title word). With neither the old behaviour stands, for
    callers that have not been taught yet.
    """
    held_title = True
    if title_tier is _UNSET and conn is not None and cid:
        from db import lieges as _lieges
        if any(r and str(r).strip().lower() in _lieges.TITLE_ROLE_WORDS
               for r in roles or []):
            title_tier = _lieges.top_tier_of(conn, cid)
    if title_tier is not _UNSET:
        held_title = title_tier is not None
    if not held_title:
        from db import lieges as _lieges
        roles = _lieges.strip_title_roles(roles)
    kept = [r for r in (roles or []) if r and r not in CONTAINER_ROLES]
    if not kept:
        return fallback
    if held_title:
        try:
            from db import lieges as _lieges
            for r in kept:
                if str(r).strip().lower() in _lieges.TITLE_ROLE_WORDS:
                    return r
        except Exception:
            pass
    best_office = None
    best_rank = None
    for r in kept:
        rk = _office_rank(r)
        if rk is not None and (best_rank is None or rk < best_rank):
            best_office, best_rank = r, rk
    if best_office is not None:
        return best_office
    for r in kept:
        if str(r).strip().lower() not in _GENERIC_STATION_ROLES:
            return r
    return kept[0]


def article_for(word):
    """"A page" / "An usher" — the indefinite article a descriptor needs."""
    return "An" if str(word or "")[:1].lower() in "aeiou" else "A"


def _clock(conn):
    """(day_key, hour) for the schedule lookup — one query, best effort."""
    try:
        res = conn.execute(
            "MATCH (g:GameState) RETURN g.current_date, g.current_time")
        if res.has_next():
            day, minute = res.get_next()
            return str(day), ((minute if minute is not None else 480) // 60) % 24
    except Exception:
        pass
    return None, 8


def masked_in_room(conn, room_id, character_locations, sneak_hidden=None,
                   limit=8, ids=None):
    """The placeholder souls standing in `room_id`, as the eye sees them.

    `character_locations` is main's live position map — the ids come from
    memory (no query at all), and one bounded query fetches their roles.
    `sneak_hidden(cid)` may veto anyone the viewer cannot see. `ids`: only
    these (a town street's earshot, db/earshot; None = the whole room) - wherever on the street
    they stand, the drawn castle's bailey included (main._ear_ids_in keeps only the street's).

    Returns [{cid, label, role, activity, stance}], stable order, capped.
    """
    if not room_id:
        return []
    here = [cid for cid, rm in list(character_locations.items())
            if (rm == room_id if ids is None else cid in ids)]
    if not here:
        return []
    rows = []
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_placeholder, false) = true "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, c.dob, c.gender, coalesce(c.is_noble, false)",
            {"ids": here})
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[masked] room scan skipped: {exc}")
        return []
    if not rows:
        return []

    from db.household_generator import role_key_of
    from db.schedule_model import castle_activity
    from db import name_knowledge as _nk
    from db import posture
    from db.ages import is_infant
    import datetime

    day_key, hour = _clock(conn)
    today = None
    if day_key:
        try:
            today = datetime.date.fromisoformat(str(day_key)[:10])
        except Exception:
            today = None

    try:
        from db import drama_engine as _de_pre
        _mp_now = int(_de_pre.now_abs(conn))
    except Exception:
        _mp_now = 0

    out = []
    for cid, roles, dob, gender, is_noble in sorted(rows, key=lambda r: r[0]):
        age = None
        if today and dob:
            try:
                d_val = dob if isinstance(dob, datetime.date) else datetime.date.fromisoformat(str(dob)[:10])
                age = today.year - d_val.year - ((today.month, today.day) < (d_val.month, d_val.day))
                if is_infant(age):
                    continue
            except Exception:
                age = None
        if sneak_hidden is not None:
            try:
                if sneak_hidden(cid):
                    continue
            except Exception:
                pass
        role = station_role(roles or [])
        activity = None
        # A STANDING ORDER SPEAKS FIRST. Off her rota — by her own word or her
        # lord's — the schedule's answer about her is simply untrue, and this
        # is the one door two surfaces read: the wisp the player sees and the
        # line the dialogue prompt states as fact. A cook biding in the chapel
        # must not mime turning a spit, and nobody must be TOLD she is.
        off_rota = False
        try:
            from db import order_engine as _oe_mp
            from db import drama_engine as _de_mp
            activity = _oe_mp.activity_line(conn, cid, _de_mp.now_abs(conn))
            off_rota = bool(activity)
        except Exception:
            activity = None
        key = role_key_of(roles or [])
        if not off_rota and key:
            try:
                _, activity = castle_activity(key, cid, day_key, hour)
            except Exception:
                activity = None
            # A servant on her HALF-DAY (db/outings.py) - at her kin's table in town, or off duty
            # in the keep - is not at her post: the label says so (and the prompt states it as fact).
            if _mp_now >= 1440:
                try:
                    from db import outings as _out_mp
                    if key in _out_mp.OUTING_SERVANT_KEYS:
                        _lab = _out_mp.activity_now(
                            conn, cid, datetime.date.fromordinal(_mp_now // 1440),
                            _mp_now % 1440)
                        if _lab:
                            activity = _lab
                except Exception:
                    pass
        # A tavern's patron, seated here by the evening's keyed habit (Living
        # Inn C2): the cup in hand is what the eye sees, and posture reads it
        # as a seat. Memory only — db/venue_life keeps who it put where.
        patron_local = False
        if not off_rota:
            try:
                from db import venue_life as _vl_mp
                if _vl_mp.patron_in(cid, room_id):
                    # What the SCHEDULE says she is doing (resolve_schedule knows the dinner-hour
                    # and the evening cup both: "At table at <house>" / "An evening cup at
                    # <house>"); the generic word only when it cannot say.
                    activity = "At table" if 12 <= hour < 15 else "An evening cup"
                    try:
                        from db.schedule_model import resolve_schedule as _rs_mp
                        _sc_mp = _rs_mp(conn, cid, roles=roles) or {}
                        _act_mp = str(_sc_mp.get("activity") or "")
                        if _act_mp.startswith(("At table at ", "An evening cup at ")):
                            activity = _act_mp.split(" at ", 1)[0]
                    except Exception:
                        pass
                    # A patron with no station of their own (roles only
                    # "Resident") is a local come in for a cup, not "a
                    # servant" — the fallback is a castle word, and this label
                    # reaches the dialogue prompt as fact.
                    if station_role(roles or [], fallback=None) is None:
                        role = "local"
                        patron_local = True
            except Exception:
                pass
        if patron_local:
            label = f"{article_for(role)} {role.lower()}"
        else:
            # Age/sex/station-aware descriptor so un-roled household children read
            # "A boy"/"A girl" matching their dossier, never "A servant" (OI-2687).
            noble_adult = bool(is_noble) and (age is None or age >= 16)
            desc = _nk.stranger_descriptor(
                roles or [], gender=gender, age=age, is_noble=noble_adult)
            label = desc if desc and desc != "A stranger" else f"{article_for(role)} {role.lower()}"
        out.append({
            "cid": cid,
            "label": label,
            "role": role,
            "activity": activity,
            # No work stance for a body that is not at its work: posture is
            # read off the ACTIVITY, so an off-rota soul gets none.
            "stance": None if off_rota else posture.stance_for_activity(activity),
        })
        if len(out) >= limit:
            break
    return out


def attach_masked_figures(conn, masked_presences, day_ord=None):
    """Populate `figure` on unmet placeholder presence dicts in one batched read
    so ghost wisps reflect real age_bucket, sex, and height_cm (OI-2687).

    Accepts dicts keyed by `"id"` (room/preload payloads) or `"cid"` (raw
    `masked_in_room` rows), mutates in place, and returns `masked_presences`."""
    if not masked_presences:
        return masked_presences
    need = [m for m in masked_presences
            if isinstance(m, dict) and not m.get("figure") and (m.get("id") or m.get("cid"))]
    if not need:
        return masked_presences

    import datetime
    from db import physique as _phys

    today = None
    if isinstance(day_ord, datetime.date):
        today = day_ord
    elif day_ord is not None:
        try:
            today = datetime.date.fromordinal(int(day_ord))
        except Exception:
            today = None
    if today is None:
        day_key, _hour = _clock(conn)
        if day_key:
            try:
                today = datetime.date.fromisoformat(str(day_key)[:10])
            except Exception:
                today = None

    ids = list(dict.fromkeys(m.get("id") or m.get("cid") for m in need))
    by_id = {}
    try:
        try:
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, c.dob, c.gender, c.physical_traits, coalesce(c.physique, '')",
                {"ids": ids})
        except Exception:
            res = conn.execute(
                "MATCH (c:Character) WHERE c.id IN $ids "
                "RETURN c.id, c.dob, c.gender, c.physical_traits, ''",
                {"ids": ids})
        while res.has_next():
            cid, dob, gender, traits, raw_phys = res.get_next()
            age = _phys._age_of(dob, today) if dob and today else 30
            by_id[cid] = _phys.figure_of(
                _phys.get_physique(raw_phys), gender, age, list(traits or []))
    except Exception as exc:
        print(f"[masked] figure batch skipped: {exc}")
        return masked_presences

    for m in need:
        cid = m.get("id") or m.get("cid")
        if cid in by_id:
            m["figure"] = by_id[cid]
    return masked_presences


def prompt_lines(masked):
    """The roster lines for SECTION 2 — one short line each, no dossier."""
    return [f"  * {m['label']}"
            + (f", {str(m['activity']).lower()}" if m.get("activity") else "")
            for m in masked]


def body_phrases(masked, objects=None, bound=None):
    """The BODIES AROUND YOU entries — descriptor plus where the body is.

    Deliberately reuses posture's own phrasing, with the room's own
    furnishings, so a masked body reads in the same voice as a named one
    ("a page: standing at the long table").

    `bound` is the room's resolved pose map (db/pose_book.resolve_room), and
    it matters more here than anywhere else in the prompt. Without it every
    masked soul fell through to posture.physical_state against the same
    DEDUPED list of object names, so it resolved the same first match for all
    of them: five pages in a hall, every one of them "seated on the bench",
    none of them where their own wisp was standing. With it they each read
    their own furnishing, and each matches the screen.
    """
    from db import posture
    out = []
    for m in masked:
        try:
            b = (bound or {}).get(m.get("cid"))
            if b and b.get("furniture_name"):
                state = posture.state_for_pose(b, m.get("activity"))
            else:
                state = posture.physical_state(m.get("activity"), objects or [])
            phrase = state.get("phrase")
        except Exception:
            phrase = None
        # Mid-sentence in a semicolon list, so the article is lowercase —
        # "…Count Ralph: standing; a page: seated…", not "A page".
        label = m["label"][:1].lower() + m["label"][1:]
        out.append(f"{label}: {phrase or 'standing about the room'}")
    return out
