"""d100 challenge rolls — the anti-sycophancy dice.

When someone ATTEMPTS something with real stakes (average difficulty or higher),
the server rolls a d100 modified by the character's traits, relationships, and
stats, and the dialogue model is handed a fixed OUTCOME to perform — it can never
choose success, so it cannot sycophantically hand the player (or another NPC) a
win they did not earn.

Self-contained (raw Cypher, a local copy of the drama engine's `h01` keyed
hash) so it can be called from the /api/chat, /api/banter, and idle-engine paths
without an import cycle. Pure Python, no LLM, instant.

Outcome bands, by how far the (roll + modifiers) total falls SHORT of the DC:
    margin <= 0   -> SUCCESS
    1..10         -> PARTIAL SUCCESS   (works, but imperfect / at a cost)
    11..20        -> PARTIAL FAILURE   (fails, but not cleanly)
    > 20          -> FULL FAILURE
"""
import zlib

# --- dice -----------------------------------------------------------------
def h01(key):
    """Deterministic 0..1 from a string key (a local copy of the drama engine's
    dice, so this module imports nothing from the app)."""
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


def d100(key):
    """A stable d100 (1..100) for an attempt key."""
    return int(h01(key) * 100) + 1


# --- difficulty -----------------------------------------------------------
DC_BY_TIER = {
    "trivial": 15, "easy": 30,          # (gated out before we roll, but tolerated)
    "average": 50, "hard": 65,
    "very_hard": 80, "nigh_impossible": 92,
}
ROLL_TIERS = ("average", "hard", "very_hard", "nigh_impossible")
# Full ladder, lowest to highest — the re-roll gate compares stakes on it.
TIER_ORDER = ("trivial", "easy", "average", "hard", "very_hard",
              "nigh_impossible")
# A soul this age or younger is a CHILD in the eyes of every social system
# (the romance evaluator's own line: generator.py age < 16).
CHILD_AGE_MAX = 15


def should_roll(tier):
    return (tier or "").lower() in ROLL_TIERS


# --- the player's stake (deed channel A3, user decision 2026-09-27) ------
# An attempt is a CHIP the player arms, and the player PICKS THE STAKE. No
# LLM decides whether an attempt happened or how hard it is: the stake names
# the tier, and the tier's DC then meets the same relationship / trait / rank
# / condition modifiers every roll has always carried (roll_challenge below).
#
# The four stakes of the contract, onto the existing ladder. `easy` is below
# ROLL_TIERS on purpose — the old referee's "not worth dice" floor — but an
# ARMED attempt rolls whatever its tier (roll_challenge never consults
# should_roll), so a small ask is diced at DC 30 rather than waved through.
# `very_hard` is deliberately unused by the stakes: "grave" is the ladder's
# top, as the user asked.
STAKE_TIERS = {
    "small": "easy",              # a small ask
    "favour": "average",          # a real favour
    "against": "hard",            # against their own interest
    "grave": "nigh_impossible",   # a grave ask
}

# A deed of the body is diced on how hard the DEED is, and what it is FOR
# decides what the world does with a success (parley_turn._settle_violence):
#   blow  — a blow: stress and the staged impact, nothing more
#   wound — to wound: the grave-wound branch (health, fright, Wounded card),
#           never a death — `lethal` stays False, so crime_actions.murder is
#           never reached
#   kill  — to kill: lethal; a full success goes through the one death gate
# The contract's four generic stakes are accepted too, so a client that sends
# them for violence still lands somewhere honest.
VIOLENCE_STAKES = {
    "blow":  {"tier": "average",   "lethal": False, "wound": False},
    "wound": {"tier": "hard",      "lethal": False, "wound": True},
    "kill":  {"tier": "very_hard", "lethal": True,  "wound": True},
}
_VIOLENCE_ALIASES = {"small": "blow", "favour": "blow",
                     "against": "wound", "grave": "kill"}

# THE BITE (vampires R8): a vampire's teeth at a throat, diced like a deed
# of the body (might, and the same read of WHO is bitten and how they lie —
# _mod_violence). The stake is what the biter means to TAKE, and it decides
# what crime_actions.bite is asked for on a success (parley_turn.
# _settle_bite):
#   drain — drink, and let them live
#   turn  — make them a vampire
#   kill  — drink them dry (crime_actions.bite -> murder, the one death gate)
# Only a vampire may make it (parley_turn refuses anyone else). No generic
# stake aliases: a bite is never "a small ask".
BITE_STAKES = {
    "drain": {"tier": "average",   "lethal": False},
    "turn":  {"tier": "hard",      "lethal": False},
    "kill":  {"tier": "hard",      "lethal": True},
}
# What the bite reads beyond the violence table. A soul already in the
# biter's arms (a hold the two share) bares its throat without a struggle;
# a vampire's own body is harder to master.
BITE_MODS = {
    "held_close": 20,       # the target shares a hold with the biter
    "vampire_target": -25,  # the target is a vampire too
    "desperate_grip": 5,    # vampire hunting at night or parched/ravenous
}


SILENCE_CTYPES = ("persuasion", "bribery", "intimidation")
INFO_CTYPES = ("extraction", "bribery", "intimidation")   # cases C6a
HUSH_HOW_BY_CTYPE = {
    "persuasion": "asked",
    "bribery": "paid",
    "intimidation": "threatened",
}


def silence_tier(severity):
    """Tier for the 'silence' (hush) stake by the deed's severity:
    < 4 'easy', 4-6 'average', 7-8 'hard', >= 9 'nigh_impossible'."""
    s = int(severity or 0)
    if s < 4:
        return "easy"
    if s <= 6:
        return "average"
    if s <= 8:
        return "hard"
    return "nigh_impossible"


def attempt_verdict(ctype, stake, severity=None):
    """The verdict an ARMED attempt carries, decided by the player's stake
    and nothing else: {is_attempt, ctype, tier, lethal, wound, stake} — the
    same keys the retired referee's verdict had, so everything downstream
    (the held verdict, the dice, _settle_violence, escrow) reads it
    unchanged. None when the ctype or the stake is not one we know."""
    ctype = str(ctype or "").strip().lower()
    stake = str(stake or "").strip().lower()
    if ctype not in CHALLENGE_RULES:
        return None
    if ctype == "violence":
        key = _VIOLENCE_ALIASES.get(stake, stake)
        row = VIOLENCE_STAKES.get(key)
        if row is None:
            return None
        return {"is_attempt": True, "ctype": ctype, "tier": row["tier"],
                "lethal": row["lethal"], "wound": row["wound"], "stake": key}
    if ctype == "bite":
        row = BITE_STAKES.get(stake)
        if row is None:
            return None
        return {"is_attempt": True, "ctype": ctype, "tier": row["tier"],
                "lethal": row["lethal"], "wound": False, "stake": stake}
    if stake == "silence":
        if ctype not in SILENCE_CTYPES:
            return None
        tier = silence_tier(4 if severity is None else severity)
        return {"is_attempt": True, "ctype": ctype, "tier": tier,
                "lethal": False, "wound": False, "stake": stake}
    if stake == "info":
        # cases C6a: pry / bribe / threaten FOR what they know. The tier is
        # FIXED at the favour tier: reading whether the soul holds anything
        # would make the roll an oracle on what he knows.
        if ctype not in INFO_CTYPES:
            return None
        return {"is_attempt": True, "ctype": ctype,
                "tier": STAKE_TIERS["favour"],
                "lethal": False, "wound": False, "stake": stake}
    tier = STAKE_TIERS.get(stake)
    if tier is None:
        return None
    return {"is_attempt": True, "ctype": ctype, "tier": tier,
            "lethal": False, "wound": False, "stake": stake}


# PROMPT TEXT — orchestrator owns wording
def stake_clause(ctype, stake, line=""):
    """The stake the player put on the attempt, said to the soul beside the
    outcome, so a success is only as large as what was ASKED: underselling an
    outrageous ask buys only a small yes."""
    stake = str(stake or "").strip().lower()
    if not stake:
        return ""
    if str(ctype or "").lower() == "violence":
        what = {"blow": "a blow, no more",
                "wound": "to wound, not to kill",
                "kill": "to kill"}.get(stake, stake)
        return f" What was meant by it: {what}."
    if str(ctype or "").lower() == "bite":
        # ORCHESTRATOR TEXT — placeholder (BITE_STAKE_WORDS below).
        return BITE_STAKE_CLAUSE.format(what=BITE_STAKE_WORDS.get(stake,
                                                                  stake))
    if stake == "silence":
        what = f"that they keep what they know of {line} to themselves"
    elif stake == "info":       # cases C6a: pry / bribe / threaten FOR what they know of a matter or a soul
        what = f"that you tell what you know of {line}"
    else:
        what = {"small": "a small ask",
                "favour": "a real favour",
                "against": "something against your own interest",
                "grave": "a grave ask"}.get(stake, stake)
    # The measure of the ask is the player's own claim (user, 2026-09-27): a
    # yes is only ever as large as what was put, so underselling an outrageous
    # ask buys a small yes — the soul still hears the actual words.
    return (f" What was put to you was {what}. Whatever you grant is no "
            "larger than that: if the words reach for more, you give only "
            "as much as was truly asked, and your speech says where you stop.")


def tier_rank(tier):
    """Position on the difficulty ladder; unknown words read as average."""
    t = (tier or "").lower()
    return TIER_ORDER.index(t) if t in TIER_ORDER else TIER_ORDER.index("average")


# --- helpers --------------------------------------------------------------
def _traits(char):
    return " ".join(str(t).lower() for t in
                    ((char.get("visible_traits") or [])
                     + (char.get("hidden_traits") or [])
                     + (char.get("physical_traits") or [])))


def _has(char, *needles):
    blob = _traits(char)
    return any(n.lower() in blob for n in needles)


_REL_EDGES = (
    ("opinion", "OPINION_OF"), ("trust", "TRUST_OF"),
    ("fear", "FEAR_OF"), ("attraction", "ATTRACTION_TO"),
)
_REL_FOR_CTYPE = {
    "persuasion": ("opinion", "trust"), "intimidation": ("fear",),
    "deception": ("trust",), "seduction": ("attraction",),
    "extraction": ("trust",), "haggle": ("opinion",), "bribery": ("fear",),
}


def _rel(conn, a_id, b_id, only=None):
    """a's directed feeling toward b: opinion/trust/fear/attraction (0 if none)."""
    out = {"opinion": 0, "trust": 0, "fear": 0, "attraction": 0}
    want = set(only) if only is not None else None
    for key, edge in _REL_EDGES:
        if want is not None and key not in want:
            continue
        try:
            r = conn.execute(
                f"MATCH (a:Character {{id:$a}})-[e:{edge}]->(b:Character {{id:$b}}) RETURN e.score",
                {"a": a_id, "b": b_id})
            if r.has_next():
                out[key] = r.get_next()[0] or 0
        except Exception:
            pass
    return out


def _num(v, default=0):
    return v if isinstance(v, (int, float)) else default


_BUILD_SCORE = {"slight": -3.0, "lean": -1.0, "average": 0.0, "stocky": 2.0, "stout": 2.0, "broad": 3.0}


def _char_physique(conn, char):
    raw = char.get("physique") if isinstance(char, dict) else None
    if raw is None and isinstance(char, dict) and conn is not None and char.get("id"):
        try:
            r = conn.execute("MATCH (c:Character {id:$id}) RETURN c.physique", {"id": char["id"]})
            raw = r.get_next()[0] if r.has_next() else None
        except Exception:
            return None
    if isinstance(raw, dict):
        return raw
    try:
        import json as _json
        p = _json.loads(raw) if isinstance(raw, str) and raw.strip() else None
        return p if isinstance(p, dict) else None
    except Exception:
        return None


def _effective_age(conn, char, default=30):
    age, phys = _num((char or {}).get("age"), default), _char_physique(conn, char)
    try:
        from db import vampire as _vamp
        return _num(_vamp.apparent_age(phys, age), age) if phys is not None else age
    except Exception:
        return age


def _martial_mod(conn, char):
    if not isinstance(char, dict):
        return 0
    if char.get("martial") is not None:
        return min(20, max(0, int(_num(char["martial"]))))
    try:
        if conn is not None and char.get("id") and conn.execute("MATCH (c:Character {id:$id}) RETURN c.id", {"id": char["id"]}).has_next():
            from db import skills as _skills
            m = _skills.skill_of(conn, char["id"], "martial")
            if m is not None:
                return min(20, max(0, int(m)))
    except Exception:
        pass
    return min(15, _num(char.get("military_strength")) // 50)


def _physique_delta(conn, actor, target):
    pa, pt = _char_physique(conn, actor), _char_physique(conn, target)
    if not pa or not pt:
        return 0
    vals = [None if (p.get("height_cm") is None and not p.get("body_shape")) else
            ((max(-5.0, min(5.0, (float(p["height_cm"]) - 170.0) / 5.0)) if isinstance(p.get("height_cm"), (int, float)) else 0.0)
             + _BUILD_SCORE.get(str(p.get("body_shape") or "").lower(), 0.0)) for p in (pa, pt)]
    if None in vals:
        return 0
    d = max(-8, min(8, int(round(vals[0] - vals[1]))))
    return 0 if (d > 0 and _effective_age(conn, target, 30) <= CHILD_AGE_MAX) else d


# --- per-type modifier rules ---------------------------------------------
# Each returns an integer modifier (buffs +, penalties -) added to the d100.
# actor = the one attempting; target = the one resisting (may be None for a
# solo feat like agility). tgt_to_act = target's feeling toward the actor.
def _mod_persuasion(conn, actor, target, tgt_to_act):
    m = tgt_to_act["opinion"] // 4 + tgt_to_act["trust"] // 5
    if _has(actor, "honest", "charism", "gregar", "silver"): m += 10
    if _has(actor, "shy", "awkward", "dull"): m -= 8
    if target and _has(target, "gullible", "trusting", "naive"): m += 12
    if target and _has(target, "shrewd", "cynic", "paranoi", "stubborn"): m -= 12
    return m


def _mod_intimidation(conn, actor, target, tgt_to_act):
    m = tgt_to_act["fear"] // 3 + min(15, _num(actor.get("military_strength")) // 50)
    if actor.get("is_noble"): m += 6
    if _has(actor, "brave", "wrath", "cruel", "sadis", "imposing"): m += 10
    if _has(actor, "craven", "timid", "meek"): m -= 10
    if target and _has(target, "craven", "timid", "fearful"): m += 14
    if target and _has(target, "brave", "wrath", "stubborn", "defiant"): m -= 14
    return m


def _mod_deception(conn, actor, target, tgt_to_act):
    m = tgt_to_act["trust"] // 3  # they believe someone they trust
    if _has(actor, "deceit", "manipul", "schemer", "charism"): m += 12
    if _has(actor, "honest", "blunt", "guileless"): m -= 10
    if target and _has(target, "trusting", "gullible", "naive"): m += 12
    if target and _has(target, "shrewd", "paranoi", "cynic", "suspicious"): m -= 14
    return m


def _mod_seduction(conn, actor, target, tgt_to_act):
    att = tgt_to_act["attraction"]
    m = att // 3 + (_rel(conn, actor.get("id", ""), target.get("id", ""),
                         only=("attraction",))["attraction"] // 5
                    if target else 0)
    if _has(actor, "lust", "seduct", "beaut", "comely", "fair"): m += 12
    if _has(actor, "chaste", "ugly", "unkempt"): m -= 10
    if target and _has(target, "lust", "amorous"): m += 10
    if target and _has(target, "chaste", "celibate", "pious"): m -= 14
    return m


def _mod_extraction(conn, actor, target, tgt_to_act):
    m = tgt_to_act["trust"] // 3
    if target and _has(target, "gossip", "loose", "garrul", "honest", "naive"): m += 12
    if target and _has(target, "secret", "guard", "shrewd", "loyal", "paranoi"): m -= 14
    if _has(actor, "charism", "manipul", "shrewd"): m += 8
    return m


def _mod_sneak(conn, actor, target, tgt_to_act):
    # mirrors the sneak system's weightings
    m = 0
    if _has(actor, "schemer", "craven", "nimble", "lithe"): m += 10
    if _has(actor, "clumsy", "drunk", "large", "loud"): m -= 12
    if target and _has(target, "alert", "watch", "paranoi", "shrewd"): m -= 12
    if target and _has(target, "drunk", "oblivious", "dull", "sleepy"): m += 12
    return m


def _mod_agility(conn, actor, target, tgt_to_act):
    m = _num(actor.get("health"), 60) // 8 - 6
    if _has(actor, "nimble", "athlet", "lithe", "quick"): m += 12
    if _has(actor, "clumsy", "lame", "frail", "fat"): m -= 12
    age = _effective_age(conn, actor, 30)
    if age >= 55: m -= 10
    elif age <= 25: m += 4
    return m


def _mod_might(conn, actor, target, tgt_to_act):
    m = _num(actor.get("health"), 60) // 10 + _martial_mod(conn, actor)
    if _has(actor, "strong", "brave", "brawn", "imposing"): m += 12
    if _has(actor, "frail", "weak", "craven", "sickly"): m -= 12
    if target:
        m -= _martial_mod(conn, target)
        if _has(target, "frail", "weak", "sickly"): m += 10
        if _has(target, "strong", "brawn", "imposing"): m -= 10
        m += _physique_delta(conn, actor, target)
    return m


def _mod_bribery(conn, actor, target, tgt_to_act):
    # Coin against conscience (finances M3): greed leans in, honor digs in,
    # fear of the giver greases. The AMOUNT rides ctx (see roll_challenge).
    m = 0
    if target and _has(target, "greedy", "venal", "envious", "ambitious"): m += 12
    if target and _has(target, "honest", "loyal", "pious", "just"): m -= 12
    m += tgt_to_act["fear"] // 5
    return m


def _bribe_amount_mod(target, ctx):
    """The sum against the taker's MEANS: a shilling moves a poor porter,
    nothing moves a prosperous guildmaster. Empty promises insult."""
    try:
        amt = int((ctx or {}).get("bribe_amount") or 0)
    except (TypeError, ValueError):
        amt = 0
    if amt <= 0:
        return -15
    means = max(6, _num((target or {}).get("gold"), 30))
    return max(-10, min(25, int(10.0 * amt / means)))


def _mod_haggle(conn, actor, target, tgt_to_act):
    # Bargaining at a counter (finances M2): goodwill helps, a merchant's
    # shrewdness resists, and a numerate lord drives the harder bargain.
    m = tgt_to_act["opinion"] // 4
    if _has(actor, "charism", "gregarious", "shrewd"): m += 10
    if _has(actor, "shy", "meek", "timid"): m -= 8
    if target and _has(target, "greedy", "shrewd", "miser", "ambitious"): m -= 12
    if target and _has(target, "kind", "generous", "trusting", "timid"): m += 8
    try:
        from db import finance_engine as _fe
        m += _fe.stewardship_of(conn, actor.get("id", "")) // 4
    except Exception:
        pass
    return m


CHALLENGE_RULES = {
    "persuasion": _mod_persuasion,
    "intimidation": _mod_intimidation,
    "deception": _mod_deception,
    "seduction": _mod_seduction,
    "extraction": _mod_extraction,
    "sneak": _mod_sneak,
    "stealth": _mod_sneak,
    "agility": _mod_agility,
    "athletics": _mod_agility,
    "might": _mod_might,
    "physical": _mod_might,
    # Violence is might with a victim (2026-09-17): the referee's own type
    # for laying hands on someone to hurt them. Same dice as might; what
    # differs is what the world does with the verdict (parley_turn routes a
    # lethal success through crime_actions.murder, the one death gate).
    "violence": _mod_might,
    # The bite (vampires R8) is might with a throat in reach — the same dice;
    # _mod_violence and _mod_bite read who is bitten (roll_challenge).
    "bite": _mod_might,
    "haggle": _mod_haggle,
    "bribery": _mod_bribery,
}

# Which challenge types are HOSTILE — a full failure on these stings the
# relationship (the target resents having been tried).
_HOSTILE = {"intimidation", "deception", "seduction", "extraction",
            "haggle",   # an insulting lowball is remembered at the counter
            "bribery",  # offering coin to an honest soul is an insult
            "violence",  # a hand raised and missed is not forgotten
            "bite"}      # nor are teeth at the throat

_VERB = {
    "persuasion": "persuade", "intimidation": "cow or threaten",
    "deception": "deceive", "seduction": "seduce or charm",
    "extraction": "draw a secret out of", "sneak": "act unseen against",
    "stealth": "act unseen against", "agility": "outmanoeuvre",
    "athletics": "outmanoeuvre", "might": "overpower", "physical": "overpower",
    "violence": "lay violent hands on",
    "bite": "sink their teeth into",   # ORCHESTRATOR TEXT — placeholder
    "haggle": "haggle a better price out of",
    "bribery": "buy the compliance of",
}


# --- condition cards (needs epic) ----------------------------------------
# The families a condition cares about. sneak/stealth and agility/athletics
# are the same feat under two names in CHALLENGE_RULES; so are might/physical.
_QUIET_TYPES = ("sneak", "stealth", "agility", "athletics")
_LIMB_TYPES = ("might", "physical", "agility", "athletics", "violence",
               "bite")


def _in_good_fettle(levels, actor=None):
    """True when the soul's persistent vitals are strong:
    health >= 70, stress <= 30, and energy >= 50."""
    if not levels and not actor:
        return False
    lvl = levels or {}
    act = actor or {}
    energy = lvl.get("energy")
    if energy is None:
        return False
    health = lvl.get("health") if lvl.get("health") is not None else act.get("health")
    stress = lvl.get("stress") if lvl.get("stress") is not None else act.get("stress")
    if health is None:
        health = 100
    if stress is None:
        stress = 0
    try:
        return float(health) >= 70 and float(stress) <= 30 and float(energy) >= 50
    except (TypeError, ValueError):
        return False


def _mod_condition(actor_cards, target_cards, ctype, actor_levels=None, actor=None):
    """What the BODY carries into the attempt: temporary condition cards
    (drink, exhaustion, wounds, deprivation) that permanent-trait rules cannot
    see. Returns (mod, parts).
    """
    a = set(actor_cards or ())
    t = set(target_cards or ())
    parts = []

    def add(name, m):
        if m:
            parts.append({"name": name, "mod": int(m)})

    quiet = ctype in _QUIET_TYPES   # anything needing sure feet and silence

    # --- the actor's own body ---
    if "Drunk" in a:
        if ctype == "intimidation":
            add("drunk", 4)          # loud, unpredictable, and frightening
        elif quiet:
            add("drunk", -14)        # the feet are the first thing drink takes
        else:
            add("drunk", -10)
    elif "Tipsy" in a:
        if ctype in ("persuasion", "seduction"):
            add("tipsy", 3)          # loosened tongue, warmer room
        elif quiet or ctype == "deception":
            add("tipsy", -5)
    if "Exhausted" in a:
        add("exhausted", -8)
    if "Starving" in a:
        add("starving", -10)
    if "Wounded" in a and ctype in _LIMB_TYPES:
        add("wounded", -6)
    if "Sun-sick" in a:
        add("sun-sick", -15)
    if "Drained" in a:
        add("drained", -10)
    if "Withdrawal" in a:
        add("withdrawal", -1)
    # The earned bonus: no negative condition cards AND strong vitals.
    if not a and _in_good_fettle(actor_levels, actor=actor):
        add("in good fettle", 3)

    # --- what the TARGET is carrying (mirrored, and smaller) ---
    if "Drunk" in t and ctype in ("deception", "extraction", "sneak", "stealth"):
        add("target drunk", 6)
    if "Exhausted" in t and ctype in ("persuasion", "intimidation", "sneak",
                                      "stealth"):
        add("target exhausted", 4)
    if "Tipsy" in t and ctype in ("extraction", "seduction"):
        add("target tipsy", 2)
    if "Drained" in t and ctype in _LIMB_TYPES:
        add("target drained", 15)

    return sum(p["mod"] for p in parts), parts


def _mood_stress_nudge(actor, mood=None, ctype=None, parts=None):
    """Stress AND mood (soul M5 — the name finally tells the truth: it read
    only stress for a whole epic). Mood is the transient state main.py
    tracks; passed via ctx because this module must not import main.

    `parts` (optional) is the breakdown ledger: the two halves are appended
    to it SEPARATELY so the wire can name them, while the return value stays
    the single total every existing caller already reads."""
    m = 0
    stress_m = 0
    s = _num(actor.get("stress"))
    if s >= 70: stress_m = -6   # frayed nerves undercut a controlled attempt
    elif s <= 20: stress_m = 3
    m += stress_m
    mood_m = 0
    if mood in ("afraid", "uneasy"):
        mood_m = -3      # a rattled soul fumbles the controlled attempt
    elif mood == "angry":
        # Fury sharpens a threat and blunts everything needing a cool head.
        mood_m = 4 if ctype in ("intimidation", "might") else -3
    elif mood in ("happy", "proud", "jovial"):
        mood_m = 2       # confidence carries
    m += mood_m
    if parts is not None:
        if stress_m:
            parts.append({"name": "stress", "mod": int(stress_m)})
        if mood_m:
            parts.append({"name": f"mood {mood}", "mod": int(mood_m)})
    return m


def _band(margin):
    if margin <= 0: return "success"
    if margin <= 10: return "partial_success"
    if margin <= 20: return "partial_failure"
    return "full_failure"


_BAND_TARGET = {  # the SPEAKER is the one being acted upon (player -> npc)
    "success": "You are won over / taken in / overcome — you YIELD, comply, or believe it. Do not resist the result.",
    "partial_success": "It mostly works, but imperfectly — you concede grudgingly, or only in part, or exact a condition/price first.",
    "partial_failure": "It nearly moves you but fails — show a flicker of hesitation or temptation, then hold; the door is not quite shut.",
    "full_failure": "It does NOT work — you are unmoved and refuse/see through it firmly. Do NOT let their wording change that.",
}
_BAND_ACTOR = {  # the SPEAKER is the one attempting (npc -> someone)
    "success": "Your attempt LANDS — carry it off; it works.",
    "partial_success": "It mostly works but imperfectly — a caveat, a cost, a half-yield.",
    "partial_failure": "It mostly fails, yet not cleanly — a near miss you can feel.",
    "full_failure": "It fails outright — it does not work; play the failure, do not fudge it.",
}


# A blow is not an argument. The social bands above tell a soul to yield or
# refuse; a body that has been struck does neither. These are the words for
# the one who was attacked (the dialogue model plays the target).
_BAND_TARGET_VIOLENCE = {
    "success": "The blow LANDS — you are hurt, and you cannot pretend it missed. Play the pain, the shock, the fear or the fury; do not shrug it off, and do not strike back this turn unless your traits would.",
    "partial_success": "It lands but glancingly — you are marked, shaken, off balance, not felled. You may cry out, back away, or grab for something.",
    "partial_failure": "You twist clear at the last instant — the hand or blade misses by a hair. You KNOW what was just tried on you. React to that.",
    "full_failure": "You see it coming and are not touched — you turn it, catch the arm, or are simply out of reach. Nothing lands. You know exactly what was just tried on you, and you will not forget it.",
}
_BAND_ACTOR_VIOLENCE = {
    "success": "Your blow LANDS — carry it through; it hurts them.",
    "partial_success": "It lands glancingly — they are marked, not felled.",
    "partial_failure": "You miss by a hair — they twist clear, and they know what you tried.",
    "full_failure": "It fails outright — turned, caught, or out of reach. Nothing lands.",
}


# ORCHESTRATOR TEXT — placeholders (vampires R8). The bite's bands, for the
# one bitten (the dialogue model plays the target) and for the biter; the
# stake said beside them; and what the world recorded, appended after the
# directive by parley_turn._settle_bite once crime_actions.bite has written
# it (a kill appends death_directive instead).
_BAND_TARGET_BITE = {
    "success": "The bite lands: teeth at your throat, and blood taken.",
    "partial_success": "The bite lands, but only briefly: teeth at your "
                       "throat, a little blood taken, and then you are free.",
    "partial_failure": "The teeth miss your throat by a hair. You know what "
                       "was just tried on you.",
    "full_failure": "You throw them off before their teeth reach you. You "
                    "know what was just tried on you.",
}
_BAND_ACTOR_BITE = {
    "success": "Your bite lands: you drink.",
    "partial_success": "Your bite lands, but only briefly: a little blood, "
                       "and then they are free of you.",
    "partial_failure": "You miss their throat by a hair, and they know what "
                       "you tried.",
    "full_failure": "They throw you off before your teeth reach them.",
}
BITE_STAKE_CLAUSE = " What was meant by it: {what}."
BITE_STAKE_WORDS = {"drain": "to drink, and let you live",
                    "turn": "to make you as they are",
                    "kill": "to drink you dry"}
BITE_OUTCOME = {
    "drain": (" The engine has recorded it: blood was taken from you, and "
              "your throat is torn. You live."),
    "turn": (" The engine has recorded it: blood was taken from you, and "
             "you are now a vampire yourself."),
    "vampire": (" The engine has recorded it: blood was taken from you, and "
                "your throat is torn. You are a vampire too, so no more than "
                "that could be done."),
}


def bite_directive(kind, turned=False):
    """What the world recorded for a landed bite (not a kill — that is
    death_directive), said after the outcome directive."""
    if turned:
        return BITE_OUTCOME["turn"]
    if kind == "vampire":
        return BITE_OUTCOME["vampire"]
    return BITE_OUTCOME["drain"]


def death_directive(target_name=None, killed=True):
    """The words for a soul the world has just recorded as dead, or as cut
    and bleeding — appended AFTER the violence directive by the caller that
    ran crime_actions. The engine decided; the model only performs."""
    if killed:
        return (" THIS IS YOUR DEATH. The engine has recorded it: the wound is "
                "mortal and you die on this turn. You may have a last breath — "
                "a few words, a look, a name — or none at all. Nothing you say "
                "can undo it, and you speak no further turn after this one.")
    return (" You are cut and bleeding, badly, but alive. The wound is real: "
            "you are weakened, afraid, and you will remember who did this.")


# PROMPT TEXT — orchestrator owns wording.
def attempt_by(actor_name=None):
    """Who made the attempt, as the soul it was made ON reads it in its
    outcome directive. None is the player (every existing caller); an NPC's
    attempt (the `attempt` act) passes the name the TARGET knows them by."""
    return actor_name or "the player"


def build_directive(ctype, band, speaker_is_actor, target_name=None,
                    actor_name=None):
    verb = _VERB.get(ctype, "sway")
    by = attempt_by(actor_name)
    if ctype in ("violence", "bite"):
        _act_t = _BAND_ACTOR_BITE if ctype == "bite" else _BAND_ACTOR_VIOLENCE
        _tgt_t = (_BAND_TARGET_BITE if ctype == "bite"
                  else _BAND_TARGET_VIOLENCE)
        if speaker_is_actor:
            who = f" {target_name}" if target_name else ""
            return (f"OUTCOME OF THE DEED (already rolled — PERFORM it, do not change it): "
                    f"you tried to {verb}{who}. {_act_t[band]}")
        return (f"OUTCOME OF THE DEED (already rolled — PERFORM it, do not change it): "
                f"{by} tried to {verb} you. {_tgt_t[band]}")
    if speaker_is_actor:
        who = f" {target_name}" if target_name else ""
        return (f"SOCIAL OUTCOME (already rolled — PERFORM it, do not change it): "
                f"you tried to {verb}{who}. {_BAND_ACTOR[band]}")
    return (f"SOCIAL OUTCOME (already rolled — PERFORM it, do not change it): "
            f"{by} tried to {verb} you. {_BAND_TARGET[band]}")


def standing_directive(ctype, band, speaker_is_actor, target_name=None,
                       actor_name=None):
    """The verdict already rendered this scene, re-served for a repeat of the
    same ask at the same (or lower) stakes — no new dice. The matter is
    settled until something real escalates."""
    return (build_directive(ctype, band, speaker_is_actor,
                            target_name=target_name, actor_name=actor_name)
            + " (This matter was already settled this scene — you already "
              "gave your answer; hold to it unless something real has "
              "changed.)")


# --- an NPC's own attempt (the `attempt` act, deed channel) --------------
# The NPC grammar's TRY SOMEONE act (db/deed_menu). The ctypes an NPC may
# try, and the narrower set it may try on the PLAYER — who can never be made
# to do anything: no prying, no price, no purchase. There is no violence
# ctype here on purpose; the `strike` act carries blows.
NPC_ATTEMPT_CTYPES = ("persuasion", "seduction", "deception", "extraction",
                      "intimidation", "bribery", "haggle")
NPC_ATTEMPT_AT_PLAYER = ("persuasion", "seduction", "deception",
                         "intimidation")
# What a landed threat costs the player's nerve (affect.feel, the one door
# the player's own stress already moves through).
NPC_INTIMIDATION_STRESS = {"success": 8, "partial_success": 4}


# PROMPT TEXT — orchestrator owns wording.
def try_result_line(ctype, band, target_label=None, standing=False):
    """The ATTEMPTER's own next turn: what its try on ANOTHER NPC came to.
    Said once, on the turn after the act, whatever the target has made of it
    since. Never for a try at the player: his reply is the only answer."""
    verb = _VERB.get(ctype, "sway")
    who = target_label or "them"
    how = {"success": "it worked",
           "partial_success": "it partly worked",
           "partial_failure": "it did not work, though it came close",
           "full_failure": "it did not work"}.get(band, "it did not work")
    line = (f"WHAT YOUR LAST TRY CAME TO (decided by the dice, not by you — "
            f"do not change it): you tried to {verb} {who}, and {how}.")
    if standing:
        line += (" It was the same matter already settled earlier in this "
                 "conversation, and the answer stands.")
    return line


# PROMPT TEXT — orchestrator owns wording.
def sensed_lie_line(actor_name):
    """The player's deed line when an NPC's deception on him FAILS. A
    deception that lands shows him nothing at all."""
    return f"You sense that {actor_name or 'someone'} is not telling you the truth."


# PROMPT TEXT — orchestrator owns wording.
def intimidation_line(actor_name, band):
    """The player's deed line for an NPC's threat on him, by the dice."""
    who = actor_name or "someone"
    if band in ("success", "partial_success"):
        return f"{who}'s threat unsettles you."
    return f"{who}'s threat does not move you."


def _sting(conn, target_id, actor_id):
    """A full-failed hostile attempt breeds resentment in the target."""
    try:
        for edge, delta in (("OPINION_OF", -8), ("TRUST_OF", -6)):
            r = conn.execute(
                f"MATCH (a:Character {{id:$a}})-[e:{edge}]->(b:Character {{id:$b}}) RETURN e.score",
                {"a": target_id, "b": actor_id})
            if r.has_next():
                cur = r.get_next()[0] or 0
                conn.execute(
                    f"MATCH (a:Character {{id:$a}})-[e:{edge}]->(b:Character {{id:$b}}) SET e.score=$s",
                    {"a": target_id, "b": actor_id, "s": max(-100, min(100, cur + delta))})
            else:
                conn.execute(
                    f"MATCH (a:Character {{id:$a}}), (b:Character {{id:$b}}) "
                    f"CREATE (a)-[:{edge} {{score:$s}}]->(b)",
                    {"a": target_id, "b": actor_id, "s": delta})
        # Through the one door (soul M5): a sting on an already-fraying soul
        # can be the last straw — feel() carries the breaking point.
        from db import affect
        affect.feel(conn, target_id, stress=6, tag="challenge/sting")
    except Exception:
        pass


# --- violence reads the target (user-approved table, 2026-09-28) ---------
# A blow is not only the striker's might: WHO is struck, and how they lie,
# decides as much. Each row below is itemised into the roll's parts.
#
# NO AGE MODIFIER OF ANY KIND — deliberately (the user's decision): these
# rules must never make hurting a child easier.
#
# The body rows (asleep / pinned / held from behind / lying) are ONE axis:
# a body is in one of those states, and only the strongest applies. The
# others (drink, a wound, mail, guards, the attacker's own footing) stack.
VIOLENCE_MODS = {
    "asleep_watched": 25,   # asleep, but someone else in the room is awake
    "pinned": 30,           # beneath the attacker (astride, or on_top)
    "from_behind": 20,      # held from behind
    "lying": 15,            # lying down, awake
    "drunk": 12,
    "wounded": 10,
    "armed": -20,           # a martial soul, or one in mail
    "guard_each": -15,      # each awake guard or armed soul in the room
    "guard_cap": -30,
    "attacker_low": -15,    # the attacker is underneath, or kneeling
    "surprise": 15,         # unseen or non-hostile ambush; 0 if alert/hostile
}
_WOUNDED_HEALTH = 25        # a body this low reads as already wounded
_MAIL_WORDS = ("mail", "hauberk", "byrnie", "armour", "armor")
_KNEELING_ROLES = ("kneeling", "kneeling_forward", "kneeling_behind",
                   "kneeling_at_waist", "kneeling_before")


def _mod_violence(conn, actor, target, ctx, now_min, target_cards=()):
    """-> (mod, parts, auto). `auto` True = the target is asleep and nobody
    else in the room is awake: an AUTOMATIC SUCCESS, no d100.

    The scene rides `ctx` (parley_turn._run_challenge passes `room`,
    `locations`, `sess`); a context without them (a probe stub, an old
    caller) reads as no modifier at all — never a crash.

    Truth, from the server's own stores only:
      asleep   the schedule oracle (verb_law._asleep, idle_engine._is_asleep)
               AND the body lying (db/body_truth) — a soul the schedule
               calls asleep who stands in the room talking is awake
      holds    idle_engine._held_poses via body_truth's bind_role
               (db/bind_rules.VARIANT_ROLES)
      drunk / wounded   the temp-trait cards (and a body's health)
      armed    outfit_store.is_martial on the roles, or mail in the clothes
    """
    parts = []
    try:
        ctx = ctx or {}
        room = ctx.get("room")
        locations = ctx.get("locations") or {}
        actor_id = (actor or {}).get("id")
        target_id = (target or {}).get("id")
        # (P1c review) a town street's room is the whole town: the lord's earshot is who is
        # at hand there (the drawn bailey included), indoors the room exactly as ever
        from db import earshot as _ear_v
        if not room or not target_id or not actor_id \
                or not _ear_v.at_hand(room, target_id, locations):
            if ctx.get("surprise") is True:
                return (VIOLENCE_MODS["surprise"],
                        [{"name": "ambush surprise", "mod": VIOLENCE_MODS["surprise"]}],
                        False)
            return 0, [], False
        _st_v = _ear_v.street_of(room)
        here = (sorted(c for c, r in locations.items() if r == room and c) if _st_v is None
                else sorted(c for c in _st_v.ids_now() | {_st_v.pid}
                            if c and _ear_v.at_hand(room, c, locations)))
        info = {}
        res = conn.execute(
            "MATCH (c:Character) WHERE c.id IN $ids RETURN c.id, c.roles, "
            "coalesce(c.is_dead, false), c.clothing, c.health",
            {"ids": list(here)})
        while res.has_next():
            cid, roles, dead, clothing, health = res.get_next()
            if dead:
                continue
            info[cid] = {"roles": list(roles or []),
                         "clothing": str(clothing or ""),
                         "health": health}
        others = [c for c in here if c in info
                  and c not in (actor_id, target_id)]
        players = [c for c in info if "Player" in info[c]["roles"]]
        from db import verb_law as _vl
        from db import outfit_store as _os
        # The schedule's word first; the body settles it below.
        sched_asleep = {c for c in [target_id] + others
                        if c not in players
                        and _vl._asleep(conn, c, int(now_min))}
        truths = {}
        try:
            from db import body_truth as _bt
            truths, _b = _bt.resolve_room(
                conn, room, [actor_id, target_id] + others, int(now_min),
                sess=ctx.get("sess"),
                activity_of={c: "Asleep" for c in sched_asleep},
                player_ids=players, write=False)
        except Exception as exc:
            print(f"[chal] violence body read skipped: {exc}")
            truths = {}

        def _asleep(c):
            t = truths.get(c) or {}
            return c in sched_asleep and t.get("posture") == "rest"

        def add(name, m):
            if m:
                parts.append({"name": name, "mod": int(m)})

        awake_others = [c for c in others if not _asleep(c)]
        tt = truths.get(target_id) or {}
        at = truths.get(actor_id) or {}
        if _asleep(target_id) and not awake_others:
            parts.append({"name": "asleep, nobody awake", "mod": 0})
            return 0, parts, True
        # The one body axis: the strongest state only.
        t_role = tt.get("bind_role")
        if _asleep(target_id):
            add("target asleep", VIOLENCE_MODS["asleep_watched"])
        elif t_role == "beneath":
            add("target pinned", VIOLENCE_MODS["pinned"])
        elif t_role == "held_from_behind":
            add("target held from behind", VIOLENCE_MODS["from_behind"])
        elif tt.get("posture") == "rest":
            add("target lying down", VIOLENCE_MODS["lying"])
        cards = set(target_cards or ())
        if "Drunk" in cards:
            add("target drunk", VIOLENCE_MODS["drunk"])
        _hp = (info.get(target_id) or {}).get("health")
        if "Wounded" in cards or (isinstance(_hp, (int, float))
                                  and _hp <= _WOUNDED_HEALTH):
            add("target wounded", VIOLENCE_MODS["wounded"])
        _ti = info.get(target_id) or {}
        if _os.is_martial(_ti.get("roles")) or any(
                w in _ti.get("clothing", "").lower() for w in _MAIL_WORDS):
            add("target armed", VIOLENCE_MODS["armed"])
        guards = [c for c in awake_others
                  if _os.is_martial((info.get(c) or {}).get("roles"))]
        if guards:
            add("guards at hand", max(VIOLENCE_MODS["guard_cap"],
                                      VIOLENCE_MODS["guard_each"]
                                      * len(guards)))
        a_role = at.get("bind_role")
        if a_role == "beneath" or a_role in _KNEELING_ROLES \
                or at.get("posture") == "kneel":
            add("attacker low", VIOLENCE_MODS["attacker_low"])
        if not _asleep(target_id) and t_role != "beneath":
            exp_surp = ctx.get("surprise")
            if exp_surp is True:
                add("ambush surprise", VIOLENCE_MODS["surprise"])
            elif exp_surp is None and not (ctx.get("alert") or ctx.get("hostile")):
                _srolls = getattr(ctx.get("sess"), "challenge_rolls", None) or {}
                _alert = (ctx.get("target_mood") in ("angry", "afraid", "uneasy")
                          or any(isinstance(k, tuple) and k and k[0] in ("violence", "bite") for k in _srolls))
                _unseen = False
                if not _alert:
                    try:
                        from db import sneak_state as _ss_v
                        _alert = bool(_ss_v._is_suspicious(target_id, actor_id, int(now_min)))
                        _unseen = actor_id in (_ss_v._load(conn) or {})
                    except Exception:
                        pass
                if not _alert:
                    _tr = _rel(conn, target_id, actor_id, only=("opinion", "fear"))
                    if _tr["opinion"] > -25 and _tr["fear"] < 40 and (_unseen or _tr["opinion"] >= 0):
                        add("ambush surprise", VIOLENCE_MODS["surprise"])
        return sum(p["mod"] for p in parts), parts, False
    except Exception as exc:
        print(f"[chal] violence modifiers skipped: {exc}")
        return 0, [], False


def _mod_bite(conn, actor, target, body_parts=(), now_min=0):
    """-> (mod, parts, blocks_auto) — what a BITE reads beyond the violence
    table (BITE_MODS). `body_parts` is _mod_violence's itemised read: the
    held-close bonus is part of the same one body axis, so it applies only
    when no body state (asleep, pinned, held from behind, lying) already
    did. A vampire target is harder, and never an automatic success.
    Fail-soft: (0, [], False)."""
    parts = []
    blocks = False
    try:
        actor_id = (actor or {}).get("id")
        target_id = (target or {}).get("id")
        if not actor_id or not target_id:
            return 0, [], False
        from db import handshake as _hs_b
        if _hs_b.is_vampire_soul(conn, target):
            parts.append({"name": "a vampire's body",
                          "mod": BITE_MODS["vampire_target"]})
            blocks = True
        _axis = {"target asleep", "target pinned", "target held from behind",
                 "target lying down", "asleep, nobody awake"}
        if not any(p.get("name") in _axis for p in body_parts or ()) \
                and _hs_b.shared_bind(actor_id, target_id):
            parts.append({"name": "in your arms",
                          "mod": BITE_MODS["held_close"]})
        if _hs_b.is_vampire_soul(conn, actor):
            edge = False
            try:
                import world_clock as _wc_b
                edge = bool(now_min and int(now_min) > 0 and _wc_b.is_dark_at(int(now_min)))
            except Exception:
                pass
            if not edge and conn is not None:
                try:
                    from db import needs as _needs_b
                    edge = _needs_b.thirst_band(_needs_b.thirst_level(conn, actor_id, int(now_min or 0))) in ("parched", "ravenous")
                except Exception:
                    pass
            if edge:
                parts.append({"name": "predator's grip", "mod": BITE_MODS["desperate_grip"]})
    except Exception as exc:
        print(f"[chal] bite modifiers skipped: {exc}")
        return 0, [], False
    return sum(p["mod"] for p in parts), parts, blocks


def roll_challenge(conn, actor, target, ctype, tier, ctx=None):
    """Resolve an attempt. Returns a dict:
    {ctype, tier, dc, roll, mod, total, margin, band, directive, breakdown}.

    `mod` is the aggregate; `breakdown` is the same sum itemised as
    [{name, mod}, ...] for the wire. Nothing reads breakdown to decide an
    outcome — the dice are already cast when it is built.

    ctx (optional): {now_abs, salt, speaker_is_actor, apply}. `salt` distinguishes
    distinct attempts (e.g. a hash of the line) while a re-sent identical attempt
    in the same 15-minute bucket rolls the same (no save-scumming). `apply`
    (default True) writes the failure sting.
    """
    ctx = ctx or {}
    ctype = (ctype or "").lower()
    tier = (tier or "average").lower()
    dc = DC_BY_TIER.get(tier, 50)

    actor_id = actor.get("id", "")
    target_id = target.get("id", "") if target else ""

    # HARD LAW, no dice: a child cannot be seduced. The attempt fails on
    # its face (same <16 line the romance evaluator draws, generator.py),
    # the sting always lands, and the tier pins to the ladder's top so the
    # scene's verdict-stands gate never re-opens it. The caller sees
    # child_guard and stages the awkward interruption.
    if ctype == "seduction" and target:
        _t_age = _num(target.get("age"), 30)
        _child = _t_age <= CHILD_AGE_MAX
        _why = "child" if _child else None
        if not _child:
            # API edition (ROMANCE_MIN 18): the guard also closes on EITHER
            # party under the romance floor or of unknown age, read off the
            # graph. The normal build (floor 16) keeps the legacy line above.
            from db import ages as _ages_ch
            if _ages_ch.ROMANCE_MIN > _ages_ch.ADULT_AGE:
                try:
                    from db import contact_engine as _ce_ch
                    _got = _ce_ch.ages_of(conn, (actor_id, target_id))
                    _a, _t = _got.get(actor_id), _got.get(target_id)
                    if _t is not None and _ages_ch.is_romance_minor(_t):
                        _child, _why, _t_age = True, "young", _t
                    elif _a is not None and _ages_ch.is_romance_minor(_a):
                        _child, _why = True, "suitor_young"
                    elif _a is None or _t is None:
                        _child, _why = True, "unknown"
                except Exception:
                    _child, _why = True, "unknown"
        if _child:
            if target_id and ctx.get("apply", True):
                _sting(conn, target_id, actor_id)
            _head = ("SOCIAL OUTCOME (already decided — PERFORM it, do not "
                     "change it): the player made an advance on you")
            if _why == "young":
                # The API edition's floor (18): old enough not to be a child,
                # too young for this.
                directive = (
                    f"{_head} — and you are {int(_t_age)}, too young for it. "
                    "It does not land and never will: you turn it aside, "
                    "uneasy or offended, and do NOT play along.")
            elif _why == "suitor_young":
                directive = (
                    f"{_head}, and they are too young for it. It does not "
                    "land: you turn it aside firmly, as a grown person does "
                    "with a youth, and do NOT play along.")
            elif _why == "unknown":
                directive = (
                    f"{_head}. It does not land: you turn it aside and do "
                    "NOT play along.")
            else:
                directive = (
                    f"{_head} — and you are a CHILD of {int(_t_age)}. It does "
                    "not land, cannot land, and never will: you do not "
                    "understand it, or you recoil from it — confused, "
                    "frightened, wanting an adult. Say so plainly, in a "
                    "child's words, and do NOT play along.")
            return {"ctype": ctype, "tier": "nigh_impossible", "dc": None,
                    "roll": None, "mod": 0, "total": None, "margin": None,
                    "band": "full_failure", "directive": directive,
                    "child_guard": True}
    _want_rel = _REL_FOR_CTYPE.get(ctype, ())
    tgt_to_act = _rel(conn, target_id, actor_id, only=_want_rel) if (target_id and _want_rel) else {
        "opinion": 0, "trust": 0, "fear": 0, "attraction": 0}

    # CONDITION CARDS — read only now, BELOW the child guard, so an advance
    # that was never a matter for dice never pays for these queries.
    actor_cards, target_cards, actor_levels = set(), set(), None
    _now_min = int(_num(ctx.get("now_abs", ctx.get("now_min")), 0))
    try:
        _nm_raw = ctx.get("now_abs", ctx.get("now_min"))
        if _nm_raw is None:
            from db import drama_engine as _de_ch
            _nm_raw = _de_ch.now_abs(conn)
        _now_min = int(_num(_nm_raw, 0))
        from db import temp_traits_engine as _tte_ch
        if actor_id:
            actor_cards = {str(c.get("trait")) for c in
                           _tte_ch.get_active_temp_traits(conn, actor_id,
                                                          _now_min)}
        if target_id:
            target_cards = {str(c.get("trait")) for c in
                            _tte_ch.get_active_temp_traits(conn, target_id,
                                                           _now_min)}
        # Energy is only asked for when "in good fettle" could fire (a soul
        # carrying no negative condition cards).
        if actor_id and not actor_cards:
            from db import needs as _needs_ch
            actor_levels = _needs_ch.read(conn, actor_id, _now_min)
    except Exception:
        actor_cards, target_cards, actor_levels = set(), set(), None

    # The breakdown the wire shows. `mod` stays the single aggregate every
    # existing reader already uses — this list only NAMES what is in it.
    parts = []
    rule = CHALLENGE_RULES.get(ctype)
    mod = rule(conn, actor, target, tgt_to_act) if rule else 0
    if mod:
        parts.append({"name": f"{ctype} traits", "mod": int(mod)})
    mod += _mood_stress_nudge(actor, mood=ctx.get("actor_mood"), ctype=ctype,
                              parts=parts)
    if ctype == "bribery":
        _bribe_m = _bribe_amount_mod(target, ctx)
        mod += _bribe_m
        if _bribe_m:
            parts.append({"name": "bribe", "mod": int(_bribe_m)})
    _cond_m, _cond_parts = _mod_condition(actor_cards, target_cards, ctype,
                                          actor_levels, actor=actor)
    mod += _cond_m
    parts.extend(_cond_parts)
    if conn is not None and (actor_id or target_id):
        try:
            from db import witch_craft as _wc_ch
            if actor_id and (_hex_m := int(_wc_ch.hex_penalty_for(conn, actor_id) or 0)):
                mod += _hex_m; parts.append({"name": "hex ill-luck", "mod": _hex_m})
            if target_id and ctype in ("persuasion", "extraction") and (_cord_m := int(_wc_ch.cordial_mod_for(conn, target_id, ctype, int(_num(_now_min, 0))) or 0)):
                mod += _cord_m; parts.append({"name": "loose-tongue cordial", "mod": _cord_m})
        except Exception: pass

    if ctype in ("violence", "bite") and target:
        # WHO is struck, and how they lie (VIOLENCE_MODS). An unwatched
        # sleeper is not a contest: success, no d100 — and the SAME settle
        # (parley_turn._settle_violence / _settle_bite) takes it from here.
        try:
            _v_now = int(_num(ctx.get("now_abs", ctx.get("now_min")), 0))
        except Exception:
            _v_now = 0
        _v_m, _v_parts, _v_auto = _mod_violence(conn, actor, target, ctx,
                                                _v_now, target_cards)
        if ctype == "bite":
            # The bite's own read (BITE_MODS): a throat in the biter's arms,
            # a vampire's body. Never an automatic success on a vampire.
            _b_m, _b_parts, _b_block = _mod_bite(conn, actor, target,
                                                 _v_parts, now_min=_v_now)
            _v_m += _b_m
            _v_parts = list(_v_parts) + _b_parts
            if _b_block and _v_auto:
                # A sleeping vampire is still diced — asleep, as if watched.
                _v_auto = False
                _v_parts.append({"name": "target asleep",
                                 "mod": VIOLENCE_MODS["asleep_watched"]})
                _v_m += VIOLENCE_MODS["asleep_watched"]
        parts.extend(_v_parts)
        if _v_auto:
            directive = build_directive(
                ctype, "success", bool(ctx.get("speaker_is_actor", False)),
                target_name=(target.get("name") if target else None))
            return {"ctype": ctype, "tier": tier, "dc": dc, "roll": None,
                    "mod": mod, "total": None, "margin": None,
                    "band": "success", "directive": directive,
                    "breakdown": parts, "auto_success": True}
        mod += _v_m

    bucket = int(_num(ctx.get("now_abs"), 0)) // 15
    salt = str(ctx.get("salt", ""))[:24]
    roll = d100(f"chal|{ctype}|{actor_id}|{target_id}|{bucket}|{salt}")
    total = roll + mod
    margin = dc - total
    band = _band(margin)

    if band == "full_failure" and ctype in _HOSTILE and target_id and \
            ctx.get("apply", True):
        _sting(conn, target_id, actor_id)

    directive = build_directive(
        ctype, band, bool(ctx.get("speaker_is_actor", False)),
        target_name=(target.get("name") if target else None))

    return {"ctype": ctype, "tier": tier, "dc": dc, "roll": roll, "mod": mod,
            "total": total, "margin": margin, "band": band,
            "directive": directive, "breakdown": parts}
