"""
virtues.py - esteem moves in play (the esteem-flags epic, 2026-10-20).

Opinion is "did it serve me"; esteem is "was it worthy". A deed (or a learned
hidden trait) is a point on a value AXIS, and each witness judges it through
the values THEY hold. This module is the pure data (DEED_VIRTUES,
HIDDEN_VIRTUES) and THE ONE DOOR, judge(), that every in-play esteem move goes
through. Plan: docs/esteem_flags_plan.md (the Argon section overrides).

THE AXIS RULE: for each pole P the knower values, the deed counts as SHOWING P
if P in shows or OPPOSITE[P] in betrays; as BETRAYING P if P in betrays or
OPPOSITE[P] in shows. The maps list only the obvious reading; the mirror comes
free (a Cynical soul thinks better of a discovered Heretic).

judge() is called from inside callers' transactions: it NEVER raises, opens no
transaction of its own, writes at most one ESTEEM_OF statement (all four
properties, none NULL) plus bounded opinion/attraction/stress bumps.
"""
import random
import threading
import zlib

# --- Knobs (plan section 2 starting values) ---------------------------------
ESTEEM_STEP = 6            # one plain move, times the deed's weight
ESTEEM_DAY_CAP = 15        # net plain esteem per (day, knower, actor), +/-
ADMIRE_ESTEEM = 25
ADMIRE_OPINION = 10
# Admiration's tug on attraction (user, 10-20): 30 between compatible adults,
# 15 when they are kin or her orientation does not run his way; nothing when
# either is under 16. admire_pull() is the one rule, for the seed roll too.
ADMIRE_PULL_COMPAT = 30
ADMIRE_PULL_OTHER = 15
ENVY_ESTEEM = 15           # envy is HIGH esteem + LOW opinion
ENVY_OPINION = -20
ENVY_DEEPEN_OPINION = 4
ENVY_DEEPEN_STRESS = 3
WRONGED_STEP = 10          # the personal-betrayal step (an affair against her,
                           # a plot against him): through judge(), whatever
                           # values the wronged party holds
# A BROKEN flag first gives back what it gave (user, 10-20: "does removing the
# flag not remove the boosts?"), then the breaking deed lands. Disillusion
# adds this fall on top; envy's relief is just the reversal plus the step.
DISILLUSION_ESTEEM = 10
DISILLUSION_OPINION = 10
GRACE_LEAN = 20
ENVY_REPROACH_PENALTY = 20  # esteem_effective: an envied-by soul's regard reads as this below zero
EARN_THRESHOLD = 45         # same threshold as generator.esteem_core

# weights callers use
W_FIRSTHAND = 1.0           # saw / confessed / evidence
W_SECONDHAND = 0.5          # told / moot / letter
SEVERITY_BOOST = 1.5        # x when the deed family's severity >= 6
SEVERITY_BOOST_AT = 6

# --- The deed map -----------------------------------------------------------
_N = ((), ())


def _e(shows=(), betrays=()):
    return (tuple(shows), tuple(betrays))


# kind -> (shows, betrays), judged on the deed's actor(s). EVERY catalogue kind
# has an entry; ((), ()) says nothing about character.
DEED_VIRTUES = {
    # taking, lying, breaking faith
    "theft": _e(betrays=("Honest",)),
    "cheating": _e(betrays=("Honest",)),
    "debt_default": _e(betrays=("Honest",)),
    "forestalling": _e(betrays=("Generous", "Honest")),
    "false_measure": _e(betrays=("Honest", "Just")),
    "smuggling": _e(betrays=("Honest",)),
    "housebreak": _e(betrays=("Honest",)),
    "concealment": _e(betrays=("Honest",)),
    "embezzlement": _e(betrays=("Honest", "Loyal")),
    "perjury": _e(betrays=("Honest", "Just")),
    "suborned": _e(betrays=("Honest", "Just")),        # cases C5g-2a: a bought word
    "false_witness": _e(betrays=("Honest", "Just")),   # cases C5g-1: a false oath, as perjury
    "bribery": _e(betrays=("Honest", "Just")),
    "slander": _e(betrays=("Honest",)),
    "complicity": _e(betrays=("Honest",)),          # keeping a shameful secret
    "betrothal_broken": _e(betrays=("Loyal",)),
    # a plea against a match says nothing of the one who makes it (P3)
    "appeal": _N,
    "alliance_broken": _e(betrays=("Loyal",)),
    # blood
    "murder": _e(betrays=("Compassionate", "Just")),
    "poison": _e(betrays=("Compassionate", "Just")),
    "bite": _e(betrays=("Compassionate",)),
    "prisoner_tortured": _e(betrays=("Compassionate",)),
    "prisoner_sacrificed": _e(betrays=("Compassionate",)),
    "assault": _e(betrays=("Calm",)),
    "brawl": _e(betrays=("Calm",)),
    "duel_slaying": _e(shows=("Brave",)),
    "battle_fought": _e(shows=("Brave",)),
    "tournament": _e(shows=("Brave",)),
    "life_saved": _e(shows=("Brave", "Compassionate")),
    # mercy and its refusal
    "prisoner_released": _e(shows=("Forgiving", "Compassionate")),
    "prisoner_executed": _e(betrays=("Forgiving",)),
    "debt_forgiven": _e(shows=("Forgiving", "Generous")),
    "relief_forgiven": _e(shows=("Forgiving", "Generous")),
    "relief_paid": _N, "aid_asked": _N, "subsidy_levied": _N, "left_service": _N,
    # the body
    "intimacy": _e(betrays=("Chaste",)),   # react() skips it for a married pair
    "tenderness": _e(betrays=("Chaste",)),  # likewise
    "self_pleasure": _e(betrays=("Chaste",)),
    "prisoner_concubine": _e(betrays=("Chaste",)),
    # giving and faith
    "gift": _e(shows=("Generous",)),
    "feast": _e(shows=("Generous",)),
    # feasts by tier (scarcity P4, db/feasts.py; "feast" is the customary one): the
    # generous approve a grand board, the generous and the proud a lavish one, which
    # the temperate and the pious frown on; a plain supper pleases the temperate; a
    # feast over a hungry county is held against him by the compassionate and the temperate
    "feast_modest": _e(shows=("Temperate",)),
    "feast_grand": _e(shows=("Generous",)),
    "feast_lavish": _e(shows=("Generous", "Arrogant"), betrays=("Temperate", "Zealous")),
    "feast_in_dearth": _e(betrays=("Compassionate", "Temperate")),
    "favour": _e(shows=("Generous",)),
    "ransom_paid": _e(shows=("Generous", "Loyal")),
    "oath_of_fealty": _e(shows=("Loyal",)),
    "vows": _e(shows=("Zealous",)),
    "broken_vow": _e(betrays=("Honest", "Zealous")),
    "pilgrimage": _e(shows=("Zealous",)),
    "slight": _e(betrays=("Humble",)),
    # says nothing about character: a captor who took gold shows no virtue
    # (graced=True carries the knower who was ransomed)
    "prisoner_ransomed": _N,
    "lawful_kill": _N, "officer_dismissed": _N, "prisoner_banished": _N,
    "declared_war": _N, "prisoner_price": _N, "prisoner_converted": _N,
    "prisoner_recruited": _N, "escape_attempt": _N, "trespass": _N,
    # life, death, rites, office
    # marriage ended (db/marriage_end.py): the get, the church's annulment and khul' are LAWFUL doors
    # of the faith and say nothing of the one who uses them (whatever drove it is its own deed);
    # a husband's bare repudiation and a patron's putting a woman aside break faith with a person
    # who was in his keeping
    "divorce": _N, "annulment": _N, "khul": _N,
    "repudiation": _e(betrays=("Loyal",)),
    "concubine_put_aside": _e(betrays=("Loyal",)),
    # P6: to profess openly what one kept in secret is to hide nothing, at a cost
    "faith_declared": _e(shows=("Honest", "Brave")),
    # CONVERSION V3: to take another faith says nothing certain of character (persuaded, convinced or
    # bowed - the reasons differ and the ire is the faith term's, religion.reprice_faith)
    "converted": _N,
    # CONVERSION V4b (O3): to strip the church of its treasure is sacrilege to the devout and a taking by decree
    # of what the commons gave: it betrays Zealous and Just (a Cynical witness, by the axis rule, approves)
    "church_seized": _e(betrays=("Zealous", "Just")),
    # WP-S2: the lord's alms, seen: giving shows a generous, compassionate and devout heart (the
    # devout pole is "Zealous" - "Pious" is no pole of soul.OPPOSITE)
    "alms": _e(shows=("Generous", "Compassionate", "Zealous")),
    # Living Towns P6: a doom done on the green. The bare kind (no doom fact) shows Just: the law
    # kept in the open. The doom's own reading is deed_virtues_for's (the facts carry it).
    "public_punishment": _e(shows=("Just",)),
    # Living Towns (db/town_rites.py): the lord who stands in a townsman's church at his wedding, his
    # child's baptism or his burying shows a loyal and humble heart; to stand godfather is a sacred bond
    "rite_attended": _e(shows=("Loyal", "Humble")),
    "godparent": _e(shows=("Loyal", "Generous", "Zealous")),
    # LIVING TOWNS: a doom given from the chair of the lord's court in a town hall, seen. The table says
    # the base (a judge shows Just); deed_virtues_for reads the doom off the facts (mercy / cleared /
    # severe) - a hanging betrays Compassionate to the compassionate, a pardon shows it.
    "judgement": _e(shows=("Just",)),
    # Living Towns P8: sitting in judgement on a village's small matters in the open is the law kept
    "hallmote_ruling": _e(shows=("Just",)),
    "affair_ended": _N, "alliance_formed": _N, "apprenticeship": _N,
    "betrothal": _N, "birth": _N, "pregnancy": _N, "calamity": _N, "concubine_taken": _N,
    "death_childbirth": _N, "death_natural": _N, "death_war": _N, "fair": _N,
    "fosterage": _N, "funeral": _N, "hunt": _N, "illness_survived": _N,
    "investiture": _N, "knighting": _N, "miscarriage": _N, "naming": _N,
    "office_granted": _N, "squire_service": _N, "stillbirth": _N,
    "succession": _N, "title_transfer": _N, "wedding": _N, "widowed": _N,
    # invented days (edge_memory_engine.mint_day_deed): no virtue is read from them
    "lesson": _N, "help_given": _N, "quarrel_mended": _N, "nursed": _N,
    "journey_together": _N, "kept_secret": _N,
    # drama arcs (annals colour pass): the Annals never react; a night shared
    # betrays Chaste, a peace made shows Forgiving; the rest say nothing
    "courtship_ended": _N, "friendship_begun": _N, "lovers_begun": _N, "falling_out": _N,
    "rivalry_begun": _N,
    "one_night": _e(betrays=("Chaste",)), "reconciled": _e(shows=("Forgiving",)),
    # commodities (W2 A7): dearth, wrecks and ravaging
    "open_granary": _e(shows=("Compassionate", "Generous")),
    "hoard_in_dearth": _e(betrays=("Compassionate", "Generous")),
    "claim_wreck": _e(betrays=("Generous",)),
    "work_built": _e(shows=("Diligent",)),
    "return_wreck": _e(shows=("Generous", "Honest")),
    "ravage_lands": _e(betrays=("Compassionate",)),
    # the lord who overrules a town's own choice of its head is high-handed: it betrays Humble
    # (the axis rule: an Arrogant witness thinks the better of him). soul.OPPOSITE has no
    # "Domineering" pole; Just/Arbitrary was left alone - an overruling is not by itself a whim.
    "overrule_choice": _e(betrays=("Humble",)),
    # war events (The Word W5): news of a war, not a judgement of the man - a
    # battle or a siege reads no virtue (the ravaging and the cruelties that go
    # with war are their own deeds)
    "battle": _N, "siege": _N, "storming": _N, "fall_of_place": _N,
    "peace_made": _N,
    # The Word W4b: breaking a confidence after a hush lapsed (no virtue claimed
    # without a cited source)
    "broken_confidence": _N,
    "bound_over": _N,      # cases C5h: a charge laid is no virtue shown or betrayed
    "testified": _N,       # cases C5c: an answer given (honesty is judged from the case, not the deed)
    "ambition_taken_up": _e(shows=("Loyal",)),     # an heir keeps his house's war (war ambition P1)
    "usury": _e(betrays=("Generous", "Zealous")),  # lending at interest: the church's sin (scarcity v2.19); Greedy / Cynical come free
    "left_unpaid": _e(betrays=("Generous", "Loyal")),
    "knight_retired": _e(shows=("Generous", "Loyal")),
    # The swearing of fealty (Epic A, A9): a vassal who will not kneel to his
    # new lord betrays Loyal; a crowning is a rite, not a judgement of the man.
    "refused_fealty": _e(betrays=("Loyal",)),
    "crowned": _N,
    # Fight & the law of a fight (Epic B, B5): sparing a fallen foe shows
    # Compassionate; striking one who yielded betrays Compassionate and Just;
    # fighting a duel shows Brave, refusing a challenge betrays it; stripping
    # the dead betrays Just.
    "spared_foe": _e(shows=("Compassionate",)),
    "struck_yielding": _e(betrays=("Compassionate", "Just")),
    "duel_fought": _e(shows=("Brave",)),
    "refused_challenge": _e(betrays=("Brave",)),
    "looted_dead": _e(betrays=("Just",)),
    # Schemes & plots (Epic C, C1): hatching or joining a secret plot betrays
    # Honest and Loyal (plot_begun also shows Ambitious, matching Schemer);
    # reporting a plot shows Honest and Loyal (under the axis rule, Deceitful
    # and Fickle witnesses think worse of an informer).
    "plot_begun": _e(shows=("Ambitious",), betrays=("Honest", "Loyal")),
    "conspired": _e(betrays=("Honest", "Loyal")),
    "pledged": _e(betrays=("Honest", "Loyal")),
    "informed": _e(shows=("Honest", "Loyal")),
    # Spy staff (C6a): selling a hall's word shows Greedy; turning coat betrays.
    "informer_service": _e(shows=("Greedy",), betrays=("Honest", "Loyal")),
    "spy_defected": _e(betrays=("Honest", "Loyal")),
    # C6b: a kin informant or a turncoat envoy betrays Loyal and Honest; the
    # handing off of an office is a neutral act of lordship.
    "kin_informant": _e(betrays=("Loyal", "Honest")),
    "envoy_defected": _e(betrays=("Loyal", "Honest")),
    "office_handed_off": _e(),
    # C7: extortion betrays Honest and Just (and shows Greedy, as Thief does).
    "extorted": _e(shows=("Greedy",), betrays=("Honest", "Just")),
    # C8: selling a house's secrets shows Ambitious (as the Traitor hidden
    # trait does) and betrays Honest and Loyal; an unbarred gate betrays them.
    "sold_secret": _e(shows=("Ambitious",), betrays=("Honest", "Loyal")),
    "opened_gate": _e(betrays=("Honest", "Loyal")),
    # cases C6c: power used without cause betrays Just; a refused summons says nothing of character
    "unjust_arrest": _e(betrays=("Just",)),
    "unlawful_search": _e(betrays=("Just",)),
    "defied_summons": _e(),
    # Witch Experience W1C: hedge-craft & maleficia on the virtue axis (deed_virtues_for
    # distinguishes white herbal remedies as Compassionate from dark craft betraying Zealous)
    "witch_craft": _e(betrays=("Zealous",)),
    "witch_initiation": _e(betrays=("Zealous",)),
    "witch_patronage": _e(betrays=("Zealous",)),
    "witch_hex": _e(betrays=("Compassionate", "Zealous")),
    "witch_coven": _e(betrays=("Zealous",)),
    # Maritime POIs (Epic 3 W1B): dousing a lighthouse lamp to wreck passing ships
    "wrecking": _e(betrays=("Compassionate", "Honest", "Just")),
    # Dungeon Living Cells & House Arrest: corrupt gaoler bribe and broken parole
    "bribe_taken": _e(betrays=("Honest", "Just", "Loyal")),
    "parole_broken": _e(betrays=("Honest", "Loyal")),
}

# Kinds a witness FEELS about (life_deeds.know() feel default).
DEED_VIRTUES_LIVE = frozenset(k for k, v in DEED_VIRTUES.items()
                              if v[0] or v[1])

# hidden trait -> (shows, betrays). Excluded for having no axis: Fecund,
# Sterile, Time Traveler and every personality condition. Nothing excluded for
# sensitivity (user, 10-20): souls judge through their own values.
HIDDEN_VIRTUES = {
    "Thief": _e(("Greedy",), ("Honest", "Just")),
    "Embezzler": _e(("Greedy",), ("Honest", "Loyal")),
    "Adulterer": _e((), ("Chaste", "Loyal")),
    "Murderer": _e((), ("Compassionate", "Just")),
    "Kinslayer": _e((), ("Loyal", "Compassionate")),
    "Sadistic": _e((), ("Compassionate",)),
    "Schemer": _e(("Ambitious",), ("Honest",)),
    "Traitor": _e(("Ambitious",), ("Loyal",)),
    "Spy": _e((), ("Loyal", "Honest")),
    "Heretic": _e((), ("Zealous",)),
    "Witch": _e((), ("Zealous",)),
    "Vampire": _e((), ("Zealous",)),
    "Cannibal": _e((), ("Compassionate",)),
    "Incestuous": _e((), ("Chaste",)),
    "Deviant": _e((), ("Chaste", "Zealous")),
    "Against Nature": _e((), ("Chaste", "Zealous")),
}


def deed_virtues_for(kind, facts=None):
    """(shows, betrays) for a deed of `kind` given its facts. DEED_VIRTUES
    stays the pinned table; this adds the fact-dependent readings: an
    intimacy / tenderness deed where a party is wed to ANOTHER (married_other)
    betrays Chaste AND Loyal, as the hidden Adulterer trait does; an unwed
    pregnancy betrays Chaste for the actor."""
    shows, betrays = DEED_VIRTUES.get(kind, ((), ()))
    if kind == "bite" and "willing" in (facts or ()):
        return ((), ("Zealous",))
    if kind == "theft" and "sacrilege" in (facts or ()):
        return ((), ("Honest", "Zealous"))
    if kind == "witch_craft":
        f = set(facts or ())
        if "white" in f and "dark" not in f:
            return (("Compassionate",), ())
        return shows, betrays
    if kind == "judgement":
        f = set(facts or ())
        if "mercy" in f:
            return (("Compassionate", "Forgiving"), ())
        if "cleared" in f:
            return shows, betrays
        if "thin_proof" in f:
            if "severe" in f or any(
                x in f for x in ("doom:hang", "doom:flog", "doom:stocks",
                                 "doom:brand", "doom:gaol", "doom:banish", "doom:outlaw")
            ):
                return ((), ("Just", "Compassionate"))
            return ((), ("Just",))
        if "severe" in f:
            return (("Just",), ("Compassionate",))
        return shows, betrays        # cleared / plain: a judge who judges shows Just
    if kind in ("intimacy", "tenderness") and "married_other" in (facts or ()):
        return ((), ("Chaste", "Loyal"))
    if kind == "pregnancy" and "unwed" in (facts or ()):
        return ((), ("Chaste",))
    if kind == "favour":
        f = set(facts or ())
        if "legitimised_bastard" in f:
            return (("Honest", "Compassionate"), ())
        if "winter_stores" in f:
            return (("Generous", "Compassionate"), ())
        return shows, betrays
    if kind == "slight":
        f = set(facts or ())
        if "denied_bastard" in f:
            return ((), ("Compassionate", "Honest"))
        return shows, betrays
    if kind == "public_punishment":
        # Living Towns P6 (db/public_justice.py): the stocks show the law kept; the lash is the
        # law without mercy (a Vengeful witness, by the axis rule, approves); the rope takes a
        # life before the town (the Compassionate recoil, the Callous approve).
        f = set(facts or ())
        if "doom:hang" in f:
            return (("Just",), ("Compassionate", "Forgiving"))
        if "doom:flog" in f:
            return (("Just",), ("Forgiving",))
        return (("Just",), ())
    return shows, betrays


def esteem_effective(score, reproach):
    """What a reader that assumes 'higher = better' should see: the raw score,
    but an envious regard (HIGH esteem, hostile heart) reads as at most
    -ENVY_REPROACH_PENALTY."""
    s = int(score or 0)
    return (min(s, 0) - ENVY_REPROACH_PENALTY) if reproach else s


def poles_for(value, shows, betrays):
    """(showing, betraying) for ONE value pole under the axis rule."""
    from db import soul
    opp = soul.OPPOSITE.get(value)
    showing = value in shows or (opp is not None and opp in betrays)
    betraying = value in betrays or (opp is not None and opp in shows)
    return showing, betraying


# --- the ESTEEM_OF reader ---------------------------------------------------
def esteem_row(conn, a, b):
    """a's ESTEEM_OF b as dict(score, reproach, admires, rolled, exists).
    A missing edge (or a world without the new columns) reads as the zero row."""
    zero = {"score": 0, "reproach": False, "admires": False, "rolled": "",
            "exists": False}
    try:
        r = conn.execute(
            "MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) "
            "RETURN e.score, e.reproach, e.admires, e.rolled",
            {"a": a, "b": b})
        if not r.has_next():
            return zero
        s, rp, ad, ro = r.get_next()
        return {"score": int(s or 0), "reproach": bool(rp),
                "admires": bool(ad), "rolled": ro or "", "exists": True}
    except Exception:
        return zero


# --- the day cap (a process-local tally, like dialogue_actions) -------------
_DAY_NET = {}        # (day, knower, actor) -> net plain esteem moved that day
_FLIPPED = set()     # (day, knower, actor, pole, 'show'|'betray') flag transitions
_LOCK = threading.Lock()


_SIM = threading.local()    # the finance catch-up's simulated day, for ITS thread only


def set_sim_day(day):
    """finance_engine.daily_pass names the day it is simulating (an ordinal), None when
    done. Esteem judged inside it is then capped by THAT day, not the live clock - a
    month's catch-up on a jump otherwise shared one day's allowance (scarcity, 10-25)."""
    _SIM.day = int(day) if day else None


def _day(conn):
    """The game day (absolute minute // 1440); -1 when no clock can be read
    (so an unreadable clock still caps against one long 'day'). Inside a finance
    catch-up (set_sim_day) it is the simulated day."""
    sim = getattr(_SIM, "day", None)
    if sim:
        return sim
    try:
        from db import drama_engine as de
        now = de.now_abs(conn)
        if now:
            return int(now) // 1440
    except Exception:
        pass
    return -1


def _reserve(day, knower, actor, want):
    """Reserve up to `want` (signed) of the day's allowance; returns applied."""
    key = (day, knower, actor)
    with _LOCK:
        for k in [k for k in _DAY_NET if k[0] < day]:
            del _DAY_NET[k]
        for k in [k for k in _FLIPPED if k[0] < day]:
            _FLIPPED.discard(k)
        net = _DAY_NET.get(key, 0)
        applied = max(-ESTEEM_DAY_CAP - net, min(ESTEEM_DAY_CAP - net, want))
        if applied:
            _DAY_NET[key] = net + applied
        return applied


def _give_back(day, knower, actor, amount):
    if not amount:
        return
    with _LOCK:
        key = (day, knower, actor)
        _DAY_NET[key] = _DAY_NET.get(key, 0) - amount


def _flip_once(day, knower, actor, pole, side):
    """True the first time this (day, knower, actor, pole, side) is claimed
    today; False for a repeat. EVERY pole move claims it - a plain step, a
    deepening, a flag turning - so one betrayal reported twice (a confessed
    hidden trait AND its bridged secret deed; a witnessed affair AND the
    Adulterer it reveals) lands once a day per pole and side (Argon, 10-20)."""
    key = (day, knower, actor, pole, side)
    with _LOCK:
        if key in _FLIPPED:
            return False
        _FLIPPED.add(key)
        return True


def _pair_flag_free(day, knower, actor):
    """Has this pair's flag already turned today (earned, broken, graced)?
    At most ONE flag transition per (knower, actor) per game day, across
    separate judge() calls - a flag earned this morning is not broken by the
    second report of the same confession."""
    with _LOCK:
        return (day, knower, actor) not in _FLIPPED


def _claim_pair_flag(day, knower, actor):
    with _LOCK:
        _FLIPPED.add((day, knower, actor))


def reset_tallies():
    """Probe helper: forget the day tally and the flag-transition set."""
    with _LOCK:
        _DAY_NET.clear()
        _FLIPPED.clear()


# --- the roll ---------------------------------------------------------------
def _lean(mine, outlook, jealousy=50):
    """The grace-or-gall lean of generator.esteem_core: gracious +8 each,
    bitter -8 each, (outlook-50)//3, and the jealousy dial -(D-50)//3 (zero at
    50). Same tuples (imported), same arithmetic."""
    from db.generator import _ESTEEM_GRACIOUS, _ESTEEM_BITTER
    lean = sum(8 for t in _ESTEEM_GRACIOUS if t in mine)
    lean -= sum(8 for t in _ESTEEM_BITTER if t in mine)
    lean += (int(outlook) - 50) // 3
    lean -= (int(jealousy) - 50) // 3
    return lean


def _roll(seed, lean):
    """True = admiration (the shortfall taken graciously)."""
    rng = random.Random(zlib.crc32(seed.encode()))
    return rng.randint(1, 100) + lean > EARN_THRESHOLD


def orientation_ok(sexuality, gender, other_gender):
    """Does this soul's orientation run toward the other's gender? The same
    reading as generator.calculate_attraction's mismatch test."""
    sx = str(sexuality or "").strip()
    if sx.lower().startswith("asexual"):
        return False
    if sx == "Heterosexual" and gender == other_gender:
        return False
    if sx == "Homosexual" and gender != other_gender:
        return False
    return True


def admire_pull(adults, kin, oriented):
    """Admiration's attraction tug: 0 unless both are 16+; the full pull for
    a compatible pair, the lesser for kin or a mismatched orientation."""
    if not adults:
        return 0
    return ADMIRE_PULL_COMPAT if (oriented and not kin) else ADMIRE_PULL_OTHER


def _kin(conn, a, b):
    """Parent/child or siblings (shared parent); False on any trouble."""
    try:
        r = conn.execute(
            "MATCH (p:Character)-[:IS_PARENT_OF]->(x:Character) "
            "WHERE (p.id = $a AND x.id = $b) OR (p.id = $b AND x.id = $a) "
            "RETURN count(*)", {"a": a, "b": b})
        if r.get_next()[0]:
            return True
        r = conn.execute(
            "MATCH (p:Character)-[:IS_PARENT_OF]->(x:Character {id: $a}) "
            "MATCH (p)-[:IS_PARENT_OF]->(y:Character {id: $b}) "
            "RETURN count(*)", {"a": a, "b": b})
        if r.get_next()[0]:
            return True
        # by BLOOD too (a SIRED child): one read when no SIRED edge is near
        from db import paternity
        return paternity.blood_kin(conn, a, b)
    except Exception:
        return True      # unreadable -> no attraction (the safe side)


def _adult(conn, cid, today):
    try:
        r = conn.execute("MATCH (c:Character {id: $c}) RETURN c.dob", {"c": cid})
        dob = r.get_next()[0] if r.has_next() else None
        if dob is None or today is None:
            return False
        from db import ages as _ages_v
        _age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
        return _age >= _ages_v.ROMANCE_MIN     # attraction/admire gate: the romance floor
    except Exception:
        return False


def judge(conn, knower, actor, shows, betrays, weight, why, deed_id="",
          graced=False, wronged=False, affair=False):
    """THE ONE DOOR for an in-play esteem move: `knower` judges `actor`'s deed
    (or learned trait) by the values the knower holds. Never raises. Returns a
    dict of what happened (events list, esteem moved) - {} when nothing did.

    shows/betrays: the deed's poles (DEED_VIRTUES / HIDDEN_VIRTUES entry).
    weight: 1.0 firsthand, 0.5 secondhand, x1.5 for a grave family.
    graced: the knower was the deed's beneficiary/saved/captive/released - one
    more roll toward admiration if the knower ENVIES the actor.
    wronged: the deed was done TO the knower (deeds.stake_of 'betrayed' /
    'victim'): a personal-betrayal step (WRONGED_STEP) lands whatever values
    they hold, they never take a mirror boost or a `shows` pole of it, and a
    Deviant takes no step on a partner's affair (their own values still judge).
    affair: the wrong is a partner's affair (intimacy / tenderness against a
    marriage) - the only wrong a Deviant is exempt from.
    """
    try:
        return _judge(conn, knower, actor, tuple(shows or ()),
                      tuple(betrays or ()), float(weight or 0), why or "",
                      deed_id or "", bool(graced), bool(wronged),
                      bool(affair))
    except Exception as e:                       # N: never inside a txn's way
        try:
            print(f"[esteem] judge skipped ({knower} -> {actor}): {e}")
        except Exception:
            pass
        return {}


def _saw_hall_judgement(conn, knower, pub_deed_id):
    """True when `knower` already saw the hall's `judgement` deed for the same case & doom
    (deeds-book P7, WP-B B4: never score virtues twice on the public_punishment of one doom)."""
    try:
        from db import deeds
        pub = deeds.get(conn, pub_deed_id)
        if not pub or pub.get("kind") != "public_punishment":
            return False
        case_id = pub.get("ref_id") or ""
        if not case_id:
            return False
        doom_tag = next((str(f) for f in (pub.get("facts") or ())
                         if str(f).startswith("doom:")), "")
        dkey = doom_tag.split(":", 1)[1] if doom_tag else ""
        cands = [f"deed_judgement_{case_id}"]
        if dkey:
            cands.append(f"deed_judgement_{case_id}_{dkey}")
        for jid in cands:
            if deeds.via_of(conn, knower, jid) != "saw":
                continue
            jdeed = deeds.get(conn, jid)
            if jdeed and (not doom_tag or doom_tag in (jdeed.get("facts") or ())):
                return True
    except Exception:
        return False
    return False


def _judge(conn, knower, actor, shows, betrays, weight, why, deed_id, graced,
           wronged=False, affair=False):
    if not knower or not actor or knower == actor:
        return {}
    if wronged:
        shows = ()       # the wronged never take a betrayal deed's positive poles
    if not (shows or betrays or graced or wronged):
        return {}
    if why == "public_punishment deed" and deed_id \
            and _saw_hall_judgement(conn, knower, deed_id):
        return {}
    r = conn.execute(
        "MATCH (c:Character {id: $k}) RETURN c.values, c.visible_traits, "
        "coalesce(c.outlook, 50), c.roles", {"k": knower})
    if not r.has_next():
        return {}
    values, vis, outlook, roles = r.get_next()
    if "Player" in (roles or []):
        return {}                                # the player has no regard
    values = list(values or [])
    if not values and not wronged:
        return {}
    hid = []
    if wronged and affair:
        try:                    # only the Deviant exemption needs it
            hr = conn.execute("MATCH (c:Character {id: $k}) "
                              "RETURN c.hidden_traits", {"k": knower})
            hid = list((hr.get_next()[0] if hr.has_next() else None) or [])
        except Exception:
            hid = []
    if not conn.execute("MATCH (c:Character {id: $a}) RETURN c.id",
                        {"a": actor}).has_next():
        return {}
    from db import soul
    from db import drama_engine as de
    mine = set(vis or [])
    day = _day(conn)
    row = esteem_row(conn, knower, actor)
    score, reproach, admires = row["score"], row["reproach"], row["admires"]
    rolled = [p for p in row["rolled"].split(",") if p]
    # B4: snapshot before any change; a flag earned or broken in this call
    # cannot be deepened, broken again or re-earned in the same call.
    was_envious, was_admiring = reproach, admires
    changed = False
    flipped = set()          # flags touched this call (no second transition)
    step = max(1, int(round(ESTEEM_STEP * weight))) if weight > 0 else 0
    events = []
    opinion_d, attraction_d, stress_d = 0, 0, 0
    flag_esteem = 0
    plain_esteem = 0
    today = None
    _jd = []

    def _jeal():
        """The knower's jealousy disposition, read once, only when envy needs
        it (the lazy deal may write)."""
        if not _jd:
            try:
                from db import jealousy as _jl
                _jd.append(_jl.jealousy_of(conn, knower))
            except Exception:
                _jd.append(50)
        return _jd[0]

    def _pull():
        nonlocal today
        try:
            if today is None:
                today = de.game_clock(conn)[0]
            adults = _adult(conn, knower, today) and _adult(conn, actor, today)
            if not adults:
                return 0
            g = conn.execute(
                "MATCH (a:Character {id: $a}), (b:Character {id: $b}) "
                "RETURN a.sexuality, a.gender, b.gender",
                {"a": knower, "b": actor})
            sx, ga, gb = g.get_next() if g.has_next() else (None, None, None)
            return admire_pull(True, _kin(conn, knower, actor),
                               orientation_ok(sx, ga, gb))
        except Exception:
            return 0

    def _admire_effects():
        nonlocal opinion_d, attraction_d, flag_esteem
        flag_esteem += ADMIRE_ESTEEM
        opinion_d += ADMIRE_OPINION
        attraction_d += _pull()

    def _undo_admire():
        nonlocal opinion_d, attraction_d, flag_esteem
        flag_esteem -= ADMIRE_ESTEEM
        opinion_d -= ADMIRE_OPINION
        attraction_d -= _pull()

    def _undo_envy():
        nonlocal opinion_d, flag_esteem
        flag_esteem -= ENVY_ESTEEM
        opinion_d -= ENVY_OPINION

    # GRACE first: a benefit from someone the knower envies is the designed way
    # to win an envier over; it settles the flag before the pole loop. The
    # envy gives back what it took, then admiration lands.
    if graced and was_envious and deed_id \
            and _pair_flag_free(day, knower, actor):
        if _roll(f"esteem-grace:{knower}:{actor}:{deed_id}",
                 _lean(mine, outlook, _jeal()) + GRACE_LEAN):
            _claim_pair_flag(day, knower, actor)
            reproach, admires, changed = False, True, True
            _undo_envy()
            _admire_effects()
            flipped.update(("env", "adm"))
            was_envious = False        # won over: nothing left to deepen
            events.append("grace")

    # THE FLAGS LIVE ON SHORTFALL POLES (Argon, 10-20): a pole the knower
    # values while embodying its opposite. Only there is a flag earned,
    # deepened or broken - a feast is not "so you're no better" to an envier
    # who merely values Greed, and theft does not disillusion one who admires
    # your courage unless honesty is ALSO what they lack. Every other pole the
    # knower holds moves esteem by a plain step.
    for v in values:
        showing, betraying = poles_for(v, shows, betrays)
        if wronged and v not in (shows or ()) \
                and not (affair and "Deviant" in (hid or [])):
            # no MIRROR boost on a betrayal of oneself (a pole the deed shows directly keeps its step); a
            # Deviant wronged by a partner's affair lets their own values judge it unsuppressed
            showing = False
        if showing == betraying:
            continue                                   # neither (or degenerate)
        opp = soul.OPPOSITE.get(v)
        shortfall = opp is not None and opp in mine
        side = "show" if showing else "betray"
        if not _flip_once(day, knower, actor, v, side):
            continue              # this pole already moved today (two reports)
        flag_free = (not flipped) and _pair_flag_free(day, knower, actor)
        if showing:
            if (shortfall and not reproach and not admires
                    and not was_envious and not was_admiring
                    and flag_free and v not in rolled):
                # grace or gall, once per (knower, actor, pole) for ever
                _claim_pair_flag(day, knower, actor)
                rolled.append(v)
                changed = True
                flipped.update(("env", "adm"))
                if _roll(f"esteem-earn:{knower}:{actor}:{v}",
                         _lean(mine, outlook, _jeal())):
                    admires = True
                    _admire_effects()
                    events.append(f"admire:{v}")
                else:
                    reproach = True
                    flag_esteem += ENVY_ESTEEM
                    opinion_d += ENVY_OPINION
                    events.append(f"envy:{v}")
            elif shortfall and was_envious and "env" not in flipped \
                    and reproach:
                got = _reserve(day, knower, actor, step)
                if got:
                    plain_esteem += got
                    # the lived bite scales with the disposition (zero-shift
                    # at 50): 2 ** ((D-50)/30). The earn/undo terms stay fixed.
                    _bite = 2 ** ((_jeal() - 50) / 30.0)
                    opinion_d -= max(1, int(round(ENVY_DEEPEN_OPINION * _bite)))
                    stress_d += max(1, int(round(ENVY_DEEPEN_STRESS * _bite)))
                    events.append(f"deepen:{v}")
                    changed = True
            else:
                got = _reserve(day, knower, actor, step)
                if got:
                    plain_esteem += got
                    events.append(f"up:{v}")
                    changed = True
        else:                                          # betraying
            if shortfall and was_admiring and "adm" not in flipped \
                    and admires and flag_free:
                _claim_pair_flag(day, knower, actor)
                admires = False
                flipped.add("adm")
                _undo_admire()                         # the boosts go back...
                flag_esteem -= DISILLUSION_ESTEEM      # ...and the fall lands
                opinion_d -= DISILLUSION_OPINION
                events.append(f"disillusion:{v}")
                changed = True
            elif shortfall and was_envious and "env" not in flipped \
                    and reproach and flag_free:
                _claim_pair_flag(day, knower, actor)
                reproach = False
                flipped.add("env")
                _undo_envy()            # "so you're no better": envy gives back
                got = _reserve(day, knower, actor, -step)
                plain_esteem += got
                events.append(f"relief:{v}")
                changed = True
            else:
                got = _reserve(day, knower, actor, -step)
                if got:
                    plain_esteem += got
                    events.append(f"down:{v}")
                    changed = True

    # THE WRONGED STEP: the deed was done to this knower. Plain esteem, through
    # the day cap, whatever values they hold. A Deviant takes none on a
    # partner's affair (user, 11-02); their own values judged above all the same.
    if wronged and weight > 0 and not (affair and "Deviant" in (hid or [])) \
            and _flip_once(day, knower, actor, "~wronged", "betray"):
        got = _reserve(day, knower, actor,
                       -max(1, int(round(WRONGED_STEP * weight))))
        if got:
            plain_esteem += got
            events.append("wronged")
            changed = True

    if not changed and not events:
        return {}

    new_score = max(-100, min(100, score + plain_esteem + flag_esteem))
    rolled_s = ",".join(rolled)
    if row["exists"]:
        conn.execute(
            "MATCH (x:Character {id: $a})-[e:ESTEEM_OF]->(y:Character {id: $b}) "
            "SET e.score = $s, e.reproach = $r, e.admires = $m, e.rolled = $o",
            {"a": knower, "b": actor, "s": new_score, "r": bool(reproach),
             "m": bool(admires), "o": rolled_s})
    else:
        conn.execute(
            "MATCH (x:Character {id: $a}), (y:Character {id: $b}) "
            "CREATE (x)-[:ESTEEM_OF {score: $s, reproach: $r, admires: $m, "
            "rolled: $o}]->(y)",
            {"a": knower, "b": actor, "s": new_score, "r": bool(reproach),
             "m": bool(admires), "o": rolled_s})
    if opinion_d:
        de._bump_edge(conn, knower, actor, "OPINION_OF", opinion_d)
    if attraction_d:
        de._bump_edge(conn, knower, actor, "ATTRACTION_TO", attraction_d)
    if stress_d:
        from db import affect
        affect.feel(conn, knower, stress=stress_d, why=why or "envy deepens",
                    tag="esteem/envy")
    _record_esteem_flip(conn, knower, actor, events, deed_id, day)
    return {"events": events, "esteem": new_score - score, "score": new_score,
            "reproach": reproach, "admires": admires, "opinion": opinion_d,
            "attraction": attraction_d, "stress": stress_d}


def _schema_caps(conn):
    """Cached (tables, mem_cols, char_cols) via catalogue reads (zero DDL, txn-safe)."""
    cd = getattr(conn, "__dict__", None)
    if cd is not None and "_sov_virtues_caps" in cd: return cd["_sov_virtues_caps"]
    tables, mcols, ccols = set(), set(), set()
    try:
        tr = conn.execute("CALL show_tables() RETURN name, type")
        while tr.has_next(): tables.add(str(tr.get_next()[0]))
        for tbl, dst in (("MemoryNode", mcols), ("Character", ccols)):
            if tbl in tables:
                r = conn.execute(f"CALL table_info('{tbl}') RETURN *")
                while r.has_next(): dst.add(str(r.get_next()[1]))
    except Exception: pass
    caps = (tables, mcols, ccols)
    if cd is not None and {"MemoryNode", "EventNode"} <= tables and {"moments", "deed_id"} <= mcols:
        cd["_sov_virtues_caps"] = caps
    return caps

def _in_player_circle(conn, knower, pid, tables, ccols):
    cols = [x for x in ("council_of", "serves_cid") if x in ccols]
    if cols:
        r = conn.execute("MATCH (c:Character {id: $k}) RETURN " + ", ".join("coalesce(c." + x + ", '')" for x in cols), {"k": knower})
        if r.has_next() and pid in r.get_next(): return True
    if _kin(conn, knower, pid): return True
    for rel in ("MARRIED_TO", "IS_FRIEND", "IS_LOVER"):
        if rel in tables and (r := conn.execute(f"MATCH (a:Character {{id: $k}})-[:{rel}]-(b:Character {{id: $p}}) RETURN count(*)", {"k": knower, "p": pid})).has_next() and int(r.get_next()[0] or 0) > 0:
            return True
    if "LocationNode" in tables:
        try:
            from db import life_deeds, word
            seat = word.seat_of(conn, pid)
            if seat and knower in life_deeds.household(conn, seat): return True
        except Exception: pass
    return False

def _record_esteem_flip(conn, knower, actor, events, deed_id, day):
    """On 'grace' or 'disillusion:*', write a 1-sentence importance=8 MemoryNode and nudge player-circle word."""
    is_grace, dis_ev = ("grace" in events), next((e for e in events if e.startswith("disillusion:")), "")
    if not is_grace and not dis_ev: return
    try:
        tables, mcols, ccols = _schema_caps(conn)
        ar = conn.execute("MATCH (c:Character {id: $a}) RETURN c.name, c.roles", {"a": actor})
        aname, aroles = ar.get_next() if ar.has_next() else ("someone", [])
        aname = str(aname or "someone")
        if {"MemoryNode", "HAS_MEMORY", "ABOUT_CHARACTER"} <= tables and {"moments", "deed_id"} <= mcols:
            import datetime as _dt_v
            from db import drama_engine as de
            try: today, now_t = de.game_clock(conn)
            except Exception: today, now_t = _dt_v.date.fromordinal(max(1, int(day) if day > 0 else 1)), 0
            _vn_map = {"Honest": "honesty", "Deceitful": "cunning", "Just": "justice", "Arbitrary": "ruthlessness",
                       "Brave": "courage", "Craven": "caution", "Generous": "generosity", "Greedy": "thrift",
                       "Compassionate": "mercy", "Callous": "hardness", "Forgiving": "forgiveness", "Vengeful": "vengeance",
                       "Loyal": "loyalty", "Selfish": "self-interest", "Chaste": "chastity", "Lustful": "passion",
                       "Temperate": "temperance", "Gluttonous": "appetite", "Humble": "humility", "Proud": "pride",
                       "Zealous": "faith", "Cynical": "skepticism", "Content": "contentment", "Ambitious": "ambition"}
            _vp = dis_ev.split(":", 1)[1] if dis_ev else ""
            mid, summ = ((f"mem_virtue_grace_{knower}_{actor}_{day}", f"After my bitter envy of {aname}, their grace toward me undid my spite and turned it into admiration.") if is_grace
                         else (f"mem_virtue_disill_{knower}_{actor}_{day}", f"I once admired {aname}, but seeing them betray {_vn_map.get(_vp, _vp.lower())} shattered my regard for them."))
            if not conn.execute("MATCH (m:MemoryNode {id: $id}) RETURN m.id", {"id": mid}).has_next():
                conn.execute("CREATE (m:MemoryNode {id: $id, subjective_summary: $s, memory_type: 'long_term', current_date: $d, current_time: $t, importance: 8, emotional_resonance: 8, moments: '', deed_id: $did})",
                             {"id": mid, "s": summ, "d": today, "t": int(now_t or 0), "did": str(deed_id or "")})
                conn.execute("MATCH (k:Character {id: $k}), (m:MemoryNode {id: $m}) CREATE (k)-[:HAS_MEMORY]->(m)", {"k": knower, "m": mid})
                conn.execute("MATCH (m:MemoryNode {id: $m}), (a:Character {id: $a}) CREATE (m)-[:ABOUT_CHARACTER]->(a)", {"m": mid, "a": actor})
        if "Player" in (aroles or ()) and "EventNode" in tables and _in_player_circle(conn, knower, actor, tables, ccols):
            from db import word
            fact = (f"{word.tok(knower)}'s old envy of you has turned to admiration after your grace toward them." if is_grace
                    else f"{word.tok(knower)} has grown disillusioned with you and no longer looks up to you.")
            word.send_word(conn, facts=[fact], subjects=[knower], origin_id=word.seat_of(conn, actor) or "", scope=word.HOUSEHOLD, kind="esteem_flip", bearer=knower)
    except Exception as exc: print(f"[esteem] flip follow-up skipped ({knower} -> {actor}): {exc}")
