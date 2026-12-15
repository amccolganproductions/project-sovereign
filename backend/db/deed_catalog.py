"""
deed_catalog.py — ONE declarative catalogue of deed kinds ("Past as Deeds" D0).

A deed kind's behaviour used to be smeared across deeds.py tables (KINDS,
FAMILY_SEVERITY, GLAD_RULES, SHAME_FAMILIES, DEATH_KINDS, CASE_KINDS,
CRUEL_STATECRAFT, _FAMILY_WORDS). They now live here, once per kind; deeds.py
DERIVES each old table from CATALOG / FAMILIES under its old name, type and
contents (a facade - other modules import those names). D0 is a pure
refactor: deed_catalog_probe.py pins every derived table against the literal
values of the pre-refactor code.

STILL PER-KIND BRANCHES (prose is not moved in D0; later phases add
`render_line` here and retire them):
  deeds.render_known   - the `what` if/elif chain keyed by kind, plus the
                         past-tense re-cast that follows it. A kind with no
                         branch there renders "" - SILENTLY INVISIBLE.
  deeds.render_secret  - the per-kind secret lines.
  justice_model.CRIMES / justice_api labels - keyed by the secular crime key.

The placeholder fields (roles, stations, span, when) carry neutral defaults;
the legacy kinds' salience / publicity / render_line are filled by
_LEGACY_FIELDS below. It imports only deed_kinds_new (pure data); deeds.py imports it, never
the reverse.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class FamilySpec:
    family: str
    severity: int               # FAMILY_SEVERITY: the default when no crime is named
    shame: bool = False         # SHAME_FAMILIES: a deed of it shames its doer
    words: tuple = ()           # recall stems (_FAMILY_WORDS), matched at a word start


# Order matters only for the derived tuple/dict iteration order (kept equal to
# the old tables'): FAMILY_SEVERITY order, SHAME_FAMILIES order.
FAMILIES = {f.family: f for f in (
    FamilySpec("theft", 3, True,
               ("steal", "stole", "theft", "thief", "thieves", "robb", "purse",
                "pilfer", "cutpurse", "embezzl", "bribe", "pledge", "debt")),
    FamilySpec("violence", 6, True,
               ("murder", "kill", "slew", "slain", "slay", "struck", "strike",
                "assault", "beat", "stabb", "poison", "blood")),
    FamilySpec("intimacy", 2, False,
               ("adulter", "fornicat", "incest", "affair", "cuckold",
                "harlot", "whore", "lover")),
    FamilySpec("trespass", 1, False,
               ("trespass", "broke in", "break in", "housebreak",
                "pick the lock", "picked the lock")),
    FamilySpec("concealment", 2, True),
    FamilySpec("statecraft", 0, False),
    FamilySpec("favour", 0, False),
    FamilySpec("tongue", 2, True),
)}


@dataclass(frozen=True)
class KindSpec:
    kind: str
    family: str
    crime_key: str = ""         # the secular crime it is wherever law names it
    severity: int = 0           # the FAMILY's value today (no per-kind override yet)
    glad: tuple = ()            # GLAD_RULES: who is glad of it
    shame: bool = False         # its family is in SHAME_FAMILIES
    death_causes: tuple = ()    # DEATH_KINDS: death_engine.kill causes recorded as it
    case: bool = False          # the kind CASE_KINDS maps its crime_key to
    cruel: bool = False         # CRUEL_STATECRAFT
    words: tuple = ()           # its family's recall stems
    # --- placeholders for later phases (neutral: change nothing today) ---
    roles: tuple = ()
    publicity: str = ""
    salience: int = 0
    stations: tuple = ()
    span: str = "instant"
    when: str = "live"
    render_line: str = ""
    # --- Past as Deeds (deed_kinds_new.py); legacy kinds keep these neutral ---
    regard: tuple = ()          # LIVE reaction: ('glad'|'grief', role) or ()
    particulars: tuple = ()     # ((station_or_slot, (noun phrases...)), ...)
    # --- Deed reactions P1 (the stance; deeds.rule_stance reads these). Empty
    # on a spec built without them; REACTIONS below fills every kind. ---
    subjects: tuple = ()        # roles the deed is done TO/FOR (their own stance
                                # is on the PARTY scale); 'victim' = victim_id
    weigh: str = ""             # the FAMILY weigher a subject's stance runs
    sides: str = ""             # how onlookers split (the onlooker axis)
    benefit: tuple = ()         # ((rule, weight), ...) extra beneficiaries -
                                # NOT GLAD_RULES (deed_catalog_probe pins that)


def _spec(kind, family, crime_key="", glad=(), death_causes=(), cruel=False):
    fam = FAMILIES[family]
    return KindSpec(kind=kind, family=family, crime_key=crime_key,
                    severity=fam.severity, glad=tuple(glad),
                    shame=fam.shame, death_causes=tuple(death_causes),
                    cruel=cruel, words=fam.words)


_ROWS = [
    # taking
    _spec("theft", "theft", "theft", ("doer_spouse",)),
    _spec("cheating", "theft", "theft"),     # loaded dice (C4: its own crime)
    _spec("embezzlement", "theft", "embezzlement", ("doer_spouse",)),
    _spec("debt_default", "theft", "debt_default"),
    _spec("perjury", "theft", "perjury"),    # a sworn helper; the accused guilty
    _spec("bribery", "theft", "bribery"),    # a refused bribe to an officer
    # blood
    _spec("murder", "violence", "murder", ("heir", "victim_rivals"),
          ("slain", "road")),
    _spec("poison", "violence", "poison", ("heir", "victim_rivals")),
    _spec("bite", "violence", "bite"),
    _spec("assault", "violence", "assault"),
    # an open, consented killing (§2)
    _spec("duel_slaying", "violence", "", ("heir", "victim_rivals"),
          ("duel",)),
    # execution, an outlaw, war
    _spec("lawful_kill", "violence", "", (),
          ("slain_outlaw", "execution", "heresy", "sacrifice", "sacrificed")),
    # body: law_of names it by its facts
    _spec("intimacy", "intimacy"),
    _spec("tenderness", "intimacy"),         # a kiss, a caress, an embrace
    # place
    _spec("trespass", "trespass", "trespass"),    # a crime when PRESSED
    _spec("housebreak", "trespass", "housebreaking", ("doer_spouse",)),
    # concealments (the secrets world-gen deals; states kept hidden)
    _spec("concealment", "concealment"),
    # statecraft (Realm Statecraft 1.7): a deed of state is no crime under
    # any faith and not shameful - neither a secret nor infamy. The wronged
    # and the glad are told by STAKE (_statecraft_stake), not by law.
    _spec("declared_war", "statecraft"),
    # The dungeon (Realm Statecraft 2.4, D10): every fate of a prisoner is a
    # deed of state - no crime key, never a secret, never pressable in court;
    # staked by dungeon.stake. Execution, sacrifice and torture are CRUEL
    # (react: the wronged also come to fear the doer).
    _spec("prisoner_released", "statecraft"),
    _spec("prisoner_ransomed", "statecraft"),
    _spec("prisoner_executed", "statecraft", cruel=True),
    _spec("prisoner_sacrificed", "statecraft", cruel=True),
    _spec("prisoner_concubine", "statecraft"),
    _spec("prisoner_converted", "statecraft"),
    _spec("prisoner_tortured", "statecraft", cruel=True),
    _spec("prisoner_price", "statecraft"),
    _spec("prisoner_banished", "statecraft"),
    _spec("prisoner_recruited", "statecraft"),
    _spec("escape_attempt", "statecraft"),
    # Hire and fire the council (2.5): an officer put out of his seat. No
    # crime; staked by council_engine.dismissal_stake.
    _spec("officer_dismissed", "statecraft"),
    # SUPPORTS (1.8): a gift is a favour, no crime under any law and no
    # shame; its receiver is a beneficiary of it.
    _spec("gift", "favour"),
    # The Span's own deeds (matters epic A3.8). Slander is a wrong of the
    # tongue (shameful); since CASES C1 (plan §4f.1) it is a crime the
    # slandered may press (justice_model.CRIMES['slander']). A feast brawl is
    # an affray, no crime by itself.
    _spec("slander", "tongue", "slander", ("victim_rivals",)),
    _spec("brawl", "violence"),
    # Commodities (W2 A7): lordly deeds of dearth, wrecks and ravaging — no
    # crime under any law; esteem judges them through virtues.DEED_VIRTUES.
    _spec("open_granary", "statecraft"),
    _spec("hoard_in_dearth", "statecraft"),
    _spec("claim_wreck", "statecraft"),
    _spec("return_wreck", "statecraft"),
    _spec("ravage_lands", "statecraft"),
    # Commodities (W2 B4): market crimes (theft-class; tried in the lord's hall).
    _spec("forestalling", "theft", "forestalling"),
    _spec("false_measure", "theft", "false_measure"),
    _spec("smuggling", "theft", "smuggling"),
]


# ---- the legacy kinds' record fields (salience / publicity / render_line) ----
# kind: (salience, publicity, line). Roles are the generic ones deeds.record
# writes: actor, partner, victim, beneficiary. A line may offer ALTERNATIVES
# joined by " || ": deed_record.render uses the first that can be filled, so a
# deed with no victim on record still reads (never a broken clause).
# Publicity: "secret" = told to its own parties and KNOWERS only; "private" =
# knowers only (INVOLVED_IN as victim is not knowing); "public" = by nature open.
_LEGACY_FIELDS = {
    "murder": (10, "private", "{year} · {actor} killed {victim} || {year} · {victim} was killed"),
    "poison": (10, "private", "{year} · {actor} poisoned {victim} || {year} · {victim} was poisoned"),
    "duel_slaying": (9, "private", "{year} · {actor} killed {victim} in a duel || {year} · {actor} killed a man in a duel"),
    "lawful_kill": (8, "public", "{year} · {actor} killed {victim} ({what}) || {year} · {victim} was put to death"),
    "declared_war": (9, "public", "{year} · {actor} declared war on {victim}"),
    "intimacy": (8, "secret", "{year} · {actor} and {partner} lay together || {year} · {actor} lay with another"),
    "prisoner_executed": (9, "public", "{year} · {actor} had {victim} executed"),
    "prisoner_sacrificed": (9, "private", "{year} · {actor} sacrificed {victim}"),
    "prisoner_tortured": (8, "private", "{year} · {actor} tortured {victim}"),
    "prisoner_concubine": (8, "private", "{year} · {actor} took {victim} as a concubine"),
    "assault": (7, "private", "{year} · {actor} struck {victim} || {year} · {actor} struck another"),
    "bite": (7, "private", "{year} · {actor} bit {victim} || {year} · {actor} bit another"),
    "escape_attempt": (6, "private", "{year} · {actor} tried to escape from {victim} || {year} · {actor} tried to escape"),
    "perjury": (6, "private", "{year} · {actor} swore falsely against {victim} || {year} · {actor} swore falsely"),
    "theft": (6, "private", "{year} · {actor} stole from {victim} || {year} · {actor} stole"),
    "embezzlement": (6, "private", "{year} · {actor} embezzled from {victim} || {year} · {actor} embezzled"),
    "officer_dismissed": (6, "public", "{year} · {actor} dismissed {victim} from the council"),
    "prisoner_ransomed": (6, "public", "{year} · {actor} ransomed {victim}"),
    "prisoner_banished": (6, "public", "{year} · {actor} banished {victim}"),
    "debt_default": (5, "private", "{year} · {actor} defaulted on a debt to {victim} || {year} · {actor} defaulted on a debt"),
    "bribery": (5, "private", "{year} · {actor} offered a bribe to {victim} || {year} · {actor} offered a bribe"),
    "slander": (5, "private", "{year} · {actor} slandered {victim} || {year} · {actor} slandered another"),
    "housebreak": (5, "private", "{year} · {actor} broke into {victim}'s house · {place} || {year} · {actor} broke into a house · {place}"),
    "tenderness": (5, "secret", "{year} · {actor} and {partner} kissed || {year} · {actor} was kissed"),
    "prisoner_released": (5, "public", "{year} · {actor} released {victim}"),
    "prisoner_converted": (5, "private", "{year} · {actor} turned {victim} to a new faith"),
    "prisoner_recruited": (5, "private", "{year} · {actor} took {victim} into service"),
    "brawl": (4, "private", "{year} · {actor} brawled with {partner} || {year} · {actor} brawled"),
    "cheating": (4, "private", "{year} · {actor} cheated {victim} at dice || {year} · {actor} cheated at dice"),
    "concealment": (4, "secret", "{year} · {actor} kept a secret"),
    "prisoner_price": (4, "private", "{year} · {actor} set a price on {victim}"),
    "gift": (3, "private", "{year} · {actor} gave a gift to {beneficiary}"),
    "trespass": (3, "private", "{year} · {actor} trespassed · {place}"),
}


def _fill_legacy(rows):
    out = []
    for r in rows:
        sal, pub, line = _LEGACY_FIELDS.get(r.kind, (4, "private", ""))
        out.append(KindSpec(**{**r.__dict__, "salience": sal, "publicity": pub,
                               "render_line": line}))
    return out


def _with_case(rows):
    """CASE_KINDS: crime key -> the FIRST kind naming it (theft, not cheating)."""
    seen = set()
    out = []
    for r in rows:
        if r.crime_key and r.crime_key not in seen:
            seen.add(r.crime_key)
            r = KindSpec(**{**r.__dict__, "case": True})
        out.append(r)
    return out


_ECON_KINDS = {
    "open_granary": dict(
        family="statecraft", roles=("actor",), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} opened the barns to the hungry · {place}",
        words=("granary", "barn", "grain", "hungry", "dearth", "famine"),
    ),
    "hoard_in_dearth": dict(
        family="statecraft", roles=("actor",), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} hoarded grain in time of dearth · {place}",
        words=("hoard", "barn", "grain", "hungry", "dearth", "famine"),
    ),
    # a finished building the lord can have cried by the herald
    # (bugs/triaged/20261120-124656-it-would-be-nice-for-a-building-to-be-a)
    "work_built": dict(
        family="statecraft", roles=("actor",), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} completed {what} · {place}",
        words=("build", "built", "work", "wall", "mill", "bridge", "finished"),
    ),
    "claim_wreck": dict(
        family="statecraft", roles=("actor",), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} claimed a ship's wreck · {place}",
        words=("wreck", "ship", "cog", "cargo", "coast"),
    ),
    "return_wreck": dict(
        family="statecraft", roles=("actor",), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} restored a ship's wreck · {place}",
        words=("wreck", "ship", "cog", "cargo", "coast"),
    ),
    "ravage_lands": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} ravaged {victim}'s lands · {place} || {year} · {actor} ravaged the lands · {place}",
        words=("ravage", "pillage", "plunder", "waste", "burn"),
    ),
    # The yearly choosing of the reeve (Living Towns, db/reeve_choosing.py): the lord answers
    # the town's Michaelmas choice by naming another. A deed of state, no crime; the victim is
    # the soul the town had chosen. PUBLIC: the town hears of it (the written souls of the place
    # are told at once) and judges him by its own values (virtues.DEED_VIRTUES).
    "overrule_choice": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} overruled the town's choice of {victim} as its head · {place} || {year} · {actor} overruled the town's choice of its head · {place}",
        words=("overrule", "reeve", "mayor", "choose", "chose", "choosing", "town", "head"),
    ),
    # War ambition (P1, war_engine._ambition_month): an heir who takes up the war his
    # predecessor was preparing is remembered for it - a deed of state, no crime, no
    # victim; esteem reads it through virtues.DEED_VIRTUES (it SHOWS Loyal). PRIVATE:
    # the war is still a secret (the heir's council, who witness it, know it; the
    # heralds do not cry it and no public line carries it into the dialogue prompts
    # before P3/P4 decide how a neighbour may come to know).
    "ambition_taken_up": dict(
        family="statecraft", roles=("actor",), publicity="private", salience=6,
        span="instant", when="live",
        line="{year} · {actor} took up the war his house had been preparing",
        words=("ambition", "quarrel", "war", "claim", "inherit"),
    ),
    # Scarcity v2.19 (finance_loans.record_usury): a moneylender's loan at interest is the church's
    # sin, no court's crime - no crime_key, so nothing here opens a case; the kind sits in the theft
    # family (shameful: the lender does not boast of it) and esteem reads it through
    # virtues.DEED_VIRTUES. The borrower is its victim ROLE and is told of it; a loan of
    # finance_loans.USURY_GRAVE_D or more is stamped severity 6 on the node, a penance's reason.
    "usury": dict(
        family="theft", roles=("actor", "victim"), publicity="private", salience=5,
        span="instant", when="live",
        line="{year} · {actor} lent {victim} money at usury || {year} · {actor} lent money at usury",
        words=("usury", "interest", "lend", "lender", "loan", "moneylender"),
    ),
    "forestalling": dict(
        family="theft", crime_key="forestalling", case=True,
        roles=("actor", "victim"), publicity="private", salience=5,
        span="instant", when="live",
        line="{year} · {actor} forestalled the market against {victim} || {year} · {actor} forestalled the market",
        words=("forestall", "grain", "market", "dearth", "hoard"),
    ),
    "false_measure": dict(
        family="theft", crime_key="false_measure", case=True,
        roles=("actor", "victim"), publicity="private", salience=5,
        span="instant", when="live",
        line="{year} · {actor} used false measure against {victim} || {year} · {actor} used false measure",
        words=("measure", "weight", "bushel", "short", "cheat"),
    ),
    "smuggling": dict(
        family="theft", crime_key="smuggling", case=True,
        roles=("actor", "victim"), publicity="private", salience=6,
        span="instant", when="live",
        line="{year} · {actor} smuggled past {victim}'s customs || {year} · {actor} smuggled cargo",
        words=("smuggle", "customs", "cargo", "cog", "port"),
    ),
    "left_unpaid": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} left {victim} unpaid || {year} · {actor} left a sworn knight unpaid",
        words=("wage", "wages", "pay", "arrears", "unpaid", "knight"),
    ),
    "knight_retired": dict(
        family="service", roles=("lord", "knight"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {lord} stood {knight} down with honour || {year} · {lord} stood a knight down with honour",
        regard=("glad", "knight"),
        words=("retire", "retired", "knight", "service", "honour"),
    ),
}

# War event deeds (W5-KNOW). A war's assault on a place is `storming`, NOT the
# legacy `assault` kind: that one is a CRIME between two souls (court, crime-side
# odds, virtue judgement) and a host storming walls is none of those
# (orchestrator, W5 audit).
_WAR_KINDS = {
    "battle": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=8,
        span="instant", when="live",
        line="{year} · {actor} and {victim} met in battle ({what}) || {year} · {actor} and {victim} met in battle",
        words=("battle", "field", "host", "banner", "war"),
    ),
    "siege": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=8,
        span="instant", when="live",
        line="{year} · {actor} laid siege to {victim}'s seat ({what}) || {year} · {actor} laid siege to {victim}'s seat",
        words=("siege", "walls", "gates", "invest", "war"),
    ),
    "storming": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=8,
        span="instant", when="live",
        line="{year} · {actor} stormed {victim}'s walls ({what}) || {year} · {actor} stormed {victim}'s walls",
        words=("storm", "assault", "walls", "breach", "war"),
    ),
    "fall_of_place": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=9,
        span="instant", when="live",
        line="{year} · {actor} took {victim}'s seat ({what}) || {year} · {actor} took {victim}'s seat",
        words=("fell", "taken", "storm", "surrender", "war"),
    ),
    "peace_made": dict(
        family="statecraft", roles=("actor", "victim"), publicity="public", salience=8,
        span="instant", when="live",
        line="{year} · {actor} and {victim} made peace ({what}) || {year} · {actor} and {victim} made peace",
        words=("peace", "truce", "treaty", "terms", "war"),
    ),
}

_WORD_KINDS = {
    "broken_confidence": dict(
        family="tongue", roles=("actor", "victim"), publicity="private", salience=5,
        span="instant", when="live",
        line="{year} · {actor} broke a confidence to {victim} || {year} · {actor} broke a confidence",
        words=("confidence", "secret", "promise", "word", "told"),
    ),
    # CASES C5g-1 (plan §4f.1): a witness who swore to a tale he knew false and
    # cracked on the stand (justice_engine.waver_at_hearing); the accused is its
    # victim. In law it is perjury (case=False: CASE_KINDS['perjury'] stays perjury).
    "false_witness": dict(
        family="tongue", crime_key="perjury", case=False,
        roles=("actor", "victim"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} bore false witness against {victim} || {year} · {actor} bore false witness",
        words=("false", "witness", "oath", "swore", "lie", "perjur"),
    ),
    # CASES C5g-2a (plan 10j): a go-between bought to spread a tale, or a witness bought / frightened
    # into swearing to it (facts for:spread / for:swear; ref_id = the tale or case). CHARGEABLE as
    # perjury, the crime it procured (orchestrator 11-22: every link of a false matter must be
    # findable AND answerable) - the weak link a later crack, a bribe-back or a found-out leads to;
    # the payer is the actor, the bought soul the partner.
    "suborned": dict(
        family="tongue", crime_key="perjury", case=False,
        roles=("actor", "partner"), publicity="secret", salience=5,
        span="instant", when="live",
        line="{year} · {actor} bought {partner}'s word || {year} · {actor} bought a word",
        words=("bought", "bribe", "suborn", "paid", "swear", "spread"),
    ),
    # CASES C5c (plan 10g): a soul's answer to the lord's question about an open matter. Not a
    # crime and no shame (family "service", never "tongue": a witness is not shamed for answering);
    # public to those who hear it. NO truth flag: whether it was honest is read from the case.
    "testified": dict(
        family="service", case=False,
        roles=("actor", "subject"), publicity="public", salience=3,
        span="instant", when="live",
        line="{year} · {actor} gave testimony in the matter of {subject} || {year} · {actor} gave testimony",
        words=("testimony", "testify", "witness", "answer"),
    ),
    # CASES C5h (plan 10m): a man BOUND OVER to answer. Public (the household carries it), no
    # crime and no shame in the deed itself: acquittal does not undo it; the small regard cost
    # on learning lives in deeds.react (BOUND_REGARD).
    "bound_over": dict(
        family="service", case=False,
        roles=("actor",), publicity="public", salience=4,
        span="instant", when="live",
        line="{year} · {actor} was bound over to answer || {year} · {actor} was bound over",
        words=("bound", "charged", "answer", "accused"),
    ),
}

_SWEARING_KINDS = {
    "refused_fealty": dict(
        family="statecraft", roles=("vassal", "lord"), publicity="public", salience=8,
        span="instant", when="live",
        line="{year} · {vassal} refused fealty to {lord} || {year} · {vassal} refused fealty",
        regard=("grief", "lord"),
        words=("fealty", "refuse", "refused", "oath", "homage", "kneel"),
    ),
    "crowned": dict(
        family="rite", roles=("ruler", "officiant"), publicity="public", salience=9,
        span="hours", when="live",
        line="{year} · {ruler} crowned by {officiant} · {place} || {year} · {ruler} crowned · {place}",
        words=("crown", "crowned", "coronation", "anoint", "king"),
    ),
}

_FIGHT_KINDS = {
    "spared_foe": dict(
        family="service", case=False,
        roles=("actor", "victim"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} spared {victim} in a fight || {year} · {actor} spared a fallen foe",
        words=("spare", "spared", "mercy", "yield", "fight"),
    ),
    "struck_yielding": dict(
        family="violence", case=False,
        roles=("actor", "victim"), publicity="public", salience=7,
        span="instant", when="live",
        line="{year} · {actor} struck {victim} after they yielded || {year} · {actor} struck a yielding foe",
        words=("yield", "yielded", "struck", "mercy", "quarter"),
    ),
    "duel_fought": dict(
        family="service", case=False,
        roles=("actor", "victim"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {actor} fought a duel with {victim} || {year} · {actor} fought a duel",
        words=("duel", "challenge", "lists", "steel", "fought"),
    ),
    "refused_challenge": dict(
        family="tongue", case=False,
        roles=("actor", "victim"), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} refused {victim}'s challenge || {year} · {actor} refused a challenge",
        words=("challenge", "refuse", "refused", "duel", "coward"),
    ),
    "looted_dead": dict(
        family="theft", case=False,
        roles=("actor", "victim"), publicity="private", salience=6,
        span="instant", when="live",
        line="{year} · {actor} stripped the dead body of {victim} || {year} · {actor} looted the dead",
        words=("loot", "looted", "strip", "stripped", "corpse", "dead"),
    ),
}

_PLOT_KINDS = {
    "plot_begun": dict(
        family="concealment", crime_key="treason", case=True,
        roles=("actor", "victim"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} plotted in secret against {victim} || {year} · {actor} plotted in secret",
        words=("plot", "scheme", "design", "conspire", "secret"),
    ),
    "conspired": dict(
        family="concealment", crime_key="treason", case=False,
        roles=("actor", "partner", "victim"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} drew {partner} into a plot against {victim} || {year} · {actor} drew {partner} into a plot",
        words=("conspire", "conspired", "plot", "scheme", "recruit"),
    ),
    "pledged": dict(
        family="concealment", crime_key="treason", case=False,
        roles=("actor", "partner", "victim"), publicity="secret", salience=6,
        span="instant", when="live",
        line="{year} · {actor} pledged support to a plot against {victim} || {year} · {actor} pledged support to a plot",
        words=("pledge", "pledged", "back", "support", "plot"),
    ),
    "informed": dict(
        family="service", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="private", salience=6,
        span="instant", when="live",
        line="{year} · {actor} informed on {victim}'s plot || {year} · {actor} informed on a plot",
        words=("inform", "informed", "warn", "warned", "report", "betray"),
    ),
    "informer_service": dict(
        family="concealment", case=False,
        roles=("actor", "victim"), publicity="secret", salience=6,
        span="instant", when="live",
        line="{year} · {actor} sold word from {victim}'s hall || {year} · {actor} sold word from his lord's hall",
        words=("informer", "spy", "coin", "whisper", "hall", "betray"),
    ),
    "spy_defected": dict(
        family="concealment", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} turned coat against {victim} || {year} · {actor} turned coat in secret service",
        words=("defect", "defected", "turncoat", "double", "spy", "betray"),
    ),
    # C6b: a kin member abroad caught spying on the host house (victim) for the
    # birth house (beneficiary); an envoy who turned coat (victim = the lord
    # betrayed, beneficiary = the patron host); the lord's handoff of a post.
    "kin_informant": dict(
        family="concealment", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} carried word out of {victim}'s house || {year} · {actor} carried word out of a host's house",
        words=("kin", "informant", "spy", "betray", "host", "whisper"),
    ),
    "envoy_defected": dict(
        family="concealment", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="public", salience=7,
        span="instant", when="live",
        line="{year} · {actor} turned coat from {victim}'s embassy || {year} · {actor} turned coat from his embassy",
        words=("envoy", "defect", "defected", "turncoat", "embassy", "betray"),
    ),
    "office_handed_off": dict(
        family="statecraft", case=False,
        roles=("actor", "outgoing", "incoming"), publicity="public", salience=4,
        span="instant", when="live",
        line="{year} · {actor} handed {outgoing}'s office to {incoming} || {year} · {actor} handed an office to another",
        words=("office", "post", "handed", "council", "seat", "replace"),
    ),
    # C7: blackmail is a deed when overheard or the letter is found.
    "extorted": dict(
        family="theft", crime_key="extortion", case=True,
        roles=("actor", "victim"), publicity="private", salience=6,
        span="instant", when="live",
        line="{year} · {actor} extorted {victim} with a secret || {year} · {actor} extorted a victim with a secret",
        words=("extort", "extorted", "blackmail", "secret", "threat", "silence"),
    ),
    # C8: a secret sold to a rival, and a gate unbarred to besiegers. Both are
    # treason in the law (crime_key, case=False: treason's one case kind is
    # plot_begun, as for conspired/pledged) and both are secret until they
    # are found out (a letter read, a gate seen opened).
    "sold_secret": dict(
        family="concealment", crime_key="treason", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="secret", salience=8,
        span="instant", when="live",
        line="{year} · {actor} sold the secrets of {victim}'s house || {year} · {actor} sold secrets by letter",
        words=("betray", "betrayed", "secret", "letter", "sold", "spy"),
    ),
    "opened_gate": dict(
        family="statecraft", crime_key="treason", case=False,
        roles=("actor", "victim", "beneficiary"), publicity="secret", salience=9,
        span="instant", when="live",
        line="{year} · {actor} unbarred {victim}'s gate to the besiegers || {year} · {actor} unbarred a gate to the besiegers",
        words=("gate", "postern", "siege", "betray", "unbarred", "walls"),
    ),
    # cases C6c: the wrongs of power, and a summons defied (no crime, no case; reaction neutral -
    # the arrest's own regard is dungeon.ARREST_TYRANNY_*, the search's is summons.on_search)
    "unjust_arrest": dict(
        family="statecraft", case=False,
        roles=("actor", "victim"), publicity="public", salience=7,
        span="instant", when="live",
        line="{year} · {actor} seized {victim} without cause || {year} · {actor} seized someone without cause",
        words=("seized", "arrest", "arrested", "tyranny", "cause", "cells"),
    ),
    "unlawful_search": dict(
        family="statecraft", case=False,
        roles=("actor", "victim"), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} searched {victim}'s chamber without cause",
        words=("searched", "search", "chamber", "cause", "rummaged"),
    ),
    "defied_summons": dict(
        family="statecraft", case=False,
        roles=("actor", "victim"), publicity="public", salience=5,
        span="instant", when="live",
        line="{year} · {actor} refused the lord's summons",
        words=("summons", "refused", "defied", "summoned", "answer"),
    ),
}

_LIFE_KINDS = {
    "pregnancy": dict(
        family="life", roles=("mother", "father"), publicity="public", salience=6,
        span="instant", when="live",
        line="{year} · {mother} with child",
        regard=None,
        words=("pregnant", "child", "babe", "womb", "belly"),
    ),
}

_WITCH_KINDS = {
    "witch_craft": dict(
        family="concealment", case=False,
        roles=("actor", "victim"), publicity="secret", salience=6,
        span="instant", when="live",
        line="{year} · {actor} worked hedge-craft · {place} || {year} · {actor} worked hedge-craft",
        words=("witch", "craft", "brew", "herb", "charm", "cauldron", "remedy"),
    ),
    "witch_initiation": dict(
        family="concealment", case=False,
        roles=("actor", "partner"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} swore into the hidden craft with {partner} || {year} · {actor} took up the hidden craft",
        words=("witch", "initiat", "craft", "coven", "rite", "moon"),
    ),
    "witch_patronage": dict(
        family="concealment", case=False,
        roles=("actor", "partner", "victim"), publicity="secret", salience=6,
        span="instant", when="live",
        line="{year} · {partner} sought secret craft from {actor} || {year} · {actor} worked secret craft for a patron",
        words=("witch", "patron", "commission", "charm", "brew", "craft", "hex"),
    ),
    "witch_hex": dict(
        family="violence", case=False,
        roles=("actor", "victim"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} laid a dark hex upon {victim} || {year} · {actor} worked a dark hex",
        words=("witch", "hex", "poppet", "curse", "maleficia", "wasting"),
    ),
    "witch_coven": dict(
        family="concealment", case=False,
        roles=("actor", "partner"), publicity="secret", salience=7,
        span="instant", when="live",
        line="{year} · {actor} kept a witches' circle with {partner} || {year} · {actor} gathered in a witches' circle",
        words=("witch", "coven", "circle", "moon", "gathering", "stones"),
    ),
}

# Every kind here needs a db/virtues.py DEED_VIRTUES entry (the virtue axis:
# how witnesses' esteem of the actor moves) - esteem_probe pins it. AGENTS.md.
CATALOG = {s.kind: s for s in _with_case(_fill_legacy(_ROWS))}
LEGACY_KINDS = frozenset(k for k in CATALOG if k not in _ECON_KINDS and k not in _WAR_KINDS and k not in _WORD_KINDS and k not in _SWEARING_KINDS and k not in _FIGHT_KINDS and k not in _PLOT_KINDS and k not in _LIFE_KINDS and k not in _WITCH_KINDS)   # the 33 kinds D0 pinned (deed_catalog_probe)


# ---- Past as Deeds: the new kinds (data in deed_kinds_new.py) ---------------
# New families never shame by family, except witness (complicity: keeping a
# shameful secret) and lust (a solo private pleasure). They carry no family
# words: recall stems live on each KindSpec.words for these.
for _fs in (FamilySpec("life", 0), FamilySpec("bond", 0), FamilySpec("rite", 0),
            FamilySpec("gathering", 0), FamilySpec("service", 0),
            FamilySpec("calamity", 0), FamilySpec("witness", 2, True),
            FamilySpec("lust", 1, True)):
    FAMILIES.setdefault(_fs.family, _fs)


def _new_spec(kind, d):
    fam = FAMILIES[d["family"]]
    crime_key = d.get("crime_key", "")
    return KindSpec(
        kind=kind, family=d["family"], crime_key=crime_key,
        severity=fam.severity, shame=fam.shame,
        glad=tuple(d.get("glad") or ()),
        words=tuple(d.get("words") or ()),
        case=bool(d.get("case", bool(crime_key))),
        roles=tuple(d.get("roles") or ()),
        publicity=d.get("publicity", ""), salience=int(d.get("salience", 0)),
        stations=tuple(d.get("stations") or ()), span=d.get("span", "instant"),
        when=d.get("when", "both"), render_line=d.get("line", ""),
        regard=tuple(d.get("regard") or ()),
        particulars=tuple((k, tuple(v)) for k, v in
                          (d.get("particulars") or {}).items()))


from db.deed_kinds_new import NEW_KINDS as _NEW   # noqa: E402  (pure data)
for _k, _d in {**_NEW, **_ECON_KINDS, **_WAR_KINDS, **_WORD_KINDS, **_SWEARING_KINDS, **_FIGHT_KINDS, **_PLOT_KINDS, **_LIFE_KINDS, **_WITCH_KINDS}.items():
    if _k not in CATALOG or _k in _ECON_KINDS or _k in _WAR_KINDS or _k in _WORD_KINDS or _k in _SWEARING_KINDS or _k in _FIGHT_KINDS or _k in _PLOT_KINDS or _k in _LIFE_KINDS or _k in _WITCH_KINDS:
        CATALOG[_k] = _new_spec(_k, _d)
NEW_KINDS = frozenset(_NEW) | frozenset(_ECON_KINDS) | frozenset(_WAR_KINDS) | frozenset(_WORD_KINDS) | frozenset(_SWEARING_KINDS) | frozenset(_FIGHT_KINDS) | frozenset(_PLOT_KINDS) | frozenset(_LIFE_KINDS) | frozenset(_WITCH_KINDS)


# ---- Deed reactions P1: who the deed is done TO, and how the rest split ----
# kind: (subjects, weigh, sides, benefit). Read by deeds.rule_stance (the
# rules decider, run inside deeds.learn for every new KNOWS_DEED).
#   subjects  roles whose OWN feelings count: they take a PARTY stance (glad /
#             dutiful / neutral / reluctant / unwilling, or aggrieved). The
#             lead role also matches a soul recorded as 'actor' (the same
#             normalisation _react_regard and deed_record.render make).
#   weigh     the subject's weigher: crime (aggrieved) | bond | jilt | office |
#             rite | inherit | life (glad) | loss (grieving) | favour | gain |
#             statecraft
#   sides     the onlookers' axis: wrong (stake_of's sign) | joy (the subjects'
#             kin and friends, by what they think of the match / the subject) |
#             grief (the kin of the dead or the lost grieve) | grievance (the
#             subjects' kin and friends are against it) | houses (the lead
#             subject's kin approve, the other side's are against) | state
#             (the statecraft delegations' sign) | '' (neutral)
#   benefit   EXTRA beneficiaries (rule, stake weight) record() names when its
#             caller names none: victim_rivals (the victim's rivals who think
#             ill of him) | accuser (the accuser of the case the doom answered).
#             LEFT OUT where the mint site has no data: bribery (record_bribery
#             knows only the briber and the officer - the soul it would shield
#             is the briber himself, a doer); brawl (the Span's brawl has no
#             victim, only a partner).
_V = ("victim",)
REACTIONS = {
    # taking - the victim is aggrieved; onlookers by stake
    "theft": (_V, "crime", "wrong", ()),
    "cheating": (_V, "crime", "wrong", ()),
    "embezzlement": (_V, "crime", "wrong", ()),
    "debt_default": (_V, "crime", "wrong", ()),
    "forestalling": (_V, "crime", "wrong", ()),
    "false_measure": (_V, "crime", "wrong", ()),
    "smuggling": (_V, "crime", "wrong", ()),
    "perjury": (_V, "crime", "wrong", ()),     # the shielded accused: its caller
    "bribery": ((), "crime", "wrong", ()),     # no victim, no shielded on record
    # blood
    "murder": (_V, "crime", "wrong", ()),      # heir + victim_rivals: GLAD_RULES
    "poison": (_V, "crime", "wrong", ()),
    "bite": (_V, "crime", "wrong", ()),
    "assault": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "duel_slaying": (_V, "crime", "wrong", ()),
    "lawful_kill": (_V, "crime", "wrong", (("accuser", 0.7),
                                           ("victim_rivals", 0.7))),
    "intimacy": ((), "crime", "wrong", ()),    # the betrayed: stake_of
    "tenderness": ((), "crime", "wrong", ()),
    "trespass": ((), "crime", "wrong", ()),
    "housebreak": (_V, "crime", "wrong", ()),
    "concealment": ((), "crime", "wrong", ()),
    # statecraft: the delegations (war_deeds / dungeon / council_engine)
    "declared_war": (_V, "statecraft", "state", ()),
    "prisoner_released": (_V, "statecraft", "state", ()),
    "prisoner_ransomed": (_V, "statecraft", "state", ()),
    # (an execution's death is ALSO lawful_kill, via record_death: its
    # beneficiaries are named there; dungeon.stake owns this kind's stakes)
    "prisoner_executed": (_V, "statecraft", "state", ()),
    "prisoner_sacrificed": (_V, "statecraft", "state", ()),
    "prisoner_concubine": (_V, "statecraft", "state", ()),
    "prisoner_converted": (_V, "statecraft", "state", ()),
    "prisoner_tortured": (_V, "statecraft", "state", ()),
    "prisoner_price": (_V, "statecraft", "state", ()),
    "prisoner_banished": (_V, "statecraft", "state", ()),
    "prisoner_recruited": (_V, "statecraft", "state", ()),
    "escape_attempt": (_V, "statecraft", "state", ()),
    "officer_dismissed": (_V, "statecraft", "state", ()),
    "gift": (("beneficiary",), "favour", "", ()),
    "slander": (_V, "crime", "wrong", ()),
    "brawl": ((), "crime", "wrong", ()),
    # life
    "birth": (("mother", "father"), "life", "joy", ()),
    "pregnancy": (("mother", "father"), "life", "joy", ()),
    "stillbirth": ((), "loss", "grief", ()),     # the parents grieve (rule_stance)
    "miscarriage": ((), "loss", "grief", ()),
    "death_natural": (("deceased",), "loss", "grief", ()),
    "death_childbirth": (("deceased",), "loss", "grief", ()),
    "death_war": (("deceased",), "loss", "grief", ()),
    "illness_survived": (("sufferer",), "life", "joy", ()),
    # bond
    "betrothal": (("groom", "bride"), "bond", "joy", ()),
    "wedding": (("groom", "bride"), "bond", "joy", ()),
    "betrothal_broken": (("jilted",), "jilt", "grievance", ()),
    # the appellant's own feeling is the contract's stance (contracts.py), the
    # ruler is a doer: nobody else takes a side on a private plea
    "appeal": ((), "", "", ()),
    "widowed": (("widow",), "loss", "grief", ()),
    "concubine_taken": (("concubine",), "bond", "joy", ()),
    "affair_ended": ((), "", "", ()),
    # marriage under strain P1: the one cast off takes the aggrieved side, as a jilted bride does
    "divorce": (("jilted",), "jilt", "grievance", ()),
    "repudiation": (("jilted",), "jilt", "grievance", ()),
    "annulment": (("jilted",), "jilt", "grievance", ()),
    "khul": (("jilted",), "jilt", "grievance", ()),
    "concubine_put_aside": (("jilted",), "jilt", "grievance", ()),
    # rite
    "funeral": ((), "loss", "grief", ()),
    "naming": (("parent",), "life", "joy", ()),
    "knighting": (("knight",), "rite", "joy", ()),
    "vows": (("vowed",), "rite", "joy", ()),
    "broken_vow": ((), "", "", ()),
    # P6: no deed reaction - the world's ire at a declared faith is the faith-term re-pricing
    # (religion.reprice_faith), one door, so the deed must not also move regard
    "faith_declared": ((), "", "", ()),
    # CONVERSION V3: likewise - the faith ire is religion.reprice_faith's, not a deed reaction
    "converted": ((), "", "", ()),
    # CONVERSION V4b: the robbed faith's ire is the -50 opinion door and the fervor bump (faith_spread.seize)
    "church_seized": ((), "", "", ()),
    "alms": ((), "", "", ()),                 # WP-S2: no one is done TO; esteem moves through virtues.judge
    # Living Towns P6: the condemned's own resentment is the doom's (_bump_regard); the crowd
    # moves through virtues.judge only
    "public_punishment": ((), "", "", ()),
    "rite_attended": ((), "", "", ()),        # Living Towns: the hosts warm by the regard rule, the rest by virtues
    "godparent": ((), "", "", ()),            # likewise: the parents warm by the regard rule
    "judgement": ((), "", "", ()),            # deeds-book P7: regard moves in deeds.react's judgement branch; esteem in virtues.judge
    "hallmote_ruling": ((), "", "", ()),      # Living Towns P8: the loser's smart is the ruling's own; the green judges by virtues
    "oath_of_fealty": (("vassal",), "rite", "joy", ()),
    "investiture": (("heir",), "inherit", "joy", ()),
    # gathering - not done TO anyone
    "feast": ((), "", "", ()),
    # feasts by tier (scarcity P4): like the customary feast, nobody is its subject
    "feast_modest": ((), "", "", ()),
    "feast_grand": ((), "", "", ()),
    "feast_lavish": ((), "", "", ()),
    "feast_in_dearth": ((), "", "", ()),
    "hunt": ((), "", "", ()),
    "tournament": (("champion",), "favour", "joy", ()),
    "fair": ((), "", "", ()),
    "pilgrimage": ((), "", "", ()),
    # service
    "life_saved": (("saved",), "favour", "joy", ()),
    "battle_fought": ((), "", "", ()),
    "ransom_paid": (("captive",), "favour", "joy", ()),
    "debt_forgiven": (("debtor",), "favour", "joy", ()),
    "relief_paid": ((), "", "", ()),
    "relief_forgiven": (("heir",), "favour", "joy", ()),
    "aid_asked": ((), "", "", ()),
    "subsidy_levied": ((), "", "", ()),
    "left_service": ((), "", "", ()),
    "favour": (("receiver",), "favour", "joy", ()),
    "fosterage": (("ward",), "office", "joy", ()),
    "apprenticeship": (("apprentice",), "office", "joy", ()),
    "squire_service": (("squire",), "office", "joy", ()),
    "office_granted": (("officer",), "office", "joy", ()),
    "slight": (("offended",), "crime", "grievance", ()),
    "calamity": (("sufferer",), "loss", "grief", ()),
    "complicity": (("beneficiary",), "favour", "", ()),
    "self_pleasure": ((), "crime", "wrong", ()),
    # the invented days and the colour past (world-gen only, never learned live)
    "lesson": ((), "", "", ()),
    "help_given": ((), "", "", ()),
    "quarrel_mended": ((), "", "", ()),
    "nursed": ((), "", "", ()),
    "journey_together": ((), "", "", ()),
    "kept_secret": ((), "", "", ()),
    "courtship_ended": ((), "", "", ()),
    "one_night": ((), "", "", ()),
    "friendship_begun": ((), "", "", ()),
    "lovers_begun": ((), "", "", ()),
    "falling_out": ((), "", "", ()),
    "rivalry_begun": ((), "", "", ()),
    "reconciled": ((), "", "", ()),
    # statecraft additions
    "title_transfer": (("receiver", "loser"), "gain", "houses", ()),
    "succession": (("heir",), "inherit", "joy", ()),
    "alliance_formed": ((), "", "", ()),
    "alliance_broken": (("broken",), "crime", "grievance", ()),
    # commodities (W2 A7)
    "open_granary": ((), "statecraft", "state", ()),
    "hoard_in_dearth": ((), "statecraft", "state", ()),
    "claim_wreck": ((), "statecraft", "state", ()),
    "work_built": ((), "statecraft", "state", ()),
    "return_wreck": ((), "statecraft", "state", ()),
    "ravage_lands": (_V, "statecraft", "state", ()),
    "overrule_choice": (_V, "statecraft", "state", ()),
    # war events (W5-KNOW)
    "battle": (_V, "statecraft", "state", ()),
    "siege": (_V, "statecraft", "state", ()),
    "storming": (_V, "statecraft", "state", ()),
    "fall_of_place": (_V, "statecraft", "state", ()),
    "peace_made": (_V, "statecraft", "state", ()),
    # The Word W4b: breaking a confidence after a hush lapsed
    "broken_confidence": (_V, "crime", "wrong", ()),
    "false_witness": (_V, "crime", "wrong", ()),      # cases C5g-1: as perjury
    "suborned": ((), "crime", "wrong", ()),           # cases C5g-2a: a bought word, no victim
    "testified": ((), "", "", ()),                    # cases C5c: an answer, no side taken
    "bound_over": ((), "", "", ()),                   # cases C5h: the regard cost is deeds.react's own branch
    "ambition_taken_up": ((), "statecraft", "state", ()),
    # scarcity v2.19: the borrower is told, but takes no party's side (he asked for the loan)
    "usury": ((), "crime", "wrong", ()),
    "left_unpaid": (_V, "statecraft", "state", ()),
    "knight_retired": (("knight",), "favour", "joy", ()),
    # Swearing & coronation (Epic A, phase A9)
    "refused_fealty": (("lord",), "crime", "grievance", ()),
    "crowned": (("ruler",), "inherit", "joy", ()),
    # Fight & the law of a fight (Epic B, phase B5)
    "spared_foe": (_V, "favour", "joy", ()),
    "struck_yielding": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "duel_fought": ((), "", "", ()),
    "refused_challenge": (_V, "crime", "grievance", ()),
    "looted_dead": (_V, "crime", "wrong", ()),
    # Schemes & plots (Epic C, phase C1)
    "plot_begun": (_V, "crime", "wrong", (("victim_rivals", 0.5),)),
    "conspired": (_V, "crime", "wrong", (("victim_rivals", 0.5),)),
    "pledged": (_V, "crime", "wrong", (("victim_rivals", 0.5),)),
    "informed": (_V, "crime", "", ()),
    # Spy staff (Epic C, phase C6a)
    "informer_service": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "spy_defected": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    # C6b
    "kin_informant": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "envoy_defected": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "office_handed_off": (("outgoing",), "office", "", ()),
    # C7 (blackmail as a deed)
    "extorted": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    # C8 (selling secrets, the traitor's gate)
    "sold_secret": (_V, "crime", "wrong", (("victim_rivals", 0.5),)),
    "opened_gate": (_V, "crime", "grievance", (("victim_rivals", 0.7),)),
    # cases C6c: neutral (no subjects, no side): the regard is moved by the act's own code
    "unjust_arrest": ((), "statecraft", "", ()),
    "unlawful_search": ((), "statecraft", "", ()),
    "defied_summons": ((), "statecraft", "", ()),
    # Witch Experience W1C: secret craft & maleficia
    "witch_craft": ((), "crime", "wrong", ()),
    "witch_initiation": ((), "crime", "wrong", ()),
    "witch_patronage": ((), "crime", "wrong", ()),
    "witch_hex": (_V, "crime", "wrong", (("victim_rivals", 0.35),)),
    "witch_coven": ((), "crime", "wrong", ()),
    # Maritime POIs (Epic 3 W1B): intentionally dousing a lighthouse lamp
    "wrecking": ((), "crime", "wrong", ()),
    # Dungeon Living Cells & House Arrest: corrupt gaoler bribe and broken parole
    "bribe_taken": ((), "crime", "wrong", ()),
    "parole_broken": (_V, "statecraft", "state", ()),
}
for _k, (_subj, _w, _s, _b) in REACTIONS.items():
    if _k in CATALOG:
        CATALOG[_k] = KindSpec(**{**CATALOG[_k].__dict__, "subjects": tuple(_subj),
                                  "weigh": _w, "sides": _s,
                                  "benefit": tuple(tuple(b) for b in _b)})


def benefit_weight(kind, default):
    """The stake a beneficiary of `kind` holds: the strongest of its catalogue
    benefit rules' weights, else `default` (deeds.STAKE['beneficiary']) - so a
    kind with no benefit rules reads exactly as before."""
    spec = CATALOG.get(kind or "")
    ws = [float(w) for _r, w in (spec.benefit if spec else ())]
    return max(ws) if ws else default


_CONCEALMENT_SEVERITY = {"vampire": 8, "witch": 7, "murderer": 7, "kinslayer": 7, "cannibal": 7}


def concealment_severity(token_or_text) -> int:
    """Severity (0-10) for a `concealment` deed by `ref_id` token or prose."""
    raw = str(token_or_text or "").strip().casefold()
    base = FAMILIES["concealment"].severity
    if not raw:
        return base
    if raw in _CONCEALMENT_SEVERITY:
        return _CONCEALMENT_SEVERITY[raw]
    if "vampire" in raw or "drink blood" in raw or "drinks blood" in raw:
        return 8
    if any(t in raw for t in ("witch", "secret craft", "hedge-craft", "dark craft")):
        return 7
    return 7 if any(t in raw for t in ("kinslayer", "murderer", "cannibal")) else base


def particulars(spec, slot):
    """The noun phrases a kind deals for a station band or named slot ('' = any)."""
    table = dict(spec.particulars)
    return table.get(slot) or table.get("") or ()
