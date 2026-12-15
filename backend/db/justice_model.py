"""
justice_model.py — the pure law of the land (justice epic M0, "The Doom Book").

No kuzu in this module (the finance_model discipline): crime classes, the
compensation tables, the wergild, and the court calendar live here as plain
data + math, so probes can assert the law without a world.

Doctrine ("one ledger, two chairs"): every wrong becomes a CASE; the same
dooms fall whether a keyed die pronounces them (NPC courts) or the player
does (his hall, his soke). Justice is paid in silver, not cells — bot to
the victim, wite to the lord, wergild for blood; gaol is a waiting room.

All money is SILVER PENCE (the finance epic's base unit): 12d = 1s,
240d = £1.

Knobs are FINAL (M6, 2026-07-12) — probe_justice.py sections A–AA gate
every one; retune only with the probe's golden tables in hand.
"""
import zlib


def h01(key):
    return (zlib.crc32(key.encode()) % 100_000) / 100_000.0


# ---------------------------------------------------------------------------
# The wergild — a life has a price, set by rank (M4 spends these)
# ---------------------------------------------------------------------------

WERGILD = {
    "ceorl": 2400,     # £10 — the freeman's blood-price
    "thegn": 14400,    # £60 — six times the ceorl, as the old dooms say
}
HEALSFANG_FRAC = 0.10  # the "neck-seizing" first installment of a wergild
SLAVE_PRICE = 240      # £1 — a slave has a price, not a wergild


def wergild_of(rank_key, is_noble=False):
    """Blood-price by station. Nobles and titled folk answer as thegns."""
    if is_noble or rank_key in ("lord", "family", "officer"):
        return WERGILD["thegn"]
    return WERGILD["ceorl"]


# ---------------------------------------------------------------------------
# Crime classes — what a wrong is, and what it costs
#   bot  = compensation to the wronged (pence)
#   wite = the fine to the lord for the broken peace (pence)
#   (court is NOT a property of the wrong any more - Crimes & Punishment
#           C5a: it is a property of the ACCUSED. justice_engine.court_for
#           sends a commoner to the lord's weekly moot ("hall" - the hundred
#           is folded into it, murder included: the right of the gallows)
#           and a noble to the shire.)
#   oaths = compurgation helpers needed to swear the accusation away (M3)
#   severity = 0-10, how grave the wrong (Crimes & Punishment): the moot
#           hears its MOST severe accused cases before the lord and the
#           Chancellor dooms the rest (C5); trespass is the floor (1).
# ---------------------------------------------------------------------------

CRIMES = {
    "theft": {
        "class": "theft", "bot": 60, "wite": 120,
        "oaths": 2, "severity": 3,
        "word": "theft",
    },
    "embezzlement": {
        # The steward's skim: restitution rides the drama thread already;
        # bot here is the insult beyond the sum returned.
        "class": "theft", "bot": 120, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "false stewardship",
    },
    "debt_default": {
        # The sum owed rides the OWES_DEBT edge, so bot is 0.
        "class": "theft", "bot": 0, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "breach of pledge",
    },
    "poison": {
        # Poison short of death — the attempt, the mischief. A poison
        # DEATH becomes murder (M4) and is answered in wergild.
        "class": "blood", "bot": 480, "wite": 480,
        "oaths": 5, "severity": 8,
        "word": "poisoning",
    },
    "murder": {
        # M4: the blood-price. bot is the wergild itself, set per victim.
        "class": "blood", "bot": 0, "wite": 2400,
        "oaths": 5, "severity": 9,
        "word": "slaying",
    },
    "bite": {
        # Vampires V5 / R9: an unwilling bite — blood drawn, a soul drained
        # or turned. Between theft and murder; a killing bite is murder and
        # never reaches this entry (crime_actions.bite -> murder).
        "class": "blood", "bot": 240, "wite": 480,
        "oaths": 5, "severity": 7,
        "word": "drawing of blood",
    },
    "blood_rite": {
        "class": "church", "bot": 0, "wite": 120,
        "oaths": 2, "severity": 3,
        "word": "unholy blood-drinking",
    },
    # --- Crimes & Punishment C4: the wrongs, widened. Proportions: a petty
    # taking (trespass) is a shilling's bot; a blow or a broken door sits
    # beside theft and false stewardship; the wrongs of the bed are the
    # church's, fined lightly (fornication) to heavily (incest); a wrong
    # against a child is GRAVE - no price, the cell or the rope.
    "assault": {
        # A blow, a wound short of death, a swing that missed. The shove and
        # the slap carry a 'light' fact on the DEED (not here): the row's
        # severity is the same, a later doom may weigh the fact.
        "class": "violence", "bot": 120, "wite": 120,
        "oaths": 3, "severity": 4,
        "word": "assault",
    },
    "trespass": {
        # The floor of the book (the user reversed the 2026-09-28 rule on
        # 2026-10-10): a crime only when PRESSED, the lowest severity, and
        # the hue is never raised for it.
        "class": "theft", "bot": 24, "wite": 60,
        "oaths": 1, "severity": 1,
        "word": "trespass",
    },
    "housebreaking": {
        "class": "theft", "bot": 120, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "housebreaking",
    },
    "child_wrong": {
        # GRAVE: no bot, no wite - the cell, the rope (banishment later).
        # The user's line is a child of 12 and under (deeds.CHILD_CRIME_AGE).
        "class": "grave", "bot": 0, "wite": 0,
        "oaths": 6, "severity": 9,
        "word": "a wrong against a child",
    },
    "incest": {
        # Heard by the church court where the county faith keeps one
        # (justice_engine.court_for); the secular moot's where it does not.
        "class": "church", "bot": 0, "wite": 480,
        "oaths": 4, "severity": 6,
        "word": "incest",
    },
    "adultery": {
        "class": "church", "bot": 240, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "adultery",
    },
    "fornication": {
        "class": "church", "bot": 0, "wite": 60,
        "oaths": 2, "severity": 2,
        "word": "fornication",
    },
    "against_nature": {
        # CASES C1 (plan §4f.1): an unwed bed of two of one sex, named by
        # deeds.law_of where the county faith keeps a church court; never
        # charged against a soul whose OWN faith holds it no sin
        # (deeds.against_nature_exempt_soul). Graver than fornication.
        "class": "church", "bot": 0, "wite": 240,
        "oaths": 3, "severity": 5,
        "word": "unnatural vice",
    },
    # --- C6, the church's teeth: the faith's own wrongs, heard only by the
    # church court (db/church_court.py). Heresy is the hidden faith the
    # inquisition's trial thread brings to the sitting; apostasy the open
    # renouncing of the county's faith. bot/wite stand only for the books -
    # the church dooms in penance, never in the lord's silver.
    "heresy": {
        "class": "church", "bot": 0, "wite": 480,
        "oaths": 4, "severity": 6,
        "word": "heresy",
    },
    "apostasy": {
        "class": "church", "bot": 0, "wite": 240,
        "oaths": 3, "severity": 5,
        "word": "apostasy",
    },
    "perjury": {
        # A sworn oath-helper whose accused the court then found guilty.
        "class": "theft", "bot": 120, "wite": 360,
        "oaths": 3, "severity": 5,
        "word": "perjury",
    },
    "bribery": {
        # A bribe offered to an officer of the law and refused.
        "class": "theft", "bot": 0, "wite": 240,
        "oaths": 2, "severity": 3,
        "word": "bribery of an officer",
    },
    "slander": {
        # CASES C1 (plan §4f.1): a false tale told against a soul (the
        # 'slander' deed, rumours.mint_slander). A wrong of word beside
        # perjury and bribery; bot to the slandered for his name.
        "class": "theft", "bot": 120, "wite": 120,
        "oaths": 2, "severity": 3,
        "word": "slander",
    },
    # --- Commodities W2 B4: market crimes
    "forestalling": {
        # Buying up food before market in a hungry county to sell dear.
        "class": "theft", "bot": 60, "wite": 180,
        "oaths": 2, "severity": 3,
        "word": "forestalling",
    },
    "false_measure": {
        # A master's short weight at the scale or measure.
        "class": "theft", "bot": 60, "wite": 120,
        "oaths": 2, "severity": 3,
        "word": "false measure",
    },
    "smuggling": {
        # Landing a cargo past the lord's customs at the quay.
        "class": "theft", "bot": 120, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "smuggling",
    },
    # --- C3: a plot against the lord's life or seat. GRAVE (no private
    # blood-price; the cell, the rope); severity == CAPITAL_SEVERITY so the
    # shire may hang a noble plotter. Pressed through deeds.press like any
    # crime: the hall moot for a commoner, the shire for a noble.
    # --- C7: blackmail, when overheard or the letter is found. A secret held
    # over a soul to take coin or a favour; sits beside theft.
    "extortion": {
        "class": "theft", "bot": 120, "wite": 240,
        "oaths": 3, "severity": 4,
        "word": "extortion",
    },
    "treason": {
        "class": "grave", "bot": 0, "wite": 1200,
        "oaths": 5, "severity": 8,
        "word": "treason",
    },
}

# The class whose wrongs are the CHURCH's to hear where the county faith
# keeps a church court (deeds.county_law), and the grave class (no price).
CHURCH_CLASS = "church"
GRAVE_CLASS = "grave"


def classify(crime_key):
    """The doom book's entry for a wrong; unknown wrongs read as theft
    (the commonest doom) so a bad key never breaks a court."""
    return CRIMES.get(crime_key) or CRIMES["theft"]


def spec_or_none(key):
    """Used only where a case is MINTED, so an unknown wrong mints
    nothing instead of becoming a theft."""
    if not key:
        return None
    return CRIMES.get(key)


# ---------------------------------------------------------------------------
# The dooms a court may speak (M1 applies them; M0 only records them)
# ---------------------------------------------------------------------------

DOOMS = ("bot", "wite", "gaol", "bind_over", "pardon",
         # C5a, the lord's moot: a judge may also clear the accused, speak
         # the blood-price over a slaying, hang, or bind the matter over to
         # the shire (bind_over IS send_to_shire: the hundred is retired).
         "acquit", "wergild", "hang",
         # C9, punishments that mark (db/punishments.py): the body answers
         # for it - the stocks, the lash, the brand (COMMONERS only) - or the
         # county is closed to the soul (any station, never the player).
         "stocks", "flog", "brand", "banish")

# ---------------------------------------------------------------------------
# C9 - punishments that mark
# ---------------------------------------------------------------------------
STOCKS_MIN = 600           # a day on the green: game minutes in the stocks
FLOG_HEALTH = 25           # the lash takes this much health...
FLOG_HEALTH_FLOOR = 10     # ...and never leaves a soul below this
WOUNDED_MIN = 2880         # the Wounded temp trait a flogging leaves (2 days)
BRANDED_TRAIT = "Branded"  # the permanent VISIBLE trait the brand leaves
EXECUTION_HOUR = 6         # a hanging at the moot is done at the next dawn
CORPORAL_P = 0.5           # the keyed die's chance of the corporal doom
                           # (stocks for the petty, the lash for the graver)
# Which wrongs may draw which corporal doom (a COMMONER only - the station
# rule is justice_engine/punishments').
STOCKS_CRIMES = ("theft", "assault", "trespass", "cheating", "bribery")
FLOG_CRIMES = ("theft", "assault", "housebreaking")
BRAND_CRIMES = ("theft", "housebreaking")   # ...and only a second time guilty
CORPORAL_CLASSES = ("theft", "violence")    # blood, grave, church: never
CORPORAL_MAX_SEVERITY = 7                   # >= 8 is the rope's

# How the wite is shared when spoken OUTSIDE the player's own soke:
# two parts to the lord of the hundred, one to the king's reeve. On the
# player's own land the whole wite is his.
WITE_SPLIT_LORD = 2 / 3

# ---------------------------------------------------------------------------
# Court calendar
# ---------------------------------------------------------------------------

# THE LORD'S MOOT (Crimes & Punishment C5a). The weekly sitting replaces the
# hundred's four-weekly court and the steward's seven-day timer: every hall
# case is doomed at a sitting, never between. Which weekday it sits on is
# council_session.MOOT_DAYS (the one calendar); the pure arithmetic is here.
MOOT_HEARD_PER_SITTING = 3   # the most severe cases are HEARD before the
                             # judge; the Chancellor dooms the rest ("read")
# In the PLAYER's county a case the chancellor has taken (detail.chancellor_took:
# a hall case touching none of the lord's kin or council) goes before the lord
# only at or above this severity; below it the chancellor reads and dooms it
# (user, 2026-11-04). 4 = the blow: assault, housebreaking, embezzlement, debt
# default, smuggling, extortion and everything graver (bite 7, poison 8, murder 9,
# child_wrong 9, treason 8...) are heard; theft 3, bribery 3, forestalling 3,
# false measure 3, fornication 2 and trespass 1 are read.
CHANCELLOR_FORWARD_SEVERITY = 4
MOOT_HOUR = 9                # the moot sits at nine, in the great hall
MOOT_DURATION_MIN = 120
# The court WAITS this long past the hour for a called soul still walking to
# the hall (or finishing another talk) before hearing the matter without them.
MOOT_WAIT_GRACE_MIN = 30

# THE SHIRE'S SITTING (Crimes & Punishment C7) - the quarter day, in the county
# town's Town Hall, the sheriff in the chair and the county's nobles the
# doomsmen. The arithmetic shire (justice_engine._shire_pass) is the default
# when nobody attends; the player who rides in finds the matters he has a stake
# in HELD for the sitting.
SHIRE_HOUR = 10              # the shire sits at ten
SHIRE_DURATION_MIN = 240     # ...and a lord may ride in until it rises
SHIRE_HEARD_PER_SITTING = 3  # heard before the doomsmen; the rest are read out
DOOMSMEN_CAP = 5             # NPC doomsmen who vote (the player makes a sixth)
CAPITAL_SEVERITY = 8         # the shire may hang a noble for a wrong this grave
OUTLAW_SEVERITY = 7          # ...and may declare the wolf's head from here up

# Compurgation as a WEIGHT on the die, never an automatic acquittal.
NOBLE_OATH_WEIGHT = 3        # a noble's oath weighs three commoners'
OATH_CLEAR_BASE = 0.15       # no oaths at all: still a fair chance
OATH_CLEAR_SPAN = 0.60       # a full count of oaths adds this much
OATH_CLEAR_MAX = 0.85        # and the court is never certain
OATH_CLEAR_FLOOR = 0.02
EVIDENCE_WEIGHT = 0.15       # each eyewitness (not the accused) lowers p_clear
JUDGE_REGARD_DIV = 400       # the judge's opinion of the accused / this
                             # shifts p_clear (+-0.25 at the extremes)

GAOL_PRETRIAL_MAX_D = 40   # M6: nobody rots unforgotten in holding
CATCHUP_MAX_DAYS = 120     # the daily sweep replays at most this far
WERGILD_ANSWER_D = 14      # M4: pay the blood-price within a fortnight or
                           # stand before the shire
FEUD_ON_DENIAL_P = 0.4     # M4: a denied kin may take the old road instead
SANCTUARY_ROLES = (
    "chapel", "chapel_second", "grounds_chapel", "sanctuary",
    "church", "nave",
)  # M5: the law stops here (castle chapels + religious_plan worship rooms)
INLAW_FEE = 600            # M5: £2 10s buys the king's peace back
OUTLAW_LORD_FRAC = 2 / 3   # M5: confiscated chattels split like the wite
FELONY_OFT_GUILTY = 3      # M6: the thrice-guilty red hand hangs — the
                           # rope is rare, and that is what makes it work
# A murder taken red-handed whose killer REFUSED the blood-price hangs
# too (M6): the wergild was the mercy; denial spends it.


def is_shire_day(day_ord):
    """The shire moot sits on the four quarter days (the finance epic's
    calendar — Lady Day, Midsummer, Michaelmas, Christmas)."""
    import datetime as _dt
    from db import finance_model as _fm
    return _fm.quarter_day_of(_dt.date.fromordinal(day_ord)) is not None


def is_moot_day(day_ord, moot_days=None):
    """Does the lord's moot sit on this day? (council_session.MOOT_DAYS is
    the one calendar; the weekday convention is date.weekday(), the same as
    the council and the holy service.)"""
    import datetime as _dt
    if moot_days is None:
        from db import council_session as _cs
        moot_days = _cs.MOOT_DAYS
    return _dt.date.fromordinal(int(day_ord)).weekday() in moot_days


def next_moot_day(day_ord, moot_days=None):
    """The first moot day on or after `day_ord`."""
    for d in range(int(day_ord), int(day_ord) + 8):
        if is_moot_day(d, moot_days):
            return d
    return int(day_ord)


def oath_clear_p(sworn_weight, needed, seen=0, judge_opinion=0):
    """The chance the moot clears the accused: the oaths and the evidence,
    NEVER a sure thing. No oaths -> OATH_CLEAR_BASE; a full count of oaths
    -> 0.55; half again over -> 0.75; never above OATH_CLEAR_MAX. Each
    eyewitness lowers it by EVIDENCE_WEIGHT (floor OATH_CLEAR_FLOOR); the
    judge's regard for the accused shifts it by opinion/JUDGE_REGARD_DIV."""
    ratio = min(float(sworn_weight or 0) / max(int(needed or 0), 1), 1.5)
    p = min(OATH_CLEAR_MAX, OATH_CLEAR_BASE + OATH_CLEAR_SPAN * ratio / 1.5)
    p -= EVIDENCE_WEIGHT * max(0.0, float(seen or 0))
    p += float(judge_opinion or 0) / JUDGE_REGARD_DIV
    return max(OATH_CLEAR_FLOOR, min(OATH_CLEAR_MAX, p))


# ---------------------------------------------------------------------------
# The red hand (M2): lockpicking and the cutpurse — pure math, probe-golden
# ---------------------------------------------------------------------------

def lockpick_p(dc, nimble=False, clumsy=False):
    """Chance the lock yields. Worldgen writes dc 10-25 on CONNECTS_TO
    (the castle gaol gate is 15); a deft hand helps, a clumsy one tells."""
    p = 0.95 - 0.035 * max(0, int(dc or 12))
    if nimble:
        p += 0.15
    if clumsy:
        p -= 0.15
    return max(0.05, min(0.95, p))


LOCK_NOISE_P = 0.5          # a failed pick rattles — someone may come
PICKPOCKET_NOTICE_BASE = 0.30
PICKPOCKET_FRAC_MIN = 0.10  # the cutpurse takes 10-35% of the mark's purse
PICKPOCKET_FRAC_SPAN = 0.25

TITHING_SIZE = 10           # frankpledge: ten households answer together
TITHING_FINE = 120          # 10s on the tithing when their man absconds
HUE_MINUTES = 90            # the cry runs this long; outlast it and you're away


def pickpocket_notice_p(target_traits, player_sneaking, at_night):
    """Does the MARK feel the hand? Traits tell; a skulk steadies it."""
    t = " ".join(str(x).lower() for x in (target_traits or []))
    p = PICKPOCKET_NOTICE_BASE
    if player_sneaking:
        p -= 0.15
    if at_night:
        p -= 0.05
    if "paranoi" in t or "shrewd" in t or "suspicious" in t:
        p += 0.20
    if "dull" in t or "trusting" in t or "naive" in t or "drunk" in t:
        p -= 0.10
    return max(0.05, min(0.90, p))


# ---------------------------------------------------------------------------
# Compurgation & ordeal (M3 spends these; canon lives here from M0)
# ---------------------------------------------------------------------------

OFT_GUILTY_BAR = 2         # doomed guilty this many times = oath-barred
ORDEAL_CLEAN_BASE_P = 0.5  # the iron speaks; God is not a skill check
OATH_CANDIDATE_CAP = 20     # the court canvasses this many; the player, anyone


def oath_swear_p(opinion, trust, fear_of_accuser, is_kin, is_household=False):
    """Will this soul swear the accusation away with the accused? Blood
    leans in, love and trust lean in, fear of the accuser holds tongues.
    The SAME formula serves the court's keyed canvass and the player's
    face-to-face ask — relationships literally become acquittal."""
    p = 0.35 + (opinion or 0) / 200.0 + (trust or 0) / 300.0 \
        - (fear_of_accuser or 0) / 250.0
    if is_kin:
        p += 0.30
    elif is_household:
        p += 0.10
    return max(0.05, min(0.95, p))


def ordeal_clean_p(piety, fervor):
    """The hot iron: God rolls, not skill. A pious hand heals; a hot
    church reads guilt in every blister. (Explicit None checks — a soul
    of zero piety is godless, not unset.)"""
    p_val = 50 if piety is None else piety
    f_val = 50 if fervor is None else fervor
    p = ORDEAL_CLEAN_BASE_P + (p_val - 50) / 200.0 \
        - max(0, f_val - 70) / 200.0
    return max(0.15, min(0.85, p))


# ---------------------------------------------------------------------------
# Case states — the one spine every court walks
# ---------------------------------------------------------------------------

CASE_STATES = ("inquiry", "grievance", "accused", "bound_over", "tried",
               "settled", "moot", "lapsed")
# INQUIRY (CASES C1, plan §2.1): a case opened on an occurrence with nobody
# charged yet; justice_engine.charge_from_inquiry moves it to 'accused'.

# PRESSING (Crimes & Punishment C3). A catch mints a 'grievance': the wrong
# is on record, nobody has brought it to court. A witness's (or the victim's)
# press moves it to 'accused' and only then does the moot hear it. A
# grievance nobody presses for this many days LAPSES - its deed stays, the
# record of the wrong stands, but no court will be asked for it (a later
# press still revives it: deeds.press accepts 'lapsed').
GRIEVANCE_LAPSE_DAYS = 14


def case_word(crime_key):
    """The period register for journal lines — 'the matter of the …'."""
    return classify(crime_key)["word"]
