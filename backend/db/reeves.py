"""
reeves.py — the head of a settlement or village (Reeve in a Town or Village,
Mayor in a City).

WHAT THIS IS
------------
Every LocationNode of type 'Settlement' or 'Village' has ONE head:
  * styled "Mayor" where the settlement's kind is City (`blob.kind == 'City'`,
    or `'City'` in its name on an old world — `clergy_gen._kind`);
  * styled "Reeve" in a Town and in a Village.

THE ONE STORE
-------------
The office is stored ONLY on the `HEADS` edge:
    (c:Character)-[:HEADS {kind, since_day}]->(l:LocationNode)
`kind` is `'reeve'` today (the town's own choice); `'bailiff'` (the lord's man)
and other short strings come later.

The role string (`"Reeve"` or `"Mayor"`) on `c.roles` is for dress and address
only. NO lookup may search by role: the word `"reeve"` is ALSO an old castle
office key in `bearer.py` / `council_session.py` (a law officer on the lord's
council), so this settlement office is found only by its `HEADS` edge.
"""
import datetime
import random
import zlib

from db import clergy_gen
from db import religion
from db import religion_catalog
from db import schema
from db.placeholder_generator import (
    FEMALE_NAMES,
    MALE_NAMES,
    PEASANT_SURNAMES,
    generate_dob,
    generate_placeholder_household,
    insert_placeholder_char,
)

REEVE_ROLE = "Reeve"
MAYOR_ROLE = "Mayor"
HOUSEHOLDER_ROLE = "Householder"
_OFFICE_ROLES = (REEVE_ROLE, MAYOR_ROLE)
_SETTLEMENT_TYPES = ("Settlement", "Village")

# Settlement ids whose current notables cast was all found written-or-queued on
# the last `queue_town_notables` call (a cache of saved/in-flight state so
# repeated showings of the seat town cost almost nothing; paired with the cast
# tuple in `_NOTABLES_CAST_MEMO` so a newly peopled town or a changed cast after
# a death re-queues). Cleared by `reset_notables_memo()`.
_NOTABLES_MEMO = set()
_NOTABLES_CAST_MEMO = {}


def reset_notables_memo():
    """Clear the per-settlement memo of written-or-queued town notables."""
    _NOTABLES_MEMO.clear()
    _NOTABLES_CAST_MEMO.clear()


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _one(conn, query, params=None):
    r = _rows(conn, query, params)
    return r[0] if r else None


def _today(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date")
    return row[0] if row and row[0] else None


def _reeve_cid(settlement_id, salt=0):
    """Deterministic character id in the sheriff's in-play shape ch_<crc32hex>."""
    seed = f"reeve|{settlement_id}|{salt}".encode("utf-8")
    return "ch_%08x" % (zlib.crc32(seed) & 0xFFFFFFFF)


def _first_free_id(conn, settlement_id):
    """(salt, cid) of the first salt whose deterministic id is unused."""
    for salt in range(64):
        cid = _reeve_cid(settlement_id, salt)
        if not _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
            return salt, cid
    return None, None


def _residential_structures_by_size(conn, settlement_id):
    """Residential Structure ids under `settlement_id` (`blob.charter_category ==
    'Residential'`), largest (`width * height`) first, ties by smallest id."""
    if not settlement_id:
        return []
    houses = []
    for bid, w, h, blob in _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' "
        "RETURN b.id, coalesce(b.width, 0.0), coalesce(b.height, 0.0), b.blob "
        "ORDER BY b.id",
        {"id": settlement_id},
    ):
        if clergy_gen._blob(blob).get("charter_category") != "Residential":
            continue
        area = float(w or 0.0) * float(h or 0.0)
        houses.append((-area, bid))
    houses.sort()
    return [bid for _neg_area, bid in houses]


def _home_target(conn, settlement_id):
    """Where a minted reeve lives: the settlement's largest Residential
    Structure (`blob.charter_category == 'Residential'`; largest by
    width * height; ties by smallest id), else the settlement node itself."""
    houses = _residential_structures_by_size(conn, settlement_id)
    return houses[0] if houses else settlement_id


def _age_years(dob, today):
    """Age in whole years on `today` from `dob`, or None when `dob` is missing."""
    if dob is None:
        return None
    if isinstance(dob, datetime.datetime):
        dob = dob.date()
    if not isinstance(dob, datetime.date):
        return None
    return (
        today.year
        - dob.year
        - ((today.month, today.day) < (dob.month, dob.day))
    )


def _sync_office_roles(conn, cid):
    """Keep `c.roles` in step with the `HEADS` edges `cid` currently holds
     while alive: strip any office style (`Reeve` / `Mayor`) not backed by a
    live `HEADS` edge and add any that is."""
    row = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": cid})
    if not row:
        return
    roles = [str(r) for r in (row[0] or [])]
    wanted = {style_of(conn, sid) for sid in heads_of(conn, cid)}
    kept = [r for r in roles if r not in _OFFICE_ROLES or r in wanted]
    for style in _OFFICE_ROLES:
        if style in wanted and style not in kept:
            kept.append(style)
    if not kept:
        kept = ["Resident"]
    if kept != roles:
        conn.execute(
            "MATCH (c:Character {id: $id}) SET c.roles = $r",
            {"id": cid, "r": kept},
        )


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------

def style_of(conn, settlement_id):
    """'Mayor' where the settlement's kind is City, else 'Reeve'."""
    if not settlement_id:
        return REEVE_ROLE
    row = _one(
        conn,
        "MATCH (s:LocationNode {id: $id}) RETURN s.type, s.name, s.blob",
        {"id": settlement_id},
    )
    if not row:
        return REEVE_ROLE
    s_type, s_name, s_blob = row
    if s_type == "Settlement" and clergy_gen._kind(s_name, clergy_gen._blob(s_blob)) == "City":
        return MAYOR_ROLE
    return REEVE_ROLE


def heads_of(conn, cid):
    """Settlement / Village ids this soul currently heads, in id order."""
    if not cid:
        return []
    schema.ensure_migrations(conn)
    if not clergy_gen._alive(conn, cid):
        return []
    return [
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character {id: $c})-[:HEADS]->(l:LocationNode) "
            "RETURN DISTINCT l.id ORDER BY l.id",
            {"c": cid},
        )
    ]


def _read_and_heal_head(conn, settlement_id):
    """Read `HEADS` on `settlement_id`, healing dead or duplicate holders.
    Returns the single living holder's character id, or None."""
    if not settlement_id:
        return None
    schema.ensure_migrations(conn)
    rows = _rows(
        conn,
        "MATCH (c:Character)-[h:HEADS]->(l:LocationNode {id: $id}) "
        "RETURN c.id, coalesce(h.since_day, 0), coalesce(h.kind, 'reeve') "
        "ORDER BY c.id",
        {"id": settlement_id},
    )
    if not rows:
        return None
    living = []
    dead = set()
    for cid, since_day, kind in rows:
        if clergy_gen._alive(conn, cid):
            living.append((cid, int(since_day or 0), str(kind or "reeve")))
        else:
            dead.add(cid)
    for cid in sorted(dead):
        conn.execute(
            "MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $l}) DELETE h",
            {"c": cid, "l": settlement_id},
        )
        _sync_office_roles(conn, cid)
    if not living:
        return None
    # Keep the one with the greatest since_day, then the smallest id.
    living.sort(key=lambda item: (-item[1], item[0]))
    keep_cid, keep_since, keep_kind = living[0]
    if len(living) > 1:
        drop_cids = {cid for cid, _, _ in living[1:] if cid != keep_cid}
        for cid in sorted(drop_cids):
            conn.execute(
                "MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $l}) DELETE h",
                {"c": cid, "l": settlement_id},
            )
            _sync_office_roles(conn, cid)
        if sum(1 for cid, _, _ in living if cid == keep_cid) > 1:
            conn.execute(
                "MATCH (c:Character {id: $c})-[h:HEADS]->(l:LocationNode {id: $l}) DELETE h",
                {"c": keep_cid, "l": settlement_id},
            )
            conn.execute(
                "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                "CREATE (c)-[:HEADS {kind: $k, since_day: $d}]->(l)",
                {"c": keep_cid, "l": settlement_id, "k": keep_kind, "d": keep_since},
            )
    return keep_cid


def reeve_of(conn, settlement_id, create=True):
    """The living head's character id for `settlement_id`, or None.
    Heals dead or duplicate holders on read; stamps a successor when `create`
    is True and no living holder remains."""
    if not settlement_id:
        return None
    have = _read_and_heal_head(conn, settlement_id)
    if have or not create:
        return have
    try:
        return ensure_reeve(conn, settlement_id)
    except Exception as exc:
        print(f"[reeves] no reeve could be stamped for {settlement_id}: {exc}")
        return None


def seat_stamped(conn, settlement_id):
    """A head stamped before his town had a house (every town outside the
    county built at world birth: `_home_target` had only the settlement node
    to give him) walks into its largest house once one stands. Only a head
    STILL standing at the settlement node is moved, as clergy_gen.seat_stamped
    moves its churchmen: one the world has sent elsewhere is not recalled.
    Reads only; never stamps. Returns the house id he was moved to, or None."""
    if not settlement_id:
        return None
    rows = _rows(
        conn,
        "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $id}) "
        "RETURN c.id ORDER BY c.id",
        {"id": settlement_id},
    )
    for (cid,) in rows:
        if not clergy_gen._alive(conn, cid):
            continue
        loc = _rows(
            conn,
            "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
            "RETURN l.id ORDER BY l.id",
            {"id": cid},
        )
        if not loc or loc[0][0] != settlement_id:
            return None
        house = _home_target(conn, settlement_id)
        if not house or house == settlement_id:
            return None
        # F5: stamping the charter must not strand him ALONE in a house nobody then peoples
        # (_unpeopled_structures skips a house with a soul in it). raise_house moves him in and
        # forms his household when the house is empty; a house already lived in just takes him.
        if not raise_house(conn, house, _today(conn) or datetime.date(1066, 1, 1)):
            clergy_gen._locate(conn, cid, house)
        return house
    return None


def _head_house_kind(conn, settlement_id):
    """'village' for a Village (spouse and kin only), else 'town' (a town's reeve or a city's
    mayor: the full household with clerk and servants)."""
    row = _one(conn, "MATCH (s:LocationNode {id: $id}) RETURN s.type", {"id": settlement_id})
    return "village" if row and row[0] == "Village" else "town"


def _mint_reeve(conn, cid, settlement_id, salt, wire_heads=True):
    """Mint one placeholder reeve/mayor for `settlement_id`, wire HEADS, and
    people his house with his household when the town has a house to give him.
    `wire_heads=False` (reeve_choosing, a choice that waits on the lord's naming) mints the soul
    only: the sitting head keeps the office and its edge until set_reeve moves it."""
    county_id = clergy_gen._county_above(conn, settlement_id)
    style = style_of(conn, settlement_id)
    rng = random.Random(zlib.crc32(f"reeve|{settlement_id}|{salt}".encode("utf-8")))
    gender = "Male" if rng.random() < 0.7 else "Female"
    age = rng.randint(35, 62)
    pool = MALE_NAMES if gender == "Male" else FEMALE_NAMES
    taken = clergy_gen.taken_first_names(conn, county_id, cid)
    first = clergy_gen.draw_first_name(rng, pool, taken)
    name = f"{first} {rng.choice(PEASANT_SURNAMES)}"
    faith = None
    try:
        faith = religion_catalog.resolve_id(
            religion.county_faith(conn, county_id or settlement_id)
        )
    except Exception:
        faith = None
    today = _today(conn) or datetime.date(1066, 1, 1)
    insert_placeholder_char(
        conn,
        cid,
        name,
        generate_dob(age, today),
        gender,
        is_noble=False,
        roles=["Resident", style] if wire_heads else ["Resident"],
        piety=60,
        religion_id=faith,
    )
    if faith:
        try:
            religion.follow(conn, cid, faith)
        except Exception:
            pass
    loc_id = _home_target(conn, settlement_id)
    clergy_gen._locate(conn, cid, loc_id)
    if wire_heads:
        conn.execute(
            "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
            "CREATE (c)-[:HEADS {kind: 'reeve', since_day: $d}]->(l)",
            {"c": cid, "l": settlement_id, "d": int(today.toordinal())},
        )
    if loc_id and loc_id != settlement_id:
        generate_placeholder_household(
            conn,
            loc_id,
            today,
            leader_id=cid,
            seed_key=f"reeve_house|{settlement_id}|{cid}",
            head_house=_head_house_kind(conn, settlement_id),
        )
        try:
            from db import sleep_assign
            sleep_assign.ensure_schema(conn)
            sleep_assign.ensure_sleep_assignments(conn, loc_id)
        except Exception as exc:
            print(f"[reeves] sleep assign skipped for {loc_id}: {exc}")


def raise_house(conn, structure_id, today):
    """THE FIRST REEVE'S OWN HOUSEHOLD (review 2026-11-12): called by generate_on_demand for each
    Residential house as a town or village is raised. The settlement's reeve was stamped at world
    birth, when it had no house, so he stands at the bare settlement node; the house `_home_target`
    will give him (the largest) is then peopled WITH HIM - his own family, he its leader - instead
    of with a random family he is later seated among. Plain reads and writes only (it runs inside
    the raise's transaction: no stamping, no healing, no DDL). Returns True when this house was
    his and is populated (the caller makes no other household), False for any other house."""
    row = _one(
        conn,
        "MATCH (s:LocationNode)-[:CONTAINS]->(b:LocationNode {id: $id}) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id ORDER BY s.id",
        {"id": structure_id},
    )
    if not row:
        return False
    sid = row[0]
    head = None
    for (cid,) in _rows(
        conn,
        "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $id}) "
        "WHERE coalesce(c.is_dead, false) = false RETURN c.id ORDER BY c.id",
        {"id": sid},
    ):
        head = cid
        break
    if not head:
        return False
    loc = _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) RETURN l.id ORDER BY l.id",
        {"id": head},
    )
    if not loc or loc[0][0] != sid:
        return False        # he already has a house (or the world sent him elsewhere)
    if _home_target(conn, sid) != structure_id:
        return False
    others = _rows(
        conn,
        "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
        "WHERE c.id <> $head AND coalesce(c.is_dead, false) = false RETURN c.id",
        {"id": structure_id, "head": head},
    )
    clergy_gen._locate(conn, head, structure_id)
    if others:
        return True         # idempotent: a house already holding a household is not peopled twice
    generate_placeholder_household(
        conn, structure_id, today, leader_id=head,
        seed_key=f"reeve_house|{sid}|{head}",
        head_house=_head_house_kind(conn, sid),
    )
    return True


def ensure_reeve(conn, settlement_id):
    """Stamp THE settlement's or village's head if there is none (idempotent).
    Returns the living holder's character id, or None."""
    if not settlement_id:
        return None
    have = _read_and_heal_head(conn, settlement_id)
    if have:
        return have
    row = _one(
        conn,
        "MATCH (s:LocationNode {id: $id}) "
        "WHERE s.type IN ['Settlement', 'Village'] RETURN s.id",
        {"id": settlement_id},
    )
    if not row:
        return None
    salt, free = _first_free_id(conn, settlement_id)
    if not free:
        return None
    _mint_reeve(conn, free, settlement_id, salt)
    return free


def ensure_reeves(conn):
    """Stamp a head for every Settlement and Village in the world, in id order.
    Idempotent: a second call stamps nothing. Returns how many were stamped."""
    schema.ensure_migrations(conn)
    made = 0
    for (sid,) in _rows(
        conn,
        "MATCH (s:LocationNode) WHERE s.type IN ['Settlement', 'Village'] "
        "RETURN s.id ORDER BY s.id",
    ):
        if _read_and_heal_head(conn, sid):
            continue
        if ensure_reeve(conn, sid):
            made += 1
    return made


def set_reeve(conn, settlement_id, cid, kind="reeve", day_ord=None):
    """Replace `settlement_id`'s head with `cid`: removes the old `HEADS` edge
    and the old holder's office role string, and adds the new `HEADS` edge and
    office role string on `cid`."""
    if not settlement_id or not cid:
        return None
    schema.ensure_migrations(conn)
    if not clergy_gen._alive(conn, cid):
        return None
    old_ids = [
        r[0]
        for r in _rows(
            conn,
            "MATCH (c:Character)-[:HEADS]->(l:LocationNode {id: $s}) "
            "RETURN c.id ORDER BY c.id",
            {"s": settlement_id},
        )
    ]
    conn.execute(
        "MATCH (:Character)-[h:HEADS]->(l:LocationNode {id: $s}) DELETE h",
        {"s": settlement_id},
    )
    for old_cid in old_ids:
        if old_cid != cid:
            _sync_office_roles(conn, old_cid)
    if day_ord is None:
        today = _today(conn) or datetime.date(1066, 1, 1)
        day_ord = today.toordinal()
    conn.execute(
        "MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
        "CREATE (c)-[:HEADS {kind: $k, since_day: $d}]->(l)",
        {"c": cid, "l": settlement_id, "k": str(kind or "reeve"), "d": int(day_ord)},
    )
    _sync_office_roles(conn, cid)
    return cid


SEAT_CIRCLE_KNOWS_VIA = "seat-circle"


def _seat_county_id(conn, player_id):
    """The County LocationNode id of `player_id`'s seat county, or ''."""
    if not player_id:
        return ""
    schema.ensure_migrations(conn)
    if not clergy_gen._alive(conn, player_id):
        return ""
    from db import calendar_view

    county_id = ""
    try:
        county_id = (calendar_view._seat(conn, player_id) or {}).get("county_id") or ""
    except Exception:
        county_id = ""
    if not county_id:
        try:
            from db import titles
            _tid, loc_id = titles.primary_seat(conn, player_id)
            county_id = loc_id or ""
        except Exception:
            county_id = ""
    if not county_id:
        return ""
    if not _one(
        conn,
        "MATCH (co:LocationNode {id: $id}) WHERE co.type = 'County' RETURN co.id",
        {"id": county_id},
    ):
        return ""
    return county_id


def seat_settlement(conn, player_id):
    """The id of the lord's SEAT settlement (the Settlement of his seat county
    whose blob has `seat` true, else the county's first Settlement by id), or
    None."""
    county_id = _seat_county_id(conn, player_id)
    if not county_id:
        return None
    settlements = _rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id",
        {"id": county_id},
    )
    for sid, blob in settlements:
        if clergy_gen._blob(blob).get("seat"):
            return sid
    if settlements:
        return settlements[0][0]
    return None


def seat_circle(conn, player_id):
    """Ordered list of `(cid, office, place_id)` for the lord's seat county:
    1. Head of the seat settlement (the Settlement whose blob has `seat` true,
       else the county's first Settlement by id), stamped if missing;
    2. The county's sheriff (`shire_session.sheriff_of(..., create=True)`);
    3. The county's church head (`clergy_gen.church_head_of`, read-only) if any;
    4. Heads of the county's other Settlements in id order, stamped if missing;
    5. Heads of the county's Villages in id order, stamped if missing.
    No duplicates. Returns `[]` when the lord or his seat county cannot be
    resolved."""
    county_id = _seat_county_id(conn, player_id)
    if not county_id:
        return []
    from db import shire_session

    settlements = _rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
        "WHERE s.type = 'Settlement' RETURN s.id, s.blob ORDER BY s.id",
        {"id": county_id},
    )
    villages = _rows(
        conn,
        "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->(v:LocationNode) "
        "WHERE v.type = 'Village' RETURN v.id ORDER BY v.id",
        {"id": county_id},
    )

    seat_sid = seat_settlement(conn, player_id)

    out = []
    seen = set()

    def _add(cid, office, place_id):
        if cid and cid not in seen:
            seen.add(cid)
            out.append((cid, office, place_id))

    if seat_sid:
        _add(reeve_of(conn, seat_sid, create=True), style_of(conn, seat_sid), seat_sid)
    _add(
        shire_session.sheriff_of(conn, county_id, create=True),
        shire_session.SHERIFF_ROLE,
        county_id,
    )
    _add(
        clergy_gen.church_head_of(conn, county_id),
        clergy_gen.HEAD_ROLE,
        county_id,
    )
    for sid, _blob in settlements:
        if sid == seat_sid:
            continue
        _add(reeve_of(conn, sid, create=True), style_of(conn, sid), sid)
    for (vid,) in villages:
        _add(reeve_of(conn, vid, create=True), style_of(conn, vid), vid)
    return out


def queue_seat_circle(conn, player_id):
    """Queue each still-placeholder soul of `seat_circle(conn, player_id)` for
    background enrichment at `idle_engine.ENRICH_RANK_TOWN`, in circle order.
    Souls already written (`is_placeholder` false) are skipped. Never raises;
    returns how many souls were queued."""
    if not player_id:
        return 0
    try:
        circle = seat_circle(conn, player_id)
    except Exception as exc:
        print(f"[reeves] seat_circle failed for {player_id}: {exc}")
        return 0
    if not circle:
        return 0
    from db import idle_engine

    queued = 0
    for cid, _office, _place_id in circle:
        try:
            row = _one(
                conn,
                "MATCH (c:Character {id: $id}) "
                "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
                {"id": cid},
            )
            if not row or not bool(row[0]) or bool(row[1]):
                continue
            if idle_engine.enqueue_enrichment(
                conn,
                cid,
                why="the town's circle",
                rank=idle_engine.ENRICH_RANK_TOWN,
            ):
                queued += 1
        except Exception as exc:
            print(f"[reeves] enrichment of {cid} not queued: {exc}")
    return queued


def town_cast(conn, settlement_id, limit=4):
    """The few souls of a town a visitor deals with first, in order: its head
    (reeve or mayor), then the keepers of its inns and taverns (the houses
    db/venues knows), by structure id. At most `limit`. Reads only: nobody is
    stamped, peopled or written here. Returns [(cid, what, place_id)], where
    `what` is the head's style or the house's kind word."""
    out, seen = [], set()
    if not settlement_id:
        return out
    try:
        head = reeve_of(conn, settlement_id, create=False)
    except Exception:
        head = None
    if head:
        out.append((head, style_of(conn, settlement_id), settlement_id))
        seen.add(head)
    if len(out) >= limit:
        return out[:limit]
    try:
        from db import shop_names, venues
    except Exception:
        return out
    houses = []
    for bid, raw in _rows(
        conn,
        "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
        "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
        {"id": settlement_id},
    ):
        blob = clergy_gen._blob(raw)
        kind = str(blob.get("charter_subcategory") or "").strip()
        if not kind or venues.kind_for_subcategory(kind) is None:
            continue
        # an inn before a tavern: the bed is the first thing a rider asks for
        houses.append((0 if "inn" in kind.lower() else 1, bid, kind))
    for _order, bid, kind in sorted(houses):
        if len(out) >= limit:
            break
        try:
            keeper = shop_names._living_keeper(conn, bid, kind)
        except Exception:
            keeper = None
        if keeper and keeper.get("cid") and keeper["cid"] not in seen:
            seen.add(keeper["cid"])
            out.append((keeper["cid"], kind, bid))
    return out[:limit]


def queue_town_cast(conn, settlement_id, rank=None, limit=4):
    """THE TOWN HE RIDES TO HAS SOMEONE IN IT TO TALK TO (Living Towns,
    2026-11-10). A town's people are thin until met; the actor loop in a town
    (idle_engine.pump_town) and the lord's own talk both need written souls,
    and outside his seat county nobody was ever queued. So when he sets out
    for a town, its `town_cast` still thin is queued to be written, at
    `idle_engine.ENRICH_RANK_ARRIVAL` unless told otherwise: behind anyone he
    is dealing with now, ahead of the seat's own notables. The writing runs
    on while he rides and after he arrives; nothing waits for it.
    Never raises; returns how many were queued."""
    try:
        cast = town_cast(conn, settlement_id, limit=limit)
    except Exception as exc:
        print(f"[reeves] town_cast failed for {settlement_id}: {exc}")
        return 0
    if not cast:
        return 0
    from db import idle_engine
    if rank is None:
        rank = idle_engine.ENRICH_RANK_ARRIVAL
    queued = 0
    for cid, _what, _place in cast:
        try:
            row = _one(
                conn,
                "MATCH (c:Character {id: $id}) "
                "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
                {"id": cid},
            )
            if not row or not bool(row[0]) or bool(row[1]):
                continue
            if idle_engine.enqueue_enrichment(
                conn, cid, why="the town he rides to", rank=rank
            ):
                queued += 1
        except Exception as exc:
            print(f"[reeves] enrichment of {cid} not queued: {exc}")
    return queued


def _council_knows_entries(conn, player_id, entries):
    """Give the lord and every living adult soul sworn to his council
    (`c.council_of = $player`) a `KNOWS_NAME` edge to each `(cid, ...)` in
    `entries` via `name_knowledge.ensure_knows_name` (`via='seat-circle'`,
    never `HAS_MET`). Returns how many new edges were written."""
    if not player_id or not entries:
        return 0
    from db import ages
    from db import name_knowledge

    name_knowledge.ensure_schema(conn)
    today = _today(conn) or datetime.date(1066, 1, 1)
    if isinstance(today, datetime.datetime):
        today = today.date()

    def _is_adult(dob):
        if dob is None:
            return True
        age = _age_years(dob, today)
        return not ages.is_minor(age)

    knowers = [player_id]
    seen_knowers = {player_id}
    for cid, dob in _rows(
        conn,
        "MATCH (c:Character) "
        "WHERE coalesce(c.is_dead, false) = false "
        "AND coalesce(c.council_of, '') = $player "
        "RETURN c.id, c.dob ORDER BY c.id",
        {"player": player_id},
    ):
        if cid and cid not in seen_knowers and _is_adult(dob):
            seen_knowers.add(cid)
            knowers.append(cid)

    made = 0
    for knower in knowers:
        for entry in entries:
            target_cid = entry[0] if isinstance(entry, (tuple, list)) else entry
            if name_knowledge.ensure_knows_name(
                conn, knower, target_cid, SEAT_CIRCLE_KNOWS_VIA, 0
            ):
                made += 1
    return made


def council_knows_circle(conn, player_id):
    """Give every living adult soul sworn to the lord's council
    (`c.council_of = $player`) and the lord himself a `KNOWS_NAME` edge to
    every soul of `seat_circle(conn, player_id)` via
    `name_knowledge.ensure_knows_name` (`via='seat-circle'`, never `HAS_MET`).
    Idempotent: a second call writes 0. Returns how many edges were written."""
    if not player_id:
        return 0
    try:
        circle = seat_circle(conn, player_id)
    except Exception as exc:
        print(f"[reeves] seat_circle failed for {player_id}: {exc}")
        return 0
    if not circle:
        return 0
    return _council_knows_entries(conn, player_id, circle)


def first_families(conn, settlement_id, limit=3):
    """The head (`[(cid, 'Householder', structure_id)]`) of each of the `limit`
    largest Residential Structures of `settlement_id` that has a living adult
    resident (aged 18 or more; eldest by age, ties by id). A house whose head is,
    or that the place's own reeve or mayor lives in, is skipped. Reads only."""
    out = []
    if not settlement_id or int(limit or 0) <= 0:
        return out
    limit = int(limit)
    try:
        place_head = reeve_of(conn, settlement_id, create=False)
    except Exception:
        place_head = None
    today = _today(conn) or datetime.date(1066, 1, 1)
    if isinstance(today, datetime.datetime):
        today = today.date()

    seen_heads = set()
    for bid in _residential_structures_by_size(conn, settlement_id):
        if len(out) >= limit:
            break
        adults = []
        seen_in_house = set()
        for q in (
            "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id",
            "MATCH (b:LocationNode {id: $id})-[:CONTAINS]->(r:LocationNode)"
            "<-[:LOCATED_IN]-(c:Character) "
            "WHERE coalesce(c.is_dead, false) = false "
            "RETURN c.id, c.dob ORDER BY c.id",
        ):
            for cid, dob in _rows(conn, q, {"id": bid}):
                if not cid or cid in seen_in_house:
                    continue
                seen_in_house.add(cid)
                age = _age_years(dob, today)
                if age is not None and age >= 18:
                    adults.append((-age, cid))
        if not adults:
            continue
        adults.sort()
        head_cid = adults[0][1]
        # the reeve's own house is his, whoever is eldest in it (a minted reeve's household
        # may hold his mother or father: reeves._mint_reeve)
        if head_cid == place_head or head_cid in seen_heads or (place_head and place_head in seen_in_house):
            continue
        seen_heads.add(head_cid)
        out.append((head_cid, HOUSEHOLDER_ROLE, bid))
    return out[:limit]


def living_keepers_of(conn, settlement_id, kinds):
    """{building id: keeper cid} for the settlement's buildings, THREE fixed-hop reads for the
    whole place (a city has 60-90 signed buildings: one pair of reads per building was ~400
    reads on the shared connection). The SAME answer as shop_names._living_keeper per building
    (trade_engine._master_of's rule): the living soul whose roles carry the trade's title,
    standing in the building itself first (lowest id), else in a room of it or a room's room
    (lowest id). `kinds` is {building id: trade subcategory}."""
    from db.placeholder_generator import OCCUPATIONS
    if not kinds:
        return {}
    here, below = {}, {}          # bid -> [(cid, roles)]  in the building / in its rooms
    alive = "coalesce(c.is_dead, false) = false"
    for q, into in (
        (f"MATCH (s:LocationNode {{id: $id}})-[:CONTAINS]->(b:LocationNode)<-[:LOCATED_IN]-(c:Character) "
         f"WHERE b.type = 'Structure' AND {alive} RETURN b.id, c.id, c.roles", here),
        (f"MATCH (s:LocationNode {{id: $id}})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(r:LocationNode)"
         f"<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND {alive} "
         f"RETURN b.id, c.id, c.roles", below),
        (f"MATCH (s:LocationNode {{id: $id}})-[:CONTAINS]->(b:LocationNode)-[:CONTAINS]->(:LocationNode)"
         f"-[:CONTAINS]->(r:LocationNode)<-[:LOCATED_IN]-(c:Character) WHERE b.type = 'Structure' AND {alive} "
         f"RETURN b.id, c.id, c.roles", below),
    ):
        for bid, cid, roles in _rows(conn, q, {"id": settlement_id}):
            into.setdefault(bid, []).append((cid, {str(x).strip().lower() for x in (roles or [])}))
    out = {}
    for bid, kind in kinds.items():
        title = OCCUPATIONS.get(kind, ("Keeper", 1))[0].lower()
        for pool in (here, below):
            hit = sorted(cid for cid, roles in pool.get(bid, ()) if title in roles)
            if hit:
                out[bid] = hit[0]
                break
    return out


def town_notables(conn, settlement_id, limit=12):
    """The notables of `settlement_id` (`[(cid, what, place_id)]`), no
    duplicates, at most `limit`:
      (a) everything `town_cast(conn, settlement_id, limit=4)` returns, in its
          order (the head, then the inn and tavern keepers);
      (b) the living keeper of every OTHER non-Residential Structure of the
          place that has one (`shop_names._living_keeper`), in structure-id
          order;
      (c) `first_families(conn, settlement_id)`.
    Reads only."""
    out, seen, seen_places = [], set(), set()
    if not settlement_id or int(limit or 0) <= 0:
        return out
    limit = int(limit)

    for cid, what, place_id in town_cast(conn, settlement_id, limit=4):
        if len(out) >= limit:
            return out[:limit]
        if cid and cid not in seen:
            seen.add(cid)
            out.append((cid, what, place_id))
            if place_id and place_id != settlement_id:
                seen_places.add(place_id)

    # (a2) A CITY'S GUILD MASTERS (Living Towns, db/city_life.py): the richest few, right after the
    # head and the inn keepers. The choosing of a mayor reads ALL the masters itself.
    try:
        from db import city_life
        taken = 0
        for cid, what, place_id in city_life.masters(conn, settlement_id):
            if len(out) >= limit or taken >= city_life.GUILD_NOTABLES_MAX:
                break
            if cid and cid not in seen:
                seen.add(cid)
                out.append((cid, what, place_id))
                taken += 1
                if place_id and place_id != settlement_id:
                    seen_places.add(place_id)
    except Exception as exc:
        print(f"[reeves] guild masters of {settlement_id} unread: {exc}")

    if len(out) < limit:
        try:
            from db import shop_names
        except Exception:
            shop_names = None
        if shop_names is not None:
            # the place's keepers in one go, not a pair of reads a building (a city: ~90 buildings)
            cands_b = []
            for bid, raw in _rows(
                conn,
                "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->(b:LocationNode) "
                "WHERE b.type = 'Structure' RETURN b.id, b.blob ORDER BY b.id",
                {"id": settlement_id},
            ):
                if bid in seen_places:
                    continue
                blob = clergy_gen._blob(raw)
                if str(blob.get("charter_category") or "").strip() == "Residential":
                    continue
                kind = str(blob.get("charter_subcategory") or "").strip()
                if kind:
                    cands_b.append((bid, kind))
            try:
                batch = living_keepers_of(conn, settlement_id, dict(cands_b))
            except Exception:
                batch = None
            for bid, kind in cands_b:
                if len(out) >= limit:
                    break
                if batch is not None:
                    kc = batch.get(bid)
                    keeper = {"cid": kc} if kc else None
                else:
                    try:
                        keeper = shop_names._living_keeper(conn, bid, kind)
                    except Exception:
                        keeper = None
                if keeper and keeper.get("cid") and keeper["cid"] not in seen:
                    seen.add(keeper["cid"])
                    out.append((keeper["cid"], kind, bid))

    if len(out) < limit:
        for cid, what, place_id in first_families(conn, settlement_id):
            if len(out) >= limit:
                break
            if cid and cid not in seen:
                seen.add(cid)
                out.append((cid, what, place_id))

    return out[:limit]


def queue_town_notables(conn, player_id, settlement_id, limit=12):
    """Queue each still-placeholder soul of `town_notables(conn, settlement_id,
    limit=limit)` for background enrichment at `idle_engine.ENRICH_RANK_TOWN`
    and give the lord and every living adult council member a `KNOWS_NAME` edge
    (`via='seat-circle'`, never `HAS_MET`) to each notable. Idempotent and
    memoized per settlement id while the cast is unchanged; never raises.
    Returns how many souls were newly queued."""
    if not player_id or not settlement_id:
        return 0
    try:
        limit = int(limit or 0)
        if limit <= 0:
            return 0
        schema.ensure_migrations(conn)
        if not clergy_gen._alive(conn, player_id):
            return 0
        notables = town_notables(conn, settlement_id, limit=limit)
        if not notables:
            return 0
        cast_key = (
            str(player_id),
            limit,
            tuple(cid for cid, _what, _place_id in notables),
        )
        if (
            settlement_id in _NOTABLES_MEMO
            and _NOTABLES_CAST_MEMO.get(settlement_id) == cast_key
        ):
            return 0

        try:
            _council_knows_entries(conn, player_id, notables)
        except Exception as exc:
            print(f"[reeves] council_knows_notables failed for {settlement_id}: {exc}")

        from db import idle_engine

        queued = 0
        all_ready = True
        inflight = getattr(idle_engine, "_ENRICH_INFLIGHT", ())
        patched_enqueue = (
            getattr(idle_engine.enqueue_enrichment, "__module__", "")
            != "db.idle_engine"
        )
        for cid, _what, _place_id in notables:
            try:
                row = _one(
                    conn,
                    "MATCH (c:Character {id: $id}) "
                    "RETURN coalesce(c.is_placeholder, false), coalesce(c.is_dead, false)",
                    {"id": cid},
                )
                if not row or bool(row[1]):
                    all_ready = False
                    continue
                if not bool(row[0]):
                    continue
                if idle_engine.enqueue_enrichment(
                    conn,
                    cid,
                    why="the seat town's notables",
                    rank=idle_engine.ENRICH_RANK_TOWN,
                ):
                    queued += 1
                elif cid not in inflight and not patched_enqueue:
                    all_ready = False
            except Exception as exc:
                all_ready = False
                print(f"[reeves] enrichment of {cid} not queued: {exc}")

        if all_ready:
            _NOTABLES_MEMO.add(settlement_id)
            _NOTABLES_CAST_MEMO[settlement_id] = cast_key
        return queued
    except Exception as exc:
        print(f"[reeves] queue_town_notables failed for {settlement_id}: {exc}")
        return 0


