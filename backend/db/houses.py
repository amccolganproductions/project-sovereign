"""A noble's HOUSE: the one door for "which house is this soul of".

`Character.dynasty` is the house, for NOBLES and for the titled. It was not
always true (heraldry plan P1a, 2026-10-19):

  - the Turn-0 court's COMMONERS carry their peasant surname in it
    (population_engine), so a non-empty dynasty is not a house;
  - every ruler, consort and noble child generate_rulers minted came through
    insert_placeholder_char with dynasty '' - his house lived only in his name
    ("Count Baldwin of Fenwick").

So the column is now stamped at the mint (placeholder_generator derives it
from the name for a noble when the caller passes none), backfilled once on an
older world (the `houses` migration doctor), and founded for a lowborn man the
moment a title passes to him (titles.transfer). Readers ask `house_of_row`;
nothing new parses a house out of a name on its own.

The house keeps its particle: "de Valerius", "of Oakhaven". A wizard house
typed bare ("Ravenscar") stays bare. The other name parsers in the codebase
(generate_rulers._house_of, lifecycle's _house, memory_gen._house_fallback)
strip the particle for their own seat/prose matching and are left as they are.
"""

PARTICLES = (" de ", " of ")


def house_from_name(name):
    """'Baldwin de Valerius' -> 'de Valerius'; 'Edith of Oakhaven' ->
    'of Oakhaven'; '' when the name names no house. The LAST particle wins
    ('Hugh of Ely de Lacy' -> 'de Lacy'). A lowercase tail is a description,
    not a place ("Edith of the Hall"), and names no house."""
    name = (name or "").strip()
    best = -1
    for sep in PARTICLES:
        i = name.rfind(sep)
        if i > best:
            best, hit = i, sep
    if best < 0:
        return ""
    tail = name[best + len(hit):].strip()
    if not tail or not tail[0].isupper():
        return ""
    return f"{hit.strip()} {tail}"


def house_of_row(dynasty, name, is_noble, titled=False):
    """The soul's house, or '' for a soul who has none. Only a noble or a
    titled soul has one - a commoner's surname is not a house."""
    if not (is_noble or titled):
        return ""
    return (dynasty or "").strip() or house_from_name(name)


def house_of_place(place):
    """The house a man founds when he takes a seat with none of his own."""
    place = (place or "").strip()
    return f"of {place}" if place else ""


def household_house(name, roles):
    """A household noble's house, as household_generator._member_house mints
    it, read back from an older world's row: a household knight ("Sir X of
    <the keep's place>") and a lady-in-waiting have none - the keep's name is
    not the lord's house, and they must not bear his arms; another courtier is
    of the house after his first name ("Aldric MacAlpin"). None for anyone
    outside a household (the name decides)."""
    if "Household" not in roles:
        return None
    if "Household Knight" in roles or "Lady-in-waiting" in roles:
        return ""
    return name.split(" ", 1)[1] if " " in (name or "") else ""


def backfill(conn):
    """Stamp `dynasty` on every noble (living or dead) who has none, from his
    name. Idempotent; never touches a commoner or a soul already housed; no
    transaction (each SET auto-commits). Returns the number stamped."""
    res = conn.execute(
        "MATCH (c:Character) WHERE coalesce(c.is_noble, false) = true "
        "AND coalesce(c.dynasty, '') = '' RETURN c.id, c.name, c.roles ORDER BY c.id")
    rows = []
    while res.has_next():
        rows.append(res.get_next())
    n = 0
    for cid, name, roles in rows:
        house = household_house(name, roles or [])
        if house is None:
            house = house_from_name(name)
        if house:
            conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d",
                         {"id": cid, "d": house})
            n += 1
    return n


def _founded(dynasty):
    """A house-shaped dynasty ("of X", "de X", "Miller of X") rather than a
    bare commoner's surname."""
    d = f" {dynasty.strip()}"
    return any(p in d for p in PARTICLES)


def _taken(conn, house, cid):
    """Is `house` already some other soul's house (living or dead)?"""
    res = conn.execute("MATCH (c:Character) WHERE c.dynasty = $d AND c.id <> $id "
                       "RETURN c.id ORDER BY c.id LIMIT 1", {"d": house, "id": cid})
    return res.has_next()


def found_for_title(conn, cid, title_name):
    """A man who takes a title with no house of his own founds one, "of" the
    title's place. Safe inside the caller's transaction: plain statements, no
    try (a caught failure would abort the open transaction), a short string.
    Returns the house he now has ('' only for a missing soul)."""
    res = conn.execute("MATCH (c:Character {id: $id}) "
                       "RETURN coalesce(c.dynasty, ''), c.name, "
                       "coalesce(c.is_noble, false)", {"id": cid})
    if not res.has_next():
        return ""
    dynasty, name, noble = res.get_next()
    # A noble's dynasty is his house; so is a house he founded at an earlier
    # title (a second title never renames him).
    if dynasty and (noble or _founded(dynasty)):
        return dynasty
    # A noble with no dynasty whose name names a house keeps that house (he
    # is of it, unstamped). Anyone else FOUNDS one at the seat - and a founded
    # house never joins a family already there: "of <place>" taken (the
    # dispossessed line), he is "<surname> of <place>"; that taken too (an
    # unrelated namesake founded it), "<first> <surname> of <place>".
    own = house_from_name(name) if noble else ""
    if own:
        house = own
    else:
        from db.generate_rulers import _clean_place
        seat = house_of_place(_clean_place(title_name or ""))
        # His name's own "of/de <place>" is where he is from, not a surname.
        base = (name or "")
        for sep in PARTICLES:
            base = base.split(sep, 1)[0]
        words = [w for w in base.split() if w[:1].isupper()]
        surname = (dynasty or "").strip() or (words[-1] if len(words) > 1 else "")
        first = words[0] if words else ""
        house = seat
        for cand in (seat, f"{surname} {seat}" if surname else "",
                     f"{first} {surname} {seat}" if surname and first else "",
                     f"{first} {seat}" if first and not surname else ""):
            if cand:
                house = cand
                if not _taken(conn, cand, cid):
                    break
    if house and house != dynasty:
        conn.execute("MATCH (c:Character {id: $id}) SET c.dynasty = $d",
                     {"id": cid, "d": house})
    return house or dynasty
