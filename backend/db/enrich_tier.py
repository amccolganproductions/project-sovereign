"""WHO gets a written soul, and WHEN.

Enrichment used to be decided by which list a soul happened to fall into at
world-gen: `realm.characters` was enriched, everyone else was thin, and no
lane ever revisited the split. That made the choice invisible (a one-line
comprehension deep inside run_pipeline) and expensive — a Turn-0 world paid
the LLM for the LIEGE's whole household and court, souls the player may never
stand in a room with, while the intro pass (`_mark_lord_intro`) had already
decided they share no memory with the lord.

The tier is now a FACT ABOUT THE SOUL, written on the node:

  0 TIER_EAGER    — written during world-gen, before the player draws breath.
                    The player, their blood, their own sworn council, and the
                    liege himself: everyone the intro actually draws.
  1 TIER_APPROACH — generated whole (kin edges, faith, seat, traits, body) but
                    left thin, and written in ONE BATCH when the player nears
                    their roof. Liege's kin and court, every other ruler's
                    family and council.
  2 TIER_SPEECH   — written when somebody actually speaks to them. Householders,
                    shop staff, castle servants — the long tail.

Nothing here talks to the database or the LLM; it is the rule alone, so both
the generator (in-memory Character objects) and the runtime (graph rows) can
ask the same question and get the same answer.
"""

TIER_EAGER = 0
TIER_APPROACH = 1
TIER_SPEECH = 2

TIER_NAMES = {TIER_EAGER: "eager", TIER_APPROACH: "approach", TIER_SPEECH: "speech"}

# Roles that mark a soul as somebody's sworn officer rather than their servant.
# A court is warmed with its ruler; a scullion waits to be spoken to.
COURT_ROLES = frozenset({
    "Chancellor", "Marshal", "Steward", "Spymaster", "Ruler", "Consort",
    "Heir", "Liege", "Player", "Captain of the Guard", "Physician",
    "Master of Hounds", "Food Taster", "Jester", "Antiquarian", "Executioner",
    "Astrologer", "Court Musician", "Master of Swans", "Cupbearer",
})


def tier_for_entry(entry, player_id):
    """World-gen's rule, over a `realm.characters` entry.

    TIER_EAGER is deliberately narrow: it is exactly the cast the intro draws
    and the cast `_mark_lord_intro` writes shared lord-memories for. Widening
    it costs an LLM batch per two souls at genesis; narrowing it costs nothing
    but a warm-up the first time the player walks into that hall.
    """
    char = entry.get("char")
    if char is None:
        return TIER_APPROACH
    # The gen-dead are FINISHED. They never had a sheet and never will — they
    # exist as lineage and a family-tree entry. Calling them eager keeps them
    # exactly as they have always been injected (not placeholders, empty
    # prose), so no lane starts trying to enrich a man dead before the story.
    if getattr(char, "gen_dead", False):
        return TIER_EAGER
    role = entry.get("role")
    if role in ("Player", "Liege"):
        return TIER_EAGER
    # The player's own blood — parents, siblings, spouse, children, concubines.
    relative_to = entry.get("relative_to")
    if relative_to is not None and getattr(relative_to, "id", None) == player_id:
        return TIER_EAGER
    # The player's own sworn council (the liege keeps his own court, and his
    # chancellor holds no shared memory with the lord — see _mark_lord_intro).
    if getattr(char, "council_of", None) == player_id:
        return TIER_EAGER
    return TIER_APPROACH


def tier_for_roles(roles, is_noble=False, has_title=False):
    """The runtime's rule, over a graph row. Used when a soul was minted after
    genesis (a ruler crowned by ensure_rulers, a hire from the drama engine)
    and nobody stamped a tier on them."""
    blob = {str(r) for r in (roles or [])}
    if has_title or blob & COURT_ROLES:
        return TIER_APPROACH
    if is_noble:
        return TIER_APPROACH
    return TIER_SPEECH


def injected_thin(tier, *, enrich_attempted, is_player, has_prose):
    """Does this soul go into the ledger THIN? The whole rule, in one place,
    so it can be tested without generating a world.

    Two ways to be thin at injection:

      1. World-gen never sent them (tier is not EAGER) — the liege's household
         and court, written when the player nears their roof.

      2. World-gen DID send them and the model wrote them no sheet. The batch
         salvages by id — it applies every soul the model returned even when
         the COUNT is wrong, which is right — but it also applies a PARTIAL
         object: a soul can come back with a secret and two memories and no
         personality_description at all, be logged "Batch Enriched", and be
         injected non-placeholder with an empty sheet. Nothing anywhere
         re-enriches a soul who is not a placeholder, so that emptiness was
         PERMANENT and the parley prompt quoted the blank as the person.
         (Measured: the lord's own five-year-old sister — `Goals: []`, no
         prose, marked written.) Leaving them thin costs one lazy-door call at
         first contact and gives them a real sheet.

    The PLAYER is never thinned: a placeholder lord is filtered out of his own
    hall by fetch_characters. Souls the pass never attempted — the gen-dead,
    and the shadow cast minted afterwards — are not its business.
    """
    if tier != TIER_EAGER:
        return True
    return bool(enrich_attempted) and not is_player and not has_prose


def ensure_column(conn):
    """Lazy column, the established pattern (physique, serves_cid). Old worlds
    heal on first boot; every soul in them defaults to TIER_SPEECH, which is
    exactly right — they were already thin and already only enriched on being
    spoken to."""
    try:
        conn.execute(
            f"ALTER TABLE Character ADD enrich_tier INT64 DEFAULT {TIER_SPEECH}")
        return True
    except Exception:
        return False  # already there, or a probe world with no Character table
