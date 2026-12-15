"""The age and opinion floors a lover bond must clear.

These two integers live in their OWN module, dependency-free, for one reason:
`player_api.character_dossier` needs LOVER_MIN_AGE to decide whether to draw an
attraction bar, and it used to reach into db.population_engine for it. That
module is the world-gen engine — importing it pulls db.map_generator ->
scipy.stats -> scipy.sparse.csgraph, and the GAME server imports it nowhere
else. So the FIRST dossier of every fresh backend process paid a cold scipy
import (40.3s measured on 2026-08-01, wraithmoorwold), and every other dossier
in flight blocked behind Python's per-module import lock waiting for it. A new
game restarts the backend and the intro slideshow is the first thing that opens
dossiers, so it landed there every single time.

population_engine re-exports both names, so its own callers (and the probes)
are unaffected.
"""

# Of age on BOTH sides — attraction alone once made under-age pairings.
LOVER_MIN_AGE = __import__("db.ages", fromlist=["ROMANCE_MIN"]).ROMANCE_MIN
# ...and not past forgiving.
LOVER_MIN_OPINION = -20

# TWO NPCs BECOME LOVERS AT THE FORGE when one is strongly drawn and the other
# at least warmly (user, 2026-09-30: "For NPCs, I do like the idea of relaxing
# the bar one way. Let's say 80 one way, 40 the other."). The lord's own lover
# rule is untouched — `lover_half_eligible` (80) still governs him.
NPC_LOVER_STRONG = 80
NPC_LOVER_WEAK = 40


def npc_lover_pair_ok(a, b, attr_a_to_b, attr_b_to_a, op_a_to_b, op_b_to_a):
    """THE forge's NPC-to-NPC lover rule, one pair, both directions at once:
    both of age (LOVER_MIN_AGE), neither past forgiving (opinion >=
    LOVER_MIN_OPINION both ways), and attraction >= NPC_LOVER_STRONG on at
    least one side and >= NPC_LOVER_WEAK on the other. Nothing else — the met
    gate, the per-soul cap and the draw stay in the pass that calls it."""
    if (getattr(a, "age", 0) or 0) < LOVER_MIN_AGE or (getattr(b, "age", 0) or 0) < LOVER_MIN_AGE:
        return False
    if op_a_to_b < LOVER_MIN_OPINION or op_b_to_a < LOVER_MIN_OPINION:
        return False
    return (max(attr_a_to_b, attr_b_to_a) >= NPC_LOVER_STRONG
            and min(attr_a_to_b, attr_b_to_a) >= NPC_LOVER_WEAK)


def _is_married(conn, cid):
    """True if this soul holds any MARRIED_TO edge, in either direction.

    Deliberately NOT a correlated EXISTS{} — Kuzu answers those differently on
    different worlds (AGENTS.md, Kuzu law 1). One plain undirected match per
    endpoint, the logic done in Python.
    """
    if not cid:
        return False
    try:
        res = conn.execute(
            "MATCH (c:Character {id: $id})-[:MARRIED_TO]-(s:Character) "
            "RETURN s.id LIMIT 1",
            {"id": cid})
        return bool(res.has_next())
    except Exception:
        # A world without the MARRIED_TO table cannot hold a marriage: an
        # unanswerable question is not a secret.
        return False


def lover_is_open(conn, a_id, b_id):
    """Is this lover bond an OPEN courtship rather than a secret affair?

    Open iff NEITHER endpoint is married to anyone. The moment either party has
    a spouse — each other's or somebody else's — the bond is an affair, and the
    prose that names it must say so.

    Kept dependency-free: this module is imported on the dossier path and must
    never pull scipy in behind it (see the module docstring).
    """
    if not a_id or not b_id:
        return False
    # A CONCUBINE AND HER PATRON are no secret (bf1107 C-KIN-2, user 11-07):
    # concubinage is a recognised union of his household, his marriage
    # notwithstanding - she was told 'a deep, secret romantic intimacy' and
    # played a frightened mistress.
    if is_concubinage(conn, a_id, b_id):
        return True
    return not _is_married(conn, a_id) and not _is_married(conn, b_id)


def is_concubinage(conn, a_id, b_id):
    """True when either of the two is the other's concubine (CONCUBINE_OF,
    concubine -> patron). Fail-soft: a world without the table holds none."""
    if not a_id or not b_id:
        return False
    try:
        res = conn.execute(
            "MATCH (a:Character {id: $a})-[:CONCUBINE_OF]-(b:Character {id: $b}) "
            "RETURN b.id LIMIT 1",
            {"a": a_id, "b": b_id})
        return bool(res.has_next())
    except Exception:
        return False
