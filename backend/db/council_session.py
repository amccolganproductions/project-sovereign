"""
The council sits — who attends, who chairs, and when.

WHAT THIS IS
------------
`council_engine` mints officers and stops there: a roster, a `council_of`
column, and no meeting anywhere in the game. This is the institution — the
calendar, the cast, the chair, and the convening.

THE SHAPE, AND WHY
------------------
Modelled on `religion_ceremonies.seed_holy_day`, which is the one working
recurring-gathering in the codebase: a (weekday, hour) slot, a deterministic
event id, a beat pinned at an absolute minute, a named cast in
`detail['congregation']`, and consequences fired at expiry. Everything below
follows it deliberately rather than inventing a second way to gather people.

  * WEEKDAYS come from `date.weekday()` — the same convention as the holy
    service, so a council can be checked against the rite it must not collide
    with. (Three conventions coexist in this codebase: religion uses
    weekday(), market day uses toordinal() %% 7, war uses day_ord %% 7. They are
    offset from one another. This one is weekday(). Said out loud so the next
    person does not have to measure it.)
  * THE PLAYER IS NEVER CAST. Beats pin NPCs and DETECT the player — the same
    law religion_ceremonies and death_narrative both keep. He is expected, not
    scripted; if he does not come, the council sits without him.
  * "OF NOTE" IS RANK, NOT `is_noble`. council_engine._mint_officer creates
    officers with is_noble=False, so the one test that looks obvious would
    exclude the Chancellor, the Marshal, the Steward and the chaplain — the
    very people the meeting is for. drama_engine._load_roster already resolves
    a rank per soul; that is the honest signal.
"""
import json
import zlib

from db import ages
from db import council_engine
from db import drama_engine as de

# Mon / Wed, at nine, for two hours (Friday is the moot's). The block is a
# CONTAINER, not a target: a parley pays 1 game-minute per 60 words spoken
# (capped at 4 a turn), so two hours is far more talk than any council needs.
# Wrapping up early is the normal case, and the chair or the ruler may close it
# whenever the matter is settled.
COUNCIL_DAYS = (0, 2)
# The lord's moot sits in the council's old third slot (Crimes & Punishment,
# user 2026-10-10); a separate constant, never derived from COUNCIL_DAYS.
MOOT_DAYS = (4,)
COUNCIL_HOUR = 9
COUNCIL_DURATION_MIN = 120
# The shortest hold a late-sent councillor's summons is written for (order_engine
# floors every order at ten minutes anyway; named so settle_deferred reads true).
MIN_SUMMON_MIN = 10
# Summoned this long before the hour, so they WALK there rather than appearing.
CALL_LEAD_MIN = 30
# And the room is emptied of everyone who has no seat this long before it —
# asked for in as many words: "can you start clearing them out 10 minutes
# before the meeting is due to start?" It is also simply how a hall is made
# ready: the candles are trimmed and the servants withdraw BEFORE the lord and
# his council walk in, not while they are taking their seats.
CLEAR_LEAD_MIN = 10
# A SITTING THE LORD NEVER ATTENDS RISES WITHOUT HIM (user, 10-07: "cutoff after
# the hour"). The calendar mints the sitting and the table is called to it, but
# the lord is DETECTED, never cast - so a lord who never comes left the event
# 'scheduled' for ever, and nothing ever said the council had sat. The lord who
# comes within half an hour of the hour still finds the table sitting; past it,
# the table sits without him (sit_without_lord).
ABSENT_CUTOFF_MIN = 30
# ...MEASURED FROM THE HOUR, OR FROM THE CALL WHEN THE CALL CAME LATE (bug inbox
# 10-21 eve: a table called at 15:16 for 15:00 sat without the lord at 15:30,
# fourteen minutes after he was told). And a sitting he never came to, with him
# in the keep, now sits LIVE without him (open_without_lord); the mechanical
# close is kept for a lord away from the castle, a clock jump past the
# sitting's whole span, and a skip of a day or more. LONG_SKIP is raised by
# tick_engine.post_tick while such a skip runs (the Span has needs.SPAN_SUSPEND).
LONG_SKIP = {"on": False}
# An unattended sitting is TOLD - the councillors remember it, they go to tell
# the lord, a page brings word - only while it is recent. An older one (an old
# world's backlog of past sittings that were never closed) is closed silently:
# nobody remembers a Monday three weeks gone as news.
ABSENT_TELL_WINDOW_MIN = 720
# Sittings the table held without the lord inside a Span day step; span_engine
# drains this into the day's events (a plain fact line, not a voice).
SPAN_SAT_WITHOUT = []
# How the table's course is said, in the words the memories, the word to the
# lord and the account all share.
_VERDICT_WORDS = {"carried": "carried the matter",
                  "deferred": "put the matter off",
                  "rejected": "turned the matter down"}

# A SITTING SEEDED AFTER ITS OWN HOUR HAS GONE STILL SITS TODAY.
#
# A new world is born at 14:00 (population_engine: "mid-afternoon... a far
# better first sight of the world than sixty souls packed into one hall") on
# 1066-01-01, which is a Monday — a council day. The sitting was minted at
# 09:00 of that same Monday, five hours in the past, so `gathering()` never
# answered, the page's INTRO_COUNCIL_LINE never fired, and the opening
# council the whole epic exists for simply was not there: "he was supposed
# to tell me about the council meeting and take me there. That didn't
# happen." Asked about it, he knew nothing, because there was nothing.
#
# So a council whose hour is already past when it is SEEDED is pushed to the
# next whole hour that leaves room to summon and walk. Only ever at seeding
# — a sitting already on the calendar is never moved.
LATE_SEED_GRACE_MIN = 45    # summons (30) + a little air to be told and walk

# Ten seats. The bid prompt cards at most ten souls (MAX_BID_CARDS), and past
# that the uncarded silently pass — a councillor who cannot bid is a councillor
# who is not really at the table.
SEAT_CAP = 10
# No children at the board (ages.py is the one place for age lines).
ADULT_AGE = ages.ADULT_AGE

# Who takes the chair, in order of precedence. A seat may be vacant, its holder
# dead, or away travelling, so this walks down until someone answers; if no
# officer can, the highest-ranking soul present takes it.
CHAIR_ORDER = ("Chancellor", "Steward", "Marshal", "Spymaster")

_OF_NOTE_RANKS = ("family", "officer", "courtier")

# WHERE AN OFFICE STANDS AT THE BOARD. There are ten seats and a keep of this
# size has eighteen souls of rank, so SOMETHING decides who sits — and until
# now it was cid order, which is to say nothing at all. That put the Jester at
# the council table while a chaplain waited outside: "I don't think the jester
# should be a priority at all."
#
# Lower sits sooner.
#
#   0  The great offices of state. The meeting IS these four.
#   1  The garrison and the household's administration.
#   2  Counsel that is asked for: the soul of the county, its health, its law.
#   3  Blood and marriage (KIN_PRECEDENCE): parent, consort, heir, adult child,
#      sibling — ahead of minor offices and OFFICE_DEFAULT, behind the great
#      offices and the captain.
#   4  Minor court offices (antiquarian, astrologer, herald).
#   5  An office nobody wrote a rule for (OFFICE_DEFAULT).
#   6  Sinecures — offices of the HOUSEHOLD, not of the county.
#   9  The fool.
#
# ON THE TWO THE REPORT WASN'T SURE ABOUT: the Master of Hounds is a household
# sinecure and drops to 6 with the cupbearers. The CAPTAIN OF THE GUARD stays
# high, and this is a real disagreement rather than an oversight — he is the
# garrison, and the garrison is what a council mostly argues about. The first
# live sitting opened on "the garrison is under-strength, and the watch on the
# marches has grown slack"; the Captain answered it first and best ("The watch
# is thin, m'lord. The men are tired."). Take him out and the table debates the
# soldiery with no soldier at it.
# KEYWORDS, NOT WHOLE TITLES. The first pass matched role strings exactly and
# a live table showed what that costs: "Castle Chaplain" did not match the
# "Chaplain" entry, and "Chamberlain", "Castellan" and "Household Knight" had
# no entry at all — so four real offices all landed on the default together,
# by accident rather than by any judgement. Roles in this world are compound
# ("Court Volkhv", "Master of Hounds", "Captain of the Guard"); the office is a
# word inside the title, so that is what is read.
#
# KNIGHTS LEAVE THE TABLE (Knights II K5): a household knight is a sword in the
# hall, not a counsellor; he sits only if he holds a seated office (Marshal,
# Captain of the Guard, or any sworn council office) or is adult kin of the
# ruler.
OFFICE_PRECEDENCE = (
    ("chancellor", 0), ("steward", 0), ("marshal", 0), ("spymaster", 0),
    ("seneschal", 1), ("constable", 1), ("castellan", 1), ("chamberlain", 1),
    ("captain", 1),
    ("chaplain", 2), ("bishop", 2), ("priest", 2), ("volkhv", 2), ("godi", 2),
    ("master of works", 2), ("foreman", 2),
    ("physician", 2), ("advisor", 2), ("reeve", 2), ("bailiff", 2),
    ("antiquarian", 4), ("astrologer", 4), ("herald", 4),
    ("hound", 6), ("cupbearer", 6), ("taster", 6), ("falconer", 6),
    ("huntsman", 6), ("kennel", 6),
    ("musician", 7), ("swan", 7), ("executioner", 7),
    ("jester", 9), ("fool", 9),
)
KIN_PRECEDENCE = 3        # blood and marriage, ahead of minor offices and OFFICE_DEFAULT
OFFICE_DEFAULT = 5        # an office the table has no rule for

_COURT_CLERGY_WORDS = None


def _court_clergy_words():
    """The spiritual seat for EVERY faith: the last word of each faith's
    court clergy title in the catalog (Chaplain, Priest, Imam, Rabbi, Godi,
    Kam, Perfect, Volkhv, Priestess, Philosopher). (bug inbox 10-21: the
    hand list had no "kam", so the Tengri Court Kam fell to kin and lost her
    seat at SEAT_CAP.) Matched as WHOLE WORDS, not substrings, so a short
    word like "kam" can never fire inside an unrelated role."""
    global _COURT_CLERGY_WORDS
    if _COURT_CLERGY_WORDS is None:
        words = set()
        try:
            from db import religion_catalog as _rc
            for e in _rc.CATALOG.values():
                t = str((e.get("clergy") or {}).get("court") or "").strip().lower()
                if t:
                    words.add(t.split()[-1])
        except Exception:
            pass
        _COURT_CLERGY_WORDS = frozenset(words)
    return _COURT_CLERGY_WORDS


def precedence(roles, rank=None):
    """How early this soul takes a seat. The BEST office they hold wins."""
    best = None
    for r in (roles or []):
        low = str(r).strip().lower()
        if best is None or best > 2:
            if set(low.replace("-", " ").split()) & _court_clergy_words():
                best = 2
        for word, w in OFFICE_PRECEDENCE:
            if word in low and (best is None or w < best):
                best = w
    if best is not None:
        return best
    if str(rank or "").lower() == "family":
        return KIN_PRECEDENCE
    return OFFICE_DEFAULT


# A SOUL WITH NO SHEET CANNOT HOLD A COUNCIL SEAT.
#
# Placeholders are real people in the graph with names and offices, and they
# are invisible to the chat pipeline: `fetch_characters` filters them, so they
# are never carded, never bid and cannot speak. A live sitting proved it —
# precedence seated a placeholder Chamberlain, Castellan, Castle Chaplain and
# Household Knight, all four sat mute through twelve turns, and when the lord
# addressed one by name the chair answered "I believe no one by that name is
# seated at this table, m'lord". He was right. Meanwhile the lord's own
# enriched kin had been excused to make room for them.
#
# So castability is a tier ABOVE office — with one exception. The four great
# offices ARE the meeting; a freshly minted Chancellor is a placeholder until
# someone speaks to him (council_engine._mint_officer says so), and a council
# that dropped its own Chancellor for being new would be worse than one with a
# quiet seat. Everyone else earns their chair by being castable first.
GREAT_OFFICE_BAND = 0


def seat_tier(prec, is_placeholder):
    """0 = a great office, 1 = a soul who can speak, 2 = a soul who cannot."""
    if prec <= GREAT_OFFICE_BAND:
        return 0
    return 2 if is_placeholder else 1


def _one(conn, q, p=None):
    res = conn.execute(q, p or {})
    return res.get_next() if res.has_next() else None


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def the(room_name):
    """"the Council Hall" — never "the The Council Hall".

    Every room in the game is named as a proper noun ("The Council Hall", "The
    Great Hall"), and every sentence that mentions one wants an article in
    front of it. Interpolating the two produced "your council gathers in the
    The Council Hall this hour" in the page's own mouth, on the chip the lord
    clicks, and in the narration line when the sitting opens.
    """
    n = str(room_name or "").strip()
    return n[4:] if n[:4].lower() == "the " else n


def _player_id(conn):
    row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                     "RETURN c.id ORDER BY c.id LIMIT 1")
    return row[0] if row else None


def can_convene(conn, ruler_cid=None):
    """True when `ruler_cid` (default: the player) may convene and chair the
    council in person; False when under regency (a minor or held captive)."""
    cid = ruler_cid or _player_id(conn)
    if not cid:
        return False
    try:
        from db import regency
        if regency.under_regency(conn, cid):
            return False
        regency.end_if_over(conn, cid)
        return True
    except Exception:
        return True


def council_room(conn, fort_id):
    """(room_id, name) of this fort's council hall, or None."""
    try:
        import sys as _sys
        if _sys._getframe(1).f_code.co_name == "council_convene":
            if not can_convene(conn):
                from fastapi import HTTPException
                raise HTTPException(
                    status_code=409,
                    detail="Your regent holds the council.",
                )
    except Exception as _exc:
        if _exc.__class__.__name__ == "HTTPException":
            raise
    # castle grammar: many courts/stairs — a deep plan can hold a council
    # chamber AND a war room that both match; without ORDER BY the sitting
    # opened in whichever Kuzu happened to insert first, per world.
    row = _one(conn,
               "MATCH (f:LocationNode {id: $f})-[:CONTAINS]->(:LocationNode)"
               "-[:CONTAINS]->(r:LocationNode) WHERE r.type = 'Room' "
               "AND r.name =~ '.*[Cc]ouncil.*' "
               "RETURN r.id, r.name ORDER BY r.id LIMIT 1",
               {"f": fort_id})
    return (row[0], row[1]) if row else None


def is_council_day(day):
    """Does the council sit on this date? `day` is a datetime.date."""
    return day.weekday() in COUNCIL_DAYS


def sitting_abs(day):
    """The absolute minute this day's sitting opens."""
    return day.toordinal() * 1440 + COUNCIL_HOUR * 60


def event_id(fort_id, day):
    return f"evc_{fort_id}_{day.toordinal()}"


def _station(roles, rank=None, is_kin=False):
    """What a soul IS at this table — never the container role (roles[0] is
    'Resident').

    RANK IS THE FALLBACK, NOT 'servant'. A family-rank kinsman holds no office,
    so there is no station_role to find and masked_presence answers with its
    catch-all — which seated the lord's own brother and sister at his council
    labelled `servant`, in the very payload the client renders. Nobody who
    reaches this function is a servant: attendees() has already refused every
    rank but family, officer and courtier (plus the council's own sworn and
    the ruler's adult kin).
    """
    st = None
    try:
        from db.masked_presence import station_role
        st = station_role(roles or [])
    except Exception:
        st = (roles or [None])[-1]
    if st and str(st).strip().lower() not in ("servant", "resident", "someone"):
        return st
    if is_kin:
        return "of the lord's kin"
    return {"family": "of the lord's kin",
            "officer": "officer of the council",
            "courtier": "of the court"}.get(str(rank or "").lower(), "attendant")


def _away_cids(conn, fort_id=None):
    """Souls who cannot attend because they are not here — at war, or on the
    road, or abroad on a council errand (noble_travel.away_cids, Argon F6).
    Travellers are EXCUSED, by name, rather than silently missing. A guest
    residing in THIS hall is here, not away."""
    away = set()
    try:
        from db import war_engine
        away |= set(war_engine.away_cids(conn) or [])
    except Exception:
        pass
    try:
        from db import noble_travel
        away |= set(noble_travel.away_cids(conn, at_fort=fort_id) or [])
    except Exception as exc:
        print(f"[council] away souls unread: {exc}")
    return away


def _kin_of_ruler(conn, ruler_cid):
    """The ruler's living adult blood and marriage as {cid: sub_rank}.

    sub_rank:
      0 = parent (father / mother)
      1 = consort (spouse)
      2 = heir (heir_cid of the ruler's top title)
      3 = adult child
      4 = sibling
    Lowest sub_rank wins if a soul fits two (e.g. an adult child who is also
    the heir gets 2; a parent who is also the heir gets 0).

    Deliberately NOT `death_narrative._kin_of`, which is WIDOW_OF-based and is
    about the dead — the memory on that one says in as many words never to
    reuse it for living kin.

    Queries DIRECTED IS_PARENT_OF and IS_CHILD_OF (matching db/kin.py —
    undirected misses half the edges), plus MARRIED_TO and the top title's
    HEIR_TO. Filtered to living adults via db/ages.py. Returning a dict keeps
    `cid in _kin_seed` membership working.
    """
    raw = {}
    if not ruler_cid:
        return raw

    def _put(cid, sub_rank):
        if not cid or cid == ruler_cid:
            return
        if cid not in raw or sub_rank < raw[cid]:
            raw[cid] = sub_rank

    # 0 = parents (directed IS_PARENT_OF and IS_CHILD_OF, as in db/kin.py)
    for cypher in (
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}) "
            "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id",
            "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character) "
            "WHERE coalesce(p.is_dead, false) = false RETURN DISTINCT p.id"):
        try:
            res = conn.execute(cypher, {"id": ruler_cid})
            while res.has_next():
                _put(res.get_next()[0], 0)
        except Exception as exc:
            print(f"[council] parent kin lookup skipped: {exc}")

    # 1 = consort (spouse)
    try:
        res = conn.execute(
            "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
            "WHERE coalesce(b.is_dead, false) = false RETURN DISTINCT b.id",
            {"id": ruler_cid})
        while res.has_next():
            _put(res.get_next()[0], 1)
    except Exception as exc:
        print(f"[council] consort kin lookup skipped: {exc}")

    # 2 = heir of the ruler's top title
    try:
        from db import lieges
        top_tid = lieges.top_title(conn, ruler_cid)
    except Exception:
        top_tid = None
    try:
        heir_row = None
        if top_tid:
            heir_row = _one(
                conn,
                "MATCH (h:Character)-[r:HEIR_TO]->(t:TitleNode {id: $t}) "
                "WHERE coalesce(h.is_dead, false) = false AND h.id <> $id "
                "RETURN h.id ORDER BY r.line_of_succession, h.id LIMIT 1",
                {"t": top_tid, "id": ruler_cid})
        if not heir_row:
            heir_row = _one(
                conn,
                "MATCH (h:Character)-[r:HEIR_TO]->(t:TitleNode)"
                "<-[:HOLDS_TITLE]-(c:Character {id: $id}) "
                "WHERE coalesce(h.is_dead, false) = false AND h.id <> $id "
                "RETURN h.id ORDER BY r.line_of_succession, t.id, h.id LIMIT 1",
                {"id": ruler_cid})
        if heir_row and heir_row[0]:
            _put(heir_row[0], 2)
    except Exception as exc:
        print(f"[council] heir kin lookup skipped: {exc}")

    # 3 = children (directed IS_PARENT_OF and IS_CHILD_OF, as in db/kin.py)
    for cypher in (
            "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
            "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id",
            "MATCH (k:Character)-[:IS_CHILD_OF]->(p:Character {id: $id}) "
            "WHERE coalesce(k.is_dead, false) = false RETURN DISTINCT k.id"):
        try:
            res = conn.execute(cypher, {"id": ruler_cid})
            while res.has_next():
                _put(res.get_next()[0], 3)
        except Exception as exc:
            print(f"[council] child kin lookup skipped: {exc}")

    # 4 = siblings (shared parent via directed IS_PARENT_OF / IS_CHILD_OF, as in db/kin.py)
    for cypher in (
            "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character {id: $id}), "
            "(p)-[:IS_PARENT_OF]->(s:Character) "
            "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id",
            "MATCH (c:Character {id: $id})-[:IS_CHILD_OF]->(p:Character)"
            "<-[:IS_CHILD_OF]-(s:Character) "
            "WHERE coalesce(s.is_dead, false) = false RETURN DISTINCT s.id"):
        try:
            res = conn.execute(cypher, {"id": ruler_cid})
            while res.has_next():
                _put(res.get_next()[0], 4)
        except Exception as exc:
            print(f"[council] sibling kin lookup skipped: {exc}")

    if not raw:
        return {}

    # Adults only (db/ages.py is the one place for age lines).
    try:
        g_date, _ = de.game_clock(conn)
    except Exception:
        g_date = None
    if g_date is None:
        import datetime as _dt
        g_date = _dt.date(1066, 1, 1)
    kin = {}
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.dob",
            {"ids": sorted(raw)})
        while res.has_next():
            cid, dob = res.get_next()
            if not dob:
                continue
            age = (g_date.year - dob.year
                   - ((g_date.month, g_date.day) < (dob.month, dob.day)))
            if ages.is_minor(age):
                continue
            kin[cid] = raw[cid]
    except Exception as exc:
        print(f"[council] kin age filter skipped: {exc}")
    return kin


def _barred_cids(conn, cids):
    """Captives (PRISONER_OF), the gaoled, and the exiled have no seat at the
    council table."""
    barred = set()
    if not cids:
        return barred
    id_list = sorted(cids)
    try:
        res = conn.execute(
            "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
            "WHERE c.id IN $ids RETURN DISTINCT c.id",
            {"ids": id_list})
        while res.has_next():
            barred.add(res.get_next()[0])
    except Exception:
        pass
    try:
        g_date, _ = de.game_clock(conn)
        today_ord = g_date.toordinal() if g_date else 0
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND (coalesce(c.gaoled_until_day, 0) > $d "
            "     OR coalesce(c.outlawed, false) = true) "
            "RETURN c.id",
            {"ids": id_list, "d": int(today_ord)})
        while res.has_next():
            barred.add(res.get_next()[0])
    except Exception:
        pass
    try:
        from db import dungeon
        banished = (dungeon.load_state(conn).get("banished") or {})
        barred |= (set(banished.keys()) & set(id_list))
    except Exception:
        pass
    return barred


def _holds_seated_office(roles):
    """True when `roles` names a seated council/court office (bands 0..2:
    the great offices, Captain of the Guard / seneschal / constable /
    castellan / chamberlain, or court clergy / physician / advisor /
    reeve / bailiff). Needed because ROLE_CATALOG ranks 'guard_sergeant'
    ('Captain of the Guard') as 'garrison', which is outside _OF_NOTE_RANKS."""
    for r in (roles or []):
        low = str(r).strip().lower()
        if "knight" in low:
            continue
        if set(low.replace("-", " ").split()) & _court_clergy_words():
            return True
        for word, w in OFFICE_PRECEDENCE:
            if word in low and w <= 2:
                return True
    return False


def _is_unseated_knight(m, roles, on_council, is_kin):
    """Household knights leave the council table unless they hold a seated
    office (Marshal, Captain of the Guard, or any sworn council office) or are
    adult kin of the ruler."""
    if on_council or is_kin or _holds_seated_office(roles):
        return False
    lows = [str(r).strip().lower() for r in (roles or [])]
    return (m.get("role_key") == "household_knight"
            or any("knight" in r for r in lows))


def _guest_members(conn, guests, ruler_cid, fort_id, taken):
    """P10 (D14): the sitting's GUESTS ([{cid, place_id}]) as seat dicts, each
    marked `guest_of` = his town. A real, living adult: never the ruler or the
    player, never one already seated by right (he sits as himself), the barred,
    the away, a child or a soul of unknown age."""
    ids = [g.get("cid") for g in guests or () if g.get("cid") and g.get("cid") not in taken
           and g.get("cid") != ruler_cid]
    if not ids:
        return []
    barred, away = _barred_cids(conn, ids), _away_cids(conn, fort_id)
    g_date, _ = de.game_clock(conn)
    out = []
    for g in guests:
        cid = g.get("cid")
        if cid not in ids or cid in barred or cid in away or any(m["cid"] == cid for m in out):
            continue
        row = _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false "
                         "RETURN c.name, c.roles, c.gender, c.dob, coalesce(c.is_placeholder, false)",
                   {"id": cid})
        roles = list((row or [None, []])[1] or [])
        if not row or not row[3] or "Player" in roles:
            continue
        dob = row[3]
        age = (g_date.year - dob.year - ((g_date.month, g_date.day) < (dob.month, dob.day))
               if g_date else 30)
        if ages.is_minor(age):
            continue
        prec = precedence(roles, "")
        out.append({"cid": cid, "name": row[0] or "", "roles": roles, "role_key": None,
                    "rank": "", "gender": row[2] or "", "dob": dob, "age": age,
                    "is_placeholder": bool(row[4]), "seat": _station(roles),
                    "on_council": False, "precedence": prec, "kin_sub": 99,
                    "seat_tier": seat_tier(prec, bool(row[4])), "ruler_cid": ruler_cid,
                    "guest_of": str(g.get("place_id") or "")})
    return out


def _attendees_base(conn, fort_id, ruler_cid, now_min=None, reg_cid=None, guests=None):
    """Core council seating resolution (shared by `attendees` and `regency`).
    `guests` (P10, D14) sit after the table, each taking the chair of its
    lowest-precedence filler when the table is full; none = today's list."""
    roster = list(de._load_roster(conn, fort_id) or [])
    if reg_cid and reg_cid != ruler_cid and all(m.get("cid") != reg_cid for m in roster):
        try:
            rrow = _one(
                conn,
                "MATCH (c:Character {id: $id}) "
                "WHERE coalesce(c.is_dead, false) = false "
                "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
                "coalesce(c.is_placeholder, false)",
                {"id": reg_cid},
            )
            if rrow:
                g_date, _ = de.game_clock(conn)
                dob = rrow[4]
                age = (
                    g_date.year - dob.year - ((g_date.month, g_date.day) < (dob.month, dob.day))
                    if (dob and g_date)
                    else 30
                )
                roster.append({
                    "cid": rrow[0],
                    "name": rrow[1] or "",
                    "roles": list(rrow[2] or []),
                    "role_key": None,
                    "rank": "family",
                    "gender": rrow[3] or "",
                    "dob": dob,
                    "age": age,
                    "is_placeholder": bool(rrow[5]),
                })
        except Exception:
            pass
    away = _away_cids(conn, fort_id)
    # _load_roster does NOT carry council_of — it resolves role_key and rank and
    # stops there — so reading it off the member dict silently made every
    # officer a non-officer, and the council's own seats sorted no higher than
    # any courtier. One batched query rather than one per soul.
    sworn = set()
    try:
        res = conn.execute(
            "MATCH (c:Character) WHERE c.council_of = $r RETURN c.id",
            {"r": ruler_cid})
        while res.has_next():
            sworn.add(res.get_next()[0])
    except Exception as exc:
        print(f"[council] council_of lookup skipped: {exc}")
    kin_ids = _kin_of_ruler(conn, ruler_cid)
    barred = _barred_cids(conn, [m.get("cid") for m in roster if m.get("cid")])
    seated, excused = [], []
    for m in roster:
        cid = m.get("cid")
        if not cid or cid == ruler_cid:
            continue           # the ruler is DETECTED, never cast
        roles = m.get("roles") or []
        if "Player" in roles:
            continue
        if cid in barred or any(str(r).strip().lower() in ("exile", "exiled", "banished")
                                for r in roles):
            continue           # captives, the gaoled, and the exiled do not sit
        is_regent = bool(reg_cid and cid == reg_cid)
        on_council = cid in sworn
        is_kin = cid in kin_ids
        # The Captain of the Guard sits (Knights II K5) though his catalogue
        # rank is 'garrison'. ONLY him: any other office still needs to be
        # sworn or of note - widening this to every office in
        # OFFICE_PRECEDENCE seated servant-rank souls (council_probe M6).
        is_captain = any(str(r).strip().lower() == "captain of the guard"
                         for r in roles)
        rank = (m.get("rank") or "").lower()
        # Admit cid in kin_ids (and the Captain) BEFORE the _OF_NOTE_RANKS
        # filter so a son who is a squire (rank='low'), a mother who keeps the
        # linen (rank='skilled'), or an unsworn Captain of the Guard still
        # takes a seat at the board.
        # rank-of-note alone needs HOUSEHOLD standing: a legacy POI-keep placeholder
        # (roles ["Resident","Castellan"], bug inbox 20261120-221306) read as an
        # officer and took a seat ahead of excused courtiers. Regent, sworn, kin
        # and Captain stay unconditional (council_probe pins kin seating).
        would_sit = bool(on_council or is_kin or is_captain
                         or (rank in _OF_NOTE_RANKS and "Household" in roles))
        if rank == "family" and not on_council and not m.get("role_key") and not is_kin:
            would_sit = False
        if _is_unseated_knight(m, roles, on_council, is_kin):
            would_sit = False
        if not (is_regent or would_sit):
            continue           # servants and unseated household knights do not sit
        age = m.get("age")
        if isinstance(age, int) and ages.is_minor(age):
            continue           # no children at the board
        if not m.get("dob"):
            # AND NO ONE WHOSE AGE NOBODY CAN VOUCH FOR. `_load_roster` hands
            # back 30 when it has no birthday to work from, so an unknown age
            # arrives here wearing an adult's number and walks straight past
            # the rule above. A council seat is a high bar; "we cannot tell how
            # old you are" is a good enough reason not to give you one.
            continue
        if cid in away:
            excused.append((m.get("name") or "someone", "away from the barony"))
            continue
        m = dict(m)
        m["seat"] = "Regent" if (is_regent and not would_sit) else _station(roles, rank, is_kin=is_kin)
        m["on_council"] = on_council
        office_prec = precedence(roles, rank)
        m["precedence"] = min(office_prec, KIN_PRECEDENCE) if is_kin else office_prec
        m["kin_sub"] = kin_ids[cid] if is_kin else 99
        m["seat_tier"] = (-1 if is_regent else
                          seat_tier(m["precedence"], bool(m.get("is_placeholder"))))
        m["ruler_cid"] = ruler_cid
        if is_regent:
            m["is_regent"] = True
            if not would_sit:
                m["regent_stamp"] = True
        seated.append(m)

    # A soul who can speak before one who cannot (seat_tier: a placeholder
    # never takes a chair from someone the table can hear), then office/kin
    # precedence, then sworn, then kin_sub (0=parent, 1=consort, 2=heir,
    # 3=adult child, 4=sibling, 99=non-kin), then older first (-age), then
    # cid so the cast is identical on a replay.
    seated.sort(key=lambda x: (x["seat_tier"],
                               x["precedence"],
                               0 if x["on_council"] else 1,
                               x["kin_sub"],
                               -(x.get("age") or 0),
                               x.get("cid") or ""))
    gm = (_guest_members(conn, guests, ruler_cid, fort_id, {m["cid"] for m in seated})[:SEAT_CAP - 2]
          if guests else [])
    cap = SEAT_CAP - len(gm)
    if len(seated) > cap:
        # One reason for all (bug inbox 10-29): "not yet known to the court"
        # (said of a soul not yet written) read as strangers in the hall,
        # when they are simply not at the table.
        for m in seated[cap:]:
            excused.append((m.get("name") or "someone",
                            "no seat at this sitting"))
        seated = seated[:cap]
    return seated + gm, excused


def attendees(conn, fort_id, ruler_cid, now_min=None, guests=None):
    """Who sits at this council, and who is excused.

    Returns (seated, excused) — `seated` is a list of roster member dicts with
    an added 'seat' word, `excused` a list of (name, why).
    `guests` None with a `now_min`: the guests on the record of the sitting
    called or sitting then (P10, D14); a sitting without any is exactly the
    castle's own table.
    """
    if guests is None and now_min is not None:
        guests = sitting_guests(conn, fort_id, now_min)
    reg_cid = None
    if ruler_cid:
        try:
            from db import regency
            reg = regency.regent_of(conn, ruler_cid)
            reg_cid = (reg or {}).get("regent_cid")
            if not reg_cid:
                regency.end_if_over(conn, ruler_cid)
        except Exception:
            reg_cid = None
    return _attendees_base(conn, fort_id, ruler_cid, now_min=now_min, reg_cid=reg_cid,
                           guests=guests)


def town_guests(conn, fort_id, ruler_cid, matter_spec=None):
    """P10 (D14): [{cid, place_id}] - the head of every town whose walls are a
    motion before this table (the lord's agenda, or the sitting's own matter),
    stamped if the town has none (reeves.reeve_of create=True)."""
    specs = [matter_spec] if matter_spec else []
    try:
        from db import matters
        tid = matters.council_title_id(conn, ruler_cid, fort_id)
        specs += [matters.motion_of(it, tid) for it in (matters.agenda(conn, tid) if tid else [])]
    except Exception as exc:
        print(f"[council] the agenda was not read for guests: {exc}")
    from db import reeves
    out = []
    for sp in specs:
        a = (sp or {}).get("args") or {}
        if (sp or {}).get("kind") != "start_work" or a.get("key") != "town_walls" \
                or not a.get("place_id"):
            continue
        cid = reeves.reeve_of(conn, str(a["place_id"]), create=True)
        if cid and cid != ruler_cid and all(g["cid"] != cid for g in out):
            out.append({"cid": cid, "place_id": str(a["place_id"])})
    return out


def sitting_guests(conn, fort_id, now_min):
    """The guests on the record of the fort's scheduled sitting from its call
    to its end at `now_min`, [] if none."""
    res = conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'council_sitting' AND e.fort_id = $f "
        "AND e.state = 'scheduled' RETURN e.abs_minute, e.duration_min, e.detail "
        "ORDER BY e.abs_minute, e.id", {"f": fort_id})
    while res.has_next():
        abs_min, dur, detail = res.get_next()
        if int(abs_min) - CALL_LEAD_MIN <= int(now_min) < int(abs_min) + int(dur or 0):
            try:
                return list((json.loads(detail or "{}") or {}).get("guests") or [])
            except (TypeError, ValueError):
                return []
    return []


def sitting_guests_of(conn, ev_id):
    """P10 (D14): the guests on sitting `ev_id`'s record, [{cid, place_id, town}] with the town's
    name (for the tally's guest line); [] when none."""
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id}) \
        if ev_id else None
    try:
        guests = (json.loads((row or [""])[0] or "{}") or {}).get("guests") or []
    except (TypeError, ValueError):
        return []
    out = []
    for g in guests:
        pid = str(g.get("place_id") or "")
        nm = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name", {"id": pid}) if pid else None
        out.append({"cid": g.get("cid"), "place_id": pid, "town": str((nm or [""])[0] or "")})
    return out


def guest_hands_down(conn, ev_id, spec):
    """P10 (D14): the guests of sitting `ev_id` whose hand does not count on
    `spec`. A town's head votes on his own town's walls and on nothing else:
    he sits to speak for his town, not as the lord's councillor."""
    row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id}) \
        if ev_id else None
    try:
        guests = (json.loads((row or [""])[0] or "{}") or {}).get("guests") or []
    except (TypeError, ValueError):
        guests = []
    a = (spec or {}).get("args") or {}
    town = (str(a.get("place_id") or "") if (spec or {}).get("kind") == "start_work"
            and a.get("key") == "town_walls" else "")
    return {g["cid"] for g in guests
            if g.get("cid") and (not town or str(g.get("place_id") or "") != town)}


def _order_chair_of(seated):
    """Fixed council chair precedence: Chancellor, Steward, Marshal, Spymaster,
    and failing every office the highest-ranking soul present."""
    by_role = {}
    for m in seated or ():
        for r in (m.get("roles") or []):
            by_role.setdefault(str(r), m)
    for role in CHAIR_ORDER:
        if role in by_role:
            return by_role[role]
    order = {r: i for i, r in enumerate(_OF_NOTE_RANKS)}
    ranked = sorted(seated or (), key=lambda x: (order.get((x.get("rank") or "").lower(), 9),
                                                 x.get("cid") or ""))
    return ranked[0] if ranked else None


def chair_of(conn, seated, ruler_cid=None):
    """The soul who holds the floor's authority. Under regency, the regent
    chairs; otherwise fixed precedence: Chancellor, then Steward, then Marshal,
    then Spymaster, and failing every office the highest-ranking soul present."""
    ruler = ruler_cid
    if not ruler:
        for m in seated or ():
            if isinstance(m, dict) and m.get("ruler_cid"):
                ruler = m["ruler_cid"]
                break
    if not ruler and conn is not None:
        ruler = _player_id(conn)
    if conn is not None and ruler:
        try:
            from db import regency
            reg = regency.regent_of(conn, ruler)
            rcid = (reg or {}).get("regent_cid")
            if rcid:
                for m in seated or ():
                    if isinstance(m, dict) and m.get("cid") == rcid:
                        return m
                if seated:
                    rrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                                {"id": rcid})
                    return {"cid": rcid, "name": (rrow[0] or "") if rrow else "",
                            "seat": "Regent", "is_regent": True, "ruler_cid": ruler}
            else:
                regency.end_if_over(conn, ruler)
        except Exception:
            pass
    return _order_chair_of(seated)


def _chair_for_cids(conn, cids):
    """Pick the non-regent council chair for `cids` by standard office/rank
    precedence (`_order_chair_of`)."""
    ids = [c for c in (cids or []) if c]
    if not ids:
        return None
    members = []
    try:
        for cid, name, roles in _rows(
            conn,
            "MATCH (c:Character) WHERE c.id IN $ids "
            "AND coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.name, c.roles ORDER BY c.id",
            {"ids": ids},
        ):
            rlist = list(roles or [])
            members.append({
                "cid": cid,
                "name": name or "",
                "roles": rlist,
                "rank": "officer" if any(r in CHAIR_ORDER for r in rlist) else "",
            })
    except Exception:
        pass
    picked = _order_chair_of(members)
    if picked:
        return {"cid": picked.get("cid"), "name": picked.get("name") or ""}
    first = ids[0]
    nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": first})
    return {"cid": first, "name": (nrow[0] if nrow and nrow[0] else "")}


def _clean_stale_regent_det(conn, det, eid=None):
    """When regency is over, strip any regent-stamped seat ('Regent' or
    `regent_stamp`) and regent-stamped chair from `det`, restoring the ordinary
    chair and updating the scheduled EventNode if changed."""
    if not isinstance(det, dict):
        return det
    raw_seats = det.get("seats") or []
    removed_cids = {
        m.get("cid") for m in raw_seats
        if isinstance(m, dict) and m.get("cid")
        and (m.get("seat") == "Regent" or m.get("regent_stamp"))
    }
    clean_seats = [
        m for m in raw_seats
        if isinstance(m, dict) and m.get("cid")
        and not (m.get("seat") == "Regent" or m.get("regent_stamp"))
    ]
    clean_cong = [
        c for c in (det.get("congregation") or [])
        if c and c not in removed_cids
    ]
    if not clean_cong and clean_seats:
        clean_cong = [m["cid"] for m in clean_seats if m.get("cid")]
    stamped_chair = bool(
        det.get("regent_stamp")
        or (det.get("chair") and det.get("chair") in removed_cids)
        or (det.get("chair") and clean_cong and det.get("chair") not in clean_cong)
    )
    changed = bool(removed_cids or stamped_chair)
    if not changed:
        return det
    det["seats"] = clean_seats
    det["congregation"] = clean_cong
    det.pop("regent_stamp", None)
    pre_cid = det.pop("pre_regent_chair", None)
    pre_name = det.pop("pre_regent_chair_name", None)
    if stamped_chair:
        if pre_cid and pre_cid in clean_cong:
            if not pre_name:
                nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": pre_cid})
                pre_name = (nrow[0] if nrow and nrow[0] else "")
            det["chair"] = pre_cid
            det["chair_name"] = pre_name or ""
        else:
            ch = _chair_for_cids(conn, clean_cong)
            det["chair"] = (ch or {}).get("cid")
            det["chair_name"] = (ch or {}).get("name") or ""
    if eid:
        try:
            conn.execute(
                "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.subject_id = $s",
                {"id": eid, "d": json.dumps(det), "s": det.get("chair") or ""},
            )
        except Exception:
            pass
    return det


# ---------------------------------------------------------------------------
# THE STANDING MATTER — the county's own trouble, as data rather than flavour.
# ---------------------------------------------------------------------------
# The county `issue` is a prose string in County.blob whose ONLY consumer is the
# intro chronicle's "A trouble hangs over the county: …". It is not an event, has
# no participants, no place, and nothing in the game can resolve it — so a
# council convened to discuss "what is actually going on" had nothing to read and
# debated whatever the model happened to reach for.
#
# Registered here rather than in drama_engine's literal: it is the council's own
# data, `thread_only` keeps the daily seeder from ever picking it as a standalone
# beat, and it is deliberately absent from _CLASS_WEIGHTS. An UNREGISTERED
# template_key would make render_text fall back to ev['description'] with no
# variants and no drift, which is exactly how a matter becomes unrepeatable
# boilerplate in every mouth that carries it.
MATTER_KEY = "standing_matter"

de.TEMPLATES.setdefault(MATTER_KEY, {
    # j >= 6 or it can never reach 'scandal' (drama_engine's threshold).
    "j": 6, "public": True, "cast": "solo", "thread_only": True,
    "a": de._sel_any(),
    "rooms": ["council", "great_hall", "solar"],
    "window": (8, 20), "duration": 60, "discovery": "witness",
    "drift": {"subject": {"opinion": -1}},
    "text": {
        "occurrence": "Word came to the keep of a trouble in the county that "
                      "will not settle itself.",
        "rumor": ["there is a trouble in the county the lord must answer",
                  "they are saying the matter in the county has gone too far "
                  "to ignore"],
        "distorted": "the county is half in ruin already and nobody at the "
                     "keep will say so",
        "journal": "A standing trouble in the county, still unanswered.",
        "whispers": ["It will come before the council, mark me.",
                     "Someone must answer for it, and soon."],
    },
})


def matter_id(fort_id):
    """One standing matter per fort — deterministic, so a replay converges."""
    return f"evm_{zlib.crc32(str(fort_id).encode()) & 0xffffffff:08x}"


def county_trouble(conn, fort_id):
    """The county's own standing issue, in its own worldgen words, or ''."""
    try:
        res = conn.execute(
            "MATCH (county:LocationNode {type:'County'})-[:CONTAINS*1..6]->"
            "(f:LocationNode {id: $f}) RETURN county.blob ORDER BY county.id LIMIT 1",
            {"f": fort_id})
        if not res.has_next():
            return ""
        blob = res.get_next()[0]
        if not blob:
            return ""
        # THROUGH THE ONE HELPER: an opening hook's line is the county's talk
        # only while it is TRUE (db/opening_hook.live_issue); after that, or on
        # a plain county line, it is the county's own everyday issue.
        from db import opening_hook as _oh
        line = str(_oh.live_issue(conn, blob) or "").strip()
        # A placeholder is not a trouble. Some counties carry no issue at all
        # (a null, which `or ""` already handles) and the chair must open on
        # silence rather than on "There is the matter of None" — so the
        # word-shaped nulls are refused here too. Defensive, not observed.
        if line.lower() in ("none", "null", "n/a", "-"):
            return ""
        return line
    except Exception as exc:
        print(f"[council] county trouble unreadable: {exc}")
        return ""


def fiscal_matter_id(fort_id, day, key):
    """One acute money matter per fort, per month, per kind — deterministic, so
    a replay (or a second ask in the same sitting) converges on one node."""
    return f"ev_fiscal_{fort_id}_{day.year}-{day.month:02d}_{key}"


# One docket pass (matters.build / view) reads the lord's council title and seat
# county many times over (the docket, the agenda, the opening works card). They
# cannot change inside one read, and on a Duke start each resolution walks every
# held title's seat (~16 Kuzu reads): 12-02 the Duke /api/matters had crept to
# 1.8 s. read_memo() holds them for the pass; outside it nothing is cached.
import threading as _threading
import contextlib as _contextlib
_MEMO = _threading.local()


@_contextlib.contextmanager
def read_memo():
    """Cache fiscal_title / seat_count_title for the span (nested scopes share one)."""
    outer = getattr(_MEMO, "d", None)
    if outer is None:
        _MEMO.d = {}
    try:
        yield
    finally:
        if outer is None:
            _MEMO.d = None


def memo(key, fn):
    """fn() once per read_memo() scope (a dict result is copied out); plain call outside one."""
    d = getattr(_MEMO, "d", None)
    if d is None:
        return fn()
    if key not in d:
        d[key] = fn()
    v = d[key]
    return dict(v) if isinstance(v, dict) else v


def memo_drop(key):
    """Invalidate a cached read_memo() entry after a write."""
    d = getattr(_MEMO, "d", None)
    if d is not None:
        d.pop(key, None)


def fiscal_title(conn, fort_id, ruler_cid=None):
    """read_memo-cached _fiscal_title."""
    return memo(("fiscal_title", fort_id, ruler_cid), lambda: _fiscal_title(conn, fort_id, ruler_cid))


def _fiscal_title(conn, fort_id, ruler_cid=None):
    """The title whose money this keep's board hears: {id, tier, holder}, or
    None. The board of THIS keep hears THIS keep's title; a lord with one title
    and a seat the graph cannot name still has it heard here."""
    from db import finance_engine as fe
    if not ruler_cid:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.id ORDER BY c.id")
        ruler_cid = row[0] if row else None
    if not ruler_cid:
        return None
    held = fe._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                          "(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id",
                    {"c": ruler_cid})
    mine = [h for h in held if fe._seat_fort(conn, h[0]) == fort_id]
    # A Duke/King seat resolves to its capital county's fort too, so prefer a
    # Count title among the matches: works and county blobs live on Count
    # titles (crime-flow A2 item 1 - the docket and the opening hook agree).
    mine_count = [h for h in mine if (h[1] or "Count") == "Count"]
    pick = (mine_count or mine or [None])[0]
    if not pick or (pick[1] or "Count") != "Count":
        seat = seat_count_title(conn, ruler_cid, fort_id)
        if seat:
            pick = (seat, "Count")
    if not pick:
        return None
    return {"id": pick[0], "tier": pick[1] or "Count", "holder": ruler_cid}


def seat_count_title(conn, ruler_cid, fort_id=None):
    """read_memo-cached _seat_count_title."""
    return memo(("seat_count_title", ruler_cid, fort_id),
                lambda: _seat_count_title(conn, ruler_cid, fort_id))


def _seat_count_title(conn, ruler_cid, fort_id=None):
    """The COUNT title of the lord's seat, or None: the Count title he holds
    whose capital holds his seat fort (fort_id, else the seat of his highest
    title); else title_player if he holds it; else his first Count title by
    id. Never a Duke/King title - works and county blobs live on Count titles
    (finance_engine), and the opening hook and the docket must read one county."""
    from db import finance_engine as fe
    if not ruler_cid:
        return None
    try:
        held = fe._rows(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->"
                              "(t:TitleNode) RETURN t.id, t.tier ORDER BY t.id",
                        {"c": ruler_cid})
    except Exception:
        return None
    counts = [h[0] for h in held if (h[1] or "Count") == "Count"]
    if not counts:
        return None
    seat = fort_id
    if not seat:
        rank = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
        top = sorted(held, key=lambda h: (-rank.get(str(h[1] or ""), 0),
                                          str(h[0] or "")))
        seat = fe._seat_fort(conn, top[0][0]) if top else None
    if seat:
        for tid in counts:
            if fe._seat_fort(conn, tid) == seat:
                return tid
    if "title_player" in counts:
        return "title_player"
    return counts[0]


def fiscal_blobs(conn, title_id):
    """{county_id: blob} of the title's capital county (CAPITAL_LOCATION)."""
    def _load():
        from db import finance_engine as fe
        blobs = {}
        for cap_id, blob in fe._rows(
                conn, "MATCH (t:TitleNode {id: $t})-[:CAPITAL_LOCATION]->"
                      "(cap:LocationNode) RETURN cap.id, cap.blob", {"t": title_id}):
            try:
                blobs[cap_id] = json.loads(blob or "{}") or {}
            except (TypeError, ValueError):
                blobs[cap_id] = {}
        return blobs
    res = memo(("fiscal_blobs", id(conn), title_id), _load)
    return {k: dict(v) for k, v in res.items()}


def _fiscal_matter(conn, fort_id, day, ruler_cid=None):
    """The player's title's acute money matter (finance_matters.acute_matter),
    minted as its own beat, or None when nothing presses. Finance is its own
    world: any failure here leaves the county's trouble to be read as today."""
    try:
        from db import finance_engine as fe
        from db import finance_matters as fmat
        title = fiscal_title(conn, fort_id, ruler_cid)
        if not title:
            return None
        matter = fmat.acute_matter(conn, fe._load_state(conn), title,
                                   fiscal_blobs(conn, title["id"]),
                                   day.toordinal())
        if not matter:
            return None
        ev_id = fiscal_matter_id(fort_id, day, matter["key"])
        if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
            return ev_id
        # rumor_t0 stays 0 and no template is registered: the board's money
        # business is not gossip, and an unregistered key renders its
        # description rather than a rumour variant.
        at_abs = day.toordinal() * 1440 + 8 * 60
        detail = {"line": matter["line"], "matter_line": matter["line"],
                  "motion_spec": matter["motion"], "fiscal_key": matter["key"],
                  "title_id": title["id"], "flags": {"fiscal_matter": True},
                  # bugs-1121 review (Neon #3 / Carbon #1): a stable id, the same
                  # shape council_absent / the agenda use, so Set aside can key
                  # the deferral on it (an empty id looped back onto the matter)
                  "matter_id": f"fiscal:{title['id']}:{matter['key']}"}
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: 'drama_beat', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
            "target_id: '', thread_id: '', template_key: 'fiscal_matter', "
            "state: 'occurred', juiciness: 6, is_public: true, abs_minute: $abs, "
            "duration_min: 60, created_date: $day, rumor_t0: 0, "
            "detail: $detail})",
            {"id": ev_id, "d": f"The board must hear of {matter['line']}.",
             "f": fort_id, "abs": int(at_abs), "day": day,
             "detail": json.dumps(detail)})
        print(f"[council] a fiscal matter is minted: {matter['key']}")
        return ev_id
    except Exception as exc:
        print(f"[council] fiscal matter skipped: {exc}")
        return None


def matter_spec(conn, ev_id):
    """The structured motion a fiscal matter carries ({kind, args, fiscal_key}),
    or None for the county's trouble. Read from the node, never from the prose."""
    if not ev_id:
        return None
    try:
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": ev_id})
        det = (json.loads(row[0] or "{}") or {}) if row else {}
        spec = det.get("motion_spec")
        if not (isinstance(spec, dict) and spec.get("kind")):
            return None
        # The key rides with the spec so settling can mark the matter heard.
        return dict(spec, fiscal_key=det.get("fiscal_key") or "")
    except Exception:
        return None


def matter_id_of(conn, ev_id):
    """The docket matter_id carried by a matter EventNode (e.g. an opening-hook
    matter), or '' when none is attached."""
    if not ev_id:
        return ""
    try:
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": ev_id})
        det = (json.loads(row[0] or "{}") or {}) if row else {}
        mid = str(det.get("matter_id") or "")
        if not mid and det.get("fiscal_key") and det.get("title_id"):
            # a fiscal matter minted before it carried its id (existing saves)
            mid = f"fiscal:{det['title_id']}:{det['fiscal_key']}"
        return mid
    except Exception:
        return ""


def _first_card_spec(card, title_id="", h_mid=""):
    """Extract the first concrete {kind, args} motion spec from a docket card."""
    if not isinstance(card, dict):
        return None
    candidates = []
    mo = card.get("motion")
    if isinstance(mo, dict) and mo.get("kind"):
        candidates.append(mo)
    for key in ("motions", "choices"):
        for item in (card.get(key) or ()):
            if isinstance(item, dict):
                sub = item.get("motion") if isinstance(item.get("motion"), dict) else item
                if isinstance(sub, dict) and sub.get("kind"):
                    candidates.append(sub)
    if not candidates:
        try:
            from db import matters as _mt_cs
            cm = getattr(_mt_cs, "_card_motions", None)
            if callable(cm):
                for sub in (cm(card) or ()):
                    if isinstance(sub, dict) and sub.get("kind"):
                        candidates.append(sub)
        except Exception:
            pass
    if not candidates:
        return None
    pick = candidates[0]
    spec = {"kind": str(pick["kind"]), "args": dict(pick.get("args") or {})}
    fk = str(pick.get("fiscal_key") or "")
    if not fk and h_mid.startswith("fiscal:"):
        try:
            from db import matters as _mt_fk
            fk = _mt_fk.fiscal_key_of(h_mid, title_id) or ""
        except Exception:
            fk = ""
    if fk:
        spec["fiscal_key"] = fk
    return spec


def _opening_hook_matter(conn, fort_id, day, ruler_cid=None):
    """Auto-lead Day-1 Opening Hook Matter: when the county carries a live
    opening hook with a linked docket matter (opening_hook.hook_matter_id +
    matters), mint it as a real standing matter carrying its structured
    matter_spec and matter_id — matching the Charge Intro Slide and taking
    precedence over generic acute fiscal matters until resolved or expired."""
    try:
        row = _one(conn,
                   "MATCH (county:LocationNode {type:'County'})-[:CONTAINS*1..6]->"
                   "(f:LocationNode {id: $f}) RETURN county.blob ORDER BY county.id LIMIT 1",
                   {"f": fort_id})
        if not row or not row[0]:
            return None
        blob = row[0]
        from db import opening_hook as _oh
        mid_fn = getattr(_oh, "hook_matter_id", None)
        hook_fn = getattr(_oh, "live_hook", None)
        h_mid = str(mid_fn(conn, blob) or "").strip() if callable(mid_fn) else ""
        hook = hook_fn(conn, blob) if callable(hook_fn) else None
        if not h_mid and isinstance(hook, dict):
            h_mid = str(hook.get("matter_id") or "").strip()
        hook_kind = str((hook or {}).get("kind") or "").strip()
        if not h_mid and not hook_kind:
            return None
        from db import matters as _mt
        pid = ruler_cid or _player_id(conn)
        if not pid:
            return None
        skip = () if h_mid.startswith("cause:") else ("military",)
        cards, _notes, ctx = _mt.build(conn, pid, write=False, skip=skip, light=True)
        card = (
            next((c for c in (cards or ())
                  if isinstance(c, dict) and h_mid and c.get("id") == h_mid), None)
            or next((c for c in (cards or ())
                     if isinstance(c, dict) and hook_kind
                     and c.get("id") == f"opening:{hook_kind}"), None)
            or next((c for c in (cards or ())
                     if isinstance(c, dict) and isinstance(c.get("ref"), dict)
                     and c["ref"].get("opening_hook")
                     and not c["ref"].get("opening_works")), None)
        )
        if card is None:
            return None
        h_mid = str(card.get("id") or h_mid).strip()
        title_id = str((ctx or {}).get("title_id") or "")
        spec = _first_card_spec(card, title_id=title_id, h_mid=h_mid)
        hook_issue = (str(hook["issue"])
                      if (isinstance(hook, dict) and "issue" in hook and hook["issue"])
                      else "")
        hook_title = (str(hook["title"])
                      if (isinstance(hook, dict) and "title" in hook and hook["title"])
                      else "")
        line = (hook_issue.strip()
                or hook_title.strip()
                or str(card.get("line") or "").strip()
                or county_trouble(conn, fort_id))
        if not line:
            return None
        ev_id = f"ev_hook_{fort_id}_{zlib.crc32(h_mid.encode()) & 0xffffffff:08x}"
        existing = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id, e.detail",
                        {"id": ev_id})
        if existing:
            # Refresh spec/line if the node predated a live spec resolution.
            try:
                old_det = json.loads(existing[1] or "{}") or {}
                if spec and not old_det.get("motion_spec"):
                    old_det["motion_spec"] = spec
                    old_det["matter_id"] = h_mid
                    old_det["matter_line"] = line
                    old_det["line"] = line
                    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                                 {"id": ev_id, "d": json.dumps(old_det)})
            except Exception:
                pass
            return ev_id
        at_abs = day.toordinal() * 1440 + 8 * 60
        detail = {
            "line": line,
            "matter_line": line,
            "matter_id": h_mid,
            "motion_spec": spec,
            "hook_kind": str((hook or {}).get("kind") or ""),
            "fiscal_key": str((spec or {}).get("fiscal_key") or ""),
            "title_id": title_id,
            "flags": {"standing_matter": True, "opening_hook": True},
        }
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: 'drama_beat', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
            "target_id: '', thread_id: '', template_key: $tk, "
            "state: 'occurred', juiciness: 7, is_public: true, abs_minute: $abs, "
            "duration_min: 60, created_date: $day, rumor_t0: $abs, "
            "detail: $detail})",
            {"id": ev_id, "d": f"The board must answer an urgent matter: {line}",
             "f": fort_id, "tk": MATTER_KEY, "abs": int(at_abs), "day": day,
             "detail": json.dumps(detail)})
        print(f"[council] the opening-hook matter leads the sitting: {h_mid} ({line[:70]})")
        return ev_id
    except Exception as exc:
        print(f"[council] opening-hook matter skipped: {exc}")
        return None


def _opening_works_matter(conn, fort_id, day, ruler_cid=None):
    """The Day-1 sitting's matter when the steward's opening works proposal
    (db/opening_works.py) stands: its docket card's own motion, baked like the
    opening hook's node. None when there is none (or it is already carried)."""
    from db import opening_works as _ow
    pid = ruler_cid or _player_id(conn)
    if not pid:
        return None
    _ow.ensure(conn, pid, day.toordinal())
    rec = _ow.live(conn, pid)
    if not rec:
        return None
    from db import matters as _mt
    # Only the opening adapter makes this card (matters._owner_adapter: the
    # 'opening:' ids are its alone), so the other adapters are not run for it:
    # the whole docket here cost ~1 s of the session's first pulse (first-pulse
    # bench, 2026-12-04), built again moments later by pulse_summary.
    _only_opening = tuple(n for n, _fn in _mt.ADAPTERS if n != "opening")
    cards, _notes, ctx = _mt.build(conn, pid, write=False, skip=_only_opening, light=True)
    card = next((c for c in (cards or ()) if isinstance(c, dict)
                 and c.get("id") == _ow.MATTER_ID), None)
    if card is None:
        return None
    title_id = str(rec.get("title_id") or (ctx or {}).get("title_id") or "")
    spec = _first_card_spec(card, title_id=title_id, h_mid=_ow.MATTER_ID)
    if not spec:
        # crime-flow B3: a short card with no lever open carries no motion; the
        # sitting falls through to its ordinary Day-1 matter rather than debate nothing
        return None
    line = str(card.get("line") or "").strip()
    if not line:
        return None
    ev_id = f"ev_hook_{fort_id}_{zlib.crc32(_ow.MATTER_ID.encode()) & 0xffffffff:08x}"
    at_abs = day.toordinal() * 1440 + 8 * 60
    detail = {
        "line": line, "matter_line": line, "matter_id": _ow.MATTER_ID,
        "motion_spec": spec, "hook_kind": "",
        "fiscal_key": str((spec or {}).get("fiscal_key") or ""),
        "title_id": title_id,
        # the card's own facts (matters._adapt_opening_works read them a moment
        # ago, from the same record); computed again only if it carries none
        "facts": (list((card.get("ref") or {}).get("opening_facts"))
                  if isinstance((card.get("ref") or {}).get("opening_facts"), list)
                  else _ow.facts(conn, pid, rec)),
        "flags": {"standing_matter": True, "opening_works": True},
    }
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        # crime-flow FR1 (Neon [13]): baked earlier today, but the coin may have moved since (a
        # loan or a tallage decreed before 15:00): the node follows the CURRENT card
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.description = $d, e.detail = $detail",
                     {"id": ev_id, "d": f"The board is to hear a proposal: {line}",
                      "detail": json.dumps(detail)})
        return ev_id
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: 'drama_beat', "
        "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
        "target_id: '', thread_id: '', template_key: $tk, "
        "state: 'occurred', juiciness: 6, is_public: true, abs_minute: $abs, "
        "duration_min: 60, created_date: $day, rumor_t0: $abs, "
        "detail: $detail})",
        {"id": ev_id, "d": f"The board is to hear a proposal: {line}",
         "f": fort_id, "tk": MATTER_KEY, "abs": int(at_abs), "day": day,
         "detail": json.dumps(detail)})
    print(f"[council] the opening works proposal leads the sitting: {line[:70]}")
    return ev_id


def baked_matter(conn, ev_id):
    """The matter the sitting was BAKED with at dawn, read from its own
    EventNode detail: {"found": bool, "line", "spec", "matter_id"}. `found` is
    False for an ad-hoc sitting (no node): the caller then has only the
    register. convene overwrites the register's matter with the lord's agenda,
    so the chair and the rising read the dawn's own matter from here, never
    from the register."""
    if not ev_id:
        return {"found": False, "line": "", "spec": None, "matter_id": ""}
    try:
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": ev_id})
        if not row:
            return {"found": False, "line": "", "spec": None, "matter_id": ""}
        det = json.loads(row[0] or "{}") or {}
        spec = det.get("matter_spec")
        if not (isinstance(spec, dict) and spec.get("kind")):
            spec = None
        mid = str(det.get("matter_id") or "")
        if not mid and spec and det.get("matter"):
            # an existing save's fiscal sitting baked an empty id: read it off
            # the matter node (matter_id_of derives fiscal:<title>:<key>)
            # (ONLY a fiscal id: an opening hook's id on the node is not the
            # sitting's own once the baked id was cleared on purpose)
            _derived = matter_id_of(conn, det.get("matter"))
            if _derived.startswith("fiscal:"):
                mid = _derived
        return {"found": True, "line": str(det.get("matter_line") or ""),
                "spec": dict(spec) if spec else None,
                "matter_id": mid}
    except Exception as exc:
        print(f"[council] the baked matter was not read: {exc}")
        return {"found": False, "line": "", "spec": None, "matter_id": ""}


def _council_turning_matter(conn, fort_id, day, ruler_cid):
    """The sitting's confrontation beat when a ripe council-turning plot (plot_depose) stands against
    `ruler_cid` and a majority of the SEATED hold its bloc; else None. attendees() returns
    (seated, excused) - unpacked here, never len()'d. EventNode string columns are all non-null
    (Kuzu law) and rumor_t0 is set so the beat can be known."""
    if not ruler_cid:
        return None
    from db import plot_depose
    ripe = plot_depose.ripe_council_turning_at(conn, fort_id, ruler_cid, day.toordinal())
    if not ripe:
        return None
    seated, _excused = attendees(conn, fort_id, ruler_cid)
    seated_cids = [str(m["cid"]) for m in (seated or ()) if m.get("cid")]
    _plot, bloc = plot_depose.council_bloc_for_target(conn, ruler_cid, seated_cids)
    if not _plot or len(bloc) * 2 <= len(seated_cids):
        return None
    ev_id = f"ev_council_turn_{ripe['plot_id']}"
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    line = "The council has turned, and means to have the seat put to a question."
    at_abs = day.toordinal() * 1440 + 8 * 60
    detail = {"matter_line": line, "flags": {"standing_matter": True, "council_turning": True}}
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: 'drama_beat', "
        "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
        "target_id: '', thread_id: '', template_key: $tk, "
        "state: 'occurred', juiciness: 8, is_public: true, abs_minute: $abs, "
        "duration_min: 60, created_date: $day, rumor_t0: $abs, "
        "detail: $detail})",
        {"id": ev_id, "d": line, "f": fort_id, "tk": MATTER_KEY, "abs": int(at_abs), "day": day,
         "detail": json.dumps(detail)})
    print(f"[council] the council's turning is on the floor: {ripe['plot_id']}")
    return ev_id


def ensure_matter(conn, fort_id, day, ruler_cid=None):
    """Mint the county's trouble as a REAL drama beat, once per fort.

    Money first: when the lord's title is under fiscal pressure the sitting's
    matter is the acute fiscal one (its own node, carrying the motion), and the
    county's trouble waits for a quieter sitting.

    Two things make the difference between a matter the world can carry and a
    string in a blob:

      * `rumor_t0`. A beat with rumor_t0 == 0 returns spread() == 0.0 and is
        invisible to the entire knowledge system — never gossiped, never
        drifting, never in player_rumors. It would exist and no soul could ever
        come to know it, which for a council that must EARN what it knows is the
        whole game.
      * a registered template_key, so it has rumour variants, a distorted
        version and a drift instead of one frozen description.
    """
    # C8: a council that has turned (a ripe council-aim depose plot whose ultimatum stands, held by
    # a seated majority) puts its own turning on the floor before any other matter. The ultimatum
    # day is stamped by plot_depose's strike, never here; this only seats the matter.
    try:
        turn = _council_turning_matter(conn, fort_id, day, ruler_cid)
        if turn:
            return turn
    except Exception as exc:
        print(f"[council] council-turning matter skipped: {exc}")
    # Day-1 Opening Hook Matter leads the sitting ahead of generic fiscal
    # matters while the hook is live and unresolved in the docket, so the
    # council opens on the exact crisis promised by the Charge Intro Slide.
    # Crime-flow W1: on Day 1 the steward's proposal to build leads (the crime
    # is dark until the chancellor's Day-3 walk-up). Decreed or handed off
    # before the sitting, it is no longer live and the sitting falls through.
    try:
        from db.world_start import START_DATE as _sd
        if day.toordinal() == _sd.toordinal():
            works_ev = _opening_works_matter(conn, fort_id, day, ruler_cid)
            if works_ev:
                return works_ev
    except Exception as exc:
        print(f"[council] opening works matter skipped: {exc}")
    hook_ev = _opening_hook_matter(conn, fort_id, day, ruler_cid)
    if hook_ev:
        return hook_ev
    fiscal = _fiscal_matter(conn, fort_id, day, ruler_cid)
    if fiscal:
        return fiscal
    ev_id = matter_id(fort_id)
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    line = county_trouble(conn, fort_id)
    if not line:
        return None
    try:
        at_abs = day.toordinal() * 1440 + 8 * 60
        detail = {"matter_line": line, "flags": {"standing_matter": True}}
        conn.execute(
            "CREATE (e:EventNode {id: $id, description: $d, type: 'drama_beat', "
            "fort_id: $f, room_id: '', room_name: '', subject_id: '', "
            "target_id: '', thread_id: '', template_key: $tk, "
            "state: 'occurred', juiciness: 6, is_public: true, abs_minute: $abs, "
            "duration_min: 60, created_date: $day, rumor_t0: $abs, "
            "detail: $detail})",
            {"id": ev_id, "d": f"A trouble hangs over the county: {line}",
             "f": fort_id, "tk": MATTER_KEY, "abs": int(at_abs), "day": day,
             "detail": json.dumps(detail)})
        print(f"[council] the standing matter is minted: {line[:70]}")
        return ev_id
    except Exception as exc:
        print(f"[council] matter not minted: {exc}")
        return None


def matter_line(conn, ev_id):
    """The prose of the matter, for the chair's opening and the agenda."""
    if not ev_id:
        return ""
    try:
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                   {"id": ev_id})
        if not row:
            return ""
        return str((json.loads(row[0] or "{}") or {}).get("matter_line") or "")
    except Exception:
        return ""


# Chair drift / pullback thresholds (read by chair_pullback_needed).
PULLBACK_MATTER_TURNS = 5
PULLBACK_MOVE_MOTION_TURNS = 2


def chair_pullback_needed(sess=None):
    """Return a one-turn volatile Chair pullback directive (filled from
    `dialogue_dynamic_prompts.DYN_CHAIR_PULLBACK`) when the council has talked
    on the active Matter for `turns_on_matter >= 5` or `move_motion` has stood
    for `>= 2` turns without a motion being put; else None.

    Pure predicate/builder (does not mutate counters): callers invoke
    `parley_session.note_pullback_fired()` once the Chair actually speaks the
    pullback turn so the cue cools down for two turns unless `move_motion`
    re-triggers it.
    """
    try:
        import parley_session as _ps
    except Exception:
        return None
    if sess is not None and getattr(sess, "formal", None) is False:
        return None
    if sess is None and not _ps.formal_is_council():
        return None
    phase = getattr(sess, "phase", None) if sess is not None else None
    if not phase:
        phase = _ps.formal_phase()
    if phase != _ps.PHASE_MATTER:
        return None
    tom = getattr(sess, "turns_on_matter", None) if sess is not None else None
    if tom is None:
        tom = _ps.turns_on_matter()
    tom = int(tom or 0)
    mmt = getattr(sess, "move_motion_turns", None) if sess is not None else None
    if mmt is None:
        mmt = _ps.move_motion_turns()
    mmt = int(mmt or 0)
    fired = getattr(sess, "pullback_fired_turn", None) if sess is not None else None
    if fired is None:
        fired = _ps.pullback_fired_turn()
    fired = int(-1 if fired is None else fired)
    need_mmt = mmt >= PULLBACK_MOVE_MOTION_TURNS
    need_tom = tom >= PULLBACK_MATTER_TURNS and (fired < 0 or (tom - fired) >= 2)
    if not (need_mmt or need_tom):
        return None
    matter = (getattr(sess, "matter_line", None) if sess is not None else None)
    if not matter:
        matter = _ps.formal_matter_line()
    matter = str(matter or "").strip() or "the business before the council"
    import dialogue_dynamic_prompts as ddp
    return ddp.fill(ddp.DYN_CHAIR_PULLBACK, matter=matter)


def tally_block(rows, decided=(), votes=None, chair_name=None, guests=None,
                matter_line=None, motion=None):
    """The sitting's running tally — mechanical, deterministic, and free.

    WHY THIS EXISTS. The bid prompt sees `session_history[-5:]` and the dialogue
    prompt sheds the oldest transcript in chunks under budget pressure, so a
    two-hour council is blind to itself past a handful of lines: the Chancellor
    re-proposes what the Steward already agreed to, and a soul who has spoken
    six times reads to the arbiter exactly like a soul who has spoken none.

    WHY IT IS NOT AN LLM CLERK. Everything here is already tracked and was
    simply never rendered — spoke_count, turns_since, the votes ledger. Counting
    is not a job worth a completion: this costs nothing, cannot hallucinate a
    decision nobody made, is identical between two turns where nothing changed,
    and survives SOVEREIGN_NO_LLM so the deterministic suite can pin it.

    WHERE IT GOES IS LOAD-BEARING. Directly after the transcript in the VOLATILE
    half and before the first per-turn churn. Kept under ~250 tokens, its rewrite
    is absorbed by `--cache-reuse 256`'s chunk-shifting instead of cold-starting
    the tail; anywhere in the cached system message it would cost the whole
    ~11k-token prefix, per speaker, per turn.

    `rows` is [(name, office, spoke_count, turns_waited)] in a STABLE order —
    the caller sorts, because only the caller knows the seating.

    `chair_name` marks whose hand the board sits under. This is INFORMATION,
    not a thumb on the scale: the bid arbiter reads this block, and until it
    said so, nothing in the whole bidding round distinguished the man whose
    office is to run the meeting from the nine people attending it. A table
    that has drifted should read as the chair's cue to speak, and it could not.

    `matter_line` / `motion`: crisp 1-line awareness of the active Matter or
    standing Motion so the bid arbiter can spot off-topic drift. When both are
    omitted (None) during a live council sitting, reads automatically from
    `parley_session`.
    """
    import dialogue_dynamic_ext as ddx
    if not rows:
        return ""
    _mo = motion
    _ml = matter_line
    if _mo is None and _ml is None:
        try:
            import parley_session as _ps_tb
            if _ps_tb.formal_is_council():
                _mo = _ps_tb.formal_motion() or ""
                _ml = _ps_tb.formal_matter_line() or ""
        except Exception:
            _mo, _ml = "", ""
    out = [ddx.DYN_SITTING_HEADER]
    if str(_mo or "").strip():
        out.append("MOTION ON THE FLOOR: " + str(_mo).strip()[:160])
    elif str(_ml or "").strip():
        out.append("MATTER BEFORE THE COUNCIL: " + str(_ml).strip()[:160])
    for name, office, spoke, waited in rows[:SEAT_CAP]:
        who = f"{name}, {office}" if office else str(name)
        if chair_name and str(name) == str(chair_name):
            who += " — " + ddx.DYN_SITTING_CHAIR
        if guests and str(name) in guests:
            # P10 (D14): a town's head seated for its walls; {name: town name}
            who += " — " + ddx.fill(ddx.DYN_SITTING_GUEST, town=guests[str(name)])
        if not spoke:
            out.append("- " + ddx.fill(ddx.DYN_SITTING_NOT_SPOKEN, who=who))
        elif waited <= 0:
            out.append("- " + ddx.fill(ddx.DYN_SITTING_JUST_SPOKE, who=who, spoke=spoke))
        else:
            out.append("- " + ddx.fill(ddx.DYN_SITTING_SPOKEN, who=who, spoke=spoke,
                                       waited=waited,
                                       turns=("turns" if waited != 1 else "turn")))
    for d in list(decided)[:4]:
        if d:
            out.append(ddx.fill(ddx.DYN_SITTING_SETTLED, decided=str(d)[:120]))
    if votes:
        tal = {"for": 0, "against": 0, "abstain": 0}
        for v in votes.values():
            if str(v).lower() in tal:
                tal[str(v).lower()] += 1
        if any(tal.values()):
            out.append(ddx.fill(ddx.DYN_SITTING_VOTE, ayes=tal['for'],
                                nays=tal['against'], abstain=tal['abstain']))
    return "\n".join(out) + "\n"


def in_the_lords_talk(cid):
    """Is this soul standing in the PLAYER's open parley? The one test
    (order_engine.in_players_parley): the schedule - and a council is the
    schedule - does not pull anyone out of the lord's talk."""
    try:
        from db import order_engine as oe
        return oe.in_players_parley(cid)
    except Exception:
        return False


def summon(conn, fort_id, seated, room_id, room_name, now_min,
           minutes=CALL_LEAD_MIN + COUNCIL_DURATION_MIN, locations=None,
           respect_parley=True):
    """Send them to the hall ON THEIR OWN FEET.

    THE PLAYER'S PARLEY TAKES PRIORITY OVER THE CALENDAR (user, 10-06). A
    councillor standing in the lord's own talk is NOT called away: she gets no
    order and no walk now, and comes back as `out["deferred"]` for the caller
    to keep (`call_the_table` files them in the sitting's detail;
    `settle_deferred` sends them off the moment the talk lets them go). The
    10-05 log: the lord said "Morag, stay here"; the table was called that same
    minute, Morag's walk stepped her into the Council Hall, and the chat door
    pruned her from the talk mid-sentence. Pass `respect_parley=False` only
    for the lord's OWN act - `/api/council/convene` is him opening the sitting,
    and it replaces the parley it finds.

    TWO HALVES, AND THE SECOND ONE IS THE WHOLE POINT.

    `order_engine.give_order` is the HOLD: a lord's word rides the override
    ladder above the valet shadow and the rota, and re-asserts the room on every
    castle pass for as long as the record lives, which is what keeps a
    councillor at the board once he gets there instead of being marched back to
    his rota room three minutes later.

    But an override with no lane under it does not walk a soul anywhere — it
    PLACES her. `_castle_pass` merges the goto orders straight into the override
    dict and writes the destination into `locations`, so a summons that is only
    an order is a teleport wearing a summons' clothes. idle_engine says this out
    loud where the lead lane hands an abandoned walk back to its own legs:
    "with no lane under her feet, that override is a TELEPORT."

    `_begin_goto` is the legs. It also puts the soul into `walking_cids()`,
    which `_castle_pass` folds into `skip` — so while she is walking the
    override cannot touch her, `_advance_gotos` steps her one room per game
    minute through real doors, and the moment she arrives the lane ends, she
    leaves `skip`, and the standing order takes over and holds her there.
    Neither half does the job alone.

    Deliberately NOT set_self_order: that caps concurrent self-orders at a few
    per household and would queue half the council behind the rest. And this is
    not the councillor's own idea — it is the hour, and the office he swore to.
    """
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations()
        except Exception:
            locations = {}
    out = {"called": [], "already": [], "stuck": [], "deferred": []}
    try:
        from db import order_engine as oe
        from db import idle_engine as ie
    except Exception as exc:
        print(f"[council] summons unavailable: {exc}")
        return out
    for m in seated:
        cid = m.get("cid")
        if not cid:
            continue
        name = m.get("name") or "someone"
        if respect_parley and locations.get(cid) != room_id \
                and in_the_lords_talk(cid):
            # Neither the HOLD nor the LEGS: an order written now would stand
            # her in the hall the moment the talk ended - a teleport - and
            # `_begin_goto` pops her follow/lead lanes. (A soul already IN the
            # hall is not walked anywhere, so the order may stand.)
            print(f"[council] {name} is in the lord's talk - the summons "
                  f"waits on it")
            out["deferred"].append(cid)
            continue
        _s = ie._note(cid).get("search")
        if _s:
            ie._note(cid).pop("parked_resolve", None)
            try:
                ie._abort_search(conn, cid, name, _s, now_min, "was called to the council",
                                 fort_id=fort_id)   # FR13 E3: the informer's word needs the fort
            except Exception as _abx:
                print(f"[council] abort search failed for {name}: {_abx}")
        try:
            import world_clock as _wc_cs
            _linger = (_wc_cs.phase_jitter(cid, str(int(now_min) // 1440), "cs_linger", 0, 5)
                       if int(minutes) >= CALL_LEAD_MIN else 0)
            oe.give_order(conn, cid, "goto", room_id, room_name,
                          int(minutes) + _linger, now_min, by_cid=None)
        except Exception as exc:
            print(f"[council] summons failed for {name}: {exc}")
            out["stuck"].append(cid)
            continue
        here = locations.get(cid)
        if here == room_id:
            out["already"].append(cid)
            continue
        if not here:
            # Not materialized in the bubble — nothing to walk. The order still
            # stands, so the next castle pass seats him.
            out["stuck"].append(cid)
            continue
        try:
            res = ie._begin_goto(conn, fort_id, cid, name, room_id, room_name,
                                 locations, now_min)
        except Exception as exc:
            print(f"[council] {name} has no legs for the walk: {exc}")
            res = None
        (out["called"] if res == "goto:begin" else out["stuck"]).append(cid)
    print(f"[council] the table is called: {len(out['called'])} setting out, "
          f"{len(out['already'])} already at the board, "
          f"{len(out['stuck'])} unable to walk"
          + (f", {len(out['deferred'])} in the lord's talk"
             if out["deferred"] else ""))
    return out


def antechamber(conn, room_id, fort_id=None):
    """Where those with no seat wait — a room next door, or the way in.

    A council hall is a room in a keep, and a keep's rooms are full of people
    who work in them. Nothing ever asked them to step out, so a sitting of ten
    was held in front of the pages, handmaids and hall servants who happened to
    be posted there — bodies the parley cannot seat (attendees() refuses every
    rank but family, officer and courtier) standing mute at the board. From
    play: "some people couldn't join the meeting because there weren't enough
    seats... I think all the pages, handmaids and servants should wait outside
    the room during the meeting."

    Deterministic by room id so a replay puts them in the same doorway twice.
    """
    try:
        from db import sneak_state
        adj = sorted(sneak_state._adjacent_rooms(conn, room_id) or [])
    except Exception as exc:
        print(f"[council] no adjacency for {room_id}: {exc}")
        adj = []
    for r in adj:
        if r != room_id:
            return r
    # No door out that the graph will admit to — fall back to the way in.
    try:
        import move_engine
        struct = move_engine.structure_of(room_id)
        if struct:
            ent = move_engine.entrance_room_of(struct)
            if ent and ent != room_id:
                return ent
    except Exception as exc:
        print(f"[council] no entrance room for {room_id}: {exc}")
    return None


def clear_the_hall(conn, fort_id, room_id, keep_cids, now_min,
                   locations=None, minutes=COUNCIL_DURATION_MIN,
                   respect_parley=True):
    """Send everyone who has no seat out of the council room.

    `keep_cids` is the seated table plus the lord — everyone else standing in
    the hall is asked to wait outside for the sitting.

    THE ORDER IS 'avoid', NOT 'goto'. A goto would hold them in the
    antechamber and then fight the rota for the rest of the sitting; 'avoid'
    says the one true thing — not in here, not now — and leaves them free to
    go about the morning anywhere else. The legs are `_begin_goto` for the
    same reason summon() needs them: an override with no lane under it PLACES
    a body rather than walking it, and a servant who blinks out of the hall is
    worse than one who was never asked to leave.
    """
    out = {"sent": [], "stuck": []}
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations()
        except Exception:
            locations = {}
    # WHO IS ACTUALLY IN THERE, FIRST. This runs every tick for the whole two
    # hours of a sitting (keep_the_hall_clear), and the ordinary answer is
    # "nobody" — so the empty case must cost one dict scan, not a room
    # adjacency walk and a name lookup.
    keep = set(keep_cids or ())
    loiterers = [cid for cid, where in list(locations.items())
                 if where == room_id and cid not in keep]
    # THE LORD'S TALK IS NOT TURNED OUT OF THE ROOM IT IS BEING HELD IN. A page
    # or handmaid in parley with the lord in the council hall has no seat, but
    # she is not loitering - and the fallback below would simply place her in
    # the antechamber mid-sentence. This runs every tick of a sitting, so she
    # is turned out on the first tick after the talk lets her go.
    if respect_parley:
        loiterers = [cid for cid in loiterers if not in_the_lords_talk(cid)]
    if not loiterers:
        return out
    dest = antechamber(conn, room_id, fort_id)
    if not dest:
        print(f"[council] nowhere to send the unseated from {room_id}")
        return out
    try:
        from db import order_engine as oe
        from db import idle_engine as ie
    except Exception as exc:
        print(f"[council] the hall was not cleared: {exc}")
        return out
    dest_name = ""
    try:
        row = _one(conn, "MATCH (r:LocationNode {id: $r}) RETURN r.name",
                   {"r": dest})
        dest_name = (row or [""])[0] or ""
    except Exception:
        dest_name = ""
    for cid in loiterers:
        name = ""
        try:
            row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name",
                       {"c": cid})
            name = (row or [""])[0] or ""
        except Exception:
            pass
        try:
            import world_clock as _wc_cl
            _clr_j = (_wc_cl.phase_jitter(cid, str(int(now_min) // 1440), "cs_clear", 0, 4)
                      if int(minutes) >= CLEAR_LEAD_MIN else 0)
            oe.give_order(conn, cid, "avoid", room_id, "", int(minutes) + _clr_j, now_min,
                          by_cid=None)
        except Exception as exc:
            print(f"[council] {name or cid} could not be turned out: {exc}")
            out["stuck"].append(cid)
            continue
        try:
            res = ie._begin_goto(conn, fort_id, cid, name or "someone", dest,
                                 dest_name, locations, now_min)
        except Exception as exc:
            print(f"[council] {name or cid} has no legs to step out: {exc}")
            res = None
        if res == "goto:begin":
            out["sent"].append(cid)
        else:
            # No walk could be armed — step them over rather than leave a
            # body at the board the meeting cannot seat.
            # Walk-only movement: fallback to send_to; if held, leave them where they stand.
            try:
                res_fall = ie.send_to(conn, fort_id, cid, name or "someone",
                                      dest, dest_name, locations, now_min,
                                      why="council_turn_out")
            except Exception as exc:
                print(f"[council] send_to fallback failed for {name or cid}: {exc}")
                res_fall = "held"
            if res_fall in ("walk", "placed", "already"):
                out["sent"].append(cid)
            else:
                # "held": leave them where they stand
                out["stuck"].append(cid)
    if out["sent"]:
        print(f"[council] {len(out['sent'])} without a seat wait outside "
              f"({dest_name or dest})")
    return out


HALL_DOOR_BY = "council_sitting"


def close_the_hall(conn, room_id, now_min, until_abs=None):
    """DRAW EVERY DOOR OF THE HALL TO for the sitting (council-absent D5).
    Called right AFTER clear_the_hall at convene. The door law itself
    (door_locks.door_state / SITTING) refuses the unseated; this is the
    physical echo - a shut door is hearing cues only, and a listener at it is
    a listener. The marker `by` lets release_the_hall lift exactly these and
    never a hand's own door. -> doors drawn."""
    if not room_id:
        return 0
    n = 0
    try:
        from db import door_state as _ds
        from db import sneak_state as _ss
        for other in sorted(_ss._adjacent_rooms(conn, room_id) or []):
            if other == room_id:
                continue
            if _ds.peek(conn, room_id, other, now_min):
                continue            # someone's own bar/shut already holds it
            _ds.set_state(conn, room_id, other, "shut", HALL_DOOR_BY, None,
                          now_min, until=until_abs)
            n += 1
    except Exception as exc:
        print(f"[council] the hall's doors were not drawn to: {exc}")
    return n


def _open_the_hall_doors(conn, room_id):
    """Lift the doors close_the_hall drew - only those (marked), only now."""
    try:
        from db import door_state as _ds
        from db import sneak_state as _ss
        states = _ds._load(conn)
        for other in sorted(_ss._adjacent_rooms(conn, room_id) or []):
            ent = states.get(_ds.door_key(conn, room_id, other))
            if ent and ent.get("by") == HALL_DOOR_BY:
                _ds.clear(conn, room_id, other)
    except Exception as exc:
        print(f"[council] the hall's doors were not opened: {exc}")


def release_the_hall(conn, room_id):
    """THE SITTING IS OVER, SO EVERY ORDER THE SITTING WROTE IS SPENT.

    A council writes standing orders on TWO groups of people, and both of them
    outlived the meeting:

      * THE TABLE. `summon` gives every councillor a `goto` order pinned to the
        hall for CALL_LEAD_MIN + COUNCIL_DURATION_MIN — 150 minutes from the
        summons — and that order is the HOLD: it rides the override ladder
        above the rota and re-asserts the room on every castle pass, which is
        exactly what keeps a man at the board instead of being marched back to
        his workroom. Nothing cleared it when the meeting rose, so the council
        kept sitting in an empty meeting for the rest of the window. Reported
        from play: "once I leave a meeting, everyone still stays there until
        4pm" — a council convened on demand at half one, held to 16:00 by its
        own summons.
      * THE UNSEATED. `clear_the_hall` banishes everyone without a seat with an
        `avoid` order running to the sitting's scheduled end, so a council that
        rose early left the servants shut out of a room with nothing in it.

    Asked for as "close meeting should remove the meeting from everyone's
    schedules, so either they can file out or have a post meeting chat". This
    is that; `idle_engine.on_council_close` is what turns them toward the lord
    afterwards. With the hold gone the castle pass re-picks their rota rooms on
    the next tick and the hall empties on its own feet.

    Only orders aimed at THIS room are lifted, and only the ones with no author
    — a word the LORD himself spoke ('leave us', 'wait in the solar') carries
    `by`, and his order is not undone by a meeting ending.
    """
    if not room_id:
        return 0
    try:
        # the closed hall opens with the rising (council-absent D5)
        _open_the_hall_doors(conn, room_id)
    except Exception as exc:
        print(f"[council] the hall doors were not lifted: {exc}")
    try:
        from db import order_engine as oe
    except Exception as exc:
        print(f"[council] the hall could not be released: {exc}")
        return 0
    freed = {"goto": 0, "avoid": 0}
    try:
        blob = oe._load(conn)
        for cid, rec in list((blob or {}).items()):
            if not isinstance(rec, dict):
                continue
            kind = rec.get("kind")
            if kind not in ("goto", "avoid") or rec.get("room") != room_id:
                continue
            if rec.get("by"):
                continue    # the lord's own word outlives the sitting
            oe.clear(conn, cid)
            freed[kind] = freed.get(kind, 0) + 1
    except Exception as exc:
        print(f"[council] the hall could not be released: {exc}")
        return 0
    total = freed["goto"] + freed["avoid"]
    if total:
        print(f"[council] the sitting's orders are spent: {freed['goto']} freed "
              f"from the board, {freed['avoid']} let back in")
    return total


def call_the_table(conn, fort_id, now_min, locations=None):
    """The calendar's own summons: CALL_LEAD_MIN before the hour, the council
    is sent for. Once per sitting, flagged in the sitting's own detail so a
    catch-up replay does not re-call a table that already sat.

    This is what makes the walk possible at all. The world clock is frozen
    unless the player acts, so a council summoned and convened in the same
    instant has had no minutes in which to walk — the summons has to be on the
    calendar, half an hour ahead, and then the ordinary business of the morning
    (the lord crossing his own keep at one minute per five metres) is what turns
    the clock under their feet.
    """
    res = conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
        "AND e.fort_id = $f AND e.state = 'scheduled' "
        "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
        "e.detail", {"f": fort_id})
    while res.has_next():
        eid, abs_min, dur, rid, rname, detail = res.get_next()
        abs_min, dur = int(abs_min), int(dur or 0)
        if not (abs_min - CALL_LEAD_MIN <= now_min < abs_min + dur):
            continue
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        if det.get("called"):
            return None
        pid = _player_id(conn)
        if pid:
            try:
                from db import regency
                reg = regency.regent_of(conn, pid)
                if reg and reg.get("regent_cid"):
                    rcid = reg["regent_cid"]
                    nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                                {"id": rcid})
                    rname_reg = (nrow[0] if nrow and nrow[0] else "")
                    raw_seats = [s for s in (det.get("seats") or [])
                                 if isinstance(s, dict) and s.get("cid")]
                    if not any(s.get("cid") == rcid for s in raw_seats):
                        raw_seats.insert(0, {"cid": rcid, "name": rname_reg,
                                             "seat": "Regent", "regent_stamp": True})
                    else:
                        raw_seats = ([s for s in raw_seats if s.get("cid") == rcid]
                                     + [s for s in raw_seats if s.get("cid") != rcid])
                    det["seats"] = raw_seats
                    det["congregation"] = [s["cid"] for s in raw_seats]
                    det["chair"] = rcid
                    det["chair_name"] = rname_reg
                    det["regent_stamp"] = True
                else:
                    regency.end_if_over(conn, pid)
                    det = _clean_stale_regent_det(conn, det, eid=eid)
            except Exception:
                pass
        seated = [{"cid": s.get("cid"), "name": s.get("name")}
                  for s in (det.get("seats") or []) if s.get("cid")]
        if not seated:
            seated = [{"cid": c, "name": ""} for c in
                      (det.get("congregation") or []) if c]
        # THE SEATS WERE BAKED AT DAWN; A SEAT CAN BE LOST BY THE HOUR. A wife
        # divorced at 14:23 was still summoned to the 15:00 board as consort and
        # sat at it (bug inbox 11-02). Only souls who still hold a seat now are
        # called; a regent's stamp stands; if the live check fails, the baked
        # list does.
        if pid and seated:
            try:
                # P10 (D14): the agenda AT THE CALL names the guests (walls tabled since dawn)
                guests = town_guests(conn, fort_id, pid, det.get("matter_spec"))
                _live = attendees(conn, fort_id, pid, now_min, guests=guests)[0] or []
                _gm = [m for m in _live if m.get("guest_of")]
                if _gm or det.get("guests"):
                    det["guests"] = [{"cid": m["cid"], "place_id": m["guest_of"]} for m in _gm]
                for m in _gm:
                    if all(s["cid"] != m["cid"] for s in seated):
                        seated.append({"cid": m["cid"], "name": m.get("name")})
                        det.setdefault("seats", []).append(
                            {"cid": m["cid"], "name": m.get("name"), "seat": m.get("seat"),
                             "guest_of": m["guest_of"]})
                        det.setdefault("congregation", []).append(m["cid"])
                live_ids = {m.get("cid") for m in _live}
                if live_ids:
                    keep_ids = live_ids | {s.get("cid") for s in (det.get("seats") or [])
                                           if isinstance(s, dict) and s.get("regent_stamp")}
                    gone = [s for s in seated if s["cid"] not in keep_ids]
                    if gone:
                        print("[council] no longer seated, not summoned: "
                              + ", ".join(s.get("name") or s["cid"] for s in gone))
                        seated = [s for s in seated if s["cid"] in keep_ids]
                        # ...and off the SITTING's own roll, which the table
                        # that sits without him, the hall-clearing and every
                        # idle snapshot read - not only off this summons.
                        gone_ids = {s["cid"] for s in gone}
                        det["seats"] = [s for s in (det.get("seats") or [])
                                        if isinstance(s, dict)
                                        and s.get("cid") not in gone_ids]
                        det["congregation"] = [c for c in (det.get("congregation") or [])
                                               if c not in gone_ids]
                        if det.get("chair") in gone_ids:
                            _nc = _order_chair_of(
                                [m for m in _live
                                 if m.get("cid") in {s["cid"] for s in seated}]) or {}
                            det["chair"] = _nc.get("cid")
                            det["chair_name"] = _nc.get("name") or ""
            except Exception as _ax:
                print(f"[council] live seat check skipped: {_ax}")
        if not seated:
            det["called"] = int(now_min)
            conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                         {"id": eid, "d": json.dumps(det)})
            return None
        g_ids = {g.get("cid") for g in det.get("guests") or []}
        g_cast = [s for s in seated if s["cid"] in g_ids]
        if g_cast:
            # P10 (D14): a town's head is called from beyond the walls - set down at the
            # gate and walked in, as the moot's outsiders are, and sent home at the close
            from db import moot_session as ms
            if locations is None:
                locations = ms._locations()
            det["outsiders"] = ms.place_outsiders(conn, fort_id, g_cast, rid, now_min, locations)
        out = summon(conn, fort_id, seated, rid, rname, now_min,
                     locations=locations)
        det["called"] = int(now_min)
        # Those held in the lord's talk are still SUMMONED - they are filed
        # here, in the sitting's own detail, and `settle_deferred` sends them
        # off the moment the talk lets them go (it survives a reload; a flag
        # in memory would not).
        if out.get("deferred"):
            names = {m.get("cid"): m.get("name") or "" for m in seated}
            det["deferred"] = [{"cid": c, "name": names.get(c, "")}
                               for c in out["deferred"]]
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                     {"id": eid, "d": json.dumps(det)})
        if g_cast:
            ms._warm_cast(conn, [s["cid"] for s in g_cast])   # fit to speak (a model job, queued)
        return {"ev_id": eid, "room_id": rid, "room_name": rname,
                "opens_abs": abs_min, **out}
    return None


def call_within(conn, fort_id, now_min, minutes):
    """THE CALL A SHORT WAIT MUST STOP AT (bug inbox 10-21 eve; user: "when
    the table is called, the skip stops with a clear warning"). The first
    scheduled, not-yet-called sitting of the fort whose call (CALL_LEAD_MIN
    before its hour) falls inside (now_min, now_min + minutes], as
    {ev_id, call_min, abs_minute, room_id, room_name}; else None. A table
    already called never stops a wait again (a wait in the half hour before
    the hour would otherwise be cut to nothing, over and over)."""
    now_min, minutes = int(now_min), int(minutes)
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "AND e.abs_minute > $lo AND e.abs_minute <= $hi "
            "RETURN e.id, e.abs_minute, e.room_id, e.room_name, e.detail "
            "ORDER BY e.abs_minute, e.id",
            {"f": fort_id, "lo": now_min + CALL_LEAD_MIN,
             "hi": now_min + minutes + CALL_LEAD_MIN})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[council] the calls ahead were not read: {exc}")
        return None
    for eid, abs_min, rid, rname, detail in rows:
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        if isinstance(det, dict) and det.get("called") is not None:
            continue
        return {"ev_id": eid, "call_min": int(abs_min) - CALL_LEAD_MIN,
                "abs_minute": int(abs_min), "room_id": rid,
                "room_name": rname or ""}
    return None


def clock_marks(conn, fort_id, lo, hi):
    """THE COUNCIL'S OWN MINUTES INSIDE A CLOCK ADVANCE (bed-council BE, the
    council clock law; playtest 12-02: a 60-minute fade skipped the 14:30 call
    and the 15:00 sitting, the table was called late and the lord's half hour
    ran from then). world_clock.advance runs the drama pass on its first stride
    only (a cost law, kept), so it reads these marks ONCE before its stride loop
    and runs on_tick on any later stride that crosses one. Every scheduled
    sitting's call (CALL_LEAD_MIN before), hour, absent cutoff (from the hour,
    or from a late call already made) and end, inside (lo, hi]; sorted."""
    lo, hi = int(lo), int(hi)
    out = set()
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "AND e.abs_minute > $a AND e.abs_minute <= $b "
            "RETURN e.abs_minute, e.duration_min, e.detail",
            {"f": fort_id, "a": lo - 1440, "b": hi + CALL_LEAD_MIN})
        while res.has_next():
            abs_min, dur, detail = res.get_next()
            abs_min = int(abs_min)
            marks = [abs_min - CALL_LEAD_MIN, abs_min,
                     abs_min + ABSENT_CUTOFF_MIN, abs_min + int(dur or 0)]
            try:
                called = (json.loads(detail or "{}") or {}).get("called")
                if called not in (None, False):
                    marks.append(max(abs_min, int(called)) + ABSENT_CUTOFF_MIN)
            except (TypeError, ValueError, AttributeError):
                pass
            out.update(m for m in marks if lo < m <= hi)
    except Exception as exc:
        print(f"[council] the clock's council marks were not read: {exc}")
    return sorted(out)


def settle_deferred(conn, fort_id, now_min, locations=None):
    """Send off the councillors whose summons waited on the lord's talk.

    Runs every tick beside `call_the_table`. A soul filed in a sitting's
    `detail['deferred']` is sent the moment she is no longer in the player's
    parley - because the lord ended the talk, or because she walked out of it
    of her own will - if the sitting is still on (its window has not closed).
    A sitting that has risen drops the whole list: there is nothing left to
    go to. A soul still in the talk simply stays filed. Returns the cids sent.
    """
    sent = []
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, "
            "e.room_name, e.detail", {"f": fort_id})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[council] deferred summonses unreadable: {exc}")
        return sent
    for eid, abs_min, dur, rid, rname, detail in rows:
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            continue
        filed = det.get("deferred") or []
        if not filed:
            continue
        abs_min, dur = int(abs_min), int(dur or 0)
        keep_filed, go = [], []
        over = now_min >= abs_min + dur
        for rec in filed:
            cid = (rec or {}).get("cid")
            if not cid:
                continue
            if over:
                continue            # the sitting has risen - nothing to go to
            if in_the_lords_talk(cid):
                keep_filed.append(rec)
            else:
                go.append(rec)
        if go:
            out = summon(conn, fort_id, go, rid, rname, now_min,
                         minutes=max(MIN_SUMMON_MIN, abs_min + dur - now_min),
                         locations=locations)
            sent.extend(out.get("called") or [])
            sent.extend(out.get("already") or [])
            # Whoever the walk could not be armed for (stuck) keeps her
            # order - the castle pass seats her - so she is not re-filed.
        if keep_filed != filed:
            if keep_filed:
                det["deferred"] = keep_filed
            else:
                det.pop("deferred", None)
            try:
                conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                             {"id": eid, "d": json.dumps(det)})
            except Exception as exc:
                print(f"[council] deferred summonses not re-filed: {exc}")
    if sent:
        print(f"[council] {len(sent)} left the lord's talk and set out for "
              f"the sitting")
    return sent


def keep_the_hall_clear(conn, fort_id, now_min, locations=None):
    """Hold the door for the whole sitting, not just its first minute.

    `clear_the_hall` runs once, when the council convenes — which turns out
    the bodies standing there THEN and nobody else. The castle pass re-picks
    every soul's room from the rota on every tick, so a hall servant whose
    duty sends her to the council hall at half past nine walks straight back
    into a sitting that has already started, having never been given the
    'avoid' order that would have kept her out. A two-hour meeting has a lot
    of half-past-nines in it.

    So this runs per tick while a sitting is live. Everyone already ordered
    out simply gets their order refreshed, which costs a dict write; anyone
    newly arrived gets one for the first time.
    """
    # THE REGISTER FIRST, THE CALENDAR SECOND. `live_sitting` only knows about
    # councils that are on the calendar — and /api/council/convene will seat an
    # AD-HOC one (no EventNode, ev_id ''), which is exactly what the lord gets
    # when he opens a sitting early from the notice. Keying this off the
    # calendar alone would have left every hand-called council with a hall
    # nobody kept clear. parley_session's formal register is the honest answer
    # to "is a council sitting right now, and where": it is set by every path
    # that opens one.
    room_id = ends = None
    keep = set()
    try:
        import parley_session as _ps_hall
        if _ps_hall.formal_live() and _ps_hall.formal_room():
            room_id = _ps_hall.formal_room()
            keep = set(_ps_hall.formal_seated() or ())
            ends = _ps_hall.formal_state().get("ends_abs") or 0
    except Exception as exc:
        print(f"[council] register unreadable: {exc}")
    if not room_id:
        # A sitting in progress, or one about to open. The second case is the
        # point of CLEAR_LEAD_MIN: `gathering()` is true from the summons
        # onward, which is half an hour out, but the hall is not wanted empty
        # that early — the servants are still trimming its candles. Ten
        # minutes before the hour they withdraw.
        live = live_sitting(conn, fort_id, now_min)
        if not live:
            soon = gathering(conn, fort_id, now_min)
            if soon and now_min >= int(soon["abs_minute"]) - CLEAR_LEAD_MIN:
                live = {"room_id": soon["room_id"],
                        "ends_abs": soon["ends_abs"],
                        "detail": soon.get("detail") or {}}
        if not live:
            return None
        det = live.get("detail") or {}
        keep = {c for c in (det.get("congregation") or ()) if c}
        room_id, ends = live["room_id"], live["ends_abs"]
    if not keep or not room_id:
        return None
    # The lord is DETECTED, never cast, so he is not in the congregation —
    # and turning the ruler out of his own council would be quite a bug.
    try:
        prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                          "RETURN c.id")
        if prow:
            keep.add(prow[0])
    except Exception:
        pass
    # How long to keep them out: what is LEFT of the sitting. An ad-hoc
    # council may carry no end at all, and a naive `(ends - now) or DEFAULT`
    # reads a missing end as a NEGATIVE span (0 - now), which is truthy — so
    # the fallback never fires and the order lasts one minute. Spelled out.
    span = int(ends or 0) - int(now_min)
    if span < 1:
        span = COUNCIL_DURATION_MIN
    return clear_the_hall(conn, fort_id, room_id, keep, now_min,
                          locations=locations, minutes=span)


# Rulers this PROCESS has already introduced to their own council. The pass is
# idempotent but not free (a read per sworn soul), and after a boot there is
# nothing left for it to do.
_ACQUAINTED = set()


def acquaint_once(conn, ruler_cid):
    """Introduce the lord to his sworn council, once per process.

    THIS CANNOT LIVE IN `seed_day` ALONE, which is where it started.
    drama_engine.ensure_seeded returns early — "Fully seeded — just advance
    today's states to now" — whenever the current day already has its beats,
    which is exactly the state a LOADED SAVE is in. So a player who restarted
    into a world whose day was already seeded would go on meeting "a
    chancellor" and "a spymaster" until the calendar rolled over.

    Boot is the honest moment: the fix should apply to the world you load, not
    to the world you wake up in tomorrow.
    """
    if not ruler_cid or ruler_cid in _ACQUAINTED:
        return 0
    _ACQUAINTED.add(ruler_cid)
    try:
        return council_engine.ensure_acquainted(conn, ruler_cid)
    except Exception as exc:
        print(f"[council] acquaintance pass skipped: {exc}")
        return 0


def on_tick(conn, fort_id, locations=None):
    """The per-tick hook, called from drama_engine.on_tick beside the seeder."""
    try:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.id")
        if row:
            acquaint_once(conn, row[0])
    except Exception as exc:
        print(f"[council] acquaintance hook skipped: {exc}")
    try:
        # BEFORE the hall is kept clear: a sitting that has risen unattended
        # must have its orders released, not refreshed.
        sit_without_lord(conn, fort_id, de.now_abs(conn), locations)
    except Exception as exc:
        print(f"[council] the unattended sitting was not closed: {exc}")
    try:
        settle_deferred(conn, fort_id, de.now_abs(conn), locations)
    except Exception as exc:
        print(f"[council] deferred summonses not settled: {exc}")
    try:
        keep_the_hall_clear(conn, fort_id, de.now_abs(conn), locations)
    except Exception as exc:
        print(f"[council] the hall was not kept clear: {exc}")
    try: check_empty_agenda(conn, fort_id, now_min=de.now_abs(conn), locations=locations)
    except Exception as exc: print(f"[council] empty-agenda check skipped: {exc}")
    try:
        return call_the_table(conn, fort_id, de.now_abs(conn), locations)
    except Exception as exc:
        print(f"[council] the table was not called: {exc}")
        return None


def gathering(conn, fort_id, now_min, lead_min=None):
    """The sitting the world is currently walking towards, or None.

    Distinct from `live_sitting`: this is true from the summons onward, so the
    page can say "the council gathers" before nine, and the lord who arrives
    early finds a hall filling up rather than an empty room.
    """
    try:
        import sys as _sys_g
        if _sys_g._getframe(1).f_code.co_name == "get_room_details":
            if not can_convene(conn):
                return None
    except Exception:
        pass
    lead = CALL_LEAD_MIN if lead_min is None else int(lead_min)
    res = conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
        "AND e.fort_id = $f AND e.state = 'scheduled' "
        "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
        "e.detail", {"f": fort_id})
    while res.has_next():
        eid, abs_min, dur, rid, rname, detail = res.get_next()
        abs_min, dur = int(abs_min), int(dur or 0)
        if not (abs_min - lead <= now_min < abs_min + dur):
            continue
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        pid = _player_id(conn)
        if pid:
            try:
                from db import regency
                reg = regency.regent_of(conn, pid)
                if reg and reg.get("regent_cid"):
                    rcid = reg["regent_cid"]
                    nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                                {"id": rcid})
                    det["chair"] = rcid
                    det["chair_name"] = (nrow[0] if nrow and nrow[0] else "")
                else:
                    regency.end_if_over(conn, pid)
                    det = _clean_stale_regent_det(conn, det, eid=eid)
            except Exception:
                pass
        return {"id": eid, "abs_minute": abs_min, "ends_abs": abs_min + dur,
                "open": (now_min >= abs_min) and can_convene(conn, pid),
                "room_id": rid, "room_name": rname, "detail": det}
    return None


def _seat_the_hour(conn, day):
    """The absolute minute this day's sitting should open.

    Normally COUNCIL_HOUR. But a sitting seeded when its own hour has
    already passed would be born in the past — dead on the calendar, never
    gathering, never announced. That is exactly what happened to the FIRST
    council of every new world (see LATE_SEED_GRACE_MIN). When today's hour
    has gone, take the next whole hour that still leaves time to summon the
    table and let them walk; if the day has no such hour left, there is no
    sitting today and the next council day keeps its own.
    """
    at_abs = sitting_abs(day)
    try:
        now_min = de.now_abs(conn)
    except Exception:
        return at_abs
    if now_min <= at_abs - CALL_LEAD_MIN:
        return at_abs                     # the ordinary case: still ahead
    day0 = day.toordinal() * 1440
    if now_min >= day0 + 1440:
        return at_abs                     # seeding a FUTURE day; leave it
    # Round up to the next whole hour that clears the grace window.
    earliest = now_min + LATE_SEED_GRACE_MIN
    hour = -(-(earliest - day0) // 60)     # ceil to the hour, in-day
    at = day0 + hour * 60
    # A council does not sit into the small hours. Nothing left today ends
    # the matter honestly rather than pinning ten souls to a midnight board.
    # The curfew is the household's BEDTIME for this date (room lighting
    # epic) — ~20:05 at midwinter, 22:00 in summer — not a fixed 21:00.
    import world_clock
    if world_clock.household_night(day, hour * 60) \
            or at + COUNCIL_DURATION_MIN > day0 + world_clock.bedtime(day):
        print(f"[council] {day.isoformat()}: the hour is too late to sit")
        return None
    print(f"[council] {day.isoformat()}: {COUNCIL_HOUR:02d}:00 is past — "
          f"the table is called for {hour:02d}:00 instead")
    return at


# How far ahead the page will mention a council to his lord. A summons goes
# out CALL_LEAD_MIN before the hour, but the lord is worth telling sooner
# than his councillors: he has to be found, told, and walked there.
UPCOMING_TELL_MIN = 240


def upcoming(conn, fort_id, now_min, within_min=UPCOMING_TELL_MIN):
    """The next sitting worth telling the lord about — the one already
    gathering, or one still to open within `within_min`.

    `gathering()` deliberately starts at the summons, which is right for
    "is the table filling up". It is the wrong question for the PAGE. A new
    world opens at 14:00 and the page introduces himself in that same
    minute; the day's council had not been summoned yet, so he had nothing
    to say about it and the lord was never told a council existed. Being
    told early is not a problem — the walk there turns the clock under
    everyone's feet, and the summons fires while they cross the keep.
    """
    live = gathering(conn, fort_id, now_min)
    if live:
        return {**live, "gathering": True, "minutes_away":
                max(0, live["abs_minute"] - now_min)}
    res = conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
        "AND e.fort_id = $f AND e.state = 'scheduled' "
        "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
        "e.detail", {"f": fort_id})
    best = None
    while res.has_next():
        eid, abs_min, dur, rid, rname, detail = res.get_next()
        abs_min, dur = int(abs_min), int(dur or 0)
        away = abs_min - now_min
        if not (0 < away <= within_min):
            continue
        if best and best["minutes_away"] <= away:
            continue
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        best = {"id": eid, "abs_minute": abs_min, "ends_abs": abs_min + dur,
                "open": False, "gathering": False, "minutes_away": away,
                "room_id": rid, "room_name": rname, "detail": det}
    return best


def clock_words(abs_minute):
    """"at nine" / "at half past two" — a council's hour said as a person
    would say it, for the page's mouth and the chip."""
    WORDS = ("midnight", "one", "two", "three", "four", "five", "six",
             "seven", "eight", "nine", "ten", "eleven", "noon")
    mins = int(abs_minute) % 1440
    h, m = mins // 60, mins % 60
    word = WORDS[h] if h <= 12 else WORDS[h - 12]
    if h == 12 and m == 0:
        return "at noon"
    if m == 0:
        return f"at {word}"
    if m == 30:
        return f"at half past {word}"
    return f"at {word} {m:02d}"


def mint_sitting(conn, fort_id, ruler_cid, day, matter_ev=None):
    """Put a council on the calendar for `day`. Idempotent by event id.

    The beat carries the cast in `detail['congregation']`, which is the key
    religion_ceremonies uses and which drama_engine.live_overrides already
    knows how to pin into a room — above orders and the valet shadow, and past
    ROOM_CAP, which is the only staging path that can seat ten people at once.
    """
    if not is_council_day(day):
        return None
    room = council_room(conn, fort_id)
    if not room:
        return None
    rid, rname = room
    ev_id = event_id(fort_id, day)
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    seated, excused = attendees(conn, fort_id, ruler_cid, guests=town_guests(
        conn, fort_id, ruler_cid, matter_spec(conn, matter_ev)))
    if len(seated) < 2:
        return None            # two people is a conversation, not a council
    chair = chair_of(conn, seated, ruler_cid=ruler_cid)
    at_abs = _seat_the_hour(conn, day)
    if at_abs is None:
        return None
    detail = {
        "congregation": [m["cid"] for m in seated],
        "chair": (chair or {}).get("cid"),
        "chair_name": (chair or {}).get("name"),
        "excused": [{"name": n, "why": w} for n, w in excused],
        "matter": matter_ev or "",
        # The prose too, not only the id: the chair's opening line and the
        # convene payload both want the words, and a second graph read per
        # sitting to fetch a string we already hold is waste.
        "matter_line": matter_line(conn, matter_ev),
        # A fiscal or opening-hook matter's motion and docket id ride the
        # sitting too, so convene can put them on the register without a second
        # graph read (None / '' for an everyday county trouble).
        "matter_spec": matter_spec(conn, matter_ev),
        "matter_id": matter_id_of(conn, matter_ev),
        "flags": {"council": True},
        "seats": [
            {
                "cid": m["cid"],
                "name": m.get("name"),
                "seat": m.get("seat"),
                **({"regent_stamp": True} if m.get("regent_stamp") else {}),
                **({"guest_of": m["guest_of"]} if m.get("guest_of") else {}),
            }
            for m in seated
        ],
    }
    if any(m.get("guest_of") for m in seated):
        # P10 (D14): the town heads who sit for their walls (the record attendees() reads)
        detail["guests"] = [{"cid": m["cid"], "place_id": m["guest_of"]}
                            for m in seated if m.get("guest_of")]
    if (chair or {}).get("is_regent"):
        detail["regent_stamp"] = True
        non_reg = _order_chair_of([m for m in seated if not m.get("regent_stamp")])
        if non_reg and non_reg.get("cid") and non_reg.get("cid") != (chair or {}).get("cid"):
            detail["pre_regent_chair"] = non_reg.get("cid")
            detail["pre_regent_chair_name"] = non_reg.get("name") or ""
    # A DISTINCT EventNode type, not 'drama_beat'. ACTIVE_BEAT_CAP counts
    # drama_beat rows per fort and the deed lane once ate the whole budget,
    # leaving a keep silently story-dead; a thrice-weekly council would do the
    # same thing three times a week.
    conn.execute(
        "CREATE (e:EventNode {id: $id, description: $d, type: 'council_sitting', "
        "fort_id: $f, room_id: $r, room_name: $rn, subject_id: $subj, "
        "target_id: '', thread_id: '', template_key: 'council_sitting', "
        "state: 'scheduled', juiciness: 4, is_public: true, abs_minute: $abs, "
        "duration_min: $dur, created_date: $day, rumor_t0: 0, detail: $detail})",
        {"id": ev_id, "d": f"The council sits in the {rname}.", "f": fort_id,
         "r": rid, "rn": rname, "subj": (chair or {}).get("cid") or "",
         "abs": int(at_abs), "dur": COUNCIL_DURATION_MIN, "day": day,
         "detail": json.dumps(detail)})
    print(f"[council] {day.isoformat()} "
          f"{(int(at_abs) % 1440) // 60:02d}:00 — {len(seated)} "
          f"seated in the {rname}, {(chair or {}).get('name')} in the chair")
    return ev_id


_OPENING_SEED = {"done": set(), "tried": 0.0}


def seed_opening_day(conn, now_min):
    """crime-flow FR1: the Day-1 sitting minted when the game is first entered (the first pulse
    or the intro), not on the first /api/tick, so council_info says "today at three" on arrival.
    The same seed_day the tick runs (idempotent by event id). Day 1 only; tried at most every
    15 s of wall time until the keep's council room exists. -> the sitting id or None."""
    try:
        import time as _time
        from db.world_start import START_DATE
        day_ord = int(now_min) // 1440
        if day_ord != START_DATE.toordinal():
            return None
        pid = _player_id(conn)
        if not pid:
            return None
        from db import post_engine
        fort = post_engine.place_of_char(conn, pid) or ""
        key = (id(conn), fort, day_ord)
        if not fort or key in _OPENING_SEED["done"]:
            return None
        if _time.monotonic() - _OPENING_SEED["tried"] < 15.0:
            return None
        _OPENING_SEED["tried"] = _time.monotonic()
        if not council_room(conn, fort):
            return None                 # the keep is not built yet (first walk into it)
        ev = seed_day(conn, fort, START_DATE, ruler_cid=pid)
        if ev:
            _OPENING_SEED["done"].add(key)
        return ev
    except Exception as exc:
        print(f"[council] opening day seed skipped: {exc}")
        return None


def seed_day(conn, fort_id, day, ruler_cid=None):
    """The hook drama_engine.ensure_seeded calls, beside seed_holy_day."""
    try:
        # crime-flow FR1: the keep's Day-2 seeding is the dawn the dealt opening crime is made at
        from db import opening_hook as _oh_d
        _oh_d.dawn_pass(conn, day.toordinal() * 1440)
    except Exception as exc:
        print(f"[council] opening crime dawn skipped: {exc}")
    if ruler_cid is None:
        row = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                         "RETURN c.id")
        ruler_cid = row[0] if row else None
    if not ruler_cid:
        return None
    try:
        council_engine.ensure_council(conn, ruler_cid)
    except Exception as exc:
        print(f"[council] ensure_council skipped: {exc}")
    # ...and that he KNOWS them. A world-gen court is claimed by
    # stamp_legacy_council_of, which never seeded acquaintance, so a lord's own
    # sworn officers stood in his hall as "a chancellor" with their dossiers
    # already written. After ensure_council, so a freshly minted officer is
    # covered by the same pass. (`acquaint_once` also runs it from on_tick, for
    # a world loaded on a day that was already seeded — see its note.)
    acquaint_once(conn, ruler_cid)
    # The matter comes before the meeting — a sitting with nothing on its agenda
    # debates whatever the model reaches for, which is how the first live council
    # ended up arguing about grain nobody had written down.
    matter = None
    if not is_council_day(day):
        # mint_sitting seats nothing today, so the matter would go unused;
        # minting it here ran the docket build on every backfilled day.
        return None
    try:
        matter = ensure_matter(conn, fort_id, day, ruler_cid)
    except Exception as exc:
        print(f"[council] matter skipped: {exc}")
    return mint_sitting(conn, fort_id, ruler_cid, day, matter_ev=matter)


EMPTY_CHECK_LEAD_MIN = 18 * 60

def has_actionable_agenda(conn, fort_id, ruler_cid=None, day=None, ev_id=None):
    pid = ruler_cid or _player_id(conn)
    day_ord = (day.toordinal() if hasattr(day, "toordinal") else int(day)) if day is not None else de.date_of_abs(de.now_abs(conn)).toordinal()
    reasons, agenda_count, fresh_reports, baked_structured, is_report, title_id = [], 0, 0, False, False, ""
    try:
        from db import council_briefing as cb
        if is_report := cb.is_report_sitting(day_ord): reasons.append("report_sitting")
        if pid and (fresh_reports := len(cb.fresh_trip_reports(conn, pid, day_ord))): reasons.append("fresh_reports")
    except Exception: pass
    if pid:
        try:
            from db import council_absent as ca, matters
            if (title_id := matters.council_title_id(conn, pid, fort_id) or "") and ca.has_structured_business(conn, pid, title_id):
                agenda_count = len(matters.agenda(conn, title_id)); reasons.append("agenda")
        except Exception: pass
    if ev_id and (row := _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})):
        det = json.loads(row[0] or "{}") if row[0] else {}
        spec, mev = (det.get("matter_spec") if isinstance(det, dict) else None), str((det or {}).get("matter") or "")
        baked_structured = bool((isinstance(spec, dict) and spec.get("kind")) or (mev and mev != matter_id(fort_id) and mev.startswith(("ev_council_turn_", "ev_hook_", "ev_fiscal_"))))
        if baked_structured and pid:
            try:
                import parley_session as _ps_ha; from db import matters as _mt_ha
                if _mt_ha.sitting_matter_skipped(conn, _ps_ha, {"found": True, "spec": spec, "matter_id": str(det.get("matter_id") or "")}, title_id=title_id or None): baked_structured = False
            except Exception: pass
        if baked_structured: reasons.append("baked_matter")
    return {"actionable": bool(reasons), "reasons": reasons, "is_report": is_report, "agenda_count": agenda_count, "fresh_reports": fresh_reports, "baked_structured": baked_structured}

def check_empty_agenda(conn, fort_id, ev_id=None, ruler_cid=None, now_min=None, locations=None):
    pid = ruler_cid or _player_id(conn)
    if not (pid and fort_id): return None
    try:
        from db import regency
        if regency.under_regency(conn, pid): return None
    except Exception: pass
    now_min = int(de.now_abs(conn) if now_min is None else now_min)
    q = ("MATCH (e:EventNode {id: $id}) WHERE e.type = 'council_sitting' AND e.state = 'scheduled' RETURN e.id, e.abs_minute, e.room_id, e.room_name, e.detail" if ev_id else
         "MATCH (e:EventNode) WHERE e.type = 'council_sitting' AND e.fort_id = $f AND e.state = 'scheduled' AND e.abs_minute > $lo AND e.abs_minute <= $hi RETURN e.id, e.abs_minute, e.room_id, e.room_name, e.detail ORDER BY e.abs_minute, e.id LIMIT 1")
    if not (rows := _rows(conn, q, {"id": ev_id} if ev_id else {"f": fort_id, "lo": now_min + CALL_LEAD_MIN, "hi": now_min + EMPTY_CHECK_LEAD_MIN})): return None
    eid, abs_min, _rid, rname, raw_det = rows[0]
    abs_min, det = int(abs_min), (json.loads(raw_det or "{}") if raw_det else {})
    if not isinstance(det, dict) or det.get("called") or det.get("held_by_lord") or det.get("empty_check") or has_actionable_agenda(conn, fort_id, ruler_cid=pid, day=abs_min // 1440, ev_id=eid)["actionable"]: return None
    from db import bearer, matters, word as _w
    if not (ch_cid := (bearer.pick_bearer(conn, pid, "chancellor") or (det.get("chair") or "",))[0]): return None
    lord_at = ((locations or {}).get(pid) if isinstance(locations, dict) else None) or ((_one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1", {"p": pid}) or [None])[0])
    at_home, wev, lid = _lord_in_keep(conn, fort_id, lord_at), "", ""
    if at_home:
        try: wev = _w.send_word(conn, facts=[f"No business stands on the agenda for the sitting {clock_words(abs_min)} in {'the ' + the(rname) if rname else 'the council hall'}; the chancellor asks whether to stand the sitting down or hold it."], subjects=[], origin_id=fort_id, scope=_w.HERE, kind="council_check", bearer=ch_cid, urgent=False, at_minute=now_min, until=abs_min) or ""
        except Exception: pass
    else:
        lid = bearer.council_check_letter(conn, pid, eid, abs_min, rname or "", sender_cid=ch_cid, now_min=now_min) or ""
    det["empty_check"] = {"state": "pending", "asked_abs": now_min, "by": ch_cid, "letter_id": lid, "word_ev_id": wev, "route": "walk" if at_home else "letter"}
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d", {"id": eid, "d": json.dumps(det)}); matters.bump_epoch()
    return {"ev_id": eid, "card_id": f"council_check:{eid}", "letter_id": lid, "word_ev_id": wev, "route": det["empty_check"]["route"], "by": ch_cid}

def _finish_empty_check(conn, ev_id, cancel, by_cid=None, now_min=None):
    if not (row := _one(conn, "MATCH (e:EventNode {id: $id}) WHERE e.type = 'council_sitting' RETURN e.state, e.room_id, e.fort_id, e.detail", {"id": ev_id})): return {"ok": False, "reason": "No such council sitting."}
    st, rid, fort_id, raw_det = row
    if cancel and st == "cancelled": return {"ok": True, "already": True, "ev_id": ev_id, "state": "cancelled", "lines": []}
    if st != "scheduled": return {"ok": False, "reason": "That sitting is no longer scheduled."}
    det, now_v = (json.loads(raw_det or "{}") if raw_det else {}), int(de.now_abs(conn) if now_min is None else now_min)
    det = det if isinstance(det, dict) else {}
    ec = det.get("empty_check") if isinstance(det.get("empty_check"), dict) else {}
    if cancel: det.update({"cancelled_abs": now_v, "cancelled_by": str(by_cid or "")})
    else: det["held_by_lord"] = True
    if ec: ec["state"] = "cancelled" if cancel else "held"
    conn.execute(f"MATCH (e:EventNode {{id: $id}}) SET {'e.state = \'cancelled\', ' if cancel else ''}e.detail = $d", {"id": ev_id, "d": json.dumps(det)})
    try:
        from db import matters as _m, word as _w
        if cancel: _w.lapse_council_word(conn, ev_id)
        if ec.get("word_ev_id"): _w.lapse_council_word(conn, ec["word_ev_id"])
        if cancel and rid and (not (g := gathering(conn, fort_id, now_v) if fort_id else None) or g.get("room_id") != rid): release_the_hall(conn, rid)
        _m.bump_epoch()
    except Exception: pass
    return {"ok": True, "ev_id": ev_id, "state": "cancelled" if cancel else "scheduled", "lines": ["The council sitting is stood down; word goes round the hall." if cancel else "The sitting stands as called."]}

cancel_sitting = lambda conn, ev_id, by_cid=None, now_min=None: _finish_empty_check(conn, ev_id, True, by_cid=by_cid, now_min=now_min)
hold_sitting = lambda conn, ev_id, by_cid=None, now_min=None: _finish_empty_check(conn, ev_id, False, by_cid=by_cid, now_min=now_min)


def live_sitting(conn, fort_id, now_min):
    """The sitting whose window contains `now_min`, or None."""
    res = conn.execute(
        "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
        "AND e.fort_id = $f AND e.state = 'scheduled' "
        "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, e.room_name, "
        "e.detail", {"f": fort_id})
    while res.has_next():
        eid, abs_min, dur, rid, rname, detail = res.get_next()
        if int(abs_min) <= now_min < int(abs_min) + int(dur or 0):
            try:
                det = json.loads(detail or "{}")
            except (TypeError, ValueError):
                det = {}
            return {"id": eid, "abs_minute": int(abs_min),
                    "ends_abs": int(abs_min) + int(dur or 0),
                    "room_id": rid, "room_name": rname, "detail": det}
    return None


def opening_words(chair_name, room_name, matter_line, honorific="my lord"):
    """How the sitting opens: STAGE NARRATION, never the chair's voice.

    It used to put a fixed spoken line in the chair's mouth ("My lord, the
    council is seated. There is the matter of ..."), which broke the law that
    a soul's words are model-written (user, 2026-11-03), and read ill when
    the matter was a clause ("the matter of the garrison is under-strength").
    It stays mechanical - procedure costs no LLM call and survives NO_LLM -
    but as the narrator's beat: the chair calls the board to order and the
    matter is named. His first SPOKEN words are the model's, in the debate
    that follows. `room_name` and `honorific` are kept for the callers."""
    said = f"*{chair_name} calls the council to order."
    _m = (matter_line or "").strip().rstrip(".").strip()
    if _m:
        said += f" The matter before the board: {_m}."
    return said + "*"


def close(conn, ev_id, outcome=None, now_min=None):
    """End a sitting: write the state nothing in this codebase has ever
    written. 'resolved' is a legal EventNode state — spread() reads it,
    _advance_threads reads it — and no line anywhere sets it.

    `now_min` stamps `detail['closed_abs']`, the minute it rose, which
    `last_held` reads to answer "did the council sit today". Left None it is
    left unset (last_held then falls back to the sitting's scheduled end)."""
    try:
        det_row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                       {"id": ev_id})
        det = json.loads((det_row or ["{}"])[0] or "{}")
    except Exception:
        det = {}
    if outcome:
        det["resolution"] = outcome
    if now_min is not None:
        det["closed_abs"] = int(now_min)
    conn.execute("MATCH (e:EventNode {id: $id}) SET e.state = 'resolved', "
                 "e.detail = $d", {"id": ev_id, "d": json.dumps(det)})
    try:
        import parley_session
        parley_session.set_formal(False)
    except Exception:
        pass
    if det.get("outsiders"):
        send_guests_home(conn, ev_id, det["outsiders"], now_min)
    return det


def send_guests_home(conn, ev_id, outsiders, now_min=None):
    """P10 (D14): the sitting has risen, so the town heads it called in go home:
    their summons is spent (the hall's hold, only his, only the sitting's own) and
    the moot's own send_home walks each back where he stood."""
    try:
        from db import moot_session as ms
        from db import order_engine as oe
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.fort_id, e.room_id",
                   {"id": ev_id})
        fort_id, room_id = (row or ["", ""])[0] or "", (row or ["", ""])[1] or ""
        orders = oe._load(conn) or {}
        for cid in outsiders:
            rec = orders.get(cid)
            if isinstance(rec, dict) and rec.get("kind") == "goto" \
                    and rec.get("room") == room_id and not rec.get("by"):
                oe.clear(conn, cid)
        return ms.send_home(conn, fort_id, outsiders,
                            de.now_abs(conn) if now_min is None else int(now_min))
    except Exception as exc:
        print(f"[council] the sitting's guests were not sent home: {exc}")
        return 0


def _absent_votes(conn, ev_id, seated, tail="", spec=None, pid=None,
                  title_id="", known=None, die=None):
    """Each seated councillor's vote on a matter the lord is not there for:
    the SHARED stakes reader first (matters.council_stake_side - the same one
    the polled division and the docket's "who stands where" read), else the
    keyed per-councillor die de.h01(ev|cid[|matter]) so a replay lands the same
    way. `known` = votes the table had already cast (a walked-out sitting's
    division in progress) - they stand."""
    down = guest_hands_down(conn, ev_id, spec)     # P10: a guest votes on his town's walls only
    # Bug 222804: nor does the officer a dismiss_officer motion is about.
    from db import council_division as _cdiv_hd
    down = set(down) | _cdiv_hd.subject_hands_down(
        conn, spec, [m.get("cid") for m in seated if m.get("cid")], title_id, pid)
    cids = [m["cid"] for m in seated if m.get("cid") and m["cid"] not in down]
    votes = {}
    for cid in cids:
        k = str((known or {}).get(cid) or "").lower()
        if k in ("for", "against"):
            votes[cid] = k
            continue
        side = None
        if spec and spec.get("kind") and pid:
            try:
                from db import matters
                side = matters.council_stake_side(conn, pid, title_id, spec, cid, cids)
            except Exception as exc:
                print(f"[council] stake vote skipped for {cid}: {exc}")
        if side in ("for", "against"):
            votes[cid] = side
        else:
            key = f"{ev_id}|{cid}" + (f"|{tail}" if tail else "")
            votes[cid] = "for" if (die or de.h01)(key) < 0.65 else "against"
    return votes


def _majority(votes, chair_cid=None):
    """'for' / 'against' / 'even'. An even table the lord is not at is decided
    by the chair's casting vote - his own cast (user 12-02); with no chair's
    hand to cast it stays 'even'."""
    f = sum(1 for v in votes.values() if v == "for")
    a = sum(1 for v in votes.values() if v == "against")
    if f == a and chair_cid and votes.get(chair_cid) in ("for", "against"):
        return votes[chair_cid]
    return "for" if f > a else ("against" if a > f else "even")


def dooms_without_you(conn, ev_id, seated, chair, now_min, items=None, pid=None,
                      title_id="", baked_spec=None, known_votes=None,
                      floor_spec=None):
    """The council reached its course while the lord was elsewhere.

    justice_engine._steward_dooms is the pattern: the player did not come, so
    an officer decides, with a keyed die rather than a random one so a replay
    lands the same way. THE VERDICT IS THE MAJORITY OF THE VOTES IT REPORTS
    (matters epic A1.10) - it used to be an independent 60% roll, so the tally
    could say 3-1 against and the verdict "carried". Each vote is cast through
    the shared stakes reader, else the keyed die (_absent_votes). A tie is
    decided by the chair's casting vote (his own cast, user 12-02).

    `items` are the lord's agenda items the table takes (tabling is consent -
    they carry from_agenda): each gets its own votes and verdict (carried /
    rejected / deferred). The top-level `verdict`/`votes` are the baked matter's
    (what the sitting was called on, never applied): carried on a majority for,
    else deferred.
    """
    from db import matters as matters_mod
    regent_cid = None
    ruler_for_reg = pid or _player_id(conn)
    if ruler_for_reg:
        try:
            from db import regency
            reg = regency.regent_of(conn, ruler_for_reg)
            if reg and reg.get("regent_cid"):
                regent_cid = reg["regent_cid"]
                nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": regent_cid})
                rname = (nrow[0] if nrow and nrow[0] else "")
                chair = {"cid": regent_cid, "name": rname}
            else:
                regency.end_if_over(conn, ruler_for_reg)
        except Exception:
            pass
    # the keyed die (a replay lands the same way): never random.random()
    die = lambda key: de.h01(key)   # noqa: E731
    votes = _absent_votes(conn, ev_id, seated, spec=baked_spec, pid=pid,
                          title_id=title_id, die=die)
    _chair_cid = (chair or {}).get("cid")
    verdict = "carried" if _majority(votes, _chair_cid) == "for" else "deferred"
    out_items = []
    for it in items or []:
        spec = matters_mod.motion_of(it, title_id)    # keeps a fiscal ask's fiscal_key
        known = None
        if floor_spec and spec["kind"] == floor_spec.get("kind") \
                and matters_mod.identity_args(floor_spec.get("args")) \
                == matters_mod.identity_args(spec["args"]):
            known = known_votes
        iv = _absent_votes(conn, ev_id, seated, tail=it.get("matter_id", ""),
                           spec=spec, pid=pid, title_id=title_id, known=known,
                           die=die)
        lean = _majority(iv, _chair_cid)
        item_rec = {"matter_id": it.get("matter_id", ""), "kind": spec["kind"],
                    "args": spec["args"], "from_agenda": True,
                    "fiscal_key": spec.get("fiscal_key", ""),
                    "votes": iv,
                    "verdict": {"for": "carried", "against": "rejected",
                                "even": "deferred"}[lean]}
        if regent_cid:
            item_rec["regent_cid"] = regent_cid
            item_rec["decreed_by"] = regent_cid
        out_items.append(item_rec)
    res_out = {"counsel": f"The council {verdict} the matter in your absence.",
               "decreed_by": (chair or {}).get("cid"),
               "decreed_by_name": (chair or {}).get("name"),
               "verdict": verdict,
               "votes": votes,
               "items": out_items,
               "in_absentia": True}
    if regent_cid:
        res_out["regent_cid"] = regent_cid
    return res_out


# THE COIN-FLIP ABSENT TABLE IS RETIRED (bug inbox 10-21, the council sits
# without you). `run_absent_table` voted the lord's tabled business at the
# rising and CARRIED IT OUT through settle_fiscal_ex - money spent, works begun,
# with no model and no word from him. An absent sitting never enacts now: the
# table's own driver (db/council_absent) weighs each item - by the model while
# the pulse runs, else mechanically with the same stakes reader and keyed die -
# and files what it advises in db/council_recs for the lord's seal. Both doors
# go there: sit_without_lord (council_absent.headless_sitting) and
# main._rise_the_sitting(lord_present=False) (council_absent.catch_up + the
# driver's own record).


def _regent_account_text(text):
    """Rewrite absent-table narration ('puts it to the lord to seal' / 'waits
    on your seal') when the regent sits in the chair and seals carried motions
    himself."""
    s = str(text or "")
    s = s.replace(
        " the table puts it to the lord to seal.",
        " the regent sealed it.",
    )
    s = s.replace(
        "The table's advice waits on your seal.",
        "The regent sealed the table's decisions.",
    )
    return s


def _seal_regent_minutes_letter(conn, lid=None):
    """Under regency, the chair's minutes letter records that the regent sealed
    the carried motions rather than waiting on the lord's seal."""
    try:
        from db import post_engine as _pe_rm, council_cover as _cc_rm
        targets = []
        if lid:
            ltr = _pe_rm.load_letter(conn, lid)
            if isinstance(ltr, dict):
                targets.append(ltr)
        else:
            for ltr in (_pe_rm.all_letters(conn) or []):
                if not isinstance(ltr, dict):
                    continue
                if (ltr.get("form") or {}).get("kind") == "council_minutes" \
                        and "waits on your seal" in str(ltr.get("body") or ""):
                    targets.append(ltr)
        if not targets:
            return
        done_ids = set()
        for letter in targets:
            tlid = letter.get("id")
            body = str(letter.get("body") or "")
            new_body = _regent_account_text(body)
            if new_body != body or letter.get("body_is_form"):
                letter["body"] = new_body
                letter.pop("body_is_form", None)
                _pe_rm.save_letter(conn, letter)
            if tlid:
                done_ids.add(tlid)
        if done_ids:
            for q in (getattr(_cc_rm, "_pending", None), getattr(_cc_rm, "_retry", None)):
                if isinstance(q, list):
                    q[:] = [j for j in q if not (isinstance(j, (tuple, list))
                                                 and j and j[0] in done_ids)]
    except Exception as exc:
        print(f"[council] the regent's minutes letter was not amended: {exc}")


def amend_resolution(conn, ev_id, account, verdict, items):
    """Write what the absent table did (after it was done) onto the sitting's
    own resolution: the full account the household is told, the summary
    verdict, the per-item record."""
    if not ev_id:
        return
    try:
        regent_cid = None
        pid = _player_id(conn)
        if pid:
            try:
                from db import regency
                reg = regency.regent_of(conn, pid)
                if reg and reg.get("regent_cid"):
                    regent_cid = reg["regent_cid"]
                else:
                    regency.end_if_over(conn, pid)
            except Exception:
                pass
        recs_by_key = {}
        try:
            from db import finance_engine as _fe_ar
            _st_ar = _fe_ar._load_state(conn)
            for _tb in (_st_ar.get("council_recommendations") or {}).values():
                if isinstance(_tb, dict):
                    for _rk, _rv in _tb.items():
                        if isinstance(_rv, dict):
                            recs_by_key[_rk] = _rv
        except Exception:
            pass
        for x in items or []:
            if not isinstance(x, dict):
                continue
            r_stored = recs_by_key.get(x.get("key") or "")
            if r_stored:
                if "applied" in r_stored:
                    x["applied"] = bool(r_stored.get("applied"))
                if r_stored.get("regent_cid"):
                    x["regent_cid"] = r_stored["regent_cid"]
                    x["decreed_by"] = r_stored.get("decreed_by") or r_stored["regent_cid"]
            if regent_cid:
                x.setdefault("regent_cid", regent_cid)
                x.setdefault("decreed_by", regent_cid)
                if x.get("line"):
                    x["line"] = _regent_account_text(x["line"])
        row = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail", {"id": ev_id})
        det = json.loads((row or ["{}"])[0] or "{}")
        rec = det.get("resolution")
        if not isinstance(rec, dict):
            return
        if account:
            if regent_cid:
                account = _regent_account_text(account)
            rec["account"] = account
        if regent_cid:
            rec["regent_cid"] = regent_cid
            rec["decreed_by"] = regent_cid
            if verdict == "advised" and items:
                if any(x.get("verdict") == "carried" for x in items):
                    verdict = "carried"
                elif any(x.get("verdict") == "rejected" for x in items):
                    verdict = "rejected"
        rec["verdict"] = verdict
        rec["items"] = [{k: v for k, v in x.items() if k in
                         ("matter_id", "kind", "verdict", "applied", "from_agenda",
                          "line", "votes", "regent_cid", "decreed_by")} for x in items or []]
        det["resolution"] = rec
        conn.execute("MATCH (e:EventNode {id: $id}) SET e.detail = $d",
                     {"id": ev_id, "d": json.dumps(det)})
    except Exception as exc:
        print(f"[council] the sitting's resolution was not amended: {exc}")


def hall_words(room_name):
    """"the Council Hall" - the room with its article, never "the The ..."."""
    return "the " + the(room_name or "council chamber")


def held_when(closed_abs):
    """When, in a person's words, a sitting that rose at this minute rose."""
    hour = (int(closed_abs) % 1440) // 60
    if hour < 12:
        return "this morning"
    if hour < 17:
        return "this afternoon"
    return "this evening"


def last_held(conn, fort_id, now_min):
    """The council that sat and rose TODAY, or None - the fact the household
    must not lose: until now only `upcoming()` ever put the council in anyone's
    mouth, so once a sitting was held every soul went on talking of it as still
    to come (the early-convene bug left the event 'scheduled', and even a
    properly closed one simply vanished from every prompt).

    The most recently resolved `council_sitting` of the fort whose closing
    minute falls on the same game day as `now_min` and is not in the future.
    The closing minute is `detail['closed_abs']`, else the resolution's, else
    the sitting's scheduled end. (A sitting opened early, in the half hour
    before its hour, rose BEFORE its abs_minute - hence the CALL_LEAD_MIN
    allowance on the read; `closed <= now_min` below is the real test.) Returns
      {id, room_name, closed_abs, when, in_absentia, left_early, account,
       matter_line, detail}
    where `account` is the resolution's own account, else its counsel (an
    adjourned sitting's counsel is third person), else ''.
    """
    now_min = int(now_min)
    day0 = (now_min // 1440) * 1440
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'resolved' "
            "AND e.abs_minute >= $lo AND e.abs_minute <= $hi "
            "RETURN e.id, e.abs_minute, e.duration_min, e.room_name, e.detail "
            "ORDER BY e.abs_minute DESC, e.id",
            {"f": fort_id, "lo": day0 - 1440, "hi": now_min + CALL_LEAD_MIN})
    except Exception as exc:
        print(f"[council] held sittings unreadable: {exc}")
        return None
    best = None
    while res.has_next():
        eid, abs_min, dur, rname, detail = res.get_next()
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        if not isinstance(det, dict):
            det = {}
        rec = det.get("resolution")
        rec = rec if isinstance(rec, dict) else {}
        closed = det.get("closed_abs")
        if closed is None:
            closed = rec.get("closed_abs")
        try:
            closed = int(closed) if closed is not None \
                else int(abs_min) + int(dur or 0)
        except (TypeError, ValueError):
            closed = int(abs_min) + int(dur or 0)
        if closed // 1440 != now_min // 1440 or closed > now_min:
            continue
        if best is not None and closed <= best["closed_abs"]:
            continue
        best = {"id": eid, "room_name": rname, "closed_abs": closed,
                "when": held_when(closed),
                "in_absentia": bool(rec.get("in_absentia")),
                "left_early": bool(rec.get("left_early")),
                "account": str(rec.get("account") or rec.get("counsel") or ""),
                "matter_line": str(det.get("matter_line") or ""),
                "detail": det}
    return best


def sit_without_lord(conn, fort_id, now_min, locations=None):
    """A SITTING THE LORD NEVER ATTENDS: the table sits without him and rises.

    Every `council_sitting` of the fort still 'scheduled' whose hour passed
    ABSENT_CUTOFF_MIN ago is closed through `dooms_without_you` (the officer's
    keyed die - a replay lands the same way), its hall orders are released, and
    - if it is recent - the world is told: the councillors remember it and go
    to tell the lord, a page brings him word, the household talks of it as held.

    SKIPPED, whatever the hour:
      * while the formal register is live (the lord is sitting, or a sitting is
        live): close() clears that register unconditionally, which is right for
        an adjourn and would be wrong under a sitting in progress;
      * a sitting whose room the lord is standing in: he may be about to take
        his seat (the notice's "open the sitting" still stands before him).

    THE LORD IN THE KEEP: THE TABLE SITS LIVE (bug inbox 10-21 eve, user: "a
    sitting the lord never came to takes the LLM path"). When he is in the
    castle, no long skip runs and the sitting's span is not yet over, the
    sitting is not closed here: it is OPENED LIVE (open_without_lord) as if he
    had sat and excused himself, and council_absent's pump puts, debates and
    divides by the model; it rises through main._rise_the_sitting. Its cutoff
    runs from the hour, or from the CALL when the table was called late (and
    an uncalled table waits for its call - call_the_table, beside this in
    on_tick). The mechanical close below is kept ONLY for a lord away from the
    castle, a clock jump past the sitting's whole span, and a day+ skip.

    Returns the list of sitting ids closed (a sitting opened live is not).
    """
    try:
        import parley_session
        if parley_session.formal_live():
            return []
    except Exception:
        pass
    pid = _player_id(conn)
    reg = None
    under_reg = False
    if pid:
        try:
            from db import regency
            reg = regency.regent_of(conn, pid)
            under_reg = bool(reg and reg.get("regent_cid")) or regency.under_regency(conn, pid)
            if not under_reg:
                regency.end_if_over(conn, pid)
        except Exception:
            reg = None
            under_reg = False
    cut = int(now_min) if under_reg else int(now_min) - ABSENT_CUTOFF_MIN
    try:
        res = conn.execute(
            "MATCH (e:EventNode) WHERE e.type = 'council_sitting' "
            "AND e.fort_id = $f AND e.state = 'scheduled' "
            "AND e.abs_minute <= $cut "
            "RETURN e.id, e.abs_minute, e.duration_min, e.room_id, "
            "e.room_name, e.detail ORDER BY e.abs_minute, e.id",
            {"f": fort_id, "cut": cut})
        rows = []
        while res.has_next():
            rows.append(res.get_next())
    except Exception as exc:
        print(f"[council] overdue sittings unreadable: {exc}")
        return []
    if not rows:
        return []
    if locations is None:
        try:
            import tick_engine
            locations = tick_engine._get_locations()
        except Exception:
            locations = {}
    lord_at = (locations or {}).get(pid) if pid else None
    if pid and not lord_at:
        # The live dict may not hold him yet (a load into the hall); the graph
        # edge does.
        try:
            lrow = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                              "(l:LocationNode) RETURN l.id ORDER BY l.id",
                        {"p": pid})
            lord_at = lrow[0] if lrow else None
        except Exception:
            lord_at = None
    # IS HE IN THE KEEP, with the keep's own clock running (bug inbox 10-21
    # eve)? Only then can a sitting he never came to sit live: the table's
    # driver is stepped by this fort's idle pump.
    lord_home = _lord_in_keep(conn, fort_id, lord_at)
    long_skip = bool(LONG_SKIP.get("on"))
    try:
        from db import needs as _needs_sw
        long_skip = long_skip or bool(getattr(_needs_sw, "SPAN_SUSPEND", False))
    except Exception:
        pass
    closed, rooms, silent = [], set(), 0
    live_pick = None
    for eid, abs_min, dur, rid, rname, detail in rows:
        abs_min, dur = int(abs_min), int(dur or 0)
        if not under_reg and lord_at and rid and lord_at == rid:
            continue
        try:
            det = json.loads(detail or "{}")
        except (TypeError, ValueError):
            det = {}
        if not isinstance(det, dict):
            det = {}
        if not under_reg:
            det = _clean_stale_regent_det(conn, det, eid=eid)
        # A LATE CALL MOVES THE SPAN WITH IT (Argon, 10-21 eve): a table called
        # 95 minutes into a 120-minute sitting reached the span's end 25
        # minutes after its call - before the lord's half hour was out - and
        # was closed mechanically with him in the keep. Its span runs from the
        # call, as its cutoff does (_live_span_end; open_without_lord ends the
        # register on the same minute). Under regency (Phase F2), a child at
        # court cannot convene, so the sitting opens live at max(abs_min, call)
        # with no ABSENT_CUTOFF_MIN wait and the regent in the chair.
        if (lord_home and not long_skip
                and int(now_min) < _live_span_end(abs_min, dur, det)):
            # THE LIVE PATH. The cutoff from the CALL when the call came late
            # (the report: called 15:16 for 15:00 - he is owed his half hour
            # from the moment he could have known); a table not yet called is
            # called by call_the_table in this same tick, and waits from then.
            _called = det.get("called")
            if (_called is None or _called is False) and under_reg and int(now_min) >= abs_min:
                try:
                    call_the_table(conn, fort_id, now_min, locations=locations)
                    crow = _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.detail",
                                {"id": eid})
                    if crow and crow[0]:
                        det = json.loads(crow[0])
                        _called = det.get("called")
                except Exception:
                    pass
                if _called is None or _called is False:
                    _called = abs_min
            if _called is None or _called is False:
                continue
            try:
                _called = int(_called)
            except (TypeError, ValueError):
                _called = abs_min
            _wait = 0 if under_reg else ABSENT_CUTOFF_MIN
            if int(now_min) < max(abs_min, _called) + _wait:
                continue
            if live_pick is None:
                live_pick = (eid, abs_min, dur, rid, rname, det)
            continue                # one register: the next waits its turn
        seated = [
            {"cid": m.get("cid"), "name": m.get("name") or "",
             "seat": m.get("seat") or ""}
            for m in (det.get("seats") or [])
            if isinstance(m, dict) and m.get("cid")
            and (under_reg or not (m.get("seat") == "Regent" or m.get("regent_stamp")))
        ]
        if not seated:
            seated = [{"cid": c, "name": "", "seat": ""} for c in
                      (det.get("congregation") or []) if c]
        chair = ({"cid": det.get("chair"), "name": det.get("chair_name")}
                 if det.get("chair") and (under_reg or not det.get("regent_stamp"))
                 else None)
        if not under_reg and (not chair or not chair.get("cid")):
            chair = _chair_for_cids(conn, [m["cid"] for m in seated if m.get("cid")])
        if under_reg and pid:
            try:
                from db import regency
                reg = regency.regent_of(conn, pid)
            except Exception:
                reg = None
            if reg and reg.get("regent_cid"):
                rcid = reg["regent_cid"]
                nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                            {"id": rcid})
                rname_reg = (nrow[0] if nrow and nrow[0] else "")
                chair = {"cid": rcid, "name": rname_reg}
                all_cids = [m["cid"] for m in seated if m.get("cid")]
                barred = _barred_cids(conn, all_cids) if all_cids else {}
                alive_cids = set()
                if all_cids:
                    for r_al in _rows(
                        conn,
                        "MATCH (c:Character) WHERE c.id IN $ids "
                        "AND coalesce(c.is_dead, false) = false RETURN c.id",
                        {"ids": all_cids},
                    ):
                        alive_cids.add(r_al[0])
                seated = [
                    m for m in seated
                    if m["cid"] == rcid
                    or (m["cid"] in alive_cids and m["cid"] not in barred
                        and m.get("seat") != "Regent" and not m.get("regent_stamp"))
                ]
                if not any(m["cid"] == rcid for m in seated):
                    seated.insert(0, {"cid": rcid, "name": rname_reg,
                                      "seat": "Regent", "regent_stamp": True})
                else:
                    seated = (
                        [m for m in seated if m["cid"] == rcid]
                        + [m for m in seated if m["cid"] != rcid]
                    )
                det["chair"] = rcid
                det["chair_name"] = rname_reg
                det["regent_stamp"] = True
                det["congregation"] = [m["cid"] for m in seated]
                det["seats"] = [
                    {
                        "cid": m["cid"],
                        "name": m.get("name") or "",
                        "seat": m.get("seat") or ("Regent" if m["cid"] == rcid else ""),
                        **({"regent_stamp": True}
                           if (m.get("regent_stamp") or m.get("seat") == "Regent") else {}),
                    }
                    for m in seated
                ]
                try:
                    conn.execute(
                        "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.subject_id = $s",
                        {"id": eid, "d": json.dumps(det), "s": rcid},
                    )
                except Exception:
                    pass
        # A RECENT sitting is the one whose agenda the table takes; a backlog
        # from long ago closes without ceremony and touches nothing.
        recent_win = max(ABSENT_TELL_WINDOW_MIN, 1440) if under_reg else ABSENT_TELL_WINDOW_MIN
        # IN A SPAN each day step jumps a whole day, so a sitting called for
        # 16:00 is first seen as overdue ~17h later - past the 12h tell window
        # - and was closed "without ceremony": no weighing, no minutes letter
        # (user 11-04). Every sitting a span step closes is the day's own.
        try:
            from db import needs as _needs_sp
            _in_span = bool(getattr(_needs_sp, "SPAN_SUSPEND", False))
        except Exception:
            _in_span = False
        if _in_span:
            recent_win = max(recent_win, 1440 + 720)
        recent = abs_min + dur + recent_win > int(now_min)
        title_id = ""
        if recent and pid:
            try:
                from db import matters
                title_id = matters.council_title_id(conn, pid, fort_id)
            except Exception as exc:
                print(f"[council] the absent table's title was not read: {exc}")
        baked_spec = det.get("matter_spec") if recent else None
        if isinstance(baked_spec, dict) and baked_spec.get("kind") and title_id:
            try:
                from db import council_recs as _cr_sw
                # A rec is keyed by its matter, not its motion: find the one
                # whose MOTION is this baked spec (council_recs._norm's shape).
                _bucket = _cr_sw._store(_cr_sw._fe()._load_state(conn), title_id)
                _bargs = baked_spec.get("args") or {}
                _brec = next((r for r in _bucket.values()
                              if isinstance(r, dict)
                              and (r.get("motion") or {}).get("kind") == baked_spec["kind"]
                              and ((r.get("motion") or {}).get("args") or {}) == _bargs),
                             None)
                if isinstance(_brec, dict) and (
                    _brec.get("ev_id") == eid
                    or _brec.get("applied")
                    or _brec.get("status") in ("sealed", "refused")
                ):
                    baked_spec = None
            except Exception:
                pass
        account_detail, _minuted = "", False
        has_biz = bool(isinstance(baked_spec, dict) and baked_spec.get("kind"))
        if not has_biz and recent and pid and title_id:
            try: from db import council_absent as _ca_hb; has_biz = _ca_hb.has_structured_business(conn, pid, title_id, baked_spec=baked_spec)
            except Exception: has_biz = False
        if has_biz:
            doom = dooms_without_you(conn, eid, seated, chair, now_min, pid=pid, title_id=title_id, baked_spec=baked_spec)
            verdict = doom.get("verdict") or "deferred"
            said = _VERDICT_WORDS.get(verdict, _VERDICT_WORDS["deferred"])
            outcome = {**{k: v for k, v in doom.items() if k != "items"}, "attended": [m["cid"] for m in seated], "in_absentia": True, "closed_abs": int(now_min), "account": f"The table {said} without the lord."}
        else:
            verdict, said = "no_business", "found no business to weigh"
            outcome = {"attended": [m["cid"] for m in seated], "in_absentia": True, "empty_sitting": True, "verdict": verdict, "closed_abs": int(now_min), "account": "The council met briefly; no business stood before the table."}
        try:
            close(conn, eid, outcome, now_min)
        except Exception as exc:
            print(f"[council] {eid} could not be closed: {exc}")
            continue
        closed.append(eid)
        # POST-COMMIT of the close: the table WEIGHS what the lord tabled (and
        # the dawn's own structured matter) and ADVISES - nothing is carried
        # out (bug inbox 10-21: "they make a decision, but present it to me to
        # be approved"). The same driver as a sitting he walked out of, taken
        # mechanically: the register is not live for a sitting he never came
        # to. The account the household is told follows it.
        if has_biz and recent and pid and title_id:
            try:
                from db import council_absent
                acct, items, adv = council_absent.headless_sitting(
                    conn, eid, [m["cid"] for m in seated],
                    (chair or {}).get("cid"), pid, title_id, now_min,
                    baked_spec=baked_spec,
                    baked_line=str(det.get("matter_line") or ""),
                    baked_matter_id=str(det.get("matter_id") or ""))
                if items:
                    verdict = adv
                    if under_reg:
                        acct = _regent_account_text(acct)
                    account_detail = acct
                    said = "weighed the lord's business"
                    if _in_span:
                        SPAN_SAT_WITHOUT.append(eid)
                    amend_resolution(
                        conn, eid,
                        (f"The table {said} without the lord. " + acct).strip(),
                        verdict, items)
                    if under_reg:
                        if any(x.get("verdict") == "carried" for x in items):
                            verdict = "carried"
                        elif any(x.get("verdict") == "rejected" for x in items):
                            verdict = "rejected"
                    # The chair's minutes go to the lord for a sitting he
                    # never came to, as for one he left (Argon 10-21).
                    try:
                        import mainref
                        _m_lt = mainref.live_main()
                        facts = council_absent.letter_facts(conn, {
                            "ev_id": eid, "chair_id": (chair or {}).get("cid") or "",
                            "seated": [m["cid"] for m in seated], "room_id": rid,
                            "title_id": title_id,
                            "keys": [x.get("key") for x in items if x.get("key")],
                            "started_abs": None, "rose_abs": int(now_min)})
                        # THE SITTING'S OWN MINUTES (WP-MINUTES): the letter's
                        # items now, the chair's note as their words when it lands
                        from db import council_cover as _cc_mn
                        # (under regency the regent sealed them: no advice
                        # waits on the lord; dated the sitting's own day)
                        _minuted = _cc_mn.write_minutes(conn, eid, _cc_mn.minutes_from_facts(
                            conn, facts, advised=not under_reg, when=de.date_of_abs(abs_min)))
                        facts["ev_id"] = eid
                        lid = council_absent.write_letter(
                            conn, getattr(_m_lt, "ai_client", None) if _m_lt else None,
                            facts, chair_id=(chair or {}).get("cid"), lord_id=pid)
                        if under_reg and lid:
                            _seal_regent_minutes_letter(conn, lid)
                    except Exception as _lx:
                        print(f"[council] the chair's minutes were not sent for {eid}: {_lx}")
            except Exception as exc:
                print(f"[council] the absent table's business failed for {eid}: {exc}")
        # A sitting that weighed nothing is minuted too: who sat, and no matter.
        if recent and not _minuted:
            try:
                from db import council_absent as _ca_mn, council_cover as _cc_mn
                _cc_mn.write_minutes(conn, eid, _cc_mn.minutes_from_facts(
                    conn, _ca_mn.letter_facts(conn, {
                        "chair_id": (chair or {}).get("cid") or "",
                        "seated": [m["cid"] for m in seated], "room_id": rid}),
                    when=de.date_of_abs(abs_min)))
            except Exception as exc:
                print(f"[council] the minutes of {eid} were not written: {exc}")
        if rid:
            rooms.add(rid)
        # The page may be carrying the summons to a meeting that is now over.
        try:
            from db import word as _word
            _word.lapse_council_word(conn, eid)
        except Exception as exc:
            print(f"[council] the council word was not lapsed: {exc}")
        if recent and has_biz:      # skip absenteeism accusation on empty sittings (0 structured items)
            _tell_absent(conn, fort_id, eid, rname, det, seated, verdict, said,
                         now_min, account_detail)
        else:
            silent += 1
    # THE HALL, ONCE PER ROOM - but not under a table being called to the same
    # room right now (today's sitting): release_the_hall lifts every unauthored
    # order aimed at the room, and an old sitting's backlog must not undo it.
    for rid in rooms:
        try:
            g = gathering(conn, fort_id, now_min)
            if g and g.get("room_id") == rid:
                continue
            release_the_hall(conn, rid)
        except Exception as exc:
            print(f"[council] the hall stayed shut: {exc}")
    if silent:
        print(f"[council] {silent} old sitting(s) closed unattended, "
              f"without ceremony")
    # AFTER every close above (close() clears the register unconditionally,
    # and would take a sitting just opened live down with it).
    if live_pick is not None:
        try:
            open_without_lord(conn, fort_id, *live_pick, now_min=now_min,
                              locations=locations)
        except Exception as exc:
            print(f"[council] the table could not sit without the lord: {exc}")
    return closed


def _live_span_end(abs_min, dur, det):
    """Where a sitting's span ends for the table sitting without the lord: its
    hour plus its duration, or - when the table was called late - the call
    plus its duration (Argon, 10-21 eve). A table never called keeps its
    scheduled span."""
    end = int(abs_min) + int(dur or 0)
    called = (det or {}).get("called") if isinstance(det, dict) else None
    if called is None or called is False or called is True:
        return end
    try:
        return max(end, int(called) + int(dur or 0))
    except (TypeError, ValueError):
        return end


def _lord_in_keep(conn, fort_id, lord_at):
    """Is the lord inside this fort, not on the road? (bug inbox 10-21 eve:
    a sitting he never came to sits live only while he is in the castle - the
    fort's idle pump is what steps the table's driver.)"""
    if not lord_at:
        return False
    try:
        from db import idle_engine as _ie_k
        if _ie_k.fort_of_room(conn, lord_at) != fort_id:
            return False
    except Exception:
        return False
    # Only a sitting at HIS OWN seat is his to sit live: lodged at another
    # castle he stands in the host's keep, and a sitting minted there (seed_day
    # names the Player ruler of whatever fort it seeds) must not treat him as
    # presiding because he is under that roof (lord-abroad, user 11-05).
    try:
        from db import word as _word_k
        _seat_k = _word_k.seat_of(conn, _word_k._player(conn))
        if _seat_k and _seat_k != fort_id:
            return False
    except Exception:
        pass
    try:
        import tick_engine as _te_k
        if any(x.get("v") == 2 and x.get("is_player")
               for x in (_te_k._load_journeys() or [])):
            return False
    except Exception:
        pass
    return True


def open_without_lord(conn, fort_id, eid, abs_min, dur, rid, rname, det,
                      now_min=None, locations=None):
    """OPEN A SITTING THE LORD NEVER CAME TO, LIVE (bug inbox 10-21 eve).

    The register is set for the sitting as /api/council/convene sets it -
    chair, seated, room, its own end - but with nobody's talk opened and
    nobody moved (the table was summoned at the call and walked; the quorum
    wait in council_absent.pump_step still holds the business until half of
    them stand in the hall). Then exactly the state an excused lord leaves: the
    excusal stamped with him NOT in the hall, the table's own driver begun on
    an empty transcript (nothing was said in his hearing), the hall closed,
    the page's summons lapsed. Marked `absentia` on the register, so the rising
    (main._rise_the_sitting, lord_present=False, via council_rise_check) tells
    it as sat without him. He may walk in and listen, or rejoin
    (parley_session.lord_at_board / rejoin_board -> council_absent.on_rejoin).
    Returns the sitting id, or None when there is no table to seat."""
    import parley_session as ps_ow
    if ps_ow.formal_live():
        return None
    now_min = int(now_min if now_min is not None else de.now_abs(conn))
    pid = _player_id(conn)
    reg = None
    if pid:
        try:
            from db import regency
            reg = regency.regent_of(conn, pid)
            if not reg or not reg.get("regent_cid"):
                regency.end_if_over(conn, pid)
                det = _clean_stale_regent_det(conn, det, eid=eid)
        except Exception:
            reg = None
    under_reg_ow = bool(reg and reg.get("regent_cid"))
    seat_dicts = [
        m for m in (det.get("seats") or [])
        if isinstance(m, dict) and m.get("cid")
        and (under_reg_ow or not (m.get("seat") == "Regent" or m.get("regent_stamp")))
    ]
    seated = [m["cid"] for m in seat_dicts]
    if not seated:
        seated = [c for c in (det.get("congregation") or []) if c]
    chair_id = (det.get("chair")
                if (under_reg_ow or not det.get("regent_stamp")) else None) or None
    if not under_reg_ow and not chair_id and seated:
        ch_ow = _chair_for_cids(conn, seated)
        chair_id = (ch_ow or {}).get("cid") or seated[0]
    in_hall = False
    if pid:
        if under_reg_ow:
            chair_id = reg["regent_cid"]
            nrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                        {"id": chair_id})
            rname_reg = (nrow[0] if nrow and nrow[0] else "")
            barred = _barred_cids(conn, seated) if seated else {}
            alive_cids = set()
            if seated:
                for r_al in _rows(
                    conn,
                    "MATCH (c:Character) WHERE c.id IN $ids "
                    "AND coalesce(c.is_dead, false) = false RETURN c.id",
                    {"ids": seated},
                ):
                    alive_cids.add(r_al[0])
            stale_reg_cids = {
                m["cid"] for m in seat_dicts
                if m.get("cid") != chair_id
                and (m.get("seat") == "Regent" or m.get("regent_stamp"))
            }
            seated = [
                c for c in seated
                if c == chair_id
                or (c in alive_cids and c not in barred and c not in stale_reg_cids)
            ]
            if chair_id not in seated:
                seated.insert(0, chair_id)
            else:
                seated = [chair_id] + [c for c in seated if c != chair_id]
            by_cid = {m["cid"]: m for m in seat_dicts if m.get("cid")}
            det["chair"] = chair_id
            det["chair_name"] = rname_reg
            det["regent_stamp"] = True
            det["congregation"] = list(seated)
            det["seats"] = [
                {
                    "cid": c,
                    "name": (rname_reg if c == chair_id else (by_cid.get(c, {}).get("name") or "")),
                    "seat": (by_cid.get(c, {}).get("seat") or ("Regent" if c == chair_id else "")),
                    **({"regent_stamp": True}
                       if (c == chair_id and c not in by_cid)
                       or by_cid.get(c, {}).get("regent_stamp") else {}),
                }
                for c in seated
            ]
            try:
                conn.execute(
                    "MATCH (e:EventNode {id: $id}) SET e.detail = $d, e.subject_id = $s",
                    {"id": eid, "d": json.dumps(det), "s": chair_id},
                )
            except Exception:
                pass
        lord_at = (locations or {}).get(pid) if isinstance(locations, dict) else None
        if not lord_at:
            try:
                lrow = _one(conn, "MATCH (c:Character {id: $p})-[:LOCATED_IN]->"
                                  "(l:LocationNode) RETURN l.id ORDER BY l.id",
                            {"p": pid})
                lord_at = lrow[0] if lrow else None
            except Exception:
                lord_at = None
        if lord_at and rid and lord_at == rid and not can_convene(conn, pid):
            in_hall = True
    if len(seated) < 2:
        return None
    # from the call when the call came late (sit_without_lord's own span)
    ends = _live_span_end(abs_min, dur, det)
    ps_ow.set_formal(True, chair_id=chair_id, ev_id=eid,
                     ends_abs=ends, seated=seated, room_id=rid or "")
    ps_ow.set_matter_line(str(det.get("matter_line") or ""))
    ps_ow.set_matter_spec(det.get("matter_spec") or None)
    ps_ow.set_matter_id(str(det.get("matter_id") or ""))
    ps_ow.set_absentia(True)
    ps_ow.set_excused(now_min, in_hall=in_hall)
    # a fresh sitting: nothing is on any floor (as convene does)
    try:
        from db import matters as _mt_ow
        _mt_ow.begin_sitting()
        _mt_ow.clear_floor(conn)
    except Exception as exc:
        print(f"[council] the floor was not cleared for {eid}: {exc}")
    try:
        from db import council_absent as _ca_ow
        _ca_ow.begin(conn, history_lines=[], now_min=now_min)
    except Exception as exc:
        print(f"[council] the table's driver was not begun for {eid}: {exc}")
    if rid:
        try:
            close_the_hall(conn, rid, now_min, until_abs=ends)
        except Exception as exc:
            print(f"[council] the hall was not closed for {eid}: {exc}")
    try:
        from db import word as _word_ow
        _word_ow.lapse_council_word(conn, eid)
    except Exception as exc:
        print(f"[council] the council word was not lapsed: {exc}")
    # A background talk among the seated is over: they are at the board now
    # (Argon 10-21 eve), and a keep runs one background scene at a time.
    try:
        from db import npc_scene as _ns_ow
        _sc = _ns_ow.live()
        if _sc and (_sc.get("room") == rid
                    or set(_ns_ow.member_cids(_sc)) & set(seated)):
            _ns_ow.close("the council sits")
    except Exception as exc:
        print(f"[council] a talk among the table was not ended: {exc}")
    print(f"[council] {eid}: the lord never came - the table sits without him "
          f"in {hall_words(rname)} until "
          f"{(ends % 1440) // 60:02d}:{ends % 60:02d} ({len(seated)} seated)")
    return eid


def _tell_absent(conn, fort_id, ev_id, room_name, det, seated, verdict, said,
                 now_min, detail=""):
    """The world learns that the council sat without the lord. Each step is
    its own try: one failing must not cost the rest."""
    try:
        from db import regency as _reg_ta
        _pid_ta = _player_id(conn)
        if _pid_ta and _reg_ta.under_regency(conn, _pid_ta):
            detail = _regent_account_text(detail)
            _seal_regent_minutes_letter(conn)
    except Exception:
        pass
    hall = hall_words(room_name)
    cids = [m["cid"] for m in seated]
    ie = None
    try:
        from db import idle_engine as ie
    except Exception as exc:
        print(f"[council] the table could not be told: {exc}")
    # a. EACH COUNCILLOR REMEMBERS IT (the established door for a mechanical
    #    act memory: idle_engine._write_event_memory, short term, third person facts).
    if ie is not None:
        for cid in cids:
            try:
                ie._write_event_memory(
                    conn, cid,
                    f"The lord's council sat in {hall} without the lord, who "
                    f"never came; the table {said}.", now_min)
            except Exception as exc:
                print(f"[council] {cid} kept no memory of the sitting: {exc}")
        # b. AND GOES TO TELL HIM.
        try:
            ie.on_council_close(
                cids, now_min, ev_id=ev_id,
                matter=str(det.get("matter_line") or ""),
                verdict=f"{said} without the lord, who never came")
        except Exception as exc:
            print(f"[council] the afterwards was skipped: {exc}")
    # c. WORD TO THE LORD, by a servant's mouth (db/word.py - the one door).
    #    A node of its own, not the sitting's: the sitting's `word` slot holds
    #    the "council gathers" word (one record per event, idempotent) and the
    #    lord KNOWS_RUMOR that node once told, so a second word on it would be
    #    silently dropped in exactly the case that matters.
    try:
        from db import word as _word
        from db.household_generator import page_of
        pid = _word._player(conn)
        fact = (f"The council sat in {hall} without the lord and has risen; "
                f"the table {said} in his absence."
                + (f" {detail}" if detail else ""))
        _word.send_word(
            conn, facts=[fact], subjects=[], origin_id=fort_id,
            scope=_word.HERE, kind="council_held",
            bearer=(page_of(conn, pid) if pid else None) or "",
            urgent=True, at_minute=now_min,
            until=(int(now_min) // 1440 + 1) * 1440)
    except Exception as exc:
        print(f"[council] the lord was not sent word: {exc}")
    # d.
    print(f"[council] {ev_id} sat without the lord: {verdict}")

