"""annals.py - THE ANNALS: the record of each soul's past, as Deeds
(Past as Deeds D4; plan ~/.claude/plans/past-as-deeds.md 4d/4e, R1/R2/R4).

World-gen used to stamp a world at 1066-01-01 with no history: births,
weddings, deaths and the rest existed only as columns and edges, and every
memory and prompt invented the past afresh. The Annals RECORD that past as
Deed nodes (deed_catalog kinds whose `when` is 'gen' or 'both'), so memories,
the dossier and every prompt can draw on one record.

Two passes:

  build_skeleton(conn, start_date)  EVERY soul, cheap and structural: what the
      graph already holds, now recorded - births (+ the naming rite for the
      gentle and noble), betrothals and weddings, deaths, funerals,
      widowhoods, stillbirths and miscarriages (rolled; a deed, never a node),
      investitures. Deterministic: rerunning yields identical deeds and ids.

  ensure_colour(conn, cid)          ONE soul, when it is ENRICHED (world-gen's
      eager tier; in play from the enrichment door). Class-appropriate colour
      (station_band), the county's calamities, a deed EXPLAINING each strong
      rolled feeling, and rolled knowers of the soul's world-gen secrets.
      Idempotent by Character.annals_v.

THE RULES THAT KEEP THE RECORD HONEST
  * Every minute is a real minute (drama_engine.abs_of), strictly before the
    world's start, after every party's birth, with every party alive then.
  * R2: no deeds.record, no glad_for/learn/react - the deeds are written by
    deed_batch with KNOWS_DEED direct (via 'worldgen'): the rolled regard
    already holds the feeling, so nothing reacts and no witness is queued.
    Regard values are never touched.
  * R7: a bastard's father is never a party on a public deed.
  * Late consistency: a deed may add an ALREADY-coloured soul (one whose
    memories may already be written) only as a minor party - a guest, a
    companion, a mourner, a knower - never as the actor of a new defining
    deed. Within one ensure_colour batch nobody counts as coloured yet.
  * Deed.facts is comma-joined: facts are `what:<noun phrase>`,
    `how:<noun phrase>`, `n:<int>`, `place:<name>` (deed_record reads them).

Ids: deed_an_<crc32 hex><crc32 hex> of the kind and the souls/keys - two
crc32s, because a world mints ~10k Annals deeds and one 32-bit hash would
collide (and the writer would silently skip the second deed as "existing").
All randomness is random.Random(zlib.crc32(key)) keyed on soul ids + kind +
index, so a fresh run on a copy of the world makes the same deeds.
"""
import datetime
import random
import zlib

from db import deed_catalog
from db import deed_batch

ANNALS_VERSION = 1
ORIGIN = "annals"
VIA = "worldgen"

HISTORY_YEARS = 40          # the window the colour is dealt over
RECENT_YEARS = 15           # ... weighted to these last years
RECENT_SHARE = 0.7
HOUSEHOLD_YEARS = 10        # a public deed this recent is known to the household
HOUSEHOLD_CAP = 24
FOSTER_AGE_RANGE = (7, 10)  # age window (lo, hi) for entering fosterage (_k_fosterage)
GUEST_CAP = 12              # named wedding guests
MOURNER_CAP = 12
EXPLAIN_MAX = 4
EXPLAIN_THRESHOLD = 60

CROWD = {"noble": (40, 120), "gentle": (15, 40), "common": (8, 30)}

_FUNERAL_RITE = {"burial": "a burial", "pyre": "a pyre", "sky_burial": "a sky burial"}

_CRAFT_WORDS = ("smith", "baker", "brewer", "cook", "carpenter", "mason", "weaver",
                "tanner", "potter", "miller", "cooper", "chandler", "falconer",
                "kennel", "huntsman", "fletcher", "bowyer", "saddler", "cobbler",
                "tailor", "butcher", "merchant", "innkeeper", "trader", "stablemaster",
                "laundress", "pantler", "butler", "brewster", "thatcher", "wright")
_MARTIAL = ("marshal", "constable", "captain", "knight", "serjeant", "sergeant",
            "man-at-arms", "master-at-arms", "warden", "guard", "warrior", "soldier")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def _rows(conn, query, params=None):
    res = conn.execute(query, params or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _crc(s):
    return zlib.crc32(s.encode("utf-8")) & 0xFFFFFFFF


def _rng(*key):
    return random.Random(_crc("|".join(str(k) for k in key)))


def deed_id(kind, *keys):
    k = "|".join([kind] + [str(x) for x in keys])
    return f"deed_an_{_crc(k):08x}{_crc('annals:' + k):08x}"


def _as_date(d):
    if d is None:
        return None
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    try:
        return datetime.date.fromisoformat(str(d)[:10])
    except ValueError:
        return None


def _add_years(d, n):
    if d is None:
        return None             # a soul with no dob: callers skip, never crash
    try:
        return d.replace(year=d.year + n)
    except ValueError:                      # 29 February
        return d.replace(year=d.year + n, day=28)


def _abs(day, mod):
    from db.drama_engine import abs_of
    return abs_of(day, int(mod) % 1440)


def _day_of(minute):
    return datetime.date.fromordinal(max(1, int(minute) // 1440))


def _rand_day(rng, lo, hi):
    """A day in [lo, hi); None when the window is empty."""
    if lo is None or hi is None or hi <= lo:
        return None
    return lo + datetime.timedelta(days=rng.randrange((hi - lo).days))


def _clean(s):
    return str(s or "").replace(",", " ").strip()


def world_start():
    from db.population_engine import START_DATE
    return START_DATE


# ---------------------------------------------------------------------------
# the world, read once
# ---------------------------------------------------------------------------

class _World:
    """Everything the Annals read, in a handful of bulk queries."""

    def __init__(self, conn, start):
        self.conn = conn
        self.start = _as_date(start)
        self.start_abs = _abs(self.start, 0)
        self.ch = {}
        cols = {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")}

        def col(name, default):
            return (f"coalesce(c.{name}, {default})" if name in cols
                    else f"{default}")
        q = ("MATCH (c:Character) RETURN c.id, c.name, c.gender, c.dob, "
             f"{col('is_dead', 'false')}, {'c.died_on' if 'died_on' in cols else 'NULL'}, "
             f"{col('death_cause', chr(39) * 2)}, coalesce(c.is_noble, false), c.roles, "
             f"{col('home_id', chr(39) * 2)}, coalesce(c.piety, 50), "
             f"{col('council_of', chr(39) * 2)}, {col('serves_cid', chr(39) * 2)}, "
             f"{col('enrich_tier', '2')}, {col('annals_v', '0')}, "
             f"{col('birth_status', chr(39) * 2)}, {col('died_minute', '0')}")
        for r in _rows(conn, q):
            self.ch[r[0]] = {
                "id": r[0], "name": r[1] or "", "gender": (r[2] or ""),
                "dob": _as_date(r[3]), "dead": bool(r[4]), "died_on": _as_date(r[5]),
                "cause": r[6] or "", "noble": bool(r[7]), "roles": list(r[8] or []),
                "home": r[9] or "", "piety": int(r[10] if r[10] is not None else 50),
                "council_of": r[11] or "", "serves_cid": r[12] or "",
                "tier": int(r[13] if r[13] is not None else 2),
                "annals_v": int(r[14] or 0), "birth_status": r[15] or "",
                "died_minute": int(r[16] or 0),
            }
        self.parents, self.children = {}, {}
        for p, c in _rows(conn, "MATCH (p:Character)-[:IS_PARENT_OF]->(c:Character) "
                                "RETURN p.id, c.id ORDER BY p.id, c.id"):
            self.parents.setdefault(c, []).append(p)
            self.children.setdefault(p, []).append(c)
        self.spouses = {}           # cid -> set (marriages that stood: MARRIED_TO, WIDOW_OF)
        self.wed = {}               # frozenset -> date or None
        self.unions = set()         # frozensets the child of which is no bastard
        for table in ("MARRIED_TO", "WIDOW_OF"):
            try:
                rows = _rows(conn, f"MATCH (a:Character)-[r:{table}]->(b:Character) "
                                   "RETURN a.id, b.id, r.wed ORDER BY a.id, b.id")
            except Exception:
                rows = []
            for a, b, wed in rows:
                if a == b:
                    continue
                k = frozenset((a, b))
                self.spouses.setdefault(a, set()).add(b)
                self.spouses.setdefault(b, set()).add(a)
                if self.wed.get(k) is None:
                    self.wed[k] = _as_date(wed)
                self.unions.add(k)
        for table in ("CONCUBINE_OF", "FORMER_SPOUSE_OF"):
            try:
                for a, b in _rows(conn, f"MATCH (a:Character)-[:{table}]->(b:Character) "
                                        "RETURN a.id, b.id"):
                    self.unions.add(frozenset((a, b)))
            except Exception:
                pass
        self.faith = {}
        for c, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->(r:ReligionNode) "
                                  "RETURN c.id, r.id ORDER BY c.id, r.id"):
            self.faith.setdefault(c, rid)
        # The hidden faith (a soul may keep one beside the open one).
        self.secret_faith = {}
        try:
            for c, rid in _rows(conn, "MATCH (c:Character)-[:SECRETLY_FOLLOWS]->(r:ReligionNode) "
                                      "RETURN c.id, r.id ORDER BY c.id, r.id"):
                self.secret_faith.setdefault(c, rid)
        except Exception:
            pass
        self.titles = {}
        for c, tid, tier, name in _rows(
                conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                      "RETURN c.id, t.id, t.tier, t.name ORDER BY c.id, t.id"):
            self.titles.setdefault(c, []).append((tid, tier or "", name or ""))
        self.home_members = {}
        for cid, c in sorted(self.ch.items()):
            if c["home"]:
                self.home_members.setdefault(c["home"], []).append(cid)
        # The location tree, child -> (parent, parent type), for fort and county.
        self.loc_parent, self.loc_type = {}, {}
        for p, pt, c, ct in _rows(
                conn, "MATCH (p:LocationNode)-[:CONTAINS]->(c:LocationNode) "
                      "WHERE c.type <> 'Room' AND c.type <> 'Window' "
                      "AND c.type <> 'AssetPoint' "
                      "RETURN p.id, p.type, c.id, c.type ORDER BY p.id, c.id"):
            self.loc_parent.setdefault(c, p)
            self.loc_type[p] = pt or ""
            self.loc_type[c] = ct or ""
        self.counties = sorted(k for k, t in self.loc_type.items() if t == "County")
        self.loc_name = {}
        try:
            for lid, nm in _rows(conn, "MATCH (l:LocationNode) RETURN l.id, l.name"):
                if lid and nm:
                    self.loc_name[lid] = nm
        except Exception:
            pass
        # Filled by _load_feelings for the souls being coloured.
        self.regard, self.friends, self.pairs, self.has_kind = {}, {}, set(), set()
        self._band = None
        self._lieges = None

    # --- time and life ------------------------------------------------------
    def alive(self, cid, day):
        c = self.ch.get(cid)
        if not c or not c["dob"] or day is None:
            return False
        if c["dob"] > day:
            return False
        if c["dead"] and c["died_on"] and c["died_on"] <= day:
            return False
        return True

    def age(self, cid, day):
        c = self.ch.get(cid)
        if not c or not c["dob"] or day is None:
            return -1
        d = c["dob"]
        return day.year - d.year - ((day.month, day.day) < (d.month, d.day))

    def of_age(self, cid, day, n):
        return self.alive(cid, day) and self.age(cid, day) >= n

    def death_day(self, cid):
        """The day a soul stopped being alive for the record (None = alive)."""
        c = self.ch.get(cid)
        if not c or not c["dead"]:
            return None
        return c["died_on"] or self.start

    def end_of_life(self, cid):
        d = self.death_day(cid)
        return min(d, self.start) if d else self.start

    # --- kin -------------------------------------------------------------------
    def siblings(self, cid):
        out = set()
        for p in self.parents.get(cid, []):
            out.update(self.children.get(p, []))
        out.discard(cid)
        return sorted(out)

    def close_kin(self, cid):
        out = set(self.parents.get(cid, [])) | set(self.children.get(cid, []))
        out |= set(self.siblings(cid)) | set(self.spouses.get(cid, set()))
        out.discard(cid)
        return sorted(out)

    def wider_kin(self, cid):
        """Parents, siblings, grandparents, children, aunts/uncles - closest
        first, the order guests are named in."""
        seen, out = {cid}, []

        def add(xs):
            for x in xs:
                if x not in seen:
                    seen.add(x)
                    out.append(x)
        par = self.parents.get(cid, [])
        add(sorted(par))
        add(self.siblings(cid))
        for p in sorted(par):
            add(sorted(self.parents.get(p, [])))
        add(sorted(self.children.get(cid, [])))
        for p in sorted(par):
            add(self.siblings(p))
        return out

    def is_bastard(self, child, mother, father):
        c = self.ch.get(child) or {}
        if (c.get("birth_status") or "") == "bastard":
            return True
        if mother and father and frozenset((mother, father)) not in self.unions:
            return True
        return False

    def wed_day(self, a, b):
        k = frozenset((a, b))
        d = self.wed.get(k)
        if d:
            return d
        from db import life_facts
        kids = set(self.children.get(a, [])) & set(self.children.get(b, []))
        first = min((self.ch[k2]["dob"] for k2 in kids
                     if k2 in self.ch and self.ch[k2]["dob"]), default=None)
        ca, cb = self.ch.get(a, {}), self.ch.get(b, {})
        return life_facts.wedding_day(a, ca.get("dob"), b, cb.get("dob"), first, self.start)

    # --- place -------------------------------------------------------------------
    def up(self, loc, typ):
        seen = 0
        while loc and seen < 12:
            if self.loc_type.get(loc) == typ:
                return loc
            loc = self.loc_parent.get(loc)
            seen += 1
        return ""

    def county_of(self, cid):
        return self.up((self.ch.get(cid) or {}).get("home", ""), "County")

    def place(self, cid):
        """(place_id, fort_id, county_id) of a soul's home - the best record of
        where their life happened."""
        h = (self.ch.get(cid) or {}).get("home", "")
        if not h:
            return "", "", ""
        return h, self.up(h, "Fortification"), self.up(h, "County")

    def household(self, cid):
        h = (self.ch.get(cid) or {}).get("home", "")
        return [x for x in self.home_members.get(h, []) if x != cid] if h else []

    # --- station -------------------------------------------------------------------
    def band(self, cid):
        if self._band is None:
            self._band = station_bands(self)
        return self._band.get(cid, "common")

    def lieges(self):
        if self._lieges is None:
            try:
                from db import lieges
                self._lieges = lieges.lieges_of(self.conn) or {}
            except Exception as exc:
                print(f"[annals] lieges skipped: {exc}")
                self._lieges = {}
        return self._lieges

    def lord_of(self, cid):
        """Whom a soul serves or answers to: council seat, service, liege
        (db/lieges.py - THE liege resolver), the ruler of their roof, their
        father's liege. '' when none."""
        c = self.ch.get(cid) or {}
        for x in (c.get("council_of"), c.get("serves_cid"), self.lieges().get(cid)):
            if x and x != cid and x in self.ch:
                return x
        for x in self.household(cid):
            if x in self.titles:
                return x
        for p in self.parents.get(cid, []):
            x = self.lieges().get(p)
            if x and x != cid and x in self.ch:
                return x
        return ""

    def faith_of(self, cid):
        return self.faith.get(cid) or ""

    def male(self, cid):
        return (self.ch.get(cid, {}).get("gender") or "").lower().startswith("m")


def station_bands(w_or_conn, cids=None):
    """{cid: 'clergy'|'noble'|'gentle'|'common'} (plan R4).

    clergy  - roles carry clergy words (outfit_store's clergy test, the faith's
              own titles included);
    noble   - is_noble, or holds a title;
    gentle  - household_roles' gentle-born rule (a commoner officer, or the
              commoner spouse or child of one), or a commoner whose station is
              officer/martial (outfit_store.station_of);
    common  - everyone else.
    Batch: the whole world's answer from the one read."""
    from db.outfit_store import station_of
    from db import household_roles as hr
    w = w_or_conn if isinstance(w_or_conn, _World) else _World(w_or_conn, world_start())
    officer = {}
    for cid, c in w.ch.items():
        try:
            officer[cid] = hr._is_officer_char({
                "dead": c["dead"], "roles": c["roles"], "council_of": c["council_of"]})
        except Exception:
            officer[cid] = False
    out = {}
    for cid in (cids if cids is not None else w.ch):
        c = w.ch.get(cid)
        if not c:
            continue
        st = station_of(c["noble"], c["roles"], None, w.faith_of(cid) or None)
        if st == "clergy":
            out[cid] = "clergy"
        elif c["noble"] or cid in w.titles:
            out[cid] = "noble"
        elif officer.get(cid) or st in ("officer", "martial") or any(
                officer.get(s) and not w.ch.get(s, {}).get("noble")
                for s in list(w.spouses.get(cid, ())) + w.parents.get(cid, [])):
            out[cid] = "gentle"
        else:
            out[cid] = "common"
    return out


def station_band(conn_or_row, cid):
    """One soul's band. `conn_or_row` is a connection (the batch read is made)
    or a mapping {cid: band} from station_bands."""
    if isinstance(conn_or_row, dict):
        return conn_or_row.get(cid, "common")
    return station_bands(conn_or_row, [cid]).get(cid, "common")


# ---------------------------------------------------------------------------
# making a deed
# ---------------------------------------------------------------------------

def _spec(kind):
    sp = deed_catalog.CATALOG[kind]
    if sp.when not in ("gen", "both"):
        raise ValueError(f"the Annals deal only gen/both kinds, not {kind}")
    return sp


def _deed(w, kind, did, minute, parties, *, facts=(), place=None, end_minute=0,
          ongoing=False, knowers=None):
    """One deed dict for deed_batch.write. `place` = (place_id, fort_id,
    county_id). Knowers are added by _knowers unless given."""
    sp = _spec(kind)
    minute = int(minute)
    if minute >= w.start_abs or minute < 1440:
        return None
    day = _day_of(minute)
    clean = []
    seen = set()
    for cid, role in parties:
        if not cid or cid not in w.ch or (cid, role) in seen:
            continue
        c = w.ch[cid]
        # No party born after the deed, and every party alive at it - but the
        # 'deceased' of a death, funeral or widowhood. An unfit ACTOR sinks
        # the deed; an unfit minor party is simply left out.
        born = bool(c["dob"]) and c["dob"] <= day
        if not born or (role != "deceased" and not w.alive(cid, day)):
            if role == sp.roles[0]:
                return None
            continue
        seen.add((cid, role))
        clean.append((cid, role))
    if not clean and kind != "calamity":
        return None
    pid, fid, cty = place or ("", "", "")
    facts = list(facts)
    if pid and not any(str(f).startswith("place:") for f in facts):
        nm = _clean(w.loc_name.get(fid) or w.loc_name.get(pid) or "")
        if nm:
            facts.append(f"place:{nm}")
    end_minute = int(end_minute or 0)
    if end_minute and end_minute >= w.start_abs:
        end_minute, ongoing = 0, True
    d = {"id": did, "kind": kind, "minute": minute, "end_minute": end_minute,
         "since_year": day.year, "ongoing": bool(ongoing),
         "place_id": pid or "", "fort_id": fid or "", "county_id": cty or "",
         "facts": [_clean(f) for f in facts if _clean(f)], "origin": ORIGIN,
         "text": "", "severity": int(sp.severity or 0), "part_of": "",
         "crime_key": "", "parties": clean}
    d["knowers"] = knowers if knowers is not None else _knowers(w, d, sp)
    return d


def _knowers(w, d, sp):
    """KNOWS_DEED for a deed by its publicity (plan 4d.3): every living
    party; public -> + the actor's household when the deed is within the last
    HOUSEHOLD_YEARS; private -> + the parties' close kin alive then; secret ->
    the parties alone. Every knower alive at the deed; outsiders >= 5."""
    m = d["minute"]
    day = _day_of(m)
    out, seen = [], set()

    def add(cid):
        if cid and cid not in seen and w.alive(cid, day):
            seen.add(cid)
            out.append((cid, VIA, m))
    for cid, role in d["parties"]:
        if role != "deceased":
            add(cid)
    pub = sp.publicity
    if pub == "public":
        if day >= _add_years(w.start, -HOUSEHOLD_YEARS) and d["parties"]:
            actor = next((c for c, r in d["parties"] if r == sp.roles[0]),
                         d["parties"][0][0])
            hh = [x for x in w.household(actor) if w.of_age(x, day, 5)]
            hh.sort(key=lambda x: _crc(f"{d['id']}|{x}"))
            for x in hh[:HOUSEHOLD_CAP]:
                add(x)
    elif pub == "private":
        for cid, _r in list(d["parties"]):
            for k in w.close_kin(cid):
                if w.of_age(k, day, 5):
                    add(k)
    return out


# ---------------------------------------------------------------------------
# THE SKELETON
# ---------------------------------------------------------------------------

def _skeleton_deeds(w, only=None):
    """Every structural deed of the world (or of the souls in `only`)."""
    out = []

    def want(*cids):
        return only is None or any(c in only for c in cids if c)

    def put(d):
        if d:
            out.append(d)

    adj = {}
    try:
        from db import religion_catalog as rc
    except Exception:
        rc = None

    def faith_entry(cid):
        rid = w.faith_of(cid)
        if not rc or not rid:
            return None
        try:
            return rc.get(rid), rc.resolve_id(rid)
        except Exception:
            return None

    # --- births and namings --------------------------------------------------
    for cid in sorted(w.ch):
        c = w.ch[cid]
        if not c["dob"] or c["dob"] >= w.start:
            continue
        par = w.parents.get(cid, [])
        mother = next((p for p in par if not w.male(p)), "")
        father = next((p for p in par if w.male(p) and p != mother), "")
        if not want(cid, mother, father):
            continue
        if w.is_bastard(cid, mother, father):
            father = ""                           # R7
        rng = _rng("birth", cid)
        m = _abs(c["dob"], rng.randrange(1440))
        parties = [(cid, "child")]
        if mother and w.ch.get(mother, {}).get("dob") and w.ch[mother]["dob"] < c["dob"]:
            parties.insert(0, (mother, "mother"))
        if father and w.ch.get(father, {}).get("dob") and w.ch[father]["dob"] < c["dob"]:
            parties.insert(1 if parties[0][1] == "mother" else 0, (father, "father"))
        put(_deed(w, "birth", deed_id("birth", cid), m, parties,
                  place=w.place(mother or father or cid)))
        if w.band(cid) in ("noble", "gentle"):
            fe = faith_entry(cid) or faith_entry(mother) or faith_entry(father)
            if fe and fe[1] != "rel_atheism":
                nd = c["dob"] + datetime.timedelta(days=7)
                nparties = [(cid, "child")]
                for p in (mother, father):
                    if p and w.alive(p, nd):
                        nparties.append((p, "parent"))
                put(_deed(w, "naming", deed_id("naming", cid),
                          _abs(nd, 600 + rng.randrange(240)), nparties,
                          facts=[f"what:{fe[0].get('adjective', '')}"],
                          place=w.place(mother or father or cid)))

    # --- betrothals and weddings ----------------------------------------------
    for k in sorted(w.wed, key=lambda s: tuple(sorted(s))):
        a, b = sorted(k)
        if a not in w.ch or b not in w.ch or not want(a, b):
            continue
        ca, cb = w.ch[a], w.ch[b]
        if not ca["dob"] or not cb["dob"]:
            continue
        day = _as_date(w.wed_day(a, b))
        if not day or day >= w.start or day <= max(ca["dob"], cb["dob"]):
            continue
        if w.male(a) and not w.male(b):
            groom, bride = a, b
        elif w.male(b) and not w.male(a):
            groom, bride = b, a
        else:
            groom, bride = a, b
        rng = _rng("wedding", a, b)
        guests = []
        for x in w.wider_kin(groom) + w.wider_kin(bride):
            if x in (groom, bride) or x in guests:
                continue
            if w.of_age(x, day, 7):
                guests.append(x)
        named = guests[:GUEST_CAP]
        bands = {w.band(groom), w.band(bride)}
        band = "noble" if "noble" in bands else ("gentle" if "gentle" in bands else "common")
        lo, hi = CROWD[band]
        n = len(named) + rng.randint(lo, hi)
        m = _abs(day, 600 + rng.randrange(180))
        parties = [(groom, "groom"), (bride, "bride")] + [(g, "guest") for g in named]
        put(_deed(w, "wedding", deed_id("wedding", a, b), m, parties,
                  facts=[f"n:{n}"], place=w.place(groom), end_minute=m + 360))
        if "noble" in bands and ca["dob"] and cb["dob"]:
            bday = day - datetime.timedelta(days=rng.randint(180, 730))
            floor = max(_add_years(ca["dob"], 7), _add_years(cb["dob"], 7))
            if bday < floor:
                bday = floor
            if bday < day:
                put(_deed(w, "betrothal", deed_id("betrothal", a, b),
                          _abs(bday, 660 + rng.randrange(240)),
                          [(groom, "groom"), (bride, "bride")], place=w.place(bride)))

    # --- deaths, funerals, widowhood ---------------------------------------------
    for cid in sorted(w.ch):
        c = w.ch[cid]
        if not c["dead"] or not c["died_on"] or c["died_on"] >= w.start:
            continue
        if not c["dob"] or c["died_on"] < c["dob"]:
            continue
        kin = set(w.close_kin(cid))
        if not want(cid, *kin):
            continue
        rng = _rng("death", cid)
        dm = c["died_minute"]
        if not dm or _day_of(dm) != c["died_on"]:
            dm = _abs(c["died_on"], rng.randrange(1440))
        cause = (c["cause"] or "").lower()
        parties = [(cid, "deceased")]
        facts = []
        if any(x in cause for x in ("childbed", "childbirth", "labour", "in labor")):
            kind = "death_childbirth"
            for kid in w.children.get(cid, []):
                kd = w.ch.get(kid, {}).get("dob")
                if kd and abs((kd - c["died_on"]).days) <= 3:
                    parties.append((kid, "child"))
                    break
        elif any(x in cause for x in ("battle", "war", "slain", "fell at", "killed in")):
            kind = "death_war"
        else:
            kind = "death_natural"
            if cause:
                facts.append(f"what:{c['cause']}")
        put(_deed(w, kind, deed_id("death", cid), dm, parties, facts=facts,
                  place=w.place(cid)))
        # The funeral: a few days on, never at or past the start.
        fm = min(dm + rng.randint(2, 4) * 1440 + rng.randrange(-120, 120),
                 w.start_abs - 180)
        if fm > dm:
            fday = _day_of(fm)
            chief = ""
            for s in sorted(w.spouses.get(cid, ())):
                if w.alive(s, c["died_on"]) and w.alive(s, fday):
                    chief = s
                    break
            if not chief:
                kids = [k2 for k2 in w.children.get(cid, []) if w.alive(k2, fday)]
                kids.sort(key=lambda k2: (w.ch[k2]["dob"], k2))
                chief = kids[0] if kids else ""
            mourners = [x for x in w.wider_kin(cid) + sorted(w.spouses.get(cid, ()))
                        if x != chief and w.of_age(x, fday, 5)]
            mourners = list(dict.fromkeys(mourners))[:MOURNER_CAP]
            fe = faith_entry(cid)
            rite = (fe[0].get("funeral_rite") if fe else "") or "burial"
            fparties = [(cid, "deceased")]
            if chief:
                fparties.append((chief, "chief_mourner"))
            fparties += [(x, "mourner") for x in mourners]
            put(_deed(w, "funeral", deed_id("funeral", cid), fm, fparties,
                      facts=[f"what:{_FUNERAL_RITE.get(rite, 'a burial')}"],
                      place=w.place(cid), end_minute=fm + 240))
        for s in sorted(w.spouses.get(cid, ())):
            wd = _as_date(w.wed_day(cid, s))
            if not w.alive(s, c["died_on"]) or (wd and wd > c["died_on"]):
                continue
            put(_deed(w, "widowed", deed_id("widowed", s, cid), dm + 1,
                      [(s, "widow"), (cid, "deceased")], place=w.place(s)))

    # --- stillbirths and miscarriages: a deed, never a node --------------------
    for cid in sorted(w.ch):
        c = w.ch[cid]
        if w.male(cid) or not c["dob"] or not w.spouses.get(cid):
            continue
        live = sorted(w.ch[k2]["dob"] for k2 in w.children.get(cid, [])
                      if w.ch.get(k2, {}).get("dob"))
        lost = 0
        for h in sorted(w.spouses[cid]):
            # At most TWO losses a woman, ~2.5% a married year (a quarter of
            # them still births). The first rates (5.5%, cap 3) gave the lord's
            # own house three dead children in the live smoke (10-19): the
            # record turned grim, and it is what memories are dealt FROM.
            if lost >= 2 or h not in w.ch or not want(cid, h):
                continue
            wd = _as_date(w.wed_day(cid, h))
            if not wd:
                continue
            if not c["dob"]:
                continue
            lo = max(wd, _add_years(c["dob"], _LOVER_MIN_AGE))
            hi = min(w.end_of_life(cid), w.end_of_life(h), _add_years(c["dob"], 45))
            yi = 0
            while lo + datetime.timedelta(days=365 * yi) < hi and lost < 2:
                y0 = lo + datetime.timedelta(days=365 * yi)
                rng = _rng("loss", cid, h, yi)
                yi += 1
                r = rng.random()
                if r >= 0.025:
                    continue
                kind = "stillbirth" if r < 0.006 else "miscarriage"
                day = _rand_day(rng, y0, min(y0 + datetime.timedelta(days=365), hi))
                if not day or any(abs((b - day).days) < 300 for b in live):
                    continue
                parties = [(cid, "mother")]
                if w.alive(h, day):
                    parties.append((h, "father"))
                d = _deed(w, kind, deed_id(kind, cid, h, yi), _abs(day, rng.randrange(1440)),
                          parties, place=w.place(cid))
                if d:
                    out.append(d)
                    live.append(day)
                    lost += 1

    # --- investitures: a titled soul whose parent died before the start ---------
    for cid in sorted(w.titles):
        if cid not in w.ch or w.ch[cid]["dead"]:
            continue
        dead_par = [p for p in w.parents.get(cid, [])
                    if w.ch.get(p, {}).get("dead") and w.ch[p]["died_on"]
                    and w.ch[p]["died_on"] < w.start]
        if not dead_par or not want(cid, *dead_par):
            continue
        dead_par.sort(key=lambda p: (not w.ch[p]["noble"], not w.male(p), p))
        p = dead_par[0]
        rng = _rng("investiture", cid)
        day = w.ch[p]["died_on"] + datetime.timedelta(days=rng.randint(20, 45))
        if day >= w.start:
            day = w.start - datetime.timedelta(days=1)
        if day <= w.ch[p]["died_on"] or not w.alive(cid, day):
            continue
        top = sorted(w.titles[cid], key=lambda t: _tier_rank(t[1]), reverse=True)[0]
        put(_deed(w, "investiture", deed_id("investiture", cid), _abs(day, 660),
                  [(cid, "heir"), (p, "deceased")],
                  facts=[f"what:{top[2]}"] if top[2] else [], place=w.place(cid)))
    return out


def _tier_rank(tier):
    try:
        from db import death_engine as de
        return de.TIER_ORDER.get(tier or "", 0)
    except Exception:
        return 0


def _fix_parties(deeds):
    """Only real deed dicts reach the writer."""
    return [d for d in deeds if isinstance(d, dict)]


def build_skeleton(conn, start_date=None, *, cids=None):
    """Record the structural past of every soul (or of `cids`). Deterministic
    and idempotent: the same deeds and ids on every run; existing ids are
    skipped. OUTSIDE any open transaction (a failed statement aborts one).
    Returns deed_batch.write's counts."""
    _ensure_ready(conn)
    w = _World(conn, start_date or world_start())
    deeds = _fix_parties(_skeleton_deeds(w, set(cids) if cids else None))
    return deed_batch.write(conn, deeds)


# ---------------------------------------------------------------------------
# THE COLOUR
# ---------------------------------------------------------------------------

def _window(w, cid, lo_age, hi_age=None):
    """[lo, hi) of the days a soul was lo_age..hi_age, inside the history
    window and before the start and their death."""
    c = w.ch[cid]
    if not c["dob"]:
        return None, None
    lo = max(_add_years(c["dob"], lo_age), _add_years(w.start, -HISTORY_YEARS))
    hi = w.end_of_life(cid)
    if hi_age is not None:
        hi = min(hi, _add_years(c["dob"], hi_age))
    return lo, hi


def _recent_day(w, rng, lo, hi):
    if lo is None or hi is None or hi <= lo:
        return None
    rlo = max(lo, _add_years(w.start, -RECENT_YEARS))
    if rlo < hi and rng.random() < RECENT_SHARE:
        return _rand_day(rng, rlo, hi)
    return _rand_day(rng, lo, hi)


def _circle(w, cid):
    """Who a soul's days are spent beside: kin, the roof, friends."""
    out = list(w.wider_kin(cid)) + sorted(w.spouses.get(cid, ()))
    out += w.household(cid) + sorted(w.friends.get(cid, ()))
    return [x for x in dict.fromkeys(out) if x != cid and x in w.ch]


def _pick(rng, xs, n):
    xs = sorted(xs)
    rng.shuffle(xs)
    return xs[:n]


class _Colourer:
    def __init__(self, w, coloured_before):
        self.w = w
        self.coloured = coloured_before   # souls who may only be minor parties
        self.made = {}                    # deed id -> deed, this batch
        self.used = {}                    # cid -> particulars already dealt

    def may_act(self, cid):
        return cid not in self.coloured

    def deal(self, cid, options, rng):
        """A particular for this soul, dealt WITHOUT replacement while unused
        ones remain (two boar hunts that both end in the same fall read as a
        copy). Seeded by the caller's rng, so still deterministic."""
        opts = sorted(options or ())
        if not opts:
            return ""
        used = self.used.setdefault(cid, set())
        fresh = [o for o in opts if o not in used] or opts
        pick = rng.choice(fresh)
        used.add(pick)
        return pick

    def add(self, d):
        if isinstance(d, dict) and d["id"] not in self.made:
            self.made[d["id"]] = d
            return d
        return None

    # --- the kinds -------------------------------------------------------------
    def _k_tournament(self, cid, rng, i):
        w = self.w
        if not w.male(cid):
            return None
        day = _recent_day(w, rng, *_window(w, cid, 16, 46))
        if not day:
            return None
        lord = w.lord_of(cid)
        host = lord if lord and w.of_age(lord, day, 16) else cid
        parties = []
        facts = []
        if rng.random() < 0.3:
            parties.append((cid, "champion"))
        else:
            cands = [x for x, c in w.ch.items() if x != cid and w.male(x)
                     and w.band(x) in ("noble", "gentle") and self.may_act(x)
                     and w.of_age(x, day, 18) and w.age(x, day) <= 45]
            champ = _pick(rng, cands, 1)
            if champ:
                parties.append((champ[0], "champion"))
            else:
                facts.append("champion:a stranger knight")
            parties.append((cid, "contender"))
        for x in _pick(rng, [x for x in _circle(w, cid) if w.male(x)
                             and w.band(x) in ("noble", "gentle")
                             and w.of_age(x, day, 16) and w.age(x, day) <= 50], rng.randint(0, 2)):
            parties.append((x, "contender"))
        if host != cid:
            parties.append((host, "host"))
        pl = w.place(host)
        return _deed(self.w, "tournament", deed_id("tournament", cid, i),
                     _abs(day, 540 + rng.randrange(240)), parties,
                     facts=facts + ([f"place:{w.ch[host]['name']}'s lists"] if not pl[0] else []),
                     place=pl, end_minute=_abs(day, 1080))

    def _k_knighting(self, cid, rng, i):
        w = self.w
        if not w.male(cid) or self.once(cid, "knighting"):
            return None
        martial = any(m in " ".join(w.ch[cid]["roles"]).lower() for m in _MARTIAL)
        if w.band(cid) == "gentle" and not martial:
            return None
        if not martial and _rng("knightly", cid).random() >= 0.7:
            return None
        lo, hi = _window(w, cid, 16, 22)
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        lord = ""
        for p in w.parents.get(cid, []):
            if w.male(p) and w.ch[p]["noble"] and w.of_age(p, day, 30):
                lord = p
        if not lord:
            x = w.lord_of(cid)
            if x and w.of_age(x, day, 18):
                lord = x
        if not lord:
            return None
        return _deed(w, "knighting", deed_id("knighting", cid),
                     _abs(day, 600 + rng.randrange(180)), [(cid, "knight"), (lord, "lord")],
                     place=w.place(lord), end_minute=_abs(day, 1020))

    def _k_hunt(self, cid, rng, i):
        w = self.w
        day = _recent_day(w, rng, *_window(w, cid, 14))
        if not day:
            return None
        band = w.band(cid)
        sp = deed_catalog.CATALOG["hunt"]
        what = deed_catalog.particulars(sp, band if band in ("noble", "gentle") else "gentle")
        how = deed_catalog.particulars(sp, "how")
        comp = _pick(rng, [x for x in _circle(w, cid) if w.of_age(x, day, 14)],
                     rng.randint(1, 4))
        parties = [(cid, "host")] + [(x, "companion") for x in comp]
        return _deed(w, "hunt", deed_id("hunt", cid, i), _abs(day, 420 + rng.randrange(180)),
                     parties, facts=[f"what:{self.deal(cid, what, rng)}", f"how:{self.deal(cid, how, rng)}"],
                     place=w.place(cid), end_minute=_abs(day, 1020))

    def _k_feast(self, cid, rng, i):
        w = self.w
        day = _recent_day(w, rng, *_window(w, cid, 14))
        if not day:
            return None
        band = w.band(cid)
        b = band if band in ("noble", "gentle") else "common"
        what = deed_catalog.particulars(deed_catalog.CATALOG["feast"], b)
        guests = _pick(rng, [x for x in _circle(w, cid) if w.of_age(x, day, 7)],
                       rng.randint(2, 6))
        lo, hi = CROWD[b]
        n = len(guests) + rng.randint(lo, hi)
        return _deed(w, "feast", deed_id("feast", cid, i), _abs(day, 1020 + rng.randrange(120)),
                     [(cid, "host")] + [(x, "guest") for x in guests],
                     facts=[f"what:{self.deal(cid, what, rng)}", f"n:{n}"], place=w.place(cid),
                     end_minute=_abs(day, 1380))

    def _k_fosterage(self, cid, rng, i):
        w = self.w
        if self.once(cid, "fosterage"):
            return None
        lo, hi = _window(w, cid, *FOSTER_AGE_RANGE)
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        homes = {w.ch[p]["home"] for p in w.parents.get(cid, []) if w.ch.get(p)}
        homes.add(w.ch[cid]["home"])
        kin = set(w.close_kin(cid)) | set(w.wider_kin(cid))
        cands = []
        for t in sorted(w.titles):
            for x in [t] + sorted(w.spouses.get(t, ())):
                if x in kin or x == cid or x not in w.ch:
                    continue
                if w.ch[x]["home"] in homes or not w.of_age(x, day, 25):
                    continue
                cands.append(x)
        fp = _pick(rng, set(cands), 1)
        if not fp:
            return None
        end = _add_years(w.ch[cid]["dob"], rng.randint(14, 16))
        return _deed(w, "fosterage", deed_id("fosterage", cid),
                     _abs(day, 720), [(cid, "ward"), (fp[0], "foster_parent")],
                     place=w.place(fp[0]),
                     end_minute=_abs(end, 720) if end < w.end_of_life(cid) else 0)

    def _k_squire_service(self, cid, rng, i):
        w = self.w
        if not w.male(cid) or self.once(cid, "squire_service"):
            return None
        lo, hi = _window(w, cid, 12, 15)
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        par = set(w.parents.get(cid, []))
        cands = []
        lord = w.lord_of(cid)
        if lord and lord not in par:
            cands.append(lord)
        for x in w.household(cid) + sorted(w.titles):
            if x in par or x == cid or x not in w.ch or not w.male(x):
                continue
            if any(m in " ".join(w.ch[x]["roles"]).lower() for m in _MARTIAL) \
                    or w.ch[x]["noble"]:
                cands.append(x)
        cands = [x for x in dict.fromkeys(cands)
                 if w.of_age(x, day, 21) and w.age(x, day) - w.age(cid, day) >= 8]
        if not cands:
            return None
        knight = cands[0] if (lord in cands and rng.random() < 0.5) else _pick(rng, cands, 1)[0]
        end = _add_years(w.ch[cid]["dob"], rng.randint(18, 21))
        return _deed(w, "squire_service", deed_id("squire_service", cid),
                     _abs(day, 720), [(cid, "squire"), (knight, "knight")],
                     place=w.place(knight),
                     end_minute=_abs(end, 720) if end < w.end_of_life(cid) else 0)

    def _k_oath_of_fealty(self, cid, rng, i):
        w = self.w
        if cid not in w.titles or self.once(cid, "oath_of_fealty"):
            return None
        liege = w.lieges().get(cid)
        if not liege or liege not in w.ch:
            return None
        lo, hi = _window(w, cid, 16)
        if not lo:
            return None
        if w.ch[liege]["dob"]:
            lo = max(lo, _add_years(w.ch[liege]["dob"], 14))
        for p in w.parents.get(cid, []):        # after the investiture
            dp = w.ch.get(p, {}).get("died_on")
            if w.ch.get(p, {}).get("dead") and dp:
                lo = max(lo, dp + datetime.timedelta(days=50))
        hi = min(hi, w.end_of_life(liege))
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        return _deed(w, "oath_of_fealty", deed_id("oath_of_fealty", cid, liege),
                     _abs(day, 660), [(cid, "vassal"), (liege, "lord")],
                     place=w.place(liege), end_minute=_abs(day, 900))

    def _k_battle_fought(self, cid, rng, i):
        w = self.w
        if not w.male(cid):
            return None
        band = w.band(cid)
        martial = any(m in " ".join(w.ch[cid]["roles"]).lower() for m in _MARTIAL)
        if band == "gentle" and not martial:
            return None
        day = _recent_day(w, rng, *_window(w, cid, 16, 56))
        if not day:
            return None
        parties = [(cid, "soldier")]
        lord = w.lord_of(cid)
        if lord and w.of_age(lord, day, 14):
            parties.append((lord, "lord"))
        cty = rng.choice(w.counties) if w.counties else ""
        return _deed(w, "battle_fought", deed_id("battle_fought", cid, i),
                     _abs(day, 480 + rng.randrange(300)), parties,
                     place=(cty, "", cty), end_minute=_abs(day, 1140))

    def _k_office_granted(self, cid, rng, i):
        w = self.w
        if self.once(cid, "office_granted"):
            return None
        c = w.ch[cid]
        lord = c["council_of"] or c["serves_cid"]
        if not lord or lord == cid or lord not in w.ch:
            return None
        from db.outfit_store import station_of
        office = ""
        for r in c["roles"]:
            st = station_of(False, [r])
            if st in ("officer", "martial") or r in ("Chancellor", "Marshal", "Steward",
                                                    "Spymaster", "Physician", "Sheriff"):
                office = r
                break
        if not office:
            return None
        lo, hi = _window(w, cid, 18)
        lo = max(lo, _add_years(w.start, -12)) if lo else None
        hi = min(hi, w.start - datetime.timedelta(days=365)) if hi else None
        lo = max(lo, _add_years(w.ch[lord]["dob"], 14)) if lo and w.ch[lord]["dob"] else lo
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        return _deed(w, "office_granted", deed_id("office_granted", cid),
                     _abs(day, 660), [(cid, "officer"), (lord, "lord")],
                     facts=[f"what:{office.lower()}"], place=w.place(lord))

    def _widow_of_craft(self, x, craft, day):
        """A widow carrying on her late husband's workshop (he died on or
        before `day`, his roles held the craft) may take an apprentice of
        either sex; every other master keeps to his or her own sex."""
        w = self.w
        if w.male(x):
            return False
        for h in sorted(w.spouses.get(x, ())):
            hc = w.ch.get(h)
            if (hc and w.male(h) and hc["dead"] and hc["died_on"] and hc["died_on"] <= day
                    and craft in " ".join(hc["roles"]).lower()):
                return True
        return False

    def _vow_faith(self, cid):
        """(qualifies, only_secretly): whether the soul's open or SECRET faith
        has celibate clergy, and whether only the secret one does."""
        try:
            from db import religion_catalog as rc
        except Exception:
            return False, False

        def celibate(rid):
            if not rid:
                return False
            try:
                return (rc.get(rid).get("clergy") or {}).get("celibate", False) is True
            except Exception:
                return False
        openly = celibate(self.w.faith_of(cid))
        secretly = celibate(self.w.secret_faith.get(cid))
        return openly or secretly, secretly and not openly

    def _k_apprenticeship(self, cid, rng, i):
        w = self.w
        if self.once(cid, "apprenticeship"):
            return None
        blob = " ".join(w.ch[cid]["roles"]).lower()
        craft = next((cw for cw in _CRAFT_WORDS if cw in blob), "")
        if not craft:
            return None
        lo, hi = _window(w, cid, 12, 16)
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        cty = w.county_of(cid)
        # A master holds the craft himself and is of the apprentice's sex - or
        # is a widow carrying on her late husband's workshop (his roles held
        # the craft, hers need not), who may take either.
        masters = [x for x, c in w.ch.items() if x != cid
                   and (c["home"] == w.ch[cid]["home"] or (cty and w.county_of(x) == cty))
                   and w.of_age(x, day, 25) and w.age(x, day) - w.age(cid, day) >= 15
                   and ((craft in " ".join(c["roles"]).lower() and w.male(x) == w.male(cid))
                        or self._widow_of_craft(x, craft, day))]
        parties = [(cid, "apprentice")]
        m = _pick(rng, masters, 1)
        if m:
            parties.append((m[0], "master"))
        end = _add_years(day, 7)
        return _deed(w, "apprenticeship", deed_id("apprenticeship", cid),
                     _abs(day, 480), parties, facts=[f"what:{craft}"],
                     place=w.place(cid),
                     end_minute=_abs(end, 480) if end < w.end_of_life(cid) else 0)

    def _k_fair(self, cid, rng, i):
        w = self.w
        day = _recent_day(w, rng, *_window(w, cid, 12))
        if not day:
            return None
        what = deed_catalog.particulars(deed_catalog.CATALOG["fair"], "common")
        comp = _pick(rng, [x for x in w.wider_kin(cid) if w.of_age(x, day, 7)],
                     rng.randint(0, 2))
        return _deed(w, "fair", deed_id("fair", cid, i), _abs(day, 480 + rng.randrange(300)),
                     [(cid, "attendee")] + [(x, "attendee") for x in comp],
                     facts=[f"what:{self.deal(cid, what, rng)}"], place=w.place(cid),
                     end_minute=_abs(day, 1080))

    def _k_illness_survived(self, cid, rng, i):
        w = self.w
        if self.once(cid, "illness_survived"):
            return None
        day = _recent_day(w, rng, *_window(w, cid, 5))
        if not day:
            return None
        what = deed_catalog.particulars(deed_catalog.CATALOG["illness_survived"], "")
        return _deed(w, "illness_survived", deed_id("illness_survived", cid),
                     _abs(day, rng.randrange(1440)), [(cid, "sufferer")],
                     facts=[f"what:{self.deal(cid, what, rng)}"], place=w.place(cid))

    def _k_vows(self, cid, rng, i):
        w = self.w
        if self.once(cid, "vows"):
            return None
        # Vows only where the faith's clergy are celibate (open or secret
        # faith), and only for a soul who never married.
        ok, secret_only = self._vow_faith(cid)
        if not ok or w.spouses.get(cid) or any(cid in u for u in w.unions):
            return None       # wed, widowed, put aside or a concubine: no vows
        lo, hi = _window(w, cid, 16, 25)
        day = _rand_day(rng, lo, hi)
        if not day:
            return None
        # Vows kept under a secret faith are the soul's alone to know.
        # The fact 'secret' keeps them out of the house record too
        # (deed_record._kept_secret), though the kind is public.
        kn = [(cid, VIA, _abs(day, 600))] if secret_only else None
        return _deed(w, "vows", deed_id("vows", cid), _abs(day, 600),
                     [(cid, "vowed")], place=w.place(cid), end_minute=_abs(day, 840),
                     knowers=kn, facts=["secret"] if secret_only else ())

    def _k_pilgrimage(self, cid, rng, i):
        w = self.w
        day = _recent_day(w, rng, *_window(w, cid, 16))
        if not day:
            return None
        what = deed_catalog.particulars(deed_catalog.CATALOG["pilgrimage"], "")
        end = day + datetime.timedelta(days=rng.randint(30, 120))
        return _deed(w, "pilgrimage", deed_id("pilgrimage", cid, i), _abs(day, 420),
                     [(cid, "pilgrim")], facts=[f"what:{self.deal(cid, what, rng)}"],
                     place=w.place(cid),
                     end_minute=_abs(end, 420) if end < w.end_of_life(cid) else 0)

    def once(self, cid, kind):
        return any(d["kind"] == kind and any(c == cid for c, _r in d["parties"])
                   for d in self.made.values()) or (cid, kind) in self.w.has_kind

    # (kind, weight) per band; a kind's own rules decide whether it applies.
    POOLS = {
        "noble": (("tournament", 2), ("knighting", 3), ("hunt", 3), ("feast", 3),
                  ("fosterage", 2), ("squire_service", 2), ("oath_of_fealty", 2),
                  ("battle_fought", 2), ("illness_survived", 1), ("pilgrimage", 1)),
        "gentle": (("squire_service", 2), ("office_granted", 3), ("hunt", 2),
                   ("feast", 3), ("battle_fought", 1), ("knighting", 1),
                   ("illness_survived", 1), ("pilgrimage", 0.5)),
        "common": (("apprenticeship", 3), ("fair", 3), ("feast", 3),
                   ("illness_survived", 2), ("pilgrimage", 0.5)),
        "clergy": (("vows", 3), ("pilgrimage", 2), ("feast", 1), ("illness_survived", 1)),
    }

    def colour(self, cid, circle):
        w = self.w
        band = w.band(cid)
        rng = _rng("colour", cid)
        want = rng.randint(5, 9) if circle else rng.randint(3, 5)
        pool = list(self.POOLS.get(band, self.POOLS["common"]))
        made = 0
        for i in range(want * 4):
            if made >= want or not pool:
                break
            kinds, weights = zip(*pool)
            kind = rng.choices(kinds, weights=weights)[0]
            krng = _rng("colour", cid, kind, i)
            try:
                d = getattr(self, f"_k_{kind}")(cid, krng, i)
            except Exception as exc:
                print(f"[annals] {kind} for {cid} skipped: {exc}")
                d = None
            if self.add(d):
                made += 1
        return made

    # --- the county's calamities --------------------------------------------------
    def calamities(self, cid):
        w = self.w
        cty = w.county_of(cid)
        if not cty:
            return 0
        n = 0
        rng = _rng("calamity", cty)
        what = deed_catalog.particulars(deed_catalog.CATALOG["calamity"], "")
        lo = _add_years(w.start, -HISTORY_YEARS)
        for i in range(rng.randint(2, 4)):
            r2 = _rng("calamity", cty, i)
            day = _rand_day(r2, lo, w.start)
            m = _abs(day, r2.randrange(1440))
            if not w.of_age(cid, day, 5):
                continue
            did = deed_id("calamity", cty, i)
            d = self.made.get(did)
            if d is None:
                d = _deed(w, "calamity", did, m, [], facts=[f"what:{r2.choice(what)}"],
                          place=(cty, "", cty), end_minute=m + r2.randint(3, 90) * 1440,
                          knowers=[])
                if not d:
                    continue
                self.made[did] = d
            if all(k[0] != cid for k in d["knowers"]):
                d["knowers"].append((cid, VIA, d["minute"]))
                n += 1
        return n

    # --- explain the roll -----------------------------------------------------------
    def explain(self, cid):
        """For each strong OUTGOING feeling (|opinion| or |trust| >= 60, or a
        friend/rival/lover bond) with no deed between the pair yet, one deed
        that accounts for it. Never touches a regard value."""
        w = self.w
        made = 0
        feel = w.regard.get(cid, {})
        cands = []
        for other, (op, tr, bond) in feel.items():
            if other not in w.ch or other == cid:
                continue
            if other in set(w.close_kin(cid)):
                continue                       # kinship explains itself
            strength = max(abs(op or 0), abs(tr or 0))
            if strength < EXPLAIN_THRESHOLD and not bond:
                continue
            if bond == "rival":
                sign = -1
            elif bond in ("friend", "lover"):
                sign = 1
            else:
                sign = 1 if (op if op else tr or 0) > 0 else -1
            cands.append((-strength, other, sign))
        cands.sort()
        for _s, other, sign in cands:
            if made >= EXPLAIN_MAX:
                break
            if frozenset((cid, other)) in w.pairs or self._pair_made(cid, other):
                continue
            if not self.may_act(other):
                continue       # an already-coloured soul is never a new actor
            d = self._explain_one(cid, other, sign)
            if self.add(d):
                made += 1
        return made

    def _pair_made(self, a, b):
        for d in self.made.values():
            ps = {c for c, _r in d["parties"]}
            if a in ps and b in ps:
                return True
        return False

    def _explain_one(self, cid, other, sign):
        w = self.w
        rng = _rng("explain", cid, other)
        if not w.ch[cid]["dob"] or not w.ch[other]["dob"]:
            return None             # no birth day, no window to place a deed in
        lo = max(_add_years(w.ch[cid]["dob"], 10), _add_years(w.ch[other]["dob"], 10),
                 _add_years(w.start, -HISTORY_YEARS))
        hi = min(w.end_of_life(cid), w.end_of_life(other))
        if sign > 0:
            r = rng.random()
            kind = "life_saved" if r < 0.2 else ("favour" if r < 0.75 else "debt_forgiven")
            if kind == "debt_forgiven":
                lo = max(lo, _add_years(w.ch[other]["dob"], 18), _add_years(w.ch[cid]["dob"], 16))
            day = _recent_day(w, rng, lo, hi)
            if not day:
                return None
            roles = {"life_saved": ("saviour", "saved"), "favour": ("giver", "receiver"),
                     "debt_forgiven": ("lender", "debtor")}[kind]
            facts = []
            parts = deed_catalog.particulars(deed_catalog.CATALOG[kind], "")
            if parts:
                facts.append(f"what:{self.deal(cid, parts, rng)}")
            return _deed(w, kind, deed_id(kind, other, cid), _abs(day, rng.randrange(1440)),
                         [(other, roles[0]), (cid, roles[1])], facts=facts,
                         place=w.place(other))
        # negative: a slight - or, where plausible, a broken match
        plausible = (w.male(cid) != w.male(other) and w.band(cid) == "noble"
                     and w.band(other) == "noble"
                     and abs((w.ch[cid]["dob"] - w.ch[other]["dob"]).days) < 365 * 12)
        if plausible and rng.random() < 0.35:
            blo = max(lo, _add_years(w.ch[cid]["dob"], 12), _add_years(w.ch[other]["dob"], 12))
            bhi = min(hi, _add_years(min(w.ch[cid]["dob"], w.ch[other]["dob"]), 22))
            for s in list(w.spouses.get(cid, ())) + list(w.spouses.get(other, ())):
                for a in (cid, other):
                    if s in w.spouses.get(a, ()):
                        wd = _as_date(w.wed_day(a, s))
                        if wd:
                            bhi = min(bhi, wd)
            day = _rand_day(rng, blo, bhi)
            if day:
                return _deed(w, "betrothal_broken", deed_id("betrothal_broken", other, cid),
                             _abs(day, 660), [(other, "jilter"), (cid, "jilted")],
                             place=w.place(cid))
        day = _recent_day(w, rng, lo, hi)
        if not day:
            return None
        parts = deed_catalog.particulars(deed_catalog.CATALOG["slight"], "")
        return _deed(w, "slight", deed_id("slight", other, cid), _abs(day, 600 + rng.randrange(600)),
                     [(other, "offender"), (cid, "offended")],
                     facts=[f"what:{self.deal(cid, parts, rng)}"], place=w.place(other))


# ---------------------------------------------------------------------------
# DRAMA ARCS - the colour past (plan drama-arcs-and-secrets, Stage C)
#
# Exes, one-night stands, friends turned rivals, rivals turned friends, and the
# origin of every friend/rival bond. Dealt per FULL soul at the user's rates,
# with a full OR thin partner, as private gen-only deeds nobody reacts to.
#
# THE ADULTERY LAW (user, 2026-10-20): a romance deed falls only in a calendar
# year in which NEITHER party was married - the marriage's own years (wed ..
# the end of the marriage by either death, or the world's start), read from
# MARRIED_TO / WIDOW_OF / FORMER_SPOUSE_OF, never today's status. A soul with
# no such year with any partner is dealt nothing. Everything here is therefore
# unshameful by construction, so none of it can surface as a secret.
#
# NEVER here: an IS_LOVER / IS_RIVAL / IS_FRIEND edge written or removed, a
# regard value touched. The arcs only RECORD the end state the graph holds:
# friend->rival is dealt only for a pair that IS rivals now, rival->friend only
# for a pair that IS friends now.
# ---------------------------------------------------------------------------

DRAMA_RATES = {"ex": 0.50, "one_night": 0.50, "friend_rival": 0.10, "rival_friend": 0.10}
_ROMANCE_UP, _ROMANCE_DOWN = {"Lustful", "Gregarious"}, {"Chaste", "Shy"}
_FRIEND_UP, _FRIEND_DOWN = {"Gregarious"}, {"Shy"}
_RATE_UP, _RATE_DOWN, _RATE_MAX = 1.3, 0.6, 0.9
_LOVER_MIN_AGE = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN  # db.bond_rules.LOVER_MIN_AGE
_FRIEND_MIN_AGE = 5           # childhood friendships are allowed
_RIVAL_MIN_AGE = 14
_ARC_GAP_YEARS = 2            # an arc's second deed falls at least this many years on
_PARTNER_GAP_YEARS = 10       # birth years apart, at most
_MAX_PARTNER_TRIES = 40
_ROMANCE_KINDS = ("courtship_ended", "one_night")
_ORIGIN_KINDS = {"friend": ("friendship_begun", "reconciled"),
                 "rival": ("rivalry_begun", "falling_out")}
_LOVER_ORIGIN = "lovers_begun"
_LOVER_BACK_YEARS = 6         # the recollection's "one to six years back" (edge_memory_engine._dealt_lover_since)


def _lead_words(traits):
    out = set()
    for t in traits or ():
        s = str(t or "").strip()
        i = 0
        while i < len(s) and s[i].isalpha():
            i += 1
        if i:
            out.add(s[:i])
    return out


def rivalry_ground(a, b):
    """The ground dealt to a pair (edge_memory_engine._rivalry_ground), comma-
    free the way Deed.facts holds it."""
    from db.edge_memory_engine import _rivalry_ground
    return " ".join(_clean(_rivalry_ground(a, b)).split())


class _Drama:
    """Deals the drama arcs of the `todo` souls into a _Colourer. Pure over
    the _World plus a few bulk reads; writes nothing."""

    def __init__(self, conn, w, col, todo, player_romance=False):
        self.w, self.col = w, col
        self.no_romance = (set() if player_romance else
                           {x for x, c in w.ch.items() if "Player" in (c.get("roles") or [])})
        self.sex, self.traits = {}, {}
        try:
            for cid, sx, vt, ht in _rows(
                    conn, "MATCH (c:Character) RETURN c.id, c.sexuality, "
                          "c.visible_traits, c.hidden_traits ORDER BY c.id"):
                self.sex[cid] = sx or ""
                self.traits[cid] = _lead_words(list(vt or []) + list(ht or []))
        except Exception as exc:
            print(f"[annals] drama traits skipped: {exc}")
        self.lovers = {}            # cid -> set (IS_LOVER now: never an ex)
        try:
            for a, b in _rows(conn, "MATCH (a:Character)-[:IS_LOVER]-(b:Character) "
                                    "RETURN DISTINCT a.id, b.id ORDER BY a.id, b.id"):
                self.lovers.setdefault(a, set()).add(b)
        except Exception:
            pass
        self.former = {}            # cid -> [(other, since date or None)]
        try:
            for a, b, since in _rows(
                    conn, "MATCH (a:Character)-[r:FORMER_SPOUSE_OF]->(b:Character) "
                          "RETURN a.id, b.id, r.since ORDER BY a.id, b.id"):
                self.former.setdefault(a, []).append((b, _as_date(since)))
                self.former.setdefault(b, []).append((a, _as_date(since)))
        except Exception:
            pass
        # kinds a pair already holds (a rerun, or an earlier batch)
        self.pair_kinds = {}
        want = sorted({k for ks in _ORIGIN_KINDS.values() for k in ks}
                      | set(_ROMANCE_KINDS) | {_LOVER_ORIGIN})
        try:
            for a, b, kind in _rows(
                    conn, "MATCH (a:Character)-[:INVOLVED_IN]->(d:Deed)<-[:INVOLVED_IN]-"
                          "(b:Character) WHERE a.id IN $ids AND a.id <> b.id AND d.kind IN $k "
                          "RETURN DISTINCT a.id, b.id, d.kind ORDER BY a.id, b.id, d.kind",
                    {"ids": sorted(todo), "k": want}):
                self.pair_kinds.setdefault(frozenset((a, b)), set()).add(kind)
        except Exception as exc:
            print(f"[annals] drama pair read skipped: {exc}")
        self._blocked = {}
        self._kin = {}
        self._faith = {}

    # --- the adultery law -------------------------------------------------------
    def blocked_years(self, cid):
        """Calendar years in which `cid` was (or may have been) married."""
        if cid in self._blocked:
            return self._blocked[cid]
        w = self.w
        out = set()
        c = w.ch.get(cid) or {}
        dob = c.get("dob")
        floor = (dob.year + _LOVER_MIN_AGE) if dob else w.start.year - HISTORY_YEARS
        for s in sorted(w.spouses.get(cid, ())):
            try:
                wed = _as_date(w.wed_day(cid, s))
            except Exception:
                wed = None
            ends = [d for d in (w.death_day(cid), w.death_day(s)) if d]
            end = min(ends + [w.start])
            lo = wed.year if wed else floor          # no wedding day: unwed years unknowable
            out.update(range(min(lo, end.year), end.year + 1))
        for _s, since in self.former.get(cid, ()):
            end = since or w.start
            out.update(range(floor, end.year + 1))   # a past marriage of unknown years
        self._blocked[cid] = out
        return out

    def free_years(self, cid):
        w = self.w
        c = w.ch.get(cid) or {}
        if not c.get("dob"):
            return set()
        lo = max(c["dob"].year + _LOVER_MIN_AGE, w.start.year - HISTORY_YEARS)
        hi = w.start.year - 1
        dd = w.death_day(cid)
        if dd:
            hi = min(hi, dd.year)
        return set(range(lo, hi + 1)) - self.blocked_years(cid)

    # --- who may be a partner ---------------------------------------------------
    def kin(self, cid):
        if cid in self._kin:
            return self._kin[cid]
        w = self.w
        par = set(w.parents.get(cid, []))
        sib = set(w.siblings(cid))
        out = par | sib | set(w.children.get(cid, [])) | set(w.spouses.get(cid, ()))
        for s in sib:                                   # nieces and nephews
            out |= set(w.children.get(s, []))
        for p in par:
            out |= set(w.parents.get(p, []))            # grandparents
            for aunt in w.siblings(p):                  # aunts, uncles, first cousins
                out.add(aunt)
                out |= set(w.children.get(aunt, []))
        for ch in w.children.get(cid, []):              # grandchildren
            out |= set(w.children.get(ch, []))
        out.discard(cid)
        self._kin[cid] = out
        return out

    def faith_id(self, cid):
        if cid not in self._faith:
            f = self.w.faith_of(cid)
            try:
                from db import religion_catalog as catalog
                f = catalog.resolve_id(f) if f else ""
            except Exception:
                pass
            self._faith[cid] = f
        return self._faith[cid]

    def orients(self, a, b):
        """Would each seek the other at all (db.lovers.is_sexuality_compatible,
        both ways)?"""
        from types import SimpleNamespace
        from db.lovers import is_sexuality_compatible
        ca, cb = self.w.ch[a], self.w.ch[b]
        sa = SimpleNamespace(sexuality=self.sex.get(a, ""), gender=ca["gender"])
        sb = SimpleNamespace(sexuality=self.sex.get(b, ""), gender=cb["gender"])
        return is_sexuality_compatible(sa, sb) and is_sexuality_compatible(sb, sa)

    def rate(self, kind, cid):
        base = DRAMA_RATES[kind]
        tr = self.traits.get(cid, set())
        up, down = ((_ROMANCE_UP, _ROMANCE_DOWN) if kind in ("ex", "one_night")
                    else (_FRIEND_UP, _FRIEND_DOWN))
        m = 1.0
        if tr & up:
            m *= _RATE_UP
        if tr & down:
            m *= _RATE_DOWN
        return max(0.0, min(_RATE_MAX, base * m))

    def pair_day(self, a, b, year, rng):
        """A day in `year` when both were 16+ and alive, before the world's
        start; None when there is none."""
        w = self.w
        lo = max(datetime.date(year, 1, 1),
                 _add_years(w.ch[a]["dob"], _LOVER_MIN_AGE),
                 _add_years(w.ch[b]["dob"], _LOVER_MIN_AGE))
        hi = min(datetime.date(year, 12, 31), w.start - datetime.timedelta(days=1))
        for x in (a, b):
            dd = w.death_day(x)
            if dd:
                hi = min(hi, dd - datetime.timedelta(days=1))
        if hi < lo:
            return None
        return lo + datetime.timedelta(days=rng.randrange((hi - lo).days + 1))

    def candidates(self, cid, rng):
        """Romance partners for `cid` in a stable order: the county's own
        first, each group shuffled by the soul's own stream."""
        w, col = self.w, self.col
        me = w.ch[cid]
        kin = self.kin(cid)
        taken = self.lovers.get(cid, set())
        my_faith = self.faith_id(cid)
        cty = w.county_of(cid)
        near, far = [], []
        for x in sorted(w.ch):
            c = w.ch[x]
            if (x == cid or not c["dob"] or x in kin or x in taken
                    or not col.may_act(x)):
                continue
            if abs(c["dob"].year - me["dob"].year) > _PARTNER_GAP_YEARS:
                continue
            f = self.faith_id(x)
            if my_faith and f and my_faith != f:
                continue                         # no altar would have them both
            if not self.orients(cid, x):
                continue
            # A SAME-SEX ROMANCE IS NEVER COLOUR (user, 2026-10-20). In 1066 it
            # is the scandal the Against Nature trait names, and traits drive
            # deeds: a homosexual soul with no such trait carries it as a
            # longing never acted on (their secret may say so), and the acted-on
            # kind comes only through the trait's own secret pairs. Bjorn
            # Underhill, homosexual and trait-less, was dealt a night with a man.
            if c.get("gender") and me.get("gender") and c["gender"] == me["gender"]:
                continue
            (near if cty and w.county_of(x) == cty else far).append(x)
        rng.shuffle(near)
        rng.shuffle(far)
        return near + far

    def romance(self, cid, kind, skip):
        """The (partner, day) of one romance deed for `cid`, or None."""
        rng = _rng("drama", kind, cid)
        mine = self.free_years(cid)
        if not mine:
            return None
        tries = 0
        for x in self.candidates(cid, rng):
            if x in skip or x in self.no_romance:
                continue
            shared = sorted(mine & self.free_years(x))
            if not shared:
                continue
            tries += 1
            rng.shuffle(shared)
            for y in shared[:6]:
                day = self.pair_day(cid, x, y, rng)
                if day:
                    return x, day
            if tries > _MAX_PARTNER_TRIES:
                break
        return None

    # --- the deals --------------------------------------------------------------
    def put(self, kind, cid, other, day, rng, facts=()):
        m = _abs(day, 480 + rng.randrange(720))
        d = _deed(self.w, kind, deed_id(kind, cid, other), m,
                  [(cid, "actor"), (other, "other")], facts=facts,
                  place=self.w.place(cid), knowers=[])
        if not d:
            return None
        d["knowers"] = [(c, "did", d["minute"]) for c, _r in d["parties"]]
        added = self.col.add(d)
        if added:
            self.pair_kinds.setdefault(frozenset((cid, other)), set()).add(kind)
        return added

    def deal_romance(self, cid):
        made = 0
        if cid in self.no_romance:
            return 0
        # a partner already held in a romance deed (a rerun, an earlier batch)
        # is never dealt a second one
        used = {x for pair, ks in self.pair_kinds.items() if cid in pair
                and ks & set(_ROMANCE_KINDS) for x in pair if x != cid}
        for kind, deed_kind in (("ex", "courtship_ended"), ("one_night", "one_night")):
            if self.col.once(cid, deed_kind):
                continue
            if _rng("drama-roll", kind, cid).random() >= self.rate(kind, cid):
                continue
            hit = self.romance(cid, kind, used)
            if not hit:
                continue
            other, day = hit
            used.add(other)
            if self.put(deed_kind, cid, other, day, _rng("drama-put", kind, cid, other)):
                made += 1
        return made

    def _pair_window(self, a, b, min_age):
        w = self.w
        if not w.ch[a]["dob"] or not w.ch[b]["dob"]:
            return None, None
        lo = max(_add_years(w.ch[a]["dob"], min_age), _add_years(w.ch[b]["dob"], min_age),
                 _add_years(w.start, -HISTORY_YEARS))
        hi = min(w.end_of_life(a), w.end_of_life(b))
        return lo, hi

    def _bond_partners(self, cid, bond):
        """Souls `cid` holds `bond` with now that may still act and share no
        origin deed with `cid`."""
        w = self.w
        origin = set(_ORIGIN_KINDS["friend"] + _ORIGIN_KINDS["rival"])
        out = []
        for other, (_op, _tr, b) in sorted(w.regard.get(cid, {}).items()):
            if (b == bond and other != cid and other in w.ch and w.ch[other]["dob"]
                    and self.col.may_act(other)
                    and not (self.pair_kinds.get(frozenset((cid, other)), set()) & origin)):
                out.append(other)
        return out

    def deal_arc(self, cid, kind):
        """friend_rival: friendship_begun, then falling_out (the pair IS rivals
        now). rival_friend: rivalry_begun, then reconciled (the pair IS friends
        now). Two deeds at least _ARC_GAP_YEARS years apart.

        The roll is made only by a soul who HAS a current rival (friend_rival)
        or friend (rival_friend): rolled for everyone, the 10% landed on souls
        with no such bond and the arc came out at 0 of 29 (user, 2026-10-20:
        roll it among those it can happen to)."""
        first_kind, second_kind, now, min_age = (
            ("friendship_begun", "falling_out", "rival", _FRIEND_MIN_AGE)
            if kind == "friend_rival" else
            ("rivalry_begun", "reconciled", "friend", _RIVAL_MIN_AGE))
        partners = self._bond_partners(cid, now)
        if not partners:
            return 0
        if _rng("drama-roll", kind, cid).random() >= self.rate(kind, cid):
            return 0
        if self.col.once(cid, second_kind):
            return 0
        rng = _rng("drama-arc", kind, cid)
        rng.shuffle(partners)
        gap = datetime.timedelta(days=365 * _ARC_GAP_YEARS + 1)
        for other in partners:
            lo, hi = self._pair_window(cid, other, min_age)
            if lo is None or hi is None:
                continue
            last_first = hi - gap - datetime.timedelta(days=1)
            if last_first <= lo:
                continue
            r2 = _rng("drama-arc-days", kind, cid, other)
            d1 = _recent_day(self.w, r2, lo, last_first)
            d2 = _recent_day(self.w, r2, d1 + gap, hi) if d1 else None
            if not d1 or not d2:
                continue
            ground = [f"what:{rivalry_ground(cid, other)}"]
            a = self.put(first_kind, cid, other, d1, r2,
                         ground if first_kind == "rivalry_begun" else [])
            b = self.put(second_kind, cid, other, d2, r2,
                         ground if second_kind == "falling_out" else [])
            if a and b:
                return 2
            if a:                                # never a lone beginning
                self.col.made.pop(a["id"], None)
                self.pair_kinds.get(frozenset((cid, other)), set()).discard(first_kind)
        return 0

    def deal_lovers(self, cid):
        """A LOVER bond gets `lovers_begun` (bf1031: the Deeds window showed
        "became rivals" but never "became lovers"): a SECRET deed, its knowers
        the pair alone (put() names no one else), dated one to six years back
        like the recollection's own stand-in
        (edge_memory_engine._dealt_lover_since), which prefers this deed's year
        when it exists. Read from the IS_LOVER edges themselves, not w.regard
        (one bond word per pair: a friend-and-lover reads as a friend there).
        Spouses are skipped (a marriage has its own deeds)."""
        made = 0
        w = self.w
        for other in sorted(self.lovers.get(cid, ())):
            if (other == cid or other not in w.ch or not w.ch[other]["dob"]
                    or not self.col.may_act(other)
                    or other in w.spouses.get(cid, ())
                    or "lovers_begun" in self.pair_kinds.get(frozenset((cid, other)), set())):
                continue
            lo, hi = self._pair_window(cid, other, _LOVER_MIN_AGE)
            if lo is None or hi is None:
                continue
            a, b = sorted((cid, other))
            rng = _rng("drama-origin", "lovers_begun", a, b)
            back = _add_years(w.start, -rng.randint(1, _LOVER_BACK_YEARS))
            lo = max(lo, back)
            hi = min(hi, w.start)
            if hi <= lo + datetime.timedelta(days=2):
                continue
            day = _rand_day(rng, lo, hi - datetime.timedelta(days=1))
            if day and self.put("lovers_begun", cid, other, day, rng, []):
                made += 1
        return made

    def deal_origins(self, cid):
        """Every friend / rival bond the soul holds with no origin deed gets
        one (an arc already dealt counts), and every lover bond its
        `lovers_begun` (deal_lovers)."""
        made = self.deal_lovers(cid)
        w = self.w
        for bond, kind, min_age in (("friend", "friendship_begun", _FRIEND_MIN_AGE),
                                    ("rival", "rivalry_begun", _RIVAL_MIN_AGE)):
            for other in self._bond_partners(cid, bond):
                lo, hi = self._pair_window(cid, other, min_age)
                if lo is None or hi is None or hi <= lo + datetime.timedelta(days=2):
                    continue
                a, b = sorted((cid, other))
                rng = _rng("drama-origin", kind, a, b)
                day = _recent_day(w, rng, lo, hi - datetime.timedelta(days=1))
                if not day:
                    continue
                facts = [f"what:{rivalry_ground(cid, other)}"] if kind == "rivalry_begun" else []
                if self.put(kind, cid, other, day, rng, facts):
                    made += 1
        return made

    def run(self, souls):
        """Romance and the two arcs for every adult soul FIRST, then the plain
        bond origins: an arc is a pair's origin, so it must be dealt before
        any neighbour's origin pass claims the pair."""
        n = 0
        adults = []
        for cid in souls:
            c = self.w.ch.get(cid)
            if (c and not c["dead"] and c["dob"]
                    and self.w.age(cid, self.w.start) >= _LOVER_MIN_AGE):
                adults.append(cid)
        for step in ("romance", "friend_rival", "rival_friend", "origins"):
            for cid in adults:
                try:
                    if step == "romance":
                        n += self.deal_romance(cid)
                    elif step == "origins":
                        n += self.deal_origins(cid)
                    else:
                        n += self.deal_arc(cid, step)
                except Exception as exc:
                    print(f"[annals] drama {step} for {cid} skipped: {exc}")
        return n


# ---------------------------------------------------------------------------
# rolled knowers of a soul's world-gen secrets (user: "there must still be a
# chance someone knows a secret")
# ---------------------------------------------------------------------------

_INTIMATE_ODDS = 0.20
_SERVANT_ODDS = 0.10
_CHAPLAIN_ODDS = 0.15
_PIOUS = 60


def _secret_knowers(conn, w, cid, skip_rolled=False):
    rows = _rows(conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                       "WHERE d.origin = 'worldgen' AND r.role IN ['actor', 'partner'] "
                       "RETURN DISTINCT d.id, d.minute ORDER BY d.id", {"c": cid})
    if rows and skip_rolled:
        # A deed that already has a rolled knower (a non-party told via
        # worldgen) was rolled once: never roll it again.
        # A PARTY's own edge is no roll (Argon, 10-22): counting it would mark
        # every deed rolled before anyone was.
        doers = {(str(d), str(x)) for d, x in _rows(
            conn, "MATCH (x:Character)-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.origin = 'worldgen' RETURN d.id, x.id")}
        rolled = set()
        for did, kid in _rows(
                conn, "MATCH (k:Character)-[r:KNOWS_DEED]->(d:Deed) "
                      "WHERE d.origin = 'worldgen' AND r.via = $v "
                      "RETURN d.id, k.id", {"v": VIA}):
            if (str(did), str(kid)) not in doers:
                rolled.add(did)
        rows = [r for r in rows if r[0] not in rolled]
    if not rows:
        return []
    from db.outfit_store import station_of
    player = {x for x, c in w.ch.items() if "Player" in c["roles"]}
    now = w.start
    intimates = [x for x in w.close_kin(cid) if w.alive(x, now) and w.age(x, now) >= 10]
    for f in sorted(w.friends.get(cid, ())):
        op = w.regard.get(f, {}).get(cid, (0, 0, ""))[0] or 0
        # The player holds no rolled opinion of anyone, so for HIM the friend
        # bond itself (either direction) is the test (user, 10-22).
        if (op > 60 or f in player) and w.alive(f, now):
            intimates.append(f)
    # Lovers and rivals are intimates too (user, 10-22), a bond in EITHER
    # direction. Appended AFTER kin and friends: each (deed, knower) roll is
    # its own deterministic draw, so adding candidates changes no one else's.
    bonded = set()
    for x, (_op, _tr, b) in w.regard.get(cid, {}).items():
        if b in ("lover", "rival"):
            bonded.add(x)
    for x, held in w.regard.items():
        if held.get(cid, (0, 0, ""))[2] in ("lover", "rival"):
            bonded.add(x)
    # w.regard holds ONE bond word per pair and a friend is not overwritten by
    # a lover (_load_feelings), so a friend-and-lover reads as a friend there
    # (Argon, 10-22): ask the graph for the lover and rival edges themselves.
    for table in ("IS_LOVER", "IS_RIVAL"):
        try:
            for (x,) in _rows(conn, f"MATCH (c:Character {{id: $c}})-[:{table}]-"
                                    f"(x:Character) RETURN DISTINCT x.id", {"c": cid}):
                bonded.add(x)
        except Exception as exc:
            print(f"[annals] {table} of {cid} not read: {exc}")
    for x in sorted(bonded):
        if (x != cid and x in w.ch and w.ch[x]["dob"] and w.alive(x, now)
                and w.age(x, now) >= 10):
            intimates.append(x)
    hh = w.household(cid)
    servants = sorted(x for x in hh if w.alive(x, now)
                      and station_of(w.ch[x]["noble"], w.ch[x]["roles"]) == "servant")
    chaplains = sorted(x for x in hh if w.alive(x, now)
                       and station_of(w.ch[x]["noble"], w.ch[x]["roles"], None,
                                      w.faith_of(x) or None) == "clergy")
    out = []
    for did, minute in rows:
        parties = {r[0] for r in _rows(conn, "MATCH (x:Character)-[:INVOLVED_IN]->"
                                             "(d:Deed {id: $d}) RETURN x.id", {"d": did})}
        m = int(minute or 0)
        if m < 1440:
            m = w.start_abs - 1440
        for x in dict.fromkeys(intimates):
            if x in parties:      # the player is rolled like any intimate (10-22)
                continue
            if _rng("secret-knows", did, x).random() < _INTIMATE_ODDS:
                out.append((x, did, VIA, m))
        if servants:
            s = sorted(servants, key=lambda x: _crc(f"{did}|{x}"))[0]
            if s not in parties and s not in player \
                    and _rng("secret-servant", did, s).random() < _SERVANT_ODDS:
                out.append((s, did, VIA, m))
        if chaplains and w.ch[cid]["piety"] >= _PIOUS:
            ch = chaplains[0]
            if ch not in parties and ch not in player \
                    and _rng("secret-chaplain", did, ch).random() < _CHAPLAIN_ODDS:
                out.append((ch, did, VIA, m))
    return out


# ---------------------------------------------------------------------------
# the doors
# ---------------------------------------------------------------------------

def _ensure_ready(conn):
    """The tables the Annals write must exist. NO DDL here (law 4: DDL inside
    a caller's transaction would commit it) - read-only checks that cannot
    fail; the schema is made at boot / by the birth schema doctor."""
    if conn.__dict__.get("_sov_annals_ready"):
        return True
    tables = set()
    for r in _rows(conn, "CALL show_tables() RETURN *"):
        tables.update(str(x) for x in r[:2])     # (id, name, ...) in 0.11
    if not {"Deed", "INVOLVED_IN", "KNOWS_DEED", "Character"} <= tables:
        raise RuntimeError("the Deed store is not in this world")
    cols = {r[1] for r in _rows(conn, "CALL table_info('Character') RETURN *")}
    if "annals_v" not in cols:
        raise RuntimeError("Character.annals_v is missing (schema.POST_BIRTH_MIGRATIONS)")
    conn.__dict__["_sov_annals_ready"] = True
    return True


def _load_feelings(conn, w, cids):
    """w.regard {a: {b: (opinion, trust, bond)}} for the souls coloured (and
    the reverse opinions their friends hold, for the secret roll); w.friends;
    w.pairs = pairs already sharing a deed; w.has_kind = (cid, kind) held."""
    ids = sorted(cids)
    w.regard, w.friends, w.pairs, w.has_kind = {}, {}, set(), set()
    if not ids:
        return
    for table, slot in (("OPINION_OF", 0), ("TRUST_OF", 1)):
        for a, b, s in _rows(conn, f"MATCH (a:Character)-[r:{table}]->(b:Character) "
                                   "WHERE a.id IN $ids OR b.id IN $ids "
                                   "RETURN a.id, b.id, r.score", {"ids": ids}):
            cur = list(w.regard.setdefault(a, {}).get(b, (0, 0, "")))
            cur[slot] = int(s or 0)
            w.regard[a][b] = tuple(cur)
    for table, word in (("IS_FRIEND", "friend"), ("IS_RIVAL", "rival"), ("IS_LOVER", "lover")):
        try:
            rows = _rows(conn, f"MATCH (a:Character)-[:{table}]-(b:Character) "
                               "WHERE a.id IN $ids RETURN DISTINCT a.id, b.id", {"ids": ids})
        except Exception:
            rows = []
        for a, b in rows:
            cur = list(w.regard.setdefault(a, {}).get(b, (0, 0, "")))
            if not cur[2] or word == "rival":
                cur[2] = word
            w.regard[a][b] = tuple(cur)
            if word == "friend":
                w.friends.setdefault(a, set()).add(b)
    for a, b in _rows(conn, "MATCH (a:Character)-[:INVOLVED_IN]->(d:Deed)<-[:INVOLVED_IN]-"
                            "(b:Character) WHERE a.id IN $ids AND a.id <> b.id "
                            "RETURN DISTINCT a.id, b.id", {"ids": ids}):
        w.pairs.add(frozenset((a, b)))
    for a, k in _rows(conn, "MATCH (a:Character)-[:INVOLVED_IN]->(d:Deed) "
                            "WHERE a.id IN $ids AND d.origin = 'annals' "
                            "RETURN DISTINCT a.id, d.kind", {"ids": ids}):
        w.has_kind.add((a, k))


def _player_circle(w):
    pl = sorted(x for x, c in w.ch.items() if "Player" in c["roles"])
    out = set(pl)
    for p in pl:
        out |= set(w.close_kin(p))
    return out


def colour_many(conn, cids, start_date=None, *, player_romance=False):
    """Colour every soul of `cids` not yet at ANNALS_VERSION, as ONE batch:
    within it nobody counts as already coloured (their memories are written
    after), so they may act in each other's deeds. Returns counts. Writes
    outside any open transaction.

    `player_romance`: may the lord be dealt a romantic past (an ex, a one-night
    stand), as actor or partner? The wizard asks (user, 2026-10-20: "just ask
    in the wizard"). Only the forge passes it; every later, lazy colouring
    leaves it False, so the lord's love life is fixed once, at the forge."""
    _ensure_ready(conn)
    w = _World(conn, start_date or world_start())
    todo = sorted(c for c in dict.fromkeys(cids or ()) if c in w.ch
                  and w.ch[c]["annals_v"] < ANNALS_VERSION)
    if not todo:
        return {"souls": 0, "deeds": 0, "involved": 0, "knows": 0}
    coloured = {x for x, c in w.ch.items() if c["annals_v"] >= ANNALS_VERSION}
    _load_feelings(conn, w, todo)
    circle = _player_circle(w)
    col = _Colourer(w, coloured)
    extra_knows = []
    for cid in todo:
        if w.ch[cid]["dead"]:
            continue                          # the gen-dead keep their skeleton
        col.colour(cid, cid in circle or w.ch[cid]["tier"] == 0)
        col.calamities(cid)
        col.explain(cid)
        try:
            extra_knows += _secret_knowers(conn, w, cid)
        except Exception as exc:
            print(f"[annals] secret knowers for {cid} skipped: {exc}")
    try:
        _Drama(conn, w, col, todo, player_romance=player_romance).run(todo)    # exes, one-night stands, friend/rival arcs
    except Exception as exc:
        print(f"[annals] drama arcs skipped: {exc}")
    res = deed_batch.write(conn, list(col.made.values()))
    res["knows"] += deed_batch.add_knowers(conn, extra_knows)
    conn.execute("UNWIND $ids AS i MATCH (c:Character {id: i}) SET c.annals_v = $v",
                 {"ids": todo, "v": ANNALS_VERSION})
    res["souls"] = len(todo)
    return res


def backfill_lovers_begun(conn, start_date=None):
    """Doctor (bf1031): `lovers_begun` for every standing IS_LOVER pair of a
    world forged before the Annals dealt it - the same dealing as the forge
    (_Drama.deal_lovers), so a pair holding one is skipped (idempotent) and
    the deed's knowers are the pair alone. Returns the deeds written; never
    raises."""
    try:
        _ensure_ready(conn)
        w = _World(conn, start_date or world_start())
        ids = sorted({x for a, b in _rows(
            conn, "MATCH (a:Character)-[:IS_LOVER]-(b:Character) "
                  "RETURN DISTINCT a.id, b.id") for x in (a, b)} & set(w.ch))
        if not ids:
            return 0
        col = _Colourer(w, set())
        drama = _Drama(conn, w, col, ids)
        n = 0
        for cid in ids:
            if not w.ch[cid]["dead"]:
                n += drama.deal_lovers(cid)
        res = deed_batch.write(conn, list(col.made.values()))
        return int(res.get("deeds", 0))
    except Exception as exc:
        print(f"[annals] lovers_begun backfill skipped: {exc}")
        return 0


def roll_secret_knowers(conn, cid, start_date=None):
    """The rolled knowers of ONE soul's origin='worldgen' secret deeds (a soul
    enriched in play gets its secret AFTER ensure_colour ran). Same odds and
    rules as the colour pass (intimates - kin, friends, lovers, rivals, the
    player among them - one household servant, the chaplain if pious; never
    the player as servant/chaplain, never a party); KNOWS_DEED via 'worldgen',
    no feelings, no queue. Idempotent: a deed that already has a rolled
    knower is skipped and add_knowers skips a known (soul, deed). Returns how
    many knowers were written; never raises."""
    if not cid:
        return 0
    try:
        _ensure_ready(conn)
        w = _World(conn, start_date or world_start())
        if cid not in w.ch:
            return 0
        _load_feelings(conn, w, [cid])
        rows = _secret_knowers(conn, w, cid, skip_rolled=True)
        return deed_batch.add_knowers(conn, rows) if rows else 0
    except Exception as exc:
        print(f"[annals] secret knowers for {cid} skipped: {exc}")
        return 0


def roll_all_secret_knowers(conn, start_date=None):
    """Boot doctor (world_doctors revision 14): the rolled knowers for EVERY
    soul holding an origin='worldgen' secret, in a world forged before the
    roll existed (before 10-18) or before it counted the player, lovers and
    rivals. ADDS ONLY MISSING (knower, deed) edges - add_knowers skips a pair
    already known, so a second run writes nothing and nothing is removed or
    altered. Unlike roll_secret_knowers it does NOT skip a deed that already
    has a rolled knower (that would shut out the new candidates). Returns how
    many knowers were written."""
    _ensure_ready(conn)
    cids = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character)-[r:INVOLVED_IN]->(d:Deed) "
              "WHERE d.origin = 'worldgen' AND r.role IN ['actor', 'partner'] "
              "RETURN DISTINCT c.id")})
    if not cids:
        return 0
    w = _World(conn, start_date or world_start())
    cids = [c for c in cids if c in w.ch]
    _load_feelings(conn, w, cids)
    rows = []
    for cid in cids:
        try:
            rows += _secret_knowers(conn, w, cid)
        except Exception as exc:
            print(f"[annals] secret knowers for {cid} skipped: {exc}")
    return deed_batch.add_knowers(conn, rows) if rows else 0


def ensure_colour(conn, cid, start_date=None):
    """THE one door: a soul's colour, once (Character.annals_v). A soul
    already at the current version returns at once. Never raises - a past
    that could not be dealt must not cost the enrichment it rides on."""
    if not cid:
        return None
    try:
        _ensure_ready(conn)
        r = _rows(conn, "MATCH (c:Character {id: $c}) RETURN coalesce(c.annals_v, 0)",
                  {"c": cid})
        if not r or int(r[0][0] or 0) >= ANNALS_VERSION:
            return None
        return colour_many(conn, [cid], start_date)
    except Exception as exc:
        print(f"[annals] colour for {cid} skipped: {exc}")
        return None


# ---------------------------------------------------------------------------
# for the memory writer (R30) - which deeds a soul would remember
# ---------------------------------------------------------------------------

def deeds_for_memory(conn, cid, n, today=None):
    """The soul's top deeds by the recall ranking: salience x the role's
    weight (deed_kinds_new.ROLE_WEIGHT; a party in the actor's place is 1.0),
    faded by age through recall.score (a salience >= 8 deed is core and never
    fades). -> [{id, kind, minute, role, salience, score, facts}]."""
    from db import recall
    from db.deed_kinds_new import ROLE_WEIGHT
    today = _as_date(today) or world_start()
    best = {}
    for did, kind, minute, role, facts in _rows(
            conn, "MATCH (c:Character {id: $c})-[r:INVOLVED_IN]->(d:Deed) "
                  "WHERE d.minute >= 1440 RETURN d.id, d.kind, d.minute, r.role, d.facts "
                  "ORDER BY d.id", {"c": cid}):
        sp = deed_catalog.CATALOG.get(kind or "")
        sal = int(getattr(sp, "salience", 0) or 0)
        if not sal:
            continue
        imp = sal * ROLE_WEIGHT.get(role or "", 1.0)
        days = max(0, (today - _day_of(minute)).days)
        sc = recall.score(round(imp), days)
        if did not in best or sc > best[did]["score"]:
            best[did] = {"id": did, "kind": kind, "minute": int(minute), "role": role or "",
                         "salience": sal, "score": sc,
                         "facts": [f for f in (facts or "").split(",") if f]}
    ranked = sorted(best.values(), key=lambda d: (-d["score"], -d["minute"], d["id"]))
    return ranked[:max(0, int(n))]
