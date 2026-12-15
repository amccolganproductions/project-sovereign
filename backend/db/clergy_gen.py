"""
The church court's people: a county church head per county, a bishop per city.

Crimes & Punishment, user decision 2026-10-10.

  * Every CITY has a Cathedral and every other county town a Church
    (settlement_charter).
  * A faith WITH a church court (religion_catalog.church_forum: Catholic,
    Orthodox, Sunni, Jewish) gives each of its counties a COUNTY CHURCH HEAD —
    Archdeacon / Protopresbyter / Qadi / Av Beth Din — and each city's
    cathedral a BISHOP (the faith's own prelate title: Bishop / Metropolitan /
    Grand Mufti / Chief Rabbi). Faiths without one (the pagans, the Cathars,
    atheism) get neither.
  * Both are PLACEHOLDER rows, exactly like ensure_rulers' rulers and the
    lazy building staff: no soul sheet at world-gen, fleshed out on approach.
  * The court chaplain (population_engine.generate_court) is the county church
    head's LIAISON at the lord's court: a LIAISON_OF edge, chaplain -> head.

WHEN IT RUNS. After faith painting — the county's faith is what decides
whether it has a head at all, and STATE_RELIGION edges do not exist while the
POI worker thread builds the settlements. It is a BIRTH doctor
(world_doctors._birth_clergy), which the forge runs after the realm is crowned
and the courts are seated, so the chaplains it links already exist.

WHERE THEY STAND. A settlement's structures are only built when it is first
approached (generate_on_demand), apart from the active county's. A head is
placed in the Church (the Cathedral, in a city) if that structure exists and
already has people in it; otherwise at the SETTLEMENT, and
placeholder_generator.generate_placeholder_staff calls seat_stamped() when the
Church or Cathedral is populated, which moves them in. Placing a head into an
EMPTY structure would make _backfill_unpopulated think it already staffed.

IDEMPOTENT. Ids are deterministic (a crc32 of what the row is for), so a
second run finds its own rows and mints nothing. Every STRING column is
written by insert_placeholder_char (Kuzu law 10); the only new table is a REL
table, which has no such trap.
"""
import json
import zlib

from db import religion_catalog
try:
    from db import workplace as _wp
except ImportError:
    _wp = None

HEAD_ROLE = "Church Head"
BISHOP_ROLE = "Bishop"

_LIAISON_DDL = "CREATE REL TABLE LIAISON_OF (FROM Character TO Character, MANY_MANY)"


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def ensure_schema(conn):
    """The LIAISON_OF edge. DDL auto-commits (Kuzu law 4), so this is called
    outside any transaction; an existing table just throws and is ignored.
    The same statement lives in schema.POST_BIRTH_MIGRATIONS."""
    if conn.__dict__.get("_sov_ddl_clergy_gen"):
        return
    try:
        conn.execute(_LIAISON_DDL)
    except Exception:
        pass
    conn.__dict__["_sov_ddl_clergy_gen"] = True


def _blob(raw):
    try:
        return json.loads(raw or "{}") or {}
    except Exception:
        return {}


def _cid(kind, key, salt=0):
    """Deterministic character id in the in-play shape ch_<crc32hex>."""
    seed = f"{kind}|{key}" + (f"|{salt}" if salt else "")
    return "ch_%08x" % (zlib.crc32(seed.encode("utf-8")) & 0xFFFFFFFF)


def _find(conn, kind, key, role):
    """The row this (kind, key) stands for: the first salted id that exists,
    carries `role` AND is alive -> (id, free_id). `id` is None when nobody
    holds it yet and `free_id` is the first unused id to mint under (a crc32
    collision with an unrelated soul is vanishingly rare, but the salt loop
    costs nothing). A DEAD holder is passed over, so the next salt mints his
    successor (as shire_session's sheriff finder does)."""
    for salt in range(8):
        cid = _cid(kind, key, salt)
        row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.roles",
                    {"id": cid})
        if not row:
            return None, cid
        if role in (row[0][0] or []) and _alive(conn, cid):
            return cid, cid
    return None, None


def _alive(conn, cid):
    try:
        row = _rows(conn, "MATCH (c:Character {id: $id}) "
                          "RETURN coalesce(c.is_dead, false)", {"id": cid})
        return bool(row) and not row[0][0]
    except Exception:
        return True            # no is_dead column: nobody has ever died


# ---------------------------------------------------------------------------
# the finders other code uses
# ---------------------------------------------------------------------------

def church_head_of(conn, county_id):
    """The county church head's character id, or None (no forum faith there,
    not stamped yet, or he is dead). Placeholder row until approached."""
    cid, _free = _find(conn, "churchhead", county_id, HEAD_ROLE)
    return cid if cid and _alive(conn, cid) else None


def bishop_of(conn, city_settlement_id):
    """The bishop of a city's cathedral (character id), or None."""
    cid, _free = _find(conn, "bishop", city_settlement_id, BISHOP_ROLE)
    return cid if cid and _alive(conn, cid) else None


def liaison_of(conn, chaplain_id):
    """The county church head a court chaplain is liaison to, or None."""
    rows = _rows(conn, "MATCH (c:Character {id: $id})-[:LIAISON_OF]->"
                       "(h:Character) RETURN h.id ORDER BY h.id",
                 {"id": chaplain_id})
    return rows[0][0] if rows else None


def chaplains_of(conn, head_id):
    """Every court chaplain who is this church head's liaison."""
    return [r[0] for r in _rows(
        conn, "MATCH (c:Character)-[:LIAISON_OF]->(h:Character {id: $id}) "
              "RETURN c.id ORDER BY c.id", {"id": head_id})]


# ---------------------------------------------------------------------------
# geography
# ---------------------------------------------------------------------------

def _county_town(conn, county_id):
    """(settlement id, name, kind 'Town'|'City') of the county's settlement —
    poi_generator founds exactly one per county; the first by id if ever more."""
    for sid, name, blob in _rows(
            conn, "MATCH (co:LocationNode {id: $id})-[:CONTAINS]->"
                  "(s:LocationNode) WHERE s.type = 'Settlement' "
                  "RETURN s.id, s.name, s.blob ORDER BY s.id",
            {"id": county_id}):
        return sid, name, _kind(name, _blob(blob))
    return None


def _kind(name, blob):
    """'City' | 'Town' — generate_on_demand.is_city's rule (not imported: that
    module drags in the whole layout stack): blob.kind on a new world, else an
    old world's "City" in the name."""
    kind = blob.get("kind") if isinstance(blob, dict) else None
    if kind:
        return "City" if kind == "City" else "Town"
    return "City" if "City" in (name or "") else "Town"


def _structures_of(conn, settlement_id):
    """{charter_subcategory: [structure ids]} of a settlement, in id order."""
    out = {}
    for bid, blob in _rows(
            conn, "MATCH (s:LocationNode {id: $id})-[:CONTAINS]->"
                  "(b:LocationNode) WHERE b.type = 'Structure' "
                  "RETURN b.id, b.blob ORDER BY b.id", {"id": settlement_id}):
        sub = _blob(blob).get("charter_subcategory")
        if sub:
            out.setdefault(sub, []).append(bid)
    return out


def _has_occupants(conn, structure_id):
    if _wp is not None and _wp.workers_at(conn, structure_id):
        return True
    return bool(_rows(
        conn, "MATCH (c:Character)-[:LOCATED_IN]->(b:LocationNode {id: $id}) "
              "RETURN c.id ORDER BY c.id LIMIT 1", {"id": structure_id}))


def _target(conn, settlement_id, subcategory):
    """Where a stamped churchman stands: the structure if it exists and is
    already populated, else the settlement (seat_stamped moves him in later)."""
    for bid in _structures_of(conn, settlement_id).get(subcategory, [])[:1]:
        if _has_occupants(conn, bid):
            return bid
    return settlement_id


def _county_above(conn, node_id):
    """Climb CONTAINS from any node to its County (<= 6 hops), else None."""
    cur = node_id
    for _ in range(6):
        row = _rows(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type",
                    {"id": cur})
        if not row:
            return None
        if row[0][0] == "County":
            return cur
        up = _rows(conn, "MATCH (p:LocationNode)-[:CONTAINS]->"
                         "(n:LocationNode {id: $id}) RETURN p.id ORDER BY p.id",
                   {"id": cur})
        if not up:
            return None
        cur = up[0][0]
    return None


def _locate(conn, cid, loc_id, workplace_id=None, work_role=""):
    """Anchor a stamped churchman (or sheriff) at loc_id; home_id follows the
    edge. Optionally stamp WORKS_AT on `workplace_id` when seated at a hall or
    church. These souls are minted by birth/migration doctors that run AFTER
    the realm doctor's ensure_home_anchors backfill (home_probe H1b)."""
    conn.execute("MATCH (c:Character {id: $c})-[e:LOCATED_IN]->(:LocationNode) "
                 "DELETE e", {"c": cid})
    conn.execute("MATCH (c:Character {id: $c}), (l:LocationNode {id: $l}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"c": cid, "l": loc_id})
    try:
        conn.execute("MATCH (c:Character {id: $c}) SET c.home_id = $l",
                     {"c": cid, "l": loc_id})
    except Exception:
        pass  # home_id migration not applied yet (mid-upgrade boot)
    if workplace_id and _wp is not None and hasattr(_wp, "set_workplace"):
        _wp.set_workplace(conn, cid, workplace_id, role=work_role or "")


# ---------------------------------------------------------------------------
# minting
# ---------------------------------------------------------------------------

def taken_first_names(conn, county_id, self_cid=""):
    """First names (lower-case) a stamped officer of this county must not
    share: the county's ruler, the player, and every soul already holding a
    court office there (sheriff, church head, the city bishop, the lord's
    justice). Live test 2026-10-11: the sheriff "Ketil Baker" chaired a
    charge against Count "Ketil" and spoke it as "a charge against me".
    Names only - existing souls are never renamed. `self_cid` is left out so
    a re-mint of the same officer is not bound by his own name."""
    ids = set()
    try:
        from db import justice_engine as _je
        lord = _je._county_lord(conn, county_id)[0] if county_id else None
        if lord:
            ids.add(lord)
            try:
                row = _rows(conn, "MATCH (c:Character) WHERE c.justice_of = $r "
                                  "AND coalesce(c.is_dead, false) = false "
                                  "RETURN c.id ORDER BY c.id", {"r": lord})
                ids.update(r[0] for r in row)
            except Exception:
                pass
    except Exception:
        pass
    try:
        for (pid,) in _rows(conn, "MATCH (c:Character) WHERE 'Player' IN c.roles "
                                  "RETURN c.id ORDER BY c.id"):
            ids.add(pid)
    except Exception:
        pass
    if county_id:
        try:
            ids.add(_find(conn, "churchhead", county_id, HEAD_ROLE)[0])
            town = _county_town(conn, county_id)
            if town:
                ids.add(_find(conn, "bishop", town[0], BISHOP_ROLE)[0])
            for salt in range(8):
                ids.add(_cid("sheriff", county_id, salt))
        except Exception:
            pass
    ids.discard(None)
    ids.discard(self_cid)
    out = set()
    for cid in ids:
        try:
            row = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.name",
                        {"id": cid})
        except Exception:
            continue
        if row and row[0][0]:
            out.add(str(row[0][0]).split()[0].lower())
    return out


def draw_first_name(rng, pool, taken):
    """A first name from `pool`, redrawn (same rng, so still deterministic)
    while it is in `taken`. With nothing taken it is exactly one rng.choice -
    the draw sequence of an unclashed mint is unchanged."""
    name = rng.choice(pool)
    for _ in range(60):
        if str(name).split()[0].lower() not in taken:
            break
        name = rng.choice(pool)
    return name


def _mint(conn, cid, key, faith, title, role, loc_id, today, workplace_id=None):
    """One placeholder churchman: the faith's own title, its gender rule, a
    middle-aged or older man or woman, anchored at loc_id."""
    import random
    from db import religion
    from db.placeholder_generator import (FEMALE_NAMES, MALE_NAMES,
                                          PEASANT_SURNAMES, generate_dob,
                                          insert_placeholder_char)
    rng = random.Random(zlib.crc32(f"{role}|{key}".encode("utf-8")))
    rest = religion_catalog.get(faith)["clergy"].get("restriction") or "none"
    gender = {"male": "Male", "female": "Female"}.get(
        rest, "Male" if rng.random() < 0.7 else "Female")
    age = rng.randint(38, 68)
    _county = key if role == HEAD_ROLE else _county_above(conn, key)
    _pool = MALE_NAMES if gender == 'Male' else FEMALE_NAMES
    name = (f"{draw_first_name(rng, _pool, taken_first_names(conn, _county, cid))} "
            f"{rng.choice(PEASANT_SURNAMES)}")
    # "Resident" is the role key every placeholder carries (generate_placeholder_
    # staff); the office roles ride beside it. Bishop's title may equal the role
    # ("Bishop") — one entry then.
    roles = ["Resident", role] + ([title] if title and title != role else [])
    insert_placeholder_char(conn, cid, name, generate_dob(age, today), gender,
                            is_noble=False, roles=roles, piety=72,
                            religion_id=faith)
    religion.follow(conn, cid, faith)
    _locate(conn, cid, loc_id, workplace_id=workplace_id, work_role=role)


def _link_chaplains(conn):
    """LIAISON_OF for every court chaplain whose lord's seat county has a church
    head of the chaplain's own faith. Idempotent: a chaplain with a liaison is
    left alone. Returns the edges made."""
    from db import religion
    court_titles = {t for e in religion_catalog.CATALOG.values()
                    if e.get("church_forum")
                    for t in [e["clergy"].get("court")] if t}
    court_titles.add("Court Chaplain")
    made = 0
    for cid, roles, lord in _rows(
            conn, "MATCH (c:Character) WHERE c.council_of <> '' "
                  "RETURN c.id, c.roles, c.council_of ORDER BY c.id"):
        if not (set(roles or []) & court_titles) or not _alive(conn, cid):
            continue
        if liaison_of(conn, cid):
            continue
        # Where the chaplain serves: his own anchor, else his lord's.
        loc = None
        for who in (cid, lord):
            row = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                              "(l:LocationNode) RETURN l.id ORDER BY l.id",
                        {"id": who})
            if row:
                loc = row[0][0]
                break
        county = _county_above(conn, loc) if loc else None
        head = church_head_of(conn, county) if county else None
        if not head:
            continue
        f_chap = religion.religion_of(conn, cid)[0]
        f_head = religion.religion_of(conn, head)[0]
        if not f_chap or not f_head or (religion_catalog.resolve_id(f_chap)
                                        != religion_catalog.resolve_id(f_head)):
            continue
        conn.execute("MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                     "CREATE (a)-[:LIAISON_OF]->(b)", {"a": cid, "b": head})
        made += 1
    return made


def ensure_church_clergy(conn, rstate=None):
    """Stamp every church head and bishop the world's faiths call for, and link
    the court chaplains. Idempotent; run after faith painting. Returns
    {'heads': n, 'bishops': n, 'liaisons': n} — what THIS run made. A county whose lord presses his
    faith (Encourage / Enforce) and has not turned keeps its old church: `rstate` is the religion
    state the caller holds (the monthly pass's own dict, not yet saved), else it is read."""
    from db import religion
    ensure_schema(conn)
    made = {"heads": 0, "bishops": 0, "liaisons": 0}
    drow = _rows(conn, "MATCH (g:GameState) RETURN g.current_date")
    today = drow[0][0] if drow else None
    pressed = set()      # counties whose lord presses his faith (Encourage / Enforce) and which have not
    try:                 # turned: the old faith's church stays until they do (conversion.md section 2 C1)
        from db import faith_policy, econ_step
        tmap = econ_step._county_titles_map(conn)
        for tid, rec in ((rstate if rstate is not None else faith_policy.load(conn)).get(faith_policy.KEY) or {}).items():
            if (rec.get("policy") or "tolerate") != "tolerate" and not rec.get("turned"):
                pressed.update(co for co, t in tmap.items() if t == tid)
    except Exception as exc:
        print(f"[clergy_gen] pressed counties unread: {exc}")
    for county_id, _name in _rows(
            conn, "MATCH (co:LocationNode) WHERE co.type = 'County' "
                  "RETURN co.id, co.name ORDER BY co.id"):
        if county_id in pressed:
            continue
        town = _county_town(conn, county_id)
        if not town:
            continue
        sid, _sname, kind = town
        faith = religion_catalog.resolve_id(religion.county_faith(conn, county_id))
        if not religion_catalog.church_forum(faith):
            continue
        is_city = kind == "City"
        # The county town's church: the Cathedral in a city, the Church else.
        seat_sub = "Cathedral" if is_city else "Church"

        have, free = _find(conn, "churchhead", county_id, HEAD_ROLE)
        if have is None and free:
            where = _target(conn, sid, seat_sub)
            _mint(conn, free, county_id, faith,
                  religion_catalog.church_head_title(faith), HEAD_ROLE,
                  where, today, workplace_id=(where if where != sid else None))
            made["heads"] += 1

        if is_city:
            have, free = _find(conn, "bishop", sid, BISHOP_ROLE)
            if have is None and free:
                where = _target(conn, sid, "Cathedral")
                _mint(conn, free, sid, faith,
                      religion_catalog.bishop_title(faith), BISHOP_ROLE,
                      where, today, workplace_id=(where if where != sid else None))
                made["bishops"] += 1
    made["liaisons"] = _link_chaplains(conn)
    return made


# ---------------------------------------------------------------------------
# the lazy-staffing hook (placeholder_generator.generate_placeholder_staff)
# ---------------------------------------------------------------------------

def seat_stamped(conn, structure_id, subcategory):
    """A Church or Cathedral is being populated: move the stamped churchmen who
    belong in it from the settlement into the building. Returns the roles now
    standing in it from the stamp — generate_placeholder_staff skips its own
    Bishop when 'Bishop' is among them, so a cathedral never has two."""
    if subcategory not in ("Church", "Cathedral"):
        return []
    up = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->"
                     "(b:LocationNode {id: $id}) WHERE s.type = 'Settlement' "
                     "RETURN s.id, s.name, s.blob ORDER BY s.id", {"id": structure_id})
    if not up:
        return []
    sid, sname, sblob = up[0]
    is_city = _kind(sname, _blob(sblob)) == "City"
    county = _county_above(conn, sid)
    wanted = []
    if subcategory == "Cathedral":
        if bishop_of(conn, sid):
            wanted.append((bishop_of(conn, sid), BISHOP_ROLE))
        if is_city and county and church_head_of(conn, county):
            wanted.append((church_head_of(conn, county), HEAD_ROLE))
    elif not is_city and county and church_head_of(conn, county):
        wanted.append((church_head_of(conn, county), HEAD_ROLE))
    seated = []
    for cid, role in wanted:
        wp = _wp.workplace_of(conn, cid) if _wp is not None else None
        loc = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                          "(l:LocationNode) RETURN l.id ORDER BY l.id",
                    {"id": cid})
        # Only a churchman still standing at the settlement is moved: one the
        # world has already sent elsewhere is not ours to recall.
        if loc and loc[0][0] == sid:
            _locate(conn, cid, structure_id, workplace_id=structure_id, work_role=role)
            seated.append(role)
        elif (loc and loc[0][0] == structure_id) or wp == structure_id:
            if wp != structure_id and _wp is not None and hasattr(_wp, "set_workplace"):
                _wp.set_workplace(conn, cid, structure_id, role=role)
            seated.append(role)
    return seated
