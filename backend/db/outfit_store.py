"""
Outfits — what the world reads off your back.

CLOTHES ARE VALUES (clothes-values epic, docs/clothes_values_plan.md). What a
soul wears lives in `Character.outfit` (JSON):

    {"v": 1, "worn": {slot: instance}, "last": {...} | null, "minted": bool,
     "station": <the station the clothes claim>,
     "descriptor": <the stranger's name for the wearer>,
     "tag": <the roll tag in the worn item ids>, "band": <age band>}

and `Character.clothing` is DERIVED from it (outfit_values.describe_outfit).
`wear()` below is the ONE writer of both, together — text and canvas can never
disagree (commit 03a3e2b's law). Nothing else may SET c.clothing.

`get_outfit` keeps the old record shape ({station, descriptor, description})
that name_knowledge and sneak_state read for disguise and witnesses; the
legacy GameState.outfits JSON is still read for a soul with no values yet.

Garments are ItemNodes (db/wardrobe.py mints them lazily). Every other item
system filters them out through `not_garment()` / `is_garment()` here.
"""
import functools
import itertools
import json
import sys

# TRAITS ARE VALUES NOW (trait-dress, 2026-09-28). The old TRAIT_ACCENTS /
# trait_accent_of / apply_trait_accent — a prose clause the painter alone
# appended to the garb — are retired: a soul's visible traits weight the
# roll itself (outfit_catalogue.TRAIT_DRESS), so the dossier, the prompts
# and the painter read the one derived sentence.


def outfit_sentence(rec):
    """The canonical attire sentence for a soul (the dossier's Attire section
    and the base for portrait composition)."""
    from db import portrait
    return portrait.outfit_sentence(rec)


PRESETS = {
    "noble_finery": {
        "station": "noble",
        "description": "a fine ermine-trimmed surcoat over embroidered wool, "
                       "rings on both hands, a heavy signet",
        "descriptor": "a richly dressed noble, ermine at the collar",
    },
    "servants_garb": {
        "station": "servant",
        "description": "a plain servant's tunic in household drab, a cloth "
                       "cap, worn soft shoes",
        "descriptor": "a servant in household drab",
    },
    "commoners_wool": {
        "station": "commoner",
        "description": "rough undyed wool, patched at the elbows, a frayed "
                       "hood and mud-caked boots",
        "descriptor": "a commoner in rough patched wool",
    },
    "merchants_clothes": {
        "station": "merchant",
        "description": "a sturdy traveling coat of good broadcloth, a "
                       "satchel, road dust on decent boots",
        "descriptor": "a traveling merchant in road-dusted broadcloth",
    },
    "monks_habit": {
        "station": "clergy",
        "description": "a coarse brown habit, knotted cord, sandals, and a "
                       "wooden cross at the breast",
        "descriptor": "a monk in a coarse brown habit",
    },
    # A household officer is NOT a peasant: a steward, chancellor or reeve wears
    # the livery of the hall he keeps — dyed wool, a badge of office — plainer
    # than his lord but a world above undyed grey.
    "officers_livery": {
        "station": "officer",
        "description": "the livery of a great household: a well-cut tunic of "
                       "good dyed wool, a clean linen shirt, a leather belt "
                       "bearing a badge of office, a mantle at the shoulder",
        "descriptor": "a household officer in the hall's livery",
    },
    # A fighting man is dressed for war, whatever his birth — the captain of the
    # guard and the marshal both, mail over a padded coat and a sword on the hip.
    "war_harness": {
        "station": "martial",
        "description": "a knee-length hauberk of riveted mail over a padded "
                       "gambeson, a long sword belted at the hip, a cloak "
                       "pinned at the shoulder",
        "descriptor": "an armed man in a mail hauberk",
    },
}

STATIONS = ("noble", "officer", "martial", "commoner", "servant", "merchant", "clergy")

# The preset each station falls back to when a soul was never dressed by hand.
STATION_PRESET = {
    "noble": "noble_finery", "officer": "officers_livery",
    "martial": "war_harness", "servant": "servants_garb",
    "commoner": "commoners_wool", "merchant": "merchants_clothes",
    "clergy": "monks_habit",
}

_CLERGY_WORDS = ("chaplain", "priest", "monk", "nun", "abbot", "bishop", "friar",
                 "volkhv", "godi", "priestess", "cleric", "shrine", "hermit")
# Trade. "keeper" lives in _OFFICER_WORDS below and SUBSTRING-matches
# "innkeeper", so every hospitality trade has to be named here and
# tested first, or the man who sells you ale is dressed as a
# chancellor's clerk.
_MERCHANT_WORDS = ("merchant", "innkeeper", "trader", "tavern",
                   "alehouse", "bathhouse", "guildmaster", "monger",
                   "banker", "tailor", "draper", "mercer", "jeweler")
_SERVANT_WORDS = ("maid", "kitchen", "servant", "cook", "page", "scullion", "groom")
# Fighting men — dressed in mail for a portrait whatever their rank.
_MARTIAL_WORDS = ("marshal", "constable", "captain", "knight", "serjeant",
                  "sergeant", "man-at-arms", "master-at-arms", "warden",
                  "guard", "warrior", "soldier")
# Civil household officers — livery, not rags and not ermine.
# The keepers are NAMED, never the bare word: "keeper" also matched the
# Lighthouse Keeper and the plain "Keeper" of a wild landmark, working
# commoners whom the user (2026-11-01) wants dressed as commoners. The posts
# that are an office stay: a toll, a warehouse, a granary, a "Keeper of the
# linen". (Innkeeper / Tavern / Bathhouse Keeper are trade, tested first;
# a Shrine / Moon / Ovoo Keeper is clergy, tested before both.)
_OFFICER_WORDS = ("steward", "chancellor", "chamberlain", "seneschal", "reeve",
                  "mayor",   # a city's head (db/reeves.MAYOR_ROLE) dresses as the reeve does
                  "bailiff", "sheriff", "treasurer", "spymaster", "physician",
                  "toll keeper", "warehouse keeper", "granary keeper",
                  "keeper of", "master of")


def is_martial(roles=None):
    """A soul who bears arms as their office — painted in mail, not finery."""
    blob = " ".join(str(r).lower() for r in (roles or []))
    return any(w in blob for w in _MARTIAL_WORDS)


def is_officer(roles=None):
    """A civil household officer — the livery tier, above a commoner."""
    blob = " ".join(str(r).lower() for r in (roles or []))
    return any(w in blob for w in _OFFICER_WORDS)


# Every faith's clergy titles (religion_catalog) — station_of knew neither an
# Imam nor a Rabbi nor a Cathar Perfect. They count for the soul's OWN public
# faith only (the `faith` argument): a Catholic "Court Imam" is laity, exactly
# as physique's beard rule has it (physique_probe pins that), and a caller
# that passes no faith gets the old resolver unchanged. Matched WHOLE-STRING
# (a role equal to the title, any case), never by substring: "Kammermeister"
# is no Tengri Kam and "Elder Son" is no Cathar Elder. The atheist
# "Philosopher" wears no habit and is never clergy.
_AMBIGUOUS_CLERGY_TITLES = frozenset({"elder", "sister", "scholar"})
_CLERGY_RANKS = ("shrine", "parish", "prelate", "monastic", "court", "monk", "nun")


@functools.lru_cache(maxsize=32)
def faith_clergy_titles(faith=None):
    """Casefolded clergy titles of ONE faith, or of every faith (minus the
    ambiguous words) when `faith` is None."""
    try:
        from db import religion_catalog as rc
    except Exception:
        return frozenset()
    if faith:
        entries = [rc.CATALOG.get(rc.ALIASES.get(faith, faith))]
    else:
        entries = list(rc.CATALOG.values())
    titles = set()
    for entry in entries:
        if not entry:
            continue
        for rank in _CLERGY_RANKS:
            t = (entry.get("clergy") or {}).get(rank)
            if isinstance(t, str) and t.strip():
                titles.add(t.strip().casefold())
    titles.discard("philosopher")
    if not faith:
        titles -= _AMBIGUOUS_CLERGY_TITLES
    return frozenset(titles)


def _is_faith_clergy(roles, faith=None):
    if not faith:
        return False
    titles = faith_clergy_titles(faith)
    return any(str(r or "").strip().casefold() in titles for r in (roles or []))


def station_of(is_noble, roles=None, title_tier=None, faith=None):
    """What station a soul's clothes should claim — the ONE resolver.

    Both the world-gen enrichment prompt (which writes Character.clothing) and
    the portrait composer (which paints it) ask this, so a noble cannot be
    described in rags by one and dressed in ermine by the other.

    ORDER MATTERS — the identity a portrait should SHOW wins. Clergy over rank
    (a bishop's son in orders wears the habit). A fighting man's office over
    his birth: a noble marshal is painted armed, not in ermine, and a
    commoner-born captain is armed all the same. A civil officer (steward,
    chancellor) gets livery even with no title — the old resolver called him a
    peasant and enrichment dressed him in undyed grey. Trade sits above office
    only to break the "innkeeper"/"keeper" substring tie; a genuine officer
    carries no merchant word.

    `faith` (the soul's public faith id, optional) adds that faith's own
    clergy titles (religion_catalog) — an Imam, a Rabbi, a Cathar "Elder".
    """
    blob = " ".join(str(r).lower() for r in (roles or []))
    if any(w in blob for w in _CLERGY_WORDS) or _is_faith_clergy(roles, faith):
        return "clergy"
    if any(w in blob for w in _MARTIAL_WORDS):
        return "martial"
    if is_noble or title_tier is not None:
        return "noble"
    # Trade BEFORE office: an office word may still sit inside a trade's
    # name. Whoever is tested first wins, and a keeper of an inn is a
    # merchant.
    if any(w in blob for w in _MERCHANT_WORDS):
        return "merchant"
    if any(w in blob for w in _OFFICER_WORDS):
        return "officer"
    if any(w in blob for w in _SERVANT_WORDS):
        return "servant"
    return "commoner"


# Those who actually hold the realm. `station_of` deliberately has no such
# tier — for CLOTHES a king and a baron are both "noble finery" — but the
# client dyes a figure's cloak by station, and a ruler must not read as one
# more lord in a hall full of them.
_RULER_ROLES = ("ruler", "king", "queen", "emperor", "empress", "duke",
                "duchess", "count", "countess", "liege", "consort", "heir")


def _roles_without_title_words(roles):
    try:
        from db import lieges as _lieges
    except ImportError:          # a probe that put backend/db itself on sys.path
        import lieges as _lieges
    return _lieges.strip_title_roles(roles)


def station_kind(is_noble, roles=None, title_tier=None):
    """Station for the CLIENT — `station_of` plus a ruler tier on top.

    One resolver still owns the answer; this only splits the top off it, so
    cloth and portrait can never disagree about anyone below a crown.
    """
    base = station_of(is_noble, roles, title_tier)
    if base in ("clergy", "martial"):
        return base            # an office that outranks birth keeps its own
    # Ruling is read from the title (title_tier = the soul's DERIVED top tier,
    # lieges.top_tiers_of), never from the stamped Ruler/King/Duke/Count roles:
    # a deposed duke keeps those stamps for life. The female styles, Consort
    # and Heir hold no title and still count by role.
    held = _roles_without_title_words(roles)
    if any(w == r.strip().lower() for r in held for w in _RULER_ROLES):
        return "ruler"
    if title_tier and str(title_tier).lower() in _RULER_ROLES:
        return "ruler"
    return base


_ROYAL_WORDS = ("king", "queen", "emperor", "empress", "prince", "princess")


def is_royal(roles=None, title_tiers=None) -> bool:
    """True when any role or title tier indicates royalty.

    In 1066 crowns were reserved strictly for sovereigns; coronets for dukes
    and earls are a 14th-century invention. A duke or count is NOT royal.
    """
    if roles:
        # king/emperor stamped on a soul are not read: the title answers
        # (title_tiers below carries the derived tier).
        for r in _roles_without_title_words(roles):
            if str(r).strip().lower() in _ROYAL_WORDS:
                return True
    if title_tiers:
        if isinstance(title_tiers, str):
            if title_tiers.strip().lower() in _ROYAL_WORDS:
                return True
        else:
            for t in title_tiers:
                if str(t).strip().lower() in _ROYAL_WORDS:
                    return True
    return False


def ensure_column(conn):
    if conn is not None and conn.__dict__.get("_sov_ddl_outfit_store"):
        return
    try:
        conn.execute("ALTER TABLE GameState ADD outfits STRING DEFAULT ''")
        print("Added GameState.outfits column.")
    except Exception:
        pass
    if conn is not None:
        conn.__dict__["_sov_ddl_outfit_store"] = True


def _load(conn):
    res = conn.execute("MATCH (g:GameState) RETURN g.outfits")
    if res.has_next():
        raw = res.get_next()[0]
        try:
            return json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _save(conn, outfits):
    conn.execute("MATCH (g:GameState) SET g.outfits = $o",
                 {"o": json.dumps(outfits)})


HOOD_SHAPES = frozenset({"hood", "hooded_cloak"})
_STAIN_KINDS = frozenset({"blood", "intimacy"})


def is_hood_garment(inst):
    """True when a worn garment instance is a hood, hooded cloak, or cowl."""
    gid = inst.get("g") if isinstance(inst, dict) else None
    if not gid:
        return False
    from db import outfit_catalogue as OC
    g = OC.CATALOGUE.get(gid) or {}
    shape, noun = str(g.get("shape") or "").lower(), str(g.get("noun") or "").lower()
    return (shape in HOOD_SHAPES or "cowl" in shape
            or "cowl" in str(gid).lower() or "cowl" in noun)


def _inst_hood_up(inst, override=None):
    """Effective hood_up state for one worn hood garment, respecting params.wear='down'."""
    val = override if override is not None else (
        inst.get("hood_up") if isinstance(inst, dict) else None)
    if val is not None:
        return bool(val)
    params = (inst.get("params") or {}) if isinstance(inst, dict) else {}
    return str(params.get("wear") or "").lower() != "down"


def hood_state(worn, blob_hoods=None):
    """(has_hood, hood_up) for a worn dict (pure Python unless `blob_hoods`
    supplies authoritative ItemNode.blob overrides)."""
    has_hood = hood_up = False
    for slot, inst in (worn or {}).items():
        if inst and is_hood_garment(inst):
            has_hood = True
            ov = blob_hoods[slot] if (blob_hoods and slot in blob_hoods) else None
            if _inst_hood_up(inst, ov):
                hood_up = True
    return has_hood, hood_up


def _worn_stained_slots(worn, blob_stains=None):
    """{slot: kind} for currently worn stained garments."""
    out = {}
    for slot, inst in (worn or {}).items():
        if not isinstance(inst, dict):
            continue
        st = blob_stains[slot] if (blob_stains is not None and slot in blob_stains) else inst.get("stain")
        if isinstance(st, dict) and st.get("kind") in _STAIN_KINDS:
            out[slot] = st["kind"]
    return out


def _worn_blob_meta(conn, cid, worn):
    """Single-query read of worn ItemNodes: (foreign_slots, blob_stains, blob_hoods)."""
    ids = {inst["item_id"]: slot for slot, inst in (worn or {}).items()
           if inst and inst.get("item_id")}
    if not ids or not has_column(conn, "ItemNode", "blob"):
        return set(), {}, {}
    foreign, stains, hoods = set(), {}, {}
    for iid, raw, owner in _rows(
            conn, "MATCH (i:ItemNode) WHERE i.id IN $ids "
                  "OPTIONAL MATCH (o:Character)-[:OWNS_ITEM]->(i) "
                  "RETURN i.id, i.blob, o.id", {"ids": list(ids)}):
        slot = ids[iid]
        try:
            b = json.loads(raw) if raw else {}
        except (TypeError, ValueError):
            b = {}
        b = b if isinstance(b, dict) else {}
        taken = b.get("taken_from")
        if (owner and owner != cid) or (taken and taken != cid):
            foreign.add(slot)
        stains[slot] = b.get("stain") if isinstance(b.get("stain"), dict) else None
        if b.get("hood_up") is not None:
            hoods[slot] = bool(b["hood_up"])
    return foreign, stains, hoods


def foreign_worn(conn, cid, worn):
    """The slots of `worn` whose garment is not this soul's OWN: owned by
    someone else, or taken from someone (the blob's `taken_from`, stamped by
    a theft from a chest — clothes-values phase 3). A worn instance with no
    ItemNode yet (an unminted wardrobe) is the wearer's own."""
    return _worn_blob_meta(conn, cid, worn)[0]


def get_outfit(conn, cid):
    """{station, descriptor, description, worn, has_hood, hood_up,
    stained_slots} — what a stranger reads off this soul's back. From
    Character.outfit (the values, via wear()) when the soul has been dressed;
    else the legacy GameState.outfits record; else None.

    DISGUISE (clothes-values phase 3): a soul wearing anything that is not
    their own (another's garment, or one taken from another) claims the
    station of the cloth worn (outfit_values.claimed_station), not their
    recorded one — a commoner in stolen finery reads as the finery. Their
    own clothes keep the recorded station (phase 2)."""
    try:
        rec = load_outfit(conn, cid)
        if rec and isinstance(rec.get("worn"), dict):
            row = conn.execute("MATCH (c:Character {id: $id}) "
                               "RETURN coalesce(c.clothing, '')", {"id": cid})
            clothing = row.get_next()[0] if row.has_next() else ""
            station = rec.get("station")
            foreign, blob_stains, blob_hoods = set(), None, None
            try:
                if rec["worn"]:
                    foreign, blob_stains, blob_hoods = _worn_blob_meta(
                        conn, cid, rec["worn"])
                    if foreign:
                        from db import outfit_values as OV
                        station = _record_station(OV.claimed_station(
                            rec["worn"], default=station or "commoner"))
            except Exception as exc:
                print(f"[outfit] disguise read skipped for {cid}: {exc}")
            has_hood, hood_up = hood_state(rec["worn"], blob_hoods=blob_hoods)
            stained = _worn_stained_slots(rec["worn"], blob_stains=blob_stains)
            return {"station": station,
                    "descriptor": rec.get("descriptor"),
                    "description": clothing,
                    "worn": rec.get("worn"),
                    "has_hood": has_hood,
                    "hood_up": hood_up,
                    "stained_slots": stained}
    except Exception:
        pass
    try:
        if not has_column(conn, "GameState", "outfits"):
            return None
        leg = _load(conn).get(cid)
        if isinstance(leg, dict):
            return {**leg, "has_hood": False, "hood_up": False,
                    "stained_slots": {}}
        return leg
    except Exception:
        return None


def set_outfit(conn, cid, station, descriptor, description):
    ensure_column(conn)
    outfits = _load(conn)
    outfits[cid] = {"station": station, "descriptor": descriptor,
                    "description": description}
    _save(conn, outfits)
    return outfits[cid]


def clear_outfit(conn, cid):
    outfits = _load(conn)
    if cid in outfits:
        del outfits[cid]
        _save(conn, outfits)


# ===========================================================================
# Clothes as values — storage (clothes-values epic, phase 1)
# ===========================================================================

OUTFIT_VERSION = 1
CARRIED = "carried"            # a garment kept on the person, not in a chest
WORN = "worn"                  # a garment on the wearer's back

# THE GARMENT MARK. Every garment ItemNode's blob is serialised with "kind"
# FIRST (wardrobe.garment_blob), so one STARTS WITH tells a garment from
# every other item without parsing JSON inside Cypher. GARMENTS STAY OUT OF
# THE OTHER ITEM SYSTEMS (review decision 1): the satchel, the starter-kit
# test, the trade counter and the dossier's possessions all filter through
# not_garment()/is_garment() — never a string pasted into a query.
GARMENT_KIND = "garment"
GARMENT_PREFIX = '{"kind": "garment"'


def not_garment(alias="i"):
    """A Cypher WHERE fragment that keeps every ItemNode that is NOT a
    garment. The ItemNode.blob column must exist (schema.POST_BIRTH_MIGRATIONS)."""
    return f"NOT coalesce({alias}.blob, '') STARTS WITH '{GARMENT_PREFIX}'"


def is_garment(blob):
    """True for a garment item's blob (raw JSON string or parsed dict)."""
    if not blob:
        return False
    if isinstance(blob, dict):
        return blob.get("kind") == GARMENT_KIND
    if isinstance(blob, str):
        if blob.startswith(GARMENT_PREFIX):
            return True
        try:
            parsed = json.loads(blob)
        except (TypeError, ValueError):
            return False
        return isinstance(parsed, dict) and parsed.get("kind") == GARMENT_KIND
    return False


def has_column(conn, table, col):
    """Does `table` carry `col`? A catalog read that cannot fail — a query
    naming a missing column would, and inside a caller's transaction Kuzu
    rolls the whole transaction back on that failure. Positive hits are cached
    on `conn.__dict__['_sov_outfit_cols']` (keyed by `(table, col)` and the
    current DDL generation so DROP still invalidates; False is never cached)."""
    d = getattr(conn, "__dict__", None)
    ksc = sys.modules.get("kuzu_stmt_cache")
    gen = ksc._gen[0] if (ksc is not None and getattr(ksc, "_installed", [False])[0]) else None
    key = (table, col)
    if isinstance(d, dict) and gen is not None:
        entry = d.get("_sov_outfit_cols")
        if entry is not None and entry[0] == gen and key in entry[1]:
            return True
    try:
        res = conn.execute(f"CALL table_info('{table}') RETURN *")
        cols = set()
        while res.has_next():
            cols.add(res.get_next()[1])
        if isinstance(d, dict) and gen is not None and cols:
            entry = d.get("_sov_outfit_cols")
            if entry is None or entry[0] != gen:
                entry = (gen, set())
                d["_sov_outfit_cols"] = entry
            for cname in cols:
                entry[1].add((table, cname))
        return col in cols
    except Exception:
        return False


def has_table(conn, name):
    try:
        import kuzu_stmt_cache as _ksc
        if getattr(_ksc, "_installed", [False])[0]:
            gen = _ksc._gen[0]
            holder = getattr(conn, "real", conn).__dict__
            hit = holder.get("_sov_tables_set")
            if hit is not None and hit[0] == gen:
                return name in hit[1]
            res = conn.execute("CALL show_tables() RETURN *")
            tbls = set()
            while res.has_next():
                tbls.add(res.get_next()[1])
            holder["_sov_tables_set"] = (gen, tbls)
            return name in tbls
    except Exception:
        pass
    try:
        res = conn.execute("CALL show_tables() RETURN *")
        while res.has_next():
            if res.get_next()[1] == name:
                return True
    except Exception:
        pass
    return False


def outfit_ready(conn):
    return has_column(conn, "Character", "outfit")


def load_outfit(conn, cid):
    """The parsed Character.outfit record, or None (undressed / no column).
    Surfaces lightweight derived `has_hood`, `hood_up`, and `stained_slots`
    ({slot: kind}) with zero extra DB queries."""
    if not outfit_ready(conn):
        return None
    res = conn.execute("MATCH (c:Character {id: $id}) "
                       "RETURN coalesce(c.outfit, '')", {"id": cid})
    raw = res.get_next()[0] if res.has_next() else ""
    if not raw:
        return None
    try:
        rec = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(rec, dict):
        return None
    worn = rec.get("worn") if isinstance(rec.get("worn"), dict) else {}
    has_hood, hood_up = hood_state(worn)
    rec["has_hood"] = has_hood
    rec["hood_up"] = hood_up
    rec["stained_slots"] = _worn_stained_slots(worn)
    return rec


def _record_station(station):
    """The station stored on the record: STATIONS above has no royal tier (a
    crown's cloth claims 'noble' to a stranger)."""
    return "noble" if station == "royal" else (station or "commoner")


_UNSET = object()

# Per-world bare index (W4.3, B1): maintained by wear() / dress_many() and lazily
# seeded on first read after boot, world switch, or clear_bare_index() with
# every soul wearing nothing (player and no-`last` souls included, matching
# wear() and dressing.bare_clauses). Keeps departure/arrival checks O(1).
_BARE_SEQ = itertools.count(1)
_BARE_KEY = [None]
_BARE = set()


def _bare_world_key(conn):
    """Per-database identity token (never collides across world switches)."""
    target = getattr(conn, "database", None)
    d = getattr(target, "__dict__", None)
    if d is None:
        d = getattr(conn, "__dict__", None)
    if d is not None:
        tok = d.get("_sov_bare_key")
        if tok is None:
            tok = next(_BARE_SEQ)
            d["_sov_bare_key"] = tok
        return tok
    return id(target if target is not None else conn)


def _scan_bare_cids(conn):
    """ONE query: every soul wearing nothing (the player and souls with no
    kept `last` included), matching wear()'s `not worn` test and
    dressing.bare_clauses's naked text check."""
    from db import outfit_values as OV
    naked = [OV.NAKED_TEXT, OV.LEGACY_NAKED_TEXT,
             OV.NAKED_TEXT.rstrip("."), OV.LEGACY_NAKED_TEXT.rstrip(".")]
    try:
        if outfit_ready(conn):
            rows = _rows(
                conn,
                "MATCH (c:Character) "
                "WHERE coalesce(c.outfit, '') CONTAINS '\"worn\": {}' "
                "OR c.clothing IN $naked RETURN c.id",
                {"naked": naked})
        else:
            rows = _rows(
                conn,
                "MATCH (c:Character) WHERE c.clothing IN $naked RETURN c.id",
                {"naked": naked})
        return [r[0] for r in rows]
    except Exception as exc:
        print(f"[outfit] bare scan skipped: {exc}")
        return []


def bare_index(conn):
    """The current world's set of bare cids (lazy one-query seed)."""
    if conn is None:
        return _BARE
    key = _bare_world_key(conn)
    if _BARE_KEY[0] != key:
        _BARE.clear()
        _BARE.update(_scan_bare_cids(conn))
        _BARE_KEY[0] = key
    return _BARE


def clear_bare_index():
    """Drop the bare index; the next read re-seeds from the database."""
    _BARE_KEY[0] = None
    _BARE.clear()


def wear(conn, cid, worn, station=None, descriptor=None, tag=None, band=None,
         last=_UNSET, minted=None, _prev=None, off_kept=None, auto_coat=_UNSET):
    """THE ONE WRITER of what a soul wears: Character.outfit (the values)
    AND the derived Character.clothing, in one SET — text == canvas.

    `station` is the station the clothes claim (a soul's own roll passes its
    own; otherwise it is read off the garments). `last` is kept unless given
    (phase 2's Dress again). When the wardrobe is minted the garment items
    follow the body: newly worn ones are marked worn (minted if they never
    existed), the ones taken off go back to their chest.

    No DDL. Returns the record, or None when the world has no outfit column
    (a never-migrated world; the boot's ensure_migrations adds it).

    `_prev` is for the bulk doctor pass only: the record it already knows
    (empty for an undressed soul), so a whole realm is not re-read per soul.

    `off_kept` (phase 2, db/dressing): where the garments taken off go — a
    room id or CARRIED (undress: on the wearer's person). None = their
    chest, as before."""
    if _prev is not None:
        prev = _prev
    else:
        if not outfit_ready(conn):
            print(f"[outfit] wear skipped for {cid}: no Character.outfit column")
            return None
        prev = load_outfit(conn, cid) or {}
    rec, clothing = _wear_record(worn, prev, station, descriptor, tag, band,
                                 last, minted, auto_coat=auto_coat)
    worn = rec["worn"]
    conn.execute("MATCH (c:Character {id: $id}) SET c.outfit = $o, c.clothing = $c",
                 {"id": cid, "o": json.dumps(rec), "c": clothing})
    if _BARE_KEY[0] == _bare_world_key(conn):
        if not worn:
            _BARE.add(cid)
        else:
            _BARE.discard(cid)
    try:
        from db import body_bake
        body_bake.invalidate(cid)
    except Exception:
        pass
    if prev.get("minted") and rec["minted"]:
        try:
            from db import wardrobe
            wardrobe.sync_worn(conn, cid, prev.get("worn") or {}, worn,
                               off_kept=off_kept)
        except Exception as exc:
            print(f"[outfit] worn-item sync skipped for {cid}: {exc}")
    return rec


def _wear_record(worn, prev, station=None, descriptor=None, tag=None, band=None,
                 last=_UNSET, minted=None, auto_coat=_UNSET):
    """wear()'s record and derived clothing text, apart from the write —
    so the batch dress (dress_many) writes exactly what wear() would."""
    from db import outfit_values as OV
    worn = {slot: dict(inst) for slot, inst in (worn or {}).items() if inst}
    if station is None:
        station = OV.claimed_station(worn, default=prev.get("station") or "commoner")
    rec = {
        "v": OUTFIT_VERSION,
        "worn": worn,
        "last": prev.get("last") if last is _UNSET else last,
        "minted": bool(prev.get("minted")) if minted is None else bool(minted),
        "station": _record_station(station),
        "descriptor": descriptor or OV.descriptor_of(worn),
        "tag": tag or OV._tag_of(worn) or prev.get("tag"),
        "band": band or prev.get("band"),
    }
    ac = prev.get("auto_coat") if auto_coat is _UNSET else auto_coat
    if ac:
        rec["auto_coat"] = ac
    return rec, OV.describe_outfit(worn)


# ---------------------------------------------------------------------------
# The soul, read from the graph, for the roller
# ---------------------------------------------------------------------------

def _today(conn):
    try:
        res = conn.execute("MATCH (g:GameState) RETURN g.current_date")
        return res.get_next()[0] if res.has_next() else None
    except Exception:
        return None


def _age_on(dob, today):
    if not dob or not today:
        return None
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _rows(conn, q, p=None):
    res = conn.execute(q, p or {})
    out = []
    while res.has_next():
        out.append(res.get_next())
    return out


def _fort_of_anchors(conn, anchors):
    """Map {cid: enclosing Fortification id} via CONTAINS (max 4 hops, no *0..)."""
    if not anchors:
        return {}
    from db import word as _word
    tree = _word.loc_tree(conn)
    if tree is not None:
        parents, _, types = tree
        out = {}
        for cid, cur in anchors.items():
            for _ in range(4):
                if types.get(cur) in ("Fortification", "Fort"):
                    out[cid] = cur
                    break
                ps = parents.get(cur)
                if not ps:
                    break
                cur = ps[0]
        return out
    from db import household_roles as _hr
    return {cid: f for cid in anchors if (f := _hr.fort_of(conn, cid))}


def livery_contexts_of(conn, cids):
    """Deterministic, read-only house/employer arms lookup (no correlated EXISTS):
    {cid: {"arms": spec, "kind": "house" | "livery", "house": house_name}}."""
    ids = sorted({c for c in (cids or ()) if c})
    if conn is None or not ids or (not has_table(conn, "House") and not has_column(conn, "TitleNode", "arms")):
        return {}
    try:
        from db import castle_style as cs, heraldry_store as hs
        out = {cid: {"arms": g["arms"], "kind": "house", "house": str(g.get("house") or "")}
               for cid, g in hs.arms_of_characters(conn, ids).items() if isinstance(g, dict) and g.get("arms")}
        rem = [c for c in ids if c not in out]
        if not rem:
            return out
        sel = ("c.id, c.roles, "
               + ("coalesce(c.serves_cid, '')" if has_column(conn, "Character", "serves_cid") else "''") + ", "
               + ("coalesce(c.council_of, '')" if has_column(conn, "Character", "council_of") else "''") + ", "
               + ("coalesce(c.home_id, '')" if has_column(conn, "Character", "home_id") else "''"))
        rem_rows = _rows(conn, f"MATCH (c:Character) WHERE c.id IN $ids RETURN {sel} ORDER BY c.id", {"ids": rem})
        emp_ids = sorted({e for _c, _r, sv, co, _h in rem_rows for e in (sv, co) if e})
        emp_ctx = {ec: (g["arms"], str(g.get("house") or ""))
                   for ec, g in (hs.arms_of_characters(conn, emp_ids) if emp_ids else {}).items()
                   if isinstance(g, dict) and g.get("arms")}
        miss_e = [e for e in emp_ids if e not in emp_ctx]
        if miss_e:
            top_t = {}
            for ec, tid, tier in _rows(
                    conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) WHERE c.id IN $ids "
                          "RETURN c.id, t.id, coalesce(t.tier, '') ORDER BY c.id, t.id", {"ids": miss_e}):
                rk = cs._TIER_RANK.get(tier, 0)
                if ec not in top_t or rk > top_t[ec][0]:
                    top_t[ec] = (rk, tid)
            ta = hs.title_arms(conn, [t for _rk, t in top_t.values()]) if top_t else {}
            for ec, (_rk, tid) in top_t.items():
                if tid in ta:
                    emp_ctx[ec] = (ta[tid], "")
        need_fort = {}
        for cid, roles, sv, co, home_id in rem_rows:
            hit = next((emp_ctx[e] for e in (sv, co) if e and e in emp_ctx), None)
            if hit:
                out[cid] = {"arms": hit[0], "kind": "livery", "house": hit[1]}
                continue
            rlist = list(roles or [])
            if ({"Household", "Household Knight", "Lady-in-waiting"} & set(rlist)
                    or station_of(False, rlist) in ("servant", "officer", "martial")):
                need_fort[cid] = home_id or ""
        if need_fort:
            for rel in ("SLEEPS_AT", "LOCATED_IN"):
                no_home = sorted(c for c, h in need_fort.items() if not h)
                if not no_home or (rel == "SLEEPS_AT" and not has_table(conn, "SLEEPS_AT")):
                    continue
                for cid, lid in _rows(
                        conn, f"MATCH (c:Character)-[:{rel}]->(l:LocationNode) WHERE c.id IN $ids "
                              "RETURN c.id, l.id ORDER BY c.id, l.id", {"ids": no_home}):
                    need_fort[cid] = need_fort[cid] or lid
            forts = _fort_of_anchors(conn, {c: h for c, h in need_fort.items() if h})
            fort_cache = {}
            for cid, fid in sorted(forts.items()):
                if fid not in fort_cache:
                    fort_cache[fid] = cs.fort_arms_info(conn, fid)
                spec, house = fort_cache[fid]
                if spec:
                    out[cid] = {"arms": spec, "kind": "livery", "house": house}
        return out
    except Exception as exc:
        print(f"[outfit] livery lookup skipped: {exc}")
        return {}


def livery_context_of(conn, cid):
    """Single-soul convenience wrapper over livery_contexts_of (read-only)."""
    return livery_contexts_of(conn, [cid]).get(cid) if cid else None


def apply_livery(conn, cid):
    """Re-dye any worn heraldic/livery garments for `cid` into house/employer
    tinctures, flowing strictly through wear() (text == canvas)."""
    if not outfit_ready(conn):
        return None
    rec = load_outfit(conn, cid)
    lctx = livery_context_of(conn, cid) if (rec and isinstance(rec.get("worn"), dict)) else None
    soul = soul_of(conn, cid) if (lctx and lctx.get("arms")) else None
    if not soul:
        return rec
    from db import outfit_values as OV
    primary, stations = OV.stations_of(soul)
    new_worn = OV.apply_heraldic_livery(rec["worn"], lctx["arms"], stations, cid=cid)
    if new_worn == rec["worn"]:
        return rec
    return wear(conn, cid, new_worn, station=rec.get("station") or primary,
                tag=rec.get("tag"), band=rec.get("band"), _prev=rec)


def soul_of(conn, cid, today=None):
    """The roller's soul dict for ONE soul, or None: sex, age (dob + the game
    date), roles, birth, PUBLIC faith, title tiers, royal-by-kin and the
    VISIBLE traits (trait-dress: they weight the roll)."""
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.gender, c.dob, "
                       "c.roles, coalesce(c.is_noble, false), c.visible_traits",
                 {"id": cid})
    if not rows:
        return None
    gender, dob, roles, is_noble, traits = rows[0]
    today = today or _today(conn)
    tiers = [r[0] for r in _rows(conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                                       "(t:TitleNode) RETURN t.tier ORDER BY t.tier",
                                 {"id": cid}) if r[0]]
    royal = False
    for q in ("MATCH (k:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
              "(k)-[:MARRIED_TO]-(c:Character {id: $id}) WHERE t.tier = 'King' "
              "RETURN k.id ORDER BY k.id LIMIT 1",
              "MATCH (k:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
              "(k)-[:IS_PARENT_OF]->(c:Character {id: $id}) WHERE t.tier = 'King' "
              "RETURN k.id ORDER BY k.id LIMIT 1"):
        if _rows(conn, q, {"id": cid}):
            royal = True
            break
    from db import physique
    soul = {"id": cid, "gender": gender, "dob": dob, "today": today,
            "age": _age_on(dob, today), "roles": list(roles or []),
            "is_noble": bool(is_noble), "title_tiers": tiers, "royal": royal,
            "religion_id": physique.public_faith_of(conn, cid),
            "visible_traits": list(traits or [])}
    lctx = livery_context_of(conn, cid)
    if lctx and lctx.get("arms"):
        soul["arms"] = lctx["arms"]
    return soul


def _undressed_souls(conn):
    """Every LIVING soul with no outfit values, as roller soul dicts — bulk
    reads (faith, titles and the king's kin in one pass each)."""
    if not outfit_ready(conn):
        return []
    dead_clause = ("AND coalesce(c.is_dead, false) = false "
                   if has_column(conn, "Character", "is_dead") else "")
    rows = _rows(conn, "MATCH (c:Character) WHERE coalesce(c.outfit, '') = '' "
                       f"{dead_clause}RETURN c.id, c.gender, c.dob, c.roles, "
                       "coalesce(c.is_noble, false), c.visible_traits ORDER BY c.id")
    if not rows:
        return []
    today = _today(conn)
    from db import physique
    faiths = physique._public_faiths(conn)
    tiers = {}
    for cid, tier in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                 "RETURN c.id, t.tier"):
        if tier:
            tiers.setdefault(cid, []).append(tier)
    kings = [cid for cid, ts in tiers.items() if "King" in ts]
    royal = set()
    if kings:
        for q in ("MATCH (k:Character)-[:MARRIED_TO]-(s:Character) "
                  "WHERE k.id IN $ids RETURN DISTINCT s.id",
                  "MATCH (k:Character)-[:IS_PARENT_OF]->(s:Character) "
                  "WHERE k.id IN $ids RETURN DISTINCT s.id"):
            try:
                royal.update(r[0] for r in _rows(conn, q, {"ids": kings}))
            except Exception:
                pass
    livery_map = livery_contexts_of(conn, [r[0] for r in rows])
    out = []
    for cid, gender, dob, roles, is_noble, traits in rows:
        soul = {"id": cid, "gender": gender, "dob": dob, "today": today,
                "age": _age_on(dob, today), "roles": list(roles or []),
                "is_noble": bool(is_noble),
                "title_tiers": sorted(tiers.get(cid, [])),
                "royal": cid in royal, "religion_id": faiths.get(cid),
                "visible_traits": list(traits or [])}
        if cid in livery_map:
            soul["arms"] = livery_map[cid]["arms"]
        out.append(soul)
    return out


def dress(conn, cid, soul=None, today=None, faith=None, _prev=None):
    """Roll this soul's worn values from who they are NOW and wear them.
    Deterministic (the soul's own stream). `faith` overrides the graph's
    public faith — a mint that knows the faith before its edge is written
    (physique.SECULAR for none). Returns the record or None."""
    from db import outfit_values as OV
    soul = soul or soul_of(conn, cid, today=today)
    if not soul:
        return None
    if faith is not None:
        soul = dict(soul, religion_id=faith)
    worn = OV.roll_worn(soul)
    primary, _ = OV.stations_of(soul)
    band = OV.age_band(soul.get("age"))
    return wear(conn, cid, worn, station=primary, tag=band, band=band, last=None,
                _prev=_prev)


def ensure_dressed(conn, cid, today=None, faith=None):
    """Dress a soul that has no outfit values yet (a runtime mint, once its
    faith is set). A no-op for a dressed soul. Safe inside a caller's
    transaction: guarded reads and one SET, no DDL. Returns True if it wrote."""
    try:
        if not outfit_ready(conn):
            return False
        if load_outfit(conn, cid):
            return False
        return dress(conn, cid, today=today, faith=faith) is not None
    except Exception as exc:
        print(f"[outfit] dress skipped for {cid}: {exc}")
        return False


def dress_many(conn, cids, today=None):
    """ensure_dressed for many souls at once (a household's fresh mints):
    each soul that has no outfit values is rolled from soul_of's own facts —
    asked in bulk, a handful of queries for the lot — and worn through the
    same record wear() builds, written in one UNWIND. A dressed soul is left
    alone, exactly as ensure_dressed leaves it (so no previous record, and no
    wardrobe to sync). Any failure falls back to ensure_dressed one soul at a
    time. Returns how many it dressed."""
    from db import outfit_values as OV
    ids = list(dict.fromkeys(c for c in cids if c))
    if not ids:
        return 0
    try:
        if not outfit_ready(conn):
            return 0
        facts = {}
        for cid, gender, dob, roles, is_noble, traits, raw in _rows(
                conn, "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.gender, "
                      "c.dob, c.roles, coalesce(c.is_noble, false), c.visible_traits, "
                      "coalesce(c.outfit, '')", {"ids": ids}):
            facts.setdefault(cid, (gender, dob, roles, is_noble, traits, raw))
        todo = []
        for cid in ids:
            if cid not in facts:
                continue          # soul_of would find no one: nothing written
            raw = facts[cid][5]
            prev = None
            if raw:
                try:
                    prev = json.loads(raw)
                except (TypeError, ValueError):
                    prev = None
                if not isinstance(prev, dict):
                    prev = None
            if prev:
                continue          # load_outfit found a record: already dressed
            todo.append(cid)
        if not todo:
            return 0
        today = today or _today(conn)
        tiers = {}
        for cid, tier in _rows(conn, "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
                                     "WHERE c.id IN $ids RETURN c.id, t.tier ORDER BY t.tier",
                               {"ids": todo}):
            if tier:
                tiers.setdefault(cid, []).append(tier)
        royal = set()
        for q in ("MATCH (k:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
                  "(k)-[:MARRIED_TO]-(c:Character) WHERE t.tier = 'King' "
                  "AND c.id IN $ids RETURN DISTINCT c.id",
                  "MATCH (k:Character)-[:HOLDS_TITLE]->(t:TitleNode), "
                  "(k)-[:IS_PARENT_OF]->(c:Character) WHERE t.tier = 'King' "
                  "AND c.id IN $ids RETURN DISTINCT c.id"):
            royal.update(r[0] for r in _rows(conn, q, {"ids": todo}))
        faiths = {}
        for cid, rid in _rows(conn, "MATCH (c:Character)-[:FOLLOWS_RELIGION]->"
                                    "(r:ReligionNode) WHERE c.id IN $ids "
                                    "RETURN c.id, r.id ORDER BY r.id", {"ids": todo}):
            faiths.setdefault(cid, rid)
        livery_map = livery_contexts_of(conn, todo)
        writes = []
        for cid in todo:
            gender, dob, roles, is_noble, traits, _raw = facts[cid]
            soul = {"id": cid, "gender": gender, "dob": dob, "today": today,
                    "age": _age_on(dob, today), "roles": list(roles or []),
                    "is_noble": bool(is_noble), "title_tiers": tiers.get(cid, []),
                    "royal": cid in royal, "religion_id": faiths.get(cid),
                    "visible_traits": list(traits or [])}
            if cid in livery_map:
                soul["arms"] = livery_map[cid]["arms"]
            worn = OV.roll_worn(soul)
            primary, _ = OV.stations_of(soul)
            band = OV.age_band(soul.get("age"))
            rec, clothing = _wear_record(worn, {}, primary, None, band, band, None)
            writes.append({"id": cid, "o": json.dumps(rec), "c": clothing})
        for i in range(0, len(writes), 500):
            conn.execute("UNWIND $rows AS r MATCH (c:Character {id: r.id}) "
                         "SET c.outfit = r.o, c.clothing = r.c",
                         {"rows": writes[i:i + 500]})
        _BARE.difference_update(r["id"] for r in writes)
        try:
            from db import body_bake
            body_bake.invalidate_many([r["id"] for r in writes])
        except Exception:
            pass
        return len(writes)
    except Exception as exc:
        print(f"[outfit] batch dress fell back to one at a time: {exc}")
        return sum(1 for c in ids if ensure_dressed(conn, c, today=today))


def dress_all_undressed(conn):
    """The doctors' pass: every living soul lacking outfit values is rolled
    and worn. Per-row auto-commit writes (no manual transaction — the
    physique.ensure_facial_hair pattern), no DDL, idempotent. Returns how
    many souls it dressed."""
    done = 0
    for soul in _undressed_souls(conn):
        try:
            if dress(conn, soul["id"], soul=soul, _prev={}) is not None:
                done += 1
        except Exception as exc:
            print(f"[outfit] dress skipped for {soul.get('id')}: {exc}")
    return done


def redress_for_age(conn, cid, today=None):
    """A soul who has crossed an age band (infant -> child -> youth -> adult)
    is re-rolled through wear(). A minted wardrobe is outgrown: the soul's own
    minted garments are let go (deleted — cut down, handed on) and the new
    band's wardrobe mints lazily like any other. Garments they came by from
    others stay theirs. No-op when the band has not changed. Returns True if
    it wrote."""
    from db import outfit_values as OV
    try:
        if not outfit_ready(conn):
            return False
        soul = soul_of(conn, cid, today=today)
        if not soul:
            return False
        band = OV.age_band(soul.get("age"))
        prev = load_outfit(conn, cid) or {}
        if prev.get("band") == band and prev.get("worn"):
            return False
        if prev.get("minted") and has_column(conn, "ItemNode", "blob"):
            conn.execute(
                "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
                f"WHERE i.id STARTS WITH $p AND NOT ({not_garment('i')}) "
                "DETACH DELETE i", {"id": cid, "p": f"gar_{cid}_"})
        worn = OV.roll_worn(soul)
        primary, _ = OV.stations_of(soul)
        return wear(conn, cid, worn, station=primary, tag=band, band=band,
                    last=None, minted=False) is not None
    except Exception as exc:
        print(f"[outfit] age re-dress skipped for {cid}: {exc}")
        return False


# ---------------------------------------------------------------------------
# Where a soul's wardrobe is kept (review decision 3)
# ---------------------------------------------------------------------------

def _structure_of(conn, loc_id):
    """The Structure a location is, or is inside (one CONTAINS hop), or the
    keep of a fortification. None when there is no roof to find."""
    rows = _rows(conn, "MATCH (n:LocationNode {id: $id}) RETURN n.type", {"id": loc_id})
    if not rows:
        return None
    kind = rows[0][0]
    if kind == "Structure":
        return loc_id
    if kind == "Room":
        up = _rows(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) "
                         "WHERE s.type = 'Structure' RETURN s.id ORDER BY s.id LIMIT 1",
                   {"id": loc_id})
        return up[0][0] if up else None
    if kind == "Fortification":
        subs = _rows(conn, "MATCH (f:LocationNode {id: $id})-[:CONTAINS]->(s:LocationNode) "
                           "WHERE s.type = 'Structure' RETURN s.id, s.name ORDER BY s.id",
                     {"id": loc_id})
        keeps = [r[0] for r in subs if "Keep" in (r[1] or "")]
        return (keeps or [r[0] for r in subs] or [None])[0]
    return None


def _bed_of(conn, cid):
    rows = _rows(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                       "RETURN r.id ORDER BY r.id LIMIT 1", {"id": cid})
    return rows[0][0] if rows else None


def wardrobe_home(conn, cid):
    """The room a soul's chest stands in — their SLEEPS_AT room.

      dead                      -> None (never mint)
      a noble guest abroad      -> the true bed stashed by the visit
                                   (noble_travel keeps it while he lies in a
                                   guest chamber)
      a bed                     -> that room
      no bed, under a roof      -> the existing sleep assignment is run for
                                   that structure, then asked again
      a home but still no bed   -> that home's location id (home_id, else
                                   LOCATED_IN): a keep never generated has
                                   no rooms to put a chest in yet
      nowhere                   -> CARRIED: the homeless keep what they own
                                   on their person (1-2 pieces)

    No DDL (the SLEEPS_AT table is only read when it exists)."""
    rows = _rows(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid})
    if not rows:
        return None
    if has_column(conn, "Character", "is_dead"):
        dead = _rows(conn, "MATCH (c:Character {id: $id}) "
                           "RETURN coalesce(c.is_dead, false)", {"id": cid})
        if dead and dead[0][0]:
            return None
    sleeps = has_table(conn, "SLEEPS_AT")
    if has_column(conn, "GameState", "noble_visits"):
        raw = _rows(conn, "MATCH (g:GameState) RETURN g.noble_visits")
        try:
            visits = json.loads(raw[0][0]) if raw and raw[0][0] else []
        except (TypeError, ValueError):
            visits = []
        for v in visits if isinstance(visits, list) else []:
            home = ((v or {}).get("beds") or {}).get(cid)
            if home:
                return home
    if sleeps:
        bed = _bed_of(conn, cid)
        if bed:
            return bed
    home_id = ""
    if has_column(conn, "Character", "home_id"):
        r = _rows(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')",
                  {"id": cid})
        home_id = r[0][0] if r else ""
    loc = _rows(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->(l:LocationNode) "
                      "RETURN l.id ORDER BY l.id LIMIT 1", {"id": cid})
    seen = set()
    for place in ([loc[0][0]] if loc else []) + ([home_id] if home_id else []):
        structure = _structure_of(conn, place)
        if not structure or structure in seen or not sleeps:
            continue
        seen.add(structure)
        try:
            from db import sleep_assign
            sleep_assign.ensure_sleep_assignments(conn, structure)
        except Exception as exc:
            print(f"[outfit] sleep assignment skipped for {cid}: {exc}")
            continue
        bed = _bed_of(conn, cid)
        if bed:
            return bed
    # A soul with a home but no bed there yet (a distant house whose keep
    # has never been generated): the chest is at that home — the durable
    # home_id first, else where they stand. Not homeless: no clamp.
    if home_id or loc:
        return home_id or loc[0][0]
    return CARRIED
