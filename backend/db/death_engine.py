"""
The death engine (death & succession epic, M1).

The one gate through which any soul leaves the world. Doctrine:

  * The dead are MARKED, never deleted — memories, rumors, dossiers and
    KNOWS_NAME edges must keep pointing at them, and the idempotent world
    generators (check-before-create on deterministic PKs) would resurrect
    or replace a deleted node. Every live-world query either pivots on a
    presence edge we sever here, or filters coalesce(c.is_dead, false).
  * Death and succession are ONE transaction. ensure_rulers() crowns a new
    procedural ruler for any unheld title at startup, so a title must never
    be observable without a holder — the transfer commits with the mark.
  * Nobody dies mid-parley. A death whose subject stands in the player's
    conversation is queued on GameState.pending_deaths and lands when the
    scene ends (or on the next tick that finds them free).
  * No wall clock, no RNG streams — timing comes in as abs_minute, identity
    dice are keyed crc32 (the drama engine's h01 discipline).

kill() is NPC-only by contract: a Player death short-circuits out with
{"player_death": True} for the game-over layer (M5) without mutating state.
"""
import json
import threading
import zlib
from datetime import date as _date_cls, timedelta

# ---------------------------------------------------------------------------
# Liveness predicate — the one spelling, exported for every new query.
# ---------------------------------------------------------------------------

ALIVE = "coalesce({a}.is_dead, false) = false"


def alive(alias="c"):
    return ALIVE.format(a=alias)


_DEATH_LOCK = threading.Lock()
# NPC leaders whose party turned back on the road bearing them home — set
# inside the kill transaction (_scrub_journeys), read once post-commit so
# the word of the death can carry it (death_narrative._send_death_word).
_TURNED_BACK = set()

TIER_ORDER = {"Emperor": 4, "King": 3, "Duke": 2, "Count": 1}
TIER_STYLE = {
    "Emperor": ("Emperor", "Empress"),
    "King": ("King", "Queen"),
    "Duke": ("Duke", "Duchess"),
    "Count": ("Count", "Countess"),
}
_STYLE_WORDS = ("Emperor", "Empress", "King", "Queen", "Duke", "Duchess",
                "Count", "Countess", "Lord", "Lady")

SUCCESSION_CAP = 8      # HEIR_TO ranks written per title
LINE_MAX_DEPTH = 5      # generations of representation walked

# ---------------------------------------------------------------------------
# Schema (lazy, idempotent — the drama_engine._EVENT_ALTERS pattern)
# ---------------------------------------------------------------------------

_ALTERS = [
    "ALTER TABLE Character ADD is_dead BOOLEAN DEFAULT false",
    "ALTER TABLE Character ADD died_on DATE",
    "ALTER TABLE Character ADD died_minute INT64 DEFAULT 0",
    "ALTER TABLE Character ADD death_cause STRING DEFAULT ''",
    # Owned by religion_mechanics, read by _kids_of INSIDE succession —
    # a missing column there would abort the kill transaction.
    "ALTER TABLE Character ADD birth_status STRING DEFAULT 'legitimate'",
    "ALTER TABLE GameState ADD pending_deaths STRING DEFAULT ''",
    "ALTER TABLE GameState ADD game_over BOOLEAN DEFAULT false",
    "ALTER TABLE GameState ADD game_over_payload STRING DEFAULT ''",
    "ALTER TABLE GameState ADD succession STRING DEFAULT ''",
    # Owned by tick_engine / noble_travel, but kill()'s blob scrubs read them
    # INSIDE the death transaction — a missing column there would abort the
    # txn out from under us. Idempotent creation costs nothing.
    "ALTER TABLE GameState ADD journeys STRING DEFAULT ''",
    "ALTER TABLE GameState ADD noble_visits STRING DEFAULT ''",
]

_REL_CREATES = [
    # survivor -> dead. MARRIED_TO is severed at death (live systems assume a
    # living spouse); this edge keeps the history and frees the remarriage slot.
    # `wed` rides across with it: a marriage that ended still HAPPENED, and the
    # survivor's timeline says the year they wed as readily as the year they
    # were widowed (db/life_facts.py owns the day).
    "CREATE REL TABLE WIDOW_OF (FROM Character TO Character, wed DATE)",
    # The marriage-law tables kill() severs INSIDE the death transaction live
    # in schema.POST_BIRTH_MIGRATIONS (applied below), not here.
]


def ensure_schema(conn):
    try:
        from db import bodies as _bodies
        _bodies.configure(conn)
    except Exception:
        pass
    if conn.__dict__.get("_sov_ddl_death_engine"):
        return
    from db import schema as _schema
    _schema.ensure_migrations(conn)
    for stmt in _ALTERS + _REL_CREATES:
        try:
            conn.execute(stmt)
        except Exception:
            pass  # already there
    conn.__dict__["_sov_ddl_death_engine"] = True


# ---------------------------------------------------------------------------
# Small helpers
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


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def _now_abs(conn):
    row = _one(conn, "MATCH (g:GameState) RETURN g.current_date, g.current_time")
    if not row or row[0] is None:
        return 0
    return row[0].toordinal() * 1440 + int(row[1] if row[1] is not None else 480)


def _date_of_abs(abs_minute):
    return _date_cls.fromordinal(abs_minute // 1440)


def _clean_place(name):
    for prefix in ("Kingdom of ", "Duchy of ", "County of "):
        while name.startswith(prefix):
            name = name[len(prefix):]
    return name


def _style_name(name, tier, gender):
    """'Edwin of Redmoor' -> 'Count Edwin of Redmoor'. Only house-shaped
    names take a style; a peasant name is left alone. Never the Player's."""
    base = name or ""
    for w in _STYLE_WORDS:
        if base.startswith(w + " "):
            base = base[len(w) + 1:]
            break
    if " of " not in base and " de " not in base:
        return name
    style_m, style_f = TIER_STYLE.get(tier, ("Lord", "Lady"))
    style = style_m if gender == "Male" else style_f
    return f"{style} {base}".strip()


# ---------------------------------------------------------------------------
# The line of succession — pure DB, IS_PARENT_OF only (the reliable edge).
# ---------------------------------------------------------------------------

def _is_vowed(roles):
    """Vowed monks/nuns/order members are barred from secular succession (OI-4680)."""
    from db.monastery_life import _VOW_ROLES
    return any(str(r).lower() in _VOW_ROLES for r in (roles or ()))


def _kids_of(conn, cid):
    kids = [
        {"cid": r[0], "dob": r[1], "gender": r[2] or "", "dead": bool(r[3]),
         "player": bool(r[4]), "birth_status": r[5] or "legitimate",
         "roles": list(r[6] or [])}
        for r in _rows(
            conn,
            "MATCH (p:Character {id: $id})-[:IS_PARENT_OF]->(k:Character) "
            "RETURN DISTINCT k.id, k.dob, k.gender, coalesce(k.is_dead, false), "
            "'Player' IN k.roles, coalesce(k.birth_status, 'legitimate'), k.roles",
            {"id": cid})
    ]
    # THE SUCCESSION CLAUSE (matters epic P6b): a legitimised child the lord
    # ruled should stand BEHIND every trueborn sibling carries clause
    # 'beaufort' (GameState.matters_state["clauses"]), which order_heirs reads.
    # Only a legitimised child can hold one, so the read is made only when a
    # kid is. matters_state is ensured by ensure_schema (schema migrations), so
    # this plain read is safe inside the death transaction.
    if any(k["birth_status"] == "legitimized" for k in kids):
        rows = _rows(conn, "MATCH (g:GameState) RETURN g.matters_state")
        raw = rows[0][0] if rows and rows[0][0] else ""
        if "beaufort" in raw:
            try:
                clauses = (json.loads(raw) or {}).get("clauses") or {}
            except ValueError:
                clauses = {}
            for k in kids:
                if clauses.get(k["cid"]) == "beaufort":
                    k["clause"] = "beaufort"
    return kids


def _parents_of(conn, cid):
    return [r[0] for r in _rows(
        conn,
        "MATCH (gp:Character)-[:IS_PARENT_OF]->(k:Character {id: $id}) "
        "RETURN DISTINCT gp.id", {"id": cid})]


def _living(conn, cids):
    """The living members of `cids`, sorted (deterministic)."""
    ids = sorted({c for c in cids if c})
    if not ids:
        return []
    return sorted(r[0] for r in _rows(
        conn, f"MATCH (c:Character) WHERE c.id IN $ids AND {alive('c')} "
              "RETURN c.id", {"ids": ids}))


def _county_of_place(conn, place_id):
    """The County LocationNode holding `place_id` (the place itself if it is
    one), or ''. Same walk as justice_engine.county_of, kept here so the estate
    path needs no import of the justice engine."""
    if not place_id:
        return ""
    row = _one(conn, "MATCH (l:LocationNode {id: $p}) RETURN l.type", {"p": place_id})
    if row and row[0] == "County":
        return place_id
    row = _one(conn, "MATCH (county:LocationNode)-[:CONTAINS]->"
                     "(f:LocationNode {id: $p}) WHERE county.type = 'County' "
                     "RETURN county.id ORDER BY county.id", {"p": place_id})
    return row[0] if row else ""


def _escheat_title(conn, places):
    """Bona vacantia (scarcity v2.15 D): the TitleNode of the county where the
    soul died - the title whose capital stands in (or is) that county, holder or
    not - else the first TitleNode by id. None only in a world with no title."""
    for place in places:
        county = _county_of_place(conn, place)
        if not county:
            continue
        # the county's own Count title first (tolls.county_title's rule), then
        # any title seated in the county, then any whose capital is the county
        for q in ("MATCH (t:TitleNode {tier: 'Count'})-[:CAPITAL_LOCATION]->"
                  "(cap:LocationNode {id: $c}) RETURN t.id ORDER BY t.id",
                  "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode)"
                  "<-[:CONTAINS]-(county:LocationNode {id: $c}) RETURN t.id ORDER BY t.id",
                  "MATCH (t:TitleNode)-[:CAPITAL_LOCATION]->(cap:LocationNode {id: $c}) "
                  "RETURN t.id ORDER BY t.id"):
            row = _one(conn, q, {"c": county})
            if row:
                return row[0]
    row = _one(conn, "MATCH (t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1")
    return row[0] if row else None


def _estate_plan(conn, cid, fort_id, places):
    """Who takes the coin of a soul who dies with a purse and NO heir (no title
    successor, no widow/er, no child) - scarcity v2.15 D, user rule 10-25: no
    coin is created or destroyed except by the named faucets and exits.
    Returns [(relation, (kind, id)), ...] in claim order; the first endpoint
    that exists takes the whole estate (one transfer). Read BEFORE the death
    transaction, while the kin edges still stand.
      parent -> sibling -> the house head's top title chest -> the employer
      (serves_cid, else council_of, else the lord of the keep he lived in;
      their top title's chest, else their purse) -> the county's title."""
    plan = []
    for p in _living(conn, _parents_of(conn, cid)):
        plan.append(("parent", ("char", p)))
    try:
        from db import kin
        for s in _living(conn, kin.siblings_of(conn, cid)):
            plan.append(("sibling", ("char", s)))
    except Exception as exc:
        print(f"[death] estate: siblings unread for {cid}: {exc}")
    try:
        from db import feasts, lieges
        # ruling_house_of walks the soul's line THROUGH THE DEAD (portions.house_head_of, scarcity
        # v2.15 F: a titled grandparent behind a dead parent, an uncle's house), nearest first
        head = feasts.ruling_house_of(conn, cid)
        if head and head != cid and _living(conn, [head]):
            tid = lieges.top_title(conn, head)
            if tid:
                plan.append(("house head", ("title", tid)))
    except Exception as exc:
        print(f"[death] estate: house head unread for {cid}: {exc}")
    try:
        from db import lieges
        row = _one(conn, "MATCH (c:Character {id: $id}) RETURN "
                         "coalesce(c.serves_cid, ''), coalesce(c.council_of, '')",
                   {"id": cid})
        boss = (row[0] or row[1]) if row else ""
        if not boss and fort_id:
            from db import household_roles
            boss = household_roles.lord_of_keep(conn, fort_id) or ""
        if boss and boss != cid and _living(conn, [boss]):
            tid = lieges.top_title(conn, boss)
            plan.append(("employer", ("title", tid) if tid else ("char", boss)))
    except Exception as exc:
        print(f"[death] estate: employer unread for {cid}: {exc}")
    esc = _escheat_title(conn, places)
    if esc:
        plan.append(("escheat", ("title", esc)))
    return plan


def inheritance_shares(gold, spouses, kids, successor, principal):
    """How a dead soul's own purse is divided by custom (comb f4, 10-25) - pure, pence as ints.
    One third to the surviving spouse(s), the rest shared equally among the living children
    (all of it with no spouse); every remainder of an integer split goes to the principal heir.
      - no spouse and no child: the principal heir (the title successor) takes the lot;
      - a spouse and no child: the widow's third, the rest to the title successor, else all hers;
      - children and no spouse: the children share it equally.
    `spouses`, `kids`: living cids in order; `successor`: the title successor or None;
    `principal`: the heir that gets the remainders (the successor, else the spouse, else the
    eldest child). -> [(cid, pence)] in a fixed order, one row a cid, summing to `gold`."""
    gold = int(gold)
    if gold <= 0 or not principal:
        return []
    spouses, kids = list(spouses or []), list(kids or [])
    residue = kids if kids else ([successor] if successor and successor not in spouses else [])
    if spouses and residue:
        spouse_part = gold // 3
    elif spouses:
        spouse_part = gold
    else:
        spouse_part = 0
    rest = gold - spouse_part
    if not spouses and not residue:
        return [(principal, gold)]
    paid = {}
    for group, part in ((spouses, spouse_part), (residue, rest)):
        if not group or part <= 0:
            continue
        each = part // len(group)
        for c in group:
            paid[c] = paid.get(c, 0) + each
    paid[principal] = paid.get(principal, 0) + (gold - sum(paid.values()))
    order = [c for c in list(spouses) + list(residue) + [principal]]
    seen, out = set(), []
    for c in order:
        if c not in seen and paid.get(c, 0) > 0:
            seen.add(c)
            out.append((c, paid[c]))
    return out


def estate_shares(conn, gold, plan):
    """The estate of a soul with NO heir (no title successor, widow/er or child): the FIRST tier of
    `_estate_plan` that has anyone to take it takes it, and a tier of several (both parents, all
    the siblings) shares it equally, the odd pence to the first. -> [(relation, (kind, id), pence)]"""
    from db import purse
    tiers = []
    for rel, ep in plan:
        if tiers and tiers[-1][0] == rel:
            tiers[-1][1].append(ep)
        else:
            tiers.append((rel, [ep]))
    for rel, eps in tiers:
        live = [ep for ep in eps if purse._read(conn, ep)[0]]
        if not live:
            continue
        each = int(gold) // len(live)
        return [(rel, ep, each + (int(gold) - each * len(live) if i == 0 else 0))
                for i, ep in enumerate(live)]
    return []


# Birth statuses that stand aside from succession unless the law admits the
# concubine-born. 'legitimized' is deliberately absent: a child raised up by
# the church stands.
BASEBORN_STATUSES = frozenset({"concubine_born", "bastard"})


def order_heirs(kids, law):
    """THE succession ordering — one pure implementation shared by the live
    engine and worldgen (population_engine delegates here; keeping two
    copies in sync was a standing hazard). Religion epic M9:
      - legitimacy filter: concubine-born children (and bastards — the
        wizard book, BASEBORN_STATUSES) stand aside unless the law admits
        them ('… (concubine-born inherit)'); the legitimized always stand;
      - 'enatic'  -> females by age, then males (Sisters of the Moon);
      - 'agnatic' -> males by age, then females (incl. Agnatic-Cognatic);
      - anything else (plain 'Primogeniture'): all by age — matching exactly
        how worldgen ranked the original HEIR_TO edges."""
    law_l = (law or "").lower()

    def dob_key(k):
        return (k["dob"] is None, k["dob"] or _date_cls.max, k["cid"])

    # A SET, not one value (the wizard book, E5): the forge's lover's child is
    # 'bastard', and a `!= "concubine_born"` test let it inherit under every
    # law. Both stand aside unless the law admits the concubine-born;
    # 'legitimized' (and 'legitimate') always stand.
    eligible = [k for k in kids
                if (k.get("birth_status") or "legitimate") not in BASEBORN_STATUSES
                or "concubine" in law_l]
    if "enatic" in law_l:
        first = sorted((k for k in eligible if k["gender"] == "Female"),
                       key=dob_key)
        rest = sorted((k for k in eligible if k["gender"] != "Female"),
                      key=dob_key)
        return _beaufort_last(first + rest)
    if "agnatic" in law_l:
        males = sorted((k for k in eligible if k["gender"] == "Male"),
                       key=dob_key)
        rest = sorted((k for k in eligible if k["gender"] != "Male"),
                      key=dob_key)
        return _beaufort_last(males + rest)
    return _beaufort_last(sorted(eligible, key=dob_key))


def _beaufort_last(ordered):
    """The Beaufort clause (matters epic P6b): a legitimised child the lord
    ruled should stand behind the trueborn (kid['clause'] == 'beaufort', set by
    _kids_of from matters_state) is moved BEHIND every legitimate sibling (and
    every 'full'-clause legitimised one) but still AHEAD of an unlegitimised
    baseborn child a concubine-admitting law lets in - he was raised up, they
    were not - the rest keeping their law order. Kids without the key
    (worldgen's, the probes') are untouched."""
    back = [k for k in ordered if k.get("clause") == "beaufort"]
    if not back:
        return ordered
    rest = [k for k in ordered if k.get("clause") != "beaufort"]
    ahead = [k for k in rest
             if (k.get("birth_status") or "legitimate") not in BASEBORN_STATUSES]
    after = [k for k in rest
             if (k.get("birth_status") or "legitimate") in BASEBORN_STATUSES]
    return ahead + back + after


def _law_order(kids, law):
    return order_heirs(kids, law)


def line_of_succession(conn, holder_cid, law, cap=SUCCESSION_CAP):
    """Living cids in inheritance order: descendants depth-first WITH
    representation (a dead heir's children stand in their place), then
    collaterals (siblings via shared parents, each with their own line).
    The Player is a legal heir like anyone else."""
    seen = {holder_cid}
    out = []

    def walk(cid, depth):
        if depth > LINE_MAX_DEPTH or len(out) >= cap:
            return
        for k in _law_order(_kids_of(conn, cid), law):
            if k["cid"] in seen:
                continue
            seen.add(k["cid"])
            if is_secret_lover_child(conn, k["cid"]):
                continue
            if not k["dead"] and not _is_vowed(k.get("roles")):
                out.append(k["cid"])
            if len(out) >= cap:
                return
            walk(k["cid"], depth + 1)

    walk(holder_cid, 1)
    if out:
        return out

    # Collaterals: climb the ancestor chain one rung at a time; at each rung
    # the ancestors' other lines inherit in law order — siblings first, then
    # uncles/aunts and their children, and so on. Dead ancestors are bridges;
    # a nearer line that yields anyone stops the climb.
    level_nodes = [holder_cid]
    visited_anc = set()
    for _level in range(LINE_MAX_DEPTH):
        ancestors = []
        for node in level_nodes:
            for pid in _parents_of(conn, node):
                if pid not in visited_anc:
                    visited_anc.add(pid)
                    ancestors.append(pid)
        if not ancestors:
            break
        branch = []
        for pid in ancestors:
            for k in _kids_of(conn, pid):
                if k["cid"] not in seen:
                    seen.add(k["cid"])
                    if not is_secret_lover_child(conn, k["cid"]):
                        branch.append(k)
        for k in _law_order(branch, law):
            if not k["dead"] and not _is_vowed(k.get("roles")):
                out.append(k["cid"])
            if len(out) >= cap:
                return out
            walk(k["cid"], 2)
        if out:
            return out
        level_nodes = ancestors
    return out


def refresh_heirs(conn, title_id):
    """Rewrite HEIR_TO ranks for a title from its CURRENT living holder.
    Caller owns any transaction. Returns ranks written (0 = no holder)."""
    row = _one(
        conn,
        "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
        f"WHERE {alive('h')} "
        "RETURN h.id, t.succession_law", {"tid": title_id})
    if not row:
        return 0
    holder, law = row
    line = line_of_succession(conn, holder, law)
    conn.execute(
        "MATCH (:Character)-[r:HEIR_TO]->(t:TitleNode {id: $tid}) DELETE r",
        {"tid": title_id})
    for rank, cid in enumerate(line, start=1):
        conn.execute(
            "MATCH (k:Character {id: $k}), (t:TitleNode {id: $tid}) "
            "CREATE (k)-[:HEIR_TO {line_of_succession: $rank}]->(t)",
            {"k": cid, "tid": title_id, "rank": rank})
    # THE `Heir` ROLE goes to the first of the line the world KNOWS: the lord's
    # SECRET lover's child (db/lover_child.py) keeps his place in the line
    # under a concubine-inclusive law (acknowledged baseborn children inherit
    # there, by design) but the role is a label every reader shows, and it
    # would surface the secret (09-29 playtest). He is passed over for it.
    role_cid = next((c for c in line if not is_secret_lover_child(conn, c)), None)
    # A child of the holder who held the label and is no longer first loses it
    # (a succession clause moved him down the line): unless he is still first in
    # ANOTHER title (this holder's other one, or his other parent's), whose own
    # refresh gave it to him.
    for kid in _kids_of(conn, holder):
        kc = kid["cid"]
        if kc == role_cid or kid["player"]:
            continue
        krow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.roles", {"id": kc})
        if not krow or "Heir" not in (krow[0] or []):
            continue
        still_first = _one(
            conn,
            "MATCH (k:Character {id: $k})-[r:HEIR_TO]->(t:TitleNode) "
            "WHERE t.id <> $tid AND r.line_of_succession = 1 RETURN t.id "
            "ORDER BY t.id", {"k": kc, "tid": title_id})
        if still_first:
            continue
        conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $roles",
                     {"id": kc, "roles": [r for r in (krow[0] or []) if r != "Heir"]})
    if role_cid:
        first = _one(conn,
                     "MATCH (c:Character {id: $id}) RETURN c.roles, 'Player' IN c.roles",
                     {"id": role_cid})
        if first and not first[1] and "Heir" not in (first[0] or []):
            conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $roles",
                         {"id": role_cid, "roles": list(first[0] or []) + ["Heir"]})
    return len(line)


def is_secret_lover_child(conn, cid):
    """True for the forge's lover's child ('bastard') whose parentage the world
    does not know: one of his two parents holds a "Secret Child" entry on the
    secret list (db/lover_child.write_secret_entries) naming the OTHER parent.
    A public bastard, and everyone else, is False."""
    # NEW SHAPE (paternity): only a BASTARD stands aside. A married mother's
    # secret child is LEGITIMATE - her husband's heir by law (the cuckoo
    # inherits); its claim on the SIRE's titles is death_claims' business,
    # read through paternity.is_secret_child directly (Argon 11-06).
    try:
        from db import paternity as _pat
        if _pat.is_secret_child(conn, cid):
            _bs = _one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.birth_status, 'legitimate')",
                       {"id": cid})
            return bool(_bs) and _bs[0] == "bastard"
    except Exception:
        pass
    try:
        row = _one(conn, "MATCH (c:Character {id: $id}) "
                         "RETURN coalesce(c.birth_status, 'legitimate')",
                   {"id": cid})
        if not row or row[0] != "bastard":
            return False
        from db import secret_store as _ss
        parents = _parents_of(conn, cid)
        for pid in parents:
            others = {o for o in parents if o != pid}
            for e in _ss.of_kind(_ss.read(conn, pid), "Secret Child"):
                if e.get("with") in others:
                    return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------------------
# Succession — runs inside kill()'s transaction (or the audit's).
# ---------------------------------------------------------------------------

def _escheat_target(conn, title_id):
    """The de-facto liege's living holder, climbing at most three rungs."""
    tid = title_id
    for _ in range(3):
        row = _one(conn,
                   "MATCH (t:TitleNode {id: $tid})-[:DE_FACTO_VASSAL_OF]->(lt:TitleNode) "
                   "RETURN lt.id", {"tid": tid})
        if not row:
            return None
        tid = row[0]
        holder = _one(conn,
                      "MATCH (h:Character)-[:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
                      f"WHERE {alive('h')} RETURN h.id", {"tid": tid})
        if holder:
            return holder[0]
    return None


def _mint_cousin(conn, title_id, title_name, tier, dead_cid, at_minute):
    """A distant cousin for a heirless INDEPENDENT title — deterministic
    identity (what ensure_rulers would invent at next boot, but atomic and
    lineage-flavored). Check-before-create: replays converge."""
    from db.placeholder_generator import FEMALE_NAMES, MALE_NAMES, insert_placeholder_char

    seed = f"{title_id}|cousin|{dead_cid}"
    cid = f"ch_{zlib.crc32(seed.encode()) & 0xFFFFFFFF:08x}"
    if _one(conn, "MATCH (c:Character {id: $id}) RETURN c.id", {"id": cid}):
        return cid
    place = _clean_place(title_name)
    gender = "Male" if h01(seed + "|sex") < 0.62 else "Female"
    pool = MALE_NAMES if gender == "Male" else FEMALE_NAMES
    first = pool[int(h01(seed + "|name") * len(pool)) % len(pool)]
    age = 25 + int(h01(seed + "|age") * 26)
    today = _date_of_abs(at_minute)
    dob = _date_cls(today.year - age,
                    1 + int(h01(seed + "|m") * 12),
                    1 + int(h01(seed + "|d") * 28))
    if (dob.month, dob.day) > (today.month, today.day):
        # The rolled age must HOLD at the mint (birthday-not-yet-passed
        # displays a year under the roll) — push the birth year back one.
        dob = dob.replace(year=dob.year - 1)
    style_m, style_f = TIER_STYLE.get(tier, ("Lord", "Lady"))
    style = style_m if gender == "Male" else style_f
    insert_placeholder_char(
        conn, cid, f"{style} {first} of {place}", dob, gender,
        is_noble=True, roles=["Ruler", tier])
    from db import temperament as _temperament
    _temperament.roll_for(conn, cid, age)
    try:
        from db.generate_rulers import _seat_for
        seat = _seat_for(conn, title_id)
        if seat:
            conn.execute(
                "MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": seat})
    except Exception as exc:
        print(f"[death] cousin seat skipped: {exc}")
    row = _one(conn,
               "MATCH (t:TitleNode {id: $tid})-[:STATE_RELIGION]->(r:ReligionNode) "
               "RETURN r.name", {"tid": title_id})
    if row:
        conn.execute(
            "MATCH (c:Character {id: $id}), (r:ReligionNode {name: $name}) "
            "CREATE (c)-[:FOLLOWS_RELIGION]->(r)", {"id": cid, "name": row[0]})
    # His beard, now that his faith is set (none -> the secular row).
    try:
        from db.physique import stamp_facial_hair
        stamp_facial_hair(conn, cid, today=today)
    except Exception as exc:
        print(f"[physique] beard stamp skipped for {cid}: {exc}")
    # And his clothes, from the same faith (clothes as values).
    try:
        from db.outfit_store import ensure_dressed
        ensure_dressed(conn, cid, today=today)
    except Exception as exc:
        print(f"[outfit] dress skipped for {cid}: {exc}")
    return cid


def resolve_succession(conn, dead_cid, at_minute, events_out=None,
                       new_player_cid=None):
    """Pass every title the dead soul holds to its rightful heir. Caller
    owns the transaction. Returns [{title_id, title_name, tier, successor_id,
    successor_name, player_inherited, via}]."""
    results = []
    titles = _rows(
        conn,
        "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
        "RETURN t.id, t.name, t.tier, t.succession_law", {"id": dead_cid})
    titles.sort(key=lambda r: -TIER_ORDER.get(r[2], 0))

    for tid, tname, tier, law in titles:
        line = line_of_succession(conn, dead_cid, law)
        succ, via = (line[0], "blood") if line else (None, "")
        if not succ:
            succ, via = _escheat_target(conn, tid), "escheat"
        if not succ:
            succ, via = _mint_cousin(conn, tid, tname, tier, dead_cid, at_minute), "cousin"
        if not succ:
            print(f"[death] no successor found for {tname} - left unheld")
            continue

        conn.execute(
            "MATCH (c:Character {id: $id})-[r:HOLDS_TITLE]->(t:TitleNode {id: $tid}) "
            "DELETE r", {"id": dead_cid, "tid": tid})
        conn.execute(
            "MATCH (c:Character {id: $id}), (t:TitleNode {id: $tid}) "
            "CREATE (c)-[:HOLDS_TITLE]->(t)", {"id": succ, "tid": tid})
        # Realm statecraft 1.1: a placeholder seated with an empty sheet is
        # dealt a temperament (a no-op for anyone who already has one).
        from db import temperament as _temperament
        _temperament.seat(conn, succ)
        # An escheated or minted successor with no house founds one "of" the
        # seat (heraldry plan P1a; the same door as titles.transfer).
        from db import houses as _houses
        _houses.found_for_title(conn, succ, tname)
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(t:TitleNode {id: $tid}) "
            "DELETE r", {"id": succ, "tid": tid})

        srow = _one(conn,
                    "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
                    "c.gender, 'Player' IN c.roles", {"id": succ})
        s_name, s_roles, s_gender, s_is_player = (
            (srow[0], list(srow[1] or []), srow[2], bool(srow[3]))
            if srow else ("", [], "", False))
        if new_player_cid and succ == new_player_cid and via not in ("escheat", "cousin"):
            new_roles = [r for r in s_roles if r != "Heir"]
            for role in ("Ruler", tier, "Player"):
                if role not in new_roles:
                    new_roles.append(role)
            conn.execute(
                "MATCH (c:Character {id: $id}) "
                "SET c.roles = $roles, c.is_placeholder = false",
                {"id": succ, "roles": new_roles})
            s_is_player = True
        elif not s_is_player:
            new_roles = [r for r in s_roles if r != "Heir"]
            for role in ("Ruler", tier):
                if role not in new_roles:
                    new_roles.append(role)
            if new_roles != s_roles:
                conn.execute("MATCH (c:Character {id: $id}) SET c.roles = $roles",
                             {"id": succ, "roles": new_roles})
            if succ != new_player_cid:
                styled = _style_name(s_name, tier, s_gender)
                own_top = max((TIER_ORDER.get(r[0], 0) for r in _rows(
                    conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->(t:TitleNode) "
                          "RETURN t.tier", {"id": succ})), default=0)
                if styled != s_name and TIER_ORDER.get(tier, 0) >= own_top:
                    conn.execute("MATCH (c:Character {id: $id}) SET c.name = $name",
                                 {"id": succ, "name": styled})
                    s_name = styled

        refresh_heirs(conn, tid)
        results.append({
            "title_id": tid, "title_name": tname, "tier": tier,
            "successor_id": succ, "successor_name": s_name,
            "player_inherited": s_is_player, "via": via,
        })
        # No banner (2026-09-23): the succession rides in the word of the
        # death (death_narrative._death_facts) — by mouth or by post.
    seen_succ = set()
    for res in results:
        scid = res.get("successor_id") or ""
        if not scid or scid in seen_succ:
            continue
        seen_succ.add(scid)
        try:
            from db import finance_engine as _fe_ds
            cm = _fe_ds.consolidate_for_ruler(conn, scid, sync_books=False)
            if cm.get("from"):
                res["book_moves"] = [(cm["top_id"], cm["from"])]
        except Exception as exc:
            print(f"[death] succession treasury consolidation skipped for {scid}: {exc}")
    return results


# ---------------------------------------------------------------------------
# GameState blob surgery — journeys, guest visits, the deferred-death queue.
# ---------------------------------------------------------------------------

def _load_blob(conn, col):
    # NEVER wrap this in a swallowing except: a failed statement inside an
    # open transaction rolls the whole txn back, and hiding that here would
    # let the rest of kill() run auto-committed. ensure_schema() guarantees
    # every column this reads exists before the transaction opens.
    row = _one(conn, f"MATCH (g:GameState) RETURN g.{col}")
    try:
        return json.loads(row[0]) if row and row[0] else []
    except (TypeError, ValueError):
        return []


def _save_blob(conn, col, value):
    conn.execute(f"MATCH (g:GameState) SET g.{col} = $v",
                 {"v": json.dumps(value)})


def _place(conn, cid, loc_id):
    conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->(:LocationNode) DELETE r",
                 {"id": cid})
    conn.execute("MATCH (c:Character {id: $id}), (l:LocationNode {id: $lid}) "
                 "CREATE (c)-[:LOCATED_IN]->(l)", {"id": cid, "lid": loc_id})


def _rebed(conn, cid, room_id):
    conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->(:LocationNode) DELETE r",
                 {"id": cid})
    if room_id:
        conn.execute("MATCH (c:Character {id: $id}), (rm:LocationNode {id: $r}) "
                     "CREATE (c)-[:SLEEPS_AT]->(rm)", {"id": cid, "r": room_id})


def _scrub_journeys(conn, cid, events_out=None):
    """The dead leave the roads. A dead party MEMBER is dropped from the
    lists; a dead NPC LEADER dissolves the journey and the survivors are
    placed home (their stored home_locs, else the origin)."""
    journeys = _load_blob(conn, "journeys")
    if not journeys:
        return
    changed = False
    keep = []
    for j in journeys:
        if j.get("v") == 2:
            party = j.get("party") or {}
            leader = party.get("leader") or j.get("char_id")
            if leader == cid and not j.get("is_player"):
                v = j.get("visit") or {}
                survivors = list(dict.fromkeys(
                    x for x in
                    (list(party.get("companions") or []) +
                     list(party.get("guards") or []) +
                     list(party.get("knights") or []))
                    if x and x != cid
                ))
                homes = v.get("home_locs") or {}
                for scid in survivors:
                    _place(conn, scid, homes.get(scid) or j.get("home_keep") or j.get("from"))
                for scid, bed in (v.get("beds") or {}).items():
                    if scid != cid:
                        _rebed(conn, scid, bed)
                # No banner: the party turning back rides in the word of the
                # death itself (death_narrative, post-commit — nothing here,
                # inside the kill transaction, may write the news).
                _TURNED_BACK.add(cid)
                changed = True
                continue
            for key in ("companions", "guards", "knights", "wounded"):
                lst = party.get(key)
                if lst and cid in lst:
                    party[key] = [x for x in lst if x != cid]
                    changed = True
            v = j.get("visit")
            if v:
                for key in ("companions", "guards", "knights"):
                    lst = v.get(key)
                    if lst and cid in lst:
                        v[key] = [x for x in lst if x != cid]
                        changed = True
                if (v.get("home_locs") or {}).pop(cid, None) is not None:
                    changed = True
                if (v.get("beds") or {}).pop(cid, None) is not None:
                    changed = True
        elif j.get("char_id") == cid:
            changed = True
            continue
        keep.append(j)
    if changed:
        _save_blob(conn, "journeys", keep)


def _scrub_visits(conn, cid):
    """Guest-residency ledger: a dead visit LEADER sends the household home;
    a dead retinue member is struck from the lists. A dead HOST changes
    nothing (the return trip never needs the host)."""
    visits = _load_blob(conn, "noble_visits")
    if not visits:
        return
    changed = False
    keep = []
    for v in visits:
        if v.get("leader") == cid:
            for scid, loc in (v.get("home_locs") or {}).items():
                if scid != cid and loc:
                    _place(conn, scid, loc)
            for scid, bed in (v.get("beds") or {}).items():
                if scid != cid:
                    _rebed(conn, scid, bed)
            changed = True
            continue
        for key in ("companions", "guards", "knights"):
            lst = v.get(key)
            if lst and cid in lst:
                v[key] = [x for x in lst if x != cid]
                changed = True
        if (v.get("home_locs") or {}).pop(cid, None) is not None:
            changed = True
        if (v.get("beds") or {}).pop(cid, None) is not None:
            changed = True
        keep.append(v)
    if changed:
        _save_blob(conn, "noble_visits", keep)


# ---------------------------------------------------------------------------
# The deferred-death queue (parley guard)
# ---------------------------------------------------------------------------

def request_death(conn, cid, cause, at_minute=None, killer_cid=""):
    ensure_schema(conn)
    pend = _load_blob(conn, "pending_deaths")
    if any(p.get("cid") == cid for p in pend):
        return False
    pend.append({"cid": cid, "cause": cause,
                 "at": int(at_minute) if at_minute else 0,
                 # the deed's doer rides the queue (Crimes & Punishment C1):
                 # a parley-held killing must still name who did it
                 "killer": killer_cid or ""})
    _save_blob(conn, "pending_deaths", pend)
    return True


def process_pending_deaths(conn, locations=None, events_out=None, blocked=None):
    """Land every queued death whose subject is free to die now. Called from
    the tick and from end-scene; the queue never drops a fate, only delays it."""
    pend = _load_blob(conn, "pending_deaths")
    if not pend:
        return 0
    blocked = blocked or set()
    keep, landed = [], 0
    for p in pend:
        if p.get("cid") in blocked:
            keep.append(p)
            continue
        try:
            kill(conn, p["cid"], p.get("cause", "illness"),
                 at_minute=p.get("at") or None, locations=locations,
                 events_out=events_out, blocked=None,
                 killer_cid=p.get("killer") or "")
            landed += 1
        except Exception as exc:
            print(f"[death] pending kill failed ({p.get('cid')}): {exc}")
            keep.append(p)
    _save_blob(conn, "pending_deaths", keep)
    return landed


# ---------------------------------------------------------------------------
# Chamber blobs — the lord's canopy chamber passes with the title.
# ---------------------------------------------------------------------------

def _scrub_chambers(conn, fort_id, cid, bed_room, successor_cid):
    """Strike the dead from every room's owner_cids under the fort. If a
    successor lives under the same roof, the dead soul's own chamber becomes
    theirs (owner slot + SLEEPS_AT re-point)."""
    if not fort_id:
        return
    succ_here = False
    if successor_cid:
        try:
            from db.household_generator import _fort_around
            succ_here = _fort_around(conn, successor_cid) == fort_id
        except Exception:
            succ_here = False
    for rid, blob_str in _rows(
            conn,
            "MATCH (f:LocationNode {id: $fid})-[:CONTAINS]->(b:LocationNode)"
            "-[:CONTAINS]->(r:LocationNode) "
            "WHERE b.type = 'Structure' AND r.type = 'Room' "
            "RETURN r.id, r.blob", {"fid": fort_id}):
        if not blob_str:
            continue
        try:
            blob = json.loads(blob_str)
        except (TypeError, ValueError):
            continue
        owners = blob.get("owner_cids") or []
        if cid not in owners:
            continue
        if succ_here and rid == bed_room and successor_cid not in owners:
            blob["owner_cids"] = [successor_cid if x == cid else x for x in owners]
            _rebed(conn, successor_cid, rid)
        else:
            blob["owner_cids"] = [x for x in owners if x != cid]
        conn.execute("MATCH (r:LocationNode {id: $rid}) SET r.blob = $b",
                     {"rid": rid, "b": json.dumps(blob)})


# ---------------------------------------------------------------------------
# The death event carrier (M1 minimal; death_narrative enriches it in M2)
# ---------------------------------------------------------------------------

def _mint_death_event(conn, cid, name, cause, at_minute, fort_id, room_id, detail):
    ev_id = f"ev_death_{cid}"
    if _one(conn, "MATCH (e:EventNode {id: $id}) RETURN e.id", {"id": ev_id}):
        return ev_id
    # Juiciness capped at 5 until M2 registers the death_* templates — keeps
    # the carrier out of the scandal machinery, which expects template text.
    j = 5 if detail.get("titles") else (4 if not detail.get("placeholder") else 2)
    conn.execute(
        """
        CREATE (e:EventNode {id: $id, description: $descr, type: 'drama_beat',
            fort_id: $fort, room_id: $room, room_name: '', subject_id: $subj,
            target_id: $targ, thread_id: '', template_key: $tmpl,
            state: 'occurred', juiciness: $j, is_public: true,
            abs_minute: $abs, duration_min: 10, created_date: $day,
            rumor_t0: $abs, detail: $detail})
        """,
        {"id": ev_id, "descr": f"{name} has died.", "fort": fort_id or "",
         "room": room_id or "", "subj": cid,
         "targ": (detail.get("titles") or [{}])[0].get("successor_id", "") or "",
         "tmpl": f"death_{cause}", "j": j, "abs": int(at_minute),
         "day": _date_of_abs(at_minute), "detail": json.dumps(detail)})
    return ev_id


# ---------------------------------------------------------------------------
# kill() — the gate
# ---------------------------------------------------------------------------

def kill(conn, cid, cause, at_minute=None, locations=None, events_out=None,
         blocked=None, killer_cid="", spot=None):
    """Mark a soul dead and settle the estate, atomically.

    locations: the live character_locations dict (main's mirror) if the
               caller has it; probes/audits pass None.
    blocked:   cids that must not die this instant (active parley) — such
               deaths queue on GameState.pending_deaths, never dropped.
    Returns a result dict, or None if the soul is missing/already dead."""
    ensure_schema(conn)
    row = _one(conn,
               "MATCH (c:Character {id: $id}) RETURN c.name, c.roles, "
               "coalesce(c.is_dead, false), c.gold, c.gender, "
               "coalesce(c.is_placeholder, false)", {"id": cid})
    if not row:
        return None
    name, roles, already_dead, gold, gender, is_placeholder = (
        row[0], list(row[1] or []), bool(row[2]), int(row[3] or 0), row[4],
        bool(row[5]))
    if already_dead:
        return None
    is_player_death = "Player" in roles
    cands = []
    new_player_cid = None
    if is_player_death:
        from db import heir as _heir_mod
        cands = _heir_mod.candidates(conn, cid)
        if not cands:
            # No succession candidate — the player's death ends the story.
            # A succession still pending (his predecessor died this same day
            # pass and he never took up the seat) gives way to the end: the
            # client must draw the end screen, not a succession to a corpse.
            try:
                conn.execute("MATCH (g:GameState) SET g.succession = ''")
            except Exception:
                pass
            try:
                from db import death_narrative
                death_narrative.trigger_game_over(
                    conn, cause, int(at_minute if at_minute is not None
                                     else _now_abs(conn)))
            except Exception as exc:
                print(f"[death] game-over trigger failed: {exc}")
            return {"dead": cid, "player_death": True}
        new_player_cid = cands[0]["cid"]
    elif blocked and cid in blocked:
        request_death(conn, cid, cause, at_minute, killer_cid=killer_cid or "")
        return {"dead": cid, "deferred": True}

    if at_minute is None:
        at_minute = _now_abs(conn)
    at_minute = int(at_minute)
    died_on = _date_of_abs(at_minute)
    # A SERVANT'S ERRAND FOR HIS LORD (db/errand_journey): the lord's owed coin and commissioned
    # piece are settled BEFORE hoard_lost or any estate share reads the dying soul's purse/items.
    try:
        from db import errand_journey as _ej_d
        _ej_d.before_death(conn, cid)
        try:        # his strongbox is part of his estate (cases C2b-2)
            from db import strongbox as _sb_d
            _sb_d.withdraw_one(conn, cid)
        except Exception as exc:
            print(f"[death] strongbox of {cid} not opened: {exc}")
        _grow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.gold", {"id": cid})
        if _grow is not None:
            gold = int(_grow[0] or 0)
    except Exception as exc:
        print(f"[death] errand settlement skipped ({cid}): {exc}")
    # A MISER'S HOARD NOBODY FINDS (scarcity v2.14 #7, an exit): a soul whose goal was the hoard
    # may take it with him - soul_spend.hoard_lost says how much, keyed on the soul; it leaves the
    # world before the estate is planned, so the heirs share only what was found. The transfer is
    # keyed on the death, so a replayed death strikes once.
    if gold > 0:
        try:
            from db import finance_engine as _fe_hd, purse as _purse_hd, soul_spend as _ss_hd
            _lost = _ss_hd.hoard_lost(_fe_hd._load_state(conn), cid, gold)
            if _lost > 0:
                _gone = _purse_hd.transfer(conn, (_purse_hd.CHAR, cid), None, int(_lost),
                                           "a hoard nobody found", partial=True,
                                           key=f"hoard_{cid}", day_ord=died_on.toordinal())
                gold = max(0, gold - int(_gone or 0))
        except Exception as exc:
            print(f"[death] hoard check skipped ({cid}): {exc}")
    # Resolved in the estate step below and read POST-COMMIT by the death
    # deed: by then succession has moved the titles, so the heir can only be
    # known from here (matters epic B4, deeds.GLAD_RULES).
    heir_cid = None
    # Likewise the victim's living rivals: death_narrative.on_death severs
    # his IS_RIVAL edges before the deed is recorded, so a rival glad of the
    # killing can only be read here, while the edges stand.
    try:
        victim_rivals = sorted({r[0] for r in _rows(
            conn, "MATCH (c:Character {id: $id})-[:IS_RIVAL]-(r:Character) "
                  f"WHERE {alive('r')} RETURN r.id", {"id": cid})})
    except Exception as exc:
        print(f"[death] rivals read skipped: {exc}")
        victim_rivals = None

    # -- context reads, before anything is severed --------------------------
    spouses = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
              f"WHERE {alive('s')} RETURN s.id", {"id": cid})})
    # THE WEDDING DAY, READ BEFORE THE MARRIAGE IS CUT. `wed` is a lazy column
    # (db/life_facts.ensure_wed_column, and schema.POST_BIRTH_MIGRATIONS), and
    # KUZU ROLLS A TRANSACTION BACK ON A MISSING COLUMN EVEN WHEN PYTHON CATCHES
    # THE ERROR — so this read stays OUT here with the other context reads,
    # before BEGIN TRANSACTION, where a world that has never had the column
    # simply widows without a date instead of losing the whole death.
    wed_days = {}
    for _sid in spouses:
        for _a, _b in ((cid, _sid), (_sid, cid)):
            try:
                _wr = _one(conn,
                           "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->"
                           "(b:Character {id: $b}) RETURN r.wed "
                           "ORDER BY r.wed LIMIT 1", {"a": _a, "b": _b})
            except Exception:
                _wr = None
            if _wr and len(_wr) > 0 and _wr[0] is not None:
                wed_days[_sid] = _wr[0]
                break
    # ...and whether the edge we are about to CREATE can even hold it. Same
    # rollback trap from the other side: a CREATE naming a column the table
    # does not have would abort the death, so ask once, out here.
    widow_has_wed = False
    try:
        _res = conn.execute("CALL TABLE_INFO('WIDOW_OF') RETURN *")
        while _res.has_next():
            if _res.get_next()[1] == "wed":
                widow_has_wed = True
    except Exception:
        widow_has_wed = False
    # Concubines of a dead patron re-enter the remarriage pool as widows;
    # a dead concubine simply leaves. Betrothals dissolve (religion epic M7).
    my_concubines = sorted({r[0] for r in _rows(
        conn, "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character {id: $id}) "
              f"WHERE {alive('k')} RETURN k.id", {"id": cid})})
    betrotheds = sorted({r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:BETROTHED_TO]-(b:Character) "
              f"WHERE {alive('b')} RETURN b.id", {"id": cid})})
    # The player's own circle, read BEFORE the death, so the tiding below can
    # tell a promise that was his (or his close kin's) from a stranger's.
    promise_circle = set()
    if betrotheds:
        try:
            from db import kin as _kin
            _prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                               "RETURN p.id ORDER BY p.id LIMIT 1")
            if _prow:
                promise_circle = _kin.close_kin(conn, _prow[0])
        except Exception:
            promise_circle = set()
    heir_titles = [r[0] for r in _rows(
        conn, "MATCH (c:Character {id: $id})-[:HEIR_TO]->(t:TitleNode) "
              "RETURN DISTINCT t.id", {"id": cid})]
    bed = _one(conn, "MATCH (c:Character {id: $id})-[:SLEEPS_AT]->(r:LocationNode) "
                     "RETURN r.id", {"id": cid})
    bed_room = bed[0] if bed else None
    # WHERE HE DIED, read now: kill deletes LOCATED_IN in step 6 and the death
    # deed (life_deeds, R6) is minted post-commit and needs the room.
    _loc = _one(conn, "MATCH (c:Character {id: $id})-[:LOCATED_IN]->"
                      "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                {"id": cid})
    pre_loc = _loc[0] if _loc else ""
    try:
        from db import workplace as _wp_d
        _pre_work = _wp_d.workplace_of(conn, cid) or ""
    except Exception:
        _pre_work = ""
    _phr = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.home_id, '')", {"id": cid})
    _pre_home = str(_phr[0] or "") if _phr else ""
    fort_id = None
    skip_knight_refill = False
    try:
        from db.household_generator import _fort_around, role_key_of
        fort_id = _fort_around(conn, cid)
        role_key = role_key_of(roles)
        if not fort_id and role_key:
            from db import household_roles as _hr
            fort_id = _hr.fort_of(conn, cid)
        if role_key == "household_knight":
            from db import knights as _knights
            from db import ruler_ai as _rai
            _knights._ensure_home_col(conn)
            hrow = _one(conn, "MATCH (c:Character {id: $id}) RETURN c.home_id", {"id": cid})
            if hrow and hrow[0]:
                home_fort = _knights.fort_of_node(conn, hrow[0])
                if home_fort:
                    fort_id = home_fort
            skip_knight_refill = bool(
                (fort_id and _knights.is_player_fort(conn, fort_id))
                or _knights.is_player_knight(conn, cid)
                or (fort_id and not _rai.fort_needs_knight_refill(
                    conn, fort_id, died_on.toordinal(), exclude_cid=cid))
            )
    except Exception:
        role_key = None
    kids = [k for k in _law_order(_kids_of(conn, cid), "") if not k["dead"]]
    # BODIES AND BURIAL (Combat & Injuries B4): decide before the transaction
    # whether this death leaves a body in a Room in the player's live scope
    # (needs_live true, or is the player, or died in the player's room).
    # wardrobe.ensure runs here while the soul is still alive (it refuses the
    # dead).
    from db import bodies as _bodies
    _bodies.configure(conn)
    body_room = None
    body_spot = None
    will_lay = False
    try:
        _player_cid = cid if is_player_death else None
        if not _player_cid:
            _prow = _one(conn, "MATCH (p:Character) WHERE 'Player' IN p.roles "
                               "RETURN p.id ORDER BY p.id LIMIT 1")
            _player_cid = _prow[0] if _prow else None
        _player_room = None
        if isinstance(locations, dict) and _player_cid and locations.get(_player_cid):
            _player_room = str(locations.get(_player_cid))
        if not _player_room and _player_cid:
            _ploc = _one(conn, "MATCH (p:Character {id: $id})-[:LOCATED_IN]->"
                               "(l:LocationNode) RETURN l.id ORDER BY l.id LIMIT 1",
                         {"id": _player_cid})
            if _ploc and _ploc[0]:
                _player_room = str(_ploc[0])

        _nl_row = _one(conn, "MATCH (c:Character {id: $id}) "
                             "RETURN coalesce(c.needs_live, false)",
                       {"id": cid})
        _dead_needs_live = bool(_nl_row and _nl_row[0])

        _cand_room = None
        if isinstance(locations, dict) and locations.get(cid):
            _cand_room = str(locations.get(cid))
        elif is_player_death:
            _cand_room = _player_room or (str(pre_loc) if pre_loc else None)
        elif pre_loc:
            _cand_room = str(pre_loc)

        if _cand_room and cause != "probe":
            _tgt = _bodies.lay_target(
                conn, _cand_room, _player_room, _dead_needs_live,
                is_player_death, locations)
            if _tgt:
                body_room = _tgt
                will_lay = True
                body_spot = (
                    spot if spot is not None
                    else _bodies.lay_spot(
                        conn, cid, body_room, _player_cid, _player_room,
                        is_player_death, now_min=at_minute,
                    )
                )
    except Exception as exc:
        print(f"[death] body room check skipped for {cid}: {exc}")
        body_room = None
        body_spot = None
        will_lay = False

    # GARMENTS PASS TO THE HEIR (clothes-values review decision 1). The lazy
    # wardrobe is minted HERE, while the soul still lives and before the
    # transaction (the mint is plain writes, but it may run the sleep
    # assignment), so an heir inherits a real chest — or a body laid in a room
    # keeps its worn garments on OWNS_ITEM until burial.
    worn_ids = set()
    try:
        from db import wardrobe as _wardrobe
        if will_lay or spouses or kids or heir_titles or _rows(
                conn, "MATCH (c:Character {id: $id})-[:HOLDS_TITLE]->"
                      "(t:TitleNode) RETURN t.id ORDER BY t.id LIMIT 1",
                {"id": cid}):
            _wardrobe.ensure(conn, cid)
        worn_ids = set(_wardrobe.worn_item_ids(conn, cid))
    except Exception as exc:
        print(f"[death] wardrobe mint skipped for {cid}: {exc}")
    _item_rows = list(_rows(
        conn, "MATCH (c:Character {id: $id})-[:OWNS_ITEM]->(i:ItemNode) "
              "RETURN i.id, coalesce(i.blob, '')", {"id": cid}))
    item_ids = [r[0] for r in _item_rows]
    buried = sorted(i for i in item_ids if i in worn_ids)
    # A HORSE IN LIVERY is not the keeper's estate (Living Towns, town services II): a stablemaster
    # who dies holds other men's horses on his OWNS_ITEM edges, and his heir must not inherit
    # them (db/stables.py: the owner collects them from the stabling).
    _in_livery = set()
    try:
        from db import stables as _stables_d
        _in_livery = {r[0] for r in _item_rows if _stables_d.in_livery_of_other(r[1], cid)}
    except Exception as exc:
        print(f"[death] livery check skipped for {cid}: {exc}")
    _held_errand = set()
    try:
        from db import errand_journey as _ej_b
        _held_errand = {r[0] for r in _item_rows if _ej_b.held_for_other(r[1], cid)}
    except Exception as exc:
        print(f"[death] errand item check skipped for {cid}: {exc}")
    bequest = sorted(i for i in item_ids
                     if i not in worn_ids and i not in _in_livery and i not in _held_errand)

    # THE ESTATE'S FALLBACK HEIRS (scarcity v2.15 D), read here with the other
    # context reads: the kin edges still stand and no failing statement can
    # abort the death transaction. Used only when no title successor, widow/er
    # or child takes the coin (step 4 below).
    estate_plan = []
    if gold > 0:
        try:
            _home = _one(conn, "MATCH (c:Character {id: $id}) "
                               "RETURN coalesce(c.home_id, '')", {"id": cid})
            estate_plan = _estate_plan(
                conn, cid, fort_id,
                [p for p in (pre_loc, fort_id, _home[0] if _home else "") if p])
            if any(ep[1][0] == "title" for ep in estate_plan):
                # the title chest's LedgerNode table must exist BEFORE the
                # txn: a failing CREATE inside it would abort the death.
                from db import finance_engine
                finance_engine.ensure_schema(conn)
        except Exception as exc:
            print(f"[death] estate plan skipped for {cid}: {exc}")
            estate_plan = []

    with _DEATH_LOCK:
        conn.execute("BEGIN TRANSACTION")
        try:
            # 1. The mark.
            if is_player_death:
                dead_roles = [r for r in roles if r != "Player"]
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                    "c.died_on = $d, c.died_minute = $m, c.death_cause = $cause, "
                    "c.roles = $roles",
                    {"id": cid, "d": died_on, "m": at_minute, "cause": cause,
                     "roles": dead_roles})
            else:
                conn.execute(
                    "MATCH (c:Character {id: $id}) SET c.is_dead = true, "
                    "c.died_on = $d, c.died_minute = $m, c.death_cause = $cause",
                    {"id": cid, "d": died_on, "m": at_minute, "cause": cause})

            # 2. Succession, highest tier first — same txn as the mark, so a
            #    restart can never find an unheld title (the usurper guard).
            successions = resolve_succession(
                conn, cid, at_minute, events_out, new_player_cid=new_player_cid)
            if new_player_cid:
                np_row = _one(
                    conn,
                    "MATCH (c:Character {id: $id}) "
                    "RETURN c.roles, coalesce(c.is_placeholder, false)",
                    {"id": new_player_cid})
                if np_row:
                    np_roles = [r for r in (np_row[0] or []) if r != "Heir"]
                    if "Player" not in np_roles:
                        np_roles.append("Player")
                    if np_roles != list(np_row[0] or []) or bool(np_row[1]):
                        conn.execute(
                            "MATCH (c:Character {id: $id}) "
                            "SET c.roles = $roles, c.is_placeholder = false",
                            {"id": new_player_cid, "roles": np_roles})

            # 3. The dead soul's own heirships dissolve; affected lines re-rank.
            conn.execute("MATCH (c:Character {id: $id})-[r:HEIR_TO]->(:TitleNode) "
                         "DELETE r", {"id": cid})
            refreshed = {s["title_id"] for s in successions}
            for tid in heir_titles:
                if tid not in refreshed:
                    refresh_heirs(conn, tid)

            # 4. Bequest: successor, else spouse, else eldest living child.
            heir_cid = (successions[0]["successor_id"] if successions
                        else (spouses[0] if spouses
                              else (kids[0]["cid"] if kids else None)))
            if heir_cid:
                if gold:
                    # THE PURSE IS DIVIDED BY CUSTOM (comb f4, 10-25), not left winner-take-all:
                    # a third to the widow, the children share the rest, the remainder to the
                    # principal heir. Each share is a keyed purse.transfer from the corpse's own
                    # purse, so a replayed death pays once (the purse is empty the second time).
                    from db import purse
                    for _rc, _n in inheritance_shares(
                            gold, spouses, [k["cid"] for k in kids],
                            successions[0]["successor_id"] if successions else None, heir_cid):
                        purse.transfer(
                            conn, ("char", cid), ("char", _rc), _n,
                            f"an inheritance from {name}", partial=True,
                            key=f"inherit_{cid}_{_rc}", day_ord=died_on.toordinal())
                    conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 0",
                                 {"id": cid})
            elif gold:
                # NO HEIR (scarcity v2.15 D, user rule 10-25): the coin never
                # stays on the corpse. The first fallback tier that exists takes
                # it, shared equally within the tier (comb f4); the key makes a
                # replayed death strike once (a title chest keys its ledger line;
                # a purse is emptied by the same pass). heir_cid stays None: these
                # are not heirs of a title, and the death deed's glad rules read
                # heir_cid.
                from db import purse
                _shares = estate_shares(conn, gold, estate_plan)
                for _rel, _ep, _n in _shares:
                    purse.transfer(
                        conn, ("char", cid), _ep, _n,
                        f"an estate ({_rel}) from {name}", partial=True,
                        key=(f"estate_{cid}" if len(_shares) == 1 else f"estate_{cid}_{_ep[1]}"),
                        day_ord=died_on.toordinal())
                if not _shares:
                    print(f"[death] estate of {cid} ({gold}d) found no taker")
                # Always zero the corpse: no pence on is_dead nodes.
                conn.execute("MATCH (c:Character {id: $id}) SET c.gold = 0",
                             {"id": cid})
            if not will_lay:
                if heir_cid:
                    # Batched: one query per edge kind, not per item.
                    if bequest:
                        conn.execute(
                            "MATCH (c:Character {id: $id})-[r:OWNS_ITEM]->"
                            "(i:ItemNode) WHERE i.id IN $ids DELETE r",
                            {"id": cid, "ids": bequest})
                        conn.execute(
                            "MATCH (h:Character {id: $h}), (i:ItemNode) "
                            "WHERE i.id IN $ids CREATE (h)-[:OWNS_ITEM]->(i)",
                            {"h": heir_cid, "ids": bequest})
                # 4b. The dead are buried in what they wore: the worn garments
                #     go into the ground with them, heir or no heir.
                if buried:
                    conn.execute("MATCH (i:ItemNode) WHERE i.id IN $ids "
                                 "DETACH DELETE i", {"ids": buried})

            # 5. Widowhood: sever MARRIED_TO both directions, keep the history.
            for sid in spouses:
                for a, b in ((cid, sid), (sid, cid)):
                    conn.execute(
                        "MATCH (a:Character {id: $a})-[r:MARRIED_TO]->"
                        "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
                if not _one(conn,
                            "MATCH (s:Character {id: $s})-[r:WIDOW_OF]->"
                            "(c:Character {id: $c}) RETURN r LIMIT 1",
                            {"s": sid, "c": cid}):
                    if widow_has_wed and wed_days.get(sid) is not None:
                        conn.execute(
                            "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                            "CREATE (s)-[:WIDOW_OF {wed: $w}]->(c)",
                            {"s": sid, "c": cid, "w": wed_days[sid]})
                    else:
                        conn.execute(
                            "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                            "CREATE (s)-[:WIDOW_OF]->(c)", {"s": sid, "c": cid})
                # Grief itself (stress, memories) is death_narrative's write.

            # 5b. Concubinage & betrothals (religion epic M7): a dead
            # patron's concubines become widows (the remarriage pool);
            # a dead concubine's tie and any betrothal simply dissolve.
            for kid in my_concubines:
                conn.execute(
                    "MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->"
                    "(c:Character {id: $c}) DELETE r", {"k": kid, "c": cid})
                if not _one(conn,
                            "MATCH (s:Character {id: $s})-[r:WIDOW_OF]->"
                            "(c:Character {id: $c}) RETURN r LIMIT 1",
                            {"s": kid, "c": cid}):
                    conn.execute(
                        "MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                        "CREATE (s)-[:WIDOW_OF]->(c)", {"s": kid, "c": cid})
            conn.execute("MATCH (c:Character {id: $id})-[r:CONCUBINE_OF]->"
                         "(:Character) DELETE r", {"id": cid})
            for bid in betrotheds:
                for a, b in ((cid, bid), (bid, cid)):
                    conn.execute(
                        "MATCH (a:Character {id: $a})-[r:BETROTHED_TO]->"
                        "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})

            # 6. Presence: the severing that empties every roster query.
            conn.execute("MATCH (c:Character {id: $id})-[r:LOCATED_IN]->"
                         "(:LocationNode) DELETE r", {"id": cid})
            conn.execute("MATCH (c:Character {id: $id})-[r:SLEEPS_AT]->"
                         "(:LocationNode) DELETE r", {"id": cid})
            if will_lay and body_room:
                _bodies.lay(conn, cid, body_room, at_minute, spot=body_spot)

            # 7. Chamber ownership passes or empties.
            _scrub_chambers(conn, fort_id, cid, bed_room,
                            successions[0]["successor_id"] if successions else None)

            # 8. Pending story is cancelled, never recast; told story stands.
            conn.execute(
                "MATCH (e:EventNode) WHERE e.type = 'drama_beat' "
                "AND e.state IN ['scheduled', 'occurring'] "
                "AND (e.subject_id = $cid OR e.target_id = $cid) "
                "SET e.state = 'stale'", {"cid": cid})
            conn.execute(
                "MATCH (e:EventNode) WHERE e.type = 'drama_thread' "
                "AND e.state = 'active' "
                "AND (e.subject_id = $cid OR e.target_id = $cid) "
                "SET e.state = 'stale'", {"cid": cid})

            # 9. Off the roads, out of the guest ledger.
            _scrub_journeys(conn, cid, events_out)
            _scrub_visits(conn, cid)

            # 10. A staffer's death opens a vacancy for the morning hire pass.
            # Player knights never auto-refill (knights epic P1a).
            if role_key and fort_id and not skip_knight_refill:
                try:
                    from db.drama_engine import _fort_blob, _write_fort_blob
                    blob = _fort_blob(conn, fort_id)
                    queue = blob.setdefault("pending_hire_queue", [])
                    entry_seed = f"{fort_id}|hire|{cid}|death"
                    if not any(q.get("seed") == entry_seed for q in queue):
                        queue.append({
                            "role": role_key,
                            "day": (died_on + timedelta(days=1)).isoformat(),
                            "seed": entry_seed})
                        counts = blob.setdefault("pending_hires", {})
                        counts[role_key] = counts.get(role_key, 0) + 1
                        _write_fort_blob(conn, fort_id, blob)
                except Exception as exc:
                    print(f"[death] vacancy queue skipped: {exc}")

            # 11. The carrier event (M2's narrative layer hangs off this).
            detail = {
                "cause": cause,
                "titles": [{"id": s["title_id"], "name": s["title_name"],
                            "successor_id": s["successor_id"],
                            "successor_name": s["successor_name"],
                            "via": s["via"]} for s in successions],
                "widow_id": spouses[0] if spouses else "",
                "player_inherited": any(s["player_inherited"] for s in successions),
                "placeholder": is_placeholder,
            }
            ev_id = _mint_death_event(conn, cid, name, cause, at_minute,
                                      fort_id, bed_room, detail)

            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise

    # -- post-commit, in-memory / best-effort --------------------------------
    death_room = locations.get(cid, "") if isinstance(locations, dict) else ""
    try:
        from db import infant_care as _ic_death
        _ic_death.settle_carried(conn, cid, reason="death",
                                 locations=locations,
                                 room_id=death_room or body_room)
        _ic_death.clear_infant_state(conn, cid)
    except Exception as _icx:
        print(f"[death] infant care settle skipped for {cid}: {_icx}")
    if locations is not None:
        locations.pop(cid, None)
    try:
        from db import pose_book as _pb_death
        _pb_death.release(conn, cid)          # a dead soul holds no chair
    except Exception:
        pass
    try:
        from db.sneak_state import clear_sneaking
        clear_sneaking(conn, cid, reason="death")
    except Exception:
        pass
    try:
        from db.idle_engine import forget
        forget(cid)
    except Exception:
        pass
    try:
        # The ledger is the graph's, not the actor loop's, so forget() cannot
        # reach it: forget() runs holding idle_engine's pump lock on the
        # drama -> kill -> forget chain, and a Kuzu write there would pin two
        # locks together. It belongs HERE, where a conn is in scope and no
        # lock is held. A dead soul's standing word must not go on moving a
        # body that no longer exists (orders_for_pass drops orphans too, but
        # that is the net, not the catch).
        from db import order_engine as _oe_death
        _oe_death.clear(conn, cid)
    except Exception:
        pass
    try:
        # C7: a dead blackmailer's open demands lapse; bound votes, silences and owed
        # favours are lifted (the player's own death is heir_session's).
        from db import blackmail as _bm_death
        _bm_death.on_character_death(conn, cid)
    except Exception as _bmx:
        print(f"[blackmail] death hook skipped: {_bmx}")
    try:
        from db import plots as _plots_death
        _abandoned_pids = _plots_death.on_character_death(conn, cid, at_minute)
        if _abandoned_pids:
            conn.execute(
                "MATCH (e:EventNode) "
                "WHERE e.type = 'drama_beat' "
                "AND e.state IN ['scheduled', 'occurring'] "
                "AND e.thread_id IN $pids "
                "SET e.state = 'stale'",
                {"pids": _abandoned_pids},
            )
    except Exception as exc:
        print(f"[death] plots cleanup skipped for {cid}: {exc}")
    try:
        from db.drama_engine import bump_pin_epoch
        bump_pin_epoch()
    except Exception:
        pass
    if successions and fort_id:
        try:
            from db.household_generator import ensure_station_relations
            ensure_station_relations(conn, fort_id)
        except Exception as exc:
            print(f"[death] station refresh skipped: {exc}")

    # Passed-over heirs nurse claims (war epic M1) — post-commit by design:
    # a failing statement inside the kill transaction would abort the
    # succession itself, so pretenders are minted only once the dead are
    # safely dead.
    if successions:
        try:
            from db import war_engine
            war_engine.on_succession(conn, cid, successions, at_minute)
        except ImportError:
            pass
        except Exception as exc:
            print(f"[death] war claims skipped: {exc}")
        try:
            from db import death_claims
            death_claims.secret_child_claims(conn, cid, successions, at_minute)
        except ImportError:
            pass
        except Exception as exc:
            print(f"[death] secret child claims skipped: {exc}")
        try:
            from db import swearing
            _succ_by_ruler = {}
            for _s in successions:
                _scid = _s.get("successor_id") or ""
                if _scid:
                    _succ_by_ruler.setdefault(_scid, []).append(_s)
            for _scid, _sc_list in _succ_by_ruler.items():
                _is_p = (_scid == new_player_cid) or any(
                    bool(_x.get("player_inherited")) for _x in _sc_list
                )
                swearing.on_succession(
                    conn, _scid, _sc_list, at_minute, is_player=_is_p
                )
        except ImportError:
            pass
        except Exception as exc:
            print(f"[death] swearing on_succession skipped: {exc}")
        try:
            # CONVERSION V1: a county that passed to a lord of another faith is a question of policy -
            # post-commit (never inside resolve_succession), deferred while the player's succession
            # screen is up (faith_policy.flush_pending, from heir.on_succeeded / heir.ack)
            from db import faith_policy
            faith_policy.on_succession(conn, successions, died_on.toordinal(), new_player_cid)
        except Exception as exc:
            print(f"[death] faith policy of the heirs skipped: {exc}")
        try:
            from db import finance_engine as _fe_d, treasury_chest as _tc_d
            _bm = []
            for _s in successions:
                _bm.extend(_s.get("book_moves") or ())
            if _bm:
                _fe_d._sync_consolidated_books(conn, _bm)
            if new_player_cid or any(bool(_s.get("player_inherited")) for _s in successions):
                _tc_d.reconcile_all(conn)
        except Exception as exc:
            print(f"[death] succession treasury book/chest sync skipped: {exc}")

    # A bought MANOR (scarcity v2.19, petitions.grant_manor) is a property bound to its owner: it passes
    # to his ADULT heir, else reverts to the county's lord. POST-COMMIT: it rewrites the finance state
    # and a Structure's blob, which a failing statement inside the kill transaction must never abort.
    try:
        from db import petitions as _pet_death
        _pet_death.manor_passes(conn, cid, heir_cid, died_on.toordinal())
    except Exception as exc:
        print(f"[death] manor of {cid} skipped: {exc}")

    try:
        from db import deeds
        deeds.record_death(conn, cid, cause, killer_id=killer_cid or "",
                           place_id=death_room, minute=at_minute,
                           heir_id=heir_cid or "",
                           victim_rivals=victim_rivals)
    except Exception as exc:
        print(f"[deeds] death deed skipped: {exc}")

    # Past as Deeds D3 (R5/R6): the natural / childbed / war death, the
    # succession and investiture deeds, the dead's open affairs closed - all
    # POST-COMMIT (deeds.record is forbidden inside this transaction).
    try:
        from db import life_deeds
        life_deeds.on_death(conn, cid, cause, at_minute,
                            place_id=death_room or pre_loc or bed_room or "",
                            successions=successions, spouses=spouses,
                            killer_id=killer_cid or "")
    except Exception as exc:
        print(f"[life_deeds] death deeds skipped: {exc}")

    # The narrative layer (kin's word, witnesses, the lord's news) runs AFTER
    # the death and life deeds are minted, so everyone who learns of it
    # learns THE deed - its killer included (The Word W5 audit).
    try:
        from db import death_narrative
        death_narrative.on_death(conn, cid, cause, at_minute, {
            "name": name, "fort_id": fort_id, "room_id": bed_room,
            "place_id": death_room or pre_loc or bed_room or "",
            "event_id": ev_id, "successions": successions,
            "widow_id": spouses[0] if spouses else "",
            "placeholder": is_placeholder,
            "party_turned_back": cid in _TURNED_BACK,
            "killer_id": killer_cid or "",
        }, old_player_cid=cid if is_player_death else None)
    except ImportError:
        pass  # M2 ships the narrative layer
    except Exception as exc:
        print(f"[death] narrative layer failed: {exc}")

    # D1 (Realm Statecraft 2.4): the dead are no man's prisoners. The edge
    # goes POST-COMMIT (a world without the PRISONER_OF table must never
    # fail a statement inside the kill transaction - the 10-13 lesson); the
    # dungeon drops his state and voids his pending ransom letters. The
    # startup audit is the crash window's net.
    try:
        from db import dungeon
        dungeon.on_death(conn, cid)
    except Exception as exc:
        print(f"[death] prisoner edge skipped: {exc}")

    # A merchant who dies while he STAYS in a town (Living Towns WP-M3, merchant_stay): what the town
    # could not pay for goes back to its origin store at once and the stay is struck. POST-COMMIT (it
    # moves coin and rewrites the econ state); asked only of a soul carrying the staying marker.
    if "Visiting" in roles:
        try:
            from db import merchant_stay
            merchant_stay.on_death(conn, cid)
        except Exception as exc:
            print(f"[death] merchant stay of {cid} skipped: {exc}")

    # Non-infant commoner death/funeral: notify cross-town/cross-county kin (capped & scoped).
    if not is_player_death and cause != "probe" and not successions:
        try:
            _kmeta = _one(conn, "MATCH (c:Character {id: $id}) RETURN coalesce(c.is_noble, false), c.dob",
                          {"id": cid})
            _kdob = _kmeta[1] if _kmeta else None
            _kage = ((died_on - (_kdob.date() if hasattr(_kdob, "date") else _kdob)).days // 365) if _kdob else 20
            from db.ages import INFANT_AGE as _INF_AGE
            if _kmeta and not bool(_kmeta[0]) and _kage >= _INF_AGE:
                from db import visits as _visits_d
                _visits_d.maybe_dispatch_kin_visit(
                    conn, "funeral", cid, pre_loc or bed_room or "", died_on.toordinal())
        except Exception as exc:
            print(f"[death] kin funeral visit skipped ({cid}): {exc}")

    # A lord's horses in a stablemaster's livery pass to his heir's claim (the stabling hands a
    # horse to the one the blob names as its owner) - post-commit, off the kill transaction.
    # (with no heir the claim lapses: stables.on_owner_death strikes the stamp). And a dead KEEPER's
    # edges to other men's horses go to the stabling's next keeper, never his heir or his corpse.
    try:
        from db import stables as _stables_d2
        _stables_d2.on_owner_death(conn, cid, heir_cid)
        _stables_d2.rehouse_livery(conn, cid)
    except Exception as exc:
        print(f"[death] livery of {cid} skipped: {exc}")
    try:
        from db import errand_journey as _ej_d2
        _ej_d2.on_owner_death(conn, cid, new_player_cid if is_player_death else heir_cid)
    except Exception as exc:
        print(f"[death] errand of {cid} skipped: {exc}")

    # A creditor's loans pass to his office's next holder or his heir, else are
    # forgiven (finance_loans) — post-commit, off the kill transaction.
    try:
        from db import finance_loans
        finance_loans.on_creditor_death(conn, cid)
    except Exception as exc:
        print(f"[loans] creditor death skipped: {exc}")
    if successions:
        try:
            from db import feudal_dues
            feudal_dues.on_succession(conn, successions, died_on.toordinal())
        except Exception as exc:
            print(f"[relief] feudal relief on succession skipped: {exc}")

    # Re-point ladies-in-waiting, companions, and squires whose mistress or
    # knight just died (household-roles spec v1) — post-commit.
    try:
        from db import household_roles
        household_roles.reassign(conn, cid)
    except Exception as exc:
        print(f"[household] role reassign on death skipped: {exc}")
    if "Household Knight" in roles:
        try:
            from db import knights as _knights
            _knights.on_death(conn, cid)
        except Exception as exc:
            print(f"[knights] death sync skipped: {exc}")
    # The spymaster's staff (C6a): a dead agent/informer is marked dead (no more stipend, no
    # errand, the owner told by courier, never omnisciently); on a player's death the surviving
    # staff passes to the heir. Post-commit, off the kill transaction.
    try:
        from db import spy_staff as _sp_death
        _sp_death.on_character_death(
            conn, cid, day=died_on.toordinal(),
            new_player_cid=new_player_cid if is_player_death else None)
    except Exception as exc:
        print(f"[spies] death sync skipped: {exc}")
    # C8 r3: a betray pay letter he held unopened must not strand the buyer's escrow (refund, plot closes).
    try:
        from db import plot_betray as _pb_death
        _pb_death.settle_held_escrows(conn, cid, int(at_minute or 0))
    except Exception as exc:
        print(f"[betray] held escrow on death skipped: {exc}")
    _hand_over_household(conn, cid, successions)

    # Keeper & Swamp Witch's Hut vacancy + unexplained-death witch inquiry / lethal maleficia hooks.
    try:
        from db import keeper_franchises as _kf_d, open_country as _oc_d, witch_pois as _wp_vac
        _structs = {}
        for _cand in (_pre_work, _pre_home, bed_room):
            if not _cand: continue
            _sid, _lr = str(_cand), _one(conn, "MATCH (l:LocationNode {id: $id}) RETURN l.type, l.name, l.blob", {"id": str(_cand)})
            if _lr and _lr[0] == "Room" and (_pr := _one(conn, "MATCH (s:LocationNode)-[:CONTAINS]->(r:LocationNode {id: $id}) WHERE s.type = 'Structure' RETURN s.id, s.type, s.name, s.blob ORDER BY s.id LIMIT 1", {"id": _sid})):
                _sid, _lr = str(_pr[0]), (_pr[1], _pr[2], _pr[3])
            if _lr and _lr[0] == "Structure" and _sid not in _structs:
                _structs[_sid] = (_lr[1], _lr[2])
        for _ksid in sorted(_structs):
            _kn, _kb = _structs[_ksid]
            _kk = _kf_d.kind_of_structure(_kb, _kn)
            if _oc_d.kind_of(_oc_d._blob(_kb), _kn) == "Swamp Witch's Hut":
                _vres = _wp_vac.handle_hut_vacancy(conn, cid, _ksid, now_min=at_minute)
                if _vres.get("vacant"):
                    _kf_d.on_keeper_vacated(conn, _ksid, "Swamp Witch's Hut", cid, died_on.toordinal())
            elif _kf_d.is_keeper_death(conn, _ksid, _kk, _kb, roles, cid, pre_work=_pre_work):
                _kf_d.on_keeper_vacated(conn, _ksid, _kk, cid, died_on.toordinal())
    except Exception as exc: print(f"[death] keeper vacancy skipped ({cid}): {exc}")
    if cause != "probe":
        try:
            from db import deeds as _deeds_w, witch_law as _wl_d
            if str(cause or "").strip().lower() in _wl_d.UNEXPLAINED_DEATHS and (_wc := next((c for _p in (death_room, pre_loc, fort_id, bed_room, _pre_home) if _p and (c := _deeds_w.county_of_place(conn, _p))), "")):
                _esc = _wl_d.maybe_escalate_lethal_maleficia(
                    conn, _wc, fort_id or "", cid, cause, died_on.toordinal(), at_minute,
                    rooms=(death_room, bed_room, pre_loc))
                if not (_esc and _esc.get("ok")):
                    _wl_d.maybe_false_accusation(conn, _wc, fort_id or "", cid, cause, died_on.toordinal(), at_minute)
        except Exception as exc: print(f"[death] witch inquiry hook skipped ({cid}): {exc}")

    # A promise that died with him (Realm Statecraft 3.1, Argon F4): the
    # player is told when it was his own or his close kin's - by the Word
    # (a servant's mouth or a letter, voiced by the model), never a banner
    # (2026-10-27). The alliance a marriage bond carried needs no hook - it
    # is derived at read time.
    if events_out is not None and betrotheds and promise_circle:
        try:
            from db import word as _word
            for bid in betrotheds:
                if cid not in promise_circle and bid not in promise_circle:
                    continue
                _word.send_word(
                    conn,
                    facts=[f"The promise of marriage between {_word.tok(cid)} and "
                           f"{_word.tok(bid)} has ended with the death of "
                           f"{_word.tok(cid)}; the two houses are no longer bound by it."],
                    subjects=[cid, bid],
                    origin_id=_word.seat_of(conn, _word._player(conn)) or "",
                    scope="auto", kind="promise_ended")
        except Exception as exc:
            print(f"[death] promise tiding skipped: {exc}")

    if is_player_death and new_player_cid:
        try:
            from db import heir as _heir_post
            post_cands = _heir_post.candidates(conn, cid) or cands
            succ_payload = {
                "state": "pending",
                "old_pid": cid,
                "old_name": name,
                "cause": cause,
                "at_minute": at_minute,
                "new_pid": new_player_cid,
                "candidates": post_cands,
            }
            try:
                from db import death_narrative as _dn_ep
                succ_payload["epitaph"] = _dn_ep.epitaph(
                    conn, cid, cause, at_minute,
                    [s.get("title_name") for s in successions
                     if s.get("title_name")])
            except Exception as exc:
                print(f"[death] succession epitaph skipped: {exc}")
            # TWO DEATHS BEFORE THE SEAT IS TAKEN UP (Argon R1): the heir died
            # in the same day pass as the lord the player actually played. The
            # screen still mourns THAT lord; only the line moves on.
            _prior = _heir_post.pending(conn)
            if _prior and _prior.get("old_pid") and _prior.get("old_pid") != cid:
                for _k in ("old_pid", "old_name", "cause", "at_minute", "epitaph"):
                    if _k in _prior:
                        succ_payload[_k] = _prior[_k]
            conn.execute(
                "MATCH (g:GameState) SET g.succession = $s",
                {"s": json.dumps(succ_payload)},
            )
            _heir_post.on_succeeded(
                conn, cid, new_player_cid, locations=locations,
                cause=cause, at_minute=at_minute, first=True)
        except Exception as exc:
            print(f"[death] player succession hand-over failed: {exc}")

    _TURNED_BACK.discard(cid)
    # No banner (2026-09-23): the lord learns of a death by a servant's mouth
    # or a letter (death_narrative.on_death -> db/word.py), or he saw it.
    return {"dead": cid, "name": name, "cause": cause, "event_id": ev_id,
            "successions": successions, "deferred": False,
            "widow": spouses[0] if spouses else None,
            "player_death": is_player_death,
            "new_player_cid": new_player_cid}


def _heir_on_record(conn, dead_cid):
    """The heir of a dead lord's top title as his death event recorded it
    (target_id of the death_* EventNode), or None."""
    rows = _rows(conn, "MATCH (e:EventNode) WHERE e.subject_id = $c "
                       "AND e.template_key STARTS WITH 'death_' "
                       "AND coalesce(e.target_id, '') <> '' "
                       "RETURN e.target_id ORDER BY e.abs_minute DESC, e.id LIMIT 1",
                 {"c": dead_cid})
    return rows[0][0] if rows else None


def repair_lost_households(conn):
    """Councils sworn to, and pages serving, a lord who is dead (or, for a
    council, alive but holding no title any more: deposed). Each such lord
    is handed over once, to the heir on record where there is one. Returns
    how many lords were handled."""
    from db import council_engine, household_roles
    done = 0
    lords = sorted(r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.council_of, '') <> '' "
              f"AND {alive('c')} RETURN DISTINCT c.council_of"))
    for lord in lords:
        row = _rows(conn, "MATCH (l:Character {id: $l}) "
                          "RETURN coalesce(l.is_dead, false), 'Player' IN l.roles",
                    {"l": lord})
        if row and not row[0][0]:
            if row[0][1] or _rows(conn, "MATCH (l:Character {id: $l})-[:HOLDS_TITLE]->"
                                        "(:TitleNode) RETURN l.id ORDER BY l.id LIMIT 1",
                                  {"l": lord}):
                continue                          # a living ruler: his council stands
            heir = None                           # deposed: released
        else:
            heir = _heir_on_record(conn, lord) if row else None
        council_engine.on_lord_gone(conn, lord, heir)
        done += 1
    masters = sorted(r[0] for r in _rows(
        conn, "MATCH (p:Character) WHERE coalesce(p.serves_cid, '') <> '' "
              f"AND {alive('p')} AND ('Page' IN p.roles OR 'Handmaid' IN p.roles) "
              "RETURN DISTINCT p.serves_cid"))
    for m in masters:
        row = _rows(conn, "MATCH (l:Character {id: $l}) RETURN coalesce(l.is_dead, false)",
                    {"l": m})
        if row and not row[0][0]:
            continue
        household_roles.pass_attendants(conn, m, _heir_on_record(conn, m) if row else None)
        done += 1
    if done:
        print(f"[station] {done} lost household(s) handed over at boot")
    return done


def _hand_over_household(conn, cid, successions):
    """The dead lord's council and page go to the heir of his TOP title
    (successions[0], highest tier first), or are released (plans/
    station-follows-title.md). POST-COMMIT: never inside the kill txn."""
    heir = successions[0]["successor_id"] if successions else None
    try:
        from db import council_engine
        council_engine.on_lord_gone(conn, cid, heir)
        for s in successions or []:
            council_engine.on_new_ruler(conn, s.get("successor_id"))
    except Exception as exc:
        print(f"[council] hand-over on death skipped: {exc}")
    # The new ruler meets the rulers around him (world-titles; only the absent edges).
    # POST-COMMIT like the rest of this hand-over; never raises.
    try:
        from db import ruler_circle
        ruler_circle.meet(conn, cids=[s.get("successor_id") for s in successions or []
                                      if s.get("successor_id")])
    except Exception as exc:
        print(f"[death] ruler meetings skipped: {exc}")
    try:
        from db import household_roles
        household_roles.pass_attendants(conn, cid, heir)
    except Exception as exc:
        print(f"[household] attendant hand-over on death skipped: {exc}")


# ---------------------------------------------------------------------------
# Startup audit — crash-window repairs. Runs BEFORE ensure_rulers so a title
# held by a corpse passes to the heir rather than to a procedural usurper.
# ---------------------------------------------------------------------------

def startup_audit(conn):
    ensure_schema(conn)
    counts = {"successions": 0, "presence": 0, "heirs": 0, "widows": 0,
              "blobs": 0, "pending": 0}

    # A. Dead but still holding a title.
    dead_holders = _rows(
        conn,
        "MATCH (c:Character)-[:HOLDS_TITLE]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) RETURN DISTINCT c.id, "
        "coalesce(c.died_minute, 0)")
    for cid, died_minute in dead_holders:
        conn.execute("BEGIN TRANSACTION")
        try:
            succ = resolve_succession(conn, cid, died_minute or _now_abs(conn))
            conn.execute("COMMIT")
            counts["successions"] += len(succ)
        except Exception as exc:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            print(f"[death] audit succession failed ({cid}): {exc}")
            continue
        _hand_over_household(conn, cid, succ)

    # B. Dead with presence edges (would resurrect through home-anchoring).
    for table in ("LOCATED_IN", "SLEEPS_AT"):
        for cid, in _rows(conn,
                          f"MATCH (c:Character)-[r:{table}]->(:LocationNode) "
                          "WHERE coalesce(c.is_dead, false) "
                          "RETURN DISTINCT c.id"):
            conn.execute(
                f"MATCH (c:Character {{id: $id}})-[r:{table}]->(:LocationNode) "
                "DELETE r", {"id": cid})
            counts["presence"] += 1

    # C. Dead standing in a line of succession.
    stale_heirs = _rows(
        conn,
        "MATCH (c:Character)-[r:HEIR_TO]->(t:TitleNode) "
        "WHERE coalesce(c.is_dead, false) RETURN DISTINCT c.id, t.id")
    for cid, tid in stale_heirs:
        conn.execute(
            "MATCH (c:Character {id: $id})-[r:HEIR_TO]->(t:TitleNode {id: $tid}) "
            "DELETE r", {"id": cid, "tid": tid})
    for tid in sorted({t for _c, t in stale_heirs}):
        refresh_heirs(conn, tid)
        counts["heirs"] += 1

    # D. Dead still married.
    for cid, sid in _rows(
            conn,
            "MATCH (c:Character)-[:MARRIED_TO]-(s:Character) "
            "WHERE coalesce(c.is_dead, false) AND NOT coalesce(s.is_dead, false) "
            "RETURN DISTINCT c.id, s.id"):
        for a, b in ((cid, sid), (sid, cid)):
            conn.execute("MATCH (a:Character {id: $a})-[r:MARRIED_TO]->"
                         "(b:Character {id: $b}) DELETE r", {"a": a, "b": b})
        if not _one(conn, "MATCH (s:Character {id: $s})-[r:WIDOW_OF]->"
                          "(c:Character {id: $c}) RETURN r LIMIT 1",
                    {"s": sid, "c": cid}):
            conn.execute("MATCH (s:Character {id: $s}), (c:Character {id: $c}) "
                         "CREATE (s)-[:WIDOW_OF]->(c)", {"s": sid, "c": cid})
        counts["widows"] += 1

    # D2. Dead still keeping (or kept as) concubines, or still betrothed —
    # a crash between mark and cleanup leaves these dangling (religion M7).
    try:
        for kid, cid in _rows(
                conn,
                "MATCH (k:Character)-[:CONCUBINE_OF]->(c:Character) "
                "WHERE coalesce(c.is_dead, false) "
                "AND NOT coalesce(k.is_dead, false) "
                "RETURN DISTINCT k.id, c.id"):
            conn.execute("MATCH (k:Character {id: $k})-[r:CONCUBINE_OF]->"
                         "(c:Character {id: $c}) DELETE r",
                         {"k": kid, "c": cid})
            if not _one(conn, "MATCH (s:Character {id: $s})-[r:WIDOW_OF]->"
                              "(c:Character {id: $c}) RETURN r LIMIT 1",
                        {"s": kid, "c": cid}):
                conn.execute("MATCH (s:Character {id: $s}), "
                             "(c:Character {id: $c}) "
                             "CREATE (s)-[:WIDOW_OF]->(c)",
                             {"s": kid, "c": cid})
            counts["widows"] += 1
        conn.execute("MATCH (k:Character)-[r:CONCUBINE_OF]->(:Character) "
                     "WHERE coalesce(k.is_dead, false) DELETE r")
        conn.execute("MATCH (a:Character)-[r:BETROTHED_TO]->(b:Character) "
                     "WHERE coalesce(a.is_dead, false) "
                     "OR coalesce(b.is_dead, false) DELETE r")
    except Exception:
        pass  # tables appear with religion_mechanics.ensure_schema

    # D3. Dead still held (D1, Realm Statecraft 2.4): a crash between the
    # kill's commit and its post-commit edge delete. No transaction here.
    try:
        held_dead = sorted({r[0] for r in _rows(
            conn, "MATCH (c:Character)-[p:PRISONER_OF]->(:TitleNode) "
                  "WHERE coalesce(c.is_dead, false) RETURN c.id")})
        if held_dead:
            from db import dungeon
            for cid in held_dead:
                dungeon.on_death(conn, cid)
            counts["prisoners"] = len(held_dead)
    except Exception:
        pass  # PRISONER_OF appears with war_engine.ensure_schema

    # E. Dead riding in journey/visit blobs — scan the blobs once, scrub
    #    only actual matches (corpse count grows forever; blobs stay small).
    dead = {r[0] for r in _rows(
        conn, "MATCH (c:Character) WHERE coalesce(c.is_dead, false) RETURN c.id")}
    if dead:
        riders = set()
        for j in _load_blob(conn, "journeys"):
            party = j.get("party") or {}
            v = j.get("visit") or {}
            riders.add(j.get("char_id"))
            riders.add(party.get("leader"))
            for key in ("companions", "guards", "wounded"):
                riders.update(party.get(key) or [])
                riders.update(v.get(key) or [])
        for v in _load_blob(conn, "noble_visits"):
            riders.add(v.get("leader"))
            for key in ("companions", "guards"):
                riders.update(v.get(key) or [])
            riders.update((v.get("home_locs") or {}).keys())
        for cid in sorted(dead & riders):
            _scrub_journeys(conn, cid)
            _scrub_visits(conn, cid)
            counts["blobs"] += 1

    # F. Deaths deferred past a shutdown land now (no parley at boot).
    counts["pending"] = process_pending_deaths(conn)

    # G. Councils and pages left serving a lord who is gone (worlds from
    #    before the hand-over existed, 2026-10-19). Idempotent.
    try:
        counts["households"] = repair_lost_households(conn)
    except Exception as exc:
        print(f"[station] household repair skipped: {exc}")

    if any(counts.values()):
        print("[death] startup audit: " +
              ", ".join(f"{k}={v}" for k, v in counts.items() if v))
    return counts
