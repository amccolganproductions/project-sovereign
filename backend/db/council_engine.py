"""
Council engine — the council IS the ruler's own (CK3 rule).

World-gen mints a court for the player AND for their liege; every court
character carries `council_of` = the cid of the ruler whose seat they hold
(stamped in population_engine.generate_court). This module is the runtime
half:

- ensure_schema:            the council_of column on legacy worlds.
- stamp_legacy_council_of:  pre-council worlds had ONE court — the liege's
                            when a liege exists, else the sovereign player's.
                            Stamp those officers so panels can tell whose
                            council a soul sits on.
- ensure_council(ruler):    mint any missing core officers for ONE ruler —
                            the lazy skeleton for "every ruler keeps a
                            council". Call it for any ruler the moment a
                            feature needs their officers; nothing mints
                            realm-wide up front.
- ensure_player_council:    boot audit — the player always has their own.

Minted officers are placeholder characters with real names, homed at their
ruler's seat; the standard on-demand enrichment path fleshes them out the
first time anyone speaks to them.
"""
import datetime
import random
import zlib

from db.generate_rulers import _seat_for
from db.placeholder_generator import insert_placeholder_char
from db import household_generator as _hg
from db import religion_catalog as _religion_catalog
from db.name_knowledge import ensure_knows_name

CORE_ROLES = ["Chancellor", "Marshal", "Steward", "Spymaster"]

# Roles only ever minted by generate_court — safe to claim for the one legacy
# court. Clergy titles are deliberately absent (a village priest must not be
# stamped into anyone's council); household staff are excluded by role.
_LEGACY_COURT_ROLES = set(CORE_ROLES) | {
    "Seneschal", "Advisor", "Physician", "Captain of the Guard", "Jester",
    "Master of Hounds", "Food Taster", "Antiquarian", "Executioner",
    "Astrologer", "Court Musician", "Master of Swans", "Cupbearer",
}


def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def ensure_schema(conn):
    if conn.__dict__.get("_sov_ddl_council_engine"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    try:
        conn.execute("ALTER TABLE Character ADD council_of STRING DEFAULT ''")
    except Exception:
        pass  # already present
    conn.__dict__["_sov_ddl_council_engine"] = True


def _captain_seat_ruler(conn, cid, rulers):
    """The ruler (in `rulers`) whose seat `cid` serves as Captain of the Guard."""
    try:
        from db import household_roles as _hr
        from db import knights as _kn
        from db import captain as _cap
        fid = _hr.fort_of(conn, cid) or _hg._fort_around(conn, cid)
        if not fid:
            return None
        if _kn.is_player_fort(conn, fid):
            pid = _kn.player_id(conn)
            if pid and pid in rulers:
                return pid
        lord = _hr.lord_of_keep(conn, fid)
        if lord and lord in rulers:
            return lord
        lord = _cap._seat_lord_of_fort(conn, fid)
        if lord and lord in rulers:
            return lord
    except Exception:
        pass
    return None


def stamp_unstamped_captains(conn):
    """Stamp council_of on every living Captain of the Guard who has none yet
    (a captain minted or refilled mid-game). The NARROW path: one query, and
    nothing more when there is no such captain - which is almost always.

    ensure_council and officer_missions.seat_holder call this, never the full
    stamp_legacy_council_of: that pass runs a world-wide captain doctor and
    scans every living soul, and ensure_council runs for every ruler on every
    pass - unvisited NPC seats never have a captain, so it fired ~34 times a
    pass (~75k queries; enrich_tier_probe timed out, the finance soak slowed)."""
    rows = _rows(conn,
                 "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
                 "AND coalesce(c.council_of, '') = '' "
                 "AND 'Captain of the Guard' IN c.roles RETURN c.id ORDER BY c.id")
    if not rows:
        return 0
    from db import lieges
    rulers = set(lieges.top_tiers_of(conn))
    stamped = 0
    for (cid,) in rows:
        seat_lord = _captain_seat_ruler(conn, cid, rulers)
        if seat_lord:
            conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                         {"id": cid, "o": seat_lord})
            stamped += 1
    if stamped:
        try:      # a request scope (captain.request_scope) may hold pre-stamp seat residents / captains
            from db import captain as _cap
            _cap.invalidate_request_scope()
        except Exception:
            pass
    return stamped


def stamp_legacy_council_of(conn):
    """Claim the pre-ownership world's single court for its true ruler, and
    stamp every seat's Captain of the Guard onto his ruler's council (K5c).
    The boot doctor's pass (world_doctors); mid-game callers use the narrow
    stamp_unstamped_captains."""
    ensure_schema(conn)
    # The captain doctor once per connection (it is world-wide).
    cdict = getattr(conn, "__dict__", None)
    if not (isinstance(cdict, dict) and cdict.get("_sov_captains_doctored")):
        try:
            _hg.doctor_captains(conn)
        except Exception:
            pass
        if isinstance(cdict, dict):
            cdict["_sov_captains_doctored"] = True
    already_owned = _one(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              "RETURN c.id ORDER BY c.id LIMIT 1") is not None
    from db import lieges
    _lg = lieges.player_liege(conn)  # derived from the title chain, not a stamped role
    owner_row = ((_lg,) if _lg else None) \
        or _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                      "RETURN c.id ORDER BY c.id LIMIT 1")
    owner = owner_row[0] if owner_row else None
    stamped = 0
    rulers = set(lieges.top_tiers_of(conn))
    for cid, roles, council_of in _rows(
            conn,
            "MATCH (c:Character) WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.roles, coalesce(c.council_of, '') ORDER BY c.id"):
        roles = roles or []
        # A ruler is one who HOLDS a title (lieges.top_tiers_of), never the
        # stamped 'Ruler' / 'Liege' role a deposed lord keeps.
        if council_of or "Player" in roles or cid in rulers:
            continue
        # K5c exception: a Household soul whose roles hold 'Captain of the
        # Guard' at a seat whose holder is a ruler gets council_of = that
        # ruler. Every other Household soul is castle staff, not council, and
        # must keep the skip so they are never claimed into a council.
        if "Household" in roles:
            if "Captain of the Guard" in roles:
                seat_lord = _captain_seat_ruler(conn, cid, rulers)
                if seat_lord:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                                 {"id": cid, "o": seat_lord})
                    stamped += 1
            continue
        if "Captain of the Guard" in roles:
            seat_lord = _captain_seat_ruler(conn, cid, rulers) or (owner if not already_owned else None)
            if seat_lord:
                conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                             {"id": cid, "o": seat_lord})
                stamped += 1
            continue
        if already_owned or not owner:
            continue
        if any(r in _LEGACY_COURT_ROLES for r in roles):
            conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                         {"id": cid, "o": owner})
            stamped += 1
    if stamped:
        print(f"[council] stamped the legacy court: {stamped} officer(s) -> {owner}")
    return stamped


def _ruler_seat(conn, ruler_cid):
    """The ruler's HOME seat — county title first (the Duke/King _seat_for
    deliberately avoids the player's castle, which is wrong for a home)."""
    tier_rank = {"Count": 0, "Duke": 1, "King": 2}
    titles = _rows(conn,
                   "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                   "RETURN t.id, t.tier", {"id": ruler_cid})
    for tid, _tier in sorted(titles, key=lambda r: tier_rank.get(r[1], 3)):
        seat = _seat_for(conn, tid)
        if seat:
            return seat
    return None


def _mint_officer(conn, ruler_cid, seat_id, role, faith, salt="", day=None):
    """One deterministic officer for (ruler, role) — replayable, like the
    household's hire_replacement.

    `salt` (macro-economy M4): a seat that was emptied by a dismissal must not
    mint the SAME man again (the id is keyed on ruler + role, so the fired
    soul would be found 'already minted' and never seated) - the ruler AI
    passes the simulated day, which gives a different soul that is still
    replayable. `day` (an ordinal) dates the mint when the caller replays a
    month: GameState.current_date does not move day by day in a catch-up."""
    def _ids(sl):
        sk = f"council|{ruler_cid}|{role}" + (f"|{sl}" if sl else "")
        hh = zlib.crc32(sk.encode()) & 0xFFFFFFFF
        return sk, hh, f"ch_{hh:08x}{zlib.crc32((sk + '|salt').encode()) & 0xFFFF:04x}"
    seed_key, h, cid = _ids(salt)
    if not salt:
        # The deterministic mint of (ruler, role) may be a man this ruler has
        # since put out or let go: he lives, he does not hold the seat. Finding
        # him 'already minted' would hand the seat straight back (retrenchment
        # sends him seeking service elsewhere), so salt with the day exactly as
        # mint_replacement does - and again if that soul was also let go.
        try:
            today = int(day) if day is not None else _today_ord(conn)
            for n in range(8):
                row = _one(conn, "MATCH (c:Character {id: $id}) "
                                 "RETURN c.roles, coalesce(c.is_dead, false)", {"id": cid})
                if not row or (not row[1] and role in (row[0] or [])):
                    break
                # alive without the role: put out / let go; DEAD: never seat a corpse -
                # either way salt on to the next replayable soul
                salt = str(today) if n == 0 else f"{today}.{n}"
                seed_key, h, cid = _ids(salt)
        except Exception as exc:
            print(f"[council] dismissed-mint check skipped for {ruler_cid}/{role}: {exc}")
    _ex = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_dead, false)", {"id": cid})
    if _ex and _ex[0]:
        return None  # the salt loop ran out on corpses: no seat is better than a dead man in it
    if _ex:
        conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                     {"id": cid, "o": ruler_cid})
        return cid  # replay — already minted

    rid, chaplain_title, clergy_gender = faith
    # Secular seats: the share of women follows the RULER's faith (female_rulers);
    # same hash, only the threshold moved. The chaplain is overridden just below.
    gender = ("Female" if (h % 1000) < int(round(_religion_catalog.female_officer_share(rid) * 1000))
              else "Male")
    if role == chaplain_title and clergy_gender and clergy_gender != "None":
        gender = clergy_gender
    age = 25 + (h >> 4) % 41
    if day is not None:
        current_date = datetime.date.fromordinal(int(day))
    else:
        game_date = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
        current_date = game_date[0] if game_date else datetime.date(1066, 1, 1)
    dob = datetime.date(max(1000, current_date.year - age),
                        1 + (h >> 8) % 12, 1 + (h >> 13) % 28)
    if (dob.month, dob.day) > (current_date.month, current_date.day):
        # The rolled age must HOLD at the mint (birthday-not-yet-passed
        # displays a year under the roll) — push the birth year back one.
        dob = dob.replace(year=max(1000, dob.year - 1))
    place_row = _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.name",
                     {"id": seat_id})
    place = _hg._place_name(place_row[0]) if place_row and place_row[0] else "the March"
    rng = random.Random(h)  # local instance: names only, never a shared stream
    first = rng.choice(_hg.FEMALE_NAMES if gender == "Female" else _hg.MALE_NAMES)
    if role == "Marshal":
        name = f"Sir {first} of {place}" if gender == "Male" else f"Dame {first} of {place}"
    elif role in ("Chancellor", "Steward"):
        name = f"{first} de {place}"
    else:
        name = f"{first} {rng.choice(_hg.PEASANT_SURNAMES)}"

    mock = _hg._seeded_roll(seed_key, name, age, gender, False, current_date)
    # religion_id: the faith he is given just below (none -> the secular row),
    # so an officer is minted with his beard — a chaplain by the clergy row.
    from db.physique import SECULAR as _NO_FAITH
    insert_placeholder_char(
        conn, cid, name, dob, gender, is_noble=False,
        roles=["Resident", role],
        visible_traits=mock.visible_traits, hidden_traits=mock.hidden_traits,
        physical_traits=mock.physical_traits, sexuality=mock.sexuality,
        health=mock.health, piety=mock.piety, stress=mock.stress,
        religion_id=rid or _NO_FAITH)
    conn.execute("MATCH (c:Character {id: $id}) SET c.council_of = $o",
                 {"id": cid, "o": ruler_cid})
    # Home them at the seat's castle body (great-hall structure) when built,
    # else the bare seat node — the fort-open pass re-homes on first entry.
    body = _one(conn,
                "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
                "-[:CONTAINS]->(rm:LocationNode) "
                "WHERE b.type = 'Structure' AND rm.type = 'Room' "
                "  AND rm.name CONTAINS 'Great Hall' RETURN b.id LIMIT 1",
                {"fid": seat_id})
    home_id = body[0] if body else seat_id
    conn.execute("MATCH (c:Character {id: $cid}), (b:LocationNode {id: $bid}) "
                 "CREATE (c)-[:LOCATED_IN]->(b)", {"cid": cid, "bid": home_id})
    if rid:
        conn.execute("MATCH (c:Character {id: $cid}), (r:ReligionNode {id: $rid}) "
                     "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"cid": cid, "rid": rid})
    # A ruler knows their own officers by name, and they their ruler.
    ensure_knows_name(conn, ruler_cid, cid, "seeded", 0)
    ensure_knows_name(conn, cid, ruler_cid, "seeded", 0)
    # ...AND HAS SEEN THEIR FACE. Recognition is two independent edges and the
    # room payload wants BOTH before a name attaches to a body (main.py's
    # met-and-named gate). Seeding only KNOWS_NAME left a council that the
    # dossier and the intro chronicle called by name while the room showed a
    # nameless flame with no figure — a man the lord has supposedly appointed
    # to high office and never laid eyes on. `familiarity` already puts a sworn
    # officer at tier 2 unearned; this is the other half of that bargain.
    try:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "WHERE NOT EXISTS { MATCH (a)-[:HAS_MET]-(b) } "
            "CREATE (a)-[:HAS_MET]->(b)", {"a": ruler_cid, "b": cid})
    except Exception as exc:
        print(f"[council] HAS_MET seeding skipped for {cid}: {exc}")
    return cid


# ---------------------------------------------------------------------------
# NEPOTISM — a vacant seat looks at the household before it looks at strangers
#
# THE RULE, and why it lives here and not at the forge: generate_court's own
# nepotism reached BLOOD only, and it ran once, with the court it filled. The
# in-laws arrive later — ensure_noble_matches weds brides into the house at
# first boot, and their grown children after them — by which time every seat
# is taken. So the seat a kinsman-by-marriage can earn is the NEXT one that
# falls empty, and this is where it falls: before a stranger is minted for it.
# ---------------------------------------------------------------------------

_NEPOTISM_P = 0.20      # the forge's own odds
_ADULT_AGE = 16


def _appointable_kin(conn, ruler_cid, seat_id, chaplain_title):
    """Living adult kin and in-laws of the ruler, under his own roof, holding
    no office. [(cid, gender)] sorted by cid — the same world seats the same
    cousin every time."""
    from db.generate_rulers import _clergy_titles, _is_clergy, _player_kin_ids
    from db.roster import fort_tree_ids

    try:
        kin = set(_player_kin_ids(conn, ruler_cid))
    except Exception:
        # The closure walks CONCUBINE_OF, a LAZY table. A world that has never
        # booted simply has no kin to offer — not a broken council.
        return []
    kin.discard(ruler_cid)
    if not kin:
        return []
    try:
        loc_ids = sorted(fort_tree_ids(conn, seat_id))
    except Exception:
        return []
    if not loc_ids:
        return []

    game_date = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = game_date[0] if game_date else datetime.date(1066, 1, 1)

    try:
        rows = _rows(conn,
                     "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                     "WHERE l.id IN $ids AND coalesce(c.is_dead, false) = false "
                     "RETURN DISTINCT c.id, c.roles, c.gender, c.dob, "
                     "coalesce(c.council_of, '') ORDER BY c.id", {"ids": loc_ids})
    except Exception:
        return []  # pre-council_of world; ensure_schema has not run yet
    under_roof = {r[0]: r for r in rows}
    if not under_roof:
        return []

    # IN-LAWS. The closure above is two hops of blood and marriage from the
    # ruler, so a brother's WIFE is three and falls outside it. One more
    # MARRIED_TO hop, walked from the souls actually under this roof — and the
    # membership test done in PYTHON, because a correlated EXISTS is
    # unreliable in Kuzu.
    inlaw = set()
    try:
        for a_id, b_id in _rows(
                conn,
                "MATCH (a:Character)-[:MARRIED_TO]-(b:Character) "
                "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id",
                {"ids": sorted(under_roof)}):
            if b_id in kin:
                inlaw.add(a_id)
    except Exception:
        pass

    clergy_titles = _clergy_titles(conn)
    office_roles = set(_LEGACY_COURT_ROLES)
    if chaplain_title:
        office_roles.add(chaplain_title)

    out = []
    from db import lieges
    rulers = lieges.rulers_among(conn, under_roof)
    for cid in sorted(under_roof):
        _cid, roles, gender, dob, council_of = under_roof[cid]
        if cid == ruler_cid or (cid not in kin and cid not in inlaw):
            continue
        roles = roles or []
        if council_of:
            continue                    # already sworn to somebody's council
        if any(r in office_roles for r in roles):
            continue                    # already holds an office
        if "Player" in roles or cid in rulers:
            continue                    # a ruler (one who HOLDS a title) is nobody's councillor
        if _is_clergy(roles, clergy_titles):
            continue                    # a village priest is not a lay officer
        if not dob:
            continue
        age = (today.year - dob.year
               - ((today.month, today.day) < (dob.month, dob.day)))
        if age < _ADULT_AGE:
            continue                    # a child holds no seat
        out.append((cid, gender))
    return out


def _has_household(conn, cid):
    """Married (either direction) or a parent of anyone — a celibate chaplain
    may be neither."""
    if _rows(conn, "MATCH (a:Character {id: $id})-[:MARRIED_TO]-(b:Character) "
                   "RETURN b.id LIMIT 1", {"id": cid}):
        return True
    if _rows(conn, "MATCH (a:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
                   "RETURN k.id LIMIT 1", {"id": cid}):
        return True
    return False


def _appoint_officer(conn, ruler_cid, cid, role):
    """Seat a soul who already exists. Every stamp _mint_officer leaves on one
    it creates — council_of, the role, KNOWS_NAME both ways, HAS_MET — so an
    appointed in-law is indistinguishable from a minted stranger downstream.

    is_placeholder is deliberately LEFT ALONE: the on-approach enrichment path
    is what fleshes a placeholder out, and clearing the flag here would brand
    him permanently thin (enrichment_failure_branding, the same mistake)."""
    # A seeker lodged at this court (macro-economy M1b) is taken on for good: his visit row goes and
    # contracts._move_to_household moves him (home_id, LOCATED_IN, bed). Anyone else: no-op.
    try:
        from db import seekers
        seekers.taken_on(conn, ruler_cid, cid)
        seekers.resolve_conn(conn, cid, ruler_cid, _today_ord(conn), "taken")
    except Exception as exc:
        print(f"[council] seeker take-on skipped for {cid}: {exc}")
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    roles = list(row[0] or []) if row else []
    if role not in roles:
        roles.append(role)
    conn.execute("MATCH (c:Character {id: $id}) "
                 "SET c.roles = $roles, c.council_of = $o",
                 {"id": cid, "roles": roles, "o": ruler_cid})
    # The SET above is the appointment; the acquaintance below is its
    # courtesy. Neither seeding may unwind a seat that is already filled, so
    # both are guarded — a half-appointed officer would send the caller on to
    # mint a SECOND soul for the very seat this one now holds.
    try:
        ensure_knows_name(conn, ruler_cid, cid, "seeded", 0)
        ensure_knows_name(conn, cid, ruler_cid, "seeded", 0)
    except Exception as exc:
        print(f"[council] name seeding skipped for {cid}: {exc}")
    # ...AND HAS SEEN THEIR FACE — recognition is two independent edges and the
    # room payload wants both (see _mint_officer's note).
    try:
        conn.execute(
            "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
            "WHERE NOT EXISTS { MATCH (a)-[:HAS_MET]-(b) } "
            "CREATE (a)-[:HAS_MET]->(b)", {"a": ruler_cid, "b": cid})
    except Exception as exc:
        print(f"[council] HAS_MET seeding skipped for {cid}: {exc}")
    return cid


def ensure_acquainted(conn, ruler_cid):
    """A ruler knows the men and women sworn to his own council.

    `_mint_officer` has always seeded HAS_MET and KNOWS_NAME for the officers
    IT creates — but most councils are not minted. A world-gen court is built
    by generate_court and only later claimed by `stamp_legacy_council_of`,
    which stamps the column and seeds no acquaintance at all. So the lord's own
    Chancellor, Spymaster and Marshal stood in his council hall as "a
    chancellor", "a spymaster" — nameless offices with no faces — while their
    dossiers sat fully written a click away. Reported exactly so: "I noticed
    that all the council people in the room appear as 'a chancellor' or 'a
    spymaster'. I should have probably met all these council members before,
    and their cards are already enriched so why not?"

    Both edges, both directions, idempotent, and batched — this runs on every
    council seed and must cost nothing once it has been done.

    Returns how many souls were newly introduced.
    """
    sworn = [r[0] for r in _rows(
        conn,
        "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $rid "
        "AND coalesce(c.is_dead, false) = false AND c.id <> $rid RETURN c.id",
        {"rid": ruler_cid})]
    if not sworn:
        return 0
    made = 0
    for cid in sworn:
        try:
            seen = _one(conn,
                        "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                        "WHERE EXISTS { MATCH (a)-[:HAS_MET]-(b) } "
                        "RETURN 1", {"a": ruler_cid, "b": cid})
            if not seen:
                conn.execute(
                    "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                    "CREATE (a)-[:HAS_MET]->(b)", {"a": ruler_cid, "b": cid})
                made += 1
            ensure_knows_name(conn, ruler_cid, cid, "seeded", 0)
            ensure_knows_name(conn, cid, ruler_cid, "seeded", 0)
        except Exception as exc:
            print(f"[council] acquaintance skipped for {cid}: {exc}")
    if made:
        print(f"[council] the lord is introduced to {made} of his own council")
    return made


def _let_go_of(conn, ruler_cid, state=None):
    """Souls this ruler must not be handed back: an OPEN departure record in
    seekers (retrenched/unpaid/deserted, not replaced, not resolved - he may be
    riding to another court) and anyone put out of a seat by a recent
    officer_dismissed deed (a year). A dismissal with insult=False leaves no
    deed; the seekers record covers that path."""
    out = set()
    try:
        from db import finance_engine as fe
        for rec in (((state if isinstance(state, dict) else fe._load_state(conn)) or {}).get("seekers") or {}).values():
            if (isinstance(rec, dict) and not rec.get("replaced") and not rec.get("resolved")
                    and not rec.get("settled")
                    and str(rec.get("lord") or rec.get("from_lord") or "") == str(ruler_cid)):
                out.add(str(rec.get("cid") or ""))
    except Exception as exc:
        print(f"[council] departure records unread: {exc}")
    try:
        from db import deeds
        now = int(deeds._now(conn))
        for (vid,) in _rows(conn, "MATCH (d:Deed) WHERE d.kind = 'officer_dismissed' "
                                  "AND d.minute >= $m RETURN d.victim_id",
                            {"m": now - 365 * 1440}):
            out.add(str(vid))
    except Exception as exc:
        print(f"[council] dismissal deeds unread: {exc}")
    out.discard("")
    return out


def ensure_council(conn, ruler_cid, fill_player=False):
    """Mint whatever core officers this ruler is missing. Idempotent; returns
    [(role, cid)] of the newly minted. The generic skeleton: works for ANY
    titled ruler, so features can summon a council into being on demand.

    AN EMPTY SEAT STAYS EMPTY UNTIL IT IS FILLED (user, 2026-10-19): an NPC
    ruler's empty seat is filled at once, here; the PLAYER's is never filled
    behind his back — whether death, dismissal, a wedding away or an heir's
    hand-over emptied it, he names the next man himself (Appoint, W2-H).
    Only `fill_player` (ensure_player_council, for a world whose player has
    no council at all) mints for him."""
    faith_row = _one(conn,
                     "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                     "RETURN r.id, r.chaplain_title, r.clergy_gender_restriction",
                     {"id": ruler_cid})
    faith = (faith_row[0], faith_row[1], faith_row[2]) if faith_row else (None, None, None)
    needed = list(CORE_ROLES) + ([faith[1]] if faith[1] else [])

    have = set()
    for (roles,) in _rows(conn,
                          "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $rid "
                          "AND coalesce(c.is_dead, false) = false RETURN c.roles",
                          {"rid": ruler_cid}):
        have.update(roles or [])
    if "Captain of the Guard" not in have:
        try:
            if stamp_unstamped_captains(conn):
                for (roles,) in _rows(conn,
                                      "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $rid "
                                      "AND coalesce(c.is_dead, false) = false RETURN c.roles",
                                      {"rid": ruler_cid}):
                    have.update(roles or [])
        except Exception:
            pass
    missing = [r for r in needed if r not in have]
    if missing and not fill_player and _is_player(conn, ruler_cid):
        return []
    if faith[1] and faith[1] in missing:
        # The book (officer_missions.seat_holder) and appoint name the chaplain
        # by the state religion of his titles first; where that faith differs
        # from his own, a chaplain seated under ITS title still fills the seat
        # (else this pass would mint a second one).
        try:
            from db import officer_missions as _om
            if _om.seat_holder(conn, ruler_cid, "chaplain"):
                missing.remove(faith[1])
        except Exception as exc:
            print(f"[council] chaplain seat unread: {exc}")
    if not missing:
        return []
    from db import ruler_ai as _ruler_ai
    if _ruler_ai.court_paused(conn, ruler_cid):
        # retrenched and under reserve: the empty seats stay empty (macro-economy M1, R6) - all but the
        # Steward's, who is never paused (he is the man who brings the chest back)
        missing = [r for r in missing if r == "Steward"]
        if not missing:
            return []
    seat = _ruler_seat(conn, ruler_cid)
    if not seat:
        return []
    made = []
    # `missing` IS the vacancy list, so nothing below can touch a filled seat
    # or displace the officer sitting in it. `seated` stops one cousin being
    # sworn to two offices in the same pass.
    pool, seated = None, set()
    let_go = _let_go_of(conn, ruler_cid)
    for role in missing:
        cid = None
        try:
            from db.religion import h01
            if h01(f"nepotism|{ruler_cid}|{role}") < _NEPOTISM_P:
                if pool is None:
                    pool = _appointable_kin(conn, ruler_cid, seat, faith[1])
                for c_cid, c_gender in pool:
                    if c_cid in seated or c_cid in let_go:
                        continue
                    is_chaplain = (role == faith[1])
                    if (is_chaplain and faith[2] and faith[2] != "None"
                            and c_gender != faith[2]):
                        continue    # the faith's clergy is one sex only
                    if is_chaplain:
                        # Celibate clergy keep no household: no spouse, no children.
                        if (not _religion_catalog.clergy_may_marry(faith[0])
                                and _has_household(conn, c_cid)):
                            continue
                    elif c_gender == "Female":
                        # A kinswoman earns a secular seat only at the faith's
                        # odds — hash-deterministic, no rng draw.
                        if h01(f"nepotism_sex|{ruler_cid}|{role}|{c_cid}") >= _religion_catalog.female_officer_share(faith[0]):
                            continue
                    cid = _appoint_officer(conn, ruler_cid, c_cid, role)
                    seated.add(c_cid)
                    print(f"[council] {ruler_cid} seats his own kin as "
                          f"{role}: {cid}")
                    break
        except Exception as e:
            print(f"[council] kin appointment for {role} failed: {e}")
            cid = None
        if cid:
            made.append((role, cid))
            continue
        try:
            # A man who left another lord's service and lodges at this court seeking a place is taken
            # before a stranger is minted (macro-economy M1b: talent moves, it is not made from nothing).
            from db import seekers
            s_cid = seekers.lodged_for(conn, ruler_cid, role)
            if s_cid:
                cid = _appoint_officer(conn, ruler_cid, s_cid, role)
                seated.add(s_cid)
                made.append((role, cid))
                continue
        except Exception as e:
            print(f"[council] seeker for {role} at {ruler_cid} skipped: {e}")
        try:
            cid = _mint_officer(conn, ruler_cid, seat, role, faith)
            if cid:
                made.append((role, cid))
        except Exception as e:
            print(f"[council] minting {role} for {ruler_cid} failed: {e}")
    return made


def mint_replacement(conn, ruler_cid, seat, salt, day=None):
    """A NEW officer for one vacant lay seat of an NPC ruler (macro-economy M4:
    a steward dismissed for theft, a seat the court cannot fill). Unlike
    ensure_council this mints ONLY that seat, and keyed by `salt` (the
    simulated day) so the man just put out - himself the deterministic mint of
    (ruler, role) - is not found 'already minted' and seated again. Post-commit
    only. -> the new cid, or None."""
    role = {"chancellor": "Chancellor", "marshal": "Marshal",
            "steward": "Steward", "spymaster": "Spymaster"}.get(str(seat or "").lower())
    if not role or not ruler_cid or _is_player(conn, ruler_cid):
        return None
    faith_row = _one(conn,
                     "MATCH (c:Character {id: $id})-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                     "RETURN r.id, r.chaplain_title, r.clergy_gender_restriction",
                     {"id": ruler_cid})
    faith = (faith_row[0], faith_row[1], faith_row[2]) if faith_row else (None, None, None)
    home = _ruler_seat(conn, ruler_cid)
    if not home:
        return None
    return _mint_officer(conn, ruler_cid, home, role, faith,
                         salt=str(salt or ""), day=day)


def _is_player(conn, cid):
    return _one(conn, "MATCH (c:Character {id: $id}) WHERE 'Player' IN c.roles "
                      "RETURN c.id", {"id": cid}) is not None


def ensure_player_council(conn):
    """Boot audit: a player with NO council at all (a world from before
    councils) is given one. A player who has officers keeps his empty seats
    empty until he fills them (ensure_council's rule)."""
    prow = _one(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                      "RETURN c.id ORDER BY c.id LIMIT 1")
    if not prow:
        return []
    if _one(conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $p "
                  "AND coalesce(c.is_dead, false) = false AND c.id <> $p "
                  "RETURN c.id ORDER BY c.id LIMIT 1", {"p": prow[0]}):
        return []
    made = ensure_council(conn, prow[0], fill_player=True)
    if made:
        print("[council] minted for the player: "
              + ", ".join(f"{role} ({cid})" for role, cid in made))
    return made


# ---------------------------------------------------------------------------
# HIRE AND FIRE (Realm Statecraft 2.5) — the lord chooses his own council.
#
#   appoint_candidates(ruler, seat)  the adults living at his court, each with
#                                    the seat's skill AS THE DOSSIER SHOWS IT
#   appoint(ruler, seat, cid)        through _appoint_officer; a sitting
#                                    councillor SWAPS seats with the holder
#   dismiss_officer(ruler, seat)     THE one door that puts a man out: the
#                                    window's Dismiss chip, the council motion
#                                    (finance_sweep._dismiss_officer) and
#                                    appoint's displacement of a holder
#   an empty seat                    stays empty until it is filled: the
#                                    player names the man (ensure_council
#                                    never mints for him); an NPC ruler's
#                                    is filled at once
#
# The 30-day GRACE that once held a dismissed seat empty is retired
# (2026-10-19): the player's seats no longer refill at all, an NPC's refill
# at once. _set_grace only CLEARS now, so old saves' entries fade as seats
# are filled; grace_days_left answers 0.
# ---------------------------------------------------------------------------

SEATS = ("chancellor", "marshal", "steward", "spymaster", "chaplain", "captain")
DISMISS_OPINION = -20            # his regard of the lord, as the motion's
CANDIDATES_MAX = 40              # the list is long enough; the best lead it
# The deed's stake, in opinion points (deeds.react moves regard 30 x w).
DISMISS_STAKE_PTS = {"victim": -20, "spouse": -12, "kin": -10,
                     "supporter": -10, "rival": 5}
STAKE_POINTS_PER_W = 30.0
# A keyed chance he becomes the lord's rival: 15% at an even temper, rising
# to 50% for the most vengeful soul, nothing for the forgiving.
RIVAL_BASE_P = 0.15
RIVAL_VENGE_P = 0.35
AWAY_WHY = "the officer is away about your matter; it waits until the officer is home"


def _today_ord(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    d = row[0] if row and row[0] else datetime.date(1066, 1, 1)
    return d.toordinal()


def _fstate(conn):
    from db import finance_engine
    return finance_engine._load_state(conn)


def grace_of(state, ruler_cid):
    """{seat: end_day} — the lord's seats held empty by his own hand."""
    return dict((((state or {}).get("council") or {}).get("grace") or {})
                .get(ruler_cid) or {})


def grace_days_left(state, ruler_cid, seat, day):
    """Retired with the grace (see above): an empty seat waits for the lord."""
    return 0


def _set_grace(state, ruler_cid, seat, end_day):
    """The one writer. end_day 0 clears."""
    block = state.setdefault("council", {}).setdefault("grace", {})
    mine = block.setdefault(ruler_cid, {})
    if end_day:
        mine[seat] = int(end_day)
    else:
        mine.pop(seat, None)
    if not mine:
        block.pop(ruler_cid, None)


def _seat_of_role(role, chaplain_title):
    """council_engine's role string -> the book's seat name."""
    if chaplain_title and role == chaplain_title:
        return "chaplain"
    low = str(role or "").strip().lower()
    if low in ("captain", "captain of the guard"):
        return "captain"
    return low


def _chaplain_faith(conn, ruler_cid):
    """(chaplain_title, clergy_gender) as the council book reads the seat:
    the RULER'S OWN public faith first (conversion review: a tolerated county of another faith
    must not set the seat's faith, and his own conversion governs it at once), else the state
    religion of his titles (officer_missions._seat_tokens finds the same title)."""
    faith = ""
    row = _one(conn, "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->"
                     "(r:ReligionNode) RETURN r.id ORDER BY r.id",
               {"p": ruler_cid})
    faith = row[0] if row else ""
    if not faith:
        for (rid,) in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                  "RETURN r.id ORDER BY r.id", {"p": ruler_cid}):
            faith = rid
            break
    if not faith:
        return "Chaplain", ""
    row = _one(conn, "MATCH (r:ReligionNode {id: $r}) RETURN "
                     "coalesce(r.chaplain_title, ''), "
                     "coalesce(r.clergy_gender_restriction, '')", {"r": faith})
    title = (row[0] if row else "") or "Chaplain"
    gender = (row[1] if row else "") or ""
    return title, ("" if gender == "None" else gender)


def _chaplain_celibate(conn, ruler_cid):
    """True when the ruler's faith requires celibate clergy (no spouse or children)."""
    row = _one(conn, "MATCH (c:Character {id: $p})-[:FOLLOWS_RELIGION]->"
                     "(r:ReligionNode) RETURN r.id ORDER BY r.id",
               {"p": ruler_cid})
    faith = row[0] if row else ""
    if not faith:
        for (rid,) in _rows(conn, "MATCH (c:Character {id: $p})-[:HOLDS_TITLE]->"
                                  "(t:TitleNode)-[:STATE_RELIGION]->(r:ReligionNode) "
                                  "RETURN r.id ORDER BY r.id", {"p": ruler_cid}):
            faith = rid
            break
    if not faith:
        return False
    return not _religion_catalog.clergy_may_marry(faith)


def _households_among(conn, ids):
    """Subset of `ids` who are married or parents of anyone (celibate clergy check)."""
    id_list = sorted(ids)
    if not id_list:
        return set()
    out = {r[0] for r in _rows(
        conn, "MATCH (a:Character)-[:MARRIED_TO]-(:Character) "
              "WHERE a.id IN $ids RETURN DISTINCT a.id", {"ids": id_list})}
    out |= {r[0] for r in _rows(
        conn, "MATCH (a:Character)-[:IS_PARENT_OF]->(:Character) "
              "WHERE a.id IN $ids RETURN DISTINCT a.id", {"ids": id_list})}
    return out


def seat_role(conn, ruler_cid=None, seat=None):
    """The role string a soul carries for `seat` on this ruler's council."""
    if seat is None and ruler_cid is None and isinstance(conn, str):
        conn, seat = None, conn
    seat = str(seat or "").strip().lower()
    if seat == "captain":
        return "Captain of the Guard"
    if seat == "chaplain":
        if conn is not None and ruler_cid:
            return _chaplain_faith(conn, ruler_cid)[0]
        return "Chaplain"
    return seat.capitalize()


def _office_tokens(conn, ruler_cid):
    """Every role (lower-case) that is an office of a court: the five seats
    as this ruler names them, and the lesser court offices."""
    from db import officer_missions as om
    toks = {r.lower() for r in _LEGACY_COURT_ROLES}
    for s in SEATS:
        toks |= om._seat_tokens(conn, ruler_cid, s)
    return toks


def _strip_seat(conn, ruler_cid, seat, cid):
    """Take the seat's role off the soul. council_of comes off too when he
    holds no other office of the court — a man put out is no longer sworn,
    so the kin refill (_appointable_kin) and the candidate list may look at
    him again."""
    from db import officer_missions as om
    toks = om._seat_tokens(conn, ruler_cid, seat)
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    roles = [str(r) for r in (row[0] or [])] if row else []
    if seat == "captain":
        from db import captain as _cap
        kept = _cap._demote_to_guard_roles(roles)
    else:
        if seat == "chaplain":              # a chaplain seated under an OLD faith carries that faith's title
            from db import conversion_missions as _cm
            toks = set(toks) | _cm._chaplain_words()
        kept = [r for r in roles if r.strip().lower() not in toks]
    offices = _office_tokens(conn, ruler_cid)
    # A man held at a foreign court keeps council_of: his captors' ransom
    # (dungeon._liege_of) finds the realm he serves through it, and his lord
    # may still buy him home after putting him out of the seat.
    held = _one(conn, "MATCH (c:Character {id: $c})-[:PRISONER_OF]->(:TitleNode) "
                      "RETURN c.id", {"c": cid})
    if held or any(r.strip().lower() in offices for r in kept):
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r",
                     {"c": cid, "r": kept})
    else:
        conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, "
                     "c.council_of = ''", {"c": cid, "r": kept})


def leave_court(conn, cid):
    """A soul who leaves a court for good (wedded away to another household)
    resigns every council seat he held there. He is not HELD (a prisoner keeps
    council_of, see _strip_seat): he leaves, and _strip_seat clears council_of
    when no other office keeps him. Returns [(ruler_cid, seat)] vacated."""
    from db import officer_missions as om
    row = _one(conn, "MATCH (c:Character {id: $c}) "
                     "RETURN coalesce(c.council_of, '')", {"c": cid})
    ruler = row[0] if row else ""
    if not ruler:
        return []
    gone = []
    for seat in SEATS:
        if om.seat_holder(conn, ruler, seat) == cid:
            _strip_seat(conn, ruler, seat, cid)
            gone.append((ruler, seat))
    # Gone for good: no lesser office of that court keeps him sworn to it
    # (he lived on in a foreign keep "on his old lord's council" before).
    unswear(conn, ruler, cid)
    if gone:
        try:
            from db import finance_engine as fe
            st = fe._load_state(conn)
            for _r, seat in gone:
                _drop_finance_snaps(st, seat, {cid})
            fe._save_state(conn, st)
        except Exception as exc:
            print(f"[council] leave_court snapshots skipped: {exc}")
    return gone


def on_lord_gone(conn, gone_cid, heir_cid=None):
    """A ruler's council when he is gone (dead, or deposed of every title).
    POST-COMMIT only: it runs several statements and must never sit inside
    the kill / peace transaction (a caught failure there aborts it).

    The council passes to `heir_cid` (the heir of his TOP title) when the
    heir keeps no council of his own: the same men are sworn to him, and he
    knows them. Otherwise — no heir, a conqueror, an heir with his own
    council (the player always has one) — they are released (unswear) and
    stand at court as appointable souls. A man held at a foreign court is
    re-pointed to the heir where there is one (the ransom finds a living
    realm through council_of, dungeon._liege_of) and keeps no seat if the
    heir has his own council. The heir himself, if he sat on the dead man's
    council, is released from it first. Returns (passed, released)."""
    if not gone_cid:
        return 0, 0
    sworn = [r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $g "
              "AND coalesce(c.is_dead, false) = false AND c.id <> $g "
              "RETURN c.id ORDER BY c.id", {"g": gone_cid})]
    if heir_cid and heir_cid in sworn:
        unswear(conn, gone_cid, heir_cid)
        sworn.remove(heir_cid)
    if not sworn:
        return 0, 0
    heir_alive = bool(heir_cid) and _one(
        conn, "MATCH (c:Character {id: $c}) WHERE coalesce(c.is_dead, false) = false "
              "RETURN c.id", {"c": heir_cid}) is not None
    own = heir_alive and _one(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $h "
              "AND coalesce(c.is_dead, false) = false AND c.id <> $h "
              "RETURN c.id ORDER BY c.id LIMIT 1", {"h": heir_cid}) is not None
    passed = released = 0
    gone_out = set()
    for cid in sworn:
        try:
            held = _one(conn, "MATCH (c:Character {id: $c})-[:PRISONER_OF]->(:TitleNode) "
                              "RETURN c.id", {"c": cid}) is not None
        except Exception:
            held = False        # a world from before the dungeon: no PRISONER_OF yet
        if heir_alive and not own:
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $h",
                         {"c": cid, "h": heir_cid})
            passed += 1
        elif held and heir_alive:
            unswear(conn, gone_cid, cid)
            conn.execute("MATCH (c:Character {id: $c}) SET c.council_of = $h",
                         {"c": cid, "h": heir_cid})
            released += 1
            gone_out.add(cid)
        else:
            unswear(conn, gone_cid, cid)
            released += 1
            gone_out.add(cid)
    if gone_out:
        # The steward/marshal snapshots are keyed by TITLE: a released man's
        # must go, or an heir (the player) who takes that title would be met
        # by the dead lord's old steward as his own (finance_elbow).
        try:
            from db import finance_engine as fe
            st = fe._load_state(conn)
            for seat in ("steward", "marshal"):
                _drop_finance_snaps(st, seat, gone_out)
            fe._save_state(conn, st)
        except Exception as exc:
            print(f"[council] released officers' snapshots kept: {exc}")
    if passed:
        try:
            ensure_acquainted(conn, heir_cid)
        except Exception as exc:
            print(f"[council] the heir's introductions skipped: {exc}")
    print(f"[council] {gone_cid} is gone: {passed} officer(s) pass to "
          f"{heir_cid or 'nobody'}, {released} released")
    return passed, released


def on_new_ruler(conn, cid):
    """A soul who now holds a title and still sits on another ruler's council
    (a son who was his liege's chancellor inherits his father's county)
    leaves that court: a ruler is nobody's councillor. POST-COMMIT."""
    if not cid:
        return []
    row = _one(conn, "MATCH (c:Character {id: $c})-[:HOLDS_TITLE]->(:TitleNode) "
                     "WHERE coalesce(c.council_of, '') <> '' AND c.council_of <> c.id "
                     "RETURN c.council_of ORDER BY c.council_of LIMIT 1", {"c": cid})
    if not row:
        return []
    gone = leave_court(conn, cid)
    print(f"[council] {cid} now rules: leaves {row[0]}'s council")
    return gone


def unswear(conn, ruler_cid, cid):
    """Release a soul from ruler_cid's court entirely: every office of that
    court comes off his roles (['Resident'] if none is left) and council_of
    is cleared. For a man who leaves for good, or whose lord is gone and
    whose heir keeps his own council (on_succession). Not for a dismissal:
    a man put out of one seat keeps a lesser office he still holds."""
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.roles", {"c": cid})
    if not row:
        return
    offices = _office_tokens(conn, ruler_cid) if ruler_cid else set()
    roles = [str(r) for r in (row[0] or [])]
    kept = [r for r in roles if r.strip().lower() not in offices] or ["Resident"]
    conn.execute("MATCH (c:Character {id: $c}) SET c.roles = $r, "
                 "c.council_of = ''", {"c": cid, "r": kept})


def _drop_finance_snaps(state, seat, cids):
    """The steward/marshal snapshot of a changed man is dropped so the next
    account re-takes it (his honesty roll must not outlive his office)."""
    if seat not in ("steward", "marshal"):
        return
    snaps = state.get(seat)
    if not isinstance(snaps, dict):
        return
    for tid in sorted(snaps):
        snap = snaps.get(tid)
        if isinstance(snap, dict) and snap.get("cid") in cids:
            snaps.pop(tid, None)


def abroad_why(state, cid, day):
    """'' when he is home and may be moved; else why not (fixed UI words).
    A matter afoot, a recall riding to him, or the road home all count - but
    a spymaster sweeping his lord's own court never left the keep, so he may
    be moved (and the sweep is stood down: C3 ruling c3.1 A)."""
    from db import officer_missions as om
    if not cid:
        return ""
    if not om.at_home_watching(state, cid, day):
        return AWAY_WHY
    return ""


# ------------------------------------------------------------ candidates

def _visit_guests(conn, fort_id):
    """Guests residing at this hall (noble_travel's visits), read straight off
    GameState so a probe without noble_travel configured still sees them."""
    import json
    try:
        row = _one(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        visits = json.loads(row[0]) if row and row[0] else []
    except Exception:
        return set()
    out = set()
    for v in visits or []:
        if not isinstance(v, dict) or v.get("dest") != fort_id:
            continue
        out.add(v.get("leader"))
        out.update(v.get("companions") or [])
    out.discard(None)
    out.discard("")
    return out


def _foreign_landed(conn, ruler_cid, ids):
    """The landed souls among ids whose realm is not the lord's: a ruler of
    his own (or another's vassal) is nobody's councillor here. The lord's own
    vassal at court may serve."""
    held = _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                       "WHERE c.id IN $ids RETURN c.id, t.id ORDER BY c.id, t.id",
                 {"ids": sorted(ids)})
    if not held:
        return set()
    from db import officer_missions as om
    g = om._graph(conn)
    mine = {om._realm_top(g, t) for t in om._held_titles(conn, ruler_cid)}
    return {cid for cid, tid in held if om._realm_top(g, tid) not in mine}


def _seeker_cids_for(conn, ruler_cid, candidate_cids) -> set:
    if not candidate_cids:
        return set()
    try:
        from db import seekers
        lodged = {
            str(v.get("leader") or "")
            for v in seekers._load_visits(conn)
            if seekers.is_seek_visit(v)
        }
        cand_set = {str(c) for c in candidate_cids if c} & lodged
        if not cand_set:
            return set()
        return {
            c for c in cand_set
            if seekers.seeking_service_info(conn, c, viewer_cid=ruler_cid) is not None
        }
    except Exception:
        return set()


def _pool_admits(cid, roles, gender, dob, council_of, *, seat, holder, exclude, rulers, held,
                 foreign, ruler_cid, today, my_seat, clergy_titles, chap_toks, chap_gender,
                 chap_celibate=False, households=()):
    """THE per-soul rule of appoint_candidates' pool (one predicate, so the pool and
    candidate_ok - the actions menu's question about ONE soul - can never disagree): True when
    `cid`, a living soul at the court, may be listed for `seat`. `roles`: list of str;
    `my_seat`: the seat he sits now ('' none)."""
    from db import ages
    from db.generate_rulers import _is_clergy
    if cid == holder:
        return False                    # he sits there already
    if cid in exclude:
        return False                    # the ruler AI's disgraced stewards
    if "Player" in roles or cid in rulers:
        return False                    # a ruler (one who HOLDS a title) is nobody's
                                        # councillor; a deposed lord may be appointed
    if cid in held or cid in foreign:
        return False                    # a held prisoner; a foreign ruler
    if council_of and council_of != ruler_cid:
        return False                    # sworn to another court
    if not dob:
        return False                    # an unknown age is no grown man
    age = (today.year - dob.year
           - ((today.month, today.day) < (dob.month, dob.day)))
    if ages.is_minor(age):
        return False                    # a child holds no seat
    # A clergyman is no lay officer. The sitting chaplain's own title is
    # clergy, so he is judged by his roles less that seat.
    lay_roles = [r for r in roles if not (my_seat == "chaplain"
                                          and r.strip().lower() in chap_toks)]
    if _is_clergy(lay_roles, clergy_titles):
        return False
    if seat == "chaplain" and chap_gender and gender != chap_gender:
        return False                    # the faith's clergy is one sex only
    if seat == "chaplain" and chap_celibate and cid in households:
        return False                    # celibate clergy may not be married or parents
    return True


def _swap_why_not(state, cid, day, seat, my_seat, holder, holder_gender, holder_roles, chap_gender,
                  chap_celibate=False, holder_has_household=False):
    """Why the swap of `cid` (sitting `my_seat`) into `seat` cannot be done: '' when it can, or
    when he sits nowhere. Shared by appoint_candidates and candidate_ok."""
    if not my_seat:
        return ""
    why = abroad_why(state, cid, day)
    if (not why and my_seat == "chaplain" and holder
            and chap_gender and holder_gender != chap_gender):
        # The swap would make the seat's holder chaplain, and the faith's
        # clergy is one sex only.
        why = (f"your {seat} could not take the chaplain's seat: "
               f"the faith ordains only "
               f"{'women' if chap_gender == 'Female' else 'men'}")
    if (not why and my_seat == "chaplain" and holder
            and chap_celibate and holder_has_household):
        why = (f"your {seat} could not take the chaplain's seat: "
               "the faith requires celibate clergy")
    if not why and my_seat == "captain" and holder:
        from db import captain as _cap
        if not _cap._is_eligible_captain_candidate(holder_roles):
            why = (f"your {seat} could not take the captain's seat: "
                   "only a guard or a household knight may be Captain of the Guard")
    return why


def candidate_ok(conn, ruler_cid, seat, cid, day=None, state=None, exclude=(), ctx=None):
    """(ok, swap, why_not): would appoint_candidates(conn, ruler_cid, seat, cap=10**6) list `cid`,
    and with what swap seat and why_not - decided for ONE soul without scoring the whole pool.
    The same rules (_pool_admits, _swap_why_not; the captain seat delegates to
    captain.candidate_ok). `ok` is membership only: a caller still refuses a candidate that
    carries a why_not. `ctx`: a dict the caller keeps for ONE request and hands to each seat's
    call (the court's tree, guests, councillors and faith are then read once); never kept
    between requests - the player may change by succession."""
    from db import lieges
    from db import officer_missions as om
    from db.generate_rulers import _clergy_titles
    from db.roster import fort_tree_ids
    seat = str(seat or "").lower()
    if seat not in SEATS or not ruler_cid or not cid:
        return False, "", ""
    ctx = ctx if ctx is not None else {}
    day = int(day if day is not None else _today_ord(conn))
    state = state if state is not None else _fstate(conn)
    if "is_player" not in ctx:
        ctx["is_player"] = _is_player(conn, ruler_cid)
    if not ctx["is_player"]:
        # an NPC lord is never handed back a soul he let go (see appoint_candidates)
        if "let_go" not in ctx:
            ctx["let_go"] = _let_go_of(conn, ruler_cid, state)
        exclude = set(exclude or ()) | ctx["let_go"]
    if seat == "captain":
        from db import captain as _cap
        if cid in set(exclude or ()):
            return False, "", ""
        return bool(_cap.candidate_ok(conn, ruler_cid, cid)), "", ""
    if cid == ruler_cid:
        return False, "", ""
    if "sitting" not in ctx:
        sitting = {}
        for s in SEATS:
            h = om.seat_holder(conn, ruler_cid, s)
            if h:
                sitting.setdefault(h, s)
        fort = _ruler_seat(conn, ruler_cid)
        loc_ids, guests = [], set()
        if fort:
            try:
                loc_ids = sorted(fort_tree_ids(conn, fort))
            except Exception:
                loc_ids = []
            guests = _visit_guests(conn, fort)
        ctx["loc_ids"], ctx["guests"] = loc_ids, guests
        ctx["clergy_titles"] = _clergy_titles(conn)
        ctx["chap_gender"] = _chaplain_faith(conn, ruler_cid)[1]
        ctx["chap_celibate"] = _chaplain_celibate(conn, ruler_cid)
        ctx["chap_toks"] = om._seat_tokens(conn, ruler_cid, "chaplain")
        ctx["sitting"] = sitting
    sitting = ctx["sitting"]
    holder = next((c for c, s in sitting.items() if s == seat), "")
    row = _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false "
                     "RETURN c.name, c.roles, c.gender, c.dob, coalesce(c.council_of, '')",
               {"id": cid})
    if not row:
        return False, "", ""
    # at his court: a sitting councillor, a guest there, or standing in the seat's tree
    at_court = cid in sitting or cid in ctx["guests"]
    if not at_court and ctx["loc_ids"]:
        at_court = bool(_rows(
            conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                  "WHERE l.id IN $ids RETURN c.id ORDER BY c.id LIMIT 1", {"id": cid, "ids": ctx["loc_ids"]}))
    if not at_court:
        return False, "", ""
    _name, roles, gender, dob, council_of = row
    roles = [str(r) for r in (roles or [])]
    rulers = lieges.rulers_among(conn, [cid])
    held = {cid} if _rows(conn, "MATCH (c:Character {id: $id})-[:PRISONER_OF]->(:TitleNode) "
                                "RETURN c.id ORDER BY c.id LIMIT 1", {"id": cid}) else set()
    foreign = _foreign_landed(conn, ruler_cid, {cid})
    my_seat = sitting.get(cid, "")
    chap_celibate = bool(ctx.get("chap_celibate"))
    cand_households = ({cid} if (seat == "chaplain" and chap_celibate and _has_household(conn, cid))
                       else set())
    if not _pool_admits(cid, roles, gender, dob, council_of, seat=seat, holder=holder,
                        exclude=exclude, rulers=rulers, held=held, foreign=foreign,
                        ruler_cid=ruler_cid, today=datetime.date.fromordinal(day),
                        my_seat=my_seat, clergy_titles=ctx["clergy_titles"],
                        chap_toks=ctx["chap_toks"], chap_gender=ctx["chap_gender"],
                        chap_celibate=chap_celibate, households=cand_households):
        return False, "", ""
    holder_gender, holder_roles = "", []
    holder_has_household = False
    if my_seat and holder:
        hrow = _one(conn, "MATCH (c:Character {id: $id}) WHERE coalesce(c.is_dead, false) = false "
                          "RETURN c.gender, c.roles", {"id": holder})
        if hrow:
            holder_gender, holder_roles = hrow[0], [str(x) for x in (hrow[1] or [])]
        if my_seat == "chaplain" and chap_celibate:
            holder_has_household = _has_household(conn, holder)
    return True, my_seat, _swap_why_not(state, cid, day, seat, my_seat, holder, holder_gender,
                                        holder_roles, ctx["chap_gender"],
                                        chap_celibate=chap_celibate,
                                        holder_has_household=holder_has_household)


def appoint_candidates(conn, ruler_cid, seat, day=None, state=None,
                       cap=CANDIDATES_MAX, exclude=()):
    """The souls the lord may seat as `seat`: the adults living at his court
    (kin under his roof, his household and courtiers, guests at court, a
    recruited prisoner) and his sitting councillors (listed with `swap`).
    Never a minor, a prisoner still held, the dead, the lord himself or a
    foreign ruler; a clergyman is no lay officer, and the chaplain seat keeps
    its faith's clergy sex (the ensure pass's rules).

    Each carries the seat's skill as the DOSSIER shows it: value and word when
    the lord knows it (skills.knows_skill), else 'untried' with no number.
    `exclude`: souls the caller will not have (the ruler AI's disgraced
    stewards) - never listed.
    Order: known skill high to low, then the untried. ->
    {"seat", "skill", "candidates": [...], "more": n}"""
    from db import officer_missions as om
    from db import skills
    from db import ages
    from db.generate_rulers import _clergy_titles, _is_clergy
    from db.roster import fort_tree_ids
    seat = str(seat or "").lower()
    if seat not in SEATS or not ruler_cid:
        return {"seat": seat, "skill": "", "candidates": [], "more": 0}
    day = int(day if day is not None else _today_ord(conn))
    state = state if state is not None else _fstate(conn)
    sk = skills.SEAT_SKILL.get(seat, "martial")
    ruler_is_player = _is_player(conn, ruler_cid)    # this call only: handed to knows_skill below
    if not ruler_is_player:
        # A soul an NPC lord let go (an open seekers departure record) or put out of a seat is not
        # offered back to him by ANY auto path (swaps, acute reviews, marshal fill, lodged_for):
        # a man who quit unpaid must not sit at the board next morning. The player's own window
        # lists everyone (he may mend a quarrel); recovery clears the records first.
        exclude = set(exclude or ()) | _let_go_of(conn, ruler_cid, state)
    if seat == "captain":
        from db import captain as _cap
        ex = set(exclude or ())
        marshal_cid = om.seat_holder(conn, ruler_cid, "marshal") or ""
        band_rank = {slug: i for i, slug in enumerate(skills.BAND_SLUGS)}
        raw = [c for c in _cap.candidates_for(conn, lord_id=ruler_cid)
               if c.get("cid") not in ex]
        seeker_cids = _seeker_cids_for(conn, ruler_cid, [c.get("cid") for c in raw])
        pool = []
        for c in raw:
            cid = c["cid"]
            w, slug = skills.marshal_judgement(
                conn, marshal_cid, cid, lord_cid=ruler_cid
            )
            known = bool(slug and w and w != "untried")
            pool.append({
                "cid": cid,
                "name": c.get("name") or cid,
                "role": c.get("role") or "",
                "band": slug if known else "",
                "band_label": w if known else "untried",
                "known": known,
                "value": None,
                "word": w if known else "untried",
                "swap": "",
                "why_not": "",
                "seeking_service": bool(cid in seeker_cids),
            })
        pool.sort(key=lambda p: (
            0 if p["known"] else 1,
            -band_rank.get(p["band"], -1) if p["known"] else 0,
            p["name"],
            p["cid"],
        ))
        cap = max(0, int(cap))
        return {"seat": seat, "skill": sk, "candidates": pool[:cap],
                "more": max(0, len(pool) - cap)}

    fort = _ruler_seat(conn, ruler_cid)
    ids = set()
    if fort:
        try:
            loc_ids = sorted(fort_tree_ids(conn, fort))
        except Exception:
            loc_ids = []
        if loc_ids:
            ids |= {r[0] for r in _rows(
                conn, "MATCH (c:Character)-[:LOCATED_IN]->(l:LocationNode) "
                      "WHERE l.id IN $ids RETURN DISTINCT c.id", {"ids": loc_ids})}
        ids |= _visit_guests(conn, fort)
    # His sworn councillors wherever they stand (one may ride with him).
    sitting = {}
    for s in SEATS:
        h = om.seat_holder(conn, ruler_cid, s)
        if h:
            sitting.setdefault(h, s)
            ids.add(h)
    ids.discard(ruler_cid)
    if not ids:
        return {"seat": seat, "skill": sk, "candidates": [], "more": 0}

    rows = _rows(conn,
                 "MATCH (c:Character) WHERE c.id IN $ids "
                 "AND coalesce(c.is_dead, false) = false "
                 "RETURN c.id, c.name, c.roles, c.gender, c.dob, "
                 "coalesce(c.council_of, '') ORDER BY c.id",
                 {"ids": sorted(ids)})
    held = {r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:PRISONER_OF]->(:TitleNode) "
              "WHERE c.id IN $ids RETURN DISTINCT c.id", {"ids": sorted(ids)})}
    foreign = _foreign_landed(conn, ruler_cid, ids)
    clergy_titles = _clergy_titles(conn)
    _chap_title, chap_gender = _chaplain_faith(conn, ruler_cid)
    chap_celibate = _chaplain_celibate(conn, ruler_cid)
    chap_toks = om._seat_tokens(conn, ruler_cid, "chaplain")
    holder = next((c for c, s in sitting.items() if s == seat), "")
    holder_gender = next((r[3] for r in rows if r[0] == holder), "") if holder else ""
    holder_roles = next(([str(x) for x in (r[2] or [])] for r in rows if r[0] == holder), []) if holder else []
    households = (_households_among(conn, ids)
                  if chap_celibate and (seat == "chaplain" or holder) else set())
    holder_has_household = bool(holder and holder in households)
    today = datetime.date.fromordinal(day)

    from db import lieges
    rulers = lieges.rulers_among(conn, [r[0] for r in rows])
    pool = []
    for cid, name, roles, gender, dob, council_of in rows:
        roles = [str(r) for r in (roles or [])]
        my_seat = sitting.get(cid, "")
        if not _pool_admits(cid, roles, gender, dob, council_of, seat=seat, holder=holder,
                            exclude=exclude, rulers=rulers, held=held, foreign=foreign,
                            ruler_cid=ruler_cid, today=today, my_seat=my_seat,
                            clergy_titles=clergy_titles, chap_toks=chap_toks,
                            chap_gender=chap_gender, chap_celibate=chap_celibate,
                            households=households):
            continue
        pool.append({"cid": cid, "name": name or "", "swap": my_seat})

    seeker_cids = _seeker_cids_for(conn, ruler_cid, [p["cid"] for p in pool])
    vals = skills.skills_of(conn, [p["cid"] for p in pool])
    for p in pool:
        p["seeking_service"] = bool(p["cid"] in seeker_cids)
        known = skills.knows_skill(conn, ruler_cid, p["cid"], sk, is_player=ruler_is_player)
        v = vals.get(p["cid"], {}).get(sk)
        if known and v is not None:
            p.update(known=True, value=int(v), word=skills.skill_word(sk, v))
        else:
            p.update(known=False, value=None, word="untried")
        p["why_not"] = _swap_why_not(state, p["cid"], day, seat, p["swap"], holder,
                                     holder_gender, holder_roles, chap_gender,
                                     chap_celibate=chap_celibate,
                                     holder_has_household=holder_has_household)
    pool.sort(key=lambda p: (0 if p["known"] else 1,
                             -(p["value"] or 0), p["name"], p["cid"]))
    cap = max(0, int(cap))
    return {"seat": seat, "skill": sk, "candidates": pool[:cap],
            "more": max(0, len(pool) - cap)}


# --------------------------------------------------------------- dismiss

def _crime_deeds_of(conn, cid):
    """His own crime deeds (actor) — the beneficiaries of any of them lose
    by his fall."""
    return [r[0] for r in _rows(
        conn, "MATCH (s:Character {id: $s})-[:INVOLVED_IN {role: 'actor'}]->"
              "(d:Deed) WHERE d.crime_key <> '' RETURN DISTINCT d.id ORDER BY d.id",
        {"s": cid})]


def _supporters_of(conn, cid):
    from db import supports
    out = set()
    for did in _crime_deeds_of(conn, cid):
        # those who STAND WITH him, not every soul glad of the deed (a rival
        # glad only of his victim's harm is no party of his - stands_with)
        out.update(supports.supporters(conn, did))
    out.discard(cid)
    return out


def dismissal_stake(conn, knower, deed, inv):
    """(kind, signed w) of `knower` toward an officer_dismissed deed, for
    deeds._statecraft_stake: the man put out and his close kin are wronged,
    the beneficiaries of his crimes resent it, his rivals are glad."""
    from db import deeds
    doers = [c for c, r in inv if r in ("actor", "partner")]
    if knower in doers:
        return "doer", 0.0
    victim = deed.get("victim_id") or ""
    if not victim:
        return "none", 0.0
    cands = []
    if knower == victim:
        cands.append(("victim", DISMISS_STAKE_PTS["victim"]))
    else:
        if deeds._wed(conn, knower, victim):
            cands.append(("spouse", DISMISS_STAKE_PTS["spouse"]))
        elif deeds._kin(conn, knower, victim):
            cands.append(("kin", DISMISS_STAKE_PTS["kin"]))
        if knower in _supporters_of(conn, victim):
            cands.append(("supporter", DISMISS_STAKE_PTS["supporter"]))
        if deeds._rivals(conn, knower, victim):
            cands.append(("rival", DISMISS_STAKE_PTS["rival"]))
    if not cands:
        return "none", 0.0
    k, pts = max(cands, key=lambda t: (abs(t[1]), t[0]))
    return k, pts / STAKE_POINTS_PER_W


def _dismissal_knowers(conn, cid):
    """Who hears of it by letter: his close kin, his crimes' beneficiaries,
    his rivals. Living, never the man himself (he was told to his face)."""
    from db import dungeon
    cand = set(dungeon._kin_ids(conn, cid)) | _supporters_of(conn, cid)
    cand |= {r[0] for r in _rows(conn, "MATCH (x:Character {id: $a})-[:IS_RIVAL]-"
                                       "(y:Character) RETURN DISTINCT y.id",
                                 {"a": cid})}
    cand.discard(cid)
    cand.discard("")
    if not cand:
        return []
    return sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE c.id IN $ids AND "
              "NOT coalesce(c.is_dead, false) RETURN c.id", {"ids": sorted(cand)}))


def dismissal_deed_id(cid, seat, day):
    from db import deeds
    return f"deed_officer_dismissed_{deeds.h(f'{cid}|{seat}|{day}')}"


def rival_p(vengefulness):
    return max(0.0, RIVAL_BASE_P + RIVAL_VENGE_P * int(vengefulness or 0) / 100.0)


def _record_dismissal(conn, ruler_cid, cid, seat, day):
    """The statecraft deed (no crime key), its knowers told by letter (react
    moves their regard by the stake), and the keyed rival roll. Called after
    the dismissal's graph writes — never inside a transaction."""
    from db import deeds
    did = deeds.record(conn, "officer_dismissed", ruler_cid, victim_id=cid,
                       crime_key="", facts=[f"seat_{seat}"],
                       deed_id=dismissal_deed_id(cid, seat, day), ref_id=cid,
                       origin="play",
                       text=f"put out of the {seat}'s seat on the council")
    if not did:
        return None, False
    minute = deeds._now(conn)
    # He knows it; his -20 is the regard the door already moved (feel=False
    # so react does not move it twice).
    deeds.learn(conn, cid, did, "told", minute, feel=False, queue=False)
    try:
        knowers = _dismissal_knowers(conn, cid)
    except Exception as exc:
        print(f"[council] dismissal knowers skipped: {exc}")
        knowers = []
    for k in knowers:
        if k != ruler_cid:
            if deeds._is_player(conn, k):
                if deeds.via_of(conn, k, did):
                    continue
                from db import post_engine as pe
                writer = ruler_cid if (ruler_cid and ruler_cid != k) else ""
                if not writer and ruler_cid:
                    crow = _one(
                        conn,
                        "MATCH (c:Character) WHERE coalesce(c.council_of, '') = $r "
                        "AND NOT coalesce(c.is_dead, false) AND c.id <> $k "
                        "AND c.id <> $cid RETURN c.id ORDER BY c.id LIMIT 1",
                        {"r": ruler_cid, "k": k, "cid": cid})
                    writer = crow[0] if crow else ""
                body = " ".join(pe.made_known_lines(conn, {"deed_ids": [did]}, k))
                if not body:
                    body = (deeds.get(conn, did) or {}).get("text") or "officer_dismissed"
                sent_ltr = False
                if writer and writer != k:
                    try:
                        lid = pe.create_letter(conn, writer, k, body, intent="news",
                                               signed=True, origin="instrument")
                        if lid:
                            letter = pe.load_letter(conn, lid)
                            if letter:
                                letter["deed_ids"] = [did]
                                letter["narration"] = True
                                pe.save_letter(conn, {**letter, "id": lid})
                                sent_ltr = True
                    except Exception as exc:
                        print(f"[council] dismissal letter skipped: {exc}")
                if not sent_ltr:
                    try:
                        from db import word
                        pseat = word.seat_of(conn, k) or ""
                        stw = word.steward_of(conn, pseat) if pseat else None
                        word.send_word(
                            conn,
                            facts=[body],
                            subjects=[s for s in (ruler_cid, cid) if s and s != k],
                            origin_id=pseat,
                            scope=word.HOUSEHOLD,
                            kind="officer_dismissed",
                            bearer=stw,
                            at_minute=minute,
                            deed_id=did,
                        )
                    except Exception as exc:
                        print(f"[council] dismissal word skipped: {exc}")
            else:
                deeds.learn(conn, k, did, "letter", minute, queue=False)
    rival = False
    try:
        from db import temperament
        from db.religion import h01
        venge = temperament.values_of(conn, cid).get("vengefulness") or 0
        if h01(f"dismiss_rival|{cid}|{ruler_cid}|{seat}|{day}") < rival_p(venge):
            have = _one(conn, "MATCH (a:Character {id: $a})-[:IS_RIVAL]-"
                              "(b:Character {id: $b}) RETURN b.id",
                        {"a": cid, "b": ruler_cid})
            if not have:
                conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                             "CREATE (a)-[:IS_RIVAL]->(b)",
                             {"a": cid, "b": ruler_cid})
            rival = True
    except Exception as exc:
        print(f"[council] dismissal rival roll skipped: {exc}")
    return did, rival


def _name_of(conn, cid):
    row = _one(conn, "MATCH (c:Character {id: $c}) RETURN c.name", {"c": cid})
    return (row[0] if row else "") or "He"


def dismiss_officer(conn, ruler_cid, seat, *, cid=None, insult=True,
                    grace=True, day=None, state=None):
    """THE door that puts an officer out of a seat (the window's Dismiss, the
    council motion, and appoint's displacement). The role comes off (and his
    council_of with it when he holds no other office), the steward/marshal
    snapshot is dropped, and — with `insult` — his regard of the lord falls
    by 20, the statecraft deed is recorded and the rival roll made. With
    `grace` the lines say the seat waits for his pick (it is never refilled
    behind the player's back: ensure_council).

    `state` (Realm Statecraft wave 3, the ruler AI): a finance_state the
    CALLER holds and saves - the door mutates it and does not save. Without
    it the door loads and saves its own, as before.

    An officer away about a matter cannot be put out until he is home."""
    from db import finance_engine as fe
    from db import officer_missions as om
    seat = str(seat or "").lower()
    if seat not in SEATS:
        return {"ok": False, "reason": "there is no such seat", "lines": []}
    if seat == "captain":
        from db import captain as _cap
        r = _cap.dismiss(conn, ruler_cid)
        if not r.get("ok"):
            reason = "no_officer" if r.get("error") == "no_captain" else (r.get("reason") or "no_officer")
            return {"ok": False, "error": r.get("error", ""), "reason": reason, "lines": []}
        cur = r.get("dismissed_cid") or r.get("cid") or ""
        try:        # a home matter (an inquiry he was set to) ends with his seat, the captain's too
            _st = fe._load_state(conn) if state is None else state
            if cur and om.stand_down(_st, cur, day if day is not None else _today_ord(conn))                     and state is None:
                fe._save_state(conn, _st)
        except Exception as exc:
            print(f"[council] captain stand-down skipped: {exc}")
        name = _name_of(conn, cur)
        lines = [f"{name} is put out of the captain's seat."]
        if grace:
            lines.append("The seat stands empty until you name someone to it.")
        return {"ok": True, "cid": cur, "dismissed_cid": cur, "dismissed": cur,
                "office": "captain", "deed_id": None, "rival": False, "lines": lines}
    cid = cid or om.seat_holder(conn, ruler_cid, seat)
    if not cid:
        return {"ok": False, "reason": "no_officer", "lines": []}
    day = int(day if day is not None else _today_ord(conn))
    own = state is None
    if own:
        state = fe._load_state(conn)
    why = abroad_why(state, cid, day)
    if why:
        return {"ok": False, "reason": why, "lines": []}
    om.stand_down(state, cid, day)      # a home sweep ends with his seat
    try:
        _strip_seat(conn, ruler_cid, seat, cid)
    except Exception as exc:
        return {"ok": False, "reason": f"failed:{exc}", "lines": []}
    _drop_finance_snaps(state, seat, {cid})
    _set_grace(state, ruler_cid, seat, 0)
    if own:
        fe._save_state(conn, state)
    name = _name_of(conn, cid)
    did, rival = None, False
    if insult:
        fe._bump_opinion(conn, cid, ruler_cid, DISMISS_OPINION)
        did, rival = _record_dismissal(conn, ruler_cid, cid, seat, day)
    lines = [f"{name} is put out of the {seat}'s seat."]
    if grace:
        lines.append("The seat stands empty until you name someone to it.")
    try:
        from db import household_roles as _hr_c
        _hr_c.on_officer_dismissed(conn, ruler_cid, cid)
    except Exception:
        pass
    return {"ok": True, "dismissed": cid, "office": seat, "deed_id": did,
            "rival": rival, "lines": lines}


# ---------------------------------------------------------------- appoint

def appoint(conn, ruler_cid, seat, cid, day=None, state=None):
    """Seat `cid` as `seat` through _appoint_officer. One who already sits on
    the council SWAPS: the two trade seats, and neither is insulted. Else the
    holder (if any) is put out — a dismissal with its consequences — and the
    seat's grace ends.

    `state`: as dismiss_officer's - a finance_state the caller holds and
    saves (the ruler AI's month); without it, loaded and saved here."""
    from db import finance_engine as fe
    from db import officer_missions as om
    seat = str(seat or "").lower()
    if seat not in SEATS:
        return {"ok": False, "reason": "there is no such seat", "lines": []}
    if not cid:
        return {"ok": False, "reason": "name the soul to seat", "lines": []}
    if seat == "captain":
        from db import captain as _cap
        other_seats = [
            s for s in SEATS
            if s != "captain" and om.seat_holder(conn, ruler_cid, s) == cid
        ]
        r = _cap.appoint(conn, ruler_cid, cid)
        if not r.get("ok"):
            return {"ok": False, "error": r.get("error", ""),
                    "reason": r.get("reason") or "that soul may not sit on your council",
                    "lines": []}
        if other_seats:
            own = state is None
            if own:
                state = fe._load_state(conn)
            om.stand_down(state, cid, int(day if day is not None
                                          else _today_ord(conn)))  # a home sweep ends with his seat
            for s in other_seats:
                _strip_seat(conn, ruler_cid, s, cid)
                _drop_finance_snaps(state, s, {cid})
                _set_grace(state, ruler_cid, s, 0)
            if own:
                fe._save_state(conn, state)
        try:
            from db import seekers as _sk_cap
            _sk_cap.taken_on(conn, ruler_cid, cid)
            _d_cap = int(day if day is not None else _today_ord(conn))
            if state is not None:
                _sk_cap.resolve(state, cid, ruler_cid, _d_cap, "taken")
                _sk_cap.resolve_conn(conn, cid, ruler_cid, _d_cap, "taken")
            else:
                _sk_cap.resolve_conn(conn, cid, ruler_cid, _d_cap, "taken")
        except Exception as exc:
            print(f"[council] captain seeker take-on skipped for {cid}: {exc}")
        prev = r.get("previous_cid") or ""
        cname = r.get("name") or _name_of(conn, cid)
        lines = [f"{cname} is sworn as your Captain of the Guard."]
        return {
            "ok": True,
            "cid": cid,
            "name": cname,
            "captain_cid": cid,
            "previous_cid": r.get("previous_cid"),
            "appointed": cid,
            "seat": "captain",
            "swap": "",
            "dismissed": prev,
            "lines": lines,
        }
    day = int(day if day is not None else _today_ord(conn))
    own = state is None
    if own:
        state = fe._load_state(conn)
    old = om.seat_holder(conn, ruler_cid, seat)
    if old == cid:
        return {"ok": False, "reason": "that soul sits there already", "lines": []}
    in_pool, swap_seat, why_not = candidate_ok(conn, ruler_cid, seat, cid, day=day, state=state)
    if not in_pool:
        return {"ok": False, "reason": "that soul may not sit on your council",
                "lines": []}
    if why_not:
        return {"ok": False, "reason": why_not, "lines": []}
    cand = {"name": (_one(conn, "MATCH (c:Character {id: $id}) RETURN c.name", {"id": cid})
                     or [""])[0] or ""}
    if old and abroad_why(state, old, day):
        return {"ok": False, "reason": f"your {seat} is away about your matter; "
                                       "the seat waits until its holder is home",
                "lines": []}
    other = swap_seat or ""
    role = seat_role(conn, ruler_cid, seat)
    if other:
        # The swap: both roles off, then each takes the other's.
        _strip_seat(conn, ruler_cid, other, cid)
        if old:
            _strip_seat(conn, ruler_cid, seat, old)
        _appoint_officer(conn, ruler_cid, cid, role)
        if old:
            _appoint_officer(conn, ruler_cid, old,
                             seat_role(conn, ruler_cid, other))
        if own:
            state = fe._load_state(conn)
        for c_ in (cid, old):
            if c_:
                om.stand_down(state, c_, day)      # a home sweep ends with his seat
        for s in (seat, other):
            _drop_finance_snaps(state, s, {cid, old})
        _set_grace(state, ruler_cid, seat, 0)
        # Left empty by the lord's choice, his old seat waits for the lord's
        # next pick as a dismissal's seat does (ensure_council never fills it).
        _set_grace(state, ruler_cid, other, 0)
        try:
            from db import seekers as _sk
            _sk.resolve(state, cid, ruler_cid, day, "taken")
        except Exception:
            pass
        if own:
            fe._save_state(conn, state)
        try:
            from db import household_roles as _hr_c
            _hr_c.on_officer_appointed(conn, ruler_cid, cid)
            if old:
                _hr_c.on_officer_appointed(conn, ruler_cid, old)
        except Exception:
            pass
        # Deed reactions: each man seated is an office granted (the swapped
        # one takes the seat the new man left).
        try:
            from db import life_deeds
            # swap=True: a reshuffle of sitting councillors is neither a gift
            # nor an insult (council_hire_probe B.4) - feelings off.
            life_deeds.office_granted(conn, ruler_cid, cid, seat, day,
                                      swap=True)
            if old:
                life_deeds.office_granted(conn, ruler_cid, old, other, day,
                                          swap=True)
        except Exception as exc:
            print(f"[council] office deed skipped: {exc}")
        line = (f"{cand['name']} takes the {seat}'s seat, and the {seat} "
                f"takes the {other}'s." if old else
                f"{cand['name']} takes the {seat}'s seat, leaving the "
                f"{other}'s seat empty.")
        return {"ok": True, "appointed": cid, "seat": seat, "swap": other,
                "swapped": old or "", "lines": [line]}
    lines = []
    if old:
        r = dismiss_officer(conn, ruler_cid, seat, cid=old, insult=True,
                            grace=False, day=day,
                            state=None if own else state)
        if not r.get("ok"):
            return r
        lines += r.get("lines") or []
    _appoint_officer(conn, ruler_cid, cid, role)
    if own:
        state = fe._load_state(conn)
    _drop_finance_snaps(state, seat, {cid, old})
    _set_grace(state, ruler_cid, seat, 0)
    try:
        from db import seekers as _sk
        _sk.resolve(state, cid, ruler_cid, day, "taken")   # a seeker taken on: his departure is closed
    except Exception:
        pass
    if own:
        fe._save_state(conn, state)
    try:
        from db import household_roles as _hr_c
        _hr_c.on_officer_appointed(conn, ruler_cid, cid)
    except Exception:
        pass
    try:
        from db import life_deeds
        life_deeds.office_granted(conn, ruler_cid, cid, seat, day)
    except Exception as exc:
        print(f"[council] office deed skipped: {exc}")
    lines.append(f"{cand['name']} is sworn as your {seat}.")
    return {"ok": True, "appointed": cid, "seat": seat, "swap": "",
            "dismissed": old or "", "lines": lines}
