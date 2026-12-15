"""
Jealousy (phase J1) - the hidden DISPOSITION, one number per soul.

`Character.jealousy` is 0..100, never shown as a number, and -1 means "not yet
dealt" (an old row, or a child). THE ONE FRONT DOOR is `jealousy_of(conn, cid)`:
a dealt value (>= 0) as stored; else it is dealt ONCE from the soul's visible
traits plus a crc32-keyed die (never `random`: esteem_probe pins random.seed)
and written back. Dealing is LAZY for everyone, children included: the first
read deals it with the traits the soul then has (the same shape as
soul.ensure_values dealing outlook), so there is no second place a child's
disposition is rolled. `deal(cid, traits)` is the pure formula, so world-gen
(which has no connection) reads the SAME number the front door will later store.

It is FIXED but for rare extreme SCARS (`scar`): everything day to day is heat,
which is read elsewhere, never stored here.

It complements esteem and never changes what esteem judges: it is only a dial
on esteem's envy flag (virtues._lean / generator.esteem_core: how readily the
reproach fires; virtues deepen: how hard it bites over time).
"""
import random
import zlib

NOT_DEALT = -1
DEFAULT = 50

# Trait shifts on the base 50. Sizes: the temperament that is ABOUT guarding
# what one has (Paranoid) moves it most; vanity (Arrogant) a little less; the
# traits that quiet it (Trusting, Content) as much as Paranoid raises it, and
# Humble a little less. Two opposed traits (Paranoid + Trusting) cancel to
# about nothing, as a soul pulled both ways should.
TRAIT_SHIFT = {
    "Paranoid": 15,
    "Arrogant": 10,
    "Trusting": -12,
    "Content": -12,
    "Humble": -10,
}
DIE = 12      # the keyed die: -12..+12, so traits tilt a soul, never fix it

# Scar scaling by temperament.
FORGIVING_X = 0.5
VENGEFUL_X = 1.5

# band_word edges (even 20-point bands; an unmarked soul at 50 is "watchful").
_BANDS = ((20, "easy-hearted"), (40, "steady"), (60, "watchful"),
          (80, "possessive"))
_TOP = "consumed"


def _clamp(v):
    return max(0, min(100, int(v)))


def deal(cid, visible_traits):
    """The pure dealing formula: 50 + trait shifts + a crc32-keyed die."""
    d = DEFAULT + sum(TRAIT_SHIFT.get(t, 0) for t in set(visible_traits or ()))
    rng = random.Random(zlib.crc32(f"jealousy:{cid}".encode()))
    d += rng.randint(-DIE, DIE)
    return _clamp(d)


def _has_column(conn):
    from db.outfit_store import has_column
    return has_column(conn, "Character", "jealousy")


def jealousy_of(conn, cid, write=True):
    """THE front door: this soul's disposition 0..100. A stored value (>= 0) as
    is; else dealt once and (with write=True) stored. A reader connection that
    must not write passes write=False and gets the same deterministic value.
    Never raises: 50 when the column or the soul is absent."""
    try:
        if not cid or not _has_column(conn):
            return DEFAULT
        r = conn.execute(
            "MATCH (c:Character {id: $c}) RETURN coalesce(c.jealousy, -1), "
            "c.visible_traits", {"c": cid})
        if not r.has_next():
            return DEFAULT
        cur, vis = r.get_next()
        if cur is not None and int(cur) >= 0:
            return int(cur)
        d = deal(cid, vis)
        if write:
            conn.execute("MATCH (c:Character {id: $c}) SET c.jealousy = $j",
                         {"c": cid, "j": d})
        return d
    except Exception:
        return DEFAULT


def band_word(d):
    """The feeling-band word for a disposition (UI only, to one who knows the
    soul well; never the number)."""
    d = DEFAULT if d is None else int(d)
    for edge, word in _BANDS:
        if d < edge:
            return word
    return _TOP


def scar(conn, cid, amount, why=""):
    """Move the disposition by an extreme event (J2 calls this from the
    evidence events). Forgiving x0.5, Vengeful x1.5 on the size of the move
    (never rounded to nothing); clamped 0..100. A positive scar never leaves
    the soul below where they were. Returns the new value."""
    try:
        before = jealousy_of(conn, cid)
        if not amount:
            return before
        r = conn.execute("MATCH (c:Character {id: $c}) RETURN c.visible_traits",
                         {"c": cid})
        vis = set((r.get_next()[0] if r.has_next() else None) or [])
        x = 1.0
        if "Forgiving" in vis:
            x *= FORGIVING_X
        if "Vengeful" in vis:
            x *= VENGEFUL_X
        mag = max(1, int(round(abs(amount) * x)))
        delta = mag if amount > 0 else -mag
        after = _clamp(before + delta)
        if amount > 0:
            after = max(after, before)
        if after != before:
            conn.execute("MATCH (c:Character {id: $c}) SET c.jealousy = $j",
                         {"c": cid, "j": after})
            try:
                print(f"[jealousy] {cid} {before} -> {after} ({why})")
            except Exception:
                pass
        return after
    except Exception as e:
        print(f"[jealousy] scar skipped for {cid}: {e}")
        return DEFAULT
