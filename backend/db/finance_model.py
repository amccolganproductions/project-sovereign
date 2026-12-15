"""
finance_model.py — the pure money model for the finances epic ("The
Sovereign's Purse").

No kuzu, no I/O: importable by engines, generators, APIs and probes alike
(the religion_catalog discipline). ALL finance knobs live here so the
engine, the APIs, the generators and the probe share one source of truth.

The one base unit is the SILVER PENNY (d), stored as INT64 in the existing
fields — Character.gold, TitleNode.gold, ItemNode.value are all pence.
Pounds, shillings and marks are units of ACCOUNT only (display and speech,
never storage): 1 pound = 20 shillings = 240 pence; the mark = 160 pence.
In 1066 the penny was the only coin actually minted; everything larger was
reckoning-language, which is exactly how the game treats it.
"""

# ---------------------------------------------------------------------------
# Units of account
# ---------------------------------------------------------------------------

PENCE_PER_SHILLING = 12
SHILLINGS_PER_POUND = 20
PENCE_PER_POUND = 240
PENCE_PER_MARK = 160          # 13s 4d — speech flavor for large sums only

# ---------------------------------------------------------------------------
# Genesis seeding bands (pence). generator.py / population_engine.py read
# these; new worlds are born on the penny scale and stamped so the legacy
# redenomination audit never touches them.
# ---------------------------------------------------------------------------

# Scarcity v2.4 / F12: the chests are the START of a game that has to be played - a county
# opens with 3.5-7 months of its ~650d render (it was 17,000d, two years of coin, and the whole
# works list cost less than that). Variance is in seed_gold_roll below.
SEED_REALM = {                # ruler realm treasuries, by tier
    "Emperor": (36000, 72000),    # £150-£300
    "King": (18000, 36000),       # £75-£150
    "Duke": (7200, 14400),        # £30-£60
    "Count": (2400, 4800),        # £10-£20
}
PURSE_FRAC = 0.05             # personal purse = this share of the realm roll
SEED_LANDLESS_NOBLE = (240, 2400)   # £1–£10
SEED_PEASANT = (0, 24)              # 0–2s
SEED_TITLE_COUNTY = (2400, 4800)    # NPC county titles, × county wealth_mult
SEED_TITLE_DUCHY = (7200, 14400)    # NPC duchy titles (£30-£60)
# A fixed ducal charter gift (titles.charter_gift): it was SEED_REALM['Duke'][0] // 10, which
# the cheaper chests above would have cut to 720d (scarcity v2.4, F12).
DUCAL_CHARTER_GIFT_D = 1440         # six pounds, one year of a ducal render
# Variance on the county chests (scarcity v2.4): a keyed few start in debt, a keyed few are
# "old money". Rolled by title id (seed_gold_roll), so a reseed is identical every time.
SEED_INDEBTED_SHARE = 0.05          # share of NPC counts who start owing a modest debt
SEED_INDEBTED_DEBT = (600, 1800)    # pence owed at the start (a month to three of income)
SEED_OLD_MONEY_SHARE = 0.05         # share of NPC counts who start rich
SEED_OLD_MONEY_MULT = 3             # ... at three times the chest


def _seed_h01(key):
    """A keyed unit roll for the seeds (world-gen has no 'random' of its own to replay)."""
    import zlib
    return (zlib.crc32(str(key).encode("utf-8")) & 0xFFFFFFFF) / 4294967296.0


# The world generator's random stream (scarcity, 10-25 gate): the chest bands changed, but a
# random.randint over a different range consumes different random bits, which moved every draw
# after it and changed every family the D9 golden probes pin. So the generator still draws over the
# OLD range and maps the draw into the new band: same stream, new money.
LEGACY_RNG_RANGES = {
    "county": (6000, 24000), "duchy": (24000, 96000),
    "Emperor": (72000, 216000), "King": (36000, 108000), "Duke": (14400, 43200), "Count": (6000, 18000),
}


def stream_roll(rng, legacy_key, new_range):
    """A random.randint over the legacy range (the stream stays as it was), mapped into new_range."""
    lo, hi = LEGACY_RNG_RANGES[legacy_key]
    x = rng.randint(lo, hi)
    nlo, nhi = new_range
    return int(round(nlo + (x - lo) * (nhi - nlo) / float(max(1, hi - lo))))


def seed_gold_roll(title_id, tier, wealth_mult=1.0):
    """(gold, debt) a NPC title starts with, keyed on its id: a roll in the tier's band (county
    and duchy titles ride SEED_TITLE_*; the county's own wealth_mult scales it), x3 for the keyed
    ~5% old money, and for another keyed ~5% of counties a modest debt (the caller writes the
    npc_debt record; the chest itself is the plain roll). Pure and replay-safe."""
    if tier == "Count":
        lo, hi = SEED_TITLE_COUNTY
    elif tier == "Duke":
        lo, hi = SEED_TITLE_DUCHY
    else:
        lo, hi = SEED_REALM.get(tier, SEED_REALM["Count"])
    gold = lo + _seed_h01(f"seed_gold|{title_id}") * (hi - lo)
    debt = 0
    if tier == "Count":
        gold *= float(wealth_mult or 1.0)
        pick = _seed_h01(f"seed_variance|{title_id}")
        if pick < SEED_OLD_MONEY_SHARE:
            gold *= SEED_OLD_MONEY_MULT
        elif pick > 1.0 - SEED_INDEBTED_SHARE:
            dlo, dhi = SEED_INDEBTED_DEBT
            debt = int(dlo + _seed_h01(f"seed_debt|{title_id}") * (dhi - dlo))
    return int(round(gold)), debt


# Legacy worlds: one-time redenomination factors (finance_engine applies
# them under phase stamps). 1 legacy "gold" ≈ 1 mark for titles and nobles,
# ≈ 1 shilling for commoners — a single factor cannot land both classes in
# period bands.
REDENOM_TITLE_FACTOR = 160
REDENOM_NOBLE_FACTOR = 160
REDENOM_COMMONER_FACTOR = 12

# ---------------------------------------------------------------------------
# The monthly account (M1) — all pence, all per MONTH
# ---------------------------------------------------------------------------

# Demesne render per county title: (base + settlement adders) × county
# wealth_mult × harvest × tax × steward. Settlement class is derived from
# DURABLE data only (LocationNode.type + county wealth_mult — the same rule
# poi_generator uses), never from anything live.
RENDER_COUNTY_BASE_M = 400          # the county's scattered hides
RENDER_VILLAGE_M = 160
RENDER_TOWN_M = 480
RENDER_CITY_M = 1440
CITY_WEALTH_MULT_MIN = 2.0          # poi_generator's Town/City boundary
# The roads' banditry baseline (finance_roads.baseline) subtracts a twelfth of
# the county's strength, tuned when a county's TitleNode.military_strength was
# the genesis 200-800 (× wealth). Since the military options epic that column
# is the PEOPLE's men in arms less banners away — about a third of the old
# figure for the same county — so the garrison the roads feel is read through
# this scale, and banditry stays where Finances II tuned it. One constant, at
# the one read (finance_engine._bulk_world); the roads formula is untouched.
GARRISON_BANDITRY_SCALE = 3.0

HARVEST_BASE, HARVEST_SPAN = 0.70, 0.55   # keyed roll -> 0.70..1.25
TAX_MULT = {"light": 0.80, "customary": 1.00, "harsh": 1.25}
STEWARD_MULT_BASE, STEWARD_MULT_PER = 0.85, 0.015   # stat 0-20 -> 0.85-1.15

COIN_SHARE = 0.60                   # of the render; the rest arrives in kind
TRIBUTE_PCT = 0.10                  # each title sends this share one hop up

# --- The macro economy (NPC realms that can go broke and recover) -----------
# All of these are TUNED from the balance simulation; names say what they move.
TRIBUTE_UP_PCT = 0.10               # a Duke/King/Emperor top sends this share of its pooled
                                    #   positive intake (own coin + tribute received + dues) to its liege
# Hall size: an NPC Count's base wage quota scales with his capital county's
# settlements - min(1, max(HALL_WEIGHT_MIN, (BASE + per-settlement sums) / DIV)).
HALL_WEIGHT_BASE = 200
HALL_WEIGHT_VILLAGE = 160
HALL_WEIGHT_TOWN = 450
HALL_WEIGHT_CITY = 900
HALL_WEIGHT_DIV = 720.0
HALL_WEIGHT_MIN = 0.45
# The household by MEANS (10-24, from the balance sim): an NPC's customary hall
# costs this share of his smoothed monthly intake, within MIN..MAX of the tier's
# quota (replaces the hall weight above, kept only for a ruler with no intake yet)
HOUSEHOLD_INCOME_SHARE = 0.75   # scarcity tuning 5 (was 0.85): the s5 sim built one work per county in
                                # six years; a lord now saves about a quarter, spent on works (a sink)
HOUSEHOLD_SCALE_MIN = 0.35
HOUSEHOLD_SCALE_MAX = 5.0          # 10-24: 2.0 bound for most counts - surplus without end
INTAKE_EMA = 0.12                   # per month: ~a year's memory of the realm's income
# Economy round 2 R5: the steward keeps the household's books. The EMA rate follows his effective skill:
# INTAKE_EMA_POOR (no steward / skill 0, a year late) .. INTAKE_EMA_BEST (skill INTAKE_EMA_SKILL_MAX, current
# within months) - used only when intake FALLS below the EMA; a rise is taken at INTAKE_EMA_POOR. A
# one-sided tracking filter, alpha < 1: it cannot oscillate, and the hall (0.75 x the EMA) never outruns a
# falling income for long. INTAKE_EMA above stays the unskilled-average reference for old probes.
INTAKE_EMA_POOR = 0.07
INTAKE_EMA_BEST = 0.20
INTAKE_EMA_SKILL_MAX = 20


def intake_ema_rate(eff):
    """The household books' EMA rate for a steward of effective skill `eff` (0 -> 0.07, 20 -> 0.20)."""
    f = max(0.0, min(1.0, float(eff or 0) / float(INTAKE_EMA_SKILL_MAX)))
    return INTAKE_EMA_POOR + (INTAKE_EMA_BEST - INTAKE_EMA_POOR) * f
# NPC debt (db/npc_debt.py): a shortfall is a debt, never a gift.
NPC_DEBT_RATE = 0.015               # per month, accrues ONLY while status == indebted
BANKRUPT_MONTHS = 6                 # indebted -> bankrupt at debt >= this many months of income
BANKRUPT_INCOME_FLOOR = 600         # pence a month: the income floor of the test
NPC_DEBT_RECOVER_MONTHS = 2         # bankrupt -> indebted below this many months of income
BANKRUPT_DEBT_CAP_MONTHS = 12       # in receivership the debt is capped at this many months of
                                    #   customary household (the creditors write off the rest)
RECEIVERSHIP_GAGE_SHARE = 0.5       # of the coin render the creditors take while bankrupt
RECEIVERSHIP_SETTLE_MONTHS = 24     # months in receivership before "the creditors settle"
RECEIVERSHIP_SETTLE_KEEP = 0.5      # share of the debt that survives the settlement
DESERTION_CAP = 3                   # sworn men gone (a counter, not a roster)
DESERTION_WAGE = 30                 # pence a month off the wage bill per deserter
BANKRUPT_UNREST = 2                 # unrest added a month to each held county in receivership
NPC_DEBT_LOG_KEEP = 200

# The larder (feorm), in person-days. Stores cover HALF-board — the other
# half is the home farm's daily produce, which never touches the ledger.
LARDER_SEED_BASE, LARDER_SEED_PER_TIER = 1500, 500
EAT_DAYS_PER_HEAD_M = 15
GRAIN_PENCE_PER_DAY = 1             # emergency purchases against a thin larder

# Larder bands (person-days) — the ONLY way the larder is ever shown.
LARDER_BANDS = [(1200, "well-stocked"), (500, "adequate"),
                (150, "lean"), (0, "empty")]

# Household wages by ROLE_CATALOG quota (durable — live rosters would break
# catch-up equivalence). Monthly pence per soul, resolved by role key first,
# then by rank; family and courtiers serve for honor and board.
WAGE_BY_ROLE = {"household_knight": 30, "physician": 30,
                "guard_sergeant": 25, "guard": 15, "tutor": 20}
WAGE_BY_RANK = {"officer": 40, "skilled": 20, "low": 10,
                "garrison": 15, "courtier": 0, "family": 0}
HERALD_WAGE = 25                    # monthly pence, billed ONLY while a herald sits (db/herald.py)
FAMILY_BOARD_HEADS = 5              # kin at the high table eat from stores too

# Title tier -> household tier (T1..T5) for the quota table. Genesis-static.
HOUSEHOLD_TIER = {"Count": 2, "Duke": 3, "King": 4, "Emperor": 5}
# Candles, tallow and lamp oil for a household of that tier, per month, in pence.
LIGHTING_PENCE_BY_TIER = {1: 12, 2: 24, 3: 40, 4: 60, 5: 90}


def lighting_cost(tier_n, month):
    """Winter nights are longer so the household burns more candles and oil.
    Summer nights are short and daylight carries the work."""
    if month in (11, 12, 1, 2):
        f = 1.5
    elif month in (5, 6, 7, 8):
        f = 0.6
    else:
        f = 1.0
    return int(round(LIGHTING_PENCE_BY_TIER.get(tier_n, 24) * f))

# Treasury valve
TREASURY_DRAW_SOFT_CAP = 0.25       # of month-start treasury, per month
STEWARD_REGARD_HIT = -10            # drawing past the cap is entered in the roll
STEWARD_REGARD_DEPOSIT = 2          # first deposit of the month, noticed kindly

# Unrest drift per month by tax rate (internal number — never a UI meter)
UNREST_DRIFT = {"light": -3, "customary": -1, "harsh": +3}
UNREST_GRUMBLE_AT = 50

LEDGER_KEEP_ACCOUNTS = 24           # months of accounts kept per player title
LEDGER_KEEP_VALVE = 60              # draw/deposit entries kept
STEWARD_LETTER_MAX_AGE_D = 7        # older catch-up months skip the letter
CATCHUP_MAX_DAYS = 3650

# ---------------------------------------------------------------------------
# The King's Geld (M3) — the scaling sink with a face
# ---------------------------------------------------------------------------

GELD_MULT = 2.0                 # assessment ≈ this many months' base render
GELD_FIRST_MIN_D = 60           # the FIRST demand lands 60-90 days into a
GELD_FIRST_SPAN_D = 30          #   world, so every pace of play meets it
GELD_PER_YEAR_P2 = 0.35         # chance of a second demand in a year
GELD_AUTO_DAYS = 30             # unanswered, the reeve collects what he can
GELD_PLEAD_DC = 55              # keyed roll + stewardship to halve the sum
GELD_PLEAD_FAIL_OPINION = -5    # the king hears the whining
GELD_REFUSE_OPINION = -20       # the king remembers an open refusal
SQUEEZE_RENDER_MULT = 1.25      # squeezing pays next month's render +25%…
SQUEEZE_UNREST = 10             # …and the county remembers it
GELD_CALL_UNREST = 8            # a king calling his own geld pays in unrest

# Church asks (M5): the fabric fund introduces itself early, then yearly.
CHURCH_ASK_FIRST_MIN_D = 75
CHURCH_ASK_FIRST_SPAN_D = 40
CHURCH_ASK_TREASURY_FRAC = 0.08
CHURCH_ASK_MIN = 60             # 5s — even a poor parish asks something


def larder_band(person_days):
    try:
        p = max(0, int(person_days))
    except (TypeError, ValueError):
        p = 0
    for floor, band in LARDER_BANDS:
        if p >= floor:
            return band
    return LARDER_BANDS[-1][1]


# ---------------------------------------------------------------------------
# Formatting — £sd everywhere the player (or the LLM) reads money
# ---------------------------------------------------------------------------

def fmt_lsd(pence):
    """530 -> '£2 4s 2d'; 30 -> '2s 6d'; 7 -> '7d'; 0 -> '0d'; -30 -> '-2s 6d'.
    Zero components are omitted ('£2 6d', never '£2 0s 6d')."""
    try:
        p = int(pence)
    except (TypeError, ValueError):
        p = 0
    sign = "-" if p < 0 else ""
    p = abs(p)
    pounds, rem = divmod(p, PENCE_PER_POUND)
    shillings, pennies = divmod(rem, PENCE_PER_SHILLING)
    parts = []
    if pounds:
        parts.append(f"£{pounds}")
    if shillings:
        parts.append(f"{shillings}s")
    if pennies or not parts:
        parts.append(f"{pennies}d")
    return sign + " ".join(parts)


def fmt_lsd_compact(pence):
    """HUD form: '7d' / '4s 6d' / '£2 4s' (pence dropped) / '£120' (>= £100)."""
    try:
        p = int(pence)
    except (TypeError, ValueError):
        p = 0
    sign = "-" if p < 0 else ""
    p = abs(p)
    pounds, rem = divmod(p, PENCE_PER_POUND)
    shillings, pennies = divmod(rem, PENCE_PER_SHILLING)
    if pounds >= 100:
        return f"{sign}£{pounds}"
    if pounds:
        return f"{sign}£{pounds} {shillings}s" if shillings else f"{sign}£{pounds}"
    if shillings:
        return f"{sign}{shillings}s {pennies}d" if pennies else f"{sign}{shillings}s"
    return f"{sign}{pennies}d"


# ---------------------------------------------------------------------------
# Bands — the words prompts and dossiers use instead of raw integers
# ---------------------------------------------------------------------------

PURSE_BANDS = [               # (floor_pence, band, spoken phrase)
    (1200, "princely", "a princely purse"),      # >= £5
    (240, "heavy", "a heavy purse"),             # >= £1
    (30, "comfortable", "a comfortable purse"),  # >= 2s 6d
    (6, "lean", "a lean purse"),                 # >= 6d
    (0, "destitute", "a near-empty purse"),
]

TREASURY_BANDS = [            # matches the old intro wealth words exactly
    (24000, "wealthy", "wealthy coffers"),       # >= £100
    (12000, "prosperous", "prosperous coffers"), # >= £50
    (6000, "modest", "modest coffers"),          # >= £25
    (0, "poor", "lean coffers"),
]


def money_band(pence, scale="purse"):
    """Band word for a sum: purse-scale (a person) or treasury-scale (a realm)."""
    try:
        p = max(0, int(pence))
    except (TypeError, ValueError):
        p = 0
    table = TREASURY_BANDS if scale == "treasury" else PURSE_BANDS
    for floor, band, _ in table:
        if p >= floor:
            return band
    return table[-1][1]


def money_phrase(pence, scale="purse"):
    """Spoken form of the band ('a heavy purse', 'lean coffers')."""
    try:
        p = max(0, int(pence))
    except (TypeError, ValueError):
        p = 0
    table = TREASURY_BANDS if scale == "treasury" else PURSE_BANDS
    for floor, _, phrase in table:
        if p >= floor:
            return phrase
    return table[-1][2]


def describe_money(pence, scale="purse"):
    """LLM-facing one-phrase description: '£4 13s 4d (a heavy purse)'.
    Exact sum + band word; never a denomination tutorial."""
    return f"{fmt_lsd(pence)} ({money_phrase(pence, scale)})"


# ---------------------------------------------------------------------------
# The calendar of money — monthly accounts, quarter days as flavor
# ---------------------------------------------------------------------------

# The four traditional quarter days survive as speech and as anchors for
# big events (the geld prefers them); the ACCOUNT cadence is monthly.
QUARTER_DAYS = {
    (3, 25): "Lady Day",
    (6, 24): "Midsummer",
    (9, 29): "Michaelmas",
    (12, 25): "Christmas",
}

# The month-start account that FOLLOWS a quarter day carries its name:
# the Oct 1 account (covering September) is "the Michaelmas account".
ACCOUNT_QUARTER_FLAVOR = {1: "Christmas", 4: "Lady Day",
                          7: "Midsummer", 10: "Michaelmas"}

MONTH_NAMES = ("January", "February", "March", "April", "May", "June",
               "July", "August", "September", "October", "November",
               "December")


def quarter_day_of(d):
    """The quarter-day name if this date is one, else None."""
    return QUARTER_DAYS.get((d.month, d.day))


def is_account_day(d):
    """Accounts are struck on the 1st of every month (12 beats a year)."""
    return d.day == 1


def account_title(d):
    """Characterful title for the account struck on date d (a month-start):
    'the Michaelmas account' on Oct 1, else 'the October account'."""
    flavor = ACCOUNT_QUARTER_FLAVOR.get(d.month)
    if flavor:
        return f"the {flavor} account"
    return f"the {MONTH_NAMES[d.month - 1]} account"
